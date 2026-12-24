"""Transactional version feedback. The broadcaster alone registers playback identities."""

import hashlib
import unicodedata
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import text

from services.worker.rules import VoteEvent, vote_event

from .settings import current
from . import votes as ratings

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^[^\x00]+$")]


class Feedback(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID
    station_id: Identifier
    sequence: int = Field(strict=True, gt=0, lt=2**63)
    playback_session_id: UUID
    track_version_id: Identifier
    selection: Literal["cursor", "history"]
    value: int | None = Field(strict=True)
    comment: str
    position_ms: int | None = Field(default=None,strict=True,ge=0,le=480000)
    withdraw_vote_id: UUID | None = None
    source_id: str | None = Field(default=None, min_length=1, max_length=64)


def register_airing(db, station_id, sequence, playback_session_id, track_version_id, owner_id):
    """Trusted writer only. Retries preserve the original association and timestamps."""
    args = dict(station=station_id, seq=sequence, playback=UUID(str(playback_session_id)),
                version=str(track_version_id), owner=UUID(str(owner_id)))
    with db.begin_nested():
        db.execute(text("""
            INSERT INTO feedback_versions(track_version_id, owner_id) VALUES (:version, :owner)
            ON CONFLICT DO NOTHING
        """), args)
        db.execute(text("""
            INSERT INTO playback_sessions(playback_session_id, track_version_id, station_id, sequence)
            VALUES (:playback, :version, :station, :seq) ON CONFLICT DO NOTHING
        """), args)
        if not db.scalar(text("""
            SELECT true FROM playback_sessions p JOIN feedback_versions v USING(track_version_id)
            WHERE p.playback_session_id=:playback AND p.track_version_id=:version
              AND p.station_id=:station AND p.sequence=:seq AND v.owner_id=:owner
        """), args):
            raise ValueError("conflicting_playback")


def _lookup(db, body: Feedback, snapshot):
    query = text("""
        SELECT v.owner_id, p.station_id, p.sequence, p.track_version_id
        FROM playback_sessions p JOIN feedback_versions v USING(track_version_id)
        WHERE p.playback_session_id=:id
    """)
    params = {"id": body.playback_session_id}
    row = db.execute(query, params).first()
    if row is None and snapshot is not None:
        # An optional trusted lab adapter can ingest a signed-off source. No client data.
        snapshot(db)
        row = db.execute(query, params).first()
    if (row is None or row.station_id != body.station_id or row.sequence != body.sequence
            or row.track_version_id != body.track_version_id):
        raise HTTPException(409, "wrong_airing")
    return row


def _totals(db, version):
    return dict(db.execute(text(f"""
        SELECT count(*) FILTER (WHERE value=1) AS likes,
               count(*) FILTER (WHERE value=-1) AS dislikes,
               COALESCE((
                   SELECT jsonb_agg(jsonb_build_object(
                       'playback_session_id', replace(c.playback_session_id::text, '-', ''),
                       'comment', c.comment
                   ) ORDER BY c.created_at, c.playback_session_id, c.comment_hash)
                   FROM feedback_comments c JOIN playback_sessions p USING(playback_session_id)
                   WHERE p.track_version_id=:version
               ), '[]') AS comments
        FROM {ratings.rating_source(db)} e WHERE track_version_id=:version AND active
    """), {"version": version}).mappings().one())


def _valid_session(db, user):
    # Authorization can expire while waiting for another write or resolving a playback.
    if not db.scalar(text("""
        SELECT true FROM sessions
        WHERE digest=:digest AND user_id=:uid AND expires_at > clock_timestamp()
    """), {"digest": user.digest, "uid": user.id}):
        raise HTTPException(401, "invalid_session")


def _record(db, uid, body, event):
    if body.value not in (-1, 1, None):
        raise HTTPException(422, "invalid_body")
    if body.source_id is not None:
        return ratings.record_link(db, uid, event.owner_id, body.track_version_id, body)
    if body.withdraw_vote_id is not None:
        if body.value is not None or body.comment:
            raise HTTPException(422, "invalid_body")
        if event.owner_id == uid:
            raise HTTPException(403, "self_vote")
        if not current(db).settings["ratings"]["allow_vote_change_and_withdrawal"]:
            raise HTTPException(403, "vote_locked")
        # A stale tab must never withdraw a newer decision on the same recording.
        ratings.deactivate(db, uid, body.track_version_id, body.withdraw_vote_id)
        return
    comment = body.comment.strip()
    if "\x00" in comment or (body.value is None and not any(
        not c.isspace() and not unicodedata.category(c).startswith("C") for c in comment
    )):
        raise HTTPException(422, "invalid_comment")

    revision = current(db)
    args = {**body.model_dump(), "uid": uid, "revision": revision.revision,
            "comment": comment, "comment_hash": None}
    if body.value is not None:
        old = ratings.active(db, uid, body.track_version_id)
        votes = {}
        if old:
            vote = VoteEvent(event.track_version_id, str(uid),
                             old.playback_session_id.hex if old.playback_session_id else None,
                             old.value, None)
            votes[vote.key] = vote
        try:
            change = vote_event(
                revision.settings, votes, version_id=body.track_version_id, voter_id=str(uid),
                owner_id=str(event.owner_id), value=body.value, comment=comment,
                airing_id=body.playback_session_id.hex, airing_version_id=event.track_version_id,
            )
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        if change is None:
            args["value"] = None
        elif old:
            ratings.deactivate(db, uid, body.track_version_id, old.request_id)

    new_comment = False
    if comment:
        normalized = unicodedata.normalize("NFC", comment)
        args["comment_hash"] = hashlib.sha256(normalized.encode()).digest()
        new_comment = db.scalar(text("""
            INSERT INTO feedback_comments(voter_id, playback_session_id, comment_hash, comment)
            VALUES (:uid, :playback_session_id, :comment_hash, :comment)
            ON CONFLICT DO NOTHING RETURNING true
        """), args)
    if new_comment and body.position_ms is not None:
        # This is an optional annotation, never authority for the selection or the vote.
        if body.selection!="cursor":
            raise HTTPException(422,"invalid_position")
        if db.scalar(text("SELECT to_regclass('zrd_extensions.feedback_positions')")):
            db.execute(text("""
                INSERT INTO zrd_extensions.feedback_positions(voter_id,playback_session_id,comment_hash,position_ms)
                SELECT :uid,:playback_session_id,:comment_hash,:position_ms
                WHERE NOT EXISTS (SELECT FROM live_uploads
                    WHERE track_version_id=:track_version_id AND duration_seconds*1000<=:position_ms)
                ON CONFLICT DO NOTHING
            """),args)
    if args["value"] is not None or new_comment:
        db.execute(text("""
            INSERT INTO feedback_events(voter_id, request_id, playback_session_id, track_version_id,
                                        selection, value, active, comment_hash, revision)
            VALUES (:uid, :request_id, :playback_session_id, :track_version_id,
                    :selection, :value, :active, :comment_hash, :revision)
        """), {**args, "active": args["value"] is not None})


def attach_feedback(api, connection, session, *, snapshot=None):
    def participant(user=Depends(session)):
        if user.city_id is None:
            raise HTTPException(403, "city_required")
        return user

    ratings.attach(api, connection, participant)

    @api.get("/feedback")
    def read(track_version_id: Identifier, include_vote: bool = False,
             user=Depends(participant), db=Depends(connection)):
        result = _totals(db, track_version_id)
        if include_vote:
            result.update(ratings.own(db, user.id, track_version_id))
        return result

    @api.post("/feedback")
    def send(body: Feedback, user=Depends(participant), db=Depends(connection)):
        # The common session dependency already holds a shared users lock. Avoid upgrading
        # it, which could deadlock two first votes. Serialize this user's requests only.
        ratings.lock(db, user.id)
        _valid_session(db, user)
        # Keep the byte representation used by existing idempotency receipts.
        excluded = {"withdraw_vote_id"} if body.withdraw_vote_id is None else set()
        if body.position_ms is None:
            excluded.add("position_ms")
        if body.source_id is None:
            excluded.add("source_id")
        payload = body.model_dump_json(exclude=excluded)
        args = {"uid": user.id, "rid": body.request_id,
                "body_hash": hashlib.sha256(payload.encode()).digest()}
        previous = db.scalar(text("""
            SELECT body_hash FROM feedback_requests WHERE voter_id=:uid AND request_id=:rid
        """), args)
        if previous is None:
            event = _lookup(db, body, snapshot)
            _valid_session(db, user)
            db.execute(text("""
                INSERT INTO feedback_requests(voter_id, request_id, body_hash)
                VALUES (:uid, :rid, :body_hash)
            """), args)
            _record(db, user.id, body, event)
        elif previous != args["body_hash"]:
            raise HTTPException(409, "idempotency_conflict")
        summary = _totals(db, body.track_version_id)
        _valid_session(db, user)
        return {"request_id": body.request_id,
                "playback_session_id": body.playback_session_id.hex,
                "track_version_id": body.track_version_id, **summary}
