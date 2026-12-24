import hashlib
import logging
from dataclasses import replace
from urllib.parse import parse_qs

import httpx
import pytest

from services.bot.roundtrip import main, probe
from services.bot.storage import GET_FILE_MAX_BYTES, StorageError, TelegramStorage

CHAT = -1000000000912
TOKEN = "712:synthetic-test-secret"


def ok(result):
    return httpx.Response(200, json={"ok": True, "result": result})


def error(code, delay=1):
    return httpx.Response(code, json={
        "ok": False, "error_code": code, "description": TOKEN,
        "parameters": {"retry_after": delay},
    })


class Bot:
    def __init__(self):
        self.calls = []
        self.waits = []
        self.answers = {}
        self.paths = []
        self.content = None
        self.chat = {"id": CHAT, "type": "channel"}

    def __call__(self, request):
        assert request.url.host == "api.telegram.org"
        assert request.url.scheme == "https"
        is_download = request.method == "GET"
        method = "download" if is_download else request.url.path.split("/")[-1]
        timeout = request.extensions["timeout"]
        assert timeout["connect"] == 5
        assert timeout["read"] == (45 if method in ("sendDocument", "download") else 5)
        self.calls.append(method)
        if is_download:
            self.paths.append(request.url.path.split("/")[-1])
        if self.answers.get(method):
            answer = self.answers[method].pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        if method == "getMe":
            return ok({"id": 712, "is_bot": True, "username": "Synthetic_bot"})
        if method == "getChat":
            return ok(self.chat)
        if method == "getChatMember":
            return ok({"status": "administrator", "can_post_messages": True, "user": {"id": 712}})
        if method == "sendDocument":
            body = request.read()
            assert b"allow_paid_broadcast" not in body
            assert b'filename="radio.mp3"' in body
            boundary = body.split(b"\r\n", 1)[0]
            self.content = (
                body.split(b'filename="radio.mp3"', 1)[1]
                .split(b"\r\n\r\n", 1)[1]
                .rsplit(b"\r\n" + boundary, 1)[0]
            )
            return ok({
                "chat": self.chat,
                "message_id": 23,
                "document": {"file_id": "download-id", "file_unique_id": "not-downloadable",
                             "file_size": len(self.content)},
            })
        if method == "getFile":
            assert parse_qs(request.read()) == {b"file_id": [b"download-id"]}
            return ok({"file_path": f"documents/file_{self.calls.count('getFile')}.mp3"})
        if is_download:
            return httpx.Response(200, content=self.content)
        if method == "deleteMessage":
            assert parse_qs(request.read()) == {
                b"chat_id": [str(CHAT).encode()], b"message_id": [b"23"]
            }
            return ok(True)
        raise AssertionError(method)


@pytest.fixture
def local(tmp_path):
    bot = Bot()
    source = tmp_path / "temporary-name"
    source.write_bytes(b"synthetic-payload")
    with TelegramStorage(
        TOKEN, CHAT, transport=httpx.MockTransport(bot), sleep=bot.waits.append
    ) as storage:
        yield bot, storage, source


def test_boundary_roundtrip_mock_after_cache_release(local, caplog):
    bot, storage, _ = local
    caplog.set_level(logging.DEBUG)
    metrics = probe(storage, delete=True)
    assert metrics["bytes"] == len(bot.content) == 20_000_000
    assert bot.content[:3] == b"ID3"
    assert metrics["sha256"] == hashlib.sha256(bot.content).hexdigest()
    assert bot.calls == [
        "getMe", "getChat", "getChatMember", "sendDocument", "getFile",
        "download", "getFile", "download", "deleteMessage",
    ]
    assert TOKEN not in caplog.text


@pytest.mark.parametrize("change", [
    {"type": "supergroup"}, {"id": CHAT - 1}, {"username": "public"},
    {"linked_chat_id": -1}, {"active_usernames": ["other"]}, {"message_auto_delete_time": 60},
])
def test_preflight_refuses_non_private_destination(local, change):
    bot, storage, source = local
    bot.chat.update(change)
    with pytest.raises(StorageError, match="unsafe_channel|wrong_chat"):
        storage.put(source, "key")
    assert "sendDocument" not in bot.calls


@pytest.mark.parametrize("method, response, code", [
    ("getMe", ok({"id": 713, "is_bot": True}), "wrong_bot"),
    ("getChatMember", ok({"status": "member", "user": {"id": 712}}), "cannot_post"),
    ("sendDocument", error(403), "forbidden"),
    ("sendDocument", error(400), "rejected"),
    ("getFile", error(403), "forbidden"),
    ("getFile", ok({"file_path": "../file"}), "unsafe_file_path"),
    ("getFile", ok({"file_path": "https://other.invalid"}), "unsafe_file_path"),
    ("getFile", ok({"file_path": "dir/file.mp3", "file_size": 1}), "integrity"),
    ("download", httpx.Response(302, headers={"Location": "https://other.invalid"}), "invalid_response"),
    ("download", error(403), "forbidden"),
])
def test_rejections_do_not_leak_or_retry(local, method, response, code, caplog):
    bot, storage, source = local
    bot.answers[method] = [response]
    with pytest.raises(StorageError, match=code) as exc:
        storage.put(source, "key")
    assert not bot.waits
    assert TOKEN not in str(exc.value) + caplog.text


