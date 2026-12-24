"""P0-B / T04, T06, T07, T12. Only locally synthesized samples are used."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from time import perf_counter

import pytest

from services.worker import audio
from services.worker.audio import AudioCache, AudioError, fingerprint_similarity, inspect_upload
from services.worker.synthetic import write_mp3


@pytest.fixture
def limits():
    return json.loads(Path("config/defaults.json").read_text())["uploads"]


@pytest.fixture
def cache(tmp_path):
    return AudioCache(tmp_path / "cache")


@pytest.fixture(scope="module")
def valid(tmp_path_factory):
    path = tmp_path_factory.mktemp("synthetic") / "track.mp3"
    write_mp3(path)
    return path.read_bytes()


@pytest.mark.parametrize(
    "seconds,size,reason",
    [
        (480, None, None),
        (480, 20_000_000, None),
        (480, 20_000_001, None),
        (480, 24_000_001, "too_large"),
        (480.001, None, "too_long"),
        (481, None, "too_long"),
    ],
)
def test_t04_boundaries(tmp_path, limits, cache, seconds, size, reason):
    # Intake includes disposable source art. The final Telegram ceiling is tested separately.
    limits["max_file_bytes"] = 24_000_000
    path = tmp_path / "tone.mp3"
    write_mp3(path, seconds=seconds, size_bytes=size)
    if size:
        assert path.stat().st_size == size
    with path.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    start = perf_counter()
    result = None
    with path.open("rb") as file:
        try:
            with inspect_upload(iter(lambda: file.read(65536), b""), limits, cache=cache) as item:
                assert item.duration_seconds == seconds
                assert item.size_bytes == path.stat().st_size
                assert item.sha256 == digest
                assert item.fingerprint and item.fingerprint_raw and not item.fingerprint_error
                assert item.sample_rate == 44100
                assert item.bitrate_kbps == 320
                assert item.channels == 2
        except AudioError as error:
            result = error.code
    print(seconds, path.stat().st_size, result or "ok", digest, round(perf_counter() - start, 3))
    assert result == reason
    assert not list(cache.root.iterdir())


def test_owner_limits_and_fail_fast(valid, limits, cache):
    def chunks():
        yield valid
        pytest.fail("ingestion read past the first oversize chunk")

    with pytest.raises(AudioError, match="too_large"):
        with inspect_upload(chunks(), {**limits, "max_file_bytes": len(valid) - 1}, cache=cache):
            pytest.fail()
    with pytest.raises(AudioError, match="too_long"):
        with inspect_upload([valid], {**limits, "max_duration_seconds": 11}, cache=cache):
            pytest.fail()
    assert not list(cache.root.iterdir())


@pytest.mark.parametrize(
    "opts,reason",
    [
        (["-f", "wav"], "invalid_format"),
        (["-f", "flac"], "invalid_format"),
        (["-b:a", "192k", "-f", "mp3"], "wrong_bitrate"),
        (["-b:a", "256k", "-f", "mp3"], "wrong_bitrate"),
        (["-q:a", "2", "-f", "mp3"], "wrong_bitrate"),
    ],
)
def test_t04_content_not_name(tmp_path, cache, limits, opts, reason):
    path = tmp_path / "renamed.mp3"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=2", "-ac", "2", *opts, path],
        check=True,
        timeout=10,
    )
    with pytest.raises(AudioError, match=reason):
        with inspect_upload([path.read_bytes()], limits, cache=cache):
            pytest.fail()
    assert not list(cache.root.iterdir())


def test_no_partial_or_injected_audio(valid, limits, cache):
    for data in (
        b"",
        b"#EXTM3U\nhttps://example.invalid/audio.mp3",
        b"ID3",
        valid[:-1],
        valid + b"extra",
        valid[:4096] + b"junk" + valid[4096:],
        valid.replace(b"TIT2", b"GEOB", 1),
    ):
        with pytest.raises(AudioError, match="invalid_format|corrupt_audio"):
            with inspect_upload([data], limits, cache=cache):
                pytest.fail()
        assert not list(cache.root.iterdir())


def test_detect_interior_wrong_bitrate(valid, limits):
    # Keep both the initial frame and its Info header intact.
    data = bytearray(valid)
    offset = data.index(b"\xff\xfb", 3000)
    data[offset + 2] = 0xD0  # 256 kbit/s
    with pytest.raises(AudioError, match="wrong_bitrate"):
        with inspect_upload([data], limits):
            pytest.fail()


@pytest.mark.parametrize("rate", [44100, 48000])
def test_stereo_sample_rates(tmp_path, limits, rate):
    path = tmp_path / "extra.mp3"
    write_mp3(path, sample_rate=rate)
    with inspect_upload([path.read_bytes()], limits) as item:
        assert (item.sample_rate, item.channels) == (rate, 2)
        assert item.duration_seconds == 12


@pytest.mark.parametrize(
    "rate,channels,reason", [(32000, 2, "wrong_sample_rate"), (44100, 1, "wrong_channels")]
)
def test_reject_unsupported_sources(tmp_path, limits, rate, channels, reason):
    path = tmp_path / "extra.mp3"
    write_mp3(path, sample_rate=rate, channels=channels)
    with pytest.raises(AudioError, match=reason):
        with inspect_upload([path.read_bytes()], limits):
            pytest.fail()


def test_t06_same_recording_other_encode_and_unrelated(valid, tmp_path, limits):
    def check(data):
        with inspect_upload([data], limits) as item:
            assert item.path.read_bytes() == data
            assert item.sha256 == hashlib.sha256(data).hexdigest()
            assert item.fingerprint_raw and item.fingerprint
            return item

    baseline = check(valid)
    assert baseline.sha256 == check(valid).sha256
    similar_path, other_path = tmp_path / "same.mp3", tmp_path / "other.mp3"
    write_mp3(similar_path, sample_rate=48000)
    write_mp3(other_path, frequency=870)
    similar = check(similar_path.read_bytes())
    other = check(other_path.read_bytes())
    assert baseline.sha256 != similar.sha256
    raw = baseline.fingerprint_raw
    assert fingerprint_similarity(raw, raw) == 1
    same_score = fingerprint_similarity(raw, similar.fingerprint_raw)
    other_score = fingerprint_similarity(raw, other.fingerprint_raw)
    print("Chromaprint", same_score, other_score)
    assert same_score > other_score
    with pytest.raises(ValueError):
        fingerprint_similarity(raw, [])


def test_t06_fpcalc_unavailable(valid, monkeypatch, limits):
    original = audio._run

    def offline(*command):
        if command[0] == "fpcalc":
            raise AudioError("media_unavailable")
        return original(*command)

    monkeypatch.setattr(audio, "_run", offline)
    with inspect_upload([valid], limits) as item:
        assert item.fingerprint is item.fingerprint_raw is None
        assert item.fingerprint_error == "fingerprint_unavailable"


def test_t07_hash_and_cancel(cache):
    payload = b"synthetic"
    with pytest.raises(AudioError, match="checksum_mismatch"):
        with cache.store([payload], limit=10, expected_sha256="a" * 64):
            pytest.fail()

    def interrupted():
        yield payload
        raise ConnectionError

    with pytest.raises(ConnectionError):
        with cache.store(interrupted(), limit=10):
            pytest.fail()
    with pytest.raises(RuntimeError):
        with cache.store(
            [payload], limit=10, expected_sha256=hashlib.sha256(payload).hexdigest()
        ) as item:
            assert item.path.read_bytes() == payload
            assert item.path.stat().st_mode & 0o777 == 0o600
            raise RuntimeError
    assert not list(cache.root.iterdir())


def test_t12_expiry_restart_and_capacity(tmp_path):
    cache = AudioCache(tmp_path, ttl_seconds=60, max_bytes=8)
    untouched = tmp_path / "unrelated.mp3"
    untouched.write_bytes(b"other")
    orphan = tmp_path / ("zrd-" + "0" * 32 + ".part")
    orphan.write_bytes(b"x")
    assert cache.cleanup() == 0
    os.utime(orphan, (0, 0))
    assert cache.cleanup() == 1
    with cache.store([b"1234"], limit=8) as item:
        os.utime(item.path, (0, 0))
        assert cache.cleanup() == 0
        orphan.write_bytes(b"x")
        other = AudioCache(tmp_path, max_bytes=8)
        assert not orphan.exists()
        assert item.path.exists()
        with pytest.raises(AudioError, match="cache_full"):
            with other.store([b"1234", b"5"], limit=8):
                pytest.fail()
        assert item.path.read_bytes() == b"1234"
    assert list(tmp_path.iterdir()) == [untouched]


def test_t12_worker_abort_releases_lease(tmp_path):
    child = """
import os
import sys
from pathlib import Path
from services.worker.audio import AudioCache

cache = AudioCache(Path(sys.argv[1]))
with cache.store([b"synthetic"], limit=9):
    os._exit(42)
"""
    proc = subprocess.run([sys.executable, "-c", child, tmp_path], timeout=10)
    assert proc.returncode == 42
    assert len(list(tmp_path.glob("zrd-*.mp3"))) == 1
    AudioCache(tmp_path)
    assert not list(tmp_path.iterdir())
