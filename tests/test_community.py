"""Community role, visibility, locking and state machine checks on PostgreSQL."""

import json
import secrets
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

from services.api.main import create_app
from tests.fixtures import MemberFixture
from tests.test_api import CONFIG, ORIGIN, URL, login


ROOT = URL + "/community"
ARTIST = 2201
LISTENER = 2202
GUEST = 2203


@pytest.fixture
def api(engine):
    with engine.begin() as db:
        db.execute(text("CREATE SCHEMA zrd_extensions"))
        created_runtime = not db.scalar(text("SELECT true FROM pg_roles WHERE rolname='zrd_runtime'"))
        if created_runtime:
            db.execute(text("CREATE ROLE zrd_runtime NOLOGIN"))
        db.execute(text("""
            CREATE ROLE zrd_community_test_ddl NOLOGIN;
            GRANT USAGE,CREATE ON SCHEMA zrd_extensions TO zrd_community_test_ddl;
            GRANT USAGE ON SCHEMA zrd_extensions TO zrd_runtime;
            SET LOCAL ROLE zrd_community_test_ddl;
            SET LOCAL search_path=zrd_extensions;
        """))
        assert not db.scalar(text("SELECT has_schema_privilege('public','CREATE')"))
        cfg = Config()
        cfg.set_main_option("script_location", "migrations")
        cfg.set_main_option("version_locations", "migrations/extensions")
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "community05")
        command.downgrade(cfg, "notifications04")
        command.upgrade(cfg, "head")
        db.execute(text("RESET ROLE"))
        assert db.scalar(text("""
            SELECT has_column_privilege('zrd_runtime','zrd_extensions.community_posts','state','UPDATE')
              AND NOT has_column_privilege('zrd_runtime','zrd_extensions.community_posts','author_id','UPDATE')
              AND NOT has_table_privilege('zrd_runtime','zrd_extensions.community_posts','DELETE')
        """))
    try:
        secret = secrets.token_hex(32)
        app = create_app(engine, secret, ORIGIN, membership_client=MemberFixture())
        with TestClient(app) as client:
            client.synthetic_secret = secret
            yield client
    finally:
        with engine.begin() as db:
            db.execute(text("DROP SCHEMA zrd_extensions CASCADE"))
            db.execute(text("DROP ROLE zrd_community_test_ddl"))
            if created_runtime:
                db.execute(text("DROP ROLE zrd_runtime"))


def uid(engine, telegram_id):
    with engine.connect() as db:
        return str(db.scalar(text("SELECT id FROM users WHERE telegram_id=:id"), {"id": telegram_id}))


def artist(api, engine, *, public_city=False):
    auth = login(api, ARTIST)
    owner = uid(engine, ARTIST)
    # Seed the stable shared profile shape without requiring unrelated profile-cover migrations.
    with engine.begin() as db:
        db.execute(text("INSERT INTO artist_profiles(user_id,name) VALUES(:uid,'Северный дуэт')"), {"uid": owner})
        db.execute(text("INSERT INTO zrd_extensions.artist_details(user_id,info) VALUES(:uid,CAST(:info AS jsonb))"),
                   {"uid": owner, "info": json.dumps({"genres": ["Электроника"], "styles": ["Даунтемпо"],
                                                      "public_city": public_city})})
    return auth, owner


def create(api, auth, **options):
    body = {"request_id": str(uuid4()), "title": "Сборка альбома", "kind": "event", "body": "Вышел первый сингл.",
            **options}
    response = api.post(ROOT + "/posts", headers=auth, json=body)
    assert response.status_code == 200, response.text
    return ROOT + "/posts/" + response.json()["id"], body


