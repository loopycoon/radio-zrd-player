"""Author-defined ordering, applied after visibility checks and before cursor paging."""

import json
from hashlib import sha256
from typing import Literal

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import text

from .publication_read import published

Category = Literal["demos", "releases"]


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected: str = Field(pattern="^[0-9a-f]{64}$")
    positions: list[StrictInt]


def installed(db):
    return bool(db.scalar(text("SELECT to_regclass('zrd_extensions.artist_sequences') IS NOT NULL")))


def albums(db):
    return bool(db.scalar(text("SELECT to_regclass('zrd_extensions.release_albums') IS NOT NULL")))


def page(db, source, params, filters, limit, *, releases):
    # A custom ordering never exposes private items or their positions to other viewers.
    # A cursor no longer visible in this scope produces an empty page.
    direction = "ASC" if filters.order == "asc" else "DESC"
    extra = genre = format_filter = ""
    if releases:
        extra = """LEFT JOIN zrd_extensions.release_meta m ON m.release_id=v.item_id AND m.owner_id=v.artist_id"""
        extra += """ LEFT JOIN zrd_extensions.release_tracklists x
                       ON x.release_id=v.item_id AND x.owner_id=v.artist_id"""
        collection = "false"
        if albums(db):
            extra += """ LEFT JOIN zrd_extensions.release_albums c
                           ON c.release_id=v.item_id AND c.owner_id=v.artist_id"""
            collection = "coalesce(c.collection,false)"
        genre = """OR EXISTS(SELECT FROM jsonb_array_elements_text(m.genres) g(name)
                             WHERE lower(g.name)=lower(:genre))"""
        format_filter = f"""AND (:format='all' OR (:format='tracks' AND v.kind='single')
              OR (:format='single' AND v.kind='single' AND NOT coalesce(x.remix,false))
              OR (:format='remix' AND v.kind='single' AND x.remix)
              OR (:format='albums' AND v.kind='album')
              OR (:format='ep' AND v.kind='ep') OR (:format='lp' AND v.kind='album' AND m.lp)
              OR (:format='album' AND v.kind='album' AND NOT coalesce(m.lp,false) AND NOT {collection})
              OR (:format='collection' AND v.kind='album' AND {collection}))"""
    rows = db.execute(published(db, f"""
        WITH visible_items AS ({source}), filtered AS (
            SELECT v.* FROM visible_items v {extra}
            WHERE (:genre='' OR lower(v.genre)=lower(:genre) {genre})
              AND (:style='' OR lower(v.style)=lower(:style)) {format_filter}
        ), ranked AS (
            SELECT v.item_id,row_number() OVER (
                ORDER BY array_position(s.items,v.item_id) ASC NULLS LAST,
                         v.stamp {direction},v.item_id {direction}
            ) AS n
            FROM filtered v LEFT JOIN zrd_extensions.artist_sequences s
                ON :custom AND s.artist_id=v.artist_id AND s.category=:category
        )
        SELECT f.* FROM filtered f JOIN ranked r ON r.item_id=f.item_id
        WHERE CAST(:cursor AS uuid) IS NULL OR r.n>(SELECT n FROM ranked WHERE item_id=:cursor)
        ORDER BY r.n LIMIT :limit
    """), {**params, "genre": filters.genre.strip(), "style": filters.style.strip(),
           "category": "releases" if releases else "demos", "format": filters.format,
           "custom": filters.order == "desc" and not params["starred"],
           "cursor": filters.cursor, "limit": limit+1}).mappings().all()
    return rows[:limit], rows[limit-1].item_id if len(rows) > limit else None


DEMOS = """
    SELECT DISTINCT ON (v.track_id) v.track_id AS id,v.title,t.visible,v.approved_at AS stamp
    FROM track_versions v JOIN tracks t ON t.id=v.track_id AND t.owner_id=v.owner_id
    WHERE v.owner_id=:uid AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
    ORDER BY v.track_id,v.version_no DESC
"""
RELEASES = """
    SELECT id,title,visible,release_date AS stamp FROM releases WHERE owner_id=:uid
"""


def snapshot(db, user_id, category):
    if not installed(db):
        raise HTTPException(503, "studio_unavailable")
    rows = db.execute(published(db, f"""
        WITH works AS ({DEMOS if category == 'demos' else RELEASES})
        SELECT w.id,w.title,w.visible,coalesce(:category='demos' AND w.id=a.pinned,false) AS pinned
        FROM works w LEFT JOIN zrd_extensions.artist_sequences s
            ON s.artist_id=:uid AND s.category=:category
        LEFT JOIN zrd_extensions.artist_pages a ON a.user_id=:uid
        ORDER BY array_position(s.items,w.id) ASC NULLS LAST,w.stamp DESC,w.id DESC
    """), {"uid": user_id, "category": category}).mappings().all()
    stamp = sha256(user_id.bytes+category.encode()+b"".join(row.id.bytes for row in rows))
    return {"items": rows, "revision": stamp.hexdigest()}


