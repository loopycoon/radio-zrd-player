"""Operator-only Telegram smoke test. No background polling, offsets or webhook changes."""

import argparse
from dataclasses import dataclass, field
from http.client import IncompleteRead
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import sys
import time

CONFIG = Path("/etc/radio-zrd")
TEXT = "RADIO ZRD · Тест доставки сообщения в выбранную тему."
PAGE = {"timeout": 0, "limit": 100}
READ_DELAYS = (0, 1, 2)
MAX_BODY = 4 * 1024 * 1024
TTL = 300


class Stop(Exception):
    """Only stable diagnostic codes. Never include URLs, configuration or Telegram text."""


def positive(value):
    return type(value) is int and value > 0


@dataclass(frozen=True)
class Target:
    token: str = field(repr=False)
    username: str = field(repr=False)
    owner: int = field(repr=False)
    chat: int = field(repr=False)
    thread: int | None
    name: str = field(repr=False, default="")

    @property
    def bot(self):
        return int(self.token.split(":", 1)[0])

    def payload(self):
        if not positive(self.thread):
            raise Stop("topic_required")
        return {"chat_id": self.chat, "message_thread_id": self.thread,
                "text": TEXT, "disable_notification": True, "protect_content": True}


def settings(helper, thread):
    api = helper.read_env(CONFIG, "api")
    telegram = helper.read_env(CONFIG, "telegram")
    owner = int(helper.read_env(CONFIG, "owner")["OWNER_TELEGRAM_ID"])
    channel = int(telegram["TELEGRAM_STORAGE_CHAT_ID"])
    group = int(telegram["TELEGRAM_GROUP_CHAT_ID"])
    token = api["TELEGRAM_BOT_TOKEN"]
    if (owner <= 0 or channel == group or max(channel, group) >= -1_000_000_000_000
            or not re.fullmatch(r"[1-9]\d{0,15}:[A-Za-z0-9_-]+", token)):
        raise Stop("invalid_configuration")
    name = ""
    if thread is not None:
        data = helper.read_topics(CONFIG)
        matches = [r for r in data["topics"] if positive(r["message_thread_id"])
                   and r["message_thread_id"] == thread]
        if (not positive(thread) or data["schema_version"] != 1
                or data["community_group_id"] != group or len(matches) != 1):
            raise Stop("topic_not_configured")
        name = matches[0]["name"]
    return Target(token, telegram["TELEGRAM_BOT_USERNAME"], owner,
                  group if thread is not None else channel, thread, name)


def load_helper():
    script = Path(__file__).resolve(strict=True)
    source = script.parents[2] / "infra" / "connect-telegram.py"
    for path in (script, *script.parents, source, source.parent):
        info = path.lstat()
        if path.is_symlink() or info.st_uid != 0 or info.st_mode & 0o022:
            raise Stop("untrusted_release")
    spec = importlib.util.spec_from_file_location("zrd_telegram_settings", source)
    helper = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = helper
    spec.loader.exec_module(helper)
    return helper


class Telegram:
    def __init__(self, target, send, *, transport):
        self.target = target
        self.send = send
        self.transport = transport

    def _exchange(self, method, params):
        # getUpdates already has its own queue and webhook checks on every read.
        # A failed send may have reached Telegram. Never repeat it.
        attempts = 2 if method in {"getMe", "getWebhookInfo", "getChat", "getChatMember"} else 1
        for attempt in range(attempts):
            try:
                conn = self.transport.TelegramHTTPSConnection("api.telegram.org", timeout=12)
                try:
                    conn.request("POST", f"/bot{self.target.token}/{method}", json.dumps(params),
                                 {"Content-Type": "application/json", "Accept-Encoding": "identity"})
                    response = conn.getresponse()
                    if attempt + 1 < attempts and response.status in (502, 503, 504):
                        continue
                    return response.status, response.read(MAX_BODY + 1)
                finally:
                    conn.close()
            except ssl.SSLError:
                raise
            except (TimeoutError, ConnectionError, IncompleteRead):
                if attempt + 1 == attempts:
                    raise

    def call(self, method, params):
        t = self.target
        permitted = {
            "getMe": {}, "getWebhookInfo": {}, "getUpdates": PAGE,
            "getChat": {"chat_id": t.chat},
            "getChatMember": {"chat_id": t.chat, "user_id": t.bot},
        }
        writing = method == "sendMessage"
        if writing and self.send and t.thread is not None:
            permitted[method] = t.payload()
        if method not in permitted or permitted[method] != params:
            raise Stop("unsupported_request")
        if writing:
            self.send = False  # One attempt even if the server never returns a receipt.
        failure = "delivery_unknown" if writing else "request_failed"
        try:
            status, raw = self._exchange(method, params)
            if len(raw) > MAX_BODY:
                raise Stop(failure)
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise Stop(failure)
            if status == 200 and body.get("ok") is True:
                return body["result"]
            if status == 429 or body.get("error_code") == 429:
                details = body.get("parameters")
                seconds = details.get("retry_after") if isinstance(details, dict) else None
                raise Stop(f"rate_limited retry_after={seconds}" if positive(seconds)
                           else "rate_limited")
            if status == 409:
                raise Stop("conflict")
            if status in (400, 401, 403):
                raise Stop("rejected")
        except Stop:
            raise
        except Exception:
            pass  # Suppress transport errors, payloads and token-bearing paths.
        raise Stop(failure)


