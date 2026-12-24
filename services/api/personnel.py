"""P1 staff authority. Owner succession and reassignment are intentionally absent."""

import json
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from . import directory
from .access import ROLES

# Neither the first review nor staff management can be delegated.
DELEGABLE = {"stations", "queue", "genres", "bindings", "statistics"}


class StaffChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(strict=True, gt=0, lt=2**63)
    reason: str = Field(min_length=1, max_length=400)


class Assignment(StaffChange):
    role: Literal["user", "moderator", "admin"]


class Grant(StaffChange):
    capability: str
    enable: bool = Field(strict=True)


def grants(db, uid):
    return set(db.scalars(text("""
        SELECT capability FROM role_grants
        WHERE grantee_id=:uid AND revoked_at IS NULL
    """), {"uid": uid})) & DELEGABLE


def effective(db, user):
    base = ROLES.get(user.role, set())
    return base | grants(db, user.id) if user.role in {"moderator", "admin"} else base


def attach(router, connection, session):
    def staff(actor=Depends(session)):
        if not actor.city_id or actor.role not in ("admin", "owner"):
            raise HTTPException(403, "forbidden")
        return actor

    @router.get("/me/capabilities")
    def mine(actor=Depends(session), db=Depends(connection)):
        if not actor.city_id:
            raise HTTPException(403, "city_required")
        return {"capabilities": sorted(effective(db, actor))}

    @router.get("/admin/users")
    def users(actor=Depends(staff), db=Depends(connection), after: UUID | None = None):
        return directory.users(db, actor, directory.DirectoryQuery(), DELEGABLE, legacy=True, after=after)

    @router.post("/admin/users/search")
    def search(body: directory.DirectoryQuery, actor=Depends(staff), db=Depends(connection)):
        # Send staff queries in JSON instead of request URLs copied into access logs.
        return directory.users(db, actor, body, DELEGABLE)

    @router.get("/admin/users/{uid}/history")
    def role_history(uid: UUID, page: int = Query(1,ge=1,lt=2**31),
                     actor=Depends(staff), db=Depends(connection)):
        return directory.history(db, actor, uid, page, DELEGABLE)

    def target(db, actor, uid, body):
        if uid == actor.id or not body.reason.strip() or "\x00" in body.reason:
            raise HTTPException(403, "forbidden")
        # Reject peers before acquiring a write lock, even on crafted concurrent requests.
        row = db.execute(text("""
            SELECT id, role, access_revision FROM users
            WHERE id=:uid AND role<>'owner' AND (:is_owner OR role<>'admin') FOR UPDATE
        """), {"uid": uid, "is_owner": actor.role == "owner"}).first()
        if row is None:
            raise HTTPException(403, "forbidden")
        if body.expected_revision != row.access_revision:
            raise HTTPException(409, "stale_revision")
        return row

    def record(db, request, actor, uid, body, action, changes):
        revision = db.scalar(text("""
            UPDATE users SET access_revision=access_revision+1 WHERE id=:uid RETURNING access_revision
        """), {"uid": uid})
        db.execute(text("DELETE FROM sessions WHERE user_id=:uid"), {"uid": uid})
        db.execute(text("""
            INSERT INTO audit_log(actor_id,action,target_id,diff,reason,request_id)
            VALUES (:actor,:action,:uid,CAST(:diff AS jsonb),:reason,:rid)
        """), dict(actor=actor.id, action=action, uid=uid, diff=json.dumps(changes),
                   reason=body.reason.strip(), rid=request.state.rid))
        return {"access_revision": revision}

    @router.post("/admin/users/{uid}/role")
    def assign(uid: UUID, body: Assignment, request: Request,
               actor=Depends(staff), db=Depends(connection)):
        if body.role == "admin" and actor.role != "owner":
            raise HTTPException(403, "forbidden")
        row = target(db, actor, uid, body)
        if row.role == body.role:
            raise HTTPException(409, "no_changes")
        before = sorted(grants(db, uid))
        db.execute(text("UPDATE users SET role=:role WHERE id=:uid"), {"role": body.role, "uid": uid})
        db.execute(text("""
            UPDATE role_grants SET revoked_at=now() WHERE grantee_id=:uid AND revoked_at IS NULL
        """), {"uid": uid})
        return record(db, request, actor, uid, body, "role.changed",
                      {"role": [row.role, body.role], "grants": [before, []]})

    @router.post("/admin/users/{uid}/grants")
    def delegate(uid: UUID, body: Grant, request: Request,
                 actor=Depends(staff), db=Depends(connection)):
        if actor.role != "owner" or body.capability not in DELEGABLE:
            raise HTTPException(403, "forbidden")
        row = target(db, actor, uid, body)
        if row.role != "moderator":
            raise HTTPException(403, "forbidden")
        if (body.capability in grants(db, uid)) == body.enable:
            raise HTTPException(409, "no_changes")
        args = dict(uid=uid, actor=actor.id, cap=body.capability)
        if body.enable:
            db.execute(text("""
                INSERT INTO role_grants(grantee_id,granted_by_owner,capability)
                VALUES (:uid,:actor,:cap)
            """), args)
        else:
            db.execute(text("""
                UPDATE role_grants SET revoked_at=now() WHERE capability=:cap
                AND grantee_id=:uid AND revoked_at IS NULL
            """), args)
        return record(db, request, actor, uid, body, "grant.changed",
                      {body.capability: [not body.enable, body.enable]})

    @router.get("/admin/audit")
    def audit(actor=Depends(staff), db=Depends(connection), offset: int = 0):
        if actor.role != "owner" or offset < 0:
            raise HTTPException(403, "forbidden")
        rows = db.execute(text("""
            SELECT id, actor_id, action, target_id, diff, reason, request_id, created_at
            FROM audit_log ORDER BY created_at DESC,id DESC LIMIT 50 OFFSET :offset
        """), {"offset": offset}).mappings()
        return {"items": [dict(row) for row in rows]}
