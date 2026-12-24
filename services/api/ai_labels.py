"""Per-version declarations, manual corrections and isolation from legacy schedulers."""
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator
from sqlalchemy import text

from . import broadcast_rights
from .publication_read import published


class Declaration(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    used_ai: StrictBool
    ai_origin: Literal["partial","full","none"] | None = None
    ai_parts: list[Literal["music","beat","lyrics","voice","instruments","arrangement","other"]] = Field(
        default_factory=list,max_length=7)
    ai_tools: str | None = Field(default=None, max_length=250)

    @model_validator(mode="after")
    def valid(self):
        if self.used_ai != (self.ai_origin in ("partial","full")):
            raise ValueError("AI origin required")
        if self.used_ai is False:
            self.ai_origin = "none"
        if (self.ai_parts and not self.used_ai) or len(set(self.ai_parts))!=len(self.ai_parts):
            raise ValueError("invalid AI parts")
        if self.ai_tools and (not self.used_ai or not self.ai_tools.isprintable()):
            raise ValueError("invalid AI tools")
        self.ai_tools = self.ai_tools or None
        return self


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    decision: Literal["approved","rejected"]
    reason: str | None = Field(default=None, min_length=1, max_length=500)


def active(db):
    return bool(db.scalar(text("SELECT to_regclass('zrd_extensions.track_ai') IS NOT NULL")))


def route(db, sql, mode):
    """Choose the catalogue before ranking. Never fall back to another origin."""
    if mode not in ("main","ai","manual"):
        raise ValueError("invalid origin")
    token = "AND v.broadcast_allowed"
    if sql.count(token)!=1:
        raise ValueError("missing audience gate")
    if not active(db):
        return sql if mode!="ai" else sql.replace(token,"AND false")
    ordinary = """v.broadcast_allowed AND NOT EXISTS(
        SELECT FROM zrd_extensions.track_ai ai
        WHERE ai.track_version_id=v.track_version_id AND ai.used_ai)"""
    generated = """NOT v.broadcast_allowed AND EXISTS(
        SELECT FROM zrd_extensions.track_ai ai WHERE ai.track_version_id=v.track_version_id
          AND ai.upload_id=u.upload_id AND ai.used_ai AND ai.requested_broadcast)
        AND NOT EXISTS(SELECT FROM zrd_extensions.broadcast_withdrawals w
            WHERE w.track_version_id=v.track_version_id)"""
    condition = {"main":ordinary,"ai":generated,
                 "manual":f"({ordinary}) OR ({generated})"}[mode]
    return sql.replace(token,"AND ("+condition+")")


def station_ready(db):
    return active(db) and bool(db.scalar(text("""
        SELECT EXISTS(SELECT FROM zrd_extensions.publication_readers WHERE station_id='ai'
          AND contract=2 AND ready_at BETWEEN clock_timestamp()-interval '15 seconds' AND clock_timestamp())
    """)))


def info(db, versions):
    ids = list({v for v in versions if v})
    if not ids:
        return {}
    result = {v:{"used_ai":None, "ai_tools":None} for v in ids}
    if active(db):
        for row in db.execute(text("""
            SELECT track_version_id,used_ai,ai_tools,ai_origin,ai_parts FROM zrd_extensions.track_ai
            WHERE track_version_id=ANY(:ids)
        """), {"ids":ids}):
            result[row.track_version_id] = {"used_ai":row.used_ai,"ai_tools":row.ai_tools,
                "ai_origin":row.ai_origin,"ai_parts":row.ai_parts}
    return result


def decorate(db, items, key="track_version_id"):
    rows = list(items)
    values = info(db, (r.get(key) for r in rows))
    return [dict(row, **values.get(row.get(key), {})) for row in rows]


def pending(db, version):
    if not active(db):
        return None
    return db.execute(text("""
        SELECT id,used_ai,ai_tools,ai_origin,ai_parts,status FROM zrd_extensions.ai_reviews
        WHERE track_version_id=:v AND status IN ('pending','draining')
    """), {"v":version}).first()


def store(db, upload, body, new):
    if not active(db):
        # Basic pre-studio installations cannot store AI and must never route it to main.
        if body.used_ai or db.scalar(text("SELECT to_regclass('zrd_extensions.upload_details')")):
            raise HTTPException(503, "ai_unavailable")
        return
    if new:
        db.execute(text("""
            INSERT INTO zrd_extensions.track_ai(upload_id,used_ai,ai_tools,ai_origin,ai_parts)
            VALUES(:id,:used,:tools,:origin,:parts)
        """), {"id":upload, "used":body.used_ai, "tools":body.ai_tools,"origin":body.ai_origin,"parts":body.ai_parts})
    elif db.execute(text("""
        SELECT used_ai,ai_tools,ai_origin,ai_parts FROM zrd_extensions.track_ai WHERE upload_id=:id
    """), {"id":upload}).first() != (body.used_ai, body.ai_tools, body.ai_origin, body.ai_parts):
        raise HTTPException(409, "request_conflict")


def require_compatible_slots():
    # A legacy slot can set the core broadcast bit. Do not admit AI during mixed rollouts.
    from .publication_read import slot_contracts
    if not slot_contracts(require_ai=True):
        raise HTTPException(503, "ai_rollout")


def before_audio(db, upload, *, require_pair=False):
    if not active(db):
        return
    declared = db.scalar(text("""
        SELECT used_ai FROM zrd_extensions.track_ai WHERE upload_id=:id AND track_version_id IS NULL
    """), {"id":upload})
    if declared is None:
        raise HTTPException(409, "ai_answer_required")
    if require_pair and declared:
        require_compatible_slots()


def assign(db, upload, version):
    if active(db) and not db.scalar(text("""
        UPDATE zrd_extensions.track_ai SET track_version_id=:v
        WHERE upload_id=:u AND track_version_id IS NULL RETURNING true
    """), {"u":upload, "v":version}):
        raise HTTPException(409, "ai_answer_required")


def set_permission(db, version, enabled):
    """Legacy schedulers can see only the core flag. AI never gets this flag."""
    if not active(db):
        return enabled
    if (change := pending(db, version)) and change.status == "draining":
        raise HTTPException(409,"ai_draining")
    is_ai = db.scalar(text("""
        UPDATE zrd_extensions.track_ai SET requested_broadcast=:flag WHERE track_version_id=:v
        RETURNING used_ai
    """), {"v":version,"flag":enabled})
    return enabled and not is_ai


def broadcast(db, version, original):
    if not active(db):
        return original
    result = db.scalar(text("""
        SELECT requested_broadcast FROM zrd_extensions.track_ai
        WHERE track_version_id=:v AND used_ai
    """), {"v":version})
    return result if result is not None else original


def decorate_review(db, items):
    if not active(db):
        return items
    items = decorate(db, items)
    flags = dict(db.execute(text("""
        SELECT track_version_id,requested_broadcast FROM zrd_extensions.track_ai
        WHERE used_ai AND track_version_id=ANY(:ids)
    """), {"ids":[r["track_version_id"] for r in items]}).all())
    for item in items:
        if item["track_version_id"] in flags:
            item["broadcast_allowed"] = flags[item["track_version_id"]]
    return items


def _locked(db, version):
    from .uploads import _author_lock
    row = db.execute(text("""
        SELECT u.upload_id,u.owner_id,u.track_version_id,v.broadcast_allowed
        FROM live_uploads u JOIN track_versions v USING(track_version_id,track_id,owner_id)
        WHERE u.track_version_id=:v AND u.status='approved' AND v.approved_at IS NOT NULL
            AND v.withdrawn_at IS NULL FOR UPDATE OF u
    """), {"v":version}).first()
    if not row:
        raise HTTPException(404,"track_missing")
    _author_lock(db,row.owner_id)
    return row


def population(db):
    """Count current, approved recordings only. Unknown is never equivalent to a declaration."""
    return dict(db.execute(text("""
        SELECT count(*) FILTER (WHERE a.used_ai) AS ai,
               count(*) FILTER (WHERE NOT a.used_ai) AS ordinary,
               count(*) FILTER (WHERE a.used_ai IS NULL) AS unknown
        FROM track_versions v JOIN live_uploads u USING(track_version_id,track_id,owner_id)
        LEFT JOIN zrd_extensions.track_ai a USING(upload_id,track_version_id)
        WHERE u.status='approved' AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
          AND NOT EXISTS (SELECT FROM track_versions n WHERE n.track_id=v.track_id
                AND n.approved_at IS NOT NULL AND n.version_no>v.version_no)
    """)).mappings().one())


def _alternative(db, version):
    return db.scalar(text("""
        SELECT EXISTS(
            SELECT FROM track_versions v JOIN tracks t ON t.id=v.track_id
            JOIN live_uploads u ON u.track_version_id=v.track_version_id
            WHERE v.track_version_id<>:v AND v.approved_at IS NOT NULL AND t.visible
              AND v.broadcast_allowed AND v.withdrawn_at IS NULL
              AND u.status='approved' AND u.rights_music AND u.rights_radio
              AND NOT EXISTS (SELECT FROM track_versions later WHERE later.track_id=v.track_id
                   AND later.approved_at IS NOT NULL AND later.version_no>v.version_no)
              AND NOT EXISTS (SELECT FROM zrd_extensions.track_ai ai
                   WHERE ai.track_version_id=v.track_version_id AND ai.used_ai)
        )
    """), {"v":version})


def _moderate(db, user, key, body):
    from .uploads import _check_queue, _queued_for_author
    version = db.scalar(text("SELECT track_version_id FROM zrd_extensions.ai_reviews WHERE id=:id"),
                        {"id":key})
    row = _locked(db,version)
    if row.owner_id == user.id:
        raise HTTPException(403,"forbidden")
    req = db.execute(text("""
        SELECT *,available_at<=clock_timestamp() AS elapsed FROM zrd_extensions.ai_reviews
        WHERE id=:id FOR UPDATE
    """), {"id":key}).one()
    if req.status not in {"pending","draining"}:
        if req.status==body.decision:
            return req.status,False
        raise HTTPException(409,"reviewed")
    before = info(db,[version])[version]["used_ai"]
    allowed = broadcast(db,version,row.broadcast_allowed)
    target = req.used_ai
    args = dict(id=key,uid=user.id,v=version,u=row.upload_id,used=target,
                tools=req.ai_tools,origin=req.ai_origin,parts=req.ai_parts,reason=body.reason)
    # A legacy encoder can already hold one successor. Quarantine across a complete
    # pair of eight-minute recordings and the decoder's handoff grace period.
    if req.status=="pending" and body.decision=="approved" and bool(before)!=target:
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext('zrd.radio.ai-transition'))"))
        if target and allowed and not _alternative(db,version):
            raise HTTPException(409,"main_needs_music")
        db.execute(text("UPDATE track_versions SET broadcast_allowed=false WHERE track_version_id=:v"),args)
        db.execute(text("""
            UPDATE zrd_extensions.track_ai SET requested_broadcast=false WHERE track_version_id=:v
        """),args)
        db.execute(text("""
            UPDATE zrd_extensions.ai_reviews SET status='draining',reviewer_id=:uid,
               requested_broadcast=:allowed,available_at=clock_timestamp()+interval '17 minutes'
            WHERE id=:id
        """),{**args,"allowed":allowed})
        return "draining",True
    if req.status=="draining":
        if body.decision=="approved" and not req.elapsed:
            raise HTTPException(409,"ai_draining")
        allowed = req.requested_broadcast and not broadcast_rights.withdrawn(db,version)
    queue = _queued_for_author(db,row.owner_id) if allowed else None
    if body.decision=="approved":
        db.execute(text("""
            INSERT INTO zrd_extensions.track_ai(upload_id,track_version_id,used_ai,ai_tools,requested_broadcast,
                                                ai_origin,ai_parts)
                VALUES(:u,:v,:used,:tools,:flag,:origin,:parts)
            ON CONFLICT(upload_id) DO UPDATE SET used_ai=:used,ai_tools=:tools,ai_origin=:origin,ai_parts=:parts,
                requested_broadcast=:flag,changed_at=clock_timestamp()
        """),{**args,"flag":allowed})
    elif req.status=="draining":
        db.execute(text("""
            UPDATE zrd_extensions.track_ai SET requested_broadcast=:flag WHERE track_version_id=:v
        """),{**args,"flag":allowed})
    if body.decision=="approved" or req.status=="draining":
        effective = target if body.decision=="approved" else before
        db.execute(text("""
            UPDATE track_versions SET broadcast_allowed=:flag WHERE track_version_id=:v
        """), {**args,"flag":allowed and not effective})
        _check_queue(db,row.owner_id,queue)
    db.execute(text("""
        UPDATE zrd_extensions.ai_reviews SET status=:status,reason=:reason,reviewer_id=:uid,
               reviewed_at=clock_timestamp() WHERE id=:id
    """),{**args,"status":body.decision})
    return body.decision,True


