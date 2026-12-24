"""Verify the host/container boundary using synthetic files and no external network."""

import io
import json
import os
import subprocess
import sys

import httpx
import pytest

from infra import secrets
from services.bot import diagnostics, ids, preflight, roundtrip
from tests.test_telegram_preflight import BASE_URL, CHAT, GROUP, TOKEN, DiagnosticBot

TEST_TOKEN = "123456:" + "a" * 32
LINK = "https://t.me/Example_Group/58/99"


@pytest.fixture
def settings(tmp_path):
    api = secrets.collect("api", lambda _: TEST_TOKEN)
    fields = iter(["synthetic_bot", str(CHAT), str(GROUP)])
    telegram = secrets.collect("telegram", lambda _: next(fields))
    assert "TELEGRAM_BOT_TOKEN" not in telegram
    for group, values in [("api", api), ("telegram", telegram)]:
        secrets.write_group(tmp_path, group, values)
    return tmp_path


def test_direct_host_cli_without_stdlib_name_collision():
    result = subprocess.run([sys.executable, "infra/secrets.py", "--help"],
                            capture_output=True, check=True)
    assert b"preflight" in result.stdout


@pytest.mark.parametrize("action", secrets.BOT_ACTIONS)
def test_diagnostics_pipe_is_scoped(settings, monkeypatch, capsys, action):
    checked = []

    def launch(command, *, input):
        assert command[:4] == ["docker", "run", "--rm", "-i"]
        assert "--env-file" not in command and "--env" not in command
        assert command[-5:] == [
            "zrd-staging:example", "python", "-m", "services.bot.diagnostics", action
        ]
        for field in [TEST_TOKEN, LINK, str(CHAT), str(GROUP)]:
            assert field not in repr(command)
        payload = json.loads(input)
        assert payload["TELEGRAM_BOT_TOKEN"] == TEST_TOKEN
        assert payload.keys() == diagnostics.FIELDS[action]
        assert "DATABASE_URL" not in payload and "OWNER_TELEGRAM_ID" not in payload
        assert diagnostics.run(action, io.BytesIO(input)) == 2
        checked.append(True)
        return subprocess.CompletedProcess(command, 2)

    def verify(argv=None, *, settings):
        assert settings["TELEGRAM_BOT_TOKEN"] == TEST_TOKEN
        assert "TELEGRAM_BOT_TOKEN" not in os.environ
        if action == "roundtrip-test-channel":
            assert argv == ["--send-to-test-channel", "--delete-test-message"]
            assert settings["TELEGRAM_STORAGE_CHAT_ID"] == str(CHAT)
        else:
            assert action == "preflight"
            assert argv is None and settings["PUBLIC_BASE_URL"] == secrets.ORIGIN
        return 2

    def lookup(link, *, public_token):
        assert action == "ids-public" and link == LINK and public_token == TEST_TOKEN
        return 2

    answers = {"ids-public": LINK, "roundtrip-test-channel": str(CHAT)}
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setattr(subprocess, "run", launch)
    monkeypatch.setattr(ids, "show_ids", lookup)
    monkeypatch.setattr(preflight, "main", verify)
    monkeypatch.setattr(roundtrip, "main", verify)
    assert secrets.bot_check(settings, action, "example", lambda _: answers[action]) == 2
    assert checked == [True] and capsys.readouterr() == ("", "")


def test_wrong_channel_or_release_stops_before_execution(settings, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("unexpected launch"))
    with pytest.raises(ValueError):
        secrets.bot_check(settings, "roundtrip-test-channel", "v1", lambda _: str(GROUP))
    with pytest.raises(ValueError):
        secrets.bot_check(settings, "preflight", "wrong:tag")
    with pytest.raises(ValueError):
        secrets.read_group(settings, "migration")


@pytest.mark.parametrize("problem", ["public", "symlink", "old", "extra", "duplicate", "binary"])
def test_bad_files_never_passed_to_docker(settings, problem, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("unexpected launch"))
    target = settings / "telegram.env"
    if problem == "public":
        target.chmod(0o644)
    elif problem == "symlink":
        target.unlink()
        target.symlink_to(settings / "api.env")
    else:
        suffix = {
            "old": b"TELEGRAM_BOT_TOKEN=" + TEST_TOKEN.encode() + b"\n",
            "extra": b"DATABASE_URL=synthetic-secret\n",
            "duplicate": b"TELEGRAM_BOT_USERNAME=synthetic_bot\n",
            "binary": b"\x80\xff",
        }
        with target.open("ab") as stream:
            stream.write(suffix[problem])
    with pytest.raises((OSError, ValueError)) as exc:
        secrets.bot_check(settings, "preflight", "v1")
    assert TEST_TOKEN not in str(exc.value) and "synthetic-secret" not in str(exc.value)


@pytest.mark.parametrize("payload", [
    b"invalid", b"[]" , b"x"*4097, b'{"DATABASE_URL":"synthetic-secret"}',
])
def test_malformed_input_fails_without_echo(payload, capsys):
    assert diagnostics.run("preflight", io.BytesIO(payload)) == 1
    assert capsys.readouterr().out == '{"error":"invalid_configuration"}\n'


def test_read_only_probe_from_pipe(monkeypatch, capsys):
    bot = DiagnosticBot()
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **_: httpx.MockTransport(bot))
    values = {"TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_BOT_USERNAME": "synthetic_bot",
              "TELEGRAM_STORAGE_CHAT_ID": str(CHAT), "TELEGRAM_GROUP_CHAT_ID": str(GROUP),
              "PUBLIC_BASE_URL": BASE_URL}
    packet = io.BytesIO(json.dumps(values).encode())
    assert diagnostics.run("preflight", packet) == 0
    assert bot.calls == [
        "getMe", "getChatMenuButton", "getWebhookInfo",
        "getChat", "getChatMember", "getChat", "getChatMember",
    ]
    report = capsys.readouterr().out
    assert json.loads(report)["identity"] == "matched"
    assert all(field not in report for field in values.values())
