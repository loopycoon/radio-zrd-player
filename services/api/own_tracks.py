"""Private author inventory. The subject is always the signed session's internal ID."""
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Response
from sqlalchemy import text

from .publication_read import published
from .station_catalog import released


Category = Literal["all","demos","releases","ai"]
State = Literal["all","approved","hidden","pending","clarification","rejected","draft",
                "processing","uncertain","cancelled","withdrawn","edited"]
PAGE = 24


def inventory(db, uid, category, state, cursor):
    # A version can exist without upload_details, an AI declaration or an upload
    # row. An unfinished reservation can exist without a track/version yet.
    if not db.scalar(text("SELECT to_regclass('zrd_extensions.track_ai') IS NOT NULL")):
        raise HTTPException(503,"community_unavailable")
    rows = db.execute(published(db,f"""
        WITH owned AS (
            SELECT v.track_id AS id,v.track_id,v.track_version_id,v.version_no,
                   v.title,v.genre,v.style,t.visible,u.upload_id,
                   CASE WHEN v.withdrawn_at IS NOT NULL THEN 'withdrawn'
                        WHEN u.status='rejected' THEN 'rejected'
                        WHEN v.approved_at IS NULL OR (u.status IS NOT NULL AND u.status<>'approved')
                          THEN CASE WHEN m.kind='clarification' THEN 'clarification' ELSE 'pending' END
                        WHEN NOT t.visible THEN 'hidden' ELSE 'approved' END AS state,
                   (v.status='released' OR {released(db)}
                      OR EXISTS(SELECT FROM releases r WHERE r.owner_id=:uid
                            AND r.track_version_id=v.track_version_id)) AS released,
                   a.used_ai,d.cover,
                   coalesce(u.status='approved' AND u.rights_music AND u.rights_radio
                        AND v.telegram_file_id IS NOT NULL AND v.approved_at IS NOT NULL
                        AND v.withdrawn_at IS NULL,false) AS editable,
                   EXISTS(SELECT FROM zrd_extensions.track_edit_drafts e
                        LEFT JOIN zrd_extensions.track_publications p USING(track_version_id)
                        WHERE e.track_version_id=v.track_version_id AND e.track_id=t.id
                            AND e.owner_id=:uid AND e.revision>coalesce(p.revision,0)) AS has_draft
            FROM tracks t JOIN track_versions v ON v.track_id=t.id AND v.owner_id=t.owner_id
            LEFT JOIN live_uploads u ON u.owner_id=t.owner_id AND u.track_id=t.id
                AND u.track_version_id=v.track_version_id
            LEFT JOIN zrd_extensions.track_ai a ON a.track_version_id=v.track_version_id
            LEFT JOIN zrd_extensions.upload_details d ON d.upload_id=u.upload_id
            LEFT JOIN LATERAL (
                SELECT kind FROM zrd_extensions.moderation_messages WHERE upload_id=u.upload_id
                ORDER BY sequence DESC LIMIT 1
            ) m ON true
            WHERE t.owner_id=:uid
            UNION ALL
            SELECT u.upload_id,NULL,NULL,NULL,u.title,u.genre,u.style,false,u.upload_id,
                CASE WHEN c.upload_id IS NOT NULL AND u.status='draft' THEN 'cancelled' ELSE u.status END,
                coalesce(d.details->'released'='true'::jsonb,false),a.used_ai,d.cover,false,false
            FROM live_uploads u
            LEFT JOIN zrd_extensions.track_ai a ON a.upload_id=u.upload_id
            LEFT JOIN zrd_extensions.upload_details d ON d.upload_id=u.upload_id
            LEFT JOIN zrd_extensions.upload_cancellations c ON c.upload_id=u.upload_id AND c.owner_id=:uid
            WHERE u.owner_id=:uid AND u.track_version_id IS NULL AND u.track_id IS NULL
        ), filtered AS (
            SELECT * FROM owned
            WHERE (:category='all' OR (:category='ai' AND used_ai)
                   OR (:category='releases' AND released) OR (:category='demos' AND NOT released))
            AND (:state='all' OR :state=state OR (:state='edited' AND has_draft))
        ), page AS (
            SELECT DISTINCT id FROM filtered WHERE CAST(:cursor AS uuid) IS NULL OR id<:cursor
            ORDER BY id DESC LIMIT :limit
        )
        SELECT f.* FROM filtered f JOIN page USING(id)
        ORDER BY id DESC,version_no DESC
    """), {"uid":uid,"category":category,"state":state,"cursor":cursor,"limit":PAGE+1}).mappings()
    groups = {}
    for row in rows:
        item = dict(row)
        groups.setdefault(item.pop("id"),[]).append(item)
    items = [{"id":key,"versions":versions} for key,versions in groups.items()]
    return {"items":items[:PAGE],"next_cursor":items[PAGE-1]["id"] if len(items)>PAGE else None}


def attach(api,connection,participant):
    @api.get("/music/me/tracks")
    def mine(response:Response,category:Category="all",state:State="all",cursor:UUID|None=None,
             user=Depends(participant),db=Depends(connection)):
        response.headers["Cache-Control"] = "private, no-store"
        return inventory(db,user.id,category,state,cursor)
