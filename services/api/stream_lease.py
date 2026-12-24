"""A shared PostgreSQL election for one logical playback per authenticated user."""

from dataclasses import dataclass
from hmac import compare_digest
import re
from uuid import UUID, uuid4

from fastapi import HTTPException, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from .auth import digest

CHECK_SECONDS = 0.75
DRAIN_SECONDS = 1.0
IDLE_SECONDS = 20
START_LIMIT = 30


@dataclass(frozen=True)
class Requested:
    id: UUID
    previous: UUID | None
    scope: str


@dataclass(frozen=True)
class Intent:
    id: UUID
    user: UUID
    ordinal: int
    source: str
    previous: UUID | None
    session_digest: str


@dataclass(frozen=True)
class Lease:
    intent: Intent
    wire: UUID | None
    wait: float


def enabled(settings):
    return settings["feature_flags"].get("single_stream", False) is True


def enforced(request):
    return getattr(request.state, "stream_lease_enabled", False)


def _scope(session_digest):
    # This public discriminator is not a cookie or authorization credential.
    return digest("zrd-playback-scope:" + session_digest)[:32]


def metadata(db, user, settings):
    if not enabled(settings):
        return {}
    key = db.scalar(text("SELECT radio_digest FROM sessions WHERE digest=:id"), {"id": user.digest})
    return {"single_stream": True, "lease_scope": _scope(key) if key else None}


def parse(request: Request, *, personal=False):
    params = request.query_params
    if not params:
        return None
    required = {"lease", "scope"}
    allowed = required | {"previous"} if personal else required
    if (set(params) - allowed or not required <= set(params)
            or any(len(params.getlist(k)) != 1 for k in params)
            or not re.fullmatch(r"[a-f0-9]{32}", params["scope"])):
        raise HTTPException(400, "invalid_body")
    try:
        lease = UUID(params["lease"])
        parent = UUID(params["previous"]) if "previous" in params else None
    except ValueError:
        raise HTTPException(400, "invalid_body") from None
    if (lease.version != 4 or str(lease) != params["lease"] or parent == lease
            or (parent and (parent.version != 4 or str(parent) != params["previous"]))):
        raise HTTPException(400, "invalid_body")
    return Requested(lease, parent, params["scope"])


def _lock(db, user):
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 1))"),
               {"key": "stream:" + str(user)})


def _winner(db, user):
    return db.execute(text("""
        SELECT a.intent_id,a.ordinal,a.wire_id,a.until_at,a.release_at,
               i.session_digest,i.source
        FROM zrd_extensions.stream_active a LEFT JOIN zrd_extensions.stream_intents i ON i.id=a.intent_id
        WHERE a.user_id=:uid
    """), {"uid": user}).first()


def _valid_parent(winner, previous, session, same_id):
    if previous is None or (winner and winner.intent_id == same_id):
        return
    if (not winner or winner.intent_id != previous or winner.session_digest != session
            or not winner.source or not winner.source.startswith("personal:")):
        raise HTTPException(409, "stream_replaced")


def reserve(engine, request, uid, source, requested):
    if not enforced(request):
        return None
    if requested is None:
        raise HTTPException(409, "stream_lease_required")
    token = request.cookies.get("__Secure-zrd-radio", "")
    if len(token) != 43:
        raise HTTPException(401, "invalid_session")
    key = digest(token)
    if not compare_digest(requested.scope, _scope(key)):
        raise HTTPException(409, "stream_replaced")
    try:
        with engine.begin() as db:
            owner = db.execute(text("""
                SELECT s.user_id,s.expires_at FROM sessions s JOIN users u ON u.id=s.user_id
                WHERE s.radio_digest=:digest AND u.telegram_id=:uid AND s.membership_verified
                  AND s.expires_at>clock_timestamp()
            """), {"digest": key, "uid": uid}).first()
            if not owner:
                raise HTTPException(401, "invalid_session")
            user = owner.user_id
            _lock(db, user)
            winner = _winner(db, user)
            args = {"id": requested.id, "uid": user, "digest": key, "source": source,
                    "expires": owner.expires_at, "previous": requested.previous}
            found = db.execute(text("""
                SELECT id,ordinal,user_id,session_digest,source,previous_id,expires_at,clock_timestamp() AS now
                FROM zrd_extensions.stream_intents WHERE id=:id
            """), args).first()
            _valid_parent(winner, requested.previous, key, requested.id)
            if found:
                if (found.user_id != user or found.source != source or found.session_digest != key
                        or found.previous_id != requested.previous or found.expires_at <= found.now
                        or (winner and winner.ordinal > found.ordinal)):
                    raise HTTPException(409, "stream_replaced")
                return Intent(found.id, user, found.ordinal, source, requested.previous, key)
            recent = db.scalar(text("""
                SELECT count(*) FROM zrd_extensions.stream_intents
                WHERE user_id=:uid AND created_at>clock_timestamp()-interval '1 minute'
            """), args)
            if recent >= START_LIMIT:
                raise HTTPException(429, "slow_down")
            # Only one request cleans up a batch. Row locks in the subquery would
            # require UPDATE on immutable intents, while startup only needs DELETE.
            if db.scalar(text("SELECT pg_try_advisory_xact_lock(hashtextextended('stream-expiry', 1))")):
                db.execute(text("""
                    DELETE FROM zrd_extensions.stream_intents WHERE id IN (
                        SELECT id FROM zrd_extensions.stream_intents WHERE expires_at<=clock_timestamp()
                        ORDER BY expires_at LIMIT 100
                    )
                """))
            ordinal = db.scalar(text("""
                INSERT INTO zrd_extensions.stream_intents(id,user_id,session_digest,source,previous_id,expires_at)
                VALUES (:id,:uid,:digest,:source,:previous,:expires)
                ON CONFLICT DO NOTHING RETURNING ordinal
            """), args)
            if ordinal is None:
                raise HTTPException(409, "stream_replaced")
            return Intent(requested.id, user, ordinal, source, requested.previous, key)
    except SQLAlchemyError:
        raise HTTPException(503, "stream_lease_unavailable") from None


