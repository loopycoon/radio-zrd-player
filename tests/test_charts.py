"""Verify charts and history using the real PostgreSQL feedback constraints."""

import hashlib
import json
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import text

from tests.test_api import URL, login


ROOT = URL + "/charts"


def identity(db, uid):
    return db.scalar(text("SELECT id FROM users WHERE telegram_id=:uid"), {"uid": uid})


def recording(db, uid, version, title, *, track=None, number=1, public=True, withdrawn=False, approved=True):
    if track is None:
        track = db.scalar(text("INSERT INTO tracks(owner_id,visible) VALUES(:artist,:visible) RETURNING id"),
                          {"artist": uid, "visible": public})
    db.execute(text("INSERT INTO feedback_versions VALUES(:version,:artist)"), {"version": version, "artist": uid})
    db.execute(text("""
        INSERT INTO track_versions(track_version_id,track_id,owner_id,title,genre,style,version_no,status,
            approved_at,withdrawn_at)
        VALUES(:version,:track,:artist,:title,'Рок','Инди',:number,'demo',
            CASE WHEN :approved THEN now() END,CASE WHEN :withdrawn THEN now() END)
    """), {"version": version, "artist": uid, "track": track, "title": title, "number": number,
           "withdrawn": withdrawn, "approved": approved})
    return track


def air(db, version, start):
    airing = uuid4()
    db.execute(text("""
        INSERT INTO playback_sessions(playback_session_id,track_version_id,station_id,sequence,created_at)
        VALUES(:air,:version,'indie',1,:stamp)
    """), {"air": airing, "version": version, "stamp": start})
    return airing


def event(db, voter, recording_id, airing, stamp, *, vote=1, comment=None, active=True):
    record = dict(uid=voter, version=recording_id, air=airing, stamp=stamp,
                  request=uuid4(), vote=vote, active=active, comment=comment)
    db.execute(text("""
        INSERT INTO feedback_requests(voter_id,request_id,body_hash,created_at)
        VALUES(:uid,:request,sha256(uuid_send(CAST(:request AS uuid))),:stamp)
    """), record)
    if comment:
        record["hash"] = hashlib.sha256(comment.encode()).digest()
        db.execute(text("""
            INSERT INTO feedback_comments(voter_id,playback_session_id,comment_hash,comment,created_at)
            VALUES(:uid,:air,:hash,:comment,:stamp)
        """), record)
    else:
        record["hash"] = None
    db.execute(text("""
        INSERT INTO feedback_events(voter_id,request_id,playback_session_id,track_version_id,selection,value,
            active,comment_hash,revision,created_at)
        VALUES(:uid,:request,:air,:version,'history',:vote,:active,:hash,1,:stamp)
    """), record)


def test_track_ranking_uses_latest_approved_version_and_current_unique_votes(api, engine):
    author, listener = login(api, 4151), login(api, 4152)
    assert api.get(ROOT).status_code == 401
    with engine.begin() as db:
        uid = identity(db, 4151)
        voters = db.execute(text("INSERT INTO users(telegram_id) SELECT generate_series(4180,4192) RETURNING id")).scalars().all()
        now = db.scalar(text("SELECT clock_timestamp()"))
        old = now - timedelta(days=40)
        track = recording(db, uid, "initial", "Предыдущая версия")
        recording(db, uid, "latest", "Последняя версия", track=track, number=2)
        recording(db, uid, "pending", "Черновик", track=track, number=3, approved=False)
        recording(db, uid, "hidden", "Приватная запись", public=False)
        recording(db, uid, "retired", "Отозванная запись", withdrawn=True)
        recording(db, uid, "low", "Девять голосов")
        sources = {key: air(db, key, old) for key in ("initial", "latest", "hidden", "retired", "low")}
        for key in ("initial", "hidden", "retired"):
            for voter in voters[:12]:
                event(db, voter, key, sources[key], old)
        for voter in voters[:9]:
            event(db, voter, "low", sources["low"], now)
        event(db, voters[0], "latest", sources["latest"], old, active=False)
        for voter in voters[1:10]:
            event(db, voter, "latest", sources["latest"], now)
        event(db, voters[10], "latest", sources["latest"], old)
        event(db, voters[0], "latest", sources["latest"], now, vote=-1, comment="Корректный тестовый отзыв с замечанием.")
        event(db, voters[11], "latest", sources["latest"], now, active=False)
        event(db, uid, "latest", sources["latest"], now)
    result = api.get(ROOT, headers=author)
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["minimum_votes"] == 10 and data["total"] == 1
    row, = data["items"]
    assert row["track_version_id"] == "latest" and row["version_no"] == 2 and row["rank"] == 1
    assert row["votes"] == 11 and 90 < row["approval_percent"] < 92 and 50 < row["score"] < 91
    assert data["mine"][0]["rank"] == 1
    assert api.get(ROOT, headers=listener).json()["mine"] == []
    for period in ("day", "week", "month"):
        result = api.get(ROOT, params={"period": period, "genre": "рок", "style": "инди"}, headers=author)
        assert result.status_code == 200, result.text
        assert result.json()["items"][0]["votes"] == 10
        assert result.json()["time_zone"] == "Europe/Samara"
    assert api.get(ROOT, params={"genre": "Джаз"}, headers=author).json()["items"] == []
    assert api.get(ROOT, params={"period": "year"}, headers=author).status_code == 422


