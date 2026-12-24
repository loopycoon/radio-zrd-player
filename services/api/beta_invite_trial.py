"""Verify the admission channel and pin its invitation without touching forum settings."""

from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest
import json
import os
import re
from threading import Lock
from time import monotonic, time
from uuid import UUID

import anyio
from fastapi import Depends, HTTPException, Request
from sqlalchemy import text

from services.bot.membership import MembershipUnavailable
from services.bot.menu import GROUP, inspect_default
from services.bot.storage import BotAPI, StorageError
from .beta_channel_policy import BETA_CHANNEL_ID, beta_check_args
from .beta_join_target import approved
from .membership_observation import local_operator
from .settings import current, revise, valid_invite

PATH = "/_maintenance/beta-channel"
REASON = "Канал обязательной подписки утверждён Owner и подтверждён в Telegram"


@dataclass(repr=False)
class Proposal:
    url: str = field(repr=False)
    sha: str
    revision: int
    expires: float
    uid: int | None = field(default=None, repr=False)
    bot_verified: bool = False


def invite_key(url):
    if not isinstance(url, str):
        return None
    match = re.fullmatch(r"https://t\.me/(?:\+|joinchat/)([A-Za-z0-9_-]+)", url)
    if match is None or not valid_invite(url):
        return None
    return match[1]


async def read_json(request):
    length = request.headers.get("content-length", "")
    if not length.isascii() or not length.isdecimal() or len(length) > 3 or int(length) > 512:
        raise HTTPException(413, "too_large")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > int(length):
            raise HTTPException(413, "too_large")
        raw.extend(chunk)
    try:
        args = json.loads(raw)
        if not isinstance(args, dict):
            raise ValueError
        return args
    except (ValueError, RecursionError):
        raise HTTPException(422, "invalid_body") from None


def read_proposal(args):
    try:
        if set(args) - {"invite", "support_code"}:
            raise ValueError
        url = args["invite"]
        support = args.get("support_code")
        code = str(UUID(support)) if support else None
        if not invite_key(url):
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise HTTPException(422, "invalid_body") from None
    return url, code


def cutover_receipt(args):
    # This optional module is written only into the one authorized release ZIP.
    try:
        from ._beta_channel_approval import APPROVAL
    except ModuleNotFoundError as exc:
        if exc.name != __package__ + "._beta_channel_approval":
            raise
        raise HTTPException(404, "not_found") from None
    if not APPROVAL["valid_from"] <= time() <= APPROVAL["valid_until"]:
        raise HTTPException(404, "not_found")
    try:
        if set(args) != {"nonce", "support_code", "probe_code"}:
            raise ValueError
        proof = str(UUID(args["support_code"])) + ":" + str(UUID(args["probe_code"]))
        nonce = args["nonce"]
        if not isinstance(nonce, str) or not re.fullmatch(r"[a-f0-9]{64}", nonce):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(404, "not_found") from None
    if (not compare_digest(sha256(nonce.encode()).hexdigest(), APPROVAL["nonce_sha256"])
            or not compare_digest(sha256(proof.encode()).hexdigest(), APPROVAL["proof_sha256"])):
        raise HTTPException(404, "not_found")
    return APPROVAL["revision"], proof.partition(":")[0]


