"""First-air MP3 copy. Synthetic sources only, including hostile legacy artwork."""

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from services.worker import audio
from services.worker.audio import AudioCache, AudioError
from services.worker.synthetic import write_mp3
from services.worker.tags import prepare_track


CARD = dict(title="Песня № 1", artist="Группа", genre="Рок", style="Инди",
            track_id="track-1", version_id="demo-1", private_note="not-public")


@pytest.fixture
def limits():
    return {**json.loads(Path("config/defaults.json").read_text())["uploads"],
            "max_file_bytes": 24_000_000, "max_storage_bytes": 20_000_000}


def _raw(path, rate=44100, seconds=12):
    write_mp3(path, sample_rate=rate, seconds=seconds)
    source = path.read_bytes()
    return source[10 + audio._syncsafe(source[6:10]):]


def _tag(frames):
    body = b"".join(key + len(data).to_bytes(4, "big") + b"\0\0" + data for key, data in frames)
    return b"ID3\x03\0\0" + bytes(len(body) >> n & 127 for n in (21, 14, 7, 0)) + body


def _fields(data):
    assert data[:6] == b"ID3\x03\0\0"
    end = 10 + audio._syncsafe(data[6:10])
    fields = {}
    offset = 10
    while offset < end:
        key = data[offset:offset+4].decode()
        size = int.from_bytes(data[offset+4:offset+8], "big")
        assert data[offset+8:offset+11] == b"\0\0\x01"
        value = data[offset+11:offset+10+size].decode("utf-16").rstrip("\0")
        if key == "TXXX":
            key, value = value.split("\0\ufeff")
        assert key not in fields
        fields[key] = value
        offset += size + 10
    assert offset == end
    return fields, data[end:]


@pytest.mark.parametrize("rate", [44100, 48000])
def test_heavy_source_preserves_exact_mpeg_without_art(tmp_path, limits, rate):
    raw = _raw(tmp_path / "source.mp3", rate, 480)
    legacy = _tag([(b"TIT2", b"\0obsolete"), (b"APIC", b"\0image/jpeg\0\x03\0broken")])
    tail = b"TAG" + bytes(125)
    padding = 24_000_000 - len(raw) - len(legacy) - len(tail) - 20
    source = legacy + _tag([(b"APIC", bytes(padding))]) + raw + tail
    assert len(source) == 24_000_000
    chunks = (source[i:i+65536] for i in range(0, len(source), 65536))
    cache = AudioCache(tmp_path / "cache")
    with prepare_track(chunks, limits, CARD, cache=cache) as item:
        data = item.path.read_bytes()
        fields, frames = _fields(data)
        assert frames == raw
        assert fields == {"TIT2": CARD["title"], "TPE1": CARD["artist"], "TCON": CARD["genre"],
                          "STYLE": CARD["style"], "RADIO_ZRD_TRACK_ID": "track-1",
                          "RADIO_ZRD_VERSION_ID": "demo-1"}
        assert item.source_sha256 == hashlib.sha256(source).hexdigest()
        assert item.sha256 == hashlib.sha256(data).hexdigest() != item.source_sha256
        assert item.audio_sha256 == hashlib.sha256(raw).hexdigest()
        assert item.source_size_bytes == 24_000_000
        assert item.size_bytes == len(data) <= 20_000_000
        assert item.duration_seconds == 480
        assert item.fingerprint and item.fingerprint_raw and not item.fingerprint_error
        assert (item.sample_rate, item.bitrate_kbps, item.channels) == (rate, 320, 2)
        probe = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format_tags:stream=codec_name",
            "-of", "json", item.path,
        ], timeout=15))
        assert [s["codec_name"] for s in probe["streams"]] == ["mp3"]
        tags = probe["format"]["tags"]
        assert tags["title"] == CARD["title"] and tags["artist"] == CARD["artist"]
        assert tags["RADIO_ZRD_VERSION_ID"] == CARD["version_id"]
    assert not list(cache.root.iterdir())


