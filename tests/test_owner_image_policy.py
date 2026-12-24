import base64
import random
import struct
import zlib

from sqlalchemy import text

from tests.test_api import CONFIG, URL, login
from tests.test_artwork_policy import _chunk
from tests.test_live_uploads import AUTHOR, UPLOAD, live  # noqa: F401
from tests.test_studio import probe, studio  # noqa: F401


def _image():
    side = 450
    random_bytes = random.Random(42)
    pixels = b"".join(b"\0" + random_bytes.randbytes(side * 3) for _ in range(side))
    header = _chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0))
    return b"\x89PNG\r\n\x1a\n" + header + _chunk(b"IDAT", zlib.compress(pixels)) + _chunk(b"IEND")


def test_owner_policy_is_revisioned_and_applied_to_actual_uploads(studio, engine):  # noqa: F811
    api = studio.api
    owner, author = login(api), login(api, AUTHOR)
    options_url = URL + "/studio/images/options"
    image_url = URL + "/studio/images/cover"

    # Emulate a production revision stored before the image configuration existed.
    with engine.begin() as db:
        db.execute(text("""
            WITH legacy AS (
              INSERT INTO config_versions(revision,settings,previous_id,change_reason)
              SELECT 2, settings-'images', id, 'Historical config' FROM config_versions
              WHERE revision=1 RETURNING id
            ) UPDATE config_head SET current_id=(SELECT id FROM legacy)
        """))
    before = api.get(CONFIG, headers=owner).json()
    assert before["values"]["images.max_input_bytes"] == 10_000_000
    assert api.get(options_url, headers=author).json()["cover_pixels"] == 800

    def patch(changes, headers=owner):
        body = {"expected_revision": 2, "reason": "Image policy", "patch": changes}
        return api.patch(CONFIG, headers=headers, json=body)

    for bad in ({"images.cover_bytes": 150_001}, {"images.max_input_bytes": 31_999},
                {"images.avatar_pixels": True}, {"images.avatar_pixels": 512.5},
                {"images.cover_thumb_pixels": 1}, {"images.cover_pixels": 129}):
        assert patch(bad).status_code == 422
    policy = {
        "images.max_input_bytes": 1_000_000,
        "images.cover_pixels": 320, "images.cover_bytes": 1024,
        "images.cover_thumb_pixels": 128, "images.cover_thumb_bytes": 1024,
    }
    assert patch(policy, author).status_code == 403
    saved = patch(policy)
    assert saved.status_code == 200 and saved.json()["revision"] == 3
    assert api.get(options_url, headers=author).json() == {
        "max_input_bytes": 1_000_000, "cover_pixels": 320, "avatar_pixels": 512, "profile_pixels": 1200,
        "project_pixels": 1280,
    }
    assert api.get(UPLOAD + "/options", headers=author).json()["max_image_bytes"] == 1_000_000

    headers = {**author, "content-type": "image/png"}
    assert api.put(image_url, headers=headers, content=bytes(1_000_001)).status_code == 413
    receipt = api.put(image_url, headers=headers, content=_image())
    assert receipt.status_code == 200, receipt.text
    metadata = receipt.json()
    assert 0 < metadata["width"] == metadata["height"] < 320
    assert metadata["size"] <= 1024 and metadata["thumb_size"] <= 1024
    stored_url = URL + "/studio/images/" + metadata["id"]
    for variant, max_pixels in (("", 128), ("?large=true", 320)):
        result = api.get(stored_url + variant, headers=author)
        data = base64.b64decode(result.json()["webp"])
        stream = probe(data)["streams"][0]
        assert 0 < stream["width"] == stream["height"] <= max_pixels
        assert len(data) <= 1024

    rollback = api.post(CONFIG + "/rollback", headers=owner, json={
        "expected_revision": 3, "revision": 2, "reason": "Restore image policy",
    })
    assert rollback.status_code == 200 and rollback.json()["revision"] == 4
    assert api.get(CONFIG, headers=owner).json()["values"] == before["values"]
    assert api.get(stored_url, headers=author).status_code == 200
