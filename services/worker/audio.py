"""P0 intake. A valid input file is not a storage or moderation decision."""

import json
import os
import subprocess
import tempfile
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

from .audio_cache import AudioCache, AudioError, CachedAudio


@dataclass(frozen=True)
class InspectedAudio(CachedAudio):
    duration_seconds: float
    bitrate_kbps: int
    sample_rate: int
    channels: int
    fingerprint: str | None
    fingerprint_raw: tuple[int, ...] | None
    fingerprint_error: str | None


@dataclass(frozen=True)
class MPEGFrames:
    """The exact MPEG byte range, including the original Info/Xing and gapless data."""

    start: int
    end: int
    sample_rate: int

    def chunks(self, path: Path) -> Iterator[bytes]:
        with path.open("rb") as source:
            source.seek(self.start)
            left = self.end - self.start
            while left:
                data = source.read(min(65536, left))
                if not data:
                    raise AudioError("corrupt_audio")
                yield data
                left -= len(data)


def _run(*command: str | Path) -> bytes:
    # Never inherit the service credentials, read stdin, or log embedded tags.
    try:
        return subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            env={"PATH": os.defpath, "LC_ALL": "C"},
            check=True,
            timeout=30,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        raise AudioError("media_unavailable") from None
    except subprocess.CalledProcessError:
        raise AudioError("corrupt_audio") from None


def _syncsafe(data: bytes) -> int:
    if len(data) != 4 or max(data) > 127:
        raise AudioError("corrupt_audio")
    return sum(value << (7 * i) for i, value in enumerate(reversed(data)))


def _check_tag(file: BinaryIO, version: int, flags: int, end: int) -> None:
    if flags & 0x40:
        # A compressed v2.2 tag cannot be safely inspected here.
        if version == 2:
            raise AudioError("invalid_format")
        extended = file.read(4)
        size = _syncsafe(extended) if version == 4 else int.from_bytes(extended, "big") + 4
        if len(extended) != 4 or size < 4 or file.tell() + size - 4 > end:
            raise AudioError("corrupt_audio")
        file.seek(size - 4, os.SEEK_CUR)
    # Inspect frame IDs, never treating arbitrary bytes in pictures/titles as IDs.
    frames = 0
    while file.tell() < end:
        frames += 1
        if frames > 16384:
            raise AudioError("invalid_format")
        key = file.read(min(end - file.tell(), 3 if version == 2 else 4))
        if not key.strip(b"\0"):
            break
        if key in (b"GEO", b"GEOB"):
            raise AudioError("invalid_format")
        raw_size = file.read(3 if version == 2 else 4)
        size = _syncsafe(raw_size) if version == 4 else int.from_bytes(raw_size, "big")
        if version >= 3:
            options = file.read(2)
            if len(options) != 2 or options[1] & (0xC0 if version == 3 else 0x0C):
                raise AudioError("invalid_format")
        if size <= 0 or file.tell() + size > end:
            raise AudioError("corrupt_audio")
        file.seek(size, os.SEEK_CUR)


def _audio_start(file: BinaryIO, *, discard_id3: bool = False) -> int:
    length = os.fstat(file.fileno()).st_size
    # Bound work on deliberately nested empty tags. Never decode source art.
    for _ in range(64):
        start = file.tell()
        tag = file.read(10)
        if not tag.startswith(b"ID3"):
            # Some taggers leave zero padding *outside* the declared ID3 size.
            # Only skip contiguous zeros after a tag. Never search for a sync
            # word through foreign data or try to resync inside the audio.
            if start and discard_id3 and tag.startswith(b"\0"):
                file.seek(start)
                while block := file.read(65536):
                    zeros = len(block) - len(block.lstrip(b"\0"))
                    start += zeros
                    if zeros < len(block):
                        break
            return start
        if len(tag) < 10 or tag[3] not in (2, 3, 4):
            raise AudioError("corrupt_audio")
        version, flags = tag[3], tag[5]
        size = _syncsafe(tag[6:])
        end = start + 10 + size
        if end > length or tag[4] == 255 or flags & {2: 0x3F, 3: 0x1F, 4: 0x0F}[version]:
            raise AudioError("corrupt_audio")
        # Only the retagging path discards the entire envelope before decoding.
        # Inputs passed directly to a decoder still require frame inspection.
        if not discard_id3:
            if version < 4 and flags & 0x80:
                # v2.2/v2.3 unsynchronise the entire tag, including frame lengths.
                raw = file.read(size).replace(b"\xff\x00", b"\xff")
                _check_tag(BytesIO(raw), version, flags, len(raw))
            else:
                _check_tag(file, version, flags, end)
        file.seek(end)
        if version == 4 and flags & 16 and file.read(10) != b"3DI" + tag[3:]:
            raise AudioError("corrupt_audio")
    raise AudioError("invalid_format")


