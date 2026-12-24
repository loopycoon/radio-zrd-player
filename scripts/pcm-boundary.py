"""P0 only. Count eight minutes of synthetic stereo without storing a PCM copy."""

import fcntl
import hashlib
import json
import os
import resource
import selectors
import subprocess
import tempfile
import time
from pathlib import Path

from services.worker.audio import AudioCache, AudioError, inspect_upload

FFMPEG = ("ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", "-threads", "1")
ENV = {"PATH": os.defpath, "LC_ALL": "C"}
BLOCK = 65536
OUTPUT_RATE = 48000
STEREO_BYTES = 2 * 4


def synthesize(path, rate, count):
    """Specify source samples exactly, without rounding at microsecond resolution."""
    subprocess.run(
        [
            *FFMPEG,
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=523:sample_rate={rate}",
            "-af",
            f"atrim=end_sample={count},pan=stereo|c0=c0|c1=0.7*c0",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "320k",
            "-id3v2_version",
            "0",
            "-map_metadata",
            "-1",
            "-bitexact",
            "-f",
            "mp3",
            path,
        ],
        stdin=subprocess.DEVNULL,
        env=ENV,
        check=True,
        timeout=60,
    )


def chunks(path, total, digest):
    """Prepend ID3v2.4 with a title and padding without copying the synthetic source."""

    def syncsafe(n):
        return bytes((n >> i) & 127 for i in (21, 14, 7, 0))

    size = total - path.stat().st_size - 10
    title = b"\x03ZRD stereo test"
    frame = b"TIT2" + syncsafe(len(title)) + b"\x00\x00" + title
    if not len(frame) <= size < 2**28:
        raise ValueError("Invalid fixture size")
    prefix = b"ID3\x04\x00\x00" + syncsafe(size) + frame
    digest.update(prefix)
    yield prefix
    remaining = size - len(frame)
    while remaining:
        block = bytes(min(remaining, BLOCK))
        digest.update(block)
        yield block
        remaining -= len(block)
    with path.open("rb") as media:
        while block := media.read(BLOCK):
            digest.update(block)
            yield block


def count_pcm(path, rate, maximum):
    """Read to EOF with pipe backpressure, a fixed buffer, a deadline and an output cap."""
    command = [
        *FFMPEG,
        "-protocol_whitelist",
        "file",
        "-f",
        "mp3",
        "-i",
        path,
        "-map",
        "0:a:0",
        "-ar",
        str(rate),
        "-ac",
        "2",
        "-f",
        "f32le",
        "pipe:1",
    ]
    start = time.monotonic()
    buf = bytearray(BLOCK)
    total = 0
    with (
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            bufsize=0,
            env=ENV,
        ) as proc,
        selectors.DefaultSelector() as selector,
    ):
        try:
            pipe_bytes = fcntl.fcntl(proc.stdout, fcntl.F_GETPIPE_SZ)
            selector.register(proc.stdout, selectors.EVENT_READ)
            while True:
                timeout = start + 60 - time.monotonic()
                if timeout <= 0 or not selector.select(timeout):
                    raise TimeoutError("PCM reader deadline exceeded")
                length = proc.stdout.readinto(buf)
                if not length:
                    break
                total += length
                if total > maximum * STEREO_BYTES:
                    raise RuntimeError("PCM exceeds probe output budget")
            if proc.wait(timeout=5) or total % STEREO_BYTES:
                raise RuntimeError("Incomplete PCM stream")
        finally:
            if proc.poll() is None:
                proc.kill()
    return {
        "pairs": total // STEREO_BYTES,
        "pcm_bytes": total,
        "pipe_capacity_bytes": pipe_bytes,
        "read_seconds": round(time.monotonic() - start, 3),
    }


def allocated(path):
    return path.stat().st_blocks * 512


def gapless(path):
    """Check the known synthetic MPEG-1 stereo Info frame against actual decoding."""
    with path.open("rb") as media:
        info = media.read(192)[36:]
    if info[:4] != b"Info" or int.from_bytes(info[4:8], "big") != 15:
        raise RuntimeError("Unexpected synthetic test header")
    frames = int.from_bytes(info[8:12], "big")
    value = int.from_bytes(info[141:144], "big")
    delay, padding = value >> 12, value & 4095
    return {
        "audio_frames": frames,
        "delay": delay,
        "padding": padding,
        "decoded_pairs": frames * 1152 - delay - padding,
    }