@pytest.mark.parametrize("response", [
    httpx.ReadTimeout(TOKEN), error(502), ok({}), httpx.Response(200, content=b"bad"),
    httpx.ProxyError(TOKEN), OSError(TOKEN), httpx.Response(408), httpx.Response(302),
    httpx.Response(200, json={"ok": False, "error_code": 429, "parameters": {"retry_after": 1}}),
    httpx.Response(429, json={"ok": False, "error_code": 429, "result": {}}),
    httpx.Response(200, content=b" " * 1_048_577),
])
def test_uncertain_delivery_does_not_duplicate(local, response):
    bot, storage, source = local
    bot.answers["sendDocument"] = [response]
    for _ in range(2):
        with pytest.raises(StorageError, match="delivery_unknown") as exc:
            storage.put(source, "key")
        assert TOKEN not in str(exc.value)
    assert bot.calls.count("sendDocument") == 1
    assert not bot.waits


def test_read_backoff_bounded_and_no_proxy_error_leak(local, caplog):
    bot, storage, _ = local
    caplog.set_level(logging.DEBUG)
    bot.answers["getMe"] = [httpx.ConnectTimeout(TOKEN), httpx.Response(503)]
    assert storage.identity()["id"] == 712
    assert bot.calls == ["getMe"] * 3 and bot.waits == [1, 2]
    bot.answers["getMe"] = [OSError(TOKEN) for _ in range(3)]
    with pytest.raises(StorageError, match="network") as exc:
        storage.identity()
    assert bot.calls == ["getMe"] * 6 and bot.waits == [1, 2] * 2
    assert exc.value.__context__ is None and TOKEN not in caplog.text


def test_rate_limit_respects_longer_header(local):
    bot, storage, source = local
    response = error(429, 2)
    response.headers["Retry-After"] = "33"
    bot.answers["sendDocument"] = [response]
    with pytest.raises(StorageError, match="rate_limited") as exc:
        storage.put(source, "key")
    assert exc.value.retry_after == 33 and not bot.waits
    assert bot.calls.count("sendDocument") == 1


def test_backoff_refresh_and_recovery(local):
    bot, storage, source = local
    bot.answers["sendDocument"] = [error(429, 4)]
    bot.answers["getFile"] = [httpx.ReadTimeout(TOKEN)]
    bot.answers["download"] = [httpx.Response(404)]
    ref = storage.put(source, "key")
    assert bot.waits == [4, 1, 2]
    assert bot.paths == ["file_2.mp3", "file_3.mp3"]
    assert bot.calls.count("sendDocument") == 2
    assert ref.sha256 == hashlib.sha256(source.read_bytes()).hexdigest()
    assert "download-id" not in repr(ref)
    assert storage.put(source, "key") == ref
    source.write_bytes(b"changed")
    with pytest.raises(StorageError, match="key_conflict"):
        storage.put(source, "key")
    assert bot.calls.count("sendDocument") == 2


def test_limit_retry_budget_and_pending_receipt(local):
    bot, storage, source = local
    bot.answers["getFile"] = [error(500) for _ in range(3)]
    with pytest.raises(StorageError, match="unavailable"):
        storage.put(source, "key")
    assert bot.waits == [1, 2]
    bot.answers["download"] = [httpx.Response(429, headers={"Retry-After": "55"})]
    with pytest.raises(StorageError) as exc:
        storage.put(source, "key")
    assert exc.value.retry_after == 55
    storage.put(source, "key")
    assert bot.calls.count("sendDocument") == 1


@pytest.mark.parametrize("payload", [b"", b"x" * 17, b"y" * 25])
def test_fetch_never_exposes_damage_or_temp_files(local, payload):
    bot, storage, source = local
    ref = storage.put(source, "key")
    destination = source.with_name("cached")
    destination.write_bytes(b"previous")
    bot.answers["download"] = [httpx.Response(200, content=payload)]
    with pytest.raises(StorageError, match="integrity"):
        storage.fetch(ref, destination)
    assert destination.read_bytes() == b"previous"
    assert set(source.parent.iterdir()) == {source, destination}
    storage.fetch(ref, destination)
    assert destination.read_bytes() == source.read_bytes()


def test_reference_must_belong_to_adapter(local):
    bot, storage, source = local
    ref = storage.put(source, "key")
    count = len(bot.calls)
    for wrong in (replace(ref, bot_id=713), replace(ref, chat_id=CHAT - 1)):
        with pytest.raises(StorageError, match="wrong_scope"):
            storage.verify(wrong)
    with pytest.raises(StorageError, match="unknown_receipt"):
        storage.delete(replace(ref, message_id=999))
    assert len(bot.calls) == count


@pytest.mark.parametrize("size", [0, GET_FILE_MAX_BYTES + 1])
def test_oversize_or_empty_refused_before_network(local, size):
    bot, storage, source = local
    with source.open("wb") as file:
        file.truncate(size)
    with pytest.raises(StorageError, match="invalid_size"):
        storage.put(source, "key")
    assert not bot.calls


def test_real_probe_explicit_opt_in(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_STORAGE_CHAT_ID", raising=False)
    with pytest.raises(SystemExit):
        main([])
    assert main(["--send-to-test-channel"]) == 1
