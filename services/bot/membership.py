"""Read-only membership and invite verification for two Telegram communities."""

import hashlib
import hmac
import json
import os
import re
from contextvars import ContextVar
from time import monotonic

import httpx

from .http_transport import telegram_http


membership_observation = ContextVar("membership_observation", default=None)


def membership_phase(**fields):
    trace = membership_observation.get()
    if trace is not None:
        trace.update(fields)


class MembershipUnavailable(Exception):
    def __init__(self, retry_after: int | None = None):
        super().__init__("membership_unavailable")
        self.retry_after = retry_after


class InviteMismatch(Exception):
    def __init__(self):
        super().__init__("invite_mismatch")


def _retry_after(data, header):
    parameters = data.get("parameters") if isinstance(data, dict) else None
    delay = parameters.get("retry_after") if isinstance(parameters, dict) else None
    if type(delay) is not int or not 0 < delay < 2**31:
        delay = None
    if re.fullmatch("[1-9][0-9]{0,8}", header):
        delay = max(int(header), delay or 0)
    return delay


def _response(response):
    if response.status_code not in (200, 429):
        # The low-level transport never follows a Location header.
        raise MembershipUnavailable()
    if response.headers.get("content-encoding", "identity") != "identity":
        raise MembershipUnavailable()
    raw = bytearray()
    for chunk in response.iter_bytes():
        if len(raw) + len(chunk) > 65536:
            raise MembershipUnavailable()
        raw.extend(chunk)
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        data = None
    if response.status_code == 429 or (isinstance(data, dict) and data.get("error_code") == 429):
        # The authentication request must never sleep or issue an immediate retry.
        raise MembershipUnavailable(_retry_after(data, response.headers.get("retry-after", "")))
    if (not isinstance(data, dict) or data.get("ok") is not True
            or not isinstance(data.get("result"), dict) or "error_code" in data):
        raise MembershipUnavailable()
    return data["result"]


def _request(transport, endpoint, deadline, data, *, receipt=None):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise MembershipUnavailable()
    request = httpx.Request(
        "POST", endpoint, data=data,
        headers={"Accept-Encoding": "identity"},
        # The Unix relay still has to negotiate the remote SOCKS and TLS hops.
        extensions={"timeout": httpx.Timeout(min(5.5, remaining)).as_dict()},
    )
    response = transport.handle_request(request)
    try:
        if receipt is not None:
            receipt["http"] = response.status_code
        result = _response(response)
    finally:
        response.close()
    if monotonic() >= deadline:
        raise MembershipUnavailable()
    return result


def _member(transport, endpoint, deadline, chat_id, uid, *, bot):
    trace = membership_observation.get()
    receipt = {"subject": "bot" if bot else "user"}
    if trace is not None:
        trace.setdefault("telegram", []).append(receipt)
    try:
        result = _request(transport, endpoint, deadline, {"chat_id": str(chat_id), "user_id": str(uid)},
                          receipt=receipt if trace is not None else None)
    except httpx.TimeoutException:
        receipt["status"] = "timeout"
        raise
    except (httpx.NetworkError, httpx.RemoteProtocolError, OSError):
        receipt["status"] = "transport_error"
        raise
    except MembershipUnavailable:
        receipt["status"] = "unavailable"
        raise
    user = result.get("user")
    if (not isinstance(user, dict) or type(user.get("id")) is not int or user["id"] != uid
            or user.get("is_bot") is not bot):
        receipt["identity_match"] = False
        raise MembershipUnavailable()
    receipt["identity_match"] = True
    status = result.get("status")
    if status in ("administrator", "creator", "member", "restricted",
                  "left", "kicked", "pending", "join_request"):
        receipt["status"] = status
        if status == "restricted" and type(result.get("is_member")) is bool:
            receipt["is_member"] = result["is_member"]
    else:
        receipt["status"] = "invalid_status"
    if status == "administrator":
        return True
    if status in ("creator", "member"):
        return not bot
    if status == "restricted" and type(result.get("is_member")) is bool:
        return not bot and result["is_member"]
    if status in ("left", "kicked", "pending", "join_request"):
        return False
    raise MembershipUnavailable()


def _public_name(url):
    if re.fullmatch(r"https://t\.me/(?:\+|joinchat/)[A-Za-z0-9_-]{1,256}", url):
        return None
    match = re.fullmatch(r"https://t\.me/([A-Za-z0-9_]{1,32})", url)
    if not match or match[1].lower() in {"c", "s", "joinchat", "proxy", "addlist", "share"}:
        raise MembershipUnavailable()
    return match[1]


def _confirm_chat(result, expected_id, name, url):
    chat_id = result.get("id")
    if type(chat_id) is not int or not 0 < abs(chat_id) < 2**52:
        raise MembershipUnavailable()
    if chat_id != expected_id:
        raise InviteMismatch()
    if result.get("type") not in ("supergroup", "channel"):
        raise MembershipUnavailable()
    if name is None:
        # A different primary link proves nothing about secondary invite links.
        if result.get("invite_link") != url:
            raise MembershipUnavailable()
        return
    aliases = result.get("active_usernames", [])
    if not isinstance(aliases, list):
        raise MembershipUnavailable()
    names = [*aliases]
    if "username" in result:
        names.append(result["username"])
    if any(not isinstance(item, str) or not item.isascii() for item in names):
        raise MembershipUnavailable()
    if not any(item.casefold() == name.casefold() for item in names):
        raise MembershipUnavailable()


