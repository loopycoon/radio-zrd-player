"""Private records, existing review archive and privacy after withdrawal."""

from uuid import uuid4

from sqlalchemy import text

from services.api import listening_history
from tests.test_api import URL, login
from tests.test_community import LISTENER, GUEST, uid, api  # noqa: F401
from tests.test_moments import setup_record, FIRST
from tests.test_votes import PATH, TEXT, REASON, FEEDBACK, vote, live

ROOT = URL + "/history/"


def test_play_records_are_private_and_only_count_actual_audio(api, engine):  # noqa: F811
    author, listener, event = setup_record(api, engine)
    target = uid(engine, LISTENER)
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.stats_plays(actor,version_id,airing,station,opened,seen,point_ms,heard_ms)
            VALUES (:listener,'take-1',:id,'main',now()-interval '10 seconds',now(),10000,10000),
                   (:listener,'take-2',NULL,NULL,now()-interval '1 second',now(),1000,1000)
        """), {"listener": target, "id": event["playback_id"]})
    path = ROOT+"listens"
    assert api.get(path).status_code == 401
    assert not api.get(path+"?actor="+str(target), headers=author).json()["items"]
    result = api.get(path, headers=listener)
    assert result.is_success and "no-store" in result.headers["Cache-Control"]
    assert str(target) not in result.text and "telegram" not in result.text
    row, = result.json()["items"]
    assert row["station"] == "main" and row["version"] == "take-1" and row["heard_ms"] == 10000
    with engine.begin() as db:
        db.execute(text("UPDATE tracks SET visible=false"))
    assert not api.get(path, headers=listener).json()["items"]


def test_comments_and_votes_preserve_exact_versions_and_exclude_others(api, engine, monkeypatch):  # noqa: F811
    artist, listener, event = setup_record(api, engine)
    stranger = login(api, GUEST)
    assert api.post(FIRST, headers=listener, json={**event, "body": TEXT}).is_success
    assert api.post(FIRST, headers=stranger, json={**event, "request_id": str(uuid4())}).is_success
    original = live(event, -1, comment=REASON)
    assert api.post(FEEDBACK, headers=listener, json=original).is_success
    votes, comments = ROOT+"ratings", ROOT+"comments"
    assert not api.get(votes, headers=artist).json()["items"]
    assert not api.get(comments, headers=artist).json()["items"]
    rating, = api.get(votes, headers=listener).json()["items"]
    assert rating["version_no"] == 1 and rating["score"] == -1 and rating["body"] == REASON
    monkeypatch.setattr(listening_history, "PAGE", 1)
    first = api.get(comments, headers=listener).json()
    assert first["items"][0]["score"] == -1 and first["next"]
    second = api.get(comments+"?before="+first["next"], headers=listener).json()
    row, = second["items"]
    assert row["body"] == TEXT and row["position_ms"] == 83000 and second["next"] is None
    assert api.post(PATH, headers=listener, json=vote(source_id=row["id"])).is_success
    latest, = api.get(votes, headers=listener).json()["items"]
    assert latest["body"] == TEXT and latest["score"] == 1 and latest["position_ms"] == 83000
    assert api.post(PATH, headers=listener, json=vote(None, withdraw_vote_id=latest["id"])).is_success
    assert not api.get(votes, headers=listener).json()["items"]
    assert api.delete(FIRST+"/"+row["id"], headers=listener).is_success
    assert api.get(comments, headers=listener).json()["next"] is None
    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET withdrawn_at=now()"))
    assert api.get(comments, headers=listener).json()["items"] == []
