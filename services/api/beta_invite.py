"""One-time repair for the Owner-approved beta invitation, via the SSH loopback only."""

from hashlib import sha256
from hmac import compare_digest
import os
import re

import anyio
from fastapi import Depends, HTTPException, Request
from sqlalchemy import text

from services.bot.menu import GROUP
from .settings import current, revise, valid_invite

REASON = "Восстановление ранее согласованного приглашения основной группы"
HOSTS = {"127.0.0.1:18781", "127.0.0.1:18782"}
PROXY_HEADERS = {"x-real-ip", "x-forwarded-for", "x-forwarded-proto", "forwarded"}
PATH = "/_maintenance/beta-invite"


def attach(app, connection, roles, main_group):
    if roles is None or main_group != GROUP:
        return

    async def read_bounded(request, size):
        data = bytearray()
        async for part in request.stream():
            if len(data) + len(part) > size:
                raise HTTPException(413, "too_large")
            data.extend(part)
        return data

    @app.post(PATH, include_in_schema=False)
    def bind(request: Request, db=Depends(connection)):
        if request.headers.get("host") not in HOSTS or PROXY_HEADERS.intersection(request.headers):
            raise HTTPException(404, "not_found")
        size = request.headers.get("content-length", "")
        if not re.fullmatch(r"[1-9][0-9]{0,2}", size) or int(size) > 258:
            raise HTTPException(413, "too_large")
        data = anyio.from_thread.run(read_bounded, request, int(size))
        try:
            candidate = data.decode("ascii").rstrip("\r\n")
        except UnicodeDecodeError:
            raise HTTPException(422, "invite_mismatch") from None
        expected = os.getenv("TELEGRAM_MAIN_INVITE_SHA256", "")
        if (not candidate.startswith("https://t.me/+") or not valid_invite(candidate)
                or not re.fullmatch(r"[a-f0-9]{64}", expected)
                or not compare_digest(sha256(candidate.encode()).hexdigest(), expected)):
            raise HTTPException(422, "invite_mismatch")

        approved = db.scalar(text("""
            SELECT revision=2 AND chat_id=:chat AND operator_group_id=chat_id
                AND operator_approved_at IS NOT NULL
            FROM beta_access WHERE singleton FOR SHARE
        """), {"chat": GROUP})
        if approved is not True:
            raise HTTPException(409, "group_unavailable")
        row = current(db, lock=True)
        policy = row.settings["membership"]
        if policy["chat_ids"][0] != GROUP:
            raise HTTPException(409, "group_unavailable")
        assigned, second = policy["invite_urls"]
        if assigned == candidate:
            return {"invite": "already_bound", "revision": row.revision}
        if assigned or db.scalar(text("""
            SELECT EXISTS(SELECT FROM config_versions WHERE change_reason=:reason)
        """), {"reason": REASON}):
            raise HTTPException(409, "invite_already_configured")
        actor = db.scalar(text("""
            SELECT id FROM users WHERE telegram_id=:uid AND role='owner'
        """), {"uid": roles.owner})
        if actor is None:
            raise HTTPException(403, "forbidden")

        def confirm(chats, urls):
            if chats != tuple(policy["chat_ids"]) or urls != (candidate, second):
                raise HTTPException(422, "invite_mismatch")

        result = revise(db, actor, request.state.rid, row.revision, REASON,
                        patch={"membership.invite_urls.0": candidate}, confirm_links=confirm)
        return {"invite": "bound", "revision": result["revision"]}
