"""Staff statistics computed from registered events and bounded internal read checks."""

import os
import socket
from datetime import timedelta
from shutil import disk_usage
from time import monotonic

import httpx
from fastapi import Depends, HTTPException, Request
from sqlalchemy import text

from .access import allowed
from .preview import PreviewPool
from .settings import current
from .studio import Artwork

EXTENSIONS = {
    "media": {"artwork", "upload_details"},
    "moderation": {"moderation_messages"},
    "artist_profiles": {"profile_artwork"},
    "notifications": {"notification_preferences", "notification_read"},
    "community": {"community_posts"},
    "label": {"label_cases"},
    "forum": {"forum_settings", "forum_queue"},
}
STATUSES = ("draft", "processing", "uncertain", "pending", "approved", "rejected")


def _extensions(db):
    names = sorted(set().union(*EXTENSIONS.values()))
    return set(db.execute(text("""
        SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='zrd_extensions' AND c.relname=ANY(:names) AND c.relkind='r'
            AND has_schema_privilege(n.oid,'USAGE') AND has_table_privilege(c.oid,'SELECT')
    """), {"names": names}).scalars())


def _counts(db, now, tables):
    totals = db.execute(text("""
        SELECT count(*) FILTER(WHERE created_at<=:now) AS accounts,
               count(*) FILTER(WHERE created_at BETWEEN :since AND :now) AS accounts_24h
        FROM users
    """), {"now": now, "since": now - timedelta(days=1)}).mappings().one()
    waiting = "false"
    if "moderation_messages" in tables:
        waiting = """(
            SELECT e.kind FROM zrd_extensions.moderation_messages e
            WHERE e.upload_id=u.upload_id ORDER BY e.sequence DESC LIMIT 1
        )='clarification'"""
    uploads = db.execute(text(f"""
        SELECT u.status, count(*) AS amount,
               count(*) FILTER(WHERE u.status='pending' AND {waiting}) AS clarification
        FROM live_uploads u WHERE u.created_at<=:now GROUP BY u.status
    """), {"now": now}).all()
    by_status = dict.fromkeys(STATUSES, 0)
    by_status.update((row.status, row.amount) for row in uploads)
    registered = db.execute(text("""
        SELECT count(*) AS starts, count(DISTINCT track_version_id) AS distinct_versions
        FROM playback_sessions WHERE created_at BETWEEN :since AND :now
    """), {"now": now, "since": now - timedelta(days=1)}).mappings().one()
    main = db.execute(text("""
        SELECT created_at AS started_at,ends_at>:now AS current_window FROM playback_sessions
        WHERE station_id='main' AND created_at<=:now
        ORDER BY created_at DESC,playback_session_id DESC LIMIT 1
    """), {"now": now}).mappings().first()
    upcoming = db.scalar(text("""
        SELECT count(*) FROM live_uploads u JOIN track_versions v USING(track_version_id)
        WHERE u.status='approved' AND u.rights_music AND u.rights_radio
            AND v.broadcast_allowed AND v.approved_at<=:now AND v.withdrawn_at IS NULL
            AND NOT EXISTS (SELECT FROM playback_sessions p WHERE p.track_version_id=v.track_version_id
                            AND p.created_at<=:now)
    """), {"now": now})
    forum_pending = None
    if EXTENSIONS["forum"] <= tables:
        forum_pending = db.scalar(text("""
            SELECT count(*) FROM zrd_extensions.forum_queue WHERE state='queued' AND queued_at<=:now
        """), {"now": now})
    return {"accounts": dict(totals), "uploads": by_status,
            "awaiting_clarification": sum(row.clarification for row in uploads)
            if "moderation_messages" in tables else None,
            "approved_unplayed": upcoming, "forum_pending": forum_pending,
            "airings_24h": dict(registered), "last_main_airing": dict(main) if main else None}


def _owner_view(app, revision):
    artwork = getattr(app.state, "studio_artwork", None)
    if not isinstance(artwork, Artwork):
        return {"configuration": revision, "cache": None, "volume": None}
    now = monotonic()
    with artwork.cache_lock:
        entries = [len(value) for expires, value in artwork.cache.values() if expires > now]
    cache = {"image_entries": len(entries), "image_bytes": sum(entries), "temporary_media": None}
    volume = None
    if isinstance(artwork.pool, PreviewPool):
        source = artwork.pool.cache
        try:
            with source._exclusive():
                sizes = [item.stat().st_size for item in source._files()]
            cache["temporary_media"] = {"files": len(sizes), "bytes": sum(sizes),
                                        "limit_bytes": source.max_bytes, "ttl_seconds": source.ttl_seconds}
            total, _, free = disk_usage(source.root)
            volume = {"scope": "api_preview_cache", "total_bytes": total, "free_bytes": free}
        except OSError:
            pass
    return {"configuration": revision, "cache": cache, "volume": volume}


def _scheduler_status():
    try:
        with httpx.Client(trust_env=False, timeout=1.5, follow_redirects=False) as client:
            with client.stream("GET", "http://scheduler:8091/health") as response:
                return "checks_passed" if response.status_code == 200 else "check_failed"
    except httpx.HTTPError:
        return "unreachable"


def _icecast_status():
    try:
        with socket.create_connection(("icecast", 8000), timeout=1.5):
            return "tcp_reachable"
    except OSError:
        return "unreachable"


def attach(api, connection, session):
    from .analytics import attach as attach_analytics
    attach_analytics(api, connection, session)

    def staff(user=Depends(session)):
        if not allowed(user.role, "statistics"):
            raise HTTPException(403, "forbidden")
        return user

    @api.get("/admin/insights")
    def overview(request: Request, user=Depends(staff), db=Depends(connection)):
        now = db.scalar(text("SELECT clock_timestamp()"))
        config = current(db)
        tables = _extensions(db)
        modules = {name: "available" if requires <= tables else "schema_unavailable"
                   for name, requires in EXTENSIONS.items()}
        if not config.settings["notifications"]["in_app"]:
            modules["notifications"] = "disabled"
        if not config.settings["feature_flags"].get("artist_music", True):
            modules["artist_profiles"] = "disabled"
        result = {"observed_at": now, **_counts(db, now, tables),
                  "modules": modules, "postgresql": "reachable"}
        if user.role == "owner":
            result["owner_view"] = _owner_view(request.app, config.revision)
        return result

    @api.get("/admin/insights/services")
    def services(user=Depends(staff), db=Depends(connection)):
        now = db.scalar(text("SELECT clock_timestamp()"))
        # Release the session transaction before touching an internal service.
        db.commit()
        scheduler = icecast = "not_checked"
        if os.environ.get("PUBLIC_BASE_URL", "").rstrip("/") == "https://radio-zrd.example.invalid":
            scheduler = _scheduler_status()
            icecast = _icecast_status()
        return {"observed_at": now, "scheduler": scheduler, "icecast": icecast,
                "redis": "checked_by_scheduler" if scheduler == "checks_passed" else "not_checked",
                "liquidsoap": "not_checked", "telegram": "not_checked"}