def _audio_end(file: BinaryIO, length: int) -> int:
    # Legacy tags may follow the last MPEG frame. Do not copy their contents.
    if length >= 128:
        file.seek(length - 128)
        if file.read(3) == b"TAG":
            length -= 128
    if length >= 32:
        file.seek(length - 32)
        footer = file.read(32)
        if footer[:8] == b"APETAGEX":
            size = int.from_bytes(footer[12:16], "little")
            version = int.from_bytes(footer[8:12], "little")
            if version not in (1000, 2000) or not 32 <= size <= length:
                raise AudioError("corrupt_audio")
            length -= size
            if footer[23] & 128:
                if length < 32:
                    raise AudioError("corrupt_audio")
                length -= 32
                file.seek(length)
                if file.read(16) != footer[:16]:
                    raise AudioError("corrupt_audio")
    return length


def mpeg_frames(item: CachedAudio, limits: Mapping, *, discard_id3: bool = False) -> MPEGFrames:
    """Scan MPEG-1 Layer III frames. A container average can conceal VBR."""
    rates = (44100, 48000, 32000)
    kbps = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
    rate = frames = 0
    declared = None
    with item.path.open("rb") as file:
        start = offset = _audio_start(file, discard_id3=discard_id3)
        end = item.size_bytes
        while offset < end:
            file.seek(offset)
            header = file.read(4)
            if len(header) != 4 or header[0] != 255 or header[1] & 254 != 250:
                # Only test for trailing tags at an actual MPEG frame boundary.
                if frames and offset == _audio_end(file, end):
                    end = offset
                    break
                raise AudioError("corrupt_audio" if frames else "invalid_format")
            index = header[2] >> 4
            frequency = (header[2] >> 2) & 3
            if frequency == 3 or index not in range(1, len(kbps)):
                raise AudioError("corrupt_audio")
            if rate and rate != rates[frequency]:
                raise AudioError("corrupt_audio")
            rate = rates[frequency]
            if rate not in limits["sample_rates_hz"]:
                raise AudioError("wrong_sample_rate")
            mode = header[3] >> 6
            channels = 1 if mode == 3 else 2
            if channels != limits["channels"] or mode == 2:
                raise AudioError("wrong_channels")
            padding = (header[2] >> 1) & 1
            offset += 144000 * kbps[index] // rate + padding
            if offset > end:
                raise AudioError("corrupt_audio")
            if not frames:
                # First Xing/Info frame carries metadata, not audio.
                file.seek(17 if header[3] >> 6 == 3 else 32, os.SEEK_CUR)
                if file.read(4) in (b"Info", b"Xing"):
                    if int.from_bytes(file.read(4), "big") & 1:
                        declared = int.from_bytes(file.read(4), "big")
                    frames += 1
                    continue
            if kbps[index] != limits["bitrate_kbps"]:
                raise AudioError("wrong_bitrate")
            frames += 1
    if not frames:
        raise AudioError("invalid_format")
    if declared is not None and declared != frames - 1:
        raise AudioError("corrupt_audio")
    return MPEGFrames(start, end, rate)


