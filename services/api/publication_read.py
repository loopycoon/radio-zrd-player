"""Single approved view of immutable sources. Explicit opt-in SELECTs only.

The extension migrator cannot read the core schema or create a privileged view.
Use security-invoker equivalents in the caller's query. Original uploads remain
the only source for ownership, claims, rights, retagging and draft fingerprints.
"""
import re
from uuid import uuid4

import httpx
from sqlalchemy import text

CONTRACT = 1
INSTANCE = uuid4().hex
SLOTS = ("api-a:8000", "api-b:8000")
HEADS = """
zrd_heads AS NOT MATERIALIZED (
    SELECT p.* FROM zrd_extensions.track_publications p
    JOIN track_versions src ON src.track_version_id=p.track_version_id
        AND src.track_id=p.track_id AND src.owner_id=p.owner_id AND src.sha256=p.source_sha256
    WHERE src.approved_at IS NOT NULL AND src.withdrawn_at IS NULL
)"""
VERSIONS = """
track_versions AS NOT MATERIALIZED (
    SELECT v.track_version_id,v.track_id,v.owner_id,
        coalesce(h.document->>'title',v.title) AS title,
        coalesce(h.document->>'genre',v.genre) AS genre,
        coalesce(h.document->>'style',v.style) AS style,
        CASE WHEN h.document->'details' ? 'cover' THEN NULL ELSE v.cover_url END AS cover_url,
        CASE WHEN h.document->'details' ? 'bpm' THEN (h.document->'details'->>'bpm')::numeric
            ELSE v.bpm END AS bpm,
        CASE WHEN h.document->'details' ? 'key' THEN h.document->'details'->>'key' ELSE v.key END AS key,
        v.version_no,v.status,v.approved_at,v.withdrawn_at,v.preview_allowed,
        coalesce(h.receipt->>'file_id',v.telegram_file_id) AS telegram_file_id,
        coalesce(h.receipt->>'file_unique_id',v.telegram_file_unique_id) AS telegram_file_unique_id,
        coalesce((h.receipt->>'message_id')::bigint,v.telegram_message_id) AS telegram_message_id,
        coalesce((h.receipt->>'bot_id')::bigint,v.bot_id) AS bot_id,
        coalesce((h.receipt->>'chat_id')::bigint,v.chat_id) AS chat_id,
        coalesce(h.receipt->>'sha256',v.sha256) AS sha256,
        coalesce((h.receipt->>'size')::bigint,v.size_bytes) AS size_bytes,
        v.broadcast_allowed
    FROM track_versions v LEFT JOIN zrd_heads h USING(track_version_id)
)"""
UPLOADS = """
live_uploads AS NOT MATERIALIZED (
    SELECT u.upload_id,u.request_id,u.owner_id,
        coalesce(h.document->>'artist',u.artist) AS artist,
        coalesce(h.document->>'title',u.title) AS title,
        coalesce(h.document->>'genre',u.genre) AS genre,
        coalesce(h.document->>'style',u.style) AS style,
        u.rights_music,u.rights_radio,u.created_at,u.claimed_at,u.reviewed_at,u.reviewer_id,
        u.status,u.source_sha256,u.audio_sha256,u.fingerprint,u.source_size_bytes,
        u.duration_seconds,u.track_id,u.track_version_id
    FROM live_uploads u LEFT JOIN zrd_heads h USING(track_version_id,track_id,owner_id)
)"""
DETAILS = """
zrd_current_details AS NOT MATERIALIZED (
    SELECT u.upload_id,coalesce(h.document->'details',d.details) AS details,
        CASE WHEN h.document->'details' ? 'cover'
             THEN nullif(h.document->'details'->>'cover','standard')::uuid ELSE d.cover END AS cover
    FROM live_uploads u
    LEFT JOIN zrd_extensions.upload_details d USING(upload_id)
    LEFT JOIN zrd_heads h USING(track_version_id,track_id,owner_id)
    WHERE d.upload_id IS NOT NULL OR h.track_version_id IS NOT NULL
)"""


def installed(db):
    return bool(db.scalar(text("SELECT to_regclass('zrd_extensions.track_publications') IS NOT NULL")))


def effective(db, sql: str) -> str:
    """Compose static catalogue SELECTs only. Never modify the SQL of a write or row lock."""
    query = sql.lstrip()
    if not re.match(r"(?:SELECT|WITH)\s",query,re.I) or re.search(
        r"\b(?:UPDATE|DELETE|INSERT|MERGE|FOR\s+SHARE)\b",query,re.I
    ):
        raise ValueError("expected catalogue read")
    if not installed(db):
        return sql
    sources = [HEADS]
    if "track_versions" in query:
        sources.append(VERSIONS)
    if "live_uploads" in query:
        sources.append(UPLOADS)
    if "zrd_extensions.upload_details" in query:
        sources.append(DETAILS)
        query = query.replace("zrd_extensions.upload_details", "zrd_current_details")
    if query[:4].upper()=="WITH":
        query = "," + query[4:]
    return "WITH " + ",".join(sources) + "\n" + query


def published(db, sql):
    return text(effective(db, sql))


def slot_contracts(*, require_ai=False):
    """Two distinct running processes on the fixed private Compose network, no redirects."""
    try:
        with httpx.Client(timeout=1.5,trust_env=False,follow_redirects=False) as client:
            seen = set()
            for address in SLOTS:
                response = client.get(f"http://{address}/_maintenance/publication-reader")
                if response.status_code != 200 or len(response.content)>256:
                    return False
                info = response.json()
                if (not isinstance(info,dict) or info.get("contract")!=CONTRACT
                        or (require_ai and info.get("ai") is not True)
                        or not isinstance(info.get("instance"),str)
                        or not re.fullmatch("[0-9a-f]{32}",info["instance"])):
                    return False
                seen.add(info["instance"])
            return len(seen)==2 and INSTANCE in seen
    except (ValueError,httpx.HTTPError,OSError):
        return False


def scheduler_ready(db):
    if not db.scalar(text("SELECT to_regclass('zrd_extensions.publication_readers') IS NOT NULL")):
        return False
    return bool(db.scalar(text("""
        SELECT EXISTS(SELECT FROM zrd_extensions.publication_readers
          WHERE station_id='main' AND contract=:contract
            AND ready_at BETWEEN clock_timestamp()-interval '15 seconds' AND clock_timestamp())
    """), {"contract":CONTRACT}))


def ready(db):
    """Deployment rollback takes the exclusive advisory lock before retiring a reader."""
    return (installed(db) and scheduler_ready(db)
            and bool(db.scalar(text("SELECT pg_try_advisory_xact_lock_shared(hashtext('zrd.publication.readers'))")))
            and slot_contracts() and scheduler_ready(db))
