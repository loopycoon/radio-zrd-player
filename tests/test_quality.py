"""P0-C waveform comparison on synthetic stereo. No music, network service or external keys."""

import hashlib
import json
import math
import random
import subprocess
from array import array
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection

import pytest

from services.radio.probe import FFMPEG, HOST, RATE, StationProbe
from tests.test_radio import RADIO, icecast as icecast_fixture, live_frames

icecast = icecast_fixture
DURATION = 3
SAMPLES = RATE * DURATION
CAPTURE_SECONDS = DURATION * 3 + 1
ORDER = ("rhythm", "chords", "rhythm")


def synthesize(rate, variant):
    """Unrelated left/right content, distinct transients and a repeatable noise floor."""
    rng = random.Random(rate)
    samples = array("f")
    sin, tau, exp = math.sin, math.tau, math.exp
    for i in range(DURATION * rate):
        t = i / rate
        edge = min(1.0, t * 500, (DURATION - t) * 500)
        if variant == "rhythm":
            phase = t % 0.375
            kick = 0.45 * exp(-20 * phase) * sin(tau * (50 * phase + 1.6 * (1 - exp(-90 * phase))))
            sweep = tau * (180 * t + 1250 * t * t)
            attack = 0.27 * exp(-65 * (t % 0.1875))
            left = kick + 0.20 * sin(sweep) + attack * rng.uniform(-1, 1)
            right = kick + 0.15 * sin(1.3 * sweep) + attack * rng.uniform(-1, 1)
        else:
            phase = t % 0.25
            note = (293.66, 369.99, 440.0, 523.25, 493.88)[int(t * 4) % 5]
            pluck = 0.22 * exp(-7 * phase) * sin(tau * note * phase)
            bed = 0.14 * sin(tau * 110 * t) + 0.12 * sin(tau * (330 * t + 2.7 * t * t))
            shimmer = 0.055 * sin(tau * (10300 * t + 950 * t * t))
            hit = 0.34 * exp(-110 * ((t + 0.077) % 0.375))
            left = bed + pluck + shimmer + hit * rng.uniform(-1, 1)
            right = bed + pluck * 0.7 - shimmer + hit * rng.uniform(-1, 1)
        samples.extend((left * edge, right * edge))
    return samples.tobytes()


def quality_fixtures(folder):
    paths = {}
    for variant, rate in (("rhythm", 44100), ("chords", 48000)):
        file = folder / f"{variant}.mp3"
        subprocess.run(
            [
                *FFMPEG,
                "-f",
                "f32le",
                "-ar",
                str(rate),
                "-ac",
                "2",
                "-i",
                "pipe:0",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "320k",
                "-bitexact",
                "-metadata",
                f"title={variant}",
                file,
            ],
            input=synthesize(rate, variant),
            check=True,
            timeout=15,
        )
        paths[variant] = file
    (folder / "synthetic.m3u").write_text("".join(f"{p}\n" for p in paths.values()))
    return paths


def hashes(paths):
    return {key: hashlib.sha256(path.read_bytes()).hexdigest() for key, path in paths.items()}


def pcm(source, sample_rate=RATE):
    """Decode MP3 to interleaved stereo floats. Preserve any samples outside full scale."""
    network = isinstance(source, bytes)
    result = subprocess.run(
        [
            *FFMPEG,
            "-f",
            "mp3",
            "-i",
            "pipe:0" if network else source,
            "-ar",
            str(sample_rate),
            "-ac",
            "2",
            "-f",
            "f32le",
            "pipe:1",
        ],
        input=source if network else None,
        stdout=subprocess.PIPE,
        check=True,
        timeout=15,
    )
    return array("f", result.stdout)