def check(path, cache, limits, rate, delta, extra):
    limit = limits["max_duration_seconds"]
    generated = rate * limit + delta
    header = gapless(path)
    expected = header["decoded_pairs"]
    # libmp3lame via FFmpeg 5.1 can leave up to 46 extra pairs at this frame boundary.
    # Do not silently equate the generator's sample count with the MP3's duration.
    if not generated <= expected <= generated + (46 if delta == 1 else 0):
        raise RuntimeError(f"Unexpected synthetic gapless length: {header}")
    size = limits["max_file_bytes"] + extra
    status = "too_large" if extra > 0 else "too_long" if delta > 0 else "accepted"
    result = {
        "rate": rate,
        "delta": delta,
        "source_pairs": generated,
        **header,
        "body_bytes": path.stat().st_size,
        "mp3_bytes": size,
        "id3_bytes": size - path.stat().st_size,
    }
    digest = hashlib.sha256()
    # Measure the generated fixture independently, even when it must fail intake.
    # Rejected uploads are never sent to any player or broadcast service.
    if delta > 0:
        native = count_pcm(path, rate, expected)
        if native["pairs"] != expected:
            raise RuntimeError("Unexpected synthetic duration")
        result.update(count_pcm(path, OUTPUT_RATE, -(-expected * OUTPUT_RATE // rate)))
    try:
        with inspect_upload(chunks(path, size, digest), limits, cache=cache) as item:
            if status != "accepted":
                raise RuntimeError("Unexpected intake acceptance")
            if (
                item.size_bytes != size
                or item.sample_rate != rate
                or item.duration_seconds != expected / rate
                or item.sha256 != digest.hexdigest()
            ):
                raise RuntimeError("Unexpected input properties")
            result.update(count_pcm(item.path, OUTPUT_RATE, limit * OUTPUT_RATE))
            result["cache_allocated_bytes"] = allocated(item.path)
            result["tmpfs_files_bytes"] = allocated(item.path) + allocated(path)
            with item.path.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != item.sha256:
                    raise RuntimeError("Source changed during playback preparation")
            result["sha256"] = item.sha256
            actual = "accepted"
    except AudioError as error:
        actual = error.code
    if actual != status or any(cache.root.iterdir()):
        raise RuntimeError(f"Unexpected result or uncleared cache: {actual}")
    if extra <= 0:
        # A non-integral output duration may require rounding to a sample pair.
        n = expected * OUTPUT_RATE
        if not n // rate <= result["pairs"] <= (n + rate - 1) // rate:
            raise RuntimeError(f"Unexpected resampler length: {result}")
    print(json.dumps({**result, "status": actual, "cache_after_bytes": 0}))


def main():
    limits = json.loads(Path("config/defaults.json").read_text())["uploads"]
    if (
        limits["max_duration_seconds"] != 480
        or limits["max_file_bytes"] != 20_000_000
        or limits["sample_rates_hz"] != [44100, 48000]
    ):
        raise RuntimeError("This test requires the agreed P0 fixture settings")
    with tempfile.TemporaryDirectory(dir="/tmp") as work:
        root = Path(work)
        cache = AudioCache(root / "cache", max_bytes=limits["max_file_bytes"])
        for rate in limits["sample_rates_hz"]:
            for delta in (0, -1, 1):
                with tempfile.TemporaryDirectory(dir=root) as fixture:
                    path = Path(fixture) / "generated.mp3"
                    synthesize(path, rate, rate * limits["max_duration_seconds"] + delta)
                    check(path, cache, limits, rate, delta, min(delta, 0))
                    if delta == 0:
                        check(path, cache, limits, rate, delta, 1)
    peak = Path("/sys/fs/cgroup/memory.peak")
    print(
        json.dumps(
            {
                "reader_buffer_bytes": BLOCK,
                "pcm_file_bytes": 0,
                "python_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                "largest_child_peak_rss_kib": resource.getrusage(
                    resource.RUSAGE_CHILDREN
                ).ru_maxrss,
                "cgroup_peak_bytes": int(peak.read_text()) if peak.is_file() else None,
            }
        )
    )


if __name__ == "__main__":
    main()
