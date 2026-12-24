"""Server checks for opt-in playlist sharing, saved links, and public cover licences."""

from fastapi import HTTPException
from sqlalchemy import text

from services.worker.tags import has_private_telegram_link

from . import listeners
from .publication_read import published


def enabled(db):
    return bool(db.scalar(text("SELECT to_regclass('zrd_extensions.playlist_visibility') IS NOT NULL")))


def cover_predicate(db):
    if not enabled(db):
        return "false"
    return """EXISTS (
        SELECT FROM zrd_extensions.playlists p
        JOIN zrd_extensions.playlist_visibility pv ON pv.playlist_id=p.id AND pv.is_public
        JOIN zrd_extensions.playlist_art_rights pr ON pr.playlist_id=p.id AND pr.owner_id=p.owner_id
        WHERE p.cover=a.id AND p.owner_id=a.owner_id AND pr.artwork_id=a.id AND pr.sha256=a.sha256
    )"""


def readable(db, uid, key):
    if not enabled(db):
        raise HTTPException(404, "not_found")
    # Serialize the visibility decision with editing/removal until this transaction finishes.
    row = db.execute(text("""
        SELECT p.revision,p.owner_id=:uid AS mine FROM zrd_extensions.playlists p
        WHERE p.id=:id FOR SHARE
    """), {"uid": uid, "id": key}).first()
    # If we waited for the owner to finish closing a public list, read visibility
    # with a fresh snapshot. A joined row from before the lock wait could be stale.
    if not row or (not row.mine and not db.scalar(text("""
        SELECT is_public FROM zrd_extensions.playlist_visibility WHERE playlist_id=:id
    """), {"id": key})):
        raise HTTPException(404, "not_found")
    return row


def mark_saved(db, uid, key, saved):
    if readable(db, uid, key).mine:
        raise HTTPException(422, "invalid_body")
    if saved:
        sql = """INSERT INTO zrd_extensions.saved_playlists(user_id,playlist_id)
                 VALUES(:uid,:id) ON CONFLICT DO NOTHING"""
    else:
        sql = """DELETE FROM zrd_extensions.saved_playlists WHERE playlist_id=:id AND user_id=:uid"""
    db.execute(text(sql), {"uid": uid, "id": key})
    return {"saved": saved}


def summaries(db, uid, latest, *, key=None, profile=None, public_offset=None):
    if not enabled(db):
        raise HTTPException(404, "not_found")
    order = "p.mine DESC,coalesce(p.saved_at,p.created_at) DESC,p.id"
    if public_offset is not None:
        condition = "v.is_public"
        order = "p.updated_at DESC,p.id LIMIT 65 OFFSET :offset"
    elif profile is not None:
        condition = "v.is_public AND a.id=:profile"
    elif key is not None:
        condition = "p.id=:id AND (p.owner_id=:uid OR v.is_public)"
    else:
        condition = "p.owner_id=:uid OR (v.is_public AND s.user_id IS NOT NULL)"
    # The shared projection never counts a hidden recording, even for its author.
    # The original list owner can still manage their own private tracks.
    rows = db.execute(published(db, f"""
        WITH authors AS ({listeners._visible(db, for_authors=True)}), available AS ({latest}),
        sources AS (
            SELECT p.id,p.name,p.revision,p.owner_id=:uid AS mine,
                CASE WHEN p.owner_id=:uid OR EXISTS (
                    SELECT FROM zrd_extensions.playlist_art_rights r
                    JOIN zrd_extensions.artwork art ON art.id=r.artwork_id AND art.sha256=r.sha256
                    WHERE r.playlist_id=p.id AND r.owner_id=p.owner_id AND r.artwork_id=p.cover
                      AND art.owner_id=p.owner_id AND art.kind='cover' AND art.state='ready'
                ) THEN p.cover END AS cover,
                coalesce(v.is_public,false) AS public, coalesce(v.description,'') AS description,
                p.created_at,coalesce(v.changed_at,p.created_at) AS updated_at,
                coalesce(a.name,'Слушатель') AS author,a.id AS author_id,a.kind AS author_kind,
                s.user_id IS NOT NULL AS saved,s.saved_at
            FROM zrd_extensions.playlists p
            LEFT JOIN zrd_extensions.playlist_visibility v ON v.playlist_id=p.id
            LEFT JOIN zrd_extensions.saved_playlists s ON s.playlist_id=p.id AND s.user_id=:uid
            LEFT JOIN authors a ON a.author_id=p.owner_id
            WHERE {condition}
        )
        SELECT p.id,p.name,p.cover,p.revision,p.mine,p.public,p.description,p.created_at,p.updated_at,
               p.author,p.author_id,p.author_kind,p.saved,totals.count,totals.duration_seconds
        FROM sources p CROSS JOIN LATERAL (
            SELECT count(*) AS count, CASE WHEN count(*)=count(u.duration_seconds)
                THEN coalesce(sum(u.duration_seconds),0) END AS duration_seconds
            FROM zrd_extensions.playlist_tracks i
            JOIN available t ON t.track_id=i.track_id AND (t.visible OR p.mine)
            LEFT JOIN live_uploads u ON u.track_version_id=t.track_version_id
                AND u.track_id=t.track_id AND u.owner_id=t.owner_id AND u.status='approved'
            WHERE i.playlist_id=p.id
        ) totals
        ORDER BY {order}
    """), {"uid": uid, "id": key, "profile": profile, "offset": public_offset}).mappings().all()
    if key is not None and not rows:
        raise HTTPException(404, "not_found")
    return rows[0] if key is not None else rows


