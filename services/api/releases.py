"""Ordered release entries reference approved versions already held in the catalogue."""

import json
import re

from fastapi import HTTPException
from sqlalchemy import text
from .publication_read import published


def available(db):
    return db.scalar(text("SELECT to_regclass('zrd_extensions.release_tracklists') IS NOT NULL"))


def decorate(db, page):
    """One query for all authorized releases on this page, including favourites."""
    if not available(db):
        return
    page["tracklists"] = True
    rows = {r["id"]: r for r in page["releases"]}
    if not rows:
        return
    details = db.execute(text("""
        SELECT x.release_id,x.label,x.remix,a.id AS cover
        FROM zrd_extensions.release_tracklists x
        JOIN releases r ON r.id=x.release_id AND r.owner_id=x.owner_id
        LEFT JOIN zrd_extensions.artwork a ON a.id=x.cover AND a.owner_id=x.owner_id
          AND a.kind='cover' AND a.state='ready'
        WHERE x.release_id=ANY(:ids)
    """), {"ids": list(rows)})
    for detail in details:
        row = rows[detail.release_id]
        if row["kind"] == "single" and detail.remix:
            row["kind"] = "remix"
        row.update(label=detail.label, cover=detail.cover)


def items(db, uid, release_id):
    if not available(db):
        raise HTTPException(503, "tracklists_unavailable")
    args = {"uid": uid, "release": release_id}
    if not db.scalar(text("""
        SELECT true FROM releases WHERE id=:release AND (visible OR owner_id=:uid)
    """), args):
        raise HTTPException(404, "release_missing")
    rows = db.execute(published(db, """
        SELECT entry.data->>'title' AS title, row_number() OVER (ORDER BY entry.position) AS position,
               entry.data->>'track_version_id' AS track_version_id, visible.track_id, visible.duration_seconds,
               CASE WHEN visible.preview_allowed AND visible.telegram_file_id IS NOT NULL
                    THEN '/api/v1/music/audio/' || visible.track_version_id END AS audio_url,
               entry.data->>'track_version_id' IS NOT NULL AND visible.track_id IS NULL AS unavailable
        FROM releases r JOIN zrd_extensions.release_tracklists saved
          ON saved.release_id=r.id AND saved.owner_id=r.owner_id
        CROSS JOIN LATERAL jsonb_array_elements(saved.entries) WITH ORDINALITY AS entry(data,position)
        LEFT JOIN LATERAL (
            SELECT t.id AS track_id, v.track_version_id, v.preview_allowed, v.telegram_file_id,
                   u.duration_seconds
            FROM track_versions v JOIN tracks t ON t.id=v.track_id AND t.owner_id=v.owner_id
            LEFT JOIN live_uploads u ON u.track_id=t.id AND u.track_version_id=v.track_version_id
               AND u.owner_id=v.owner_id AND u.status='approved'
            WHERE v.track_version_id=entry.data->>'track_version_id' AND v.owner_id=r.owner_id
              AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL AND t.visible
        ) visible ON true
        WHERE r.id=:release AND (r.visible OR r.owner_id=:uid)
          AND (r.kind IN ('ep','album') OR r.owner_id=:uid)
          AND (entry.data->>'track_version_id' IS NULL OR visible.track_id IS NOT NULL OR r.owner_id=:uid)
        ORDER BY entry.position
    """), args).mappings()
    result = []
    for row in rows:
        entry = dict(row)
        if row.audio_url and not re.fullmatch(r"[a-zA-Z0-9-]{1,128}", row.track_version_id):
            entry["audio_url"] = None
        if row.duration_seconds is None:
            entry.pop("duration_seconds")
        result.append(entry)
    return result


def save(db, uid, release_id, body):
    """The core release row is already locked by INSERT/UPDATE, in the same transaction."""
    from .studio import require_art

    if not available(db):
        if body.kind == "remix" or body.label or body.cover or body.tracks is not None:
            raise HTTPException(503, "tracklists_unavailable")
        return
    args = {"uid": uid, "release": release_id}
    old = db.execute(text("""
        SELECT entries,cover,label,remix FROM zrd_extensions.release_tracklists
        WHERE release_id=:release AND owner_id=:uid
    """), args).first()
    if not old and not (body.tracks or body.cover or body.label or body.kind == "remix"):
        return
    cover = body.cover if not old or "cover" in body.model_fields_set else old.cover
    label = body.label if not old or "label" in body.model_fields_set else old.label
    legacy = not body.model_fields_set.intersection({"label", "cover", "tracks", "rights_cover"})
    remix = body.kind == "remix" or bool(old and old.remix and legacy and body.kind == "single")
    if cover and (not old or old.cover != cover):
        require_art(db, uid, cover, "cover")
        if not body.rights_cover:
            raise HTTPException(422, "cover_rights_required")
    entries = old.entries if old else []
    if body.tracks is not None:
        bound = {entry["track_version_id"] for entry in entries}
        entries = [row.model_dump() for row in body.tracks]
        new = {track["track_version_id"] for track in entries if track["track_version_id"]} - bound
        if new:
            found = set(db.scalars(text("""
                SELECT v.track_version_id FROM track_versions v
                JOIN tracks t ON t.id=v.track_id AND t.owner_id=v.owner_id
                WHERE v.owner_id=:uid AND t.visible AND v.approved_at IS NOT NULL
                  AND v.withdrawn_at IS NULL AND v.track_version_id=ANY(:new)
            """), {**args, "new": list(new)}))
            if found != new:
                raise HTTPException(422, "invalid_version")
    if not db.scalar(text("""
        INSERT INTO zrd_extensions.release_tracklists AS old(release_id,owner_id,entries,remix,label,cover)
        VALUES (:release,:uid,CAST(:entries AS jsonb),:remix,:label,:cover)
        ON CONFLICT(release_id) DO UPDATE SET entries=excluded.entries, remix=excluded.remix,
          label=excluded.label, cover=excluded.cover WHERE old.owner_id=excluded.owner_id
        RETURNING true
    """), {**args, "entries": json.dumps(entries), "remix": remix,
           "label": label, "cover": cover}):
        raise HTTPException(409, "release_missing")
