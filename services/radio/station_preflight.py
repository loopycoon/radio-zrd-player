"""Read-only inventory for the future split. Never grants activation or changes existing leases."""
from sqlalchemy import text

from services.api import publication_read, station_catalog

from . import handoff, live


def inventory(engine, bot, chat):
    """One PostgreSQL snapshot, no Redis, files, network checks, writes or credentials in output."""
    with engine.begin() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout = '4s'"))
        db.execute(text("SET LOCAL lock_timeout = '500ms'"))
        handoff.catalog(db)
        if not live.ai_labels.active(db):
            raise ValueError("ai25_required")
        settings = live.current(db).settings
        limits, radio = settings["uploads"], settings["radio"]
        args = {"bot":bot, "chat":chat, "genre":None,
                "max_bytes":min(live.GET_FILE_MAX_BYTES, limits["max_storage_bytes"]),
                "max_duration":min(480, limits["max_duration_seconds"]),
                "hours":radio["min_repeat_interval_hours"], "premiere":radio["premiere_priority"]}
        issues = []
        if not publication_read.scheduler_ready(db):
            issues.append("main_reader")
        if not live.ai_labels.station_ready(db):
            issues.append("ai_reader")
        if not db.scalar(text("""
            SELECT EXISTS(SELECT FROM zrd_extensions.publication_readers
              WHERE station_id='release' AND contract=3
                AND ready_at BETWEEN clock_timestamp()-interval '15 seconds' AND clock_timestamp())
        """)):
            issues.append("release_reader")
        if db.scalar(text("""
            SELECT EXISTS(SELECT FROM track_versions v JOIN zrd_extensions.track_ai a USING(track_version_id)
                           WHERE v.broadcast_allowed AND a.used_ai)
        """)):
            issues.append("unsafe_legacy_ai")
        if radio["broadcast_enabled_mode"]!="24_7":
            issues.append("disabled")
        counts, seen = {}, set()
        for station in ("main","release","ai"):
            # Explicit future partition, independent of the currently active scheduler environment.
            sql = station_catalog.route(db,live.CATALOG,station)
            rows = db.execute(publication_read.published(db,sql),dict(args,station=station))
            versions = set()
            playable = False
            for item in rows:
                versions.add(item.track_version_id)
                playable |= bool(item.eligible or radio["allow_repeat_when_insufficient_tracks"])
            if seen.intersection(versions):
                issues.append("cross_station")
            seen.update(versions)
            counts[station] = len(versions)
            if not playable:
                issues.append(station+"_empty")
        return {"tracks":counts,"blockers":issues}
