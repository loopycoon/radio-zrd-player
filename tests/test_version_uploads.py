"""Reproduce the v2 schema only inside disposable PostgreSQL test schemas."""

import re
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from services.api import selection
from services.api.studio import versions_enabled
from services.radio import live as scheduler
from services.worker.synthetic import write_mp3
from tests.test_api import CONFIG, URL, login
from tests.test_live_uploads import (AUTHOR, BOT, CHANNEL, FORM, UPLOAD, _draft, _review,
                                     _submit, live, mp3)  # noqa: F401
from tests.test_studio import meta, studio  # noqa: F401


@pytest.fixture
def versioned(studio, engine, monkeypatch):  # noqa: F811
    address = engine.url
    if (address.host, address.database, address.username) != ("db", "zrd_lab", "zrd"):
        pytest.skip("versions fixture requires a disposable PostgreSQL container")
    with engine.begin() as db:
        schema = db.scalar(text("SELECT current_schema()"))
        assert re.fullmatch(r"test_[0-9a-f]{32}", schema)
        if db.scalar(text("SELECT version_num FROM alembic_version")) != "0008":
            pytest.skip("this fixture reproduces 0009 from the 0008 baseline")
        key = db.scalar(text("""
            SELECT pg_get_constraintdef(c.oid)
            FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid
            WHERE c.conrelid='live_uploads'::regclass
              AND c.conname='live_uploads_track_id_key' AND c.contype='u'
              AND t.relnamespace=to_regnamespace(current_schema())
              AND t.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user)
        """))
        assert key == "UNIQUE (track_id)"
        assert db.scalar(text("SELECT count(*) FROM live_uploads")) == 0
        assert not versions_enabled(db)
        db.execute(text("""
            SET LOCAL lock_timeout='4s';
            ALTER TABLE live_uploads DROP CONSTRAINT live_uploads_track_id_key;
            CREATE INDEX uploads_by_track ON live_uploads(track_id);
        """))
        assert versions_enabled(db)
    monkeypatch.setattr(scheduler, "redis", Mock(return_value=False))
    try:
        yield studio
    finally:
        # Only the synthetic author's receipts can have been added to this test schema.
        with engine.begin() as db:
            assert db.scalar(text("SELECT current_schema()")) == schema
            db.execute(text("""
                DELETE FROM live_uploads WHERE owner_id=(SELECT id FROM users WHERE telegram_id=:author)
            """), {"author": AUTHOR})
            assert db.scalar(text("SELECT count(*) FROM live_uploads")) == 0
            db.execute(text("""
                SET LOCAL lock_timeout='4s';
                ALTER TABLE live_uploads ADD CONSTRAINT live_uploads_track_id_key UNIQUE(track_id);
                DROP INDEX uploads_by_track;
            """))
            assert not versions_enabled(db)


def start_playback(station, path):
    with station.engine.connect() as db:
        recording, _ = station.pick(db)
    path.touch()
    station.ready = scheduler.Item(recording, path, float("inf"))
    assert station.take()
    mark = station.issued.marker
    with station.grant(mark) as uri:
        assert uri
        station.heard(mark)
    return mark