def attach(api,connection,session,*,require_pair=False):
    from .studio import audit
    from .uploads import _require, _validate_session

    def check(db,user,review=False):
        _require(user,review=review)
        if not active(db):
            raise HTTPException(503,"ai_unavailable")

    @api.put("/music/versions/{version}/ai")
    def declare(version:str, body:Declaration, request:Request,user=Depends(session),db=Depends(connection)):
        check(db,user)
        row = _locked(db,version)
        if row.owner_id!=user.id:
            raise HTTPException(404,"track_missing")
        _validate_session(db,user)
        previous = pending(db,version)
        if previous:
            if any(getattr(previous,k)!=v for k,v in body.model_dump().items()):
                raise HTTPException(409,"ai_pending")
            return {"id":previous.id,"status":previous.status}
        if info(db,[version])[version]==body.model_dump():
            return {"status":"unchanged"}
        key = db.scalar(text("""
            INSERT INTO zrd_extensions.ai_reviews(owner_id,track_version_id,used_ai,ai_tools,ai_origin,ai_parts)
            VALUES(:uid,:v,:used_ai,:ai_tools,:ai_origin,:ai_parts) RETURNING id
        """),{**body.model_dump(),"v":version,"uid":user.id})
        audit(db,request,user,"music.ai_review",key,{"used_ai":body.used_ai})
        return {"id":key,"status":"pending"}

    @api.get("/moderation/ai")
    def requests(user=Depends(session),db=Depends(connection)):
        check(db,user,True)
        items = db.execute(published(db,"""
            SELECT r.id,r.track_version_id,r.status,r.used_ai,r.ai_tools,r.ai_origin,r.ai_parts,r.created_at,r.available_at,
                u.title,u.artist,r.owner_id=:uid AS self,a.used_ai AS previous
            FROM zrd_extensions.ai_reviews r JOIN live_uploads u USING(track_version_id)
            LEFT JOIN zrd_extensions.track_ai a USING(track_version_id)
            WHERE r.status IN ('pending','draining') ORDER BY r.created_at,r.id LIMIT 100
        """),{"uid":user.id}).mappings().all()
        return {"items":items,"population":population(db)}

    @api.post("/moderation/ai/{key}")
    def decision(key:UUID,body:Decision, request:Request,user=Depends(session),db=Depends(connection)):
        check(db,user,True)
        _validate_session(db,user)
        if require_pair and body.decision=="approved":
            require_compatible_slots()
        result,changed = _moderate(db,user,key,body)
        if changed:
            audit(db,request,user,"music.ai_"+result,key,{"decision":body.decision})
        return {"status":result}
