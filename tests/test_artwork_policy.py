import struct
import zlib

import pytest

from services.worker.artwork import InvalidImage, process, variant


def _chunk(kind, payload=b""):
    return (struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", zlib.crc32(kind + payload)))


def _png(*extra, width=17, height=13):
    header = _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    pixels = (b"\x00" + b"\x12\x34\x56" * 17) * 13
    data = _chunk(b"IDAT", zlib.compress(pixels))
    return b"\x89PNG\r\n\x1a\n" + header + b"".join(extra) + data + _chunk(b"IEND")


@pytest.mark.parametrize("kind", ["avatar", "cover"])
def test_small_image_is_not_enlarged_and_metadata_is_removed(kind):
    metadata = b"acTL GPS-TEST"
    original = _png(_chunk(b"tEXt", b"Comment\x00" + metadata))
    picture = process(original, kind, content_type="image/png")
    assert (picture.width, picture.height) == (13, 13)
    assert picture.thumb == variant(picture.main, kind)
    assert b"GPS-TEST" not in picture.main + picture.thumb
    if kind == "cover":
        assert picture.jpeg == variant(picture.main, kind, jpeg=True)
        assert b"GPS-TEST" not in picture.jpeg


def test_rejects_mime_mismatch_animation_corrupt_chunks_and_excess_pixels():
    good = _png()
    with pytest.raises(InvalidImage):
        process(good, "cover", content_type="image/webp")

    bad_crc = good[:-1] + bytes([good[-1] ^ 1])
    for data in (_png(_chunk(b"acTL", struct.pack(">II", 2, 0))), bad_crc, good[:-1],
                 _png(width=20_000, height=20_000)):
        with pytest.raises(InvalidImage):
            process(data, "cover", content_type="image/png")
