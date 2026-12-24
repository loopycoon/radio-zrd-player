"""Synthetic Bot API receipts. All image, audio, PostgreSQL and HTTP work is real."""
import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
import subprocess
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import text
from unittest.mock import Mock, MagicMock

from services.api import studio as studio_module
from services.worker.artwork import process, standard, InvalidImage
from services.worker.audio import _syncsafe
from tests.test_api import URL, login
from tests.test_live_uploads import (AUTHOR, FORM, REVIEW, UPLOAD, _draft, _review,
                                     _submit, live, mp3)  # noqa: F401


@pytest.fixture
def studio(engine, live, monkeypatch):  # noqa: F811
    if not os.environ["ZRD_TEST_DSN"].endswith("@db/zrd_lab"):
        pytest.skip("requires private lab")
    with engine.begin() as db:
        assert db.scalar(text("SELECT to_regnamespace('zrd_extensions') IS NULL"))
        db.execute(text("CREATE SCHEMA zrd_extensions"))
        created = not db.scalar(text("SELECT true FROM pg_roles WHERE rolname='zrd_runtime'"))
        if created:
            db.execute(text("CREATE ROLE zrd_runtime NOLOGIN"))
        db.execute(text("""
            CREATE ROLE zrd_test_studio_ddl NOLOGIN;
            GRANT USAGE,CREATE ON SCHEMA zrd_extensions TO zrd_test_studio_ddl;
            GRANT USAGE ON SCHEMA zrd_extensions TO zrd_runtime;
            SET LOCAL ROLE zrd_test_studio_ddl;
        """))
        db.execute(text("SET LOCAL search_path = zrd_extensions"))
        assert not db.scalar(text("SELECT has_schema_privilege('public','CREATE')"))
        cfg = Config()
        cfg.set_main_option("script_location", "migrations")
        cfg.set_main_option("version_locations", "migrations/extensions")
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "head")
        db.execute(text("RESET ROLE"))
        assert db.scalar(text("""
            SELECT has_table_privilege('zrd_runtime','zrd_extensions.artwork','SELECT')
               AND NOT has_table_privilege('zrd_runtime','zrd_extensions.artwork','DELETE')
               AND has_column_privilege('zrd_runtime','zrd_extensions.artwork','state','UPDATE')
        """))
    provider = MagicMock()
    pool = Mock()
    receipts = {}

    def store(path, key):
        stored = live.store(path, key)
        body = live.files.pop(stored)
        number = len(receipts) + 10_000
        stored = replace(stored, message_id=number, file_id=f"image_{number}",
                         file_unique_id=f"unique_image_{number}")
        receipts[stored] = body
        return stored

    provider.return_value.__enter__.return_value.put.side_effect = store
    pool.load.side_effect = lambda ref, token, chat: receipts[ref]
    monkeypatch.setattr(studio_module, "ImageStorage", provider)
    artwork = live.api.app.state.studio_artwork
    artwork.pool = pool
    try:
        yield live
    finally:
        with engine.begin() as db:
            db.execute(text("DROP SCHEMA zrd_extensions CASCADE"))
            db.execute(text("DROP ROLE zrd_test_studio_ddl"))
            if created:
                db.execute(text("DROP ROLE zrd_runtime"))


def meta(**values):
    return dict({"genres": ["Рок", "Electronic"], "styles": ["Инди", "Dark Trip-hop"],
                 "city": "Ижевск", "tags": ["тепло", "Dream"], "description": "Первый снег",
                 "bpm": 124, "key": "Am", "instrumental": False, "released": True,
                 "composer": "А. Композитор", "lyricist": "Автор", "album": "Парк",
                 "cover": "standard", "rights_cover": True}, **values)


def image(api, headers, kind, data):
    mime = "image/webp" if data.startswith(b"RIFF") else "image/jpeg"
    r = api.put(URL+"/studio/images/"+kind, headers={**headers, "content-type": mime},
                content=data)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def probe(raw):
    return json.loads(subprocess.run(["ffprobe", "-loglevel", "error", "-show_streams", "-show_format",
                                      "-of", "json", "-i", "pipe:0"], input=raw, capture_output=True,
                                     check=True, timeout=10).stdout)


