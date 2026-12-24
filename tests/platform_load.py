"""Explicit local-only PostgreSQL/API benchmark. See docs/PLATFORM_LOAD.md."""
import os
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from tests.test_analytics import EVENT, REPORT
from tests.test_api import URL, login
from tests.test_community import ARTIST, LISTENER, api, uid  # noqa: F401
from tests.test_moments import FIRST, MARKERS, setup_record
from tests.test_professional_platform import WORKS, profile
from tests.test_work40 import entry


def _isolated():
    if os.getenv("ZRD_LOAD_TEST") != "local" or not os.getenv("ZRD_TEST_DSN"):
        return False
    db = make_url(os.environ["ZRD_TEST_DSN"])
    return (db.host == "127.0.0.1" and db.username == "zrd_test" and db.database == "postgres"
            and not db.query and db.port and db.port >= 1024 and db.port != 5432)


pytestmark = pytest.mark.skipif(not _isolated(), reason="explicit isolated local test required")
CLIENTS = 12


def _snapshot(engine):
    """Keep the original owner, airing, recordings and publication data identical."""
    with engine.connect() as db:
        return tuple(db.execute(text(f"SELECT to_jsonb(t) FROM {source} t ORDER BY 1")).all()
                     for source in ("tracks", "track_versions", "live_uploads", "playback_sessions",
                                    "zrd_extensions.portfolio_works", "zrd_extensions.work_reviews"))


def _restore(engine):
    """Check a local binary COPY roundtrip and compare all rows including duplicates and NULLs."""
    sources = ["tracks", "track_versions", "live_uploads", "playback_sessions",
               "zrd_extensions.work_reviews", "zrd_extensions.portfolio_works",
               "zrd_extensions.stats_events", "zrd_extensions.stats_plays", "zrd_extensions.moments"]
    count = 0
    with engine.begin() as db, db.connection.driver_connection.cursor() as cursor:
        for number, table in enumerate(sources):
            dest = f"restore_probe_{number}"
            cursor.execute(f"CREATE TEMP TABLE {dest} ON COMMIT DROP AS SELECT * FROM {table} WITH NO DATA")
            with cursor.copy(f"COPY (SELECT * FROM {table}) TO STDOUT (FORMAT BINARY)") as output:
                backup = b"".join(output)
            with cursor.copy(f"COPY {dest} FROM STDIN (FORMAT BINARY)") as restored:
                restored.write(backup)
            cursor.execute(f"""
                WITH a AS (SELECT to_jsonb(t) FROM {table} t),
                     b AS (SELECT to_jsonb(t) FROM {dest} t)
                SELECT (SELECT count(*) FROM a), NOT EXISTS (
                    (SELECT * FROM a EXCEPT ALL SELECT * FROM b)
                    UNION ALL (SELECT * FROM b EXCEPT ALL SELECT * FROM a))
            """)
            size, same = cursor.fetchone()
            assert size > 0 and same, table
            count += size
    print(f"roundtrip tables={len(sources)} rows={count} equal=true")


def test_mixed_load(api, engine):  # noqa: F811
    author, listener, event = setup_record(api, engine)
    staff = login(api)
    actors = [LISTENER, *range(92001,92001+CLIENTS-1)]
    members = [listener, *(login(api, person) for person in actors[1:])]
    private_ids = [uid(engine, person) for person in actors]
    profile(api, listener, "Соавтор")
    canary = "private-" + uuid4().hex
    waiting = api.post(WORKS, headers=author, json=entry(
        lyrics=canary, text_rights=True, credits=[{"artist": private_ids[0], "role": "Автор текста"}]))
    assert waiting.status_code == 200 and waiting.json()["status"] == "pending"
    artist = uid(engine, ARTIST)
    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET broadcast_allowed=true WHERE track_version_id='take-1'"))
        event["playback_id"] = str(db.scalar(text("""
            INSERT INTO playback_sessions(playback_session_id,track_version_id,station_id,sequence)
            VALUES(gen_random_uuid(),'take-1','main',1) RETURNING playback_session_id
        """)))
    original = _snapshot(engine)
    track = {"scope": "track", "target": event["track_id"]}
    play = {"event": "play", "airing": event["playback_id"], "version": "take-1"}
    view = {"event": "view", **track}
    timings = defaultdict(list)
    elapsed = 0.0

    def wave(label, method, path, expect, data=None, *, shared=None):
        nonlocal elapsed
        gate = Barrier(CLIENTS, timeout=20)

        def hit(i):
            headers = shared if shared is not None else members[i]
            gate.wait()
            start = time.perf_counter()
            response = api.request(method, path, headers=headers, json=data)
            seconds = time.perf_counter() - start
            assert response.status_code == expect, (label, i, response.status_code)
            assert canary not in response.text
            assert all(marker not in response.text for marker in private_ids)
            assert "telegram_id" not in response.text and "init_data" not in response.text
            if path == REPORT and expect == 200:
                assert "no-store" in response.headers["Cache-Control"]
            return seconds, response

        start = time.perf_counter()
        records = list(pool.map(hit, range(CLIENTS)))
        elapsed += time.perf_counter() - start
        timings[label].extend(seconds*1000 for seconds, _ in records)
        return [reply for _, reply in records]

    with ThreadPoolExecutor(max_workers=CLIENTS) as pool:
        wave("start", "POST", EVENT, 204, {**play, "position_ms": 0})
        time.sleep(2.25)
        wave("advance", "POST", EVENT, 204, {**play, "position_ms": 2200})
        with engine.connect() as db:
            assert db.scalar(text("SELECT count(*) FROM zrd_extensions.stats_plays WHERE heard_ms>=2000")) == CLIENTS
        for _ in range(3):
            wave("view", "POST", EVENT, 204, view)
            wave("markers", "GET", MARKERS, 200)
            wave("hidden", "GET", WORKS+"?owner="+artist, 200)
        wave("private", "POST", REPORT, 403, track)
        wave("global", "POST", REPORT, 403, {"scope": "global", "export": "csv"})
        comments = wave("duplicate", "POST", FIRST, 200, event, shared=listener)
        assert len({comment.json()["id"] for comment in comments}) == 1
        wave("conflict", "POST", FIRST, 409, {**event, "body":"Другая версия"}, shared=listener)
        markers = wave("markers", "GET", MARKERS, 200)
        assert all(row.json()["items"][0]["total"] == 1 for row in markers)
        reports = wave("report", "POST", REPORT, 200, track, shared=author)
        for report in reports:
            total = report.json()["total"]
            assert total["visitors"] == total["view"] == CLIENTS
            assert total["listeners"] == total["plays"] == CLIENTS
        reports = wave("summary", "POST", REPORT, 200, {"scope":"global"}, shared=staff)
        for row in reports:
            assert row.json()["total"]["radio_users"] == CLIENTS
            assert row.json()["details"]["Слушатели по станциям"]["Демки"] == CLIENTS
        assert api.get(URL+"/stats/radio").status_code == 401

    assert _snapshot(engine) == original
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.moments")) == 1
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.stats_plays")) == CLIENTS
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.stats_events")) == CLIENTS
    _restore(engine)
    for label, values in timings.items():
        ordered = sorted(values)
        p50, p95 = [ordered[ceil(len(values)*p)-1] for p in (0.50, 0.95)]
        print(f"bench {label} n={len(values)} ms p50={p50:.1f} p95={p95:.1f} max={ordered[-1]:.1f}")
    n = sum(len(values) for values in timings.values())
    print(f"bench requests={n} parallel={CLIENTS} active_s={elapsed:.2f} req_s={n/elapsed:.1f}")
