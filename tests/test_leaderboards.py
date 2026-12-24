"""Beta 2.1: one canonical score, stable cutoffs and one winner per genre."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from tests.test_api import login
from tests.test_charts import ROOT, air, event, identity, recording


def test_lengths_winners_and_periods(api, engine):
    headers = login(api, 4260)
    listener = login(api, 4261)

    def chart(leaders, **filters):
        result = api.get(ROOT, headers=listener, params={"leaders": leaders, **filters})
        assert result.status_code == 200, result.text
        return result.json()

    assert api.get(ROOT, params={"leaders": "10"}).status_code == 401
    assert api.get(ROOT, params={"leaders": "12"}, headers=headers).status_code == 422
    assert api.get(ROOT, params={"leaders": "5", "kind": "artists"}, headers=headers).status_code == 422
    with engine.begin() as db:
        author = identity(db, 4260)
        voters = db.execute(text("""
            INSERT INTO users(telegram_id) SELECT generate_series(4262,4271) RETURNING id
        """)).scalars().all()
        now = db.scalar(text("SELECT clock_timestamp()"))
        for version in ("below", "hidden", "withdrawn"):
            recording(db, author, version, "А", public=version!="hidden", withdrawn=version=="withdrawn")
            session = air(db, version, now)
            for voter in voters[:9 if version=="below" else 10]:
                event(db, voter, version, session, now)
        event(db, author, "below", air(db, "below", now), now)

    ids = []
    for count in (0, 1, 3, 5, 12):
        with engine.begin() as db:
            for n in range(len(ids), count):
                version = f"song-{n}"
                ids.append(version)
                recording(db, author, version, f"Песня {n:02}")
                db.execute(text("""
                    UPDATE track_versions SET genre=:genre,preview_allowed=:preview,telegram_file_id='private-fixture'
                    WHERE track_version_id=:version
                """), {"version": version, "genre": "Рок" if n<10 else "Джаз", "preview": bool(n%2)})
                stamp = now if n else now-timedelta(days=40)
                session = air(db, version, stamp)
                for voter in voters:
                    event(db, voter, version, session, stamp)
        for limit in (3, 5, 10, "all"):
            result = chart(str(limit))
            expected = ids if limit == "all" else ids[:limit]
            assert result["minimum_votes"] == 10 and result["qualified"] == count
            assert result["mine"] == [] and result["next"] is None
            assert result["total"] == len(expected)
            assert [row["track_version_id"] for row in result["items"]] == expected
            for i, row in enumerate(result["items"]):
                assert row["rank"] == i+1 and row["votes"] == 10 and row["playable"] is bool(i%2)
                assert "telegram_file_id" not in row and "private-fixture" not in str(row)
        best = chart("genre")
        assert best["total"] == (2 if count>10 else int(count>0))
        assert all(row["rank"] == 1 for row in best["items"])
    assert chart("10")["genres"] == ["Джаз", "Рок"]
    assert [row["track_version_id"] for row in chart("3", genre="джаз")["items"]] == ids[10:]
    winner, = chart("genre", genre="дЖаЗ")["items"]
    assert (winner["winning_genre"], winner["track_version_id"], winner["rank"]) == ("Джаз", "song-10", 1)
    assert not chart("genre", genre="Другой")["items"]
    assert chart("genre", genre="рок")["items"][0]["track_version_id"] == "song-0"
    samara = timezone(timedelta(hours=4))
    for period in ("day", "week", "month"):
        current = chart("genre", period=period, genre="Рок")
        assert current["time_zone"] == "Europe/Samara"
        since = datetime.fromisoformat(current["since"]).astimezone(samara)
        assert since.hour == since.minute == since.second == 0
        if period == "week":
            assert since.weekday() == 0
        if period == "month":
            assert since.day == 1
        assert current["items"][0]["track_version_id"] == "song-1"
        assert chart("3", period=period)["items"][0]["track_version_id"] == "song-1"
    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET withdrawn_at=now() WHERE track_version_id='song-10'"))
    assert chart("genre", genre="Джаз")["items"][0]["track_version_id"] == "song-11"
    assert chart("5", genre="Джаз")["total"] == 1