def activate(engine, intent):
    if intent is None:
        return None
    wire = uuid4() if intent.source.startswith("live:") else None
    try:
        with engine.begin() as db:
            _lock(db, intent.user)
            args = {"uid": intent.user, "id": intent.id, "ordinal": intent.ordinal,
                    "wire": wire, "ttl": IDLE_SECONDS}
            if not db.scalar(text("""
                SELECT true FROM zrd_extensions.stream_intents i JOIN sessions s
                    ON s.radio_digest=i.session_digest AND s.user_id=i.user_id
                WHERE i.id=:id AND i.user_id=:uid AND i.expires_at>clock_timestamp()
                    AND s.expires_at>clock_timestamp() AND s.membership_verified
            """), args):
                raise HTTPException(401, "invalid_session")
            winner = _winner(db, intent.user)
            if winner and winner.ordinal > intent.ordinal:
                raise HTTPException(409, "stream_replaced")
            _valid_parent(winner, intent.previous, intent.session_digest, intent.id)
            now = db.scalar(text("SELECT clock_timestamp()"))
            same = winner and winner.intent_id == intent.id
            if same and wire is None:
                wait = max(0.0, (winner.release_at - now).total_seconds())
            elif winner and winner.until_at > now:
                wait = DRAIN_SECONDS
            else:
                wait = 0.0
            db.execute(text("""
                INSERT INTO zrd_extensions.stream_active(user_id,intent_id,ordinal,wire_id,until_at,release_at)
                VALUES (:uid,:id,:ordinal,:wire,clock_timestamp()+:ttl*interval '1 second',
                        clock_timestamp()+:wait*interval '1 second')
                ON CONFLICT(user_id) DO UPDATE SET intent_id=excluded.intent_id,ordinal=excluded.ordinal,
                    wire_id=excluded.wire_id,until_at=excluded.until_at,release_at=excluded.release_at
            """), {**args, "wait": wait})
            return Lease(intent, wire, wait)
    except SQLAlchemyError:
        raise HTTPException(503, "stream_lease_unavailable") from None


def owns(engine, lease):
    if lease is None:
        return False
    args = {"uid": lease.intent.user, "id": lease.intent.id, "wire": lease.wire,
            "ttl": IDLE_SECONDS, "refresh_after": IDLE_SECONDS // 2}
    try:
        with engine.begin() as db:
            later = db.scalar(text("""
                SELECT until_at>clock_timestamp()+:refresh_after*interval '1 second'
                FROM zrd_extensions.stream_active
                WHERE user_id=:uid AND intent_id=:id AND wire_id IS NOT DISTINCT FROM CAST(:wire AS uuid)
            """), args)
            if later is None or later:
                return later is True
            return db.scalar(text("""
                UPDATE zrd_extensions.stream_active
                SET until_at=clock_timestamp()+:ttl*interval '1 second'
                WHERE user_id=:uid AND intent_id=:id AND wire_id IS NOT DISTINCT FROM CAST(:wire AS uuid)
                RETURNING true
            """), args) is True
    except SQLAlchemyError:
        return False
