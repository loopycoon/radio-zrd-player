"""Use real signed sessions and PostgreSQL for private in-app notifications."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import text

from services.api.feedback import register_airing
from services.api.notifications import Preferences, _quiet_now
from tests.fixtures import OWNER_ID
from tests.test_api import URL, login
from tests.test_live_uploads import (AUTHOR, REVIEW, _draft, _error, _review,
                                     _submit, live, mp3)  # noqa: F401
from tests.test_studio import meta, studio  # noqa: F401

INBOX = URL + "/notifications"


def test_notification_ownership_and_moderation(studio, mp3, engine):  # noqa: F811
    api = studio.api
    author, staff = login(api, AUTHOR), login(api)
    upload = _draft(api, author, details=meta())
    assert _submit(api, author, upload, mp3[0]).status_code == 200
    action = f"{REVIEW}/{upload}"
    question = {"decision": "clarification", "request_id": str(uuid4()), "message": "Укажите соавторов."}
    assert api.post(action, headers=staff, json=question).status_code == 200
    original = api.get(INBOX, headers=author).json()
    assert original["unread"] == 1
    item = original["items"][0]
    assert item["kind"] == "clarification" and item["href"] == "#upload"
    assert "Укажите соавторов." not in str(item)
    mark = INBOX + "/read/" + item["id"]
    _error(api.put(mark, headers=staff), 404, "not_found")
    for _ in range(2):
        assert api.put(mark, headers=author).json() == {"read": True}
    assert api.get(INBOX, headers=author).json()["items"][0]["read_at"]
    assert api.get(INBOX + "?unread=true", headers=author).json()["items"] == []
    answer = {"request_id": str(uuid4()), "reply_to": question["request_id"],
              "message": "Все соавторы подтвердили права."}
    assert api.post(f"{URL}/uploads/{upload}/clarification", headers=author, json=answer).status_code == 200
    reply = api.get(INBOX, headers=staff).json()["items"]
    assert [(row["kind"], row["href"]) for row in reply] == [("answer", "#moderation")]
    assert api.post(action, headers=staff, json={
        "decision": "rejected", "request_id": str(uuid4()), "message": "Нужны дополнительные документы."
    }).status_code == 200
    assert api.get(INBOX, headers=author).json()["items"][0]["kind"] == "rejected"
    with engine.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.notification_read")) == 1


def test_confirmed_plays_reviews_filters_and_quiet(studio, mp3, engine):  # noqa: F811
    api = studio.api
    author, staff = login(api, AUTHOR), login(api)
    upload = _draft(api, author, details=meta())
    assert _submit(api, author, upload, mp3[0]).status_code == 200
    assert _review(api, staff, upload).status_code == 200
    first, second = uuid4(), uuid4()
    with engine.begin() as db:
        version = db.execute(text("""
            SELECT owner_id,track_version_id FROM live_uploads WHERE upload_id=:id
        """), {"id": upload}).one()
        register_airing(db, "main", 1, first, version.track_version_id, version.owner_id)
        db.execute(text("""
            INSERT INTO feedback_comments(voter_id, playback_session_id, comment_hash, comment)
            SELECT id,:play,:hash,'Частный текст отзыва' FROM users WHERE telegram_id=:uid
        """), {"play": first, "hash": b"a" * 32, "uid": OWNER_ID})
    page = api.get(INBOX, headers=author).json()
    assert {row["kind"] for row in page["items"]} == {"approved", "air_start", "comment"}
    assert "Частный текст отзыва" not in str(page)
    with engine.begin() as db:
        register_airing(db, "main", 2, second, version.track_version_id, version.owner_id)
    short = api.get(INBOX + "?limit=2", headers=author).json()
    rest = api.get(INBOX, headers=author, params={"before": short["before"]}).json()
    all_items = short["items"] + rest["items"]
    assert len({row["id"] for row in all_items}) == len(all_items) == 5
    assert sum(row["kind"] == "air_end" for row in all_items) == 1
    assert all(row["href"].startswith("#track/") for row in all_items if row["category"] == "radio")
    assert api.get(INBOX, headers=staff).json()["items"] == []
    body = {**page["preferences"], "categories": {"moderation": True, "feedback": True, "radio": False},
            "quiet": "always"}
    saved = api.put(INBOX + "/preferences", headers=author, json=body)
    assert saved.status_code == 200 and saved.json()["revision"] == 1
    _error(api.put(INBOX + "/preferences", headers=author, json=body), 409, "stale_revision")
    new = api.get(INBOX, headers=author).json()
    assert new["quiet_now"] and new["unread"] == 2
    assert {row["category"] for row in new["items"]} == {"moderation", "feedback"}
    assert not api.get(INBOX, headers=staff).json()["quiet_now"]
    follow = {"kind": "artist", "subject": str(version.owner_id), "enabled": True}
    for _ in range(2):
        assert api.put(URL+"/community/follows", headers=staff, json=follow).status_code == 200
    updated = api.get(INBOX, headers=author).json()
    item, = [row for row in updated["items"] if row["kind"] == "follow"]
    assert item["href"] == "#music"
    assert api.put(INBOX+"/read/"+item["id"], headers=author).status_code == 200
    assert api.put(URL+"/community/follows", headers=staff, json={**follow, "enabled": False}).status_code == 200
    assert "follow" not in {row["kind"] for row in api.get(INBOX, headers=author).json()["items"]}


def test_quiet_schedule_crosses_midnight():
    prefs = Preferences(quiet="schedule", quiet_from="22:00", quiet_until="08:00", timezone="UTC")
    for hour, quiet in [(0, True), (7, True), (8, False), (21, False), (22, True)]:
        now = datetime(2026, 12, 15, hour, tzinfo=UTC)
        assert _quiet_now(prefs, True, now) is quiet
        assert not _quiet_now(prefs, False, now)