def invite_state(result, chat_id):
    """Compare only in memory. Never return a URL, token or fingerprint to diagnostics."""
    if type(result.get("id")) is not int or result["id"] != chat_id:
        return "wrong_chat"
    if result.get("type") != "supergroup":
        return "wrong_type"
    expected = os.getenv("TELEGRAM_MAIN_INVITE_SHA256", "")
    if not re.fullmatch("[0-9a-f]{64}", expected):
        return "binding_missing"
    url = result.get("invite_link")
    if not url:
        return "not_returned"
    if not isinstance(url, str) or len(url) > 256:
        return "invalid_format"
    match = re.fullmatch(r"https://t\.me/(\+|joinchat/)([A-Za-z0-9_-]+)", url)
    if not match:
        return "invalid_format"
    if hmac.compare_digest(hashlib.sha256(url.encode()).hexdigest(), expected):
        return "verified"
    # Telegram can return either form for the same case-sensitive invitation key.
    other = "https://t.me/" + ("+" if match[1] == "joinchat/" else "joinchat/") + match[2]
    if hmac.compare_digest(hashlib.sha256(other.encode()).hexdigest(), expected):
        return "verified_alias"
    return "different_primary"


class MembershipClient:
    def __init__(self, token: str):
        self._token = token

    def _validate(self, chat_ids):
        if (not isinstance(chat_ids, tuple) or len(chat_ids) != 2
                or any(type(c) is not int or not -1_997_852_516_352 <= c < -1_000_000_000_000
                       for c in chat_ids)
                or chat_ids[0] == chat_ids[1] or not isinstance(self._token, str)
                or not re.fullmatch(r"[1-9][0-9]{0,15}:[A-Za-z0-9_-]{1,128}", self._token)):
            raise MembershipUnavailable()
        bot_id = int(self._token.partition(":")[0])
        if bot_id >= 2**52:
            raise MembershipUnavailable()
        return bot_id

    def verify_links(self, chat_ids: tuple[int, int], urls: tuple[str, str]) -> bool:
        if not isinstance(urls, tuple) or len(urls) != 2 or not all(isinstance(u, str) for u in urls):
            raise MembershipUnavailable()
        if not any(urls):
            return True
        self._validate(chat_ids)
        checks = [(chat, _public_name(url), url) for chat, url in zip(chat_ids, urls) if url]
        endpoint = f"https://api.telegram.org/bot{self._token}/getChat"
        deadline = monotonic() + 4.0
        try:
            with telegram_http() as transport:
                for chat, name, url in sorted(checks, key=lambda row: row[1] is None):
                    # Never transmit a private invite. Resolve only the configured numeric ID.
                    target = "@" + name if name is not None else str(chat)
                    result = _request(transport, endpoint, deadline, {"chat_id": target})
                    _confirm_chat(result, chat, name, url)
            return True
        except (httpx.HTTPError, httpx.StreamError, httpx.InvalidURL, OSError, ValueError):
            pass
        raise MembershipUnavailable()

    def check(self, user_id: int, chat_ids: tuple[int, int]) -> tuple[bool, bool]:
        first, second = self._check(user_id, chat_ids, first_only=False)
        return first, second

    def group_invite(self, chat_id: int) -> str | None:
        """Only expose the existing primary invitation returned for this exact group."""
        if (type(chat_id) is not int or not -1_997_852_516_352 <= chat_id < -1_000_000_000_000
                or not isinstance(self._token, str)
                or not re.fullmatch(r"[1-9][0-9]{0,15}:[A-Za-z0-9_-]{1,128}", self._token)):
            return None
        endpoint = f"https://api.telegram.org/bot{self._token}/getChat"
        try:
            with telegram_http() as transport:
                result = _request(transport, endpoint, monotonic() + 5.5, {"chat_id": str(chat_id)})
            if invite_state(result, chat_id) in ("verified", "verified_alias"):
                return result["invite_link"]
        except (MembershipUnavailable, InviteMismatch, httpx.HTTPError, httpx.StreamError,
                httpx.InvalidURL, OSError, ValueError):
            pass
        return None

    def check_first(self, user_id: int, chat_ids: tuple[int, int]) -> bool:
        """For the explicitly configured main group only."""
        first, = self._check(user_id, chat_ids, first_only=True)
        return first

    def _check(self, user_id: int, chat_ids: tuple[int, int], *, first_only: bool):
        bot_id = self._validate(chat_ids)
        if type(user_id) is not int or not 0 < user_id < 2**52 or bot_id == user_id:
            raise MembershipUnavailable()
        targets = chat_ids[:1] if first_only else chat_ids
        trace = membership_observation.get() or {}
        bound = trace.get("group", os.getenv("CLOSED_MAIN_GROUP_ID", ""))
        membership_phase(primary_only=first_only, group_matches_binding=len(targets) == 1
                         and str(bound) == str(targets[0]))
        endpoint = f"https://api.telegram.org/bot{self._token}/getChatMember"
        deadline = monotonic() + (10.0 if first_only else 8.0)
        for attempt in range(2 if first_only else 1):
            try:
                with telegram_http() as transport:
                    admin = [_member(transport, endpoint, deadline, chat, bot_id, bot=True)
                             for chat in targets]
                    if not all(admin):
                        raise MembershipUnavailable()
                    return tuple(_member(transport, endpoint, deadline, chat, user_id, bot=False)
                                 for chat in targets)
            except (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError):
                # One fresh tunnel for a failed read only. Never retry a negative status or 429.
                if attempt or not first_only or deadline - monotonic() < 1:
                    break
            except (httpx.HTTPError, httpx.StreamError, httpx.InvalidURL, OSError, ValueError):
                break
        # Do not chain exceptions containing URLs, tokens or Telegram response fragments.
        raise MembershipUnavailable()
