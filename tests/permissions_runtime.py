"""Opt-in API exercise on a dedicated database using the actual login roles and grants."""

import os
import secrets
from hashlib import sha256
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest
import httpx
from alembic import command
from alembic.config import Config
from fastapi import Request
from fastapi.testclient import TestClient
from psycopg import sql
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from services.api import broadcast_rights, publication, stream_lease, studio, uploads
from services.bot import storage
from services.api.feedback import register_airing
from services.api.main import create_app
from services.api.migrate import migrate
from services.api.settings import InitialRoles, bootstrap
from services.bot.storage import MediaRef
from services.bot.menu import GROUP
from services.worker.artwork import standard
from services.worker.synthetic import write_mp3
from tests.fixtures import MemberFixture, OWNER_ID, seed_cities
from tests.test_api import CONFIG, URL, login
from tests.test_community_artwork import _sample
from tests.test_live_uploads import FORM
from tests.test_studio import meta
from tests.test_publication import _Telegram

ADMIN_ID, ARTIST_ID, REVIEWER_ID = OWNER_ID + 1, OWNER_ID + 2, OWNER_ID + 3
BOT_ID, STORAGE = 123456, -1000000000911
LOCAL_DSN = "postgresql+psycopg://zrd:local-disposable@db/zrd_lab"


@pytest.fixture(scope="module")
def runtime():
    if os.getenv("ZRD_RUNTIME_PERMISSIONS_TEST") != "1" or os.getenv("ZRD_TEST_DSN") != LOCAL_DSN:
        pytest.fail("requires a fresh dedicated Compose project")
    admin = create_engine(LOCAL_DSN, isolation_level="AUTOCOMMIT", hide_parameters=True)
    name = "runtime_api_" + uuid4().hex
    with admin.connect() as db:
        if db.scalar(text("""
            SELECT EXISTS(SELECT FROM pg_roles WHERE rolname IN ('zrd_runtime','zrd_ddl','zrd_migrator'))
        """)):
            pytest.fail("database cluster already contains deployment roles")
        db.execute(text(f"CREATE DATABASE {name}"))
    core = create_engine(admin.url.set(database=name), hide_parameters=True)
    runtime_pw = secrets.token_hex(32)
    migrator_pw = secrets.token_hex(32)
    api = create_engine(core.url.set(username="zrd_runtime", password=runtime_pw), hide_parameters=True)
    migrator = create_engine(core.url.set(username="zrd_migrator", password=migrator_pw), hide_parameters=True)
    roles = InitialRoles(OWNER_ID, ADMIN_ID)
    try:
        migrate(core, runtime_pw)
        with core.begin() as db:
            db.execute(text("CREATE ROLE zrd_ddl NOLOGIN NOINHERIT"))
            pg = db.connection.driver_connection.pgconn
            verifier = pg.encrypt_password(migrator_pw.encode(), b"zrd_migrator", b"scram-sha-256")
            db.connection.driver_connection.execute(
                sql.SQL("CREATE ROLE zrd_migrator LOGIN NOINHERIT PASSWORD {}").format(
                    sql.Literal(verifier.decode("ascii"))
                )
            )
            db.execute(text("""
                GRANT zrd_ddl TO zrd_migrator;
                CREATE SCHEMA zrd_extensions AUTHORIZATION zrd_ddl;
                GRANT USAGE ON SCHEMA zrd_extensions TO zrd_runtime;
            """))
        with migrator.begin() as db:
            db.execute(text("SET LOCAL ROLE zrd_ddl; SET LOCAL search_path=zrd_extensions"))
            assert db.scalar(text("""
                SELECT session_user='zrd_migrator' AND current_user='zrd_ddl'
                  AND NOT has_schema_privilege('public','CREATE')
                  AND NOT has_table_privilege('public.alembic_version','UPDATE')
                  AND NOT pg_has_role(current_user,'zrd_runtime','MEMBER')
            """))
            cfg = Config()
            cfg.set_main_option("script_location", "migrations")
            cfg.set_main_option("version_locations", "migrations/extensions")
            cfg.set_main_option("path_separator", "os")
            cfg.attributes["connection"] = db
            command.upgrade(cfg, "head")
        with api.begin() as db:
            assert db.scalar(text("""
                SELECT session_user='zrd_runtime' AND current_user='zrd_runtime'
                  AND NOT (SELECT rolsuper FROM pg_roles WHERE rolname=current_user)
            """))
            bootstrap(db, roles.owner, initial_admin_id=roles.admin)
            seed_cities(db)
        yield api, roles
    finally:
        migrator.dispose()
        core.dispose()
        api.dispose()
        with admin.connect() as db:
            db.execute(text(f"DROP DATABASE {name}"))
            db.execute(text("DROP ROLE IF EXISTS zrd_migrator,zrd_ddl,zrd_runtime"))
        admin.dispose()


