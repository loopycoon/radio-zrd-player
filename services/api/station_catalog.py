"""Single origin and publication-based partition for station queues and searches."""
from sqlalchemy import text

from . import ai_labels
from .publication_read import published


def released(db):
    """Return a SELECT predicate. Use the verified version, not a matching title."""
    sources = ["""EXISTS(SELECT FROM releases r
        WHERE r.visible AND r.owner_id=v.owner_id AND r.track_version_id=v.track_version_id)"""]
    if db.scalar(text("SELECT to_regclass('zrd_extensions.upload_details')")):
        sources.append("""EXISTS(SELECT FROM zrd_extensions.upload_details d0 WHERE d0.upload_id=u.upload_id
            AND d0.details->'released'='true'::jsonb)""")
    if db.scalar(text("SELECT to_regclass('zrd_extensions.release_tracklists')")):
        sources.append("""EXISTS(SELECT FROM releases r JOIN zrd_extensions.release_tracklists rl
            ON rl.owner_id=r.owner_id AND rl.release_id=r.id
            WHERE r.visible AND r.owner_id=v.owner_id AND r.kind IN ('album','ep')
            AND rl.entries @> jsonb_build_array(jsonb_build_object('track_version_id',v.track_version_id)))""")
    return "("+" OR ".join(sources)+")"


def route(db, sql, station):
    """None keeps the old, undivided non-AI catalogue until the scheduler is upgraded."""
    if station not in ("ai","main","release",None):
        raise ValueError("station")
    if station in ("main","release"):
        group = released(db)
        if station=="main":
            group = "NOT "+group
        sql = sql.replace("AND v.broadcast_allowed","AND v.broadcast_allowed AND "+group)
    return ai_labels.route(db,sql,"ai" if station=="ai" else "main")


def ready(db, station):
    if station=="ai":
        return ai_labels.station_ready(db)
    if station not in ("main","release") or not ai_labels.active(db):
        return False
    return bool(db.scalar(text("""
        SELECT count(*)=:minimum FROM zrd_extensions.publication_readers
        WHERE station_id=ANY(:ids) AND contract=3
          AND ready_at BETWEEN clock_timestamp()-interval '15 seconds' AND clock_timestamp()
    """), {"minimum":1 if station=="main" else 2,
           "ids":["main-split"] if station=="main" else ["main-split","release"]}))


def count(db, station):
    return db.scalar(published(db,route(db,"""
        SELECT count(*) FROM track_versions v
        JOIN live_uploads u USING(track_version_id,track_id,owner_id)
        JOIN tracks t ON t.id=v.track_id AND t.owner_id=v.owner_id
        WHERE t.visible AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
          AND u.status='approved' AND u.rights_music AND u.rights_radio AND v.broadcast_allowed
          AND v.telegram_message_id>0 AND v.telegram_file_id IS NOT NULL AND v.sha256 IS NOT NULL
          AND v.size_bytes BETWEEN 1 AND 20000000 AND u.duration_seconds>0 AND u.duration_seconds<=480
          AND NOT EXISTS(SELECT FROM track_versions v2 WHERE v2.track_id=v.track_id
              AND v2.approved_at IS NOT NULL AND v2.version_no>v.version_no)
    """,station)))