def test_reviews_use_version_and_airing_without_revealing_reviewers_or_withdrawn_tracks(api, engine):
    author, reviewer, reader = login(api, 4101), login(api, 4102), login(api, 4103)
    with engine.begin() as db:
        uid, voter = identity(db, 4101), identity(db, 4102)
        now = db.scalar(text("SELECT clock_timestamp()"))
        track = recording(db, uid, "demo", "Открытая запись")
        recording(db, uid, "retired", "Отозванная запись", withdrawn=True)
        public_airing = air(db, "demo", now)
        private_airing = air(db, "retired", now)
        event(db, voter, "demo", public_airing, now, vote=-1, comment="Предлагаю прибавить громкость вокала.")
        event(db, voter, "demo", public_airing, now, vote=None, active=False, comment="Мелодия запомнилась.")
        event(db, voter, "retired", private_airing, now, vote=None, active=False, comment="Этот отзыв только автору.")
        event(db, voter, "demo", public_airing, now, vote=None, active=False,
              comment="Закрытая ссылка https://t.me/+" + "syntheticTestInvite")
    response = api.get(ROOT + "/reviews", headers=reader, params={"track": str(track), "kind": "dislike"})
    assert response.status_code == 200, response.text
    row, = response.json()["items"]
    assert row["track_version_id"] == "demo" and row["comment"] == "Предлагаю прибавить громкость вокала."
    assert row["playback_session_id"] is None and not row["mine"]
    assert "voter_id" not in row and "request_id" not in row
    response = api.get(ROOT + "/reviews", headers=reviewer, params={"scope": "given"}).json()["items"]
    assert len(response) == 3 and all(item["mine"] and item["playback_session_id"] == str(public_airing) for item in response)
    assert {item["comment"] for item in response} == {
        "Предлагаю прибавить громкость вокала.", "Мелодия запомнилась.", None,
    }
    received = api.get(ROOT + "/reviews", headers=author, params={"scope": "received"}).json()["items"]
    archived = [item for item in received if not item["public"]]
    assert len(archived) == 1 and archived[0]["playback_session_id"] == str(private_airing)
    assert not api.get(ROOT + "/reviews", headers=reader, params={"scope": "received"}).json()["items"]
    artists = api.get(ROOT, headers=author, params={"kind": "artists"}).json()
    assert not artists["ranked"] and "rank" not in artists["items"][0]
    reviewers = api.get(ROOT, headers=reviewer, params={"kind": "reviewers"}).json()
    assert reviewers["facts"] == {"comments": 3, "reviewers": 1, "my_comments": 3}
    assert reviewers["items"] == [] and not reviewers["ranked"]
    participants = api.get(ROOT, headers=reader, params={"kind": "participants"}).json()
    assert participants["facts"] == {"participants": 2, "i_participated": False}


def test_only_public_city_is_returned_or_searchable(api, engine):
    author = login(api, 4131)
    with engine.begin() as db:
        uid = identity(db, 4131)
        city = db.scalar(text("SELECT c.canonical_name FROM users u JOIN cities c ON c.id=u.city_id WHERE u.id=:uid"),
                         {"uid": uid})
        voters = db.execute(text("INSERT INTO users(telegram_id) SELECT generate_series(4160,4169) RETURNING id")).scalars()
        now = db.scalar(text("SELECT clock_timestamp()"))
        recording(db, uid, "city-track", "Обложка")
        sources = air(db, "city-track", now)
        for voter in voters:
            event(db, voter, "city-track", sources, now)
        db.execute(text("""
            CREATE SCHEMA zrd_extensions;
            CREATE TABLE zrd_extensions.artist_details(user_id uuid PRIMARY KEY,info jsonb);
            CREATE TABLE zrd_extensions.upload_details(upload_id uuid PRIMARY KEY,details jsonb);
        """))
        db.execute(text("INSERT INTO zrd_extensions.artist_details VALUES(:uid,CAST(:info AS jsonb))"),
                   {"uid": uid, "info": json.dumps({"public_city": False})})
    try:
        assert api.get(ROOT, headers=author).json()["items"][0]["city"] is None
        assert api.get(ROOT, headers=author, params={"city": city}).json()["items"] == []
        with engine.begin() as db:
            db.execute(text("UPDATE zrd_extensions.artist_details SET info=CAST(:info AS jsonb)"),
                       {"info": json.dumps({"public_city": True})})
        result = api.get(ROOT, headers=author, params={"city": city}).json()["items"]
        assert len(result) == 1 and result[0]["city"] == city
    finally:
        with engine.begin() as db:
            db.execute(text("DROP SCHEMA zrd_extensions CASCADE"))


def test_review_pagination_does_not_expose_internal_ids_or_cross_visibility(api, engine):
    author, reader = login(api, 4121), login(api, 4122)
    with engine.begin() as db:
        uid, voter = identity(db, 4121), identity(db, 4122)
        now = db.scalar(text("SELECT clock_timestamp()"))
        track = recording(db, uid, "history", "История")
        airing = air(db, "history", now)
        for number in range(31):
            event(db, voter, "history", airing, now, vote=None, active=False, comment=f"Отзыв {number}")
    params = {"track": str(track), "kind": "comment"}
    first = api.get(ROOT + "/reviews", headers=author, params=params).json()
    assert len(first["items"]) == 30 and len(first["next"]) == 64
    latest = api.get(ROOT + "/reviews", headers=author, params={**params, "before": first["next"]}).json()
    assert len(latest["items"]) == 1 and latest["next"] is None
    assert latest["items"][0]["id"] not in {row["id"] for row in first["items"]}
    assert api.get(ROOT + "/reviews", headers=reader,
                   params={**params, "before": first["next"], "scope": "received"}).json()["items"] == []