def check_queue(client, t, *, before_marker=False):
    info = client.call("getWebhookInfo", {})
    if not isinstance(info, dict) or info.get("url") != "":
        raise Stop("webhook_active_or_unknown")
    pending = info.get("pending_update_count")
    # Reserve a slot before asking the operator to publish a visible marker.
    ceiling = PAGE["limit"] - (1 if before_marker else 0)
    if type(pending) is not int or pending < 0 or pending >= ceiling:
        raise Stop("queue_full_or_unknown")
    allowed = info.get("allowed_updates", [])
    kind = "channel_post" if t.thread is None else "message"
    if not isinstance(allowed, list) or (allowed and kind not in allowed):
        raise Stop("update_filter_excludes_marker")


def check_destination(client, t, send):
    bot = client.call("getMe", {})
    if (not isinstance(bot, dict) or bot.get("id") != t.bot or bot.get("is_bot") is not True
            or str(bot.get("username")).casefold() != t.username.removeprefix("@").casefold()):
        raise Stop("wrong_bot")
    chat = client.call("getChat", {"chat_id": t.chat})
    if not isinstance(chat, dict) or chat.get("id") != t.chat:
        raise Stop("wrong_chat")
    if t.thread is None:
        if (chat.get("type") != "channel" or chat.get("username") or chat.get("active_usernames")
                or chat.get("linked_chat_id")):
            raise Stop("private_channel_required")
        return
    if chat.get("type") != "supergroup" or chat.get("is_forum") is not True:
        raise Stop("forum_required")
    if send:
        if chat.get("username") or chat.get("active_usernames"):
            raise Stop("private_test_forum_required")
        member = client.call("getChatMember", {"chat_id": t.chat, "user_id": t.bot})
        if not isinstance(member, dict) or (member.get("user") or {}).get("id") != t.bot:
            raise Stop("wrong_member")
        status = member.get("status")
        can_post = (
            status == "administrator"
            or (status == "member" and (chat.get("permissions") or {}).get("can_send_messages") is True)
            or (status == "restricted" and member.get("is_member") is True
                and member.get("can_send_messages") is True)
        )
        if not can_post:
            raise Stop("cannot_send_text")


def matches(update, t, marker, start, end):
    if not isinstance(update, dict) or not positive(update.get("update_id")):
        return False
    kind = "channel_post" if t.thread is None else "message"
    msg = update.get(kind)
    if (not isinstance(msg, dict) or msg.get("text") != marker
            or not positive(msg.get("message_id")) or not positive(msg.get("date"))
            or not start <= msg["date"] <= end or not isinstance(msg.get("chat"), dict)
            or msg["chat"].get("id") != t.chat
            or any(k in msg for k in ("forward_origin", "forward_date", "edit_date",
                                      "via_bot", "is_automatic_forward"))):
        return False
    if t.thread is None:
        sender = msg.get("sender_chat", msg["chat"])
        return (msg["chat"].get("type") == "channel" and isinstance(sender, dict)
                and sender.get("id") == t.chat)
    user = msg.get("from")
    return (msg["chat"].get("type") == "supergroup" and "sender_chat" not in msg
            and msg.get("is_topic_message") is True and positive(msg.get("message_thread_id"))
            and msg["message_thread_id"] == t.thread and isinstance(user, dict)
            and user.get("is_bot") is False and positive(user.get("id")) and user["id"] == t.owner)


