"""Per-listener music queues. The live station and its playback IDs are never modified."""
from collections import Counter
import json
import re
from threading import Lock
import time
from typing import Annotated, Literal
from uuid import uuid4

import anyio
from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import Field, StrictBool, model_validator
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from services.bot.storage import MediaRef, StorageError
from services.worker.audio import AudioError
from .publication_read import published
from . import ai_labels, preview, station_catalog, stream_lease
from .settings import current
from .studio import Fields, KEYS, Labels, Tempo, Word, active, vocabulary


Station = Literal["main","release","ai"]


class Filters(Fields):
    station: Station | None = None
    genres: Labels = []
    subgenres: Labels = []
    keywords: Labels = []
    artists: Labels = []
    instrumental: StrictBool | None = None
    year: Annotated[int, Field(strict=True, ge=1000, le=9999)] | None = None
    ai: StrictBool = False
    q: str = Field(default="", max_length=160)
    genre: str = Field(default="", max_length=80)
    styles: Labels = []
    artist: str = Field(default="", max_length=160)
    city: str = Field(default="", max_length=128)
    minimum: Tempo | None = None
    maximum: Tempo | None = None
    key: Word | None = None

    @model_validator(mode="after")
    def bounds(self):
        if self.ai and self.station not in (None,"ai"):
            raise ValueError("station")
        if self.key and self.key not in KEYS:
            raise ValueError("key")
        if self.minimum and self.maximum and self.minimum > self.maximum:
            raise ValueError("tempo")
        return self


class Refresh(Fields):
    versions: list[Word] = Field(max_length=100)


class Search(Fields):
    filters: Filters
    collection: Literal[True] | None = None
    save: Word | None = None
    remove: Word | None = None
    offset: int = Field(default=0, ge=0, le=2_000_000)


# The order matches the station: do not fall back to an earlier, eligible version
# if the latest approved version was withdrawn or barred from broadcast.
CATALOG_QUERY = """
WITH latest AS (
    SELECT DISTINCT ON (track_id) * FROM track_versions WHERE approved_at IS NOT NULL {track}
    ORDER BY track_id,version_no DESC
), available AS (
    SELECT v.track_version_id AS id,v.track_id,v.owner_id AS artist_id,v.title,u.artist,
       v.genre,v.style,v.bpm,v.key,v.version_no,u.duration_seconds,
       (v.preview_allowed AND v.track_version_id ~ '^[a-zA-Z0-9-]{{1,128}}$') AS playable,
       COALESCE(d.details->>'city',
                CASE WHEN a.info->'public_city'='true'::jsonb THEN c.canonical_name END) AS city,
       coalesce(d.cover::text, CASE WHEN d.details->>'cover'='standard' THEN 'standard' END) AS cover,
       d.details AS details,
       v.bot_id,v.chat_id,v.telegram_message_id,v.telegram_file_id,
       v.telegram_file_unique_id,v.size_bytes,v.sha256
    FROM latest v JOIN tracks t ON t.id=v.track_id AND t.owner_id=v.owner_id
    JOIN live_uploads u ON u.track_version_id=v.track_version_id
         AND u.track_id=t.id AND u.owner_id=t.owner_id
    LEFT JOIN zrd_extensions.upload_details d ON d.upload_id=u.upload_id
    LEFT JOIN zrd_extensions.artist_details a ON a.user_id=v.owner_id
    JOIN users author ON author.id=v.owner_id
    LEFT JOIN cities c ON c.id=author.city_id
    WHERE u.status='approved' AND v.withdrawn_at IS NULL AND v.broadcast_allowed
      AND t.visible AND u.rights_music AND u.rights_radio
      AND v.bot_id=:bot AND v.chat_id=:chat AND v.telegram_message_id>0
      AND v.size_bytes BETWEEN 1 AND :max_bytes AND v.sha256 IS NOT NULL
      AND u.duration_seconds>0 AND u.duration_seconds<=:duration
      AND length(v.telegram_file_id)<=1024 AND v.telegram_file_id ~ '^[a-zA-Z0-9_-]+$'
      AND length(v.telegram_file_unique_id)<=1024 AND v.telegram_file_unique_id ~ '^[a-zA-Z0-9_-]+$'
)
"""
CATALOG = CATALOG_QUERY.format(track="")
ONE_TRACK = CATALOG_QUERY.format(
    track="AND track_id=(SELECT track_id FROM track_versions WHERE track_version_id=:id)"
)
FIELDS = "id,track_id,artist_id,title,artist,genre,style,bpm,key,version_no,city,cover,duration_seconds,playable"
PAGE = 32
MEMBERSHIP_SECONDS = 12
ACCESS_SECONDS = 4
BLOCK_BYTES = 40_000


