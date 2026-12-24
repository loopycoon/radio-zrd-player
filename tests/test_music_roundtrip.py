"""Run the licensed-file CLI through an isolated Telegram mock. No real credentials."""

import hashlib
import json
import logging
import os
import signal
import subprocess
import sys
from io import BytesIO
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import httpx
import pytest

from services.bot import roundtrip
from services.worker.synthetic import write_mp3
from tests.test_telegram_storage import CHAT, TOKEN, Bot

SETTINGS = {
    "TELEGRAM_BOT_TOKEN": TOKEN,
    "TELEGRAM_BOT_USERNAME": "Synthetic_bot",
    "TELEGRAM_STORAGE_CHAT_ID": str(CHAT),
    "TELEGRAM_GROUP_CHAT_ID": str(CHAT - 10),
    "TELEGRAM_TEST_CHANNEL_ID": str(CHAT),
}
SEND = ["--send-to-test-channel", "--confirm-no-audience", "--delete-test-message"]


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    source = tmp_path_factory.mktemp("input") / "private-track.mp3"
    write_mp3(source, seconds=8, sample_rate=48000)
    return source


@pytest.fixture
def bot(monkeypatch, tmp_path):
    fake = Bot()
    scratch = tmp_path / "scratch"
    scratch.mkdir()

    def directory(*, dir):
        assert dir == "/dev/shm"
        return TemporaryDirectory(dir=scratch)

    monkeypatch.setattr(roundtrip, "TemporaryDirectory", directory)
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **_: httpx.MockTransport(fake))
    yield fake
    assert not list(scratch.iterdir())


def test_local_only(bot, source, capsys):
    assert roundtrip.main(["--licensed-file", str(source)], settings=SETTINGS) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["mode"] == "local_only" and result["source_seconds"] == 8
    assert result["source_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert not bot.calls


def test_cli_stdin_local_and_mismatched_channel(source):
    command = [sys.executable, "-B", "-m", "services.bot.roundtrip", "--licensed-file", "-"]
    if os.environ.get("ZRD_TEST_TOOLS"):
        # The unprivileged VPS probe installs Ubuntu tools outside /usr/bin.
        # Reapply its restricted media search path in the nested test interpreter.
        command = [sys.executable, "-B", "-c",
                   "import os,runpy;os.defpath=os.environ['PATH'];"
                   "runpy.run_module('services.bot.roundtrip',run_name='__main__')",
                   "--licensed-file", "-"]
    file = source.read_bytes()
    options = {"env": {"PATH": os.defpath}, "capture_output": True, "timeout": 15}
    local = subprocess.run(command, input=file, **options)
    assert local.returncode == 0 and not local.stderr
    assert json.loads(local.stdout)["mode"] == "local_only"
    config = {**SETTINGS, "TELEGRAM_TEST_CHANNEL_ID": str(CHAT - 1)}
    refusal = subprocess.run(
        [*command, "--settings-stdin", *SEND],
        input=json.dumps(config).encode() + b"\n" + file,
        **options,
    )
    assert refusal.returncode == 1 and not refusal.stderr
    assert json.loads(refusal.stdout)["error"] == "unconfirmed_test_channel"
    assert TOKEN.encode() not in refusal.stdout


def test_maximum_licensed_file(bot, tmp_path, capsys, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    path = tmp_path / "artist.mp3"
    write_mp3(path, seconds=480, size_bytes=20_000_000)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    body = json.dumps(SETTINGS).encode() + b"\n" + path.read_bytes()
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=BytesIO(body)))
    assert roundtrip.main(["--licensed-file", "-", "--settings-stdin", *SEND]) == 0
    logs = capsys.readouterr()
    result = json.loads(logs.out)
    assert result["bytes"] == 20_000_000 and result["source_seconds"] == 480
    assert result["bitrate_kbps"] == 320 and result["channels"] == 2
    assert result["sample_rate_hz"] == 44100 and result["test_message_deleted"]
    assert result["source_sha256"] == result["first_fetch_sha256"] == result["second_fetch_sha256"]
    assert result["second_fetch_sha256"] == digest == hashlib.sha256(path.read_bytes()).hexdigest()
    assert bot.content == path.read_bytes()
    assert bot.calls == [
        "getMe",
        "getChat",
        "getChatMember",
        "sendDocument",
        "getFile",
        "download",
        "getFile",
        "download",
        "deleteMessage",
    ]
    assert bot.paths == ["file_1.mp3", "file_2.mp3"]
    for secret in [TOKEN, str(CHAT), "Synthetic_bot", "artist.mp3", "download-id", "file_1.mp3"]:
        assert secret not in logs.out + logs.err + caplog.text