def write(db, uid, key, body, revision):
    if not enabled(db):
        if getattr(body, "public", False) or getattr(body, "description", ""):
            raise HTTPException(503, "library_unavailable")
        return
    # Retain the reviewed snapshot for independent appeals and restoration.
    # Owners can still delete a playlist, which removes it from the queue.
    from .materials import guard
    guard(db, "playlist", key)
    if not hasattr(body, "public"):
        db.execute(text("""
            INSERT INTO zrd_extensions.playlist_visibility(playlist_id) VALUES (:id)
            ON CONFLICT(playlist_id) DO UPDATE SET changed_at=clock_timestamp()
        """), {"id": key})
        return
    old = db.execute(text("""
        SELECT is_public,description FROM zrd_extensions.playlist_visibility WHERE playlist_id=:id
    """), {"id": key}).first()
    public = body.public if not old or "public" in body.model_fields_set else old.is_public
    description = body.description if not old or "description" in body.model_fields_set else old.description
    if has_private_telegram_link(body.name) or has_private_telegram_link(description):
        raise HTTPException(422, "invalid_body")
    if public and body.cover:
        params = {"id": key, "rev": revision, "uid": uid, "cover": body.cover}
        covered = db.scalar(text("""
            SELECT EXISTS(SELECT FROM zrd_extensions.playlist_art_rights r
                JOIN zrd_extensions.artwork a ON a.id=r.artwork_id AND a.sha256=r.sha256
                WHERE r.playlist_id=:id AND r.owner_id=:uid AND r.artwork_id=:cover)
        """), params)
        if body.rights_cover:
            db.execute(text("""
                INSERT INTO zrd_extensions.playlist_art_rights(
                    playlist_id,revision,owner_id,artwork_id,sha256,terms)
                SELECT :id,:rev,:uid,a.id,a.sha256,'playlist-public-cover-v1'
                FROM zrd_extensions.artwork a WHERE a.id=:cover AND a.owner_id=:uid
                    AND a.state='ready' AND a.kind='cover'
            """), params)
        elif not covered or not old or not old.is_public:
            raise HTTPException(422, "cover_rights_required")
    db.execute(text("""
        INSERT INTO zrd_extensions.playlist_visibility(playlist_id,is_public,description)
        VALUES(:id,:public,:description)
        ON CONFLICT(playlist_id) DO UPDATE SET is_public=excluded.is_public,
            description=excluded.description,changed_at=clock_timestamp()
    """), {"id": key, "public": public, "description": description})
    if not public and old and old.is_public:
        db.execute(text("DELETE FROM zrd_extensions.saved_playlists WHERE playlist_id=:id"), {"id": key})
