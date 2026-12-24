"""Repair the misbound beta invitation using metadata for the exact required supergroup."""

from hashlib import sha256
from hmac import compare_digest
import os
import re

from fastapi import Depends, HTTPException, Request
from sqlalchemy import text

from services.bot.membership import InviteMismatch, MembershipClient, MembershipUnavailable
from services.bot.menu import GROUP
from services.bot.storage import BotAPI, StorageError
from .beta_invite import HOSTS, PROXY_HEADERS
from .settings import current, revise, valid_invite

PATH = "/_maintenance/beta-invite/repair"
REASON = "Исправление приглашения в подтверждённую основную супергруппу"


def approved(db, *, lock=False):
    query = """
        SELECT chat_id=:chat AND operator_group_id=chat_id AND operator_approved_at IS NOT NULL
        FROM beta_access WHERE singleton
    """
    if lock:
        query += " FOR SHARE"
    return db.scalar(text(query), {"chat": GROUP}) is True


def find_destination(token, groups, old_digest):
    try:
        with BotAPI(token) as bot:
            bot.identity("radio_zrd_example_bot")
            chat, member = bot.chat_info(GROUP)
        if chat.get("id") != GROUP or chat.get("type") != "supergroup":
            raise HTTPException(409, "group_unavailable")
        if member.get("status") != "administrator":
            raise HTTPException(409, "group_unavailable")
    except StorageError:
        raise HTTPException(503, "invite_unverified") from None

    names = [chat.get("username")]
    if isinstance(chat.get("active_usernames"), list):
        names.extend(chat["active_usernames"][:5])
    candidates = [("public", "https://t.me/" + name) for name in names
                  if isinstance(name, str) and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{4,31}", name)]
    private = chat.get("invite_link")
    if private and valid_invite(private):
        candidates.append(("primary", private))

    attempted = False
    for mode, candidate in candidates:
        if not valid_invite(candidate) or compare_digest(sha256(candidate.encode()).hexdigest(), old_digest):
            continue
        attempted = True
        try:
            if MembershipClient(token).verify_links(groups, (candidate, "")) is True:
                return candidate, mode
        except InviteMismatch:
            raise HTTPException(409, "invite_mismatch") from None
        except MembershipUnavailable:
            continue
    if attempted:
        # Keep the existing revision if Telegram failed while verifying an alternative.
        raise HTTPException(503, "invite_unverified")
    return "", "correct_invite_needed"


def attach(app, connection, roles, main_group, token):
    if roles is None or main_group != GROUP:
        return

    def require_loopback(request):
        if request.headers.get("host") not in HOSTS or PROXY_HEADERS.intersection(request.headers):
            raise HTTPException(404, "not_found")

    @app.get(PATH, include_in_schema=False)
    def probe(request: Request, db=Depends(connection)):
        require_loopback(request)
        digest = os.getenv("TELEGRAM_MAIN_INVITE_SHA256", "")
        if not re.fullmatch(r"[a-f0-9]{64}", digest) or not approved(db):
            raise HTTPException(409, "group_unavailable")
        groups = tuple(current(db).settings["membership"]["chat_ids"])
        if groups[0] != GROUP:
            raise HTTPException(409, "group_unavailable")
        db.commit()
        _, mode = find_destination(token, groups, digest)
        return {"group": GROUP, "type": "supergroup", "replacement": mode}

    @app.post(PATH, include_in_schema=False)
    def repair(request: Request, db=Depends(connection)):
        require_loopback(request)
        digest = os.getenv("TELEGRAM_MAIN_INVITE_SHA256", "")
        if not re.fullmatch(r"[a-f0-9]{64}", digest) or not approved(db):
            raise HTTPException(409, "group_unavailable")
        before = current(db)
        policy = before.settings["membership"]
        groups = tuple(policy["chat_ids"])
        if groups[0] != GROUP:
            raise HTTPException(409, "group_unavailable")
        old, second = policy["invite_urls"]
        if old and not compare_digest(sha256(old.encode()).hexdigest(), digest):
            return {"invite": "already_changed", "revision": before.revision}
        engine = db.engine
        db.commit()
        candidate, mode = find_destination(token, groups, digest)
        if not candidate:
            raise HTTPException(409, "invite_unverified")
        with engine.begin() as writer:
            if not approved(writer, lock=True) or current(writer, lock=True).revision != before.revision:
                raise HTTPException(409, "stale_revision")
            actor = writer.scalar(text("""
                SELECT id FROM users WHERE telegram_id=:uid AND role='owner'
            """), {"uid": roles.owner})
            if actor is None:
                raise HTTPException(403, "forbidden")

            def confirm(chats, urls):
                if chats != groups or urls != (candidate, second):
                    raise HTTPException(422, "invite_mismatch")

            result = revise(writer, actor, request.state.rid, before.revision, REASON,
                            patch={"membership.invite_urls.0": candidate}, confirm_links=confirm)
        return {"invite": mode, "revision": result["revision"]}