def alignment(ref_left, received_left, expected):
    """One integer-sample offset per clip. No gain, time stretching or channel remapping."""

    def search(center, radius, step, stride):
        start, end = RATE // 2, SAMPLES - RATE // 2
        sample = ref_left[start:end:stride]

        def score(offset):
            part = received_left[start + offset : end + offset : stride]
            return math.sumprod(sample, part) / math.sqrt(max(1e-20, math.sumprod(part, part)))

        return max(range(center - radius, center + radius + 1, step), key=score)

    coarse = search(expected, RATE // 4, 4, 199)
    return search(coarse, 8, 1, 7)


def power_db(power):
    return round(10 * math.log10(max(power, 1e-20)), 3)


def metrics(reference, received):
    n = len(reference)
    if not n or len(received) != n:
        raise ValueError("Incomplete comparison")
    src = math.sumprod(reference, reference)
    dst = math.sumprod(received, received)
    error = math.fsum((x - y) ** 2 for x, y in zip(reference, received))
    xsum, ysum = sum(reference), sum(received)
    covariance = math.sumprod(reference, received) - xsum * ysum / n
    correlation = covariance / math.sqrt((src - xsum**2 / n) * (dst - ysum**2 / n))
    return {
        "rms_ref_dbfs": power_db(src / n),
        "rms_air_dbfs": power_db(dst / n),
        "error_rms_dbfs": power_db(error / n),
        "snr_db": power_db(src / max(error, 1e-20)),
        "correlation": round(correlation, 7),
        "peak_ref_dbfs": power_db(max(map(abs, reference)) ** 2),
        "peak_air_dbfs": power_db(max(map(abs, received)) ** 2),
        "full_scale_ref": sum(abs(x) >= 1 for x in reference),
        "full_scale_air": sum(abs(x) >= 1 for x in received),
    }


def quality_report(payload, paths, order=ORDER):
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
    assert info == dict(codec_name="mp3", bit_rate="320000", sample_rate="48000", channels=2)
    references = {key: pcm(path) for key, path in paths.items()}
    assert all(len(ref) == 2 * SAMPLES for ref in references.values())
    received = pcm(data)
    clips, boundaries, offsets = [], [], []
    for i, key in enumerate(order):
        original = references[key]
        start = alignment(original[::2], received[::2], i * SAMPLES)
        offsets.append(start - i * SAMPLES)
        # Ignore startup buffering / partial frames, measure both channels over 2.5 seconds.
        edge = RATE // 4
        ref = original[2 * edge : 2 * (SAMPLES - edge)]
        air = received[2 * (start + edge) : 2 * (start + SAMPLES - edge)]
        row = metrics(ref, air)
        clips.append({"clip": key, "offset_samples": offsets[-1], **row})
        if i:
            join = received[2 * (start - RATE // 10) : 2 * (start + RATE // 10)]
            blocks = [join[j : j + 96] for j in range(0, len(join), 96)]
            boundaries.append(
                {
                    "shift_samples": offsets[i] - offsets[i - 1],
                    "quiet_ms": sum(max(map(abs, block)) < 10 ** (-50 / 20) for block in blocks),
                    "peak_dbfs": power_db(max(map(abs, join)) ** 2),
                }
            )
    report = {
        "format": info,
        "frames": len(data) // 960,
        "original_sha256": hashes(paths),
        "clips": clips,
        "boundaries": boundaries,
        "entire_capture_full_scale": sum(abs(x) >= 1 for x in received),
        "capture_peak_dbfs": power_db(max(map(abs, received)) ** 2),
        # A check for peaks between samples, not a standardized loudness meter.
        "capture_peak_4x_dbfs": power_db(max(map(abs, pcm(data, 4 * RATE))) ** 2),
    }
    print(json.dumps(report))
    assert all(r["correlation"] > 0.95 and r["snr_db"] > 10 for r in clips)
    assert report["entire_capture_full_scale"] == 0
    assert all(b["quiet_ms"] < 10 for b in boundaries)
    return report


def test_quality_calibration():
    rng = random.Random(12)
    ref = array("f", (rng.uniform(-0.7, 0.7) for _ in range(SAMPLES)))
    measured = array("f", (value * 0.9 for value in ref))
    shifted = array("f", [0.0] * 804) + measured
    assert alignment(ref, shifted, 0) == 804
    result = metrics(ref, measured)
    assert result["snr_db"] == pytest.approx(20, abs=0.001)
    assert result["correlation"] == pytest.approx(1, abs=1e-6)
    assert result["rms_air_dbfs"] - result["rms_ref_dbfs"] == pytest.approx(-0.915, abs=0.002)
    assert metrics([0.5, 0.0, 0.4], [1.01, 0.0, 0.4])["full_scale_air"] == 1


def test_ffmpeg_quality(tmp_path, icecast):
    paths = quality_fixtures(tmp_path)
    before = hashes(paths)
    station = StationProbe(icecast, "quality", RADIO)
    with ThreadPoolExecutor(max_workers=1) as pool:
        source = pool.submit(station.play, list(paths) * 2, paths.__getitem__)
        try:
            assert station.started.wait(timeout=5)
            with closing(HTTPConnection(HOST, icecast.port, timeout=15)) as http:
                http.request("GET", station.mount)
                with http.getresponse() as response:
                    assert response.status == 200
                    payload = response.read(CAPTURE_SECONDS * 40000)
        finally:
            station.stop_requested.set()
            source.result()
    assert len(payload) == CAPTURE_SECONDS * 40000
    report = quality_report(payload, paths)
    assert all(b["shift_samples"] == 0 for b in report["boundaries"])
    assert before == hashes(paths)
