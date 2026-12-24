"""Listener's private playback and feedback history. No new telemetry, identities or artist grants."""

from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Query
from sqlalchemy import text

from . import feedback_archive
from .publication_read import published

PAGE = 24
Kind = Literal["listens", "comments", "ratings"]
Cursor = Annotated[str, Query(pattern=r"^(?:[a-f0-9-]{36}|[a-f0-9]{64})$")]


def _source(db, kind):
    if kind == "listens":
        # Same two-second floor as the statistics cards. A media request alone is never a listen.
        return f"""
            WITH entries AS (
                SELECT p.id::text AS id,p.opened AS stamp,p.version_id AS version,
                       NULL::text AS body,NULL::int AS position_ms,NULL::int AS score,
                       p.heard_ms,CASE WHEN p.station='main-split' THEN 'main' ELSE p.station END AS station
                FROM zrd_extensions.stats_plays p
                JOIN track_versions v ON v.track_version_id=p.version_id
                JOIN tracks t ON t.id=v.track_id AND t.owner_id=v.owner_id
                WHERE p.actor=:uid AND p.heard_ms>=2000 AND {feedback_archive.VISIBLE}
            )
        """
    if not db.scalar(text("SELECT to_regclass('zrd_extensions.feedback_receipts') IS NOT NULL")):
        raise HTTPException(503, "archive_unavailable")
    if kind == "comments":
        return feedback_archive._ledger(db, """
            EXISTS (SELECT FROM zrd_extensions.moments m WHERE m.author=:uid AND m.version=v.track_version_id)
            OR EXISTS (SELECT FROM feedback_comments c JOIN playback_sessions b USING(playback_session_id)
                       WHERE c.voter_id=:uid AND b.track_version_id=v.track_version_id)
        """) + """
            , mine AS (
                SELECT id,stamp,version,body,position_ms,score,NULL::int AS heard_ms,NULL::text AS station
                FROM entries WHERE author=:uid AND body IS NOT NULL AND NOT confidential
            )
        """
    from .votes import rating_source
    return feedback_archive._ledger(db, f"""
        EXISTS (SELECT FROM {rating_source(db)} e
                WHERE e.voter_id=:uid AND e.track_version_id=v.track_version_id AND e.active)
    """) + """
        , mine AS (
            SELECT r.request_id::text AS id,r.created_at AS stamp,r.track_version_id AS version,
                   s.body,s.position_ms,r.value AS score,NULL::int AS heard_ms,NULL::text AS station
            FROM votes r LEFT JOIN sources s ON s.author=r.voter_id AND s.version=r.track_version_id
              AND (r.source_moment=s.moment OR (r.playback_session_id=s.airing AND r.comment_hash=s.digest))
            WHERE r.voter_id=:uid
        )
    """


def attach(api, connection, member):
    @api.get("/history/{kind}")
    def page(kind: Kind, before: Cursor | None = None, user=Depends(member), db=Depends(connection)):
        source = "entries" if kind == "listens" else "mine"
        rows = db.execute(published(db, _source(db, kind) + f"""
            , page AS (
                SELECT h.* FROM {source} h WHERE CAST(:before AS text) IS NULL OR (h.stamp,h.id)<
                    (SELECT stamp,id FROM {source} WHERE id=:before)
                ORDER BY h.stamp DESC,h.id DESC LIMIT :take
            )
            SELECT h.*,v.title,v.track_id,v.version_no,
                   coalesce(u.artist,a.name,'') AS artist,
                   CASE WHEN t.visible THEN t.owner_id END AS artist_id,
                   coalesce(d.cover::text,CASE WHEN d.details->>'cover'='standard' THEN 'standard' END) AS cover,
                   ai.used_ai,v.preview_allowed AND v.telegram_file_id IS NOT NULL AS playable
            FROM page h JOIN track_versions v ON v.track_version_id=h.version
            JOIN tracks t ON t.id=v.track_id AND t.owner_id=v.owner_id
            LEFT JOIN artist_profiles a ON a.user_id=v.owner_id
            LEFT JOIN live_uploads u ON u.track_version_id=h.version AND u.owner_id=v.owner_id
                AND u.track_id=t.id AND u.status='approved'
            LEFT JOIN zrd_extensions.upload_details d ON d.upload_id=u.upload_id
            LEFT JOIN zrd_extensions.track_ai ai ON ai.track_version_id=h.version
            ORDER BY h.stamp DESC,h.id DESC
        """), {"uid": user.id, "before": before, "take": PAGE+1}).mappings().all()
        return {"items": rows[:PAGE], "next": rows[PAGE-1].id if len(rows) > PAGE else None}
