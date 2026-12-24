"""Moderated, replay-safe publication of an immutable saved edit.

All pointers are to verified Telegram documents. Neither the original upload
nor its core catalogue row is ever rewritten. A Telegram write has one durable
claim, and verification of a staged receipt may be repeated without re-sending.
"""

from dataclasses import asdict
import json
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Request
from pydantic import Field, model_validator
from sqlalchemy import text

from services.bot.storage import MediaRef, StorageError
from services.worker.audio import AudioError

from . import retag, studio
from .access import allowed
from .feedback import Identifier
from .publication_read import ready
from .retag_storage import RetagStorage

ATTEMPTS = "zrd_extensions.track_publication_attempts"
HEADS = "zrd_extensions.track_publications"
DRAFTS = "zrd_extensions.track_edit_drafts"
OPEN = ("pending", "failed", "verifying")
LOCKED = ("sending", "verifying", "uncertain")


class Submit(studio.Fields):
    request_id: UUID
    expected_revision: int = Field(strict=True, gt=0, lt=2**53)


class Decision(studio.Fields):
    decision: Literal["approve", "reject"]
    reason: str | None = Field(default=None, min_length=3, max_length=1000)

    @model_validator(mode="after")
    def comment_required(self):
        if self.decision == "reject" and not self.reason:
            raise ValueError("reason_required")
        return self


def installed(db):
    return db.scalar(text("SELECT to_regclass('zrd_extensions.track_publications') IS NOT NULL"))


def _head(db, version, source):
    row = db.execute(text(f"""
        SELECT revision,document,track_id,source_sha256 FROM {HEADS}
        WHERE track_version_id=:version
    """), {"version":version}).first()
    if row and (row.track_id != source.track or row.source_sha256 != source.ref.sha256):
        raise HTTPException(409, "retag_stale")
    return row


def state(db, version, source, revision, card):
    """Keep author drafts functional even on the previous database schema."""
    from .track_edits import _base

    enabled = installed(db)
    head = _head(db, version, source) if enabled else None
    available = bool(enabled and ready(db))
    draft = card != (head.document if head else _base(source))
    status = "draft" if draft else "published"
    row = None
    if enabled and draft:
        row = db.execute(text(f"""
            SELECT status,reason FROM {ATTEMPTS} WHERE track_version_id=:v AND revision=:r
        """), {"v":version, "r":revision}).first()
        if row and row.status != "obsolete":
            status = row.status
    return {"publication_available":available, "has_draft":draft,
            "published_revision":head.revision if head else 0, "status":status,
            "moderation_reason":row.reason if status == "rejected" else None,
            "reason":None if available else "scheduler_not_upgraded"}


def _event(db, key, actor, status):
    db.execute(text("""
        INSERT INTO zrd_extensions.track_publication_events(attempt_id,actor_id,status)
        VALUES(:key,:actor,:status)
    """), {"key":key, "actor":actor, "status":status})


def supersede(db, version, revision, user):
    """Called with the uploader lock. New edits invalidate pending approvals."""
    if not revision or not installed(db):
        return
    row = db.execute(text(f"""
        SELECT id,status FROM {ATTEMPTS} WHERE track_version_id=:v AND revision=:r AND owner_id=:uid
        FOR UPDATE
    """), {"v":version, "r":revision, "uid":user.id}).first()
    if row and row.status in LOCKED:
        raise HTTPException(409,"publication_busy")
    if row and row.status in ("pending","failed"):
        db.execute(text(f"""
            UPDATE {ATTEMPTS} SET status='obsolete',changed_at=clock_timestamp() WHERE id=:id
        """), {"id":row.id})
        _event(db,row.id,user.id,"obsolete")


def _require_ready(db):
    if not ready(db):
        raise HTTPException(503, "publication_unavailable")


def _reviewer(db, user):
    from .uploads import _validate_session

    _validate_session(db, user)
    if not allowed(user.role,"tracks"):
        raise HTTPException(403,"forbidden")
    if not installed(db):
        raise HTTPException(503,"publication_unavailable")