def attach(api, connection, participant):
    @api.get("/music/me/order/{category}")
    def order(category: Category, user=Depends(participant), db=Depends(connection)):
        return snapshot(db, user.id, category)

    @api.put("/music/me/order/{category}")
    def save(category: Category, body: Order, request: Request,
             user=Depends(participant), db=Depends(connection)):
        from .studio import audit
        from .uploads import _author_lock
        _author_lock(db, user.id)
        current = snapshot(db, user.id, category)
        items = current["items"]
        if current["revision"] != body.expected:
            raise HTTPException(409, "stale_revision")
        if sorted(body.positions) != list(range(len(items))):
            raise HTTPException(422, "invalid_body")
        ids = [items[i].id for i in body.positions]
        db.execute(text("""
            INSERT INTO zrd_extensions.artist_sequences(artist_id,category,items)
            VALUES(:uid,:category,CAST(:ids AS uuid[]))
            ON CONFLICT(artist_id,category) DO UPDATE SET items=excluded.items
        """), {"uid": user.id, "category": category, "ids": ids})
        audit(db, request, user, "artist.order", user.id, {"category": category, "count": len(ids)})
        return {"saved": True}


def save_meta(db, uid, release_id, body):
    if albums(db):
        if not db.scalar(text("""
            INSERT INTO zrd_extensions.release_albums AS old(release_id,owner_id,collection,participants)
            VALUES(:id,:uid,:collection,CAST(:people AS jsonb))
            ON CONFLICT(release_id) DO UPDATE SET
                collection=CASE WHEN :legacy_album THEN old.collection ELSE excluded.collection END,
                participants=CASE WHEN :change THEN excluded.participants ELSE old.participants END
            WHERE old.owner_id=excluded.owner_id RETURNING true
        """), {"uid": uid, "id": release_id, "collection": body.kind == "collection",
               "people": json.dumps(list(dict.fromkeys(body.participants or []))),
               "change": "participants" in body.model_fields_set,
               "legacy_album": body.kind == "album" and "participants" not in body.model_fields_set}):
            raise HTTPException(409, "release_missing")
    elif body.kind == "collection" or body.participants:
        raise HTTPException(503, "studio_unavailable")
    if not installed(db):
        if body.kind == "lp" or body.description or body.genres:
            raise HTTPException(503, "studio_unavailable")
        return
    old = db.execute(text("""
        SELECT lp,description,genres FROM zrd_extensions.release_meta
        WHERE release_id=:id AND owner_id=:uid
    """), {"id": release_id, "uid": uid}).first()
    supplied = body.model_fields_set
    if not old and body.kind != "lp" and not body.description and not body.genres:
        return
    lp = body.kind == "lp" or bool(old and old.lp and body.kind == "album"
                                    and not supplied.intersection({"description", "genres"}))
    description = old.description if old and "description" not in supplied else body.description
    genres = old.genres if old and "genres" not in supplied else list(dict.fromkeys(body.genres or []))
    if not db.scalar(text("""
        INSERT INTO zrd_extensions.release_meta AS prev(release_id,owner_id,lp,description,genres)
        VALUES(:id,:uid,:lp,:description,CAST(:genres AS jsonb))
        ON CONFLICT(release_id) DO UPDATE SET lp=excluded.lp,description=excluded.description,
            genres=excluded.genres WHERE prev.owner_id=excluded.owner_id RETURNING true
    """), {"id": release_id, "uid": uid, "lp": lp, "description": description, "genres": json.dumps(genres)}):
        raise HTTPException(409, "release_missing")


def decorate(db, releases):
    if not releases or not installed(db):
        return
    by_id = {row["id"]: row for row in releases}
    if albums(db):
        for extra in db.execute(text("""
            SELECT c.release_id,c.collection,c.participants FROM zrd_extensions.release_albums c
            JOIN releases r ON r.owner_id=c.owner_id AND r.id=c.release_id
            WHERE c.release_id=ANY(:ids)
        """), {"ids": list(by_id)}):
            entry = by_id[extra.release_id]
            if extra.collection and entry["kind"] == "album":
                entry["kind"] = "collection"
            if extra.participants:
                entry["participants"] = extra.participants
    for meta in db.execute(text("""
        SELECT m.release_id,m.lp,m.description,m.genres FROM zrd_extensions.release_meta m
        JOIN releases r ON r.owner_id=m.owner_id AND r.id=m.release_id
        WHERE m.release_id=ANY(:ids)
    """), {"ids": list(by_id)}):
        item = by_id[meta.release_id]
        if meta.lp and item["kind"] == "album":
            item["kind"] = "lp"
        item.update(description=meta.description, genres=meta.genres)