def _call(http, method, path, headers=None, status=200, **kwargs):
    response = http.request(method, URL + path, headers=headers, **kwargs)
    try:
        body = response.json()
    except ValueError:
        body = {}
    assert response.status_code == status, (method, path, response.status_code, body.get("error", {}).get("code"))
    return body


def _prepare(http, author, artwork, values=None):
    submission = {
        **FORM, "request_id":str(uuid4()), "details":meta(cover=artwork), **(values or {}),
    }
    return _call(http, "POST", "/uploads", author, json=submission), submission


def _setup(runtime, monkeypatch):
    engine, roles = runtime
    token = str(BOT_ID) + ":" + secrets.token_hex(24)
    monkeypatch.setenv("TELEGRAM_STORAGE_CHAT_ID", str(STORAGE))
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "synthetic_bot")
    monkeypatch.setattr(broadcast_rights, "AUTHOR_RELEASE", True)
    bot = MagicMock()
    media = {}

    def store(path, key):
        body = path.read_bytes()
        sequence = len(media) + 1
        ref = MediaRef(BOT_ID, STORAGE, sequence, f"local_{sequence}", f"unique_{sequence}",
                       len(body), sha256(body).hexdigest())
        media[ref] = body
        return ref

    bot.return_value.__enter__.return_value.put.side_effect = store
    monkeypatch.setattr(uploads, "TelegramStorage", bot)
    monkeypatch.setattr(studio, "ImageStorage", bot)
    app = create_app(engine, token, "https://testserver", initial_roles=roles, membership_client=MemberFixture())
    app.state.studio_artwork.pool = Mock(load=lambda ref, *_: media[ref])
    return app, token, bot, media


def _publish_existing(http, media, author, moderator, version, artist, asset, monkeypatch):
    # The production role may change the extension pointer but cannot write
    # original metadata, receipts or extension structure. Only Telegram is simulated.
    original, = [(ref,data) for ref,data in media.items() if data.startswith(b"ID3")]
    channel = _Telegram(*original)
    monkeypatch.setattr(storage,"telegram_http",lambda _:httpx.MockTransport(channel))
    monkeypatch.setattr(publication,"ready",lambda db:True)
    path = "/studio/edits/"+version
    before = _call(http,"GET","/music/edition",moderator)
    # The private revision stored earlier is submitted exactly as saved.
    current = _call(http,"GET",path,author)
    assert current["has_draft"] and current["publication_available"]
    request = {"expected_revision":current["revision"],"request_id":str(uuid4())}
    _call(http,"POST",path+"/publish",author,json=request)
    queue = "/studio/publications"
    row, = _call(http,"GET",queue,moderator)["items"]
    assert row["version"]==version and row["can_review"]
    review = queue+"/"+row["id"]
    preview = _call(http,"POST",review+"/preview",moderator,json={})
    assert preview["mpeg_unchanged"] and preview["cover"]["sha256"]
    assert _call(http,"GET","/music/edition",moderator)==before
    result = _call(http,"POST",review+"/decision",moderator,json={"decision":"approve"})
    assert result["status"]=="published" and channel.calls.count("sendDocument")==1
    assert _call(http,"GET","/music/edition",moderator)!=before
    assert not _call(http,"GET",path,author)["has_draft"]
    card, = _call(http,"GET","/music/tracks/"+row["track_id"],moderator)["versions"]
    assert card["title"]==row["title"] and card["details"]["cover"]==asset
    assert card["track_version_id"]==version and card["plays"]==1
    for link,user in (("/music/me",author),("/music/artists/"+artist["artist_id"],moderator)):
        demo, = _call(http,"GET",link+"?category=demos",user)["demos"]
        assert demo["title"]==row["title"] and demo["details"]["cover"]==asset
    _call(http,"GET","/studio/images/"+asset,moderator)
    item, = _call(http,"POST","/radio/selection/cards",moderator,json={"versions":[version]})["items"]
    assert item["title"]==row["title"] and item["cover"]==asset


