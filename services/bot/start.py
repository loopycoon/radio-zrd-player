"""Opt-in exclusive consumer. Only fresh /start commands in private chats get a reply."""

import fcntl
import json
import os
import re
import signal
import stat
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

from .http_transport import telegram_http

STATE = Path("/var/lib/zrd-start")
USER_NAME = "radio_zrd_example_bot"
URL = "https://radio-zrd.example.invalid/closed/"
TEXT = ("Добро пожаловать в RADIO ZRD!\n\n"
        "Нажмите кнопку ниже, чтобы слушать эфир. Для входа нужно состоять "
        "в основной группе. Во время закрытого теста также нужен допуск владельца.")
BUTTON = {"text": "Открыть RADIO ZRD", "web_app": {"url": URL}}
LIMIT = 20


class Pause(Exception):
    """Only predefined reasons may be persisted or printed."""


class Retry(Exception):
    pass


def sender(update, started, now):
    message = update.get("message")
    if not isinstance(message, dict) or any(name in message for name in (
            "forward_origin", "forward_date", "edit_date", "via_bot", "sender_chat",
            "business_connection_id", "is_automatic_forward")):
        return None
    chat, user = message.get("chat"), message.get("from")
    date, text = message.get("date"), message.get("text")
    if (not isinstance(chat, dict) or chat.get("type") != "private"
            or not isinstance(user, dict) or user.get("is_bot") is not False
            or type(user.get("id")) is not int or not 0 < user["id"] < 2**52
            or type(chat.get("id")) is not int or chat["id"] != user["id"]
            or type(date) is not int or not max(started, now - 120) <= date <= now + 10
            or not isinstance(text, str) or not re.fullmatch(
                r"/start(?:@(?i:radio_zrd_example_bot))?(?: [A-Za-z0-9_-]{1,64})?", text)):
        return None
    return chat["id"]


@contextmanager
def locked(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        meta = os.fstat(fd)
        if (meta.st_uid, meta.st_gid, stat.S_IMODE(meta.st_mode)) != (
                os.geteuid(), os.getegid(), 0o700):
            raise PermissionError
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def save(name, value):
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
                try:
                    tmp.write(value.encode("ascii"))
                    tmp.flush()
                    os.fsync(tmp.fileno())
                    os.replace(tmp.name, directory / name)
                    os.fsync(fd)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)

        yield save
    finally:
        os.close(fd)


def load_offset(directory, bot):
    path = directory / "cursor"
    if not os.path.lexists(path):
        return 0
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            meta = os.fstat(f.fileno())
            if not stat.S_ISREG(meta.st_mode) or meta.st_size > 96:
                raise Pause("cursor_invalid")
            stored, offset, updated = map(int, f.read(97).split())
        now = int(time.time())
        if stored != bot or not 0 < offset <= 2**63 or not 0 < updated <= now + 10:
            raise Pause("cursor_invalid")
        # Telegram may restart its sequence after one week of inactivity.
        return offset if now - updated < 6 * 86400 else 0
    except (ValueError, OSError):
        raise Pause("cursor_invalid") from None


def call(transport, token, method, params):
    # No Client, redirects, ambient proxies, HTTP access logs or automatic write retries.
    if method not in {"getMe", "getWebhookInfo", "getUpdates", "sendMessage"}:
        raise Pause("invalid_method")
    timeout = httpx.Timeout(30 if method == "getUpdates" else 10, connect=5)
    request = httpx.Request("POST", f"https://api.telegram.org/bot{token}/{method}",
                            headers={"Accept-Encoding": "identity"}, json=params,
                            extensions={"timeout": timeout.as_dict()})
    try:
        response = transport.handle_request(request)
        try:
            status = response.status_code
            if status == 409:
                raise Pause("conflict")
            if status == 401 or (method != "sendMessage" and status in (400, 403)):
                raise Pause("rejected")
            if response.headers.get("content-encoding", "identity") != "identity":
                raise Pause("invalid_response")
            raw = bytearray()
            for block in response.iter_bytes():
                if len(raw) + len(block) > 4 * 1024 * 1024:
                    raise Pause("invalid_response")
                raw.extend(block)
            data = json.loads(raw)
        finally:
            response.close()
    except (httpx.HTTPError, httpx.StreamError, OSError, ValueError, RecursionError):
        raise Retry(2) from None
    if not isinstance(data, dict):
        raise Pause("invalid_response")
    if data.get("error_code") == 409:
        raise Pause("conflict")
    if status == 429 or data.get("error_code") == 429:
        details = data.get("parameters")
        delay = details.get("retry_after") if isinstance(details, dict) else None
        raise Retry(delay if type(delay) is int and 0 < delay < 2**31 else 30)
    if status != 200 or data.get("ok") is not True or "error_code" in data:
        raise Retry(2)
    return data.get("result")