def test_directory_opt_out_private_city_and_project_follow_feed(api, engine):
    author, artist_id = artist(api, engine)
    viewer = login(api, LISTENER)
    assert api.get(ROOT + "/people").status_code == 401
    profile = {"discoverable": True, "skills": ["Сведение"], "formats": ["remote"]}
    assert api.put(ROOT + "/profile", headers=author, json=profile).status_code == 200
    params = {"q": "север", "genre": "электроника", "style": "Даунтемпо", "skill": "Сведение",
              "work_mode": "remote"}
    result = api.get(ROOT + "/people", params=params, headers=viewer)
    assert result.status_code == 200, result.text
    item, = result.json()["items"]
    assert item["id"] == artist_id and item["city"] is None
    assert "telegram_id" not in item and item["skills"] == ["Сведение"]
    post, _ = create(api, author)
    follow = {"kind": "artist", "subject": artist_id, "enabled": True}
    assert api.put(ROOT + "/follows", headers=viewer, json=follow).status_code == 200
    feed = api.get(ROOT + "/posts", headers=viewer, params={"feed": "following"}).json()["items"]
    assert [item["id"] for item in feed] == [post.rsplit("/", 1)[1]]
    assert api.put(ROOT + "/profile", headers=author, json={**profile, "discoverable": False}).status_code == 200
    assert api.get(ROOT + "/people", params=params, headers=viewer).json()["items"] == []
    assert api.get(ROOT + "/follows", headers=viewer).json()["items"] == []
    assert api.get(ROOT + "/posts", headers=viewer, params={"feed": "following"}).json()["items"] == []
    options = api.get(URL + "/cities", params={"q": "Шир"}, headers=author).json()["items"]
    assert api.get(ROOT + "/people", params={"city": options[0]["canonical_name"]}, headers=viewer).json()["items"] == []
    assert api.put(ROOT + "/follows", headers=viewer, json={**follow, "enabled": False}).status_code == 200


def test_publication_idempotency_favorites_and_private_image(api, engine, monkeypatch):
    author, artist_id = artist(api, engine)
    viewer = login(api, LISTENER)
    with engine.begin() as db:
        image = str(db.scalar(text("""
            INSERT INTO zrd_extensions.artwork(owner_id,kind,state,bot_id,chat_id,message_id,file_id,file_unique_id,
                sha256,size_bytes,width,height)
            VALUES(:uid,'cover','ready',1,-10010,42,'file','unique',repeat('0',64),100,12,12) RETURNING id
        """), {"uid": artist_id}))
    monkeypatch.setattr(api.app.state.studio_artwork, "read", lambda *args, **kwargs: b"mock-webp-image")
    post, draft = create(api, author, image_id=image, rights_image=True, visibility="private")
    assert api.post(ROOT + "/posts", headers=author, json=draft).json()["id"] == post.rsplit("/", 1)[1]
    assert api.post(ROOT + "/posts", headers=author, json={**draft, "title": "Другая запись"}).status_code == 409
    assert api.post(ROOT + "/posts", headers=author, json={**draft, "visibility": "members"}).status_code == 409
    assert api.get(ROOT + "/posts", headers=viewer).json()["items"] == []
    assert api.get(post + "/image", headers=viewer).status_code == 404
    assert api.get(post + "/image", headers=author).status_code == 200
    assert api.patch(post, headers=viewer, json={"visibility": "members"}).status_code == 404
    assert api.patch(post, headers=author, json={"visibility": "members"}).status_code == 200
    assert api.get(post + "/image", headers=viewer).status_code == 200
    assert api.put(post + "/saved", headers=viewer, json={"enabled": True}).status_code == 200
    result = api.get(ROOT + "/posts", headers=viewer, params={"feed": "saved"})
    assert result.status_code == 200 and result.json()["items"][0]["saved"]
    follow = {"kind": "project", "subject": post.rsplit("/", 1)[1], "enabled": True}
    assert api.put(ROOT + "/follows", headers=viewer, json=follow).status_code == 422
    assert api.get(ROOT + "/posts", headers=viewer, params={"feed": "following"}).json()["items"] == []
    assert api.patch(post, headers=author, json={"state": "hidden"}).status_code == 200
    assert api.get(post + "/image", headers=viewer).status_code == 404
    assert api.get(ROOT + "/posts", headers=viewer, params={"feed": "saved"}).json()["items"] == []
    private_invite = "https://t.me/+" + "syntheticTestInvite"
    assert api.post(ROOT + "/posts", headers=author,
                    json={**draft, "request_id": str(uuid4()), "links": [private_invite]}).status_code == 422
    assert api.post(ROOT + "/posts", headers=viewer,
                    json={**draft, "request_id": str(uuid4())}).status_code == 403


def complete_collaboration(client, leader, peer):
    cards=client.get(URL+"/projects",params={"tab":"active"},headers=leader)
    assert cards.status_code==200,cards.text
    row,=cards.json()["items"]
    path=URL+"/projects/"+row["id"]
    def apply(auth,action,**data):
        result=client.patch(path,headers=auth,json={"revision":row["revision"],"action":action,**data})
        assert result.status_code==200,result.text
        row.update(result.json())
    terms={"terms":"Бартер","result":"Готовая запись"}
    apply(leader,"edit",role="Автор",contribution="Текст",**terms)
    apply(peer,"edit",role="Звукорежиссёр",contribution="Сведение",**terms)
    apply(leader,"confirm")
    assert row["state"]=="active"
    apply(peer,"confirm")
    assert row["state"]=="completed"
    return path,row


