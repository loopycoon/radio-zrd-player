"""Version-wide votes. Both listening paths share the existing voter lock and request receipts."""

from hashlib import sha256
from uuid import UUID

from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from services.worker.rules import vote_event
from .access import allowed
from .settings import current


def installed(db):
    return bool(db.scalar(text("SELECT to_regclass('zrd_extensions.version_votes') IS NOT NULL")))


def rating_source(db):
    if not installed(db):
        return "feedback_events"
    return """(
        SELECT voter_id,request_id,playback_session_id,track_version_id,selection,value,active,
               comment_hash,revision,created_at,NULL::uuid AS source_moment FROM feedback_events
        UNION ALL
        SELECT voter_id,request_id,source_playback AS playback_session_id,track_version_id,
               coalesce(origin_selection,'individual') AS selection,value,active,comment_hash,
               revision,created_at,source_moment
        FROM zrd_extensions.version_votes
    )"""


class Rating(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID
    value: int | None = Field(strict=True)
    comment: str = Field(default="", max_length=1200)
    source_id: str | None = Field(default=None, min_length=1, max_length=64)
    withdraw_vote_id: UUID | None = None


def lock(db, uid):
    # Shared with the radio path. A listener cannot race an individual vote against a live vote.
    try:
        db.execute(text("SET LOCAL lock_timeout = '3s'"))
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                   {"key": "zrd.feedback." + str(uid)})
        db.execute(text("SET LOCAL lock_timeout = DEFAULT"))
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) != "55P03":
            raise
        raise HTTPException(503, "feedback_busy") from None


def active(db, uid, version):
    return db.execute(text(f"""
        SELECT request_id,value,playback_session_id FROM {rating_source(db)} e
        WHERE voter_id=:uid AND track_version_id=:version AND active
    """), {"uid": uid, "version": version}).first()


def deactivate(db, uid, version, request_id):
    tables = ["feedback_events"]
    if installed(db):
        tables.append("zrd_extensions.version_votes")
    for name in tables:
        if db.scalar(text(f"""
            UPDATE {name} SET active=false
            WHERE voter_id=:uid AND track_version_id=:version AND request_id=:vote AND active
            RETURNING true
        """), {"uid": uid, "version": version, "vote": request_id}):
            return
    raise HTTPException(409, "vote_changed")


def check(settings, comment):
    try:
        vote_event(settings, {}, version_id="", voter_id="voter", owner_id="author",
                   value=1, comment=comment)
    except ValueError:
        raise HTTPException(422, "invalid_comment") from None


def linked(db, key):
    return installed(db) and db.scalar(text("""
        SELECT true FROM zrd_extensions.version_votes WHERE source_moment=:id AND active
    """), {"id": key})


def _reviews(db, uid, version, settings, source=None):
    """Only visible, top-level, own comments on this exact version. Lock a chosen row against moderation."""
    from .music import COMMENT_KEY
    args = {"v": version, "uid": uid, "source": source}
    if source is not None and "\x00" in source:
        raise HTTPException(422, "invalid_comment")
    if source is None or len(source) == 36:
        # Artist replies stored as standalone moments are not reviews of the track.
        replies = ""
        if db.scalar(text("SELECT to_regclass('zrd_extensions.feedback_answers') IS NOT NULL")):
            replies = "AND NOT EXISTS(SELECT FROM zrd_extensions.feedback_answers a WHERE a.moment_id=m.id)"
        clause = "LIMIT 100" if source is None else "FOR UPDATE"
        rows = db.execute(text(f"""
            SELECT m.id::text AS key,m.body,m.id AS moment,NULL::uuid AS airing,NULL::bytea AS digest
            FROM zrd_extensions.moments m
            WHERE m.version=:v AND m.author=:uid AND m.state='visible'
                AND m.root_id IS NULL AND m.body IS NOT NULL {replies}
                AND (CAST(:source AS text) IS NULL OR m.id::text=:source)
            ORDER BY m.created_at DESC {clause}
        """), args)
    else:
        rows = ()
    if source is None or len(source) == 64:
        radio = db.execute(text(f"""
            SELECT {COMMENT_KEY} AS key,c.comment AS body,NULL::uuid AS moment,
                   c.playback_session_id AS airing,c.comment_hash AS digest
            FROM feedback_comments c JOIN playback_sessions p USING(playback_session_id)
            WHERE c.voter_id=:uid AND p.track_version_id=:v
                AND (CAST(:source AS text) IS NULL OR {COMMENT_KEY}=:source)
            ORDER BY c.created_at DESC LIMIT 100
        """), args)
    else:
        radio = ()
    for row in (*rows, *radio):
        try:
            check(settings, row.body)
        except HTTPException:
            continue
        yield row


