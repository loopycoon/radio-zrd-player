"""A pending Telegram identity is never an app session. Rechecks use a single opaque handle."""

import hmac
import math
import secrets
from base64 import urlsafe_b64encode

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from services.bot.membership import MembershipUnavailable, membership_phase

from . import directory
from .auth import SESSION_TTL, digest
from .beta_channel_policy import beta_check_args
from .membership_observation import remember_verified_subject
from .settings import InitialRoles, current, valid_invite
from .testers import admitted, group_beta, profile


class Recheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    check_token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class FirstLogin:
    """Only staging may initialize roles, and only on a newly inserted account."""

    def __init__(self, roles: InitialRoles, token: str, *, main_group=None):
        self.main_group = main_group
        self.roles = roles
        context = f"zrd/first-login/v1:{roles.owner}:{roles.admin}".encode()
        self._key = hmac.digest(token.encode(), context, "sha256")

    def sign(self, uid, nonce):
        # A previous deployment's unbound challenge or a swapped identity cannot mint a role.
        # Preserve the client's opaque 43-character check_token contract.
        tag = hmac.digest(self._key, f"{uid}:{nonce}".encode(), "sha256")
        return nonce + urlsafe_b64encode(tag).decode("ascii")[:21]

    def create(self, db, uid, request_id):
        if not self.roles.consistent(db):
            raise HTTPException(403, "forbidden")
        if uid not in (self.roles.owner, self.roles.admin):
            # pending() already rechecked the individual grant or group mode.
            # Create an ordinary account only after successful verification.
            db.execute(text("INSERT INTO users(telegram_id) VALUES (:uid) ON CONFLICT DO NOTHING"),
                       {"uid": uid})
            return
        role = "owner" if uid == self.roles.owner else "admin"
        created = db.scalar(text("""
            INSERT INTO users(telegram_id,role) VALUES (:uid,:role)
            ON CONFLICT DO NOTHING RETURNING id
        """), {"uid": uid, "role": role})
        if created is not None:
            db.execute(text("""
                INSERT INTO audit_log(actor_id,action,target_id,diff,reason,request_id)
                VALUES (:id,'role.initial',:id,
                        jsonb_build_object('role',jsonb_build_array(NULL,CAST(:role AS text))),
                        'Первый подтверждённый вход в закрытый тест',:rid)
            """), {"id": created, "role": role, "rid": request_id})


def reserve(db, identity, first_login=None):
    db.execute(text("DELETE FROM membership_checks WHERE expires_at<=clock_timestamp()"))
    if first_login is not None:
        handle = first_login.sign(identity.telegram_id, secrets.token_urlsafe(16))
    else:
        handle = secrets.token_urlsafe(32)
    db.execute(text("""
        INSERT INTO membership_checks(digest,telegram_id,expires_at)
        VALUES (:digest,:uid,clock_timestamp()+make_interval(secs=>:ttl))
    """), {"digest": digest(handle), "uid": identity.telegram_id, "ttl": SESSION_TTL})
    directory.remember(db, identity, digest(handle))
    return handle


def wait_for_membership(handle, policy, result=None, retry=None):
    channel = policy.get("kind") == "channel"
    return {
        "membership_required": True, "check_token": handle,
        "membership_state": "missing" if result is not None else "unavailable",
        "retry_after": retry,
        "communities": [
            {
                "label": "Канал RADIO ZRD" if channel else
                ("Основная группа" if len(policy["chat_ids"]) == 1 else f"Сообщество {i+1}"),
                "invite_url": policy["invite_urls"][i] or None,
                "member": result[i] if result is not None else None,
                **({"kind": "channel"} if channel else {}),
            }
            for i in range(len(policy["chat_ids"]))
        ],
    }


def require_entry(db, telegram_id, closed_ids, first_login, *, reserve=False):
    if not admitted(db, telegram_id, closed_ids, first_login, reserve=reserve):
        raise HTTPException(403, "forbidden")


def pending(db, args, closed_ids, first_login, handle):
    item = db.execute(text("""
        SELECT telegram_id, extract(epoch FROM retry_at-clock_timestamp()) AS retry
        FROM membership_checks WHERE digest=:hash AND expires_at>clock_timestamp()
        FOR UPDATE
    """), args).first()
    if not item:
        raise HTTPException(401, "invalid_session")
    require_entry(db, item.telegram_id, closed_ids, first_login)
    if first_login is not None and not hmac.compare_digest(
            handle, first_login.sign(item.telegram_id, handle[:22])):
        raise HTTPException(401, "invalid_session")
    return item