def test_collaboration_responses_only_between_participants(api, engine):
    author, _ = artist(api, engine)
    applicant = login(api, LISTENER)
    stranger = login(api, GUEST)
    post, _ = create(api, author, kind="collaboration", work_mode="remote", compensation="barter")
    response = post + "/responses"
    assert api.post(response, headers=author, json={"body": "Не свой отклик"}).status_code == 403
    assert api.post(response, headers=applicant, json={"body": "Сделаю мастеринг"}).json()["state"] == "pending"
    assert api.get(response, headers=stranger).json()["items"] == []
    assert api.get(response, headers=author).json()["items"][0]["body"] == "Сделаю мастеринг"
    decision = response + "/" + uid(engine, LISTENER)
    assert api.patch(decision, headers=stranger, json={"state": "accepted"}).status_code == 404
    assert api.patch(decision, headers=applicant, json={"state": "accepted"}).status_code == 403
    assert api.patch(decision, headers=author, json={"state": "completed"}).status_code == 409
    assert api.patch(decision, headers=author, json={"state": "accepted"}).json()["state"] == "accepted"
    assert api.patch(post, headers=author, json={"state": "closed"}).status_code == 200
    assert api.post(response, headers=stranger, json={"body": "Новая заявка"}).status_code == 409
    assert api.patch(decision, headers=author, json={"state": "completed"}).status_code == 409
    complete_collaboration(api,author,applicant)
    assert api.patch(decision, headers=author, json={"state": "completed"}).json()["state"] == "completed"
    assert api.get(response, headers=applicant).json()["items"][0]["state"] == "completed"


def test_comments_are_idempotent_but_project_support_is_retired(api, engine):
    author, _ = artist(api, engine)
    helper = login(api, LISTENER)
    stranger = login(api, GUEST)
    post, _ = create(api, author)
    comment = {"body": "Удачи с выпуском!", "request_id": str(uuid4())}
    first = api.post(post + "/comments", headers=helper, json=comment)
    assert first.status_code == 200, first.text
    assert api.post(post + "/comments", headers=helper, json=comment).json() == first.json()
    assert len(api.get(post + "/comments", headers=author).json()["items"]) == 1
    assert api.delete(post + "/comments/" + first.json()["id"], headers=stranger).status_code == 404
    assert api.delete(post + "/comments/" + first.json()["id"], headers=helper).status_code == 200
    assert api.get(post + "/comments", headers=author).json()["items"] == []
    assert api.post(post+"/help",headers=helper,json={"body":"Помощь"}).status_code == 404
    retired={"kind":"boost","title":"Автор","body":"Текст","request_id":str(uuid4())}
    assert api.post(ROOT+"/posts",headers=author,json=retired).status_code == 422


def test_owner_limits_do_not_delete_existing_posts_or_block_idempotent_retries(api, engine):
    author, _ = artist(api, engine)
    owner = login(api)
    with engine.begin() as db:
        db.execute(text("""
            WITH legacy AS (
              INSERT INTO config_versions(revision,settings,previous_id,change_reason)
              SELECT 2,settings-'community',id,'Before feeds' FROM config_versions
              WHERE revision=1 RETURNING id
            ) UPDATE config_head SET current_id=(SELECT id FROM legacy)
        """))
    limits = api.get(CONFIG, headers=owner).json()
    assert limits["values"]["community.daily_posts"] == 12
    assert limits["values"]["community.daily_pair_credits"] == 1
    with engine.connect() as db:
        assert db.scalar(text("SELECT settings->'community' FROM config_versions WHERE revision=2")) is None
    body = {"reason": "Update quota", "patch": {"community.daily_posts": 1}, "expected_revision": 2}
    assert api.patch(CONFIG, headers=author, json=body).status_code == 403
    for value in (0, -1, 0.1, True):
        invalid = {**body, "patch": {"community.daily_posts": value}}
        assert api.patch(CONFIG, headers=owner, json=invalid).status_code == 422
    assert api.patch(CONFIG, headers=owner, json=body).status_code == 200
    url, draft = create(api, author)
    replay = api.post(ROOT+"/posts", headers=author, json=draft)
    assert replay.status_code == 200 and url.endswith(replay.json()["id"])
    draft["request_id"] = str(uuid4())
    assert api.post(ROOT+"/posts", headers=author, json=draft).status_code == 429
    assert len(api.get(ROOT+"/posts", headers=author).json()["items"]) == 1