def parameters(db, token):
    from .uploads import _storage

    limits = current(db).settings["uploads"]
    chat_id, _ = _storage()
    try:
        return dict(bot=int(token.split(":", 1)[0]), chat=chat_id,
                    max_bytes=min(20_000_000, limits.get("max_storage_bytes", 20_000_000)),
                    duration=min(480, limits["max_duration_seconds"]))
    except ValueError:
        raise HTTPException(503, "media_unavailable") from None


def matches(db, token, filters, offset):
    params = parameters(db, token)
    criteria = ["true"]
    for field in ("artist", "city"):
        value = getattr(filters, field)
        if value:
            criteria.append(f"strpos(lower({field}),lower(:{field}))>0")
            params[field] = value
    if filters.key:
        criteria.append("key=:key")
        params["key"] = filters.key
    for name, value, op in (("low", filters.minimum, ">="), ("high", filters.maximum, "<=")):
        if value:
            criteria.append(f"bpm{op}:{name}")
            params[name] = value
    if filters.instrumental is not None:
        criteria.append("details->'instrumental'=to_jsonb(CAST(:instrumental AS boolean))")
        params["instrumental"] = filters.instrumental
    if filters.year is not None:
        criteria.append("left(details->>'release_date',4)=:year")
        params["year"] = str(filters.year)
    for field, choices in (("subgenres",filters.subgenres),("tags",filters.keywords)):
        if choices:
            params[field] = choices
            criteria.append(f"""EXISTS (
                SELECT FROM unnest(CAST(:{field} AS text[])) AS choices(choice)
                JOIN jsonb_array_elements_text(details->'{field}') AS entries(label)
                  ON lower(choice)=lower(label))""")
    if filters.artists:
        criteria.append("""EXISTS (SELECT FROM unnest(CAST(:artists AS text[])) AS choices(choice)
                                  WHERE lower(artist)=lower(choice))""")
        params["artists"] = filters.artists
    for field, choices in (("genre", [*filters.genres,*([filters.genre] if filters.genre else [])]),
                           ("style", filters.styles)):
        if choices:
            params[field] = choices
            criteria.append(f"""EXISTS (
                SELECT FROM unnest(CAST(:{field} AS text[])) AS choices(choice)
                WHERE lower({field})=lower(choice) OR EXISTS (
                    SELECT FROM jsonb_array_elements_text(details->'{field}s') AS tags(tag)
                    WHERE lower(tag)=lower(choice)))""")
    query = filters.q
    tempo = re.fullmatch(r"(\d{1,3})(?:\s*[-–—]\s*(\d{1,3}))?\s*bpm", query, re.I)
    if tempo:
        criteria.append("bpm BETWEEN :start AND :end")
        params.update(start=int(tempo[1]), end=int(tempo[2] or tempo[1]))
        query = ""
    city = re.fullmatch(r"музыка\s+из\s+(.+)", query, re.I)
    if city:
        params["where_city"] = city[1]
        params["nominative"] = re.sub(r"[аыи]$", "", city[1], flags=re.I)
        criteria.append("lower(city) IN (lower(:where_city),lower(:nominative))")
        query = ""
    terms = query.split()
    if terms:
        params["terms"] = terms
        criteria.append("""NOT EXISTS(SELECT FROM unnest(CAST(:terms AS text[])) AS words(term)
            WHERE strpos(lower(concat_ws(' ',title,artist,genre,style,city,
                details->>'description',details->>'tags',details->>'genres',details->>'styles')),
                lower(term))=0)""")
    # Keep the total even when the requested page is empty after moderation changes.
    sql = station_catalog.route(db,CATALOG,"ai" if filters.ai else filters.station)
    sql += f", matching AS (SELECT {FIELDS} FROM available WHERE "
    sql += " AND ".join(criteria) + """)
        SELECT page.*, total.count FROM (SELECT count(*) FROM matching) total
        LEFT JOIN (SELECT * FROM matching ORDER BY lower(artist),lower(title),id
                   LIMIT :limit OFFSET :offset) page ON true
        ORDER BY lower(page.artist),lower(page.title),page.id
    """
    rows = db.execute(published(db, sql), {**params, "limit": PAGE, "offset": offset}).mappings().all()
    page = [{k: v for k, v in row.items() if k != "count"} for row in rows if row.id is not None]
    return {"total": rows[0].count, "items": ai_labels.decorate(db,page,"id")}


def receipt(db, token, version, station=None):
    sql = station_catalog.route(db,ONE_TRACK,station) if station else ai_labels.route(db,ONE_TRACK,"manual")
    row = db.execute(published(db, sql + """
        SELECT bot_id,chat_id,telegram_message_id,telegram_file_id,telegram_file_unique_id,
               size_bytes,sha256 FROM available WHERE id=:id
    """), {**parameters(db, token), "id": version}).first()
    if not row:
        raise HTTPException(404, "off_air")
    return MediaRef(*row)


