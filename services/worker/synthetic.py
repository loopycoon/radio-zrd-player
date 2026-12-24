"""Reproducible, generated test material only. No imports from a music library."""

import subprocess
from pathlib import Path


def _syncsafe(value: int) -> bytes:
    if not 0 <= value < 2**28:
        raise ValueError("invalid_tag_length")
    return bytes((value >> shift) & 127 for shift in (21, 14, 7, 0))


def write_mp3(
    path: Path,
    *,
    seconds: float = 12,
    sample_rate: int = 44100,
    channels: int = 2,
    bitrate: int = 320,
    size_bytes: int | None = None,
    frequency: int = 440,
) -> None:
    """Create a frequency-modulated tone and a real ID3v2.4 tag with optional padding."""
    tone = f"0.15*sin(2*PI*{frequency}*t+90*sin(5*t))"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-n",
            "-f",
            "lavfi",
            "-i",
            f"aevalsrc={tone}:s={sample_rate}:d={seconds}",
            "-ac",
            str(channels),
            "-c:a",
            "libmp3lame",
            "-b:a",
            f"{bitrate}k",
            "-id3v2_version",
            "0",
            "-map_metadata",
            "-1",
            "-bitexact",
            "-f",
            "mp3",
            path,
        ],
        check=True,
        timeout=60,
    )
    body = path.read_bytes()
    title = b"\x03RADIO ZRD synthetic"
    frame = b"TIT2" + _syncsafe(len(title)) + b"\x00\x00" + title
    tag_size = len(frame) if size_bytes is None else size_bytes - len(body) - 10
    if tag_size < len(frame):
        raise ValueError("size_too_small")
    header = b"ID3\x04\x00\x00" + _syncsafe(tag_size)
    with path.open("wb") as file:
        file.write(header)
        file.write(frame)
        file.write(bytes(tag_size - len(frame)))
        file.write(body)
