"""Official votes follow one real, visible review across radio and individual players."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from sqlalchemy import text

from services.api.votes import rating_source
from tests.test_api import URL, login
from tests.test_community import GUEST, api  # noqa: F401
from tests.test_moments import FIRST, setup_record


PATH = URL + "/ratings/take-1"
FEEDBACK = URL + "/feedback"
TEXT = "Особенно понравилась перекличка синтезатора с гитарой."
REASON = "Партия гитары во втором куплете перекрывает вокал."


def vote(value=1, **data):
    return {"request_id": str(uuid4()), "value": value, **data}


def live(event, value=1, **data):
    return {**vote(value, **data), "track_version_id": "take-1", "selection": "history",
            "sequence": 1, "playback_session_id": event["playback_id"], "station_id": "first"}


def test_material_review_both_signs_own_comment_and_deletion(api, engine):  # noqa: F811
    artist, listener, event = setup_record(api, engine)
    other = login(api, GUEST)
    assert api.get(PATH).status_code == 401
    assert not api.get(PATH, headers=artist).json()["can_vote"]
    assert api.post(PATH, headers=artist, json=vote(comment=TEXT)).status_code == 403
    for value in (1, -1):
        for invalid in ("", "🔥🪩" * 45, "Норм" + "💙" * 48, "Кратко", "\u200b" * 35):
            result = api.post(PATH, headers=listener, json=vote(value, comment=invalid))
            assert result.status_code == 422
    assert api.get(FIRST, headers=listener).json()["items"] == []
    saved = vote(comment=TEXT)
    first = api.post(PATH, headers=listener, json=saved)
    assert first.status_code == 200
    assert first.json()["likes"] == 1 and first.json()["dislikes"] == 0
    assert api.post(PATH, headers=listener, json=saved).json() == first.json()
    assert api.post(PATH, headers=listener, json={**saved, "value": -1}).status_code == 409
    row, = api.get(FIRST, headers=listener).json()["items"]
    assert row["body"] == TEXT
    assert first.json()["sources"] == [{"id": row["id"], "body": TEXT}]
    path = FIRST + "/" + row["id"]
    assert api.delete(path, headers=listener).json()["error"]["code"] == "vote_linked"
    assert api.patch(path, headers=listener, json={"body": "👍"}).status_code == 422
    assert api.patch(path, headers=listener, json={"body": REASON + " 🎧"}).is_success
    linked = vote(-1, source_id=row["id"])
    assert api.post(PATH, headers=other, json=linked).status_code == 422
    assert api.post(PATH[:-1] + "2", headers=listener, json=linked).status_code == 422
    assert api.post(PATH, headers=listener, json={**linked, "comment": TEXT}).status_code == 422
    changed = api.post(PATH, headers=listener, json=linked).json()
    assert changed["sources"][0]["body"] == REASON + " 🎧"
    assert changed["likes"] == 0 and changed["dislikes"] == 1
    assert len(api.get(FIRST, headers=artist).json()["items"]) == 1
    stale = vote(None, withdraw_vote_id=saved["request_id"])
    assert api.post(PATH, headers=listener, json=stale).status_code == 409
    remove = vote(None, withdraw_vote_id=linked["request_id"])
    assert api.post(PATH, headers=listener, json=remove).json()["my_vote"] is None
    assert api.delete(path, headers=listener).is_success
    assert api.post(PATH, headers=listener, json=vote(source_id=row["id"])).status_code == 422
    assert api.post(FIRST, headers=listener, json=event).is_success
    assert not api.get(PATH, headers=listener).json()["sources"]


def test_reuse_without_copy_live_history_and_catalogue_share_one_vote(api, engine):  # noqa: F811
    author, listener, event = setup_record(api, engine)
    posted = api.post(FEEDBACK, headers=listener, json=live(event, None, comment=TEXT))
    assert posted.is_success
    state = api.get(PATH, headers=listener).json()
    assert state["my_vote"] is None
    old, = state["sources"]
    assert len(old["id"]) == 64 and old["body"] == TEXT
    saved = vote(source_id=old["id"])
    assert api.post(PATH, headers=listener, json=saved).json()["likes"] == 1
    body = live(event, -1, comment=REASON)
    assert api.post(FEEDBACK, headers=listener, json=body).json()["dislikes"] == 1
    assert api.get(PATH, headers=listener).json()["my_vote"]["request_id"] == body["request_id"]
    # Dialog can refer to a moment without losing its own playback identity.
    standalone = vote(None, comment=TEXT)
    assert api.post(PATH, headers=listener, json=standalone).is_success
    row, = api.get(FIRST, headers=author).json()["items"]
    from_radio = live(event, source_id=row["id"], comment="")
    assert api.post(FEEDBACK, headers=listener, json=from_radio).json()["likes"] == 1
    summary = api.get(FEEDBACK + "?include_vote=true&track_version_id=take-1", headers=listener).json()
    assert summary["likes"] == 1 and not summary["dislikes"] and len(summary["comments"]) == 2
    with engine.begin() as db:
        stored = db.execute(text("""
            SELECT origin_playback,origin_selection,source_moment FROM zrd_extensions.version_votes WHERE active
        """)).one()
        assert str(stored.origin_playback) == event["playback_id"]
        assert stored.origin_selection == "history" and str(stored.source_moment) == row["id"]
    remove = live(event, None, comment="", withdraw_vote_id=from_radio["request_id"])
    assert api.post(FEEDBACK, headers=listener, json=remove).json()["likes"] == 0
    assert not api.get(PATH, headers=listener).json()["my_vote"]


def test_cross_player_race_no_self_vote_or_invisible_write(api, engine):  # noqa: F811
    author, listener, event = setup_record(api, engine)
    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(api.post, path, headers=listener, json=payload) for path, payload in (
            (PATH, vote(comment=TEXT)), (FEEDBACK, live(event, -1, comment=REASON))
        )]
        assert all(job.result().is_success for job in jobs)
    with engine.begin() as db:
        assert db.scalar(text(f"SELECT count(*) FROM {rating_source(db)} e WHERE active")) == 1
        db.execute(text("UPDATE tracks SET visible=false"))
    assert api.get(PATH, headers=listener).status_code == 404
    assert api.post(PATH, headers=listener, json=vote(comment=TEXT)).status_code == 404


def test_moderating_a_linked_review_removes_the_score_but_keeps_history(api, engine):  # noqa: F811
    _, listener, _ = setup_record(api, engine)
    other, staff = login(api, GUEST), login(api)
    state = api.post(PATH, headers=listener, json=vote(comment=TEXT)).json()
    key = state["sources"][0]["id"]
    report = api.post(URL + "/reports", headers=other, json={
        "kind": "comment", "target": key, "category": "spam", "reason": "Проверка жалобы"
    })
    action = URL + "/moment-reports/" + report.json()["id"]
    for hide in (True, False):
        assert api.post(action, headers=staff, json={"hidden": hide, "reason": "Проверка"}).is_success
        data = api.get(PATH, headers=listener).json()
        assert not data["my_vote"] and data["likes"] == 0
        assert len(data["sources"]) == (0 if hide else 1)
    with engine.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.version_votes WHERE NOT active")) == 1