def test_legacy_padding_and_private_frames_are_discarded_before_decode(tmp_path, limits, monkeypatch):
    raw = _raw(tmp_path / "source.mp3")
    legacy = _tag([(b"APIC", b"old cover"), (b"PRIV", b"private data"),
                   (b"GEOB", b"untrusted object")])
    source = legacy + bytes(2048) + raw + b"TAG" + bytes(125)
    decode = audio._decode
    inputs = []

    def checked(path, *args):
        inputs.append(path.read_bytes())
        return decode(path, *args)

    monkeypatch.setattr(audio, "_decode", checked)
    with prepare_track([source[:100], source[100:]], limits, CARD) as item:
        final = item.path.read_bytes()
        assert inputs == [raw, final]
        assert _fields(final)[1] == raw and b"untrusted object" not in final
        assert item.audio_sha256 == hashlib.sha256(raw).hexdigest()


def test_padding_cannot_hide_foreign_or_invalid_audio(tmp_path, limits):
    raw = _raw(tmp_path / "source.mp3")
    tag = _tag([(b"PRIV", b"obsolete")])
    prefix = tag + bytes(2048)
    wrong_rate = bytearray(raw)
    wrong_rate[raw.index(b"\xff\xfb", 3000) + 2] = 0xD0
    for data, code in (
        (bytes(2048) + raw, "invalid_format"),
        (prefix, "invalid_format"),
        (prefix + b"RIFF" + raw, "invalid_format"),
        (prefix + raw[:3000] + bytes(2048) + raw[3000:], "corrupt_audio"),
        (prefix + wrong_rate, "wrong_bitrate"),
        (tag[:6] + b"\x7f" * 4 + raw, "corrupt_audio"),
        (tag[:6] + b"\x80" * 4 + raw, "corrupt_audio"),
        (b"ID3\x04\x00\x10" + bytes(4) + bytes(2048) + raw, "corrupt_audio"),
    ):
        with pytest.raises(AudioError, match=code):
            with prepare_track([data], limits, CARD):
                pytest.fail()


def test_idempotent_retag_and_legacy_ape_removal(tmp_path, limits):
    raw = _raw(tmp_path / "source.mp3")
    ape = b"APETAGEX" + (2000).to_bytes(4, "little") + (32).to_bytes(4, "little") + bytes(16)
    with prepare_track([raw + ape], limits, CARD) as first:
        original = first.path.read_bytes()
    with prepare_track([original], limits, CARD) as second:
        assert first.sha256 == second.sha256 == second.source_sha256
        assert second.path.read_bytes() == original
    with prepare_track([original], limits, dict(CARD, title="Исправлено")) as amended:
        assert first.sha256 != amended.sha256
        assert amended.audio_sha256 == first.audio_sha256 and amended.fingerprint == first.fingerprint
        assert _fields(amended.path.read_bytes())[1] == raw


def test_input_and_storage_limits_are_independent(tmp_path, limits):
    raw = _raw(tmp_path / "source.mp3")
    cache = AudioCache(tmp_path / "cache")
    for data, patch, code in [
        (raw, {"max_file_bytes": len(raw) - 1}, "too_large"),
        (raw, {"max_storage_bytes": len(raw)}, "storage_too_large"),
        (raw, {"max_duration_seconds": 11}, "too_long"),
        (raw[:-1], {}, "corrupt_audio"),
    ]:
        with pytest.raises(AudioError, match=code):
            with prepare_track([data], {**limits, **patch}, CARD, cache=cache):
                pytest.fail()
        assert not list(cache.root.iterdir())


@pytest.mark.parametrize("value", ["", None, "A\0B", "token=do-not-export",
                                   "https://api.telegram.org/file", "123456:" + "a"*30])
def test_unsafe_public_text_fails_before_ingestion(limits, value):
    with pytest.raises(AudioError, match="invalid_metadata"):
        with prepare_track([], limits, dict(CARD, title=value)):
            pytest.fail()


def test_failed_fingerprint_or_changed_recording_cannot_be_published(tmp_path, limits, monkeypatch):
    raw = _raw(tmp_path / "source.mp3")
    cache = AudioCache(tmp_path / "cache")
    for results, code in [([(None, None)], "fingerprint_unavailable"),
                          ([("one", (1,)), ("other", (2,))], "audio_changed")]:
        monkeypatch.setattr(audio, "_fingerprint", lambda *_: results.pop(0))
        with pytest.raises(AudioError, match=code):
            with prepare_track([raw], limits, CARD, cache=cache):
                pytest.fail()
        assert not list(cache.root.iterdir())
