"""Private previews and offline queue for the agreed Telegram forum."""

import json
import os
import re
from hashlib import sha256
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator
from sqlalchemy import text

from services.bot.card import Card
from services.bot.ids import parse_message_link
from services.bot.menu import GROUP
from services.radio.probe import Airing
from services.worker.rules import track_score

from .votes import rating_source
from .publication_read import published
from .access import allowed
from .music import public_label
from .settings import current
from .studio import audit

Kind = Literal["airing", "chart", "release", "community_release", "event", "experience", "collaboration"]
KEY = r"^(?:airing:[a-z0-9_-]{1,63}|chart|release|event|experience|collaboration)$"
HEX = r"^[a-f0-9]{64}$"
LOCK = 740058
HEADINGS = {
    "release": "Релиз", "community_release": "Релиз", "event": "Мероприятие",
    "experience": "Обмен опытом", "collaboration": "Коллаборация",
}


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Binding(Fields):
    key: str = Field(pattern=KEY)
    thread_id: int | None = Field(default=None, strict=True, gt=0, le=2**31 - 1)
    message_link: str | None = Field(default=None, max_length=160)

    def topic(self):
        if self.thread_id is not None and self.message_link is None:
            return self.thread_id
        if self.message_link is None or self.thread_id is not None:
            raise HTTPException(422, "forum_topic_required")
        try:
            chat, thread = parse_message_link(self.message_link)
        except ValueError:
            raise HTTPException(422, "forum_topic_invalid") from None
        if chat != GROUP or type(thread) is not int or not 1 <= thread <= 2**31 - 1:
            raise HTTPException(422, "forum_topic_invalid")
        return thread


class Settings(Fields):
    revision: int = Field(strict=True, ge=0, lt=2**63 - 1)
    queue_enabled: StrictBool
    bindings: list[Binding] = Field(max_length=60)


class Source(Fields):
    kind: Kind
    source: UUID | None = None

    @model_validator(mode="after")
    def unambiguous_source(self):
        if (self.kind == "chart") != (self.source is None):
            raise ValueError("invalid publication source")
        return self


class Queue(Source):
    digest: str = Field(pattern=HEX)


# The source must still be eligible at queue time. No user-authored links, media IDs or body text
# are copied across the Mini App and Telegram boundary.
AIRINGS = """
    SELECT p.playback_session_id AS id,p.track_version_id,p.sequence,p.created_at,p.station_id,
           v.title,u.artist,v.genre,v.style
    FROM playback_sessions p JOIN track_versions v USING(track_version_id)
    JOIN tracks t ON t.id=v.track_id JOIN live_uploads u USING(track_version_id)
    WHERE (CAST(:source AS uuid) IS NULL OR p.playback_session_id=:source)
      AND p.created_at<=clock_timestamp() AND v.approved_at IS NOT NULL
      AND v.withdrawn_at IS NULL AND v.broadcast_allowed AND t.visible
      AND u.status='approved' AND u.rights_music AND u.rights_radio
    ORDER BY p.created_at DESC,p.playback_session_id LIMIT 50
"""
RELEASES = """
    SELECT r.id,r.title,r.release_date,r.kind,a.name AS artist
    FROM releases r JOIN artist_profiles a ON a.user_id=r.owner_id
    WHERE r.visible AND r.release_date<=(now() AT TIME ZONE 'Europe/Moscow')::date
      AND (CAST(:source AS uuid) IS NULL OR r.id=:source)
    ORDER BY r.release_date DESC,r.id LIMIT 50
"""
COMMUNITY = """
    SELECT p.id,p.title
    FROM zrd_extensions.community_posts p
    WHERE p.kind=:kind AND p.visibility='members' AND p.state='open'
      AND (CAST(:source AS uuid) IS NULL OR p.id=:source)
    ORDER BY p.created_at DESC,p.id LIMIT 50
"""


def _settings(db):
    if not db.scalar(text("SELECT to_regclass('zrd_extensions.forum_settings') IS NOT NULL")):
        raise HTTPException(503, "forum_unavailable")
    return db.execute(text("""
        SELECT revision,queue_enabled,bindings FROM zrd_extensions.forum_settings
        ORDER BY revision DESC LIMIT 1
    """)).one()


def _safe_label(value):
    cleaned = " ".join(value.split())
    try:
        public_label(cleaned)
    except ValueError:
        raise HTTPException(422, "forum_source_metadata") from None
    if not cleaned or len(cleaned) > 256 or re.search(
        r"(?i)://|\bt\.me/|\btg:|(?:bot)?[0-9]{5,}:[\w-]{24,}|"
        r"(?:token|initdata|signature|api_key)\s*=", cleaned
    ):
        raise HTTPException(422, "forum_source_metadata")
    return cleaned


