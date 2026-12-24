"""Owner-approved audiences for a Telegram launch. Admission never grants a staff role."""

import re

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from .beta_channel_policy import beta_channel
from .settings import current


class Admission(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    telegram_id: str


class GroupBeta(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool
    expected_revision: int = Field(gt=0, lt=2**63)


def _mode(db, *, write=False):
    lock = " FOR UPDATE" if write else " FOR SHARE"
    return db.execute(text("SELECT id,chat_id,revision FROM beta_access" + lock)).one()


def group_beta(db, first_login, *, lock=False):
    if first_login is None or type(first_login.main_group) is not int:
        return False
    # Bind approval to the verified operator group and the first configured chat.
    # Lock only for short transactions, never while awaiting Telegram.
    query = """
        SELECT b.chat_id=:approved AND
               v.settings #>> '{membership,chat_ids,0}' = CAST(b.chat_id AS text)
        FROM beta_access b CROSS JOIN config_head h JOIN config_versions v ON v.id=h.current_id
    """
    if lock:
        query += " FOR SHARE OF b"
    return db.scalar(text(query), {"approved": first_login.main_group}) is True


def profile(db, user, first_login):
    from .profession import card_ready
    data = {"role": user.role, "city_id": user.city_id}
    ready = card_ready(db,user)
    if ready is not None:
        data["profile_ready"] = ready
    if group_beta(db, first_login):
        data["group_beta"] = True
    return data


def admitted(db, uid, closed_ids, first_login, *, reserve=False):
    if closed_ids is None or uid in closed_ids:
        return True
    if first_login is None:
        return False
    if group_beta(db, first_login, lock=reserve):
        return True
    # Lock the grant until the initial challenge is committed. A concurrent
    # revocation must see this challenge and invalidate it before returning.
    query = "SELECT true FROM closed_testers WHERE telegram_id=:uid AND revoked_at IS NULL"
    if reserve:
        query += " FOR SHARE"
    return bool(db.scalar(text(query), {"uid": uid}))


def _id(value, roles):
    if not re.fullmatch("[1-9][0-9]{0,15}", value) or int(value) >= 2**52:
        raise HTTPException(422, "invalid_telegram_id")
    uid = int(value)
    if uid in (roles.owner, roles.admin):
        raise HTTPException(409, "tester_protected")
    return uid


def _record(db, actor, request, uid, grant, enabled, group_open):
    # Verification locks the pending row even while issuing a session. Delete
    # challenges first, then invalidate any session that committed in the race.
    # A new grant also requires a fresh signed launch, never prior credentials.
    if not group_open:
        db.execute(text("DELETE FROM membership_checks WHERE telegram_id=:uid"), {"uid": uid})
        account = db.scalar(text("SELECT id FROM users WHERE telegram_id=:uid FOR UPDATE"), {"uid": uid})
        if account is not None:
            db.execute(text("DELETE FROM sessions WHERE user_id=:id"), {"id": account})
    db.execute(text("""
        INSERT INTO audit_log(actor_id,action,target_id,diff,reason,request_id)
        VALUES (:actor,:action,:grant,jsonb_build_object('active',
                jsonb_build_array(NOT :enabled,:enabled)),:reason,:rid)
    """), dict(actor=actor.id, action="tester.granted" if enabled else "tester.revoked",
               grant=grant, enabled=enabled, reason="Доступ к закрытому тестированию",
               rid=request.state.rid))
    return {"telegram_id": str(uid)}


def _close_group(db, roles):
    # Keep both initial accounts and the current individual list. Cancel even
    # pending challenges so that a later reopening cannot revive credentials.
    pair = {"owner": roles.owner, "admin": roles.admin}
    db.execute(text("""
        DELETE FROM membership_checks m WHERE m.telegram_id NOT IN (:owner,:admin)
        AND NOT EXISTS (SELECT FROM closed_testers t
                        WHERE t.telegram_id=m.telegram_id AND t.revoked_at IS NULL)
    """), pair)
    db.execute(text("""
        DELETE FROM sessions s USING users u WHERE s.user_id=u.id
        AND u.telegram_id NOT IN (:owner,:admin)
        AND NOT EXISTS (SELECT FROM closed_testers t
                        WHERE t.telegram_id=u.telegram_id AND t.revoked_at IS NULL)
    """), pair)


def attach_testers(api, connection, owner, first_login):
    roles = first_login.roles

    def manager(actor=Depends(owner)):
        if actor.telegram_id != roles.owner or actor.role != "owner":
            raise HTTPException(403, "forbidden")
        return actor

    @api.get("/admin/testers")
    def testers(actor=Depends(manager), db=Depends(connection)):
        mode = _mode(db)
        ids = db.scalars(text("""
            SELECT telegram_id FROM closed_testers WHERE revoked_at IS NULL
            ORDER BY granted_at,id
        """))
        try:
            channel = beta_channel(current(db).settings["membership"])
        except ValueError:
            raise HTTPException(503, "membership_unavailable") from None
        return {**({"subscription_channel": channel.chat_id} if channel else {}),
                "items": [{"telegram_id": str(uid)} for uid in ids],
                "group_beta": group_beta(db, first_login), "revision": mode.revision}

    @api.post("/admin/testers/group-beta")
    def audience(body: GroupBeta, request: Request, actor=Depends(manager), db=Depends(connection)):
        mode = _mode(db, write=True)
        if body.expected_revision != mode.revision:
            raise HTTPException(409, "stale_revision")
        previous = mode.chat_id is not None
        if body.enabled == previous:
            raise HTTPException(409, "no_changes")
        if body.enabled:
            configured = current(db, lock=True).settings["membership"]["chat_ids"][0]
            if type(first_login.main_group) is not int or first_login.main_group != configured:
                raise HTTPException(409, "group_unavailable")
        else:
            _close_group(db, roles)
        revision = db.scalar(text("""
            UPDATE beta_access SET chat_id=:chat,revision=revision+1 RETURNING revision
        """), {"chat": first_login.main_group if body.enabled else None})
        db.execute(text("""
            INSERT INTO audit_log(actor_id,action,target_id,diff,reason,request_id)
            VALUES (:actor,'beta.changed',:id,jsonb_build_object(
                'group_beta',jsonb_build_array(CAST(:old AS boolean),CAST(:new AS boolean)),
                'revision',jsonb_build_array(CAST(:before AS bigint),CAST(:after AS bigint))),
                'Изменение доступа к радио для основной группы',:rid)
        """), dict(actor=actor.id, id=mode.id, old=previous, new=body.enabled,
                   before=mode.revision, after=revision, rid=request.state.rid))
        return {"group_beta": body.enabled, "revision": revision}

    @api.post("/admin/testers")
    def grant(body: Admission, request: Request, actor=Depends(manager), db=Depends(connection)):
        uid = _id(body.telegram_id, roles)
        _mode(db, write=True)
        entry = db.scalar(text("""
            INSERT INTO closed_testers(telegram_id,granted_by) VALUES (:uid,:actor)
            ON CONFLICT DO NOTHING RETURNING id
        """), {"uid": uid, "actor": actor.id})
        if entry is None:
            raise HTTPException(409, "tester_exists")
        return _record(db, actor, request, uid, entry, True, group_beta(db, first_login))

    @api.delete("/admin/testers/{telegram_id}")
    def revoke(telegram_id: str, request: Request, actor=Depends(manager), db=Depends(connection)):
        uid = _id(telegram_id, roles)
        _mode(db, write=True)
        entry = db.scalar(text("""
            UPDATE closed_testers SET revoked_at=clock_timestamp()
            WHERE telegram_id=:uid AND revoked_at IS NULL RETURNING id
        """), {"uid": uid})
        if entry is None:
            raise HTTPException(404, "tester_not_found")
        return _record(db, actor, request, uid, entry, False, group_beta(db, first_login))
