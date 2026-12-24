"""Private staff and author messages for the existing track review."""

from fastapi import HTTPException
from sqlalchemy import text


def active(db):
    return bool(db.scalar(text(
        "SELECT to_regclass('zrd_extensions.moderation_messages') IS NOT NULL"
    )))


def valid_message(message):
    if not message or len(message.strip()) < 3 or any(
        not (char.isprintable() or char == "\n") for char in message
    ):
        raise HTTPException(422, "moderation_message_required")


def history(db, upload_ids):
    if not upload_ids:
        return {}
    rows = db.execute(text("""
        SELECT upload_id,id,kind,message,reply_to,created_at
        FROM (
            SELECT upload_id,id,kind,message,reply_to,created_at,sequence,
                   row_number() OVER (PARTITION BY upload_id ORDER BY sequence DESC) AS position
            FROM zrd_extensions.moderation_messages
            WHERE upload_id=ANY(:ids)
        ) recent WHERE position<=20
        ORDER BY sequence DESC
    """), {"ids": upload_ids}).mappings()
    result = {}
    for row in rows:
        message = dict(row)
        result.setdefault(message.pop("upload_id"), []).append(message)
    return result


def latest(db, upload_id):
    return db.execute(text("""
        SELECT id,kind FROM zrd_extensions.moderation_messages
        WHERE upload_id=:upload ORDER BY sequence DESC LIMIT 1
    """), {"upload": upload_id}).first()


def replay(db, actor, upload, identifier, kind, message, reply_to=None):
    if identifier is None:
        return False
    existing = db.execute(text("""
        SELECT actor_id,upload_id,kind,message,reply_to
        FROM zrd_extensions.moderation_messages WHERE id=:id
    """), {"id": identifier}).first()
    if not existing:
        return False
    if tuple(existing) != (actor, upload, kind, message, reply_to):
        raise HTTPException(409, "request_conflict")
    return True


def add(db, actor, upload, identifier, kind, message, reply_to=None):
    valid_message(message)
    if identifier is None:
        raise HTTPException(422, "invalid_body")
    inserted = db.scalar(text("""
        INSERT INTO zrd_extensions.moderation_messages(id,actor_id,upload_id,kind,message,reply_to)
        VALUES (:id,:actor,:upload,:kind,:message,:reply_to)
        ON CONFLICT(id) DO NOTHING RETURNING true
    """), {"id": identifier, "actor": actor, "upload": upload, "kind": kind,
           "message": message, "reply_to": reply_to})
    if not inserted:
        raise HTTPException(409, "request_conflict")
