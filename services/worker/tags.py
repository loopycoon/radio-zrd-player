"""First broadcast. Rebuild public ID3v2.3 text without encoding any audio."""

import hashlib
import re
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import chain, zip_longest
from urllib.parse import quote, unquote

from .audio import AudioCache, AudioError, InspectedAudio, inspect_upload, mpeg_frames, upload_cache


@dataclass(frozen=True)
class PreparedTrack(InspectedAudio):
    source_sha256: str
    audio_sha256: str
    source_size_bytes: int


_PRIVATE = re.compile(
    r"(?i)(?:bot)?[0-9]{5,}:[a-z0-9_-]{20,}|api\.telegram\.org|bearer\s+|"
    r"(?:token|initdata|tgwebappdata|authorization|signature|api[_-]?key|password|secret)\s*[:=]"
)
_PRIVATE_TELEGRAM = re.compile(
    r"(?i)(?<![\w.-])(?:"
    r"(?:www\.)?(?:t\.me|telegram\.(?:me|dog))\.?(?::[0-9]+)?/"
    r"(?:\+|(?:joinchat|c|addlist|contact)/)"
    r"|tg:(?://)?(?:(?:join|privatepost|addlist|contact)\?|resolve\?(?:[^#\s]*&)?phone=))"
)


def has_private_telegram_link(value: str) -> bool:
    """Detect private Telegram links in URLs, free text and encoded query values."""
    return bool(_PRIVATE_TELEGRAM.search(unquote(unquote(value))))


def _text(value):
    if (not isinstance(value, str) or not value.strip() or len(value) > 4096
            or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in value)
            or _PRIVATE.search(unquote(unquote(value))) or has_private_telegram_link(value)):
        raise AudioError("invalid_metadata")
    try:
        return b"\xff\xfe" + value.encode("utf-16-le") + b"\x00\x00"
    except UnicodeError:
        raise AudioError("invalid_metadata") from None


def _append_frame(frames, name, data):
    # ID3v2.3 frame lengths use ordinary big endian. Only the tag is syncsafe.
    frames.extend(name + len(data).to_bytes(4, "big") + b"\0\0" + data)


# Explicit allowlist shared by the writer and the independent readback check.
# Never copy legacy tags, private card fields or a Telegram receipt into the MP3.
TEXT_FRAMES = (
    ("title", "TIT2"), ("artist", "TPE1"), ("genre", "TCON"),
    ("style", "STYLE"), ("track_id", "RADIO_ZRD_TRACK_ID"),
    ("version_id", "RADIO_ZRD_VERSION_ID"), ("composer", "TCOM"),
    ("lyricist", "TEXT"), ("bpm", "TBPM"), ("key", "TKEY"), ("album", "TALB"),
    ("city", "CITY"), ("release_status", "RELEASE_STATUS"), ("release_date", "RELEASE_DATE"),
    ("instrumental", "INSTRUMENTAL"), ("tags", "KEYWORDS"), ("description", "DESCRIPTION"),
    ("links", "ARTIST_LINKS"), ("bpm_exact", "BPM_EXACT"), ("camelot", "CAMELOT_KEY"),
    ("key_manual", "MANUAL_KEY"), ("version_label", "VERSION_LABEL"),
    ("collective", "TPE2"), ("remix", "TPE4"), ("label", "TPUB"),
    ("subgenres", "SUBGENRES"), ("vocalists", "VOCALISTS"),
)
LINK_FRAMES = (
    ("composer_links", "COMPOSER_LINKS"), ("lyricist_links", "LYRICIST_LINKS"),
    ("performer_links", "ARTIST_LINKS"),
)
MAX_ID3_PAYLOAD = 512_000