def _source_rows(db, kind, source=None):
    query = {"airing": AIRINGS, "release": RELEASES}.get(kind, COMMUNITY)
    community_kind = "release" if kind == "community_release" else kind
    return db.execute(published(db, query), {"source": source, "kind": community_kind})


def _chart(db):
    edition = db.scalar(text("SELECT (clock_timestamp() AT TIME ZONE 'Europe/Moscow')::date"))
    rows = db.execute(published(db, f"""
        SELECT v.track_version_id,v.title,u.artist,
               count(*) FILTER(WHERE e.value=1) AS likes,
               count(*) FILTER(WHERE e.value=-1) AS dislikes
        FROM {rating_source(db)} e JOIN track_versions v USING(track_version_id)
        JOIN tracks t ON t.id=v.track_id JOIN live_uploads u USING(track_version_id)
        WHERE e.active AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
            AND t.visible AND u.status='approved' AND u.rights_music
        GROUP BY v.track_version_id,v.title,u.artist
    """))
    settings = current(db).settings
    ranked = []
    for row in rows:
        rank = track_score(settings, likes=row.likes, dislikes=row.dislikes)
        if rank.in_chart:
            ranked.append((rank, row))
    ranked.sort(key=lambda result: (-result[0].chart_score, -result[0].count, result[1].track_version_id))
    if not ranked:
        raise HTTPException(404, "forum_no_chart")
    lines = [f"Чарт RADIO ZRD · {edition:%d.%m.%Y}"]
    for index, (rank, row) in enumerate(ranked[:10], 1):
        lines.append(f"{index}. {_safe_label(row.artist)} — {_safe_label(row.title)} · {rank.count} оценок")
    return edition.isoformat(), {"text": "\n".join(lines)}


def _airing(db, row, username):
    if not re.fullmatch(r"[a-z0-9_-]{1,63}", row.station_id):
        raise HTTPException(422, "forum_source_metadata")
    votes = db.execute(text(f"""
        SELECT count(*) FILTER(WHERE value=1) AS likes,count(*) FILTER(WHERE value=-1) AS dislikes
        FROM {rating_source(db)} e WHERE track_version_id=:version AND active
    """), {"version": row.track_version_id}).one()
    event = Airing(row.sequence, row.track_version_id, 0, 0., row.created_at, row.id.hex)
    card = Card(event.airing_id, event.version_id, event.sequence, _safe_label(row.title),
                _safe_label(row.artist), _safe_label(row.genre), _safe_label(row.style),
                None, False, None, None, votes.likes, votes.dislikes)
    return card.preview(event, username)