def page(api, bot, offset, started, save):
    info = api("getWebhookInfo", {})
    if (not isinstance(info, dict) or info.get("url") != ""
            or type(info.get("pending_update_count")) is not int or info["pending_update_count"] < 0):
        raise Pause("webhook_active_or_unknown")
    allowed = info.get("allowed_updates", [])
    if (not isinstance(allowed, list) or any(not isinstance(kind, str) for kind in allowed)
            or (allowed and "message" not in allowed)):
        raise Pause("message_filter_disabled")
    # Do not change allowed_updates. Exclusive polling ACKs all update kinds,
    # including those we ignore. No messages or chat IDs are stored on disk.
    params = {"limit": LIMIT, "timeout": 20}
    if offset:
        params["offset"] = offset
    updates = api("getUpdates", params)
    if not isinstance(updates, list) or len(updates) > LIMIT:
        raise Pause("invalid_updates")
    committed = offset
    for update in updates:
        uid = update.get("update_id") if isinstance(update, dict) else None
        if type(uid) is not int or not 0 < uid < 2**63:
            raise Pause("invalid_update_id")
        if uid < offset:
            continue
        offset = uid + 1
        now = int(time.time())
        chat = sender(update, started, now)
        if chat is None:
            continue
        # Commit before the sole send. An uncertain delivery must not cause a
        # duplicate on retry or restart. A user can always issue a new /start.
        save("cursor", f"{bot} {offset} {now}")
        committed = offset
        api("sendMessage", {"chat_id": chat, "text": TEXT,
                            "reply_markup": {"inline_keyboard": [[BUTTON]]}})
    if offset != committed:
        save("cursor", f"{bot} {offset} {int(time.time())}")


def run(token, directory):
    bot = int(token.partition(":")[0])
    started = int(time.time())
    with locked(directory) as save:
        if os.path.lexists(directory / "paused"):
            return "manual_review_required"
        backoff = 1
        while True:
            try:
                with telegram_http() as transport:
                    def api(method, params):
                        return call(transport, token, method, params)

                    identity = api("getMe", {})
                    if (not isinstance(identity, dict) or identity.get("is_bot") is not True
                            or identity.get("id") != bot
                            or str(identity.get("username")).casefold() != USER_NAME):
                        raise Pause("wrong_bot")
                    while True:
                        page(api, bot, load_offset(directory, bot), started, save)
                        backoff = 1
            except Pause as stop:
                save("paused", str(stop))
                return str(stop)
            except Retry as retry:
                time.sleep(max(retry.args[0], backoff))
                backoff = min(60, 2 * backoff)


def main():
    if (sys.argv[1:] != ["--exclusive-polling"] or os.geteuid() != 10001
            or os.getegid() != 10001
            or os.environ.get("TELEGRAM_PROXY_URL") != "unix:///run/zrd-telegram/api.sock"):
        raise SystemExit("start=authorization_or_relay_required")
    from services.api.__main__ import telegram_token

    try:
        reason = run(telegram_token(), STATE)
    except Exception:
        # A failed lock or an inaccessible state directory must not advertise
        # a healthy service. No exception chain, file names or credentials.
        raise SystemExit("start=service_unavailable") from None
    print("start=paused reason=" + reason, flush=True)
    while True:
        signal.pause()


if __name__ == "__main__":
    main()
