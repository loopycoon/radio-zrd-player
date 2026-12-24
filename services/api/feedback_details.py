"""Structured reviews share the public comment identity or stay between sender and artist."""
import json
from hashlib import sha256
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import Field, StrictBool, model_validator
from sqlalchemy import text

from . import moments, studio
from .feedback import Identifier


LABELS = {
    "impression": "Общее впечатление", "liked": "Что понравилось",
    "improve": "Что можно улучшить", "vocals": "Вокал", "arrangement": "Аранжировка",
    "sound": "Звучание", "mix": "Сведение", "mastering": "Мастеринг",
    "comment": "Дополнительный комментарий",
}


class Sections(studio.Fields):
    impression: str = ""
    liked: str = ""
    improve: str = ""
    vocals: str = ""
    arrangement: str = ""
    sound: str = ""
    mix: str = ""
    mastering: str = ""
    comment: str = ""

    @model_validator(mode="after")
    def check(self):
        fields = self.values()
        if not fields or sum(map(len, fields.values())) > 1000:
            raise ValueError("review_length")
        return self

    def values(self):
        return {name: getattr(self, name) for name in LABELS if getattr(self, name)}


class Detail(studio.Fields):
    version: Identifier
    request_id: UUID
    confidential: StrictBool
    fields: Sections
    airing: UUID | None = None
    position_ms: int | None = Field(None, strict=True, ge=0, lt=480000)


def installed(db):
    return bool(db.scalar(text("SELECT to_regclass('zrd_extensions.feedback_details')")))


def _store(db, user, *, request, fingerprint, track, version, airing, ms, fields, public=None, parent=None):
    key = public or uuid4()
    db.execute(text("""
        INSERT INTO zrd_extensions.feedback_details
            (id,author,request_id,fingerprint,track_id,version,airing,position_ms,public_id,reply_to,fields)
        VALUES (:key,:uid,:request,:digest,:track,:version,:air,:ms,:moment,:parent,CAST(:fields AS jsonb))
    """), {"key": key, "uid": user.id, "request": request, "digest": fingerprint,
           "track": track, "version": version, "air": airing, "ms": ms, "moment": public,
           "parent": parent, "fields": json.dumps(fields, ensure_ascii=False)})
    return key


def _previous(db, user, request, fingerprint):
    # Called under moments._write's author and version locks. Never convert a private retry to public.
    prior = db.execute(text("""
        SELECT id,fingerprint FROM zrd_extensions.feedback_details WHERE author=:uid AND request_id=:rid
        UNION ALL SELECT id,fingerprint FROM zrd_extensions.moments WHERE author=:uid AND request_id=:rid
            AND NOT EXISTS (SELECT FROM zrd_extensions.feedback_details WHERE author=:uid AND request_id=:rid)
    """), {"uid": user.id, "rid": request}).first()
    if prior and prior.fingerprint != fingerprint:
        raise HTTPException(409, "idempotency_conflict")
    return prior.id if prior else None


def send(db, user, body):
    if not installed(db):
        raise HTTPException(503, "archive_unavailable")
    track = moments._write(db, user, body.version)
    if user.id == track.owner_id:
        raise HTTPException(403, "self_feedback")
    digest = sha256(("structured:" + body.model_dump_json()).encode()).digest()
    key = _previous(db, user, body.request_id, digest)
    if not key:
        if body.airing and not db.scalar(text("""
            SELECT true FROM playback_sessions WHERE playback_session_id=:air
                AND track_version_id=:version AND created_at<=clock_timestamp()
        """), {"air": body.airing, "version": body.version}):
            raise HTTPException(409, "wrong_airing")
        if body.position_ms is not None and (not track.duration or body.position_ms >= track.duration):
            raise HTTPException(422, "invalid_position")
        fields = body.fields.values()
        public = None
        if body.confidential:
            moments.comment_quota(db, user.id)
        else:
            # Keep one copy of the public text. Moderation, deletion, ratings and waveform markers
            # operate on the existing moment. Spans are valid only until the first edit.
            content, spans = "", {}
            for name, value in fields.items():
                content += ("\n" if content else "") + LABELS[name] + " — "
                spans[name] = [len(content), len(content)+len(value)]
                content += value
            message = moments.Message(request_id=body.request_id, track_id=track.track_id,
                                      playback_id=body.airing, position_ms=body.position_ms, body=content)
            public = moments.add_message(db, user, body.version, message)["id"]
            fields = spans
        key = _store(db, user, request=body.request_id, fingerprint=digest, track=track.track_id,
                     version=body.version, airing=body.airing, ms=body.position_ms, fields=fields, public=public)
    return {"id": key, "version": body.version, "request_id": body.request_id,
            "confidential": body.confidential, "airing": body.airing, "position_ms": body.position_ms}


def answer(db, user, source, body):
    digest = sha256(("private-reply:" + body.model_dump_json()).encode()).digest()
    if not _previous(db, user, body.request_id, digest):
        moments.comment_quota(db, user.id)
        _store(db, user, request=body.request_id, fingerprint=digest,
               track=source.track_id, version=body.version, airing=source.airing, ms=source.position_ms,
               fields={"comment": body.body}, parent=UUID(source.id))


def extract(row):
    fields = row["fields"]
    if row["confidential"] or not fields:
        return fields
    return {key: row["body"][start:end] for key, (start, end) in fields.items() if key in LABELS}


# Both sides are resolved from server-owned identities. No body, key or count is disclosed
# to a third party, even on a direct reply, cursor or explicit review lookup.
PRIVATE = """
    UNION ALL
    SELECT d.id::text,v.track_id,v.owner_id,v.version,v.version_no,d.author,d.created_at,
           coalesce(d.fields->>'impression',d.fields->>'liked',d.fields->>'improve',
               d.fields->>'vocals',d.fields->>'arrangement',d.fields->>'sound',
               d.fields->>'mix',d.fields->>'mastering',d.fields->>'comment'),
           d.airing,NULL::bytea,NULL::uuid,d.position_ms,d.reply_to::text,NULL::text,NULL::timestamptz,
           true,CASE WHEN d.reply_to IS NULL THEN d.fields END
    FROM versions v JOIN zrd_extensions.feedback_details d
        ON d.version=v.version AND d.track_id=v.track_id
    LEFT JOIN zrd_extensions.feedback_details parent ON d.reply_to=parent.id
        AND parent.version=d.version AND parent.track_id=d.track_id AND parent.public_id IS NULL
        AND parent.reply_to IS NULL
    WHERE d.public_id IS NULL AND (
        (d.reply_to IS NULL AND :uid IN (v.owner_id,d.author))
        OR (d.author=v.owner_id AND parent.id IS NOT NULL AND :uid IN (v.owner_id,parent.author))
    )
"""