def test_author_adds_v2_with_separate_audio_feedback_and_history(versioned, engine, mp3, tmp_path):  # noqa: F811
    api = versioned.api
    owner, author = login(api), login(api, AUTHOR)
    first = _draft(api, author, details=meta())
    receipt = _submit(api, author, first, mp3[0])
    assert receipt.status_code == 200 and _review(api, owner, first).status_code == 200
    old = receipt.json()
    track = old["track_id"]
    details = URL + "/music/tracks/" + track
    assert api.get(details, headers=author).json()["can_upload_version"] is True
    assert "can_upload_version" not in api.get(details, headers=owner).json()
    url = UPLOAD + "/options?previous_track=" + track
    assert api.get(url, headers=author).json()["previous_track"]["id"] == track
    assert api.get(url, headers=owner).status_code == 404
    # Even a complete professional profile never authorizes a version of another artist's track.
    page = URL+"/music/me/page"
    revision = api.get(page, headers=owner).json()["revision"]
    assert api.put(page, headers=owner,json={"action":"publish","expected_revision":revision,
                                              "form":{"name":"Второй артист","genres":["Рок"]}}).status_code==200
    previous = meta(previous_track=track)
    assert api.post(UPLOAD, headers=owner, json={**FORM, "details": previous,
                                                 "request_id": str(uuid4())}).status_code == 404
    second = _draft(api, author, details=previous)
    assert _submit(api, author, second, mp3[0]).status_code == 409
    result = _submit(api, author, second, mp3[1])
    assert result.status_code == 200, result.text
    new = result.json()
    assert new["track_id"] == track and new["track_version_id"] != old["track_version_id"]
    assert len(versioned.files) == 2 and new["sha256"] != old["sha256"]
    station = scheduler.Scheduler(engine, SimpleNamespace(_bot_id=BOT, _chat_id=CHANNEL), None)
    old_mark = start_playback(station, tmp_path / "prior.mp3")
    assert station.active.track.version == old["track_version_id"]
    reply = api.post(URL + "/feedback", headers=owner, json={
        "station_id": "main", "sequence": 1, "playback_session_id": old_mark.rsplit("-", 1)[1],
        "track_version_id": old["track_version_id"], "selection": "history", "value": 1,
        "comment": "Обратная связь к первой версии.", "request_id": str(uuid4()),
    })
    assert reply.status_code == 200 and reply.json()["likes"] == 1
    assert _review(api, owner, second).status_code == 200
    start_playback(station, tmp_path / "latest.mp3")
    assert station.active.track.version == new["track_version_id"]
    with engine.connect() as db:
        assert selection.receipt(db, f"{BOT}:synthetic", new["track_version_id"]).sha256 == new["sha256"]
        with pytest.raises(HTTPException) as unavailable:
            selection.receipt(db, f"{BOT}:synthetic", old["track_version_id"])
        assert unavailable.value.status_code == 404
    latest, earlier = api.get(details, headers=author).json()["versions"]
    assert (latest["version_no"], latest["plays"], latest["likes"]) == (2,1,0)
    assert (earlier["version_no"], earlier["plays"], earlier["likes"]) == (1,1,1)
    assert earlier["comments"] == ["Обратная связь к первой версии."]


def test_replacement_does_not_consume_a_second_slot(versioned, engine, mp3, tmp_path):  # noqa: F811
    api = versioned.api
    owner, author = login(api), login(api, AUTHOR)
    assert api.patch(CONFIG, headers=owner, json={
        "expected_revision": 1, "reason": "Проверка лимита",
        "patch": {"uploads.queue_limit_per_user": 1},
    }).status_code == 200
    first = _draft(api, author, details=meta())
    one = _submit(api, author, first, mp3[0])
    assert one.status_code == 200 and _review(api, owner, first).status_code == 200
    second = _draft(api, author, details=meta(previous_track=one.json()["track_id"]))
    two = _submit(api, author, second, mp3[1])
    assert two.status_code == 200 and _review(api, owner, second).status_code == 200
    different = tmp_path / "another-track.mp3"
    write_mp3(different, seconds=8, sample_rate=44100, frequency=550)
    other = _draft(api, author, details=meta())
    separate = _submit(api, author, other, different.read_bytes())
    assert separate.status_code == 200
    outcome = _review(api, owner, other)
    assert outcome.status_code == 409 and outcome.json()["error"]["code"] == "queue_full"
    with engine.connect() as db:
        assert scheduler.select_track(db, BOT, CHANNEL)[0].version == two.json()["track_version_id"]
        undone = db.execute(text("""
            SELECT u.status,v.approved_at,v.broadcast_allowed
            FROM live_uploads u JOIN track_versions v USING(track_version_id)
            WHERE v.track_version_id=:version
        """), {"version": separate.json()["track_version_id"]}).first()
        assert (undone.status, undone.approved_at, undone.broadcast_allowed) == ("pending",None,False)