def _render(db, request, settings):
    username = os.environ.get("TELEGRAM_BOT_USERNAME", "radio_zrd_example_bot").removeprefix("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
        raise HTTPException(503, "forum_unavailable")
    kind, key = request.kind, request.kind
    if kind == "chart":
        source_key, card = _chart(db)
    else:
        row = _source_rows(db, kind, request.source).first()
        if not row:
            raise HTTPException(404, "not_found")
        source_key = str(row.id)
        if kind == "airing":
            card = _airing(db, row, username)
            key = "airing:" + row.station_id
        elif kind == "release":
            card = {"text": f"Релиз · {_safe_label(row.artist)} — {_safe_label(row.title)}"}
        else:
            card = {"text": f"{HEADINGS[kind]} · {_safe_label(row.title)}"}
            key = "release" if kind == "community_release" else kind
    card.setdefault("launch_url", f"https://t.me/{username}?startapp")
    card.setdefault("has_artwork", False)
    payload = {"kind": kind, "source_key": source_key, "revision": settings.revision,
               "forum_id": GROUP, "thread_id": settings.bindings.get(key), "binding": key,
               **card}
    payload["digest"] = sha256(json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()).hexdigest()
    return payload


FORMAT = "id,kind,source_key,revision,forum_id,thread_id,digest,card,state,queued_at,cancelled_at"


def _queued(db, preview):
    params = {"kind": preview["kind"], "source": preview["source_key"]}
    return db.execute(text(f"""
        SELECT {FORMAT} FROM zrd_extensions.forum_queue
        WHERE kind=:kind AND source_key=:source
    """), params).mappings().first()


def attach(api, connection, session):
    def staff(user=Depends(session)):
        if not allowed(user.role, "bindings"):
            raise HTTPException(403, "forbidden")
        return user

    @api.get("/forum")
    def status(user=Depends(staff), db=Depends(connection)):
        config = _settings(db)
        queue = db.execute(text(f"""
            SELECT {FORMAT} FROM zrd_extensions.forum_queue ORDER BY queued_at DESC,id LIMIT 50
        """)).mappings().all()
        return {**config._mapping, "forum_id": GROUP, "queue": queue,
                "delivery": "disabled", "topic_verification": "unconfirmed"}

    @api.put("/forum/settings")
    def change(body: Settings, request: Request, user=Depends(staff), db=Depends(connection)):
        if user.role != "owner":
            raise HTTPException(403, "forbidden")
        bindings = {binding.key: binding.topic() for binding in body.bindings}
        if len(bindings) != len(body.bindings):
            raise HTTPException(422, "forum_duplicate_binding")
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK})
        config = _settings(db)
        if config.revision != body.revision:
            raise HTTPException(409, "stale_revision")
        if config.queue_enabled == body.queue_enabled and config.bindings == bindings:
            return status(user, db)
        revision = db.execute(text("""
            INSERT INTO zrd_extensions.forum_settings(revision,queue_enabled,bindings,actor_id)
            VALUES(:rev,:enabled,CAST(:bindings AS jsonb),:uid) RETURNING id,revision
        """), {"rev": config.revision+1, "enabled": body.queue_enabled,
               "bindings": json.dumps(bindings), "uid": user.id}).one()
        audit(db, request, user, "forum.settings", revision.id, {
            "revision": [config.revision, revision.revision],
            "bindings": [config.bindings, bindings], "queue_enabled": [config.queue_enabled, body.queue_enabled]
        })
        return status(user, db)

    @api.get("/forum/sources")
    def sources(kind: Kind, user=Depends(staff), db=Depends(connection)):
        _settings(db)
        if kind == "chart":
            return {"items": []}
        items = []
        for row in _source_rows(db, kind):
            item = {"id": row.id, "title": row.title}
            if kind == "airing":
                item.update(artist=row.artist, station=row.station_id, sequence=row.sequence,
                            started_at=row.created_at)
            items.append(item)
        return {"items": items}

    @api.post("/forum/preview")
    def preview(body: Source, user=Depends(staff), db=Depends(connection)):
        return _render(db, body, _settings(db))

    @api.post("/forum/queue")
    def enqueue(body: Queue, request: Request, user=Depends(staff), db=Depends(connection)):
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK})
        config = _settings(db)
        replay = db.execute(text(f"""
            SELECT {FORMAT} FROM zrd_extensions.forum_queue WHERE digest=:digest AND kind=:kind
        """), {"digest": body.digest, "kind": body.kind}).mappings().first()
        if replay and (body.source is None or replay.source_key == str(body.source)):
            return replay
        # A replay returns the exact existing item, even if the source or binding has since changed.
        source_key = str(body.source) if body.source is not None else db.scalar(text("""
            SELECT (clock_timestamp() AT TIME ZONE 'Europe/Moscow')::date::text
        """))
        existing = _queued(db, {"kind": body.kind, "source_key": source_key})
        if existing:
            raise HTTPException(409, "forum_already_queued")
        if not config.queue_enabled:
            raise HTTPException(409, "forum_queue_disabled")
        result = _render(db, body, config)
        if result["digest"] != body.digest or result["source_key"] != source_key:
            raise HTTPException(409, "forum_preview_stale")
        if result["thread_id"] is None:
            raise HTTPException(409, "forum_topic_required")
        row = db.execute(text(f"""
            INSERT INTO zrd_extensions.forum_queue(kind,source_key,revision,forum_id,thread_id,digest,card,queued_by)
            VALUES(:kind,:source_key,:revision,:forum_id,:thread_id,:digest,CAST(:card AS jsonb),:uid)
            RETURNING {FORMAT}
        """), {**result, "uid": user.id, "card": json.dumps(result)}).mappings().one()
        audit(db, request, user, "forum.queue", row.id, {"kind": body.kind, "revision": config.revision})
        return row

    @api.delete("/forum/queue/{item_id}")
    def cancel(item_id: UUID, request: Request, user=Depends(staff), db=Depends(connection)):
        _settings(db)
        row = db.execute(text(f"""
            SELECT {FORMAT} FROM zrd_extensions.forum_queue WHERE id=:id FOR UPDATE
        """), {"id": item_id}).mappings().first()
        if not row:
            raise HTTPException(404, "not_found")
        if row.state != "cancelled":
            db.execute(text("""
                UPDATE zrd_extensions.forum_queue
                SET state='cancelled',cancelled_by=:uid,cancelled_at=clock_timestamp() WHERE id=:id
            """), {"uid": user.id, "id": item_id})
            audit(db, request, user, "forum.cancel", item_id, {"state": ["queued", "cancelled"]})
        return {"status": "cancelled"}
