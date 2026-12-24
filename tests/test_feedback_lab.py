"""Common feedback API, synthetic airings and real sessions in isolated PostgreSQL schemas."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import event as sql_event
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from services.api import feedback
from services.api.feedback import register_airing
from tests.fixtures import OWNER_ID
from tests.test_api import CONFIG, URL, login

PATH = URL + "/feedback"
FIRST = dict(station_id="test-a", sequence=1, playback_session_id="a"*32, track_version_id="tone-440")
NEXT = dict(station_id="test-a", sequence=2, playback_session_id="b"*32, track_version_id="tone-880")
REPEAT = dict(station_id="test-b", sequence=1, playback_session_id="c"*32, track_version_id="tone-440")
EMPTY = {"likes": 0, "dislikes": 0, "comments": []}
REASON = "В конце записи заметно меняется уровень сигнала."
AUTHOR = OWNER_ID + 2


def post_body(event=FIRST, *, value=1, comment=None, selection="cursor"):
    if comment is None:
        comment = REASON if value == 1 else ""
    return dict(**event, selection=selection, value=value, comment=comment, request_id=str(uuid4()))


@pytest.fixture
def airings(engine):
    with engine.begin() as db:
        author = db.scalar(text("INSERT INTO users(telegram_id) VALUES (:id) RETURNING id"),
                           {"id": AUTHOR})
        for event in [FIRST, NEXT, REPEAT]:
            register_airing(db, **event, owner_id=author)
    return author


def read(api, headers, event=FIRST):
    response = api.get(PATH, params={"track_version_id": event["track_version_id"]}, headers=headers)
    assert response.status_code == 200
    return response.json()


def test_empty_database_has_no_synthetic_fallback(api):
    headers = login(api)
    assert read(api, headers) == EMPTY
    assert api.post(PATH, json=post_body(), headers=headers).status_code == 409
    assert api.get("/lab/feedback", headers=headers).status_code == 404


def test_withdraw_scoped_id_retries_preserve_comments_and_new_votes(api, airings):
    headers = login(api)
    other = login(api, OWNER_ID + 1)
    query = {"track_version_id": FIRST["track_version_id"], "include_vote": True}
    original = post_body(comment="Отличное звучание баса во втором куплете.")
    assert api.post(PATH, headers=headers, json=original).is_success
    own = api.get(PATH, headers=headers, params=query).json()
    assert own["my_vote"] == {"request_id": original["request_id"], "value": 1}
    assert own["can_change"] and own["minimum_comment"] == 30
    assert api.get(PATH, headers=other, params=query).json()["my_vote"] is None
    remove = {**post_body(REPEAT, value=None), "withdraw_vote_id": original["request_id"]}
    assert api.post(PATH, headers=other, json=remove).status_code == 409
    assert api.post(PATH, headers=headers, json={**remove, "value": 1}).status_code == 422
    assert api.post(PATH, headers=headers, json=remove).json()["likes"] == 0
    assert api.post(PATH, headers=headers, json=remove).json()["likes"] == 0
    assert read(api, headers)["comments"][0]["comment"] == original["comment"]
    assert api.post(PATH, headers=headers, json=post_body()).is_success
    assert api.post(PATH, headers=headers, json=remove).json()["likes"] == 1
    stale = dict(remove, request_id=str(uuid4()))
    assert api.post(PATH, headers=headers, json=stale).status_code == 409
    assert read(api, headers)["likes"] == 1


def test_delayed_cursor_vote_change_and_comment(api, engine, airings):
    headers = login(api)
    dislike = post_body(value=-1, comment=REASON)
    first = {"playback_session_id": FIRST["playback_session_id"], "comment": REASON}
    response = api.post(PATH, json=dislike, headers=headers)
    assert response.json() == {"track_version_id": FIRST["track_version_id"],
                               "playback_session_id": FIRST["playback_session_id"],
                               "request_id": dislike["request_id"],
                               "likes": 0, "dislikes": 1, "comments": [first]}
    assert read(api, headers, NEXT) == EMPTY
    change = post_body(REPEAT, selection="history")
    assert api.post(PATH, json=change, headers=headers).json()["likes"] == 1
    positive = {"playback_session_id": REPEAT["playback_session_id"], "comment": REASON}
    second = {"playback_session_id": REPEAT["playback_session_id"], "comment": "Повтор"}
    comment = post_body(REPEAT, value=None, comment="Повтор", selection="history")
    assert api.post(PATH, json=comment, headers=headers).status_code == 200
    assert read(api, headers) == {"likes": 1, "dislikes": 0, "comments": [first, positive, second]}
    assert api.post(PATH, json=dislike, headers=headers).json()["likes"] == 1
    assert api.post(PATH, json=post_body(NEXT), headers=headers).json()["likes"] == 1
    with engine.connect() as db:
        assert db.execute(text("""
            SELECT p.station_id, p.sequence, e.selection, e.active FROM feedback_events e
            JOIN playback_sessions p USING(playback_session_id) ORDER BY e.created_at LIMIT 2
        """)).all() == [("test-a", 1, "cursor", False), ("test-b", 1, "history", True)]


def test_session_and_city_required(api, engine, airings):
    revoked = login(api)
    api.post(URL + "/auth/logout", headers=revoked)
    expired = login(api)
    with engine.begin() as db:
        db.execute(text("UPDATE sessions SET expires_at=clock_timestamp() - interval '1 second'"))
    for headers, status in [
        ({}, 401), ({"Authorization": "Bearer forged"}, 401), (revoked, 401),
        (expired, 401), (login(api, OWNER_ID+1, city=False), 403),
    ]:
        assert api.post(PATH, headers=headers, json=post_body()).status_code == status
        assert api.get(PATH + "?track_version_id=tone-440", headers=headers).status_code == status


def test_session_expires_during_processing(api, engine, airings, monkeypatch):
    headers = login(api)
    original = feedback._record

    def delayed_record(db, *args):
        db.execute(text("UPDATE sessions SET expires_at=clock_timestamp()+interval '10 ms'"))
        original(db, *args)
        db.execute(text("SELECT pg_sleep(0.03)"))

    monkeypatch.setattr(feedback, "_record", delayed_record)
    assert api.post(PATH, json=post_body(), headers=headers).status_code == 401
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM feedback_requests")) == 0
        assert db.scalar(text("SELECT count(*) FROM feedback_events")) == 0


def test_author_cannot_vote(api, airings):
    headers = login(api, AUTHOR)
    for value in (1, -1):
        response = api.post(PATH, json=post_body(value=value, comment=REASON), headers=headers)
        assert response.status_code == 403 and response.json()["error"]["code"] == "self_vote"
    assert read(api, headers) == EMPTY


def test_no_rebinding_on_replay_or_forgery(api, engine, airings):
    headers = login(api)
    for patch in [{"sequence": 2}, {"station_id": "test-b"}, {"track_version_id": "tone-880"},
                  {"playback_session_id": "d"*32, "selection": "history"}]:
        result = api.post(PATH, headers=headers, json={**post_body(), **patch})
        assert result.status_code == 409 and result.json()["error"]["code"] == "wrong_airing"
    with engine.begin() as db:
        source = text("SELECT created_at FROM playback_sessions WHERE playback_session_id=:id")
        params = {"id": UUID(FIRST["playback_session_id"])}
        created = db.scalar(source, params)
        register_airing(db, **FIRST, owner_id=airings)
        assert db.scalar(source, params) == created
        for patch in [dict(station_id="other"), dict(sequence=4), dict(track_version_id="other")]:
            with pytest.raises(ValueError, match="conflicting_playback"):
                register_airing(db, **{**FIRST, **patch}, owner_id=airings)
        other = db.scalar(text("SELECT id FROM users WHERE role='owner'"))
        with pytest.raises(ValueError):
            register_airing(db, **FIRST, owner_id=other)
        assert db.scalar(text("SELECT count(*) FROM feedback_versions")) == 2
        db.execute(text("UPDATE playback_sessions SET ends_at=clock_timestamp()"))
    for statement in ["UPDATE playback_sessions SET station_id='other'",
                      "UPDATE feedback_versions SET owner_id=owner_id"]:
        with pytest.raises(DBAPIError), engine.begin() as db:
            db.execute(text(statement))
    assert read(api, headers) == EMPTY
    assert api.post(PATH, json=post_body(selection="history"), headers=headers).status_code == 200


def test_payload_validation(api, airings):
    headers = login(api)
    for patch in [
        {"station_id": ""}, {"sequence": True}, {"playback_session_id": ""}, {"selection": "now"},
        {"value": False}, {"value": 1.0}, {"value": "1"}, {"value": 0}, {"user_id": 1},
        {"value": None, "comment": " \u200b\n"}, {"comment": "hello\x00"}, {"value": -1, "comment": ""},
        {"comment": ""}, {"comment": "👍"*35}, {"value": -1, "comment": "а"*50}, {"value": -1, "comment": "слишком короткий"},
        {"request_id": "not-uuid"}, {"track_version_id": "\x00"},
    ]:
        assert api.post(PATH, headers=headers, json={**post_body(), **patch}).status_code == 422
    assert api.post(PATH, headers=headers, content=b"x"*32769).status_code == 413
    assert read(api, headers) == EMPTY


def test_owner_settings_apply_to_next_request(api, engine, airings):
    headers = login(api)
    assert api.patch(CONFIG, headers=headers, json={
        "expected_revision": 1, "reason": "Проверка настроек",
        "patch": {"ratings.min_dislike_comment_chars": 5,
                  "ratings.allow_vote_change_and_withdrawal": False},
    }).status_code == 200
    short = post_body(value=-1, comment="Резко")
    assert api.post(PATH, json=short, headers=headers).status_code == 200
    assert api.post(PATH, json=post_body(), headers=headers).status_code == 403
    assert read(api, headers)["dislikes"] == 1
    with engine.connect() as db:
        assert db.scalar(text("SELECT revision FROM feedback_events")) == 2


def test_reauthorization_comments_and_request_conflicts(api, engine, airings):
    headers = login(api)
    comment = post_body(value=None, comment=REASON)
    response = api.post(PATH, headers=headers, json=comment)
    assert response.status_code == 200
    api.post(URL + "/auth/logout", headers=headers)
    headers = login(api)
    hyphenated = str(UUID(comment["playback_session_id"]))
    retry = {**comment, "playback_session_id": hyphenated}
    assert api.post(PATH, headers=headers, json=retry).json() == response.json()
    conflict = api.post(PATH, headers=headers, json={**comment, "comment": "другой"})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_conflict"
    for vote in [None, -1, 1, -1]:
        body = post_body(value=vote, comment=REASON)
        assert api.post(PATH, json=body, headers=headers).status_code == 200
    assert read(api, headers)["comments"] == response.json()["comments"]
    other = login(api, OWNER_ID+1)
    assert api.post(PATH, json=comment, headers=other).status_code == 200
    assert api.post(PATH, json=post_body(), headers=other).status_code == 200
    result = read(api, headers)
    assert result["likes"] == result["dislikes"] == 1
    assert len(result["comments"]) == 2
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM feedback_comments")) == 2


def test_repeat_same_vote_new_airing_comment(api, airings):
    headers = login(api)
    for event in [FIRST, REPEAT, REPEAT]:
        body = post_body(event, value=-1, comment=REASON)
        assert api.post(PATH, json=body, headers=headers).status_code == 200
    result = read(api, headers)
    assert result["dislikes"] == 1
    assert [c["playback_session_id"] for c in result["comments"]] == [
        FIRST["playback_session_id"], REPEAT["playback_session_id"]
    ]


def test_atomic_rollback_on_insert_failure(api, engine, airings):
    headers = login(api)
    assert api.post(PATH, headers=headers, json=post_body()).status_code == 200
    with engine.begin() as db:
        db.execute(text("ALTER TABLE feedback_events ADD CHECK (value=1)"))
    with pytest.raises(IntegrityError):
        api.post(PATH, headers=headers, json=post_body(value=-1, comment=REASON))
    assert read(api, headers) == {**EMPTY, "likes": 1, "comments":[
        {"comment":REASON, "playback_session_id":FIRST["playback_session_id"]}]}
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM feedback_requests")) == 1


@pytest.mark.parametrize("same_id", [True, False])
def test_parallel_first_votes(api, engine, airings, same_id):
    start = Barrier(6)
    headers = login(api)
    body = post_body(value=-1, comment=REASON)

    def submit():
        start.wait(timeout=10)
        payload = body if same_id else {**body, "request_id": str(uuid4())}
        return api.post(PATH, json=payload, headers=headers).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(submit) for _ in range(6)]
        assert all(job.result(timeout=15) == 200 for job in jobs)
    assert read(api, headers) == {
        "likes": 0, "dislikes": 1,
        "comments": [{"playback_session_id": FIRST["playback_session_id"], "comment": REASON}],
    }
    with engine.connect() as db:
        n = db.scalar(text("SELECT count(*) FROM feedback_requests"))
        assert n == (1 if same_id else 6)
        assert db.scalar(text("SELECT count(*) FROM feedback_events")) == 1


def test_feedback_migration_reverse_and_restore(engine):
    with engine.begin() as db:
        cfg = Config("alembic.ini")
        cfg.attributes["connection"] = db
        command.downgrade(cfg, "0002")
        assert db.scalar(text("SELECT to_regclass('feedback_events')")) is None
        assert db.scalar(text("SELECT count(*) FROM users")) == 1
        command.upgrade(cfg, "head")
        assert db.scalar(text("SELECT count(*) FROM feedback_events")) == 0


@pytest.mark.parametrize("logout", [True, False])
def test_waiting_vote_cannot_outlive_session_or_block_forever(api, engine, airings, logout):
    headers = login(api)
    waiting = Event()

    def mark_wait(_db, _cursor, statement, *_):
        if "pg_advisory_xact_lock" in statement:
            waiting.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with engine.begin() as db:
            uid = db.scalar(text("SELECT id FROM users WHERE role='owner'"))
            db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                       {"key": "zrd.feedback." + str(uid)})
            sql_event.listen(engine, "before_cursor_execute", mark_wait)
            try:
                job = pool.submit(api.post, PATH, headers=headers, json=post_body())
                assert waiting.wait(timeout=5)
                if logout:
                    assert api.post(URL + "/auth/logout", headers=headers).status_code == 200
                else:
                    assert job.result(timeout=6).status_code == 503
            finally:
                sql_event.remove(engine, "before_cursor_execute", mark_wait)
        if logout:
            assert job.result(timeout=5).status_code == 401
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM feedback_requests")) == 0
