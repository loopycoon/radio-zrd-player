"""Static image decoding. All outputs are fresh encodes, never the supplied container."""
from dataclasses import dataclass
from functools import lru_cache
import subprocess
from zlib import crc32

MAX_IMAGE = 10_000_000
IMAGE_CODECS = {"image/jpeg": "mjpeg", "image/png": "png", "image/webp": "webp"}
# Each preset contains the maximum side and bytes for the display image and thumbnail.
IMAGE_LIMITS = {
    "avatar": ((512, 80_000), (128, 15_000)),
    "cover": ((800, 150_000), (256, 35_000)),
    "profile": ((1200, 180_000), (320, 35_000)),
    "project": ((1280, 200_000), (480, 45_000)),
}
APIC_LIMIT = (640, 180_000)


class InvalidImage(ValueError):
    pass


@dataclass(frozen=True)
class Picture:
    main: bytes
    thumb: bytes
    jpeg: bytes | None
    width: int
    height: int


@dataclass(frozen=True)
class PicturePolicy:
    input_bytes: int
    main: tuple[int, int]
    thumb: tuple[int, int]


def starter_policy(kind):
    main, thumb = IMAGE_LIMITS[kind]
    return PicturePolicy(MAX_IMAGE, main, thumb)


def _static_png(raw):
    offset = 8
    while offset + 12 <= len(raw):
        size = int.from_bytes(raw[offset:offset+4], "big")
        kind = raw[offset+4:offset+8]
        end = offset + 8 + size
        if end + 4 > len(raw) or kind in (b"acTL", b"fcTL", b"fdAT"):
            return False
        if offset == 8 and (kind != b"IHDR" or size != 13):
            return False
        if crc32(memoryview(raw)[offset+4:end]) != int.from_bytes(raw[end:end+4], "big"):
            return False
        if kind == b"IEND":
            return size == 0 and end + 4 == len(raw)
        offset = end + 4
    return False


def _static_webp(raw):
    if raw[8:12] != b"WEBP" or int.from_bytes(raw[4:8], "little") != len(raw) - 8:
        return False
    offset = 12
    while offset + 8 <= len(raw):
        kind = raw[offset:offset+4]
        size = int.from_bytes(raw[offset+4:offset+8], "little")
        end = offset + 8 + size + size % 2
        if end > len(raw) or kind in (b"ANIM", b"ANMF"):
            return False
        if kind == b"VP8X" and (size != 10 or raw[offset+8] & 2):
            return False
        offset = end
    return len(raw) > 12 and offset == len(raw)


def _codec(raw):
    if not 0 < len(raw) <= MAX_IMAGE:
        raise InvalidImage
    if raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9"):
        return "mjpeg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n") and _static_png(raw):
        return "png"
    if raw.startswith(b"RIFF") and _static_webp(raw):
        return "webp"
    raise InvalidImage