def _decode(path: Path, rate: int, bitrate_kbps: int) -> tuple[int, int]:
    # Force the MP3 demuxer. No playlist autodetection or network protocols.
    source = ("-protocol_whitelist", "file", "-threads", "1", "-f", "mp3", "-i", path)
    probe = _run(
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a",
        "-show_entries",
        "format=format_name:stream=codec_name,sample_rate,channels,bit_rate",
        "-of",
        "json",
        *source,
    )
    try:
        info = json.loads(probe)
        (stream,) = info["streams"]
        if (
            info["format"]["format_name"] != "mp3"
            or stream["codec_name"] != "mp3"
            or int(stream["sample_rate"]) != rate
        ):
            raise AudioError("invalid_format")
        channels = int(stream["channels"])
        nominal = int(stream["bit_rate"])
    except (TypeError, KeyError, ValueError):
        raise AudioError("invalid_format") from None
    # ffprobe can estimate bit rate, but the per-frame check above is exact.
    if round(nominal / 1000) != bitrate_kbps:
        raise AudioError("wrong_bitrate")
    # Count actual decoded PCM samples, including FFmpeg's gapless trimming.
    # format.duration often includes encoder delay and final frame padding.
    packets = _run(
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-xerror",
        "-err_detect",
        "explode",
        *source,
        "-map",
        "0:a:0",
        "-c:a",
        "pcm_s16le",
        "-f",
        "framecrc",
        "pipe:1",
    )
    samples = sum(
        int(line.split(b",")[3]) for line in packets.splitlines() if not line.startswith(b"#")
    )
    if samples <= 0:
        raise AudioError("corrupt_audio")
    return samples, channels


def _fingerprint(path: Path, duration: float) -> tuple[str | None, tuple[int, ...] | None]:
    # Stop just before EOF on short clips: fpcalc 1.5.x can report EOF as an error.
    length = max(0.01, min(120, duration - 0.05))
    command = ("fpcalc", "-json", "-format", "mp3", "-length", str(length))
    try:
        encoded = json.loads(_run(*command, path))["fingerprint"]
        raw = json.loads(_run(*command, "-raw", path))["fingerprint"]
        if isinstance(encoded, str) and encoded and isinstance(raw, list) and raw:
            return encoded, tuple(raw)
    except (TypeError, KeyError, ValueError):
        pass
    return None, None


def fingerprint_similarity(a: Sequence[int], b: Sequence[int]) -> float:
    """Aligned bit agreement, penalizing missing frames. No approval threshold."""
    if not a or not b:
        raise ValueError("missing_fingerprint")
    matched = sum(32 - (left ^ right).bit_count() for left, right in zip(a, b))
    return matched / (32 * max(len(a), len(b)))


def upload_cache() -> AudioCache:
    return AudioCache(Path(tempfile.gettempdir()) / f"zrd-audio-{os.getuid()}")


@contextmanager
def inspect_upload(
    chunks: Iterable[bytes], limits: Mapping, *, cache: AudioCache | None = None
) -> Iterator[InspectedAudio]:
    """Use a snapshot of the active uploads settings for the entire check."""
    if limits["format"] != "mp3" or limits["bitrate_mode"] != "cbr":
        raise AudioError("invalid_format")
    if cache is None:
        cache = upload_cache()
    with cache.store(chunks, limit=limits["max_file_bytes"]) as item:
        rate = mpeg_frames(item, limits).sample_rate
        samples, channels = _decode(item.path, rate, limits["bitrate_kbps"])
        if channels != limits["channels"]:
            raise AudioError("wrong_channels")
        if samples > rate * limits["max_duration_seconds"]:
            raise AudioError("too_long")
        duration = samples / rate
        encoded, raw = _fingerprint(item.path, duration)
        yield InspectedAudio(
            item.path,
            item.size_bytes,
            item.sha256,
            duration,
            limits["bitrate_kbps"],
            rate,
            channels,
            encoded,
            raw,
            "fingerprint_unavailable" if not encoded else None,
        )
