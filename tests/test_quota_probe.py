"""T05 feasibility only. All tables and operations stay in a disposable test schema."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import text

from services.api.settings import current, revise

LIMITS = {"upload": "daily_limit_per_user", "demo": "queue_limit_per_user"}


@pytest.fixture
def authors(engine):
    with engine.begin() as db:
        db.execute(text("""
            CREATE TABLE quota_probe (
              id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
              author uuid NOT NULL REFERENCES users(id),
              kind text NOT NULL CHECK (kind IN ('upload', 'demo')),
              station text NOT NULL, operation text NOT NULL,
              window_id text, expires_at timestamptz,
              state text NOT NULL CHECK (state IN
                  ('held','cancelled','expired','counted','waiting','playing')),
              UNIQUE (author,kind,operation)
            )
        """))
        return db.scalars(text("INSERT INTO users(telegram_id) VALUES (710),(711) RETURNING id")).all()


def allocate(db, author, kind, key, station, window="period-a"):
    """Read committed. Acquire the author lock BEFORE querying occupancy in a fresh statement."""
    request = {
        "author": author,
        "kind": kind,
        "key": key,
        "station": station,
        "period": window if kind == "upload" else None,
    }
    db.execute(text("SET LOCAL lock_timeout='10s'"))
    db.execute(text("SELECT id FROM users WHERE id=:author FOR UPDATE"), request).one()
    db.execute(text("SELECT singleton FROM config_head FOR SHARE")).one()
    limit = current(db).settings["uploads"][LIMITS[kind]]
    db.execute(text("""
        UPDATE quota_probe SET state='expired'
         WHERE author=:author AND state='held' AND expires_at<=clock_timestamp()
    """), request)
    previous = db.execute(text("""
        SELECT id, station, state FROM quota_probe
         WHERE author=:author AND kind=:kind AND operation=:key
    """), request).first()
    if previous:
        if previous.station != station:
            raise ValueError("key_conflict")
        return previous.id, previous.state
    used = db.scalar(text("""
        SELECT count(*) FROM quota_probe
         WHERE author=:author AND kind=:kind AND window_id IS NOT DISTINCT FROM CAST(:period AS text)
           AND state IN ('held','counted','waiting')
    """), request)
    if used >= limit:
        return None, "full"
    row = db.execute(text("""
        INSERT INTO quota_probe (author,kind,station,operation,window_id,expires_at,state)
        VALUES (:author,:kind,:station,:key,:period,
                CASE WHEN :kind='upload' THEN clock_timestamp()+interval '1 hour' END,
                CASE WHEN :kind='upload' THEN 'held' ELSE 'waiting' END)
        RETURNING id,state
    """), request).one()
    return row.id, row.state


def simultaneous(engine, requests):
    gate = Barrier(len(requests), timeout=15)

    def perform(args):
        with engine.begin() as db:
            assert db.scalar(text("SHOW transaction_isolation")) == "read committed"
            gate.wait()  # Each worker already holds a separate PostgreSQL connection.
            return allocate(db, *args)

    with ThreadPoolExecutor(max_workers=len(requests)) as pool:
        return list(pool.map(perform, requests))


@pytest.mark.parametrize("kind", LIMITS)
def test_t05_seven_per_author_shared_across_three_stations(engine, authors, kind):
    requests = [(author, kind, str(i), f"station-{i % 3}") for author in authors for i in range(7)]
    results = simultaneous(engine, requests)
    with engine.begin() as db:
        for index, author in enumerate(authors):
            records = results[index * 7 : (index + 1) * 7]
            assert sum(status == "full" for _, status in records) == 2
            assert len({uid for uid, _ in records if uid}) == 5
            size, stations = db.execute(text("""
                SELECT count(*), count(DISTINCT station) FROM quota_probe WHERE author=:author
            """), {"author": author}).one()
            assert size == 5 and stations >= 2


@pytest.mark.parametrize("kind", LIMITS)
def test_t05_duplicate_key_same_receipt(engine, authors, kind):
    request = (authors[0], kind, "same", "alpha")
    results = simultaneous(engine, [request] * 8)
    assert len(set(results)) == 1 and results[0][0] is not None
    with engine.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM quota_probe")) == 1
        with pytest.raises(ValueError, match="key_conflict"):
            allocate(db, authors[0], kind, "same", "beta")


def test_t05_expiry_cancel_and_distinct_windows(engine, authors):
    author = authors[0]
    with engine.begin() as db:
        # "counted" is a supplied fact. This test makes no decision about rejected uploads.
        for i in range(5):
            assert allocate(db, author, "upload", str(i), "alpha")[1] == "held"
        db.execute(text("UPDATE quota_probe SET state='counted' WHERE operation='2'"))
        assert allocate(db, author, "upload", "sixth", "beta")[1] == "full"
        assert allocate(db, author, "upload", "other", "beta", "period-b")[1] == "held"
    with engine.begin() as db:
        db.execute(text("SELECT id FROM users WHERE id=:id FOR UPDATE"), {"id": author})
        db.execute(text("""
            UPDATE quota_probe SET state='cancelled' WHERE state='held' AND operation='0';
            UPDATE quota_probe SET expires_at=clock_timestamp()-interval '1 second'
              WHERE state='held' AND operation='1'
        """))
    attempts = [(author, "upload", f"new-{i}", f"station-{i}") for i in range(6)]
    assert sum(state == "held" for _, state in simultaneous(engine, attempts)) == 2
    with engine.begin() as db:
        assert allocate(db, author, "upload", "0", "alpha")[1] == "cancelled"
        assert allocate(db, author, "upload", "1", "alpha")[1] == "expired"
        assert allocate(db, author, "upload", "late", "gamma")[1] == "full"


def test_t05_waiting_only_and_owner_changes(engine, authors):
    author = authors[0]
    with engine.begin() as db:
        for kind in LIMITS:
            for i in range(5):
                assert allocate(db, author, kind, str(i), "alpha")[0] is not None
            assert allocate(db, author, kind, "extra", "beta")[1] == "full"
        db.execute(text("UPDATE quota_probe SET state='playing' WHERE kind='demo' AND operation='0'"))
        assert allocate(db, author, "demo", "next", "beta")[1] == "waiting"
        assert allocate(db, author, "demo", "extra", "gamma")[1] == "full"
        owner = db.scalar(text("SELECT id FROM users WHERE role='owner'"))
    with engine.begin() as db:
        revise(db, owner, uuid4(), 1, "T05", patch={
            "uploads.daily_limit_per_user": 6, "uploads.queue_limit_per_user": 3,
        })
    with engine.begin() as db:
        assert allocate(db, author, "upload", "extra", "beta")[1] == "held"
        assert allocate(db, author, "upload", "too-many", "beta")[1] == "full"
        assert allocate(db, author, "demo", "extra", "gamma")[1] == "full"
        assert db.scalar(text("SELECT count(*) FROM quota_probe WHERE state='waiting'")) == 5
    attempts = [(authors[1], "demo", str(i), f"station-{i}") for i in range(7)]
    assert sum(state == "waiting" for _, state in simultaneous(engine, attempts)) == 3