def _row(db, key, user):
    from .uploads import _author_lock

    _reviewer(db,user)
    owner = db.scalar(text(f"SELECT owner_id FROM {ATTEMPTS} WHERE id=:id"),{"id":key})
    if not owner:
        raise HTTPException(404,"preview_unavailable")
    if owner == user.id:
        raise HTTPException(403,"forbidden")
    _author_lock(db,owner)
    row = db.execute(text(f"""
        SELECT a.*,d.document,d.track_id,d.source_sha256 FROM {ATTEMPTS} a JOIN {DRAFTS} d
          USING(track_version_id,revision,owner_id) WHERE a.id=:id FOR UPDATE OF a
    """), {"id":key}).first()
    if not row or row.status == "obsolete":
        raise HTTPException(409,"retag_stale")
    return row


def _source(db, user, row):
    """Bind an independent moderator to the same author, revision and immutable source."""
    from .uploads import _validate_session

    cover = row.document["details"].get("cover") or "standard"
    source = retag._source(db,user,row.track_version_id,cover,review_author=row.owner_id)
    head = _head(db,row.track_version_id,source)
    if (source.track != row.track_id or row.source_sha256 != source.ref.sha256
            or (head.revision if head else 0) != row.base_revision):
        raise HTTPException(409,"retag_stale")
    if not db.scalar(text(f"""
        SELECT true FROM track_versions v JOIN live_uploads u USING(track_version_id,track_id,owner_id)
        WHERE v.track_version_id=:version AND v.owner_id=:owner AND v.track_id=:track
          AND v.sha256=:digest AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
          AND u.status='approved' AND u.rights_music AND u.rights_radio
          AND NOT EXISTS (SELECT FROM zrd_extensions.broadcast_withdrawals
                          WHERE track_version_id=:version)
          AND NOT EXISTS (SELECT FROM {DRAFTS} WHERE track_version_id=:version AND revision>:revision)
        FOR SHARE OF v,u
    """), {"version":row.track_version_id,"owner":row.owner_id,"track":row.track_id,
           "digest":row.source_sha256,"revision":row.revision}):
        raise HTTPException(409,"retag_stale")
    _validate_session(db,user)
    return source


def _transition(db, row, actor, status, *, receipt=None, reason=None):
    db.execute(text(f"""
        UPDATE {ATTEMPTS} SET status=:next,reviewer_id=:actor,
            reason=coalesce(:reason,reason),receipt=coalesce(CAST(:receipt AS jsonb),receipt),
            changed_at=clock_timestamp() WHERE id=:id
    """), {"next":status, "actor":actor, "id":row.id, "reason":reason,
           "receipt":json.dumps(asdict(receipt)) if receipt else None})
    _event(db,row.id,actor,status)


def _reuse(db, row, source):
    """A rollback uses exactly the old document and verified original or historical receipt."""
    from .track_edits import _base

    if row.status == "verifying":
        return MediaRef(**row.receipt)
    if row.document == _base(source):
        return source.ref
    receipt = db.scalar(text(f"""
        SELECT a.receipt FROM {ATTEMPTS} a JOIN {DRAFTS} d USING(track_version_id,revision,owner_id)
        WHERE a.track_version_id=:version AND a.owner_id=:owner AND a.status='published'
            AND d.source_sha256=:digest AND d.document=CAST(:document AS jsonb)
        ORDER BY a.revision DESC LIMIT 1
    """), {"version":row.track_version_id, "owner":row.owner_id,
           "digest":row.source_sha256, "document":json.dumps(row.document)})
    return MediaRef(**receipt) if receipt else None


def _switch(db, row, actor, receipt, request, reason):
    # Commit the head, full approval and public audit in the same transaction.
    record = db.scalar(text(f"""
        INSERT INTO {HEADS} AS h
           (track_version_id,track_id,owner_id,revision,source_sha256,document,receipt)
        VALUES(:version,:track,:owner,:revision,:digest,CAST(:doc AS jsonb),CAST(:receipt AS jsonb))
        ON CONFLICT(track_version_id) DO UPDATE SET
            revision=excluded.revision,document=excluded.document,receipt=excluded.receipt,
            published_at=clock_timestamp()
        WHERE h.revision=:base AND h.track_id=excluded.track_id AND h.owner_id=excluded.owner_id
            AND h.source_sha256=excluded.source_sha256
        RETURNING revision
    """), {"version":row.track_version_id,"track":row.track_id,"owner":row.owner_id,
           "revision":row.revision,"digest":row.source_sha256,"doc":json.dumps(row.document),
           "receipt":json.dumps(asdict(receipt)),"base":row.base_revision})
    if record != row.revision:
        raise HTTPException(409,"retag_stale")
    _transition(db,row,actor.id,"published",receipt=receipt,reason=reason)
    studio.audit(db,request,actor,"tracks.revision_published",row.track_id,
                 {"revision":[row.base_revision,row.revision]})