def _encode(raw, codec, side, limit, jpeg=False, aspect=1):
    qualities = [3, 5, 8, 12, 18, 26] if jpeg else [88, 79, 67, 53, 38, 22, 10]
    for quality in qualities:
        result = _encode_at(raw, codec, side, quality, jpeg, aspect)
        if len(result) <= limit:
            return result
    # A byte budget can be smaller than even a low-quality full-size image.
    while side > 16:
        side = max(16, side * 2 // 3)
        result = _encode_at(raw, codec, side, qualities[-1], jpeg, aspect)
        if len(result) <= limit:
            return result
    raise InvalidImage


def _encode_at(raw, codec, side, quality, jpeg, aspect):
    # Fixed codecs and stdin only. No filenames, playlist demuxer or network protocols.
    if aspect is None:
        filters = (f"scale=min(iw\\,{side}):min(ih\\,{side}):flags=lanczos:"
                   "force_original_aspect_ratio=decrease,setsar=1")
    else:
        crop_height = f"min(trunc(iw/{aspect})\\,ih)"
        scale_height = f"min(ih\\,{side // aspect})"
        filters = (f"crop={aspect}*{crop_height}:{crop_height}:exact=1,"
                   f"scale={aspect}*{scale_height}:{scale_height}:flags=lanczos,setsar=1")
    base = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-xerror", "-nostdin",
            "-max_alloc", "100000000", "-protocol_whitelist", "pipe", "-f", "image2pipe",
            "-threads", "1", "-max_pixels", "25000000", "-c:v", codec, "-i", "pipe:0",
            "-threads", "1", "-filter_threads", "1", "-map", "0:v:0", "-map_metadata", "-1",
            "-vf", filters,
            "-frames:v", "1", "-an", "-flags:v", "+bitexact", "-fflags", "+bitexact"]
    options = (["-pix_fmt", "yuvj420p", "-c:v", "mjpeg", "-q:v", str(quality)] if jpeg else
               ["-pix_fmt", "yuv420p", "-c:v", "libwebp", "-quality", str(quality)])
    try:
        result = subprocess.run([*base, *options, "-f", "image2pipe", "pipe:1"],
                                input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=9, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        raise InvalidImage from None
    if _codec(result) != ("mjpeg" if jpeg else "webp"):
        raise InvalidImage
    return result


def _dimensions(main, max_side, aspect):
    # Read dimensions from the encoded document used for the storage receipt.
    command = ["ffprobe", "-v", "error", "-protocol_whitelist", "pipe", "-f", "webp_pipe",
               "-select_streams", "v:0", "-show_entries", "stream=width,height",
               "-of", "csv=p=0", "-i", "pipe:0"]
    try:
        output = subprocess.run(command, input=main, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=9, check=True).stdout
        width, height = map(int, output.strip().split(b","))
    except (OSError, ValueError, subprocess.SubprocessError):
        raise InvalidImage from None
    if (not 0 < min(width, height) <= max(width, height) <= max_side
            or (aspect is not None and width != height * aspect)):
        raise InvalidImage
    return width, height


def _picture(raw, codec, kind, policy):
    aspect = {"profile":2, "project":None}.get(kind, 1)
    main = _encode(raw, codec, *policy.main, aspect=aspect)
    width, height = _dimensions(main, policy.main[0], aspect)
    thumb = _encode(main, "webp", *policy.thumb, aspect=aspect)
    jpeg = _encode(main, "webp", *APIC_LIMIT, jpeg=True) if kind == "cover" else None
    return Picture(main, thumb, jpeg, width, height)


def process(raw, kind, *, content_type=None, policy=None):
    if kind not in IMAGE_LIMITS:
        raise InvalidImage
    policy = policy or starter_policy(kind)
    if not 0 < len(raw) <= policy.input_bytes:
        raise InvalidImage
    codec = _codec(raw)
    if content_type is not None and IMAGE_CODECS.get(content_type) != codec:
        raise InvalidImage
    return _picture(raw, codec, kind, policy)


def variant(main, kind, *, jpeg=False, policy=None):
    """Derive a thumbnail or APIC from the verified optimized Telegram document."""
    if _codec(main) != "webp" or kind not in IMAGE_LIMITS or (jpeg and kind != "cover"):
        raise InvalidImage
    limit = APIC_LIMIT if jpeg else (policy or starter_policy(kind)).thumb
    return _encode(main, "webp", *limit, jpeg=jpeg, aspect={"profile":2, "project":None}.get(kind, 1))


@lru_cache(maxsize=8)
def standard(policy=None):
    """Local ZRD monogram for artists explicitly choosing the house cover."""
    letters = (("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
               ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
               ("11110", "10001", "10001", "10001", "10001", "10001", "11110"))
    raster = bytearray(b"P6\n600 600\n255\n")
    for y in range(600):
        for x in range(600):
            col, row = (x-96)//24, (y-216)//24
            filled = (0 <= col < 17 and col % 6 < 5 and 0 <= row < 7
                      and letters[col//6][row][col % 6] == "1")
            raster += b"\xb9\xf6\x4a" if filled else b"\x19\x1b\x1d"
    return _picture(raster, "ppm", "cover", policy or starter_policy("cover"))
