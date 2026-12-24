"""Author withdrawal before grant and while the decoder confirms the actual boundary."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from services.api import broadcast_rights, selection
from services.radio import live
from tests.test_api import URL, login
from tests.test_live import BOT, CC0, CHAT, insert


ARTIST = 871001
VERSION = "author-recording"


@pytest.fixture
def extension(engine, monkeypatch):
    with engine.begin() as db:
        db.execute(text("CREATE SCHEMA zrd_extensions"))
        created_runtime = not db.scalar(text("SELECT true FROM pg_roles WHERE rolname='zrd_runtime'"))
        if created_runtime:
            db.execute(text("CREATE ROLE zrd_runtime NOLOGIN"))
        db.execute(text("""
            CREATE ROLE zrd_withdraw_test_ddl NOLOGIN;
            GRANT USAGE,CREATE ON SCHEMA zrd_extensions TO zrd_withdraw_test_ddl;
            GRANT USAGE ON SCHEMA zrd_extensions TO zrd_runtime;
            SET LOCAL ROLE zrd_withdraw_test_ddl;
            SET LOCAL search_path=zrd_extensions;
        """))
        assert not db.scalar(text("SELECT has_schema_privilege('public','CREATE')"))
        cfg = Config()
        cfg.set_main_option("script_location", "migrations")
        cfg.set_main_option("version_locations", "migrations/extensions")
        cfg.set_main_option("path_separator", "os")
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "withdraw10")
        command.downgrade(cfg, "reports09")
        command.upgrade(cfg, "withdraw10")
        db.execute(text("RESET ROLE"))
        assert db.scalar(text("""
            SELECT has_table_privilege('zrd_runtime','zrd_extensions.broadcast_withdrawals','INSERT')
            AND NOT has_table_privilege('zrd_runtime','zrd_extensions.broadcast_withdrawals','UPDATE')
            AND NOT has_table_privilege('zrd_runtime','zrd_extensions.broadcast_withdrawals','DELETE')
        """))
    monkeypatch.setattr(broadcast_rights, "AUTHOR_RELEASE", True)
    monkeypatch.setattr(live, "redis", Mock(return_value=False))
    monkeypatch.setenv("TELEGRAM_STORAGE_CHAT_ID", str(CHAT))
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "synthetic_bot")
    try:
        yield cfg
    finally:
        with engine.begin() as db:
            db.execute(text("DROP SCHEMA zrd_extensions CASCADE"))
            db.execute(text("DROP ROLE zrd_withdraw_test_ddl"))
            if created_runtime:
                db.execute(text("DROP ROLE zrd_runtime"))


def recorded(db, *, allowed=True):
    owner = db.scalar(text("SELECT id FROM users WHERE telegram_id=:uid"), {"uid": ARTIST})
    track = db.scalar(text("INSERT INTO tracks(owner_id) VALUES(:owner) RETURNING id"), {"owner": owner})
    params = {"owner": owner, "track": track, "version": VERSION, "chat": CHAT, "bot": BOT,
              "sha": CC0, "allowed": allowed}
    db.execute(text("INSERT INTO feedback_versions VALUES(:version,:owner)"), params)
    db.execute(text("""
        INSERT INTO track_versions(track_version_id,track_id,owner_id,title,genre,style,version_no,status,
            approved_at,broadcast_allowed,preview_allowed,telegram_message_id,telegram_file_id,telegram_file_unique_id,
            size_bytes,sha256,bot_id,chat_id)
        VALUES(:version,:track,:owner,'Тест','Рок','Инди',1,'finished',now(),:allowed,true,
            1,'file','unique',10000,:sha,:bot,:chat)
    """), params)
    upload = db.scalar(text("""
        INSERT INTO live_uploads(request_id,owner_id,artist,title,genre,style,rights_music,rights_radio,
            status,reviewed_at,reviewer_id,duration_seconds,track_version_id,track_id)
        VALUES(gen_random_uuid(),:owner,'Дуэт','Тест','Рок','Инди',true,true,'approved',now(),
            (SELECT id FROM users WHERE role='owner'),60,:version,:track) RETURNING upload_id
    """), params)
    return track, upload


def historical_vote(db):
    air = db.scalar(text("""
        INSERT INTO playback_sessions(playback_session_id,track_version_id,station_id,sequence,created_at,ends_at)
        VALUES(gen_random_uuid(),:version,'main',1,now()-interval '48 hours',now()-interval '47 hours')
        RETURNING playback_session_id
    """), {"version": VERSION})
    request = db.execute(text("""
        INSERT INTO feedback_requests(voter_id,request_id,body_hash)
        SELECT id,gen_random_uuid(),decode(repeat('00',32),'hex') FROM users WHERE role='owner'
        RETURNING voter_id,request_id
    """)).one()
    db.execute(text("""
        INSERT INTO feedback_events(voter_id,request_id,playback_session_id,track_version_id,
            selection,value,active,revision)
        VALUES(:user,:request,:air,:version,'history',1,true,1)
    """), {"user": request.voter_id, "request": request.request_id, "air": air, "version": VERSION})


def action(track):
    return URL + f"/music/tracks/{track}/withdraw-broadcast"


BODY = {"track_version_id": VERSION, "confirm": True}


def test_withdrawal_keeps_history_and_prevents_public_and_personal_reselection(api, engine, extension):
    author, staff = login(api, ARTIST), login(api)
    with engine.begin() as db:
        track, upload = recorded(db)
        historical_vote(db)
        assert live.select_track(db, BOT, CHAT)[0].version == VERSION
        assert selection.receipt(db, f"{BOT}:synthetic", VERSION).file_id == "file"
    assert api.post(action(track),headers=author,json={**BODY,"confirm": False}).status_code == 422
    assert api.post(action(track),headers=staff,json=BODY).status_code == 404
    assert api.post(action(track),json=BODY).status_code == 401
    result = api.post(action(track),headers=author,json=BODY)
    assert result.status_code == 200 and result.json()["allowed"] is False, result.text
    assert api.post(action(track),headers=author,json=BODY).json() == result.json()
    route = URL + f"/moderation/tracks/{upload}/broadcast"
    response = api.put(route,headers=staff,json={"enabled": True})
    assert response.status_code == 409 and response.json()["error"]["code"] == "broadcast_withdrawn"
    with engine.begin() as db:
        assert live.select_track(db, BOT, CHAT)[0] is None
        with pytest.raises(HTTPException) as err:
            selection.receipt(db, f"{BOT}:synthetic", VERSION)
        assert err.value.status_code == 404
        assert db.scalar(text("SELECT count(*) FROM playback_sessions WHERE track_version_id=:v"), {"v": VERSION}) == 1
        row = db.execute(text("""
            SELECT t.visible,v.approved_at,v.withdrawn_at,v.preview_allowed,v.broadcast_allowed
            FROM tracks t JOIN track_versions v ON t.id=v.track_id WHERE v.track_version_id=:v
        """), {"v": VERSION}).one()
        assert row.visible and row.approved_at and row.withdrawn_at is None and row.preview_allowed
        assert row.broadcast_allowed is False
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.broadcast_withdrawals")) == 1
        assert db.scalar(text("SELECT count(*) FROM audit_log WHERE action='music.broadcast_withdrawn'")) == 1
        with pytest.raises(DBAPIError, match="retain author broadcast withdrawals"), db.begin_nested():
            db.execute(text("DELETE FROM zrd_extensions.broadcast_withdrawals"))
        insert(db, "unrelated")
        assert live.select_track(db, BOT, CHAT)[0].version == "unrelated"
    card = api.get(URL + f"/music/tracks/{track}", headers=staff).json()["versions"][0]
    assert (card["plays"], card["likes"], card["audio_url"]) == (1, 1, URL + f"/music/audio/{VERSION}")
    assert "broadcast_control" not in card
    own = api.get(URL + f"/music/tracks/{track}", headers=author).json()["versions"][0]
    assert own["broadcast_control"] == result.json()


def test_ledger_only_release_cannot_accept_a_new_withdrawal(api, engine, extension, monkeypatch):
    monkeypatch.setattr(broadcast_rights, "AUTHOR_RELEASE", False)
    author = login(api, ARTIST)
    with engine.begin() as db:
        track, _ = recorded(db)
    own = api.get(URL + f"/music/tracks/{track}", headers=author).json()["versions"][0]
    assert "broadcast_control" not in own
    assert api.post(action(track), headers=author, json=BODY).status_code == 409
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.broadcast_withdrawals")) == 0


def test_concurrent_moderation_cannot_restore_an_author_withdrawal(api, engine, extension):
    author, staff = login(api, ARTIST), login(api)
    with engine.begin() as db:
        track, upload = recorded(db, allowed=False)
    gate = Barrier(2)
    route = URL + f"/moderation/tracks/{upload}/broadcast"

    def remove():
        gate.wait(5)
        return api.post(action(track),headers=author,json=BODY).status_code

    def approve():
        gate.wait(5)
        return api.put(route,headers=staff,json={"enabled": True}).status_code

    with ThreadPoolExecutor(2) as pool:
        withdrawal, permit = pool.submit(remove), pool.submit(approve)
        assert withdrawal.result(10) == 200
        assert permit.result(10) in (200, 409)
    assert api.put(route,headers=staff,json={"enabled": True}).status_code == 409
    with engine.connect() as db:
        assert not db.scalar(text("SELECT broadcast_allowed FROM track_versions WHERE track_version_id=:v"), {"v": VERSION})
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.broadcast_withdrawals")) == 1


def test_prepared_track_is_rejected_if_withdrawn_before_scheduler_handoff(api, engine, extension, tmp_path):
    author = login(api, ARTIST)
    station = live.Scheduler(engine, SimpleNamespace(_bot_id=BOT, _chat_id=CHAT), None)
    with engine.begin() as db:
        track, _ = recorded(db)
        selected, _ = station.pick(db)
    path = tmp_path / "prepared.mp3"
    path.touch()
    station.ready = live.Item(selected, path, float("inf"))
    assert api.post(action(track),headers=author,json=BODY).status_code == 200
    assert station.take() is None and not path.exists()
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM playback_sessions")) == 0


def test_no_new_airing_after_withdrawal_during_issued_handoff(api, engine, extension, tmp_path):
    author = login(api, ARTIST)
    station = live.Scheduler(engine, SimpleNamespace(_bot_id=BOT, _chat_id=CHAT), None)
    with engine.begin() as db:
        track, _ = recorded(db)
        selected, _ = station.pick(db)
    path = tmp_path / "handed-off.mp3"
    path.touch()
    station.ready = live.Item(selected, path, float("inf"))
    marker = station.take()
    assert marker and marker == station.issued.marker and str(path) not in marker
    assert api.post(action(track),headers=author,json=BODY).status_code == 200
    with station.grant(marker) as uri:
        assert uri is None and station.issued is None and not path.exists()
    station.heard(marker)
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM playback_sessions")) == 0


def test_granted_decoder_serializes_withdrawal_only_to_the_first_marker(api, engine, extension, tmp_path):
    author = login(api, ARTIST)
    station = live.Scheduler(engine, SimpleNamespace(_bot_id=BOT, _chat_id=CHAT), None)
    with engine.begin() as db:
        track, _ = recorded(db)
        selected, _ = station.pick(db)
    path = tmp_path / "granted.mp3"
    path.touch()
    station.ready = live.Item(selected, path, float("inf"))
    marker = station.take()
    with ThreadPoolExecutor(1) as pool:
        with station.grant(marker) as uri:
            assert uri and uri.endswith(str(path))
            # A concurrent withdrawal cannot commit before the actual ICY start.
            with engine.begin() as contender:
                assert contender.scalar(text("""
                    SELECT 1 FROM live_uploads WHERE track_version_id=:v FOR UPDATE SKIP LOCKED
                """),{"v":VERSION}) is None
            future = pool.submit(api.post,action(track),headers=author,json=BODY)
            station.heard(marker)
        assert future.result(5).status_code==200
    with engine.connect() as db:
        assert db.scalar(text("""
            SELECT p.created_at<=w.withdrawn_at FROM playback_sessions p
            JOIN zrd_extensions.broadcast_withdrawals w USING(track_version_id)
        """))
        assert station.pick(db)[0] is None