@pytest.mark.parametrize(
    "change",
    [
        {"TELEGRAM_TEST_CHANNEL_ID": ""},
        {"TELEGRAM_TEST_CHANNEL_ID": str(CHAT + 1)},
        {"TELEGRAM_GROUP_CHAT_ID": str(CHAT)},
        {"TELEGRAM_BOT_TOKEN": ""},
    ],
)
def test_refuse_unconfirmed_destination(bot, source, change):
    assert (
        roundtrip.main(["--licensed-file", str(source), *SEND], settings={**SETTINGS, **change})
        == 1
    )
    assert not bot.calls


def test_private_audience_requires_explicit_confirmation(bot, source):
    assert (
        roundtrip.main(
            ["--licensed-file", str(source), "--send-to-test-channel"], settings=SETTINGS
        )
        == 1
    )
    assert not bot.calls
    bot.chat["username"] = "public"
    assert roundtrip.main(["--licensed-file", str(source), *SEND], settings=SETTINGS) == 1
    assert "sendDocument" not in bot.calls


@pytest.mark.parametrize(
    "spec, reason",
    [
        (dict(seconds=480.01), "too_long"),
        (dict(bitrate=192), "wrong_bitrate"),
        (dict(channels=1), "wrong_channels"),
        (dict(sample_rate=32000), "wrong_sample_rate"),
    ],
)
def test_reject_invalid_music(bot, tmp_path, spec, reason, capsys):
    path = tmp_path / "rejected.mp3"
    write_mp3(path, **spec)
    assert roundtrip.main(["--licensed-file", str(path), *SEND], settings=SETTINGS) == 1
    assert json.loads(capsys.readouterr().out)["error"] == reason
    assert not bot.calls


def test_reject_oversize_and_symlink(bot, tmp_path, capsys):
    path = tmp_path / "oversize.mp3"
    with path.open("wb") as stream:
        stream.truncate(20_000_001)
    assert roundtrip.main(["--licensed-file", str(path), *SEND], settings=SETTINGS) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "too_large"
    link = tmp_path / "symlink.mp3"
    link.symlink_to(path)
    assert roundtrip.main(["--licensed-file", str(link), *SEND], settings=SETTINGS) == 1
    assert not bot.calls


@pytest.mark.parametrize("read", [1, 2])
def test_corrupt_download(bot, source, read, capsys):
    original = source.read_bytes()
    damaged = original[:-1] + bytes([original[-1] ^ 1])
    bot.answers["download"] = [httpx.Response(200, content=original) for _ in range(read - 1)]
    bot.answers["download"].append(httpx.Response(200, content=damaged))
    assert roundtrip.main(["--licensed-file", str(source), *SEND], settings=SETTINGS) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "integrity"
    assert bot.calls.count("sendDocument") == 1
    assert bot.calls.count("getFile") == read
    assert "deleteMessage" not in bot.calls
    assert source.read_bytes() == original


def test_timeout_without_disclosing_context(bot, source, capsys, monkeypatch):
    def interrupt(*args, **kwargs):
        signal.raise_signal(signal.SIGALRM)

    monkeypatch.setattr(roundtrip._MusicStorage, "_upload", interrupt)
    assert roundtrip.main(["--licensed-file", str(source), *SEND], settings=SETTINGS) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "roundtrip_timeout"
    assert signal.getitimer(signal.ITIMER_REAL)[0] == 0
    assert "sendDocument" not in bot.calls
