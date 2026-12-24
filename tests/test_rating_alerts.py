"""A day digest must surface new votes without replaying pre-upgrade alerts."""
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from sqlalchemy import text

from tests.test_api import login
from tests.test_charts import event
from tests.test_community import ARTIST, GUEST, LISTENER, api, uid  # noqa: F401
from tests.test_moments import setup_record
from tests.test_notification_delivery import INBOX


def test_daily_rating_revision_keeps_legacy_receipt(api, engine):  # noqa: F811
    artist, listener, data = setup_record(api, engine)
    login(api, GUEST)
    login(api, 4423)
    author_id, first, second, third = (uid(engine, i) for i in (ARTIST, LISTENER, GUEST, 4423))
    day = datetime(2026, 1, 15, 10, tzinfo=UTC)
    old_id = "rating:" + sha256(b"take-1/2026-01-15").hexdigest()
    with engine.begin() as db:
        event(db, first, "take-1", data["playback_id"], day)
        db.execute(text("""
            INSERT INTO zrd_extensions.notification_read(user_id, event_id, read_at)
            VALUES(:uid,:key,:stamp)
        """), {"uid":author_id, "key":old_id, "stamp":day+timedelta(seconds=1)})
    ratings = INBOX + "?category=ratings"
    old, = api.get(ratings, headers=artist).json()["items"]
    assert old["id"] == old_id and old["read_at"]
    assert api.get(ratings+"&unread=true", headers=artist).json()["items"] == []
    assert api.put(INBOX+"/read", headers=artist).is_success
    for voter, seconds in [(second,2), (third,3)]:
        with engine.begin() as db:
            event(db, voter, "take-1", data["playback_id"], day+timedelta(seconds=seconds))
        page = api.get(ratings, headers=artist).json()
        alert, = page["items"]
        assert page["unread"] == 1 and not alert["read_at"] and alert["id"] != old["id"]
        assert f"Лайки {seconds}" in alert["title"]
        assert datetime.fromisoformat(alert["happened_at"]) == day+timedelta(seconds=seconds)
        assert api.put(INBOX+"/read/"+old["id"], headers=artist).status_code == 404
        assert api.put(INBOX+"/read/"+alert["id"], headers=listener).status_code == 404
        if voter == second:
            for _ in range(2):
                assert api.put(INBOX+"/read/"+alert["id"], headers=artist).is_success
        else:
            assert api.put(INBOX+"/read", headers=artist).json()["count"] == 1
        assert api.get(ratings, headers=artist).json()["unread"] == 0
        assert api.put(INBOX+"/read", headers=artist).json()["count"] == 0
        old = alert
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.notification_read "
                              "WHERE user_id=:uid AND event_id LIKE 'rating:%'"), {"uid":author_id}) == 3
