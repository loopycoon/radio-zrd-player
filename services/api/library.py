"""Private-by-default collections. Store only track IDs, never audio or bot references."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints
from sqlalchemy import text

from . import library_search, library_shared
from .library_shared import cover_predicate as cover_predicate
from .listeners import lower_ru
from .publication_read import published
from .studio import require_art

PAGE = 64
BASE = "/music/library"
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160,
                                       pattern=r"^[^\x00-\x1f\x7f]+$")]
Version = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9-]{1,128}$")]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Favorite(Body):
    favorite: StrictBool


class Saved(Body):
    saved: StrictBool


class Selection(library_search.Filters):
    source: Literal["catalog", "favorites", "playlist"]
    editorial: StrictBool = False
    playlist_id: UUID | None = None
    offset: int = Field(default=0, ge=0, le=2_147_483_647)


class Versions(Body):
    versions: list[Version] = Field(min_length=1, max_length=128)
    playlist_id: UUID | None = None


class Details(Body):
    name: Name
    cover: UUID | None = None
    description: str = Field(default="", max_length=1500, pattern=r"^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f]*$")
    public: StrictBool = False
    rights_cover: StrictBool = False


class Create(Details):
    tracks: list[UUID] = Field(default_factory=list, max_length=256)


class Change(Body):
    expected_revision: int = Field(ge=1, strict=True)


class Edit(Change, Details):
    action: Literal["edit"]
    cover: UUID | None


class Add(Change):
    action: Literal["add"]
    tracks: list[UUID] = Field(min_length=1, max_length=256)


class Remove(Change):
    action: Literal["remove"]
    track: UUID


class Swap(Change):
    action: Literal["swap"]
    track: UUID
    other: UUID


class Move(Change):
    action: Literal["move"]
    track: UUID
    other: UUID


class Delete(Change):
    action: Literal["delete"]


# Same visibility as the demo catalogue. A broadcast-only withdrawal does not
# revoke preview rights. /music/audio revalidates the actual receipt and session.
VISIBLE = """
    FROM tracks t JOIN track_versions v ON v.track_id=t.id AND v.owner_id=t.owner_id
    WHERE (t.visible OR t.owner_id=:uid)
      AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
"""
def latest(*, editorial=False, artists=False):
    selection = "AND t.visible AND t.id=ANY(CAST(:ids AS uuid[]))" if editorial else ""
    if artists:
        selection += " AND t.visible AND t.owner_id=ANY(CAST(:artists AS uuid[]))"
    return f"""
    SELECT DISTINCT ON(t.id) t.id AS track_id,v.track_version_id,v.owner_id,v.title,t.visible,
        v.version_no,v.bpm,v.key,
        v.genre,v.style,v.approved_at,v.preview_allowed,v.telegram_file_id IS NOT NULL AS stored
    {VISIBLE} {selection} ORDER BY t.id,v.version_no DESC
    """


LATEST = latest()
def media(labels=""):
    return """
    SELECT v.track_id,v.track_version_id,v.owner_id AS artist_id,v.title,v.genre,v.style,
        coalesce(u.artist,a.name,'') AS artist,u.duration_seconds,v.version_no,v.bpm,v.key,v.visible,
        d.details->'genres' AS genres,d.details->'styles' AS styles,d.details->'subgenres' AS subgenres,
        CASE WHEN d.details->>'key_mode'='camelot' THEN d.details->>'key' END AS camelot,
        coalesce(d.cover::text,CASE WHEN d.details->>'cover'='standard' THEN 'standard' END) AS cover,
        ai.used_ai,""" + labels + """
        CASE WHEN v.preview_allowed AND v.stored AND v.track_version_id ~ '^[a-zA-Z0-9-]{1,128}$'
            THEN '/api/v1/music/audio/'||v.track_version_id END AS audio_url
    FROM available v
    LEFT JOIN artist_profiles a ON a.user_id=v.owner_id
    LEFT JOIN live_uploads u ON u.track_version_id=v.track_version_id
        AND u.owner_id=v.owner_id AND u.track_id=v.track_id AND u.status='approved'
    LEFT JOIN zrd_extensions.upload_details d ON d.upload_id=u.upload_id
    LEFT JOIN zrd_extensions.track_ai ai ON ai.track_version_id=v.track_version_id
