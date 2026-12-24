"""Verify an isolated, mixed-rate Liquidsoap → Icecast experiment."""

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory

from services.radio.probe import FFMPEG, HOST, RATE, LocalIcecast, StationProbe
from tests.broadcast import icecast
from tests.test_radio import RADIO, decode, frequency, live_frames, quiet_ms


def fixtures(folder):
    paths = {}
    for hz, rate in ((440, 44100), (880, 48000)):
        file = folder / f"{hz}.mp3"
        subprocess.run(
            [
                *FFMPEG,
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"sine=f={hz}:d=3:r={rate}",
                "-ac",
                "2",
                "-metadata",
                f"title=Tone {hz}",
                "-b:a",
                "320k",
                file,
            ],
            check=True,
            timeout=10,
        )
        paths[str(hz)] = file
    (folder / "synthetic.m3u").write_text("".join(f"{p}\n" for p in paths.values()))
    return paths


def capture(seconds=7):
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        with closing(HTTPConnection(HOST, 8000, timeout=10)) as http:
            http.request("GET", "/synthetic.mp3")
            with http.getresponse() as response:
                if response.status == 200:
                    payload = response.read(seconds * 40000)
                    if len(payload) != seconds * 40000:
                        raise RuntimeError("Premature disconnect")
                    return payload
        time.sleep(0.1)
    raise TimeoutError("No audio on synthetic.mp3")


def validate(payload):
    data, _ = live_frames(payload)
    info = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-f",
                "mp3",
                "-show_entries",
                "stream=codec_name,bit_rate,sample_rate,channels",
                "-of",
                "json",
                "pipe:0",
            ],
            input=data,
            timeout=10,
        )
    )["streams"][0]
    if info != dict(codec_name="mp3", bit_rate="320000", sample_rate="48000", channels=2):
        raise ValueError("Unexpected output format")
    pcm = decode(data)
    # One uninterrupted capture, 100 ms analysis windows.
    order, gaps = [], []
    for start in range(4800, len(pcm) - 4800, 4800):
        freq = frequency(pcm[start : start + 4800])
        tone = next((hz for hz in (440, 880) if abs(hz - freq) < 15), None)
        if tone and (not order or tone != order[-1]):
            if order:
                gaps.append(quiet_ms(pcm[max(0, start - 9600) : start + 4800]))
            order.append(tone)
    print(
        json.dumps(
            {
                "format": info,
                "frames": len(data) // 960,
                "tones": order,
                "quiet_ms_at_boundaries": gaps,
            }
        )
    )
    if order[:3] != [440, 880, 440]:
        raise RuntimeError("Did not observe two expected track boundaries")


def reference_playlist(folder, paths, duration):
    """Control path only. Feed the two decoded references through tmpfs, no third MP3 encode."""
    playlist = []
    for path in paths.values():
        target = path.with_suffix(".wav")
        subprocess.run(
            [
                *FFMPEG,
                "-f",
                "mp3",
                "-i",
                path,
                "-ar",
                str(RATE),
                "-ac",
                "2",
                "-c:a",
                "pcm_f32le",
                target,
            ],
            check=True,
            timeout=10,
        )
        # Count actual stereo sample pairs after the decoder has flushed its resampler.
        raw = subprocess.check_output(
            [*FFMPEG, "-f", "wav", "-i", target, "-c:a", "copy", "-f", "f32le", "pipe:1"],
            timeout=10,
        )
        if len(raw) != duration * RATE * 2 * 4:
            raise RuntimeError("Unexpected number of stereo sample pairs before broadcast")
        print(json.dumps({"clip": path.stem, "pcm_stereo_samples": len(raw) // 8}))
        playlist.append(f"{target}\n")
    (folder / "synthetic.m3u").write_text("".join(playlist))


def main(mode):
    local = mode == "--harness-only"
    quality = mode in ("--quality", "--quality-pcm")
    os.umask(0o027)
    with TemporaryDirectory() as work:
        root = Path(work)
        folder = root if local else Path("/tones")
        if quality:
            from tests.test_quality import DURATION, ORDER, quality_fixtures, quality_report

            paths = quality_fixtures(folder)
        else:
            paths = fixtures(folder)
        before = [hashlib.sha256(p.read_bytes()).digest() for p in paths.values()]
        if mode == "--quality-pcm":
            reference_playlist(folder, paths, DURATION)
        server = LocalIcecast(8000, secrets.token_hex(24))
        (folder / "password").write_text(server.password)
        with icecast(root, server), ThreadPoolExecutor(max_workers=1) as pool:
            if local:
                print("Independent harness check with FFmpeg only. No Liquidsoap.")
                probe = StationProbe(server, "synthetic", RADIO)
                job = pool.submit(probe.play, list(paths) * 2, paths.__getitem__)
                try:
                    validate(capture())
                finally:
                    probe.stop_requested.set()
                    job.result()
            else:
                Path("/tmp/ready").touch()
                if quality:
                    order = ORDER + ORDER[1:] * 2
                    result = quality_report(capture(DURATION * len(order) + 1), paths, order)
                    if mode == "--quality-pcm" and any(
                        b["shift_samples"] for b in result["boundaries"]
                    ):
                        raise RuntimeError("Measured drift with pre-resampled inputs")
                else:
                    validate(capture())
        if before != [hashlib.sha256(p.read_bytes()).digest() for p in paths.values()]:
            raise RuntimeError("Original input changed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    options = parser.add_mutually_exclusive_group()
    for mode_name in ("--harness-only", "--quality", "--quality-pcm"):
        options.add_argument(mode_name, action="store_const", const=mode_name, dest="mode")
    main(parser.parse_args().mode)