def own(db, uid, version):
    config = current(db).settings
    rules = config["ratings"]
    vote = active(db, uid, version)
    result = {
        "my_vote": {"value": vote.value, "request_id": vote.request_id} if vote else None,
        "can_change": rules["allow_vote_change_and_withdrawal"],
        "minimum_comment": rules["min_dislike_comment_chars"]
    }
    if installed(db):
        result["sources"] = [{"id": r.key, "body": r.body}
                             for r in _reviews(db, uid, version, config)]
    return result


def _change(db, uid, owner_id, version, body, source_id):
    if owner_id == uid:
        raise HTTPException(403, "self_vote")
    if body.value not in (1, -1):
        raise HTTPException(422, "invalid_vote")
    config = current(db)
    row = next(_reviews(db, uid, version, config.settings, source_id), None)
    if not row:
        raise HTTPException(422, "invalid_comment")
    old = active(db, uid, version)
    if old:
        if not config.settings["ratings"]["allow_vote_change_and_withdrawal"]:
            raise HTTPException(403, "vote_locked")
        deactivate(db, uid, version, old.request_id)
    db.execute(text("""
        INSERT INTO zrd_extensions.version_votes(voter_id,request_id,track_version_id,value,active,
            source_moment,source_playback,comment_hash,origin_playback,origin_selection,revision)
        VALUES(:uid,:request,:v,:value,true,:moment,:airing,:digest,:origin,:selection,:revision)
    """), {"uid": uid, "request": body.request_id, "v": version, "value": body.value,
            "moment": row.moment, "airing": row.airing, "digest": row.digest,
            "origin": getattr(body, "playback_session_id", None),
            "selection": getattr(body, "selection", None), "revision": config.revision})


def record_link(db, uid, owner_id, version, body):
    if not installed(db) or body.comment or body.withdraw_vote_id is not None:
        raise HTTPException(422, "invalid_comment")
    _change(db, uid, owner_id, version, body, body.source_id)


def _summary(db, uid, version, track):
    result = db.execute(text(f"""
        SELECT count(*) FILTER(WHERE value=1) AS likes,count(*) FILTER(WHERE value=-1) AS dislikes
        FROM {rating_source(db)} e WHERE active AND track_version_id=:v
    """), {"v": version}).mappings().one()
    return {**result, **own(db, uid, version), "can_vote": track.owner_id != uid,
            "track_version_id": version}


def _save(db, user, version, track, body):
    from . import moments
    if body.withdraw_vote_id is not None:
        if body.comment or body.value is not None or body.source_id is not None:
            raise HTTPException(422, "invalid_body")
        if not current(db).settings["ratings"]["allow_vote_change_and_withdrawal"]:
            raise HTTPException(403, "vote_locked")
        deactivate(db, user.id, version, body.withdraw_vote_id)
        return
    if body.source_id is not None:
        return record_link(db, user.id, track.owner_id, version, body)
    if not body.comment.strip() or "\x00" in body.comment:
        raise HTTPException(422, "invalid_comment")
    try:
        message = moments.Message(request_id=body.request_id, track_id=track.track_id,
                                  body=body.comment.strip())
    except ValidationError:
        raise HTTPException(422, "invalid_comment") from None
    saved = moments.add_message(db, user, version, message)
    if body.value is not None:
        _change(db, user.id, track.owner_id, version, body, str(saved["id"]))


def attach(api, connection, participant):
    from . import moments, listening_history
    from .feedback import Identifier, _valid_session

    def member(response: Response, user=Depends(participant), db=Depends(connection)):
        response.headers["Cache-Control"] = "private, no-store"
        if not allowed(user.role, "participate") or not current(db).settings["feature_flags"].get("artist_music", True):
            raise HTTPException(403, "forbidden")
        if not installed(db):
            raise HTTPException(503, "community_unavailable")
        return user

    listening_history.attach(api, connection, member)

    @api.get("/ratings/{version}")
    def read(version: Identifier, user=Depends(member), db=Depends(connection)):
        return _summary(db, user.id, version, moments._track(db, version))

    @api.post("/ratings/{version}")
    def write(version: Identifier, body: Rating, user=Depends(member), db=Depends(connection)):
        lock(db, user.id)
        track = moments._write(db, user, version)
        digest = sha256(b"rating\0" + version.encode() + b"\0" + body.model_dump_json().encode()).digest()
        args = {"uid": user.id, "rid": body.request_id, "hash": digest}
        if not db.scalar(text("""
            INSERT INTO feedback_requests(voter_id,request_id,body_hash)
            VALUES(:uid,:rid,:hash) ON CONFLICT DO NOTHING RETURNING true
        """), args):
            if not db.scalar(text("""
                SELECT true FROM feedback_requests
                WHERE voter_id=:uid AND request_id=:rid AND body_hash=:hash
            """), args):
                raise HTTPException(409, "idempotency_conflict")
        else:
            _save(db, user, version, track, body)
        summary = _summary(db, user.id, version, track)
        _valid_session(db, user)
        return {**summary, "request_id": body.request_id}