class InviteTrial:
    def __init__(self, observations, verifier, token):
        self.observations = observations
        self.verifier = verifier
        self.token = token
        self.lock = Lock()
        self.pending = None

    def _active(self):
        if self.pending is not None and self.pending.expires <= monotonic():
            self.pending = None
        return self.pending

    def _channel(self):
        try:
            with BotAPI(self.token) as bot:
                bot.identity("radio_zrd_example_bot")
                chat, member = bot.chat_info(BETA_CHANNEL_ID)
        except StorageError:
            raise HTTPException(503, "channel_lookup_failed") from None
        if chat.get("id") != BETA_CHANNEL_ID or chat.get("type") != "channel":
            raise HTTPException(409, "channel_type_mismatch")
        status = member.get("status")
        if status != "administrator":
            raise HTTPException(409, "channel_bot_not_admin")
        return chat, member

    def _check(self, uid):
        try:
            return self.verifier.check_first(uid, (BETA_CHANNEL_ID, GROUP))
        except MembershipUnavailable:
            raise HTTPException(503, "check_communities") from None

    def attach(self, app, connection, roles):
        @app.get(PATH, include_in_schema=False)
        def status(request: Request, check_staff: bool = False, db=Depends(connection)):
            local_operator(request)
            policy = current(db).settings["membership"]
            db.commit()
            chat, member = self._channel()
            candidate = policy.get("beta_channel")
            old = (candidate["invite_url"] if isinstance(candidate, dict)
                   else policy["invite_urls"][0])
            key = invite_key(chat.get("invite_link"))
            result = {"chat_id": BETA_CHANNEL_ID, "type": "channel", "bot": "administrator",
                    "can_invite_users": member.get("can_invite_users") is True,
                    "primary_invite_available": bool(key),
                    "existing_invite_matches": bool(key and key == invite_key(old)),
                    "active": candidate is not None,
                    "sha256": candidate.get("sha256") if isinstance(candidate, dict) else None}
            # Read-only release check. Never accept a Telegram ID from the caller
            # or issue a session. Reuse the configured channel and real verifier.
            if check_staff:
                try:
                    _, target = beta_check_args(policy, GROUP)
                except (ValueError, KeyError, TypeError, IndexError):
                    target = None
                if target is None:
                    raise HTTPException(409, "channel_not_bound")
                result["subscribed"] = {"owner": self._check(roles.owner),
                                        "admin": self._check(roles.admin)}
                result["default_menu"] = inspect_default(self.token)
            return result

        @app.post(PATH + "/candidate", include_in_schema=False)
        def stage(request: Request, db=Depends(connection)):
            local_operator(request)
            url, code = read_proposal(anyio.from_thread.run(read_json, request))
            if not approved(db):
                raise HTTPException(409, "group_unavailable")
            row = current(db)
            db.commit()
            chat, _ = self._channel()
            matching = invite_key(chat.get("invite_link")) == invite_key(url)
            uid = self.observations.ordinary_subject(code) if code else None
            if not matching:
                if uid is None:
                    return {"candidate": "ordinary_support_code_required", "chat_id": BETA_CHANNEL_ID}
                if self._check(uid) is not False:
                    raise HTTPException(409, "invite_trial_needs_nonmember")
            proposal = Proposal(url, sha256(url.encode()).hexdigest(), row.revision, monotonic() + 600,
                                uid=uid, bot_verified=matching)
            with self.lock:
                if self._active() is not None and self.pending.sha != proposal.sha:
                    raise HTTPException(409, "invite_trial_in_progress")
                self.pending = proposal
            return {"candidate": "exact_bot_api_match" if matching else "subscriber_pending",
                    "chat_id": BETA_CHANNEL_ID, "sha256": proposal.sha}

        @app.get(PATH + "/candidate/{digest}", include_in_schema=False)
        def evidence(request: Request, digest: str):
            local_operator(request)
            with self.lock:
                proposal = self._active()
                if proposal is None or proposal.sha != digest:
                    raise HTTPException(404, "not_found")
            if proposal.bot_verified:
                return {"candidate": "exact_bot_api_match", "chat_id": BETA_CHANNEL_ID}
            return {"candidate": "subscriber_confirmed" if self._check(proposal.uid) is True
                    else "subscriber_pending", "chat_id": BETA_CHANNEL_ID}

        @app.post(PATH + "/activate-pinned", include_in_schema=False)
        def activate_pinned(request: Request, db=Depends(connection)):
            local_operator(request)
            revision, support_code = cutover_receipt(anyio.from_thread.run(read_json, request))
            pinned = os.getenv("TELEGRAM_MAIN_INVITE_SHA256", "")
            if not re.fullmatch(r"[a-f0-9]{64}", pinned):
                raise HTTPException(409, "invite_unverified")

            def validate_saved(row):
                policy = row.settings["membership"]
                url = policy["invite_urls"][0]
                if (policy["chat_ids"][0] != GROUP or not invite_key(url)
                        or not compare_digest(sha256(url.encode()).hexdigest(), pinned)):
                    raise HTTPException(409, "invite_unverified")
                return {"chat_id": BETA_CHANNEL_ID, "invite_url": url, "sha256": pinned}

            row = current(db)
            binding = validate_saved(row)
            active = row.settings["membership"].get("beta_channel")
            if active == binding:
                return {"invite": "already_bound", "chat_id": BETA_CHANNEL_ID,
                        "revision": row.revision, "sha256": pinned}
            if active is not None or row.revision != revision or not approved(db):
                raise HTTPException(409, "stale_revision")
            engine = db.engine
            db.commit()
            self._channel()
            with engine.begin() as writer:
                if not approved(writer, lock=True):
                    raise HTTPException(409, "group_unavailable")
                locked = current(writer, lock=True)
                if (locked.revision != revision or "beta_channel" in locked.settings["membership"]
                        or validate_saved(locked) != binding):
                    raise HTTPException(409, "stale_revision")
                actor = writer.scalar(text("""
                    SELECT id FROM users WHERE telegram_id=:uid AND role='owner'
                """), {"uid": roles.owner})
                if actor is None:
                    raise HTTPException(403, "forbidden")
                saved = revise(writer, actor, request.state.rid, revision,
                               REASON + ". Проверка " + support_code, beta_channel_binding=binding)
            return {"invite": "bound", "chat_id": BETA_CHANNEL_ID,
                    "revision": saved["revision"], "sha256": pinned}

        @app.post(PATH + "/commit/{digest}", include_in_schema=False)
        def commit(request: Request, digest: str, db=Depends(connection)):
            local_operator(request)
            row = current(db)
            existing = row.settings["membership"].get("beta_channel")
            if existing and existing["chat_id"] == BETA_CHANNEL_ID and existing["sha256"] == digest:
                return {"invite": "already_bound", "revision": row.revision, "sha256": digest}
            with self.lock:
                proposal = self._active()
                if proposal is None or not compare_digest(proposal.sha, digest):
                    raise HTTPException(409, "invite_unverified")
            if proposal.revision != row.revision or not approved(db):
                raise HTTPException(409, "stale_revision")
            engine = db.engine
            db.commit()
            chat, _ = self._channel()
            primary_matches = invite_key(chat.get("invite_link")) == invite_key(proposal.url)
            if not primary_matches and (proposal.uid is None or self._check(proposal.uid) is not True):
                raise HTTPException(409, "invite_unverified")
            binding = {"chat_id": BETA_CHANNEL_ID, "invite_url": proposal.url, "sha256": proposal.sha}
            with engine.begin() as writer:
                if (not approved(writer, lock=True)
                        or current(writer, lock=True).revision != proposal.revision):
                    raise HTTPException(409, "stale_revision")
                actor = writer.scalar(text("""
                    SELECT id FROM users WHERE telegram_id=:uid AND role='owner'
                """), {"uid": roles.owner})
                if actor is None:
                    raise HTTPException(403, "forbidden")
                updated = revise(writer, actor, request.state.rid, proposal.revision, REASON,
                                 beta_channel_binding=binding)
            with self.lock:
                if self.pending is proposal:
                    self.pending = None
            return {"invite": "bound", "revision": updated["revision"], "sha256": digest,
                    "chat_id": BETA_CHANNEL_ID}
