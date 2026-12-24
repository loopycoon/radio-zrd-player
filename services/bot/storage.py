"""P0 worker adapter. Use only with approved temporary paths and one test channel."""

import hashlib
import json
import re
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Lock
from typing import Protocol

import httpx

from .http_transport import telegram_http

# Conservative ceiling of the standard getFile API, independent of Owner upload limits.
GET_FILE_MAX_BYTES = 20_000_000


class StorageError(Exception):
    def __init__(self, code: str, retry_after: int | None = None):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


@dataclass(frozen=True)
class MediaRef:
    bot_id: int = field(repr=False)
    chat_id: int = field(repr=False)
    message_id: int = field(repr=False)
    file_id: str = field(repr=False)
    file_unique_id: str | None = field(repr=False)
    size: int
    sha256: str


class StorageProvider(Protocol):
    def health(self) -> None: ...
    def put(self, source: Path, idempotency_key: str) -> MediaRef: ...
    def fetch(self, ref: MediaRef, destination: Path) -> None: ...
    def verify(self, ref: MediaRef) -> None: ...
    def delete(self, ref: MediaRef) -> None: ...


class BotAPI:
    """Whitelisted read-only methods shared by the check and the worker."""

    _methods = {"getMe", "getChat", "getChatMember", "getChatMenuButton", "getWebhookInfo"}

    def __init__(
        self,
        token: str,
        *,
        transport: httpx.MockTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not re.fullmatch(r"[1-9][0-9]{0,15}:[A-Za-z0-9_-]+", token):
            raise StorageError("invalid_config")
        self._token = token
        self._bot_id = int(token.split(":")[0])
        self._sleep = sleep
        # The low-level transport never follows redirects and skips Client's URL access log.
        try:
            self._transport = telegram_http(transport)
            return
        except OSError:
            pass
        raise StorageError("proxy_unavailable")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        try:
            self._transport.close()
        except (httpx.HTTPError, httpx.StreamError, OSError):
            if exc[0] is not None:
                return
        else:
            return
        raise StorageError("network")

    def _request(self, method, **kwargs):
        download = method == "GET"
        prefix = "file/" if download else ""
        url = f"https://api.telegram.org/{prefix}bot{self._token}/{kwargs.pop('path')}"
        timeout = 45 if download or kwargs.get("files") else 5
        request = httpx.Request(
            method,
            url,
            headers={"Accept-Encoding": "identity"},
            extensions={"timeout": httpx.Timeout(timeout, connect=5).as_dict()},
            **kwargs,
        )
        return closing(self._transport.handle_request(request))

    def _retry(self, operation, *, write=False):
        for attempt in range(3):
            try:
                return operation()
            except (httpx.HTTPError, httpx.StreamError, httpx.InvalidURL, OSError):
                failure = StorageError("delivery_unknown" if write else "network")
            except StorageError as exc:
                failure = exc
            if failure.code not in {"network", "unavailable", "expired_link", "rate_limited"}:
                raise failure
            delay = failure.retry_after or 2**attempt
            if attempt == 2 or delay > 30:
                raise failure
            self._sleep(delay)

    def _call(self, name, data=None, files=None):
        if name not in self._methods:
            raise StorageError("unsupported_method")
        write = name in {"sendDocument", "deleteMessage"}

        def send():
            with self._request("POST", path=name, data=data, files=files) as response:
                status = response.status_code
                if status >= 500:
                    raise StorageError("delivery_unknown" if write else "unavailable")
                if (status not in (200, 400, 401, 403, 404, 429)
                        or response.headers.get("content-encoding", "identity") != "identity"):
                    raise StorageError("delivery_unknown" if write else "invalid_response")
                try:
                    raw = bytearray()
                    for chunk in response.iter_bytes():
                        if len(raw) + len(chunk) > 1024 * 1024:
                            raise StorageError("delivery_unknown" if write else "invalid_response")
                        raw.extend(chunk)
                    body = json.loads(raw)
                except (ValueError, RecursionError):
                    body = None
                if isinstance(body, dict):
                    if status == 200 and body.get("ok") is True and "error_code" not in body:
                        return body.get("result")
                    if body.get("ok") is False:
                        code = body.get("error_code", status)
                        if write and (status != code or status == 200 or "result" in body):
                            raise StorageError("delivery_unknown")
                        if code == 429:
                            params = body.get("parameters")
                            delay = params.get("retry_after") if isinstance(params, dict) else None
                            header = response.headers.get("retry-after", "")
                            if re.fullmatch(r"[1-9][0-9]{0,8}", header):
                                delay = max(int(header), delay if type(delay) is int else 0)
                            if type(delay) is int and delay > 0:
                                raise StorageError("rate_limited", delay)
                            raise StorageError("retry_later")
                        if code in (401, 403):
                            raise StorageError("forbidden")
                        raise StorageError("rejected")
                raise StorageError("delivery_unknown" if write else "invalid_response")

        # A download retry must refresh the URL and shares a single retry budget.
        return send() if name == "getFile" else self._retry(send, write=write)

    def identity(self, username: str | None = None) -> dict:
        bot = self._call("getMe")
        if not isinstance(bot, dict) or bot.get("id") != self._bot_id or bot.get("is_bot") is not True:
            raise StorageError("wrong_bot")
        if username is not None and (
            not isinstance(bot.get("username"), str)
            or bot["username"].casefold() != username.removeprefix("@").casefold()
        ):
            raise StorageError("wrong_username")
        return bot

    def chat_info(self, chat_id: int) -> tuple[dict, dict]:
        if type(chat_id) is not int or not -1_997_852_516_352 <= chat_id < -1_000_000_000_000:
            raise StorageError("invalid_config")
        chat = self._call("getChat", {"chat_id": chat_id})
        if not isinstance(chat, dict) or chat.get("id") != chat_id:
            raise StorageError("wrong_chat")
        member = self._call("getChatMember", {"chat_id": chat_id, "user_id": self._bot_id})
        if (
            not isinstance(member, dict)
            or not isinstance(member.get("user"), dict)
            or member["user"].get("id") != self._bot_id
        ):
            raise StorageError("wrong_member")
        return chat, member

    def check_channel(self, chat_id: int) -> dict:
        chat, member = self.chat_info(chat_id)
        if (
            chat.get("type") != "channel"
            or chat.get("username")
            or chat.get("active_usernames")
            or chat.get("linked_chat_id")
            or chat.get("message_auto_delete_time")
        ):
            raise StorageError("unsafe_channel")
        if member.get("status") != "administrator" or member.get("can_post_messages") is not True:
            raise StorageError("cannot_post")
        return member

    def menu(self) -> dict:
        return self._call("getChatMenuButton")

    def webhook(self) -> dict:
        return self._call("getWebhookInfo")

    def public_forum_id(self, name: str) -> int:
        if not re.fullmatch(r"[a-zA-Z0-9_]{1,32}", name):
            raise StorageError("invalid_forum")
        info = self._call("getChat", {"chat_id": f"@{name}"})
        if (
            not isinstance(info, dict)
            or info.get("type") != "supergroup"
            or info.get("is_forum") is not True
            or type(info.get("id")) is not int
            or not -1_997_852_516_352 <= info["id"] < -1_000_000_000_000
        ):
            raise StorageError("not_forum")
        return info["id"]


class TelegramStorage(BotAPI):
    """One bounded P0 run per instance. Replace the in-memory ledger with the P2 outbox."""

    _methods = BotAPI._methods | {"sendDocument", "getFile", "deleteMessage"}
    _name = "radio.mp3"

    def __init__(self, token: str, chat_id: int, *, username: str | None = None, **kwargs):
        super().__init__(token, **kwargs)
        self._username = username
        self._chat_id = chat_id
        self._ledger: dict[str, MediaRef | None] = {}
        self._lock = Lock()

    def health(self) -> None:
        self.identity(self._username)
        self.check_channel(self._chat_id)

    def _upload(self, content: bytes, digest: str) -> MediaRef:
        message = self._call(
            "sendDocument",
            {
                "chat_id": self._chat_id,
                "disable_content_type_detection": "true",
                "disable_notification": "true",
                "protect_content": "true",
            },
            {"document": (self._name, content, "application/octet-stream")},
        )
        try:
            doc = message["document"]
            file_id = doc["file_id"]
            mid = message["message_id"]
            if (
                message["chat"]["id"] != self._chat_id
                or type(mid) is not int
                or mid <= 0
                or not isinstance(file_id, str)
                or not file_id
                or doc.get("file_size", len(content)) != len(content)
            ):
                raise StorageError("delivery_unknown")
            return MediaRef(
                self._bot_id, self._chat_id, mid, file_id, doc.get("file_unique_id"), len(content), digest
            )
        except (KeyError, TypeError):
            raise StorageError("delivery_unknown") from None

    def put(self, source: Path, idempotency_key: str) -> MediaRef:
        if not idempotency_key:
            raise StorageError("missing_key")
        with self._lock:
            with source.open("rb") as stream:
                content = stream.read(GET_FILE_MAX_BYTES + 1)
            if not 0 < len(content) <= GET_FILE_MAX_BYTES:
                raise StorageError("invalid_size")
            digest = hashlib.sha256(content).hexdigest()
            if idempotency_key in self._ledger:
                ref = self._ledger[idempotency_key]
                if ref is None:
                    raise StorageError("delivery_unknown")
                if ref.sha256 != digest:
                    raise StorageError("key_conflict")
            else:
                self.health()
                # Reserve the key before sending. Even an interrupted or malformed reply cannot
                # silently turn a repeated put into a second delivery.
                self._ledger[idempotency_key] = None
                try:
                    ref = self._upload(content, digest)
                except StorageError as error:
                    if error.code in {"forbidden", "rejected", "rate_limited", "retry_later"}:
                        self._ledger.pop(idempotency_key)
                    raise
                # Save the receipt first. If verification fails, retry only the read.
                self._ledger[idempotency_key] = ref
            self.verify(ref)
            return ref

    def _check_scope(self, ref: MediaRef):
        if ref.bot_id != self._bot_id or ref.chat_id != self._chat_id:
            raise StorageError("wrong_scope")
        if not 0 < ref.size <= GET_FILE_MAX_BYTES:
            raise StorageError("invalid_size")

    def _consume_download(self, ref: MediaRef, consume, *, require_unique_id=False):
        """Keep the signed path and HTTP response private to the storage adapter."""
        info = self._call("getFile", {"file_id": ref.file_id})
        path = info.get("file_path") if isinstance(info, dict) else None
        if not isinstance(path, str) or not re.fullmatch(r"(?:[\w-]+/)*[\w-]+(?:\.[\w-]+)*", path):
            raise StorageError("unsafe_file_path")
        if info.get("file_size", ref.size) != ref.size or (
            ref.file_unique_id and info.get("file_unique_id", ref.file_unique_id) != ref.file_unique_id
        ):
            raise StorageError("integrity")
        if require_unique_id and (
            not ref.file_unique_id or info.get("file_unique_id") != ref.file_unique_id
        ):
            raise StorageError("integrity")
        with self._request("GET", path=path) as response:
            status = response.status_code
            if status in (404, 410):
                raise StorageError("expired_link")
            if status in (401, 403):
                raise StorageError("forbidden")
            if status == 429:
                wait = response.headers.get("retry-after", "")
                if not re.fullmatch(r"[0-9]{1,9}", wait):
                    raise StorageError("retry_later")
                raise StorageError("rate_limited", int(wait))
            if status >= 500:
                raise StorageError("unavailable")
            if status != 200 or response.headers.get("content-encoding", "identity") != "identity":
                raise StorageError("invalid_response")
            return consume(response.iter_bytes(65536))

    def _download(self, ref: MediaRef, destination: Path) -> None:
        def write_file(chunks):
            digest = hashlib.sha256()
            with destination.open("wb") as out:
                for chunk in chunks:
                    if out.tell() + len(chunk) > ref.size:
                        raise StorageError("integrity")
                    digest.update(chunk)
                    out.write(chunk)
                if out.tell() != ref.size or digest.hexdigest() != ref.sha256:
                    raise StorageError("integrity")

        self._consume_download(ref, write_file)

    def fetch(self, ref: MediaRef, destination: Path) -> None:
        self._check_scope(ref)
        # Caller provides a trusted, private worker directory, never a user path.
        with NamedTemporaryFile(dir=destination.parent, delete=False) as handle:
            part = Path(handle.name)
        try:
            self._retry(lambda: self._download(ref, part))
            part.replace(destination)
        finally:
            part.unlink(missing_ok=True)

    def verify(self, ref: MediaRef) -> None:
        with TemporaryDirectory() as work:
            self.fetch(ref, Path(work) / "check.mp3")

    def delete(self, ref: MediaRef) -> None:
        self._check_scope(ref)
        with self._lock:
            if ref not in self._ledger.values():
                raise StorageError("unknown_receipt")
            data = {"chat_id": self._chat_id, "message_id": ref.message_id}
            if self._call("deleteMessage", data) is not True:
                raise StorageError("delivery_unknown")
            self._ledger = {k: v for k, v in self._ledger.items() if v != ref}