def test_artwork():
    jpeg = standard().jpeg
    jpeg = jpeg[:2]+b"\xff\xe1\x00\x10Exif\x00\x00GPS-TEST"+jpeg[2:]
    png = subprocess.check_output(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                                   "testsrc=size=1450x820", "-frames:v", "1", "-c:v", "png",
                                   "-f", "image2pipe", "pipe:1"], timeout=15)
    for src in [jpeg, png, standard().main]:
        art = process(src, "cover")
        avatar = process(src, "avatar")
        assert avatar.jpeg is None
        for data, size, limit in [(art.main, 800, 150000), (art.thumb, 256, 35000),
                                  (art.jpeg, 640, 180000), (avatar.main, 512, 80000),
                                  (avatar.thumb, 128, 15000)]:
            stream = probe(data)["streams"][0]
            assert 0 < stream["width"] == stream["height"] <= size
            assert len(data) <= limit and b"GPS-TEST" not in data and b"Exif" not in data
    for raw in (b"text", b"RIFF", b"\xff\xd8\xffbad\xff\xd9", bytes(10_000_001)):
        with pytest.raises(InvalidImage):
            process(raw, "cover")


def test_profile_and_moderation(studio, mp3):  # noqa: F811
    api = studio.api
    author, admin = login(api, AUTHOR), login(api)
    profile = URL + "/studio/profile"
    dictionary = URL+"/studio/dictionary"
    opt = api.get(UPLOAD+"/options", headers=author).json()
    assert opt["versions"] is False and len(opt["keys"]) == 24 and opt["max_image_bytes"] == 10_000_000
    edits = {**opt["dictionary"], "genres": ["Neo"], "styles": ["Wave"]}
    assert api.put(dictionary, headers=author, json=edits).status_code == 403
    assert api.put(dictionary, headers=admin, json=edits).status_code == 200
    assert api.put(dictionary, headers=admin, json=edits).status_code == 409
    avatar = image(api, author, "avatar", standard().jpeg)
    info = {"name": "Art", "bio": "Музыка", "telegram": "https://t.me/artist",
            "vk": "https://vk.com/test", "genres": ["Ambient"], "avatar": avatar}
    assert api.put(profile, headers=admin, json=info).status_code == 422
    assert api.put(profile, headers=author, json=info).status_code == 200
    assert image(api, author, "avatar", standard().jpeg) == avatar
    other = image(api, author, "avatar", standard().thumb)
    assert api.put(profile, headers=author, json={**info, "avatar": other}).json()["bio"] == info["bio"]
    me = api.get(URL+"/music/me", headers=author).json()
    assert me["profile"]["avatar"] == other and me["profile"]["city"]
    public = api.get(URL+"/music/artists/"+me["artist_id"], headers=admin).json()
    assert public["profile"]["city"] is None and public["name"] == info["name"]
    assert public["profile"]["telegram"] == info["telegram"]
    for bad in [None, meta(key="bad"), meta(lyricist=None), meta(rights_cover=False), meta(bpm=0),
                meta(cover=avatar), meta(cover=str(uuid4()))]:
        assert api.post(UPLOAD, headers=author, json=dict(FORM, details=bad,
                        request_id=str(uuid4()))).status_code == 422
    art = image(api, author, "cover", standard().jpeg)
    draft = _draft(api, author, details=meta(cover=art))
    receipt = _submit(api, author, draft, mp3[0])
    assert receipt.status_code == 200, receipt.text
    ref, data = next(iter(studio.files.items()))
    src = mp3[0]
    assert data[10+_syncsafe(data[6:10]):] == src[10+_syncsafe(src[6:10]):]
    parsed = probe(data)
    assert any(s["disposition"]["attached_pic"] for s in parsed["streams"])
    tags = parsed["format"]["tags"]
    assert tags["artist"] == FORM["artist"] and tags["composer"] == "А. Композитор"
    assert tags["TKEY"] == "Am" and tags["TBPM"] == "124" and tags["CITY"] == "Ижевск"
    assert tags["RADIO_ZRD_VERSION_ID"] == receipt.json()["track_version_id"]
    assert ref.sha256 == receipt.json()["sha256"] and data.count(b"APIC") == 1
    entry = api.get(REVIEW, headers=admin).json()["items"][0]
    assert entry["rights_radio"] and entry["details"]["cover"] == art
    thumb = api.get(URL+"/studio/images/"+art, headers=admin).json()
    assert len(base64.b64decode(thumb["webp"])) <= 35000
    assert api.get(REVIEW+"/"+draft+"/audio", headers=admin).content == data
    assert api.get(REVIEW, headers=author).status_code == 403
    assert _review(api, admin, draft).status_code == 200
    track = receipt.json()["track_id"]
    version = api.post(UPLOAD, headers=author, json={
        **FORM, "request_id": str(uuid4()), "details": meta(
            previous_track=track, instrumental=True, lyricist=None, bpm=None, key=None)})
    assert version.status_code == 409 and version.json()["error"]["code"] == "version_migration"
    card = URL+"/music/tracks/"+track
    versions = api.get(card, headers=admin).json()["versions"]
    assert [v["version_no"] for v in versions] == [1]
    assert versions[0]["details"]["cover"] == art
    cases = URL+"/studio/cases"
    path = cases + "/" + entry["track_version_id"]
    request = {"kind": "originals", "reason": "WAV"}
    assert api.post(path, headers=author, json=request).status_code == 403
    assert api.post(path, headers=admin, json=request).status_code == 200
    assert api.post(path, headers=author, json=dict(request, kind="complaint")).status_code == 200
    assert len(api.get(cases, headers=author).json()["items"]) == 1
    legacy = api.get(cases, headers=admin).json()["items"]
    assert [row["kind"] for row in legacy] == ["originals"]


