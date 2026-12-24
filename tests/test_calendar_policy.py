from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text

from tests.test_api import CONFIG, URL, login
from tests.test_live_uploads import AUTHOR, _draft, _submit
from tests.test_live_uploads import live, mp3  # noqa: F401


def test_owner_calendars_rollback_and_upload_day_boundary(live, mp3, engine):  # noqa: F811
    api = live.api
    owner, author = login(api), login(api, AUTHOR)
    # A revision already in production has no per-module calendar.
    with engine.begin() as db:
        db.execute(text("""
            WITH legacy AS (
                INSERT INTO config_versions(revision,settings,previous_id,change_reason)
                SELECT 2,settings #- '{uploads,time_zone}' #- '{ratings,time_zone}',id,'Legacy'
                FROM config_versions WHERE revision=1 RETURNING id
            ) UPDATE config_head SET current_id=(SELECT id FROM legacy)
        """))
    original = api.get(CONFIG, headers=owner).json()
    assert original["values"]["uploads.time_zone"] == "Europe/Moscow"
    assert original["values"]["ratings.time_zone"] == "Europe/Samara"

    def patch(changes, revision=2, headers=owner):
        return api.patch(CONFIG, headers=headers, json={
            "expected_revision":revision, "patch":changes, "reason":"Calendar boundary",
        })

    assert patch({"uploads.time_zone":"Asia/Omsk"}, headers=author).status_code == 403
    for invalid in ["Asia/Unknown", "+14", True, ["Asia/Omsk"], None]:
        assert patch({"ratings.time_zone": invalid}).status_code == 422

    # Place the first receipt between two different local midnights. Avoid any zone
    # crossing midnight while the test runs and never assume the wall-clock hour.
    first, second = _draft(api, author), _draft(api, author, title="Проверка календаря")
    assert _submit(api, author, first, mp3[0]).status_code == 200
    with engine.begin() as db:
        days = db.execute(text("""
            SELECT zone, date_trunc('day',now(),zone) AS boundary
            FROM unnest(CAST(:zones AS text[])) AS z(zone)
            WHERE (now() AT TIME ZONE zone)::time < time '23:50'
            ORDER BY boundary
        """), {"zones":list(original["time_zones"])}).all()
        early, late = days[0], days[-1]
        between = early.boundary + (late.boundary-early.boundary)/2
        db.execute(text("UPDATE live_uploads SET claimed_at=:stamp WHERE upload_id=:id"),
                   {"stamp":between,"id":first})
    saved = patch({"uploads.time_zone": early.zone, "uploads.daily_limit_per_user":1,
                   "ratings.time_zone":"Asia/Kamchatka"})
    assert saved.status_code == 200, saved.text
    for endpoint in ["/charts","/charts/reviews"]:
        frame = api.get(URL + endpoint, headers=author, params={"period":"day"}).json()
        assert frame["time_zone"] == "Asia/Kamchatka"
        start = datetime.fromisoformat(frame["since"]).astimezone(ZoneInfo(frame["time_zone"]))
        assert start.hour == start.minute == start.second == 0
    assert _submit(api, author, second, mp3[1]).status_code == 429
    assert patch({"uploads.time_zone":late.zone}, revision=3).status_code == 200
    assert _submit(api, author, second, mp3[1]).status_code == 200
    result = api.post(CONFIG + "/rollback", headers=owner, json={
        "revision": 2, "expected_revision": 4, "reason":"Restore calendar",
    })
    assert result.status_code == 200
    assert api.get(CONFIG, headers=owner).json()["values"] == original["values"]