def _deliver(service, engine, row, user, request, reason, source, existing):
    from .track_edits import _sound
    from .uploads import _storage

    claimed = False
    version = row.track_version_id

    def claim():
        nonlocal claimed
        with engine.begin() as tx:
            current = _row(tx,row.id,user)
            if current.status not in ("pending","failed"):
                raise HTTPException(409,"publication_busy")
            _require_ready(tx)
            if _source(tx,user,current) != source:
                raise HTTPException(409,"retag_stale")
            _transition(tx,current,user.id,"sending",reason=reason)
        claimed = True

    def persist(ref):
        # The Telegram side effect has occurred. Always save this receipt first,
        # even when the session expired during the call. It is not a publication.
        with engine.begin() as tx:
            attempt = tx.execute(text(f"""
                SELECT id,status,reviewer_id FROM {ATTEMPTS} WHERE id=:id FOR UPDATE
            """),{"id":row.id}).one()
            if attempt.status != "sending" or attempt.reviewer_id != user.id:
                raise HTTPException(409,"publication_busy")
            _transition(tx,attempt,user.id,"verifying",receipt=ref)

    try:
        if existing:
            receipt = service.verify(existing)
        else:
            tags = {**_sound(row.document),"track_id":str(row.track_id),"version_id":version}
            receipt = service.replace(source=source.ref,audio_sha256=source.audio_sha256,
                                      tags=tags,cover=source.cover,limits=source.limits,
                                      before_send=claim,on_receipt=persist)
    except (StorageError,AudioError,OSError,HTTPException) as exc:
        with engine.begin() as tx:
            attempt = tx.execute(text(f"""
                SELECT id,status,reviewer_id FROM {ATTEMPTS} WHERE id=:id FOR UPDATE
            """),{"id":row.id}).one()
            if claimed and attempt.status == "sending" and attempt.reviewer_id == user.id:
                _transition(tx,attempt,user.id,"uncertain")
            elif attempt.status == "pending" and not isinstance(exc,HTTPException):
                _transition(tx,attempt,user.id,"failed")
        if isinstance(exc,HTTPException):
            raise
        if isinstance(exc,AudioError):
            code = 413 if exc.code in {"too_large","storage_too_large"} else 422
            raise HTTPException(code,exc.code) from None
        if isinstance(exc,StorageError) and exc.code=="busy":
            raise HTTPException(429,"slow_down") from None
        raise HTTPException(503,"media_unavailable") from None

    with engine.begin() as tx:
        current = _row(tx,row.id,user)
        if current.status == "published":
            return
        if (current.status not in OPEN or
                (current.receipt and current.receipt != asdict(receipt)) or
                (not current.receipt and receipt != (existing or source.ref))):
            raise HTTPException(409,"publication_busy")
        _require_ready(tx)
        if (_source(tx,user,current) != source or receipt.chat_id != _storage()[0]
                or receipt.bot_id != source.ref.bot_id):
            raise HTTPException(409,"retag_stale")
        _switch(tx,current,user,receipt,request,reason)


