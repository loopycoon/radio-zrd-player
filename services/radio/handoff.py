"""Compatibility checks and an in-place, one-leader handoff of the on-air scheduler."""

from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPConnection
import os
from pathlib import Path
import re
import stat
import sys
import time
from uuid import uuid4

from sqlalchemy import create_engine, text

from . import live

ACTIVATION = Path("/run/zrd-reader/enabled")
FENCE = "zrd:main:pause"
FENCE_SECONDS = 45
MIN_REMAINING = 180
LEASE = text("""
    INSERT INTO zrd_extensions.publication_readers(station_id,generation,contract,ready_at)
      VALUES(:station,:run,:contract,clock_timestamp())
    ON CONFLICT (station_id) DO UPDATE
      SET generation=excluded.generation,contract=excluded.contract,ready_at=excluded.ready_at
""")
CURRENT = text("""
    SELECT sequence || '-' || track_version_id || '-' || replace(playback_session_id::text,'-',''),
           extract(epoch FROM (ends_at-clock_timestamp()))
    FROM playback_sessions WHERE station_id='main' AND ends_at>clock_timestamp()
""")


@dataclass
class Playing:
    path: Path
    expires: float

    def remove(self):
        self.path.unlink(missing_ok=True)


def catalog(db):
    """Compile a real catalog query under the actual runtime role, including publications."""
    live._require(db.scalar(text("""
        SELECT to_regclass('zrd_extensions.track_publications') IS NOT NULL
           AND has_table_privilege('zrd_extensions.publication_readers','SELECT')
           AND has_table_privilege('zrd_extensions.publication_readers','INSERT')
           AND has_column_privilege('zrd_extensions.publication_readers','ready_at','UPDATE')
    """)))
    query = live.effective(db, live.CATALOG)
    live._require("track_publications" in query)
    db.execute(text(query + " LIMIT 0"), dict(station="main", hours=1, premiere=True,
                                            max_bytes=1, max_duration=1, genre=None, bot=1, chat=-1))


def permitted():
    try:
        info = ACTIVATION.lstat()
        return (stat.S_ISREG(info.st_mode) and not info.st_mode & 0o022
                and info.st_uid == 0 and ACTIVATION.read_bytes() == b"contract=1\n")
    except OSError:
        return False


def beat(station, generation):
    separated = station.station in {"ai","release"}
    if not separated and not permitted():
        return
    with closing(HTTPConnection("127.0.0.1", 8091, timeout=2)) as client:
        client.request("GET", "/health")
        live._require(client.getresponse().status == 200)
    with station.engine.begin() as db:
        catalog(db)
        if separated and not live.ai_labels.active(db):
            return
        if separated or permitted():
            contract = {"main":1,"ai":2,"release":3}[station.station]
            db.execute(LEASE, {"station": station.station, "run": generation, "contract":contract})
            if station.station=="main" and live.station_filter("main")=="main":
                db.execute(LEASE, {"station":"main-split","run":generation,"contract":3})


def heartbeat(station):
    generation = uuid4().hex
    while True:
        try:
            beat(station, generation)
        except Exception:
            pass  # Lease expires on failure. Never print a DSN, secret or private file reference.
        time.sleep(5)


def files(air):
    return sorted(p for p in air.iterdir() if re.fullmatch(r"air-[a-f0-9]{32}\.mp3", p.name))


def current(engine):
    with engine.connect() as db:
        return db.execute(CURRENT).one()


def fence(engine, air):
    """Wait for the reserved request to play before pausing the old scheduler's next fetch.

    A conditional Redis lease keeps the old worker from *issuing* another successor.
    The current Liquidsoap decoder, mount and listeners are never stopped. No old
    deferred item is discarded. If there is a second file, do not touch the worker.
    """
    with engine.connect() as db:
        catalog(db)
    with closing(HTTPConnection("icecast", 8000, timeout=5)) as client:
        client.request("GET", live.MOUNT, headers={"Icy-MetaData": "1"})
        with client.getresponse() as response:
            first, _ = current(engine)
            for marker in live.markers(response):
                if int(marker.split("-", 1)[0]) == int(first.split("-", 1)[0]) + 1:
                    break
            else:
                raise ValueError("no_transition")
    # Avoid waiting on a new prepare() after the old monitor observed the same marker.
    # NX never replaces a storage outage/backoff. EX also releases on operator disconnect.
    live._require(live.redis("SET", FENCE, "reader-handoff", "NX", "EX", FENCE_SECONDS))
    time.sleep(3)
    marker_db, remaining = current(engine)
    live._require(marker_db == marker and remaining >= MIN_REMAINING and live.redis("EXISTS", FENCE))
    candidate, = files(air)
    live._require(candidate.is_file() and not candidate.is_symlink() and candidate.stat().st_size > 0)
    # Recreated scheduler may only adopt this exact, already-confirmed playback.
    packet = f"{time.monotonic()} {marker} {candidate.name}"
    pending = air / ("reader-" + uuid4().hex)
    with pending.open("x", encoding="ascii") as handle:
        handle.write(packet)
    pending.replace(air / "reader-handoff")


def restore(engine, air):
    target = air / "reader-handoff"
    if not target.exists():
        return None
    live._require(not target.is_symlink() and target.stat().st_size < 512)
    stamp, marker, name = target.read_text("ascii").split()
    if not 0 <= time.monotonic() - float(stamp) < FENCE_SECONDS - 4:
        target.unlink()
        return None
    observed, remaining = current(engine)
    candidate, = files(air)
    live._require(observed == marker and candidate.name == name and candidate.is_file()
                  and not candidate.is_symlink() and live.redis("EXISTS", FENCE))
    target.unlink()
    return Playing(candidate, time.monotonic() + float(remaining) + 2)


def verify(engine):
    with engine.connect() as db:
        catalog(db)
    with closing(HTTPConnection("icecast", 8000, timeout=5)) as client:
        client.request("GET", live.MOUNT, headers={"Icy-MetaData": "1"})
        with client.getresponse() as response:
            marker = next(live.markers(response))
    observed, remaining = current(engine)
    live._require(observed == marker and remaining > 0 and live.redis("PING"))


def main(mode):
    from services.api.__main__ import telegram_token
    live._require(os.environ["TELEGRAM_PROXY_URL"] == "unix:///run/zrd-telegram/api.sock")
    live._tmpfs(live.AIR)
    live._tmpfs("/tmp")
    engine = create_engine(os.environ["DATABASE_URL"], hide_parameters=True, pool_pre_ping=True,
                           connect_args={"connect_timeout": 3, "options": "-c statement_timeout=2000"})
    with live.StationStorage(telegram_token(), int(os.environ["TELEGRAM_STORAGE_CHAT_ID"])) as store:
        if mode == "fence":
            with engine.connect() as db:
                candidate, _ = live.select_track(db, store._bot_id, store._chat_id)
                live._require(candidate)
            fence(engine, live.AIR)
        else:
            live._require(mode == "verify")
            verify(engine)
    print("reader=" + mode, flush=True)


if __name__ == "__main__":
    try:
        os.umask(0o077)
        main(sys.argv[1])
    except Exception:
        raise SystemExit(2) from None