def test_personal_queues(studio, mp3, engine):  # noqa: F811
    api = studio.api
    author = login(api, AUTHOR)
    cookie1 = api.cookies.get("__Secure-zrd-radio", path="/api/v1/radio/")
    admin = login(api)
    assert api.put(URL+"/community/listener",headers=admin,json={"display_name":"Слушатель"}).is_success
    cookie2 = api.cookies.get("__Secure-zrd-radio", path="/api/v1/radio/")
    route = URL+"/radio/selection"
    def find(h=author, **filters):
        result = api.post(route, headers=h, json={"filters": filters})
        assert result.status_code == 200, result.text
        return result.json()["total"]
    draft = _draft(api, author, details=meta())
    outcome = _submit(api, author, draft, mp3[0]).json()
    version = outcome["track_version_id"]
    play = URL + "/radio/personal/" + version
    assert find() == 0 and api.get(play).status_code == 404
    assert api.post(REVIEW+"/"+draft, headers=admin,
                    json={"decision": "approved", "broadcast": False}).status_code == 200
    toggle = REVIEW+"/"+draft+"/broadcast"
    assert find() == 0 and api.get(play).status_code == 404
    assert api.put(toggle, headers=author, json={"enabled": True}).status_code == 403
    assert api.put(toggle, headers=admin, json={"enabled": True}).status_code == 200
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO playback_sessions(playback_session_id,track_version_id,station_id,sequence,ends_at)
            VALUES (:playback,:version,'main',1,clock_timestamp()+interval '5 minutes')
        """), {"playback": uuid4(), "version": version})
    card = api.get(URL+"/radio/first", headers=author).json()
    assert card["details"]["track_id"] == outcome["track_id"]
    assert card["details"]["cover"] == "standard" and card["details"]["city"] is None
    assert card["details"]["bpm"] == 124 and card["details"]["key"] == "Am"
    for filters in [{"genre":"ELECTRONIC"}, {"styles":["Dark trip-Hop"]}, {"q":"снЕг"},
                    {"q":"DREAM"}, {"q":"120–130 BPM"}, {"q":"музыка из Ижевска"},
                    {"artist":"проект"}, {"genre":"рок", "styles":["Инди"], "key":"Am",
                                          "minimum":121, "maximum":124, "city":"ИЖЕВСК",
                                          "q":"тепло Рок"}]:
        assert find(**filters) == 1, filters
    for filters in [{"key":"G"}, {"minimum":125}, {"q":"absent"}, {"styles":["deep"]}]:
        assert find(**filters) == 0
    assert api.post(route, headers=author, json={"filters":{"q":"dream"}, "save":"Ночь"}).is_success
    assert find(admin, genre="ambient") == 0
    prefs = URL+"/radio/preferences"
    assert "Ночь" in api.get(prefs, headers=author).json()["favorites"]
    assert not api.get(prefs, headers=admin).json()["favorites"]
    def hear(cookie):
        return api.get(play, headers={"Cookie":"__Secure-zrd-radio="+cookie,"Range":"bytes=0-40959"})
    with ThreadPoolExecutor(max_workers=4) as pool:
        for r in pool.map(hear, [cookie1, cookie2] * 2):
            assert r.status_code == 206 and r.content == next(iter(studio.files.values()))[:40960]
    for headers in (author, admin):
        history = api.get(prefs, headers=headers).json()["history"]
        assert [item["id"] for item in history] == [version]
    assert hear("x"*43).status_code == 401
    assert api.put(toggle, headers=admin, json={"enabled":False}).is_success
    assert find() == 0 and hear(cookie1).status_code == 404
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM playback_sessions")) == 1
        assert str(db.scalar(text("SELECT playback_session_id FROM playback_sessions"))) == card["playback_session_id"]


def test_studio_release_scope(studio, engine):
    from hashlib import sha256

    from services.api.beta_channel_policy import BETA_CHANNEL_ID
    from services.bot.menu import GROUP
    from tests.test_closed_access import ROLES
    from tests.test_closed_group import build

    host = {"host": "127.0.0.1:18782"}
    check = "/_maintenance/studio"
    invite = "https://t.me/" + "+synthetic_invite"
    binding = {"chat_id": BETA_CHANNEL_ID, "invite_url": invite,
               "sha256": sha256(invite.encode()).hexdigest()}
    with build(engine, studio.api.synthetic_secret, Mock(), local_proxy=True, initial_roles=ROLES) as api:
        with engine.begin() as db:
            db.execute(text("UPDATE beta_access SET revision=2,chat_id=:id"), {"id": GROUP})
        assert api.get(check).status_code == 404
        assert api.post(check+"/roundtrip").status_code == 404
        assert api.get(check, headers={**host, "x-forwarded-for": "localhost"}).status_code == 404
        state = api.get(check, headers=host).json()
        assert state["studio"] and state["owner_role"] == "owner"
        assert state["publication_readers"]["unfinished"] == {}
        assert state["publication_readers"]["draft_versions"] == 0
        assert state["publication_readers"]["main_heartbeat"] is None
        assert state["stations"] == {name: {"ready": False, "eligible": 0}
                                     for name in ("main", "release", "ai")}
        assert state["new_track_versions"] is False
        assert state["last_marker"] is None
        assert set(state["edit_authority"]) == {"file_pointer","track_title","upload_artist","core_trigger"}
        with engine.begin() as db:
            db.execute(text("""
                INSERT INTO feedback_versions(track_version_id,owner_id)
                SELECT 'test-marker',id FROM users WHERE role='owner'
            """))
            db.execute(text("""
                INSERT INTO playback_sessions(playback_session_id,track_version_id,station_id,sequence,ends_at)
                VALUES (gen_random_uuid(),'test-marker','main',7,now()+interval '60 seconds'),
                       (gen_random_uuid(),'test-marker','next',10,now()+interval '60 seconds')
            """))
        marker = api.get(check, headers=host).json()["last_marker"]
        assert set(marker) == {"sequence","heard_at","in_window"}
        assert marker["sequence"] == 7 and marker["in_window"] is True
        assert api.get(URL+"/health", headers=host).status_code == 503
        with engine.begin() as db:
            db.execute(text("""
                WITH rev AS (
                    INSERT INTO config_versions(revision,settings,previous_id,change_reason)
                    SELECT revision+1,
                      jsonb_set(settings,'{membership,beta_channel}',CAST(:binding AS jsonb)),id,'Fixture'
                    FROM config_versions JOIN config_head ON id=current_id
                    RETURNING id
                ) UPDATE config_head SET current_id=(SELECT id FROM rev)
            """), {"binding": json.dumps(binding)})
        response = api.get(URL+"/health", headers=host)
        assert response.status_code == 200 and invite not in response.text
        assert response.json()["studio"]["subscription_channel"] == BETA_CHANNEL_ID
        assert "notifications04" in response.json()["studio"]["extensions"]
        assert "studio" not in api.get(URL+"/health").json()
        assert api.post(check+"/roundtrip", headers=host).status_code == 404