def _tag(metadata, cover_jpeg=None, *, allow_missing_genre_style=False):
    frames = bytearray()
    required = {"title", "artist", "track_id", "version_id"}
    if not allow_missing_genre_style:
        required.update(("genre", "style"))
    for key, name in TEXT_FRAMES:
        if key not in required and not metadata.get(key):
            continue
        value = _text(metadata.get(key))
        if len(name) == 4 and name.startswith("T"):
            frame = name.encode("ascii")
        else:
            frame = b"TXXX"
            value = _text(name) + value
        _append_frame(frames, frame, b"\x01" + value)
    for field, role in LINK_FRAMES:
        for label, url in metadata.get(field, ()):
            _text(url)
            if not url.startswith("https://"):
                raise AudioError("invalid_metadata")
            # WXXX uses the declared encoding only for its description, not for the URL.
            address = quote(url, safe=":/?#[]@!$&'()*+,;=%").encode("ascii")
            _append_frame(frames, b"WXXX", b"\x01" + _text(f"{role}: {label}") + address)
    if cover_jpeg is not None:
        if (not isinstance(cover_jpeg, bytes) or not 100 <= len(cover_jpeg) <= 180_000
                or not cover_jpeg.startswith(b"\xff\xd8\xff") or not cover_jpeg.endswith(b"\xff\xd9")):
            raise AudioError("invalid_cover")
        picture = b"\x00image/jpeg\x00\x03\x00" + cover_jpeg
        _append_frame(frames, b"APIC", picture)
    if len(frames) > MAX_ID3_PAYLOAD:
        raise AudioError("invalid_metadata")
    size = bytes((len(frames) >> shift) & 127 for shift in (21, 14, 7, 0))
    return b"ID3\x03\x00\x00" + size + frames


@contextmanager
def prepare_track(chunks: Iterable[bytes], limits: Mapping, metadata: Mapping, cover_jpeg=None,
                  *, cache: AudioCache | None = None,
                  allow_missing_genre_style: bool = False) -> Iterator[PreparedTrack]:
    """Lease the final file only after independent checks of raw and tagged MPEG."""
    if (limits["format"] != "mp3" or limits["bitrate_mode"] != "cbr"
            or limits["bitrate_kbps"] != 320 or limits["channels"] != 2):
        raise AudioError("invalid_format")
    settings = {**limits, "max_file_bytes": min(limits["max_file_bytes"], 24_000_000),
                "max_duration_seconds": min(limits["max_duration_seconds"], 480),
                "sample_rates_hz": set(limits["sample_rates_hz"]) & {44100, 48000}}
    storage = min(limits.get("max_storage_bytes", 20_000_000), 20_000_000)
    cache = cache or upload_cache()
    tag = _tag(metadata, cover_jpeg, allow_missing_genre_style=allow_missing_genre_style)
    with cache.store(chunks, limit=settings["max_file_bytes"]) as source:
        frames = mpeg_frames(source, settings, discard_id3=True)
        # Untrusted pictures and source metadata never enter a decoder.
        with inspect_upload(frames.chunks(source.path), settings, cache=cache) as raw:
            if not raw.fingerprint or not raw.fingerprint_raw:
                raise AudioError("fingerprint_unavailable")
            if raw.size_bytes + len(tag) > storage:
                raise AudioError("storage_too_large")
        output = chain((tag,), frames.chunks(source.path))
        with inspect_upload(output, {**settings, "max_file_bytes": storage}, cache=cache) as final:
            checked = mpeg_frames(final, settings)
            digest = hashlib.sha256()
            for original, block in zip_longest(frames.chunks(source.path), checked.chunks(final.path)):
                if original != block:
                    raise AudioError("audio_changed")
                digest.update(block)
            if not final.fingerprint or not final.fingerprint_raw:
                raise AudioError("fingerprint_unavailable")
            if (checked.start != len(tag) or checked.end != final.size_bytes
                    or digest.hexdigest() != raw.sha256 or raw.fingerprint != final.fingerprint
                    or raw.fingerprint_raw != final.fingerprint_raw
                    or raw.duration_seconds != final.duration_seconds):
                raise AudioError("audio_changed")
            yield PreparedTrack(**vars(final), source_sha256=source.sha256,
                                audio_sha256=raw.sha256, source_size_bytes=source.size_bytes)