def verify_marker(client, t, marker, started, reload_target):
    # Telegram may deliver the marker shortly after the operator presses Enter.
    # Always inspect the same first page. Never advance offset or modify allowed_updates.
    for delay in READ_DELAYS:
        if not started <= time.time() < started + TTL - delay:
            raise Stop("expired")
        if delay:
            time.sleep(delay)
        if reload_target() != t:
            raise Stop("configuration_changed")
        check_queue(client, t)
        if not started <= time.time() < started + TTL:
            raise Stop("expired")
        updates = client.call("getUpdates", dict(PAGE))
        end = int(time.time())
        if not isinstance(updates, list) or len(updates) > PAGE["limit"]:
            raise Stop("invalid_response")
        if not started <= end < started + TTL:
            raise Stop("expired")
        count = sum(matches(u, t, marker, started, end) for u in updates)
        if count == 1:
            return
        if count > 1:
            break
    raise Stop("marker_unconfirmed")


def probe(client, t, *, exclusive, send, prompt=input, reload_target):
    if not exclusive or (send and not positive(t.thread)):
        raise Stop("explicit_authorization_required")
    answer = prompt("Других получателей getUpdates нет. Для подтверждения введите EXCLUSIVE. ")
    if answer != "EXCLUSIVE":
        raise Stop("cancelled")
    check_destination(client, t, send)
    check_queue(client, t, before_marker=True)
    started = int(time.time())
    purpose = "РАЗРЕШАЮ ОДИН ТЕСТ ДОСТАВКИ" if send else "ПРОВЕРКА ПРИЁМА"
    marker = f"ZRD {purpose} {secrets.token_hex(12)}"
    if t.thread is not None:
        # Address the command to this exact bot, including when Privacy Mode is enabled.
        marker = f"/zrd_probe@{t.username.removeprefix('@')} {marker}"
    where = f"тема {t.thread}" if t.thread is not None else "закрытый канал"
    print(f"Чат {t.chat}, {where}. Артём, отправьте вручную одну строку без пересылки.")
    print(marker)
    if prompt("После отправки нажмите Enter в течение пяти минут. ") != "":
        raise Stop("cancelled")
    verify_marker(client, t, marker, started, reload_target)
    print("channel_post=verified" if t.thread is None else "topic_message=verified")
    if not send:
        return
    confirmation = f"TEST {t.chat} {t.thread}"
    print(f"Одно сообщение в тестовую тему без звукового уведомления. Текст «{TEXT}»")
    if prompt(f"Для отправки введите {confirmation} или Enter для отмены. ") != confirmation:
        raise Stop("cancelled")
    if reload_target() != t:
        raise Stop("configuration_changed")
    check_destination(client, t, send)
    check_queue(client, t)
    if not started <= time.time() < started + TTL:
        raise Stop("expired")
    receipt = client.call("sendMessage", t.payload())
    if (not isinstance(receipt, dict) or not positive(receipt.get("message_id"))
            or not isinstance(receipt.get("chat"), dict) or receipt["chat"].get("id") != t.chat
            or receipt["chat"].get("type") != "supergroup" or receipt.get("text") != TEXT
            or receipt.get("is_topic_message") is not True
            or not positive(receipt.get("message_thread_id"))
            or receipt["message_thread_id"] != t.thread):
        raise Stop("delivery_unknown")
    print("topic_delivery=verified")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "invalid_arguments\n")


def main(argv=None):
    parser = Parser(allow_abbrev=False)
    parser.add_argument("action", choices=["observe", "send-test"])
    parser.add_argument("--exclusive-polling", action="store_true", required=True)
    parser.add_argument("--test-thread", type=int)
    args = parser.parse_args(argv)
    send = args.action == "send-test"
    if send and args.test_thread is None:
        parser.error("topic_required")
    try:
        if not (sys.flags.isolated and os.geteuid() == 0 and all(os.isatty(i) for i in (0, 1, 2))):
            raise Stop("isolated_root_terminal_required")
        import fcntl
        import resource

        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        sys.dont_write_bytecode = True
        helper = load_helper()

        def read():
            return settings(helper, args.test_thread)

        lock = os.open(CONFIG, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            target = read()
            probe(Telegram(target, send, transport=helper.load_transport()), target,
                  exclusive=args.exclusive_polling,
                  send=send, reload_target=read)
        finally:
            os.close(lock)
    except Stop as exc:
        print(exc)
        return 2
    except (EOFError, KeyboardInterrupt):
        print("interrupted")
        return 2
    except Exception:
        print("probe_failed")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