def byte_range(value: str | None, size: int) -> tuple[int, int]:
    if value is None:
        return 0, size - 1
    match = re.fullmatch(r"bytes=(\d{0,9})-(\d{0,9})", value, re.ASCII)
    if match:
        first, last = match.groups()
        if first:
            start = int(first)
            end = min(size - 1, int(last)) if last else size - 1
            if start <= end:
                return start, end
        elif last and int(last):
            return max(0, size - int(last)), size - 1
    raise ValueError("unsatisfiable range")


class PersonalStream(StreamingResponse):
    def __init__(self, chunks, *, release, **options):
        super().__init__(chunks, **options)
        self.release = release

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Also release if the client drops before iteration or before the final chunk.
            self.release()


def attach(api, connection, listener, token, checked_listener, engine):
    pool = preview.PreviewPool()
    seats = Counter()
    seat_lock = Lock()

    def take_seat(uid):
        with seat_lock:
            if seats[uid] >= 2 or seats.total() >= 8:
                raise HTTPException(503, "slow_down")
            seats[uid] += 1

    def release_seat(uid):
        with seat_lock:
            seats[uid] -= 1
            if not seats[uid]:
                del seats[uid]

    def check(db):
        if not active(db):
            raise HTTPException(503, "studio_unavailable")

    @api.get("/radio/preferences")
    def preferences(user=Depends(listener), db=Depends(connection)):
        check(db)
        pref = db.execute(text("""
            SELECT filters,recent,favorites FROM zrd_extensions.preferences WHERE user_id=:uid
        """), {"uid": user.id}).mappings().first()
        history = db.execute(published(db, ai_labels.route(db,CATALOG,"manual") + """
            SELECT id,track_id,title,artist,cover,duration_seconds,heard_at FROM zrd_extensions.listens l
            JOIN available ON available.id=l.version_id WHERE l.user_id=:uid
            ORDER BY heard_at DESC LIMIT 20
        """), {**parameters(db, token), "uid": user.id}).mappings().all()
        mode = stream_lease.metadata(db, user, current(db).settings)
        extra = db.execute(published(db,ai_labels.route(db,CATALOG,"manual")+"""
            SELECT kind,label FROM (
                SELECT DISTINCT 'artists' AS kind,artist AS label FROM available
                UNION SELECT 'subgenres',jsonb_array_elements_text(details->'subgenres') FROM available
                UNION SELECT 'keywords',jsonb_array_elements_text(details->'tags') FROM available
                UNION SELECT 'genres',jsonb_array_elements_text(details->'genres') FROM available
                UNION SELECT 'styles',jsonb_array_elements_text(details->'styles') FROM available
            ) f WHERE length(label) BETWEEN 1 AND 80 ORDER BY kind,lower(label) LIMIT 3000
        """),parameters(db,token))
        catalogue = vocabulary(db)
        for kind,label in extra:
            choices = catalogue.setdefault(kind,[])
            if label not in choices:
                choices.append(label)
        return {**catalogue, "keys": KEYS, "history": ai_labels.decorate(db,history,"id"), **mode,
                **(pref or {"filters": {}, "recent": [], "favorites": {}})}

    @api.post("/radio/selection/cards")
    def cards(body: Refresh, user=Depends(listener), db=Depends(connection)):
        check(db)
        rows = db.execute(published(db, ai_labels.route(db,CATALOG,"manual") + f"""
            SELECT {FIELDS} FROM available WHERE id=ANY(:ids)
        """), {**parameters(db,token),"ids":body.versions}).mappings()
        return {"items":ai_labels.decorate(db,rows,"id")}

    @api.post("/radio/selection")
    def selection(body: Search, user=Depends(listener), db=Depends(connection)):
        check(db)
        results = matches(db, token, body.filters, body.offset)
        if body.offset or body.collection:
            return results
        db.execute(text("""
            INSERT INTO zrd_extensions.preferences(user_id) VALUES(:uid)
            ON CONFLICT DO NOTHING
        """), {"uid": user.id})
        row = db.execute(text("""
            SELECT favorites,recent FROM zrd_extensions.preferences WHERE user_id=:uid FOR UPDATE
        """), {"uid": user.id}).one()
        filters = body.filters.model_dump()
        for key in ("genres","subgenres","keywords","artists","instrumental","year","station"):
            if filters[key] is None or filters[key]==[]:
                filters.pop(key)
        if not filters["ai"]:
            filters.pop("ai")
        saved = row.favorites
        if body.remove:
            saved.pop(body.remove, None)
        if body.save:
            saved[body.save] = filters
            if len(saved) > 64:
                raise HTTPException(422, "invalid_body")
        recent = row.recent
        if any(filters.values()):
            recent = [filters] + [f for f in recent if f != filters][:9]
        db.execute(text("""
            UPDATE zrd_extensions.preferences SET filters=CAST(:f AS jsonb),
                   favorites=CAST(:saved AS jsonb), recent=CAST(:recent AS jsonb)
            WHERE user_id=:uid
        """), {"uid": user.id, "f": json.dumps(filters), "saved": json.dumps(saved),
               "recent": json.dumps(recent)})
        return {**results, "favorites": saved, "recent": recent}

    @api.get("/radio/personal/{version}")
    @api.get("/radio/personal/{station}/{version}")
    def personal(version: str, request: Request, station: Station | None = None):
        # Same HttpOnly radio credential and Telegram check as the shared mount.
        requested = stream_lease.parse(request, personal=True)
        if not re.fullmatch("[a-zA-Z0-9_-]{1,128}", version):
            raise HTTPException(400, "invalid_body")
        uid = checked_listener(request, True)
        checked_at = time.monotonic()

        def eligible():
            with engine.connect() as db:
                check(db)
                return receipt(db, token, version, station)

        ref = eligible()
        headers = {"Cache-Control": "private, no-store", "X-Accel-Buffering": "no",
                   "Accept-Ranges": "bytes", "Content-Disposition": "inline"}
        partial = request.headers.get("range")
        try:
            start, end = byte_range(partial, ref.size)
        except ValueError:
            return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{ref.size}"})
        if partial is not None:
            headers["Content-Range"] = f"bytes {start}-{end}/{ref.size}"
        headers["Content-Length"] = str(end - start + 1)
        intent = stream_lease.reserve(engine, request, uid, "personal:" + version, requested)
        take_seat(uid)
        try:
            data = pool.load(ref, token, ref.chat_id)
            # A slow Telegram download can outlive the pre-download membership check.
            refresh = time.monotonic() - checked_at >= MEMBERSHIP_SECONDS
            if (len(data) != ref.size or eligible() != ref
                    or checked_listener(request, refresh) != uid):
                raise HTTPException(403, "forbidden")
            if refresh:
                checked_at = time.monotonic()
            if intent and anyio.from_thread.run(request.is_disconnected):
                raise HTTPException(409, "stream_replaced")
            lease = stream_lease.activate(engine, intent) if intent else None
        except (AudioError, StorageError, OSError):
            release_seat(uid)
            raise HTTPException(503, "media_unavailable") from None
        except BaseException:
            release_seat(uid)
            raise

        def guard(refresh):
            return checked_listener(request, refresh) == uid and eligible() == ref

        def record():
            try:
                with engine.begin() as db:
                    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 1))"),
                               {"key": f"personal:{uid}:{version}"})
                    db.execute(text("""
                        INSERT INTO zrd_extensions.listens(event_id,user_id,version_id)
                        SELECT :event,u.id,:version FROM users u WHERE u.telegram_id=:uid
                        AND NOT EXISTS(SELECT FROM zrd_extensions.listens l
                            WHERE l.user_id=u.id AND l.version_id=:version
                              AND l.heard_at>clock_timestamp()-interval '30 seconds')
                    """), {"event": uuid4(), "uid": uid, "version": version})
            except SQLAlchemyError:
                # Playback does not depend on history recording.
                return

        async def chunks():
            try:
                if lease and lease.wait:
                    await anyio.sleep(lease.wait)
                began = time.monotonic()
                verify, refresh_at = began + ACCESS_SECONDS, checked_at + MEMBERSHIP_SECONDS
                verify_lease = 0.0
                for pos in range(start, end + 1, BLOCK_BYTES):
                    # Bound pre-buffering to ~3 seconds of CBR. Never hand out a Telegram URL.
                    await anyio.sleep(max(0, began + (pos - start) / BLOCK_BYTES - 2 - time.monotonic()))
                    now = time.monotonic()
                    if now >= verify or now >= refresh_at:
                        if not await anyio.to_thread.run_sync(guard, now >= refresh_at):
                            return
                        verify = time.monotonic() + ACCESS_SECONDS
                        if now >= refresh_at:
                            refresh_at = time.monotonic() + MEMBERSHIP_SECONDS
                    if stream_lease.enforced(request) and now >= verify_lease:
                        if not await anyio.to_thread.run_sync(stream_lease.owns, engine, lease):
                            return
                        verify_lease = time.monotonic() + stream_lease.CHECK_SECONDS
                    yield data[pos:min(pos + BLOCK_BYTES, end + 1)]
                    if pos == start and end - start + 1 >= BLOCK_BYTES:
                        await anyio.to_thread.run_sync(record)
            except HTTPException:
                return

        return PersonalStream(chunks(), release=lambda: release_seat(uid), media_type="audio/mpeg",
                              headers=headers, status_code=206 if partial is not None else 200)