def verify(engine, verifier, handle, response, *, closed_ids=None, first_login=None, request_id=None):
    def required(policy):
        if (first_login and closed_ids == frozenset((first_login.roles.owner, first_login.roles.admin))
                and first_login.main_group == policy["chat_ids"][0]):
            try:
                chats, channel = beta_check_args(policy, first_login.main_group)
            except ValueError:
                raise HTTPException(503, "membership_unavailable") from None
            if channel is not None:
                return {"chat_ids": [channel.chat_id], "invite_urls": [channel.invite_url],
                        "kind": "channel"}, chats
            invite = policy["invite_urls"][0]
            binding = policy.get("primary_invite_sha256")
            if binding is not None and (not isinstance(binding, str)
                                        or not hmac.compare_digest(binding, digest(invite))):
                invite = ""
            return {"chat_ids": policy["chat_ids"][:1], "invite_urls": [invite]}, chats
        if "beta_channel" in policy:
            raise HTTPException(503, "membership_unavailable")
        return policy, tuple(policy["chat_ids"])

    args = {"hash": digest(handle)}
    membership_phase(phase="challenge_lookup")
    with engine.begin() as db:
        item = pending(db, args, closed_ids, first_login, handle)
        remember_verified_subject(item.telegram_id)
        membership_phase(challenge="valid", audience=("staff" if first_login
                         and item.telegram_id in (first_login.roles.owner, first_login.roles.admin)
                         else "user"))
        policy, chats = required(current(db).settings["membership"])
        if item.retry and item.retry > 0:
            membership_phase(phase="retry_wait", retry_after=math.ceil(item.retry))
            return wait_for_membership(handle, policy, retry=math.ceil(item.retry))
        # Lease prevents overlapping network calls. No database connection is held for Telegram.
        db.execute(text("""
            UPDATE membership_checks SET retry_at=clock_timestamp()+interval '15 seconds'
            WHERE digest=:hash
        """), args)
    membership_phase(phase="telegram", group=chats[0])
    result, retry, invite = None, None, None
    try:
        outcome = ((verifier.check_first(item.telegram_id, chats),)
                   if len(policy["chat_ids"]) == 1 else verifier.check(item.telegram_id, chats))
        if (isinstance(outcome, tuple) and len(outcome) == len(policy['chat_ids'])
                and all(type(status) is bool for status in outcome)):
            result = outcome
    except MembershipUnavailable as exc:
        retry = exc.retry_after
    if result == (False,) and first_login and not policy.get("kind") and not policy["invite_urls"][0]:
        # A first-group-only installation can have no stored invite. Resolve the
        # exact chat without holding any DB lock and never save the response.
        try:
            lookup = getattr(verifier, "group_invite", None)
            candidate = lookup(chats[0]) if lookup else None
            if valid_invite(candidate):
                invite = candidate
        except MembershipUnavailable:
            pass
    with engine.begin() as db:
        # Serialize grant changes with credential issuance. Read the pending
        # row only after acquiring the audience lock to avoid inverted locks.
        group_beta(db, first_login, lock=True)
        verified = pending(db, args, closed_ids, first_login, handle)
        active, active_chats = required(current(db, lock=first_login is not None).settings["membership"])
        if active != policy or active_chats != chats or verified.telegram_id != item.telegram_id:
            result = None
        if not result or not all(result):
            membership_phase(phase="missing" if result is not None else "unavailable")
            if result is not None:
                directory.record_membership(db, verified.telegram_id, False)
            response.delete_cookie("__Secure-zrd-radio", path="/radio/", secure=True,
                                   httponly=True, samesite="none")
            from .studio import active as has_studio
            if has_studio(db):
                response.delete_cookie("__Secure-zrd-radio", path="/api/v1/radio/", secure=True,
                                       httponly=True, samesite="none")
            delay = min(SESSION_TTL, retry) if type(retry) is int and retry > 0 else None
            db.execute(text("""
                UPDATE membership_checks SET retry_at=clock_timestamp()+make_interval(secs=>:wait)
                WHERE digest=:hash
            """), {**args, "wait": delay or 0})
            if result == (False,) and invite:
                active = {**active, "invite_urls": [invite]}
            return wait_for_membership(handle, active, result, delay)
        membership_phase(phase="issuing_session")
        db.execute(text("DELETE FROM membership_checks WHERE digest=:hash"), args)
        user_params = {"uid": verified.telegram_id}
        if first_login is not None:
            first_login.create(db, verified.telegram_id, request_id)
        else:
            db.execute(text("INSERT INTO users(telegram_id) VALUES (:uid) ON CONFLICT DO NOTHING"),
                       user_params)
        # Keep role changes and session revocation ordered with this login transaction.
        user = db.execute(text("""
            SELECT id, role, city_id FROM users WHERE telegram_id=:uid FOR SHARE
        """), user_params).first()
        if user is None or (first_login is not None and (
                (user.role == "owner") != (verified.telegram_id == first_login.roles.owner))):
            raise HTTPException(403, "forbidden")
        directory.record_membership(db, verified.telegram_id, True, challenge=args["hash"])
        from .analytics import visit
        visit(db, user.id)
        token = secrets.token_urlsafe(32)
        radio = secrets.token_urlsafe(32)
        db.execute(text("""
            INSERT INTO sessions(digest,user_id,expires_at,membership_verified,radio_digest)
            VALUES (:hash,:user_id,clock_timestamp()+make_interval(secs=>:ttl),true,:radio)
        """), {"hash": digest(token), "user_id": user.id, "ttl": SESSION_TTL,
               "radio": digest(radio)})
        response.set_cookie("__Secure-zrd-radio", radio, secure=True, httponly=True, samesite="none",
                            path="/radio/", max_age=SESSION_TTL)
        from .studio import active as has_studio
        if has_studio(db):
            response.set_cookie("__Secure-zrd-radio", radio, secure=True, httponly=True,
                                samesite="none", path="/api/v1/radio/", max_age=SESSION_TTL)
        membership_phase(phase="session_issued")
        return {"access_token": token, "account_id": user.id, "me": profile(db, user, first_login)}