def test_runtime_api_workflow(runtime, monkeypatch, tmp_path):
    from services.api.studio_ops import installed
    engine, _ = runtime
    with engine.connect() as db:
        revisions = installed(db)
        assert revisions[-11:] == ["projects39", "external40", "teams41", "feed42", "ratings43", "notify44",
                                  "materials45","details46","search47","showcase48","taste49"]
        assert {"labels32", "archive34", "top35"} <= set(revisions)
    app, token, fake_storage, media = _setup(runtime, monkeypatch)
    with TestClient(app, base_url="https://testserver") as http:
        http.synthetic_secret = token
        owner, admin = login(http, OWNER_ID), login(http, ADMIN_ID)
        for uid in (ARTIST_ID, REVIEWER_ID):
            _call(http, "POST", "/admin/testers", owner, json={"telegram_id":str(uid)})
        author, ordinary = login(http, ARTIST_ID), login(http, REVIEWER_ID)
        with engine.connect() as db:
            reviewer_id = db.scalar(text("""
                SELECT id FROM users WHERE telegram_id=:uid
            """), {"uid":REVIEWER_ID})
        staff_rows = _call(http, "GET", "/admin/users", admin)["items"]
        revision = next(row["access_revision"] for row in staff_rows if row["id"] == str(reviewer_id))
        _call(http, "POST", f"/admin/users/{reviewer_id}/role", admin,
              json={"role":"moderator","expected_revision":revision,"reason":"Local role check"})
        _call(http, "GET", "/me", ordinary, status=401)
        reviewer = login(http, REVIEWER_ID)
        _call(http, "GET", "/me/capabilities", reviewer)
        settings = _call(http, "GET", CONFIG.removeprefix(URL), owner)
        _call(http, "PATCH", CONFIG.removeprefix(URL), owner,
              json={"expected_revision":settings["revision"],"reason":"Local runtime check",
                    "patch":{"uploads.daily_limit_per_user":4}})

        assert _call(http, "GET", "/uploads/options", author)["cancel_enabled"]
        sample = standard().main
        asset = _call(http, "PUT", "/studio/images/cover", {**author,"Content-Type":"image/webp"}, content=sample)["id"]
        avatar = _call(http, "PUT", "/studio/images/avatar", {**author,"Content-Type":"image/webp"}, content=sample)["id"]
        wide = {**author,"Content-Type":"image/png"}
        profile_cover = _call(http, "PUT", "/studio/images/profile", wide, content=_sample(500, 300))["id"]
        project_image = _call(http, "PUT", "/studio/images/project", wide, content=_sample(740, 410))["id"]
        _call(http, "GET", "/studio/images/" + asset, owner, status=404)
        _call(http, "PUT", "/studio/profile", author,
              json={"name":"Runtime artist","genres":["Музыка"],"avatar":avatar,"profile_cover":profile_cover,"public_cover":True})
        _call(http, "GET", "/studio/images/" + profile_cover, reviewer)
        artist = _call(http, "GET", "/music/me", author)
        _call(http, "GET", "/music/artists/" + artist["artist_id"], reviewer)

        draft, values = _prepare(http, author, asset)
        attempt = "/uploads/attempts/" + values["request_id"]
        assert _call(http, "GET", attempt, author)["status"] == "draft"
        assert _call(http, "DELETE", attempt, reviewer)["status"] == "missing"
        assert _call(http, "DELETE", attempt, author)["status"] == "cancelled"
        assert _call(http, "POST", "/uploads", author, json=values)["status"] == "cancelled"

        draft, _ = _prepare(http, author, asset)
        mp3 = tmp_path / "runtime-synthetic.mp3"
        write_mp3(mp3, seconds=4)
        upload = draft["upload_id"]
        receipt = _call(http, "PUT", f"/uploads/{upload}/audio", {
            **author,"Content-Type":"audio/mpeg","X-ZRD-Material-Rights":(
                "2026-12-15.1;composition,recording,performance,placement,on_demand,first_airing,"
                "repeat_airing,no_samples,no_derivative,cover,images,vocals,lyrics")},
                        content=mp3.read_bytes())
        assert receipt["status"] == "pending"
        item = "/moderation/tracks/" + upload
        _call(http, "GET", "/moderation/tracks", author, status=403)
        _call(http, "GET", "/moderation/tracks", admin)
        question = str(uuid4())
        _call(http, "POST", item, admin,
              json={"decision":"clarification", "request_id":question,"message":"Please confirm authorship."})
        notice = _call(http, "GET", "/notifications", author)["items"][0]
        _call(http, "PUT", "/notifications/read/" + notice["id"], author)
        _call(http, "POST", f"/uploads/{upload}/clarification", author,
              json={"request_id":str(uuid4()),"reply_to":question,"message":"The music is original."})
        _call(http, "POST", item, admin, json={"decision":"approved","broadcast":True})
        with engine.begin() as db:
            owner_id, version = db.execute(text("""
                SELECT owner_id,track_version_id FROM live_uploads WHERE upload_id=:id
            """), {"id":upload}).one()
            playback = uuid4()
            register_airing(db, "first", 1, playback, version, owner_id)
        edit_url = "/studio/edits/" + version
        assert _call(http,"GET",edit_url,author)["revision"] == 0
        _call(http,"GET",edit_url,admin,status=404)
        edit = {"expected_revision":0,"request_id":str(uuid4()),"title":"Private retag draft"}
        stored = _call(http,"PUT",edit_url,author,json=edit)
        assert not stored["publication_available"] and stored["revision"] == 1
        assert _call(http,"GET",edit_url+"/history",author)["items"][0]["title"] == edit["title"]
        _publish_existing(http,media,author,reviewer,version,artist,asset,monkeypatch)
        directory = _call(http,"POST","/admin/users/search",owner,json={"q":"Runtime artist"})
        assert directory["total"] == 1 and directory["items"][0]["artist_name"] == "Runtime artist"
        _call(http,"GET","/admin/users/"+directory["items"][0]["id"]+"/history",owner)
        _call(http, "POST", "/feedback", reviewer, json={
            "request_id":str(uuid4()),"station_id":"first","sequence":1,"playback_session_id":str(playback),
            "track_version_id":version,"selection":"history","value":-1,
            "comment":"The arrangement needs more room for the lead vocal.",
        })
        review, = _call(http, "GET", "/reputation/reviews", author)["items"]
        _call(http, "PUT", f"/reputation/reviews/{review['id']}/useful", author,
              json={"scope":"author","airing_id":str(playback)})
        assert _call(http, "GET", "/reputation", reviewer)["total"] == 5
        release = _call(http, "POST", "/music/releases", author, json={
            "kind":"ep","title":"Runtime EP","release_date":"2026-01-02","genre":"Рок","style":"Инди",
            "tracks":[{"title":"Runtime","track_version_id":version}], "visible":True,
            "cover":asset, "rights_cover":True, "label":"Example",
        })
        release_path = "/music/releases/" + release["id"] + "/favorite"
        _call(http, "PUT", release_path, reviewer, json={"favorite":True})
        _call(http, "PUT", release_path, reviewer, json={"favorite":False})

        post_payload = {"request_id":str(uuid4()),"kind":"event","title":"Runtime project","body":"Local fixture",
                        "image_id":project_image,"rights_image":True}
        post = _call(http, "POST", "/community/posts", author, json=post_payload)["id"]
        path = "/community/posts/" + post
        _call(http, "GET", path + "/image", reviewer)
        _call(http, "PUT", path + "/saved", reviewer, json={"enabled":True})
        _call(http, "PUT", path + "/saved", reviewer, json={"enabled":False})
        comment = _call(http, "POST", path + "/comments", reviewer,
                        json={"request_id":str(uuid4()),"body":"Test discussion"})["id"]
        _call(http, "DELETE", path + "/comments/" + comment, reviewer)
        _call(http, "POST", path + "/help", reviewer, status=404, json={"body":"Local contributions"})
        assert _call(http, "GET", "/reputation", reviewer)["total"] == 5
        _call(http, "PUT", path + "/image", author, json={"image_id":None})
        _call(http, "GET", path + "/image", reviewer, status=404)

        selection = _call(http, "POST", "/label/cases", owner, json={"version_id":version})["id"]
        case = "/label/cases/" + selection
        _call(http, "POST", case + "/notes", admin, json={"id":str(uuid4()),"message":"Internal note"})
        _call(http, "POST", case + "/requests", admin, json={"id":str(uuid4()),"kind":"credits"})
        _call(http, "GET", "/label/requests", author)
        _call(http, "GET", case, author, status=403)

        report_id = _call(http, "POST", "/reports", reviewer, json={
            "kind":"project","target":post,"category":"other","reason":"Local report exercise",
        })["id"]
        report = "/reports/" + report_id
        _call(http, "POST", report + "/decision", admin,
              json={"outcome":"supported","reason":"The fixture is sufficient."})
        _call(http, "POST", report + "/appeal", author, json={"reason":"Review the fixture again."})
        _call(http, "POST", report + "/review", owner,
              json={"outcome":"overturn","reason":"Review recorded independently."})

        notify = _call(http, "GET", "/notifications", author)
        _call(http, "PUT", "/notifications/preferences", author, json={**notify["preferences"],"quiet":"always"})
        _call(http, "GET", "/radio/preferences", author)
        _call(http, "PATCH", "/radio/player-preferences", author, json={"volume":45,"autoplay":False})
        _call(http, "POST", "/radio/selection", author, json={"filters":{},"save":"fixture"})
        _call(http, "GET", "/admin/insights", owner)
        forum = _call(http, "GET", "/forum", owner)
        internal = str(GROUP).removeprefix("-100")
        _call(http, "PUT", "/forum/settings", owner, json={
            "revision":forum["revision"],"queue_enabled":True,
            "bindings":[{"key":"airing:first","message_link":f"https://t.me/c/{internal}/42/600"}],
        })
        source = {"kind":"airing", "source":str(playback)}
        preview = _call(http, "POST", "/forum/preview", admin, json=source)
        queued = _call(http, "POST", "/forum/queue", admin, json={**source,"digest":preview["digest"]})
        _call(http, "DELETE", "/forum/queue/" + queued["id"], admin)
        _call(http, "GET", "/charts", author)
        with engine.connect() as db:
            track = db.scalar(text("SELECT track_id FROM live_uploads WHERE upload_id=:id"), {"id":upload})
        _call(http, "POST", f"/music/tracks/{track}/withdraw-broadcast", author,
              json={"track_version_id":version,"confirm":True})
        config = _call(http, "GET", "/admin/config", owner)
        _call(http, "PATCH", "/admin/config", owner, json={
            "expected_revision":config["revision"],"reason":"Local playback election",
            "patch":{"feature_flags.single_stream":True, "feature_flags.reputation_corrections":True,
                     "feature_flags.experimental_rankings":True},
        })
        awards = _call(http, "GET", "/reputation/awards", owner)["items"]
        event = next(award for award in awards if award["kind"]=="useful_review_by_author")
        correction = {"ids":event["ids"], "total":event["total"], "reason":"duplicate", "confirm":True}
        _call(http, "POST", "/reputation/corrections", admin, status=403, json=correction)
        _call(http, "POST", "/reputation/corrections", owner, json=correction)
        assert _call(http, "GET", "/reputation", reviewer)["total"] ==  0
        _call(http, "GET", "/charts?kind=participants", author)
        _call(http, "GET", "/music/me", author)
        playback_pref = _call(http, "GET", "/radio/preferences", reviewer)
        assert playback_pref["single_stream"] is True
        cookie = http.cookies.get("__Secure-zrd-radio", path="/radio/")
        assert cookie
        req = Request({"type":"http","headers":[(b"cookie", ("__Secure-zrd-radio=" + cookie).encode())]})
        req.state.stream_lease_enabled = True
        expired = uuid4()
        with engine.begin() as db:
            db.execute(text("""
                INSERT INTO zrd_extensions.stream_intents(id,user_id,session_digest,source,expires_at)
                VALUES(:id,:uid,'expired-fixture','live:main',now()-interval '1 minute')
            """), {"id":expired,"uid":reviewer_id})
        candidate = stream_lease.Requested(uuid4(), None, playback_pref["lease_scope"])
        intent = stream_lease.reserve(engine, req, REVIEWER_ID, "live:main", candidate)
        lease = stream_lease.activate(engine, intent)
        assert stream_lease.owns(engine, lease)
        with engine.connect() as db:
            assert db.scalar(text("SELECT 1 FROM zrd_extensions.stream_intents WHERE id=:id"), {"id":expired}) is None
        replacement = stream_lease.Requested(uuid4(), None, playback_pref["lease_scope"])
        next_intent = stream_lease.reserve(engine, req, REVIEWER_ID, "live:main", replacement)
        next_lease = stream_lease.activate(engine, next_intent)
        assert not stream_lease.owns(engine, lease) and stream_lease.owns(engine, next_lease)
        _call(http, "GET", "/admin/audit", owner)
        state = _call(http, "PUT", "/community/listener", reviewer,
                      json={"display_name": "Runtime listener", "discoverable": True,"interests":{"bio":"Private bio"}})
        assert state["display_name"] == "Runtime listener" and state["interests"]["bio"]=="Private bio"
        listener, = _call(http, "GET", "/community/people?kind=listener&q=runtime", author)["items"]
        assert listener["id"] != str(reviewer_id) and "interests" not in listener
        assert _call(http, "GET", "/community/listeners/" + listener["id"], author)["name"] == "Runtime listener"
        form = {"name": "Runtime artist", "genres": ["Рок"]}
        state = _call(http, "GET", "/music/me/page", author)
        published = _call(http, "PUT", "/music/me/page", author,
                          json={"action": "publish", "expected_revision": state["revision"], "form": form})
        assert published["published"] and published["form"]["genres"] == ["Рок"]
        artist_card, = _call(http, "GET", "/community/people?kind=artist&q=runtime", reviewer)["items"]
        assert artist_card["id"] == artist["artist_id"]
        for scope, action in (("public","hidden"),("bin","restored")):
            rows = _call(http,"GET","/materials/artist?scope="+scope,owner)["items"]
            record, = [item for item in rows if item["id"]==artist["artist_id"]]
            _call(http,"POST","/materials/artist/"+record["id"],owner,json={
                "revision":record["revision"], "fingerprint":record["fingerprint"],
                "action":action, "note":"Isolated role test"})
        assert _call(http,"GET","/music/me/page",author)["published"]
        assert fake_storage.return_value.__enter__.return_value.put.call_count == 5