def attach(api, connection, private, service):
    from . import track_edits
    from .uploads import _author_lock, _validate_session

    delivery = RetagStorage(service.bot_token, service.artwork)

    @api.post("/studio/edits/{version}/publish")
    def submit(version: Identifier, body: Submit, request: Request,
               user=Depends(private), db=Depends(connection)):
        _author_lock(db,user.id)
        source,revision,doc = track_edits._get(db,user,version)
        if body.expected_revision != revision:
            raise HTTPException(409,"retag_stale")
        if not installed(db):
            raise HTTPException(503,"publication_unavailable")
        args = {"version":version,"owner":user.id,"revision":revision,"request":body.request_id}
        duplicate = db.execute(text(f"""
            SELECT track_version_id,revision FROM {ATTEMPTS}
            WHERE owner_id=:owner AND request_id=:request
        """),args).first()
        if duplicate and tuple(duplicate)!=(version,revision):
            raise HTTPException(409,"request_conflict")
        current = track_edits._response(db,version,source,revision,doc)
        if duplicate or current["status"] not in ("published","draft"):
            return current
        if not current["publication_available"]:
            raise HTTPException(503,"publication_unavailable")
        if not current["has_draft"]:
            raise HTTPException(409,"no_changes")
        if db.scalar(text("""
            SELECT true FROM zrd_extensions.broadcast_withdrawals WHERE track_version_id=:version
        """),args):
            raise HTTPException(409,"retag_stale")
        cover = doc["details"].get("cover")
        if cover and cover!="standard":
            studio.require_art(db,user.id,UUID(cover),"cover")
            if cover!=source.original_cover and not doc["details"].get("rights_cover"):
                raise HTTPException(422,"rights_required")
        _validate_session(db,user)
        key = db.scalar(text(f"""
            INSERT INTO {ATTEMPTS}
                (owner_id,request_id,track_version_id,revision,base_revision,status)
            VALUES(:owner,:request,:version,:revision,:base,'pending') RETURNING id
        """),{**args,"base":current["published_revision"]})
        _event(db,key,user.id,"pending")
        studio.audit(db,request,user,"tracks.revision_submitted",source.track,{"revision":revision})
        return {**current,"status":"pending"}

    @api.get("/studio/publications")
    def queue(offset: Annotated[int,Query(ge=0,le=1_000_000)]=0,
              user=Depends(private), db=Depends(connection)):
        _reviewer(db,user)
        rows = db.execute(text(f"""
            SELECT a.id,a.track_version_id AS version,a.revision,d.track_id,a.base_revision,
                   a.status,a.created_at,d.document
            FROM {ATTEMPTS} a JOIN {DRAFTS} d USING(track_version_id,revision,owner_id)
            JOIN track_versions v USING(track_version_id,track_id,owner_id)
            WHERE a.status IN ('pending','failed','sending','verifying','uncertain')
              AND a.owner_id<>:user AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
              AND v.sha256=d.source_sha256 AND NOT EXISTS (
                SELECT FROM zrd_extensions.broadcast_withdrawals b
                WHERE b.track_version_id=a.track_version_id)
            ORDER BY a.created_at,a.id LIMIT 21 OFFSET :offset
        """), {"user":user.id,"offset":offset}).all()
        enabled = bool(rows and ready(db))
        return {"items":[{**row.document,"id":row.id,"version":row.version,
                          "track_id":row.track_id,"revision":row.revision,
                          "published_revision":row.base_revision,"created_at":row.created_at,
                          "status":row.status,"can_review":enabled and row.status in OPEN}
                         for row in rows[:20]], "next":offset+20 if len(rows)>20 else None}

    @api.post("/studio/publications/{attempt_id}/preview")
    def preview(attempt_id: UUID,user=Depends(private),db=Depends(connection)):
        row = _row(db,attempt_id,user)
        if row.status not in OPEN:
            raise HTTPException(409,"publication_busy")
        source = _source(db,user,row)
        editor = retag.Edit(expected_sha256=source.ref.sha256,
                            cover=row.document["details"].get("cover") or "standard")

        def verify(tx):
            current = _row(tx,attempt_id,user)
            if current.status not in OPEN or _source(tx,user,current)!=source:
                raise HTTPException(409,"retag_stale")

        return service.prepare(db,user,row.track_version_id,editor,review_author=row.owner_id,
                               card_tags=track_edits._sound(row.document),verify_card=verify)

    @api.post("/studio/publications/{attempt_id}/decision")
    def decide(attempt_id: UUID,body: Decision,request: Request,
               user=Depends(private),db=Depends(connection)):
        row = _row(db,attempt_id,user)
        target = "published" if body.decision=="approve" else "rejected"
        result = {"status":target,"revision":row.revision}
        if row.status == target and user.id==row.reviewer_id:
            return result
        if row.status not in OPEN:
            raise HTTPException(409,"publication_busy")
        if target == "rejected":
            _transition(db,row,user.id,"rejected",reason=body.reason)
            studio.audit(db,request,user,"tracks.revision_rejected",row.track_id,{"revision":row.revision})
            return result
        _require_ready(db)
        source = _source(db,user,row)
        existing = _reuse(db,row,source)
        engine = db.engine
        db.commit()
        _deliver(delivery,engine,row,user,request,body.reason,source,existing)
        return result
