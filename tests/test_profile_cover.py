import base64
import subprocess

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from services.worker.artwork import process
from tests.test_api import URL, login
from tests.test_live_uploads import AUTHOR, live  # noqa: F401
from tests.test_studio import image, probe, studio  # noqa: F401


def _sample(dimensions):
    return subprocess.check_output([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={dimensions}",
        "-frames:v", "1", "-threads", "1", "-c:v", "png", "-f", "image2pipe", "pipe:1",
    ], timeout=15)


def test_profile_cover_bounds_and_aspect_without_upscaling():
    for dimensions, expected in (("1610x900", (1200, 600)), ("105x121", (104, 52))):
        art = process(_sample(dimensions), "profile", content_type="image/png")
        assert (art.width, art.height) == expected
        assert art.jpeg is None and len(art.main) <= 180_000 and len(art.thumb) <= 35_000
        thumb = probe(art.thumb)["streams"][0]
        assert thumb["width"] == thumb["height"] * 2
        assert thumb["width"] <= min(320, art.width)


def test_profile_cover_upload_privacy_update_and_unlink(studio, api, engine):  # noqa: F811
    # Exercise the cover guard independently of directory19's own retention guard.
    with engine.begin() as db:
        db.execute(text("SET LOCAL search_path = zrd_extensions"))
        cfg = Config()
        cfg.set_main_option("script_location", "migrations")
        cfg.set_main_option("version_locations", "migrations/extensions")
        cfg.attributes["connection"] = db
        command.downgrade(cfg, "edits18")
    api.app.state.studio_artwork.pool = studio.api.app.state.studio_artwork.pool
    author, visitor, owner = login(api, AUTHOR), login(api, 901), login(api)
    endpoint = URL + "/studio/profile"
    image_path = URL + "/studio/images/"
    upload = api.put(image_path+"profile", headers={**author, "content-type":"image/png"},
                     content=_sample("101x99"))
    assert upload.status_code == 200 and upload.json()["width"] == 100
    cover = upload.json()["id"]
    cover_url = image_path + cover
    with engine.connect() as db:
        assert db.scalar(text("SELECT 1 FROM zrd_extensions.artwork WHERE id=:id"), {"id": cover}) is None
        assert db.scalar(text("SELECT 1 FROM zrd_extensions.profile_artwork WHERE id=:id"), {"id": cover}) == 1
    assert api.get(cover_url).status_code == 401
    assert api.get(cover_url, headers=visitor).status_code == 404
    assert api.get(cover_url, headers=owner).status_code == 404
    own = api.get(cover_url + "?large=true", headers=author)
    image_data = base64.b64decode(own.json()["webp"])
    assert probe(image_data)["streams"][0]["height"] == 50

    profile = {"name":"Independent artist", "profile_cover":cover}
    assert api.put(endpoint, headers=visitor, json=profile).status_code == 422
    avatar = image(api, author, "avatar", image_data)
    assert api.put(endpoint, headers=author, json={**profile, "profile_cover":avatar}).status_code == 422
    assert api.put(endpoint, headers=author, json=profile).status_code == 200
    artist = api.get(URL + "/music/me", headers=author).json()["artist_id"]
    artist_url = URL + "/music/artists/" + artist
    public = api.get(artist_url, headers=visitor)
    assert public.json()["profile"]["profile_cover"] is None
    assert api.get(cover_url, headers=visitor).status_code == 404

    assert api.put(endpoint, headers=author, json={**profile, "public_cover":True}).status_code == 200
    assert api.get(artist_url, headers=visitor).json()["profile"]["profile_cover"] == cover
    assert api.get(cover_url, headers=visitor).status_code == 200
    assert api.put(endpoint, headers=author, json={"name":"Profile edit from older client"}).status_code == 200
    assert api.get(cover_url, headers=visitor).status_code == 200

    assert api.put(endpoint, headers=author, json={**profile, "public_cover":False}).status_code == 200
    assert api.get(cover_url, headers=visitor).status_code == 404
    assert api.get(cover_url, headers=author).status_code == 200
    assert api.put(endpoint, headers=author, json={**profile, "profile_cover":None}).status_code == 200
    assert api.get(artist_url, headers=visitor).json()["profile"]["profile_cover"] is None
    assert api.get(cover_url, headers=visitor).status_code == 404

    # Application rollback is safe, and schema rollback cannot delete received files.
    with pytest.raises(DBAPIError, match="retain profile cover data"), engine.begin() as db:
        db.execute(text("SET LOCAL search_path = zrd_extensions"))
        cfg.attributes["connection"] = db
        command.downgrade(cfg, "moderation02")
    assert api.get(cover_url, headers=author).status_code == 200