"""


MEDIA = media()
ORDERS = {
    "catalog": ("", "v.approved_at DESC,v.track_id"),
    "favorites": ("""JOIN zrd_extensions.track_favorites f
                     ON f.track_id=v.track_id AND f.user_id=:uid""", "f.added_at DESC,v.track_id"),
    "playlist": ("""JOIN zrd_extensions.playlist_tracks p
                    ON p.track_id=v.track_id AND p.playlist_id=:id""", "p.position"),
}


def collection(db, uid, playlist_id, *, lock=False):
    row = db.execute(text("""
        SELECT revision FROM zrd_extensions.playlists WHERE id=:id AND owner_id=:uid
    """ + (" FOR UPDATE" if lock else "")), {"id": playlist_id, "uid": uid}).first()
    if not row:
        raise HTTPException(404, "not_found")
    return row.revision


def require_tracks(db, uid, tracks):
    visible = db.scalars(published(db, f"""
        SELECT DISTINCT t.id {VISIBLE} AND t.id=ANY(CAST(:tracks AS uuid[]))
    """), {"uid": uid, "tracks": tracks})
    if set(visible) != set(tracks):
        raise HTTPException(404, "not_found")


def append_tracks(db, uid, playlist_id, tracks):
    if not tracks:
        return False
    tracks = list(dict.fromkeys(tracks))
    require_tracks(db, uid, tracks)
    return bool(db.scalar(text("""
        WITH added AS (
            INSERT INTO zrd_extensions.playlist_tracks(playlist_id,track_id,position)
            SELECT :id,id,n + coalesce((SELECT max(position) FROM zrd_extensions.playlist_tracks
                                      WHERE playlist_id=:id),0)
            FROM unnest(CAST(:tracks AS uuid[])) WITH ORDINALITY AS input(id,n)
            ON CONFLICT (playlist_id,track_id) DO NOTHING RETURNING 1
        ) SELECT EXISTS(SELECT FROM added)
    """), {"id": playlist_id, "tracks": tracks}))


def attach(api, connection, participant):
    def member(response: Response, user=Depends(participant), db=Depends(connection)):
        response.headers["Cache-Control"] = "private, no-store"
        if not db.scalar(text("SELECT to_regclass('zrd_extensions.track_favorites') IS NOT NULL")):
            raise HTTPException(503, "library_unavailable")
        return user.id

    @api.get(BASE)
    def state(uid=Depends(member), db=Depends(connection)):
        favorites = list(db.scalars(published(db, f"""
            SELECT f.track_id FROM zrd_extensions.track_favorites f
            WHERE f.user_id=:uid AND EXISTS(SELECT 1 {VISIBLE} AND t.id=f.track_id)
            ORDER BY f.added_at DESC,f.track_id
        """), {"uid": uid}))
        if library_shared.enabled(db):
            summaries = library_shared.summaries(db, uid, LATEST)
            return {"favorites": favorites, "playlists": [row for row in summaries if row.mine],
                    "saved": [row for row in summaries if not row.mine], "sharing": True}
        lists = db.execute(published(db, f"""
            WITH available AS ({LATEST})
            SELECT p.id,p.name,p.cover,p.revision,count(v.track_id) AS count,
                CASE WHEN count(v.track_id)=count(u.duration_seconds)
                    THEN coalesce(sum(u.duration_seconds),0) END AS duration_seconds
            FROM zrd_extensions.playlists p
            LEFT JOIN zrd_extensions.playlist_tracks i ON i.playlist_id=p.id
            LEFT JOIN available v ON v.track_id=i.track_id
            LEFT JOIN live_uploads u ON u.track_version_id=v.track_version_id
                AND u.track_id=v.track_id AND u.owner_id=v.owner_id AND u.status='approved'
            WHERE p.owner_id=:uid GROUP BY p.id ORDER BY p.created_at DESC,p.id
        """), {"uid": uid}).mappings().all()
        return {"favorites": favorites, "playlists": lists}

    @api.get(BASE + "/preferences")
    def preferences(uid=Depends(member), db=Depends(connection)):
        return library_search.options(db, uid, LATEST)

    @api.put(BASE + "/preferences")
    def remember(body: library_search.Filters, uid=Depends(member), db=Depends(connection)):
        return library_search.save(db, uid, body)

    @api.get(BASE + "/community")
    def community(offset: int = Query(0,ge=0,le=2_147_483_647),
                  uid=Depends(member), db=Depends(connection)):
        page = library_shared.summaries(db, uid, LATEST, public_offset=offset)
        return {"items":page[:PAGE], "next":offset+PAGE if len(page)>PAGE else None}

    @api.get(BASE + "/playlists/{playlist_id}")
    def playlist(playlist_id: UUID, uid=Depends(member), db=Depends(connection)):
        return library_shared.summaries(db, uid, LATEST, key=playlist_id)

    @api.get(BASE + "/public/{profile}")
    def public(profile: Annotated[str, StringConstraints(pattern=r"^([a-f0-9-]{36}|[a-f0-9]{64})$")],
               uid=Depends(member), db=Depends(connection)):
        return {"items": library_shared.summaries(db, uid, LATEST, profile=profile)}

    @api.put(BASE + "/playlists/{playlist_id}/save")
    def save(playlist_id: UUID, body: Saved, uid=Depends(member), db=Depends(connection)):
        return library_shared.mark_saved(db, uid, playlist_id, body.saved)

    @api.post(BASE + "/versions")
    def resolve(body: Versions, uid=Depends(member), db=Depends(connection)):
        scope = ""
        if body.playlist_id:
            owner = library_shared.readable(db, uid, body.playlist_id).mine
            scope = """ AND EXISTS(SELECT FROM zrd_extensions.playlist_tracks pt
                                  WHERE pt.playlist_id=:playlist AND pt.track_id=t.id)"""
            if not owner:
                scope += " AND t.visible"
        return db.execute(published(db, f"""
            WITH available AS (
                SELECT t.id AS track_id,v.track_version_id,v.owner_id,v.title,v.genre,v.style,
                       v.version_no,v.bpm,v.key,t.visible,
                       v.preview_allowed,v.telegram_file_id IS NOT NULL AS stored
                {VISIBLE} AND v.track_version_id=ANY(CAST(:versions AS text[])) {scope}
            ) {MEDIA} ORDER BY array_position(CAST(:versions AS text[]),v.track_version_id::text)
        """), {"uid": uid, "versions": body.versions, "playlist": body.playlist_id}).mappings().all()

    @api.post(BASE + "/tracks")
    def tracks(body: Selection, uid=Depends(member), db=Depends(connection), user=Depends(participant)):
        if body.editorial:
            if user.role not in {"admin", "owner"}:
                raise HTTPException(403, "forbidden")
            if body.source != "catalog" or body.playlist_id is not None:
                raise HTTPException(422, "invalid_body")
        revision = None
        # Private work remains available to its author in personal playlists only.
        mine = not body.editorial
        if body.source == "playlist":
            if library_shared.enabled(db):
                revision, mine = library_shared.readable(db, uid, body.playlist_id)
            else:
                revision = collection(db, uid, body.playlist_id)
        join, order = ORDERS[body.source]
        if body.source != "playlist":
            stamp = "f.added_at" if body.source == "favorites" else "v.approved_at"
            order = {"recent": order, "oldest": stamp+" ASC,v.track_id",
                     "title": lower_ru("v.title")+",v.track_id",
                     "artist": lower_ru("coalesce(u.artist,a.name,'')")+",v.track_id",
                     "tempo": "v.bpm NULLS LAST,v.track_id"}[body.order]
        labels, joins = library_search.projection(db)
        condition, args = library_search.criteria(body)
        rows = db.execute(published(db, f"""
            WITH available AS ({LATEST}) {media(labels)} {join} {joins}
            WHERE {condition}
            ORDER BY {order} LIMIT :limit OFFSET :offset
        """), {**args, "uid":uid, "id":body.playlist_id, "mine":mine,
               "limit":PAGE+1, "offset":body.offset}).mappings().all()
        return {"items": rows[:PAGE], "revision": revision,
                "next": body.offset + PAGE if len(rows) > PAGE else None}

    @api.put(BASE + "/favorites/{track_id}")
    def favorite(track_id: UUID, body: Favorite, uid=Depends(member), db=Depends(connection)):
        if body.favorite:
            require_tracks(db, uid, [track_id])
            sql = """INSERT INTO zrd_extensions.track_favorites(user_id,track_id)
                     VALUES(:uid,:track) ON CONFLICT DO NOTHING"""
        else:
            sql = """DELETE FROM zrd_extensions.track_favorites WHERE user_id=:uid AND track_id=:track"""
        db.execute(text(sql), {"uid": uid, "track": track_id})
        return {"favorite": body.favorite}

    @api.post(BASE + "/playlists")
    def create(body: Create, uid=Depends(member), db=Depends(connection)):
        require_art(db, uid, body.cover, "cover")
        playlist_id = db.scalar(text("""
            INSERT INTO zrd_extensions.playlists(owner_id,name,cover)
            VALUES(:uid,:name,:cover) RETURNING id
        """), {"uid": uid, "name": body.name, "cover": body.cover})
        append_tracks(db, uid, playlist_id, body.tracks)
        library_shared.write(db, uid, playlist_id, body, 1)
        return {"id": playlist_id, "revision": 1}

    @api.put(BASE + "/playlists/{playlist_id}")
    def change(playlist_id: UUID, body: Annotated[Edit | Add | Remove | Swap | Move | Delete,
                                                Field(discriminator="action")],
               uid=Depends(member), db=Depends(connection)):
        revision = collection(db, uid, playlist_id, lock=True)
        if revision != body.expected_revision:
            raise HTTPException(409, "stale_revision")
        key = {"id": playlist_id, "uid": uid}
        changed = True
        if isinstance(body, Delete):
            db.execute(text("DELETE FROM zrd_extensions.playlists WHERE id=:id AND owner_id=:uid"), key)
            return {"deleted": True}
        if isinstance(body, Edit):
            require_art(db, uid, body.cover, "cover")
            db.execute(text("""
                UPDATE zrd_extensions.playlists SET name=:name,cover=:cover
                WHERE id=:id AND owner_id=:uid
            """), {**key, "name": body.name, "cover": body.cover})
        elif isinstance(body, Add):
            changed = append_tracks(db, uid, playlist_id, body.tracks)
        elif isinstance(body, Remove):
            changed = bool(db.scalar(text("""
                DELETE FROM zrd_extensions.playlist_tracks WHERE playlist_id=:id AND track_id=:track
                RETURNING true
            """), {**key, "track": body.track}))
        elif isinstance(body, Move):
            positions = dict(db.execute(text("""
                SELECT track_id,position FROM zrd_extensions.playlist_tracks
                WHERE playlist_id=:id AND track_id IN (:a,:b)
            """), {**key, "a": body.track, "b": body.other}).all())
            if len(positions) != 2:
                raise HTTPException(409, "stale_revision")
            before, after = positions[body.track], positions[body.other]
            # Positions may have gaps after removals. The unique constraint is deferred.
            db.execute(text("""
                UPDATE zrd_extensions.playlist_tracks SET position=CASE
                    WHEN track_id=:track THEN :target ELSE position+:delta END
                WHERE playlist_id=:id AND position BETWEEN :low AND :high
            """), {**key, "track": body.track, "target": after, "delta": -1 if before < after else 1,
                   "low": min(before, after), "high": max(before, after)})
        elif isinstance(body, Swap):
            result = db.execute(text("""
                UPDATE zrd_extensions.playlist_tracks t SET position=p.position
                FROM zrd_extensions.playlist_tracks p
                WHERE t.playlist_id=:id AND p.playlist_id=t.playlist_id
                  AND ((t.track_id=:a AND p.track_id=:b) OR (t.track_id=:b AND p.track_id=:a))
            """), {**key, "a": body.track, "b": body.other})
            if result.rowcount != 2:
                raise HTTPException(409, "stale_revision")
        if changed:
            revision = db.scalar(text("""
                UPDATE zrd_extensions.playlists SET revision=revision+1
                WHERE id=:id AND owner_id=:uid RETURNING revision
            """), key)
            library_shared.write(db, uid, playlist_id, body, revision)
        return {"revision": revision, "changed": changed}