def test_runtime_role_cannot_cross_the_ddl_and_ledger_boundaries(runtime):
    engine, _ = runtime
    for query in (
        "CREATE TABLE public.runtime_escape(i int)",
        "CREATE TABLE zrd_extensions.runtime_escape(i int)",
        "DELETE FROM zrd_extensions.upload_cancellations",
        "UPDATE zrd_extensions.reputation_events SET points=10000",
        "DELETE FROM zrd_extensions.report_actions",
        "DELETE FROM zrd_extensions.material_decisions",
        "UPDATE zrd_extensions.material_decisions SET revision=revision",
        "UPDATE zrd_extensions.reputation_corrections SET points=0",
        "UPDATE zrd_extensions.community_posts SET author_id=gen_random_uuid()",
        "UPDATE zrd_extensions.project_artwork SET sha256=repeat('0',64)",
        "UPDATE zrd_extensions.stream_intents SET expires_at=now()",
        "SELECT id FROM zrd_extensions.stream_intents FOR UPDATE SKIP LOCKED",
        "UPDATE live_uploads SET owner_id=gen_random_uuid()",
        "DELETE FROM zrd_extensions.track_edit_drafts",
        "DELETE FROM zrd_extensions.listener_profiles",
        "DELETE FROM zrd_extensions.artist_pages",
        "DELETE FROM zrd_extensions.release_tracklists",
        "DELETE FROM zrd_extensions.track_publications",
        "UPDATE zrd_extensions.track_publications SET source_sha256=source_sha256",
        "UPDATE zrd_extensions.track_publication_attempts SET owner_id=gen_random_uuid()",
        "DELETE FROM zrd_extensions.track_publication_events",
        "UPDATE zrd_extensions.track_publication_events SET status='published'",
        "UPDATE track_versions SET telegram_file_id=telegram_file_id",
        "UPDATE track_versions SET title=title",
        "DELETE FROM users",
        "DELETE FROM audit_log",
    ):
        with pytest.raises(DBAPIError) as error, engine.begin() as db:
            db.execute(text(query))
        assert error.value.orig.sqlstate == "42501"
