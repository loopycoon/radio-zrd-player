import base64
import subprocess
from uuid import uuid4

from sqlalchemy import text

from services.worker.artwork import process, variant
from tests.test_api import CONFIG, URL, login
from tests.test_live_uploads import live  # noqa: F401
from tests.test_studio import probe, studio  # noqa: F401

POSTS = URL + "/community/posts"


def _sample(width, height):
    return subprocess.check_output([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={width}x{height}", "-frames:v", "1",
        "-threads", "1", "-c:v", "png", "-f", "image2pipe", "pipe:1",
    ], timeout=15)


def _stream(data):
    row = probe(data)["streams"][0]
    return row["width"], row["height"]


def _post(api, user, image=None, **options):
    body = {"request_id":str(uuid4()), "title":"Project fixture", "body":"New publication", "kind":"event",
            "image_id":image, "rights_image":bool(image), **options}
    response = api.post(POSTS, headers=user, json=body)
    assert response.status_code == 200, response.text
    return response.json()["id"], body


def _upload(api, user, data, kind="project"):
    response = api.put(URL + "/studio/images/" + kind, headers={**user,"content-type":"image/png"}, content=data)
    assert response.status_code == 200, response.text
    return response.json()


def test_project_images_keep_proportions_and_physical_limits():
    for dims in ((1600, 900), (920, 1600), (39, 19), (11, 3)):
        art = process(_sample(*dims), "project", content_type="image/png")
        assert (art.width, art.height) == _stream(art.main)
        assert art.width <= dims[0] and art.height <= dims[1]
        assert abs(art.width / art.height - dims[0] / dims[1]) < 0.02
        assert len(art.main) <= 200_000 and len(art.thumb) <= 45_000
        assert max(art.width, art.height) <= 1280 and art.jpeg is None
        assert max(_stream(art.thumb)) <= 480
        assert art.thumb == variant(art.main, "project")


def test_legacy_reuse_private_publication_and_owner_limits(studio, api, engine, monkeypatch):  # noqa: F811
    api.app.state.studio_artwork.pool = studio.api.app.state.studio_artwork.pool
    owner, author, guest = login(api), login(api,980), login(api,981)
    assert api.put(URL+"/music/me/page",headers=author,json={"action":"publish","expected_revision":0,
                   "form":{"name":"Studio","genres":["Рок"]}}).status_code==200
    square = _sample(81,81)
    cover = _upload(api, author, square, "cover")["id"]
    older, _ = _post(api, author, cover)
    assert _upload(api, author, square)["id"] == cover
    assert api.get(POSTS + "/" + older + "/image", headers=guest).status_code == 200

    policy = {"images.project_pixels":420, "images.project_bytes":12000,
              "images.project_thumb_pixels":120, "images.project_thumb_bytes":2500}
    response = api.patch(CONFIG, headers=owner, json={
        "expected_revision":1, "reason":"Project media preset", "patch":policy,
    })
    assert response.status_code == 200
    wide = _sample(2400,1344)
    assert len(wide) > 32768
    media = _upload(api, author, wide)
    assert media == _upload(api, author, wide)
    assert media["width"] <= 420 and media["width"] > media["height"]
    assert media["size"] <= 12000 and media["thumb_size"] <= 2500
    image = media["id"]
    preview = URL + "/community/images/" + image
    assert api.get(preview, headers=author).status_code == 200
    assert api.get(preview, headers=owner).status_code == 404
    assert api.get(URL + "/studio/images/" + image, headers=author).status_code == 404
    assert api.get(URL + "/studio/images/" + image, headers=owner).status_code == 404

    post, payload = _post(api, author, image, kind="collaboration", work_mode="remote",
                          compensation="barter", visibility="private")
    assert api.post(POSTS, headers=author, json=payload).json()["id"] == post
    path = POSTS + "/" + post
    endpoint = path + "/image"
    assert api.get(endpoint, headers=guest).status_code == 404
    assert api.get(endpoint, headers=author).status_code == 200
    with engine.connect() as db:
        record = db.execute(text("""
            SELECT image_id,project_art_id,image_rights_at FROM zrd_extensions.community_posts WHERE id=:id
        """), {"id":post}).one()
        assert record.image_id is None and str(record.project_art_id) == image and record.image_rights_at
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.project_artwork")) == 1
        assert not db.scalar(text("SELECT EXISTS(SELECT FROM zrd_extensions.artwork WHERE id=:id)"), {"id":image})

    assert api.patch(path, headers=author, json={"visibility":"members"}).status_code == 200
    small = api.get(endpoint, headers=guest).json()["webp"]
    full = api.get(endpoint + "?large=true", headers=guest).json()["webp"]
    assert max(_stream(base64.b64decode(small))) <= 120
    assert _stream(base64.b64decode(full)) == (media["width"],media["height"])
    assert api.put(endpoint, headers=guest, json={"image_id":None}).status_code == 403
    assert api.put(endpoint, headers=author, json={"image_id":cover}).status_code == 422

    artwork = api.app.state.studio_artwork
    read = artwork.read

    def make_private(*args, **kwargs):
        data = read(*args, **kwargs)
        with engine.begin() as writer:
            writer.execute(text("UPDATE zrd_extensions.community_posts SET visibility='private' WHERE id=:id"),
                           {"id":post})
        return data

    with monkeypatch.context() as context:
        context.setattr(artwork, "read", make_private)
        assert api.get(endpoint, headers=guest).status_code == 404
    assert api.put(endpoint, headers=author, json={"image_id":cover,"rights_image":True}).status_code == 200
    assert api.get(endpoint, headers=author).status_code == 200
    assert api.put(endpoint, headers=author, json={"image_id":None}).status_code == 200
    assert api.get(endpoint, headers=author).status_code == 404
