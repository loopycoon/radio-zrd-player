"""Non-interactive safety cases for the one-time administrator entry point."""

import hashlib
import importlib.util
import json
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.fixture
def wizard(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("wizard", "infra/telegram-setup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "SHM", tmp_path)
    monkeypatch.setattr(module, "BASE", tmp_path / "check-123456789abc" / "app")
    monkeypatch.setenv("SUDO_UID", str(os.getuid()))
    monkeypatch.setattr(module.subprocess, "run", Mock(side_effect=AssertionError("offline only")))
    return module


def test_tty_required(wizard):
    assert wizard.main() == 1
    wizard.subprocess.run.assert_not_called()


def test_file_privacy(wizard, tmp_path):
    uid = os.getuid()
    folder = tmp_path / f"radio-zrd-{uid}"
    folder.mkdir(mode=0o700)
    source = folder / "test.mp3"
    source.write_bytes(b"fixture")
    source.chmod(0o644)
    with pytest.raises(ValueError):
        wizard.read_music(uid)
    source.chmod(0o600)
    assert wizard.read_music(uid) == b"fixture"
    source.rename(folder/"other")
    source.symlink_to("other")
    with pytest.raises(OSError):
        wizard.read_music(uid)


@pytest.mark.parametrize("confirm", ["", "TEST"])
def test_transfer_via_stdin_only(wizard, monkeypatch, confirm, capsys):
    monkeypatch.setattr(wizard, "image_ready", lambda tag: True)
    data = b"fixture"
    digest = hashlib.sha256(data).hexdigest()
    channel = -1000000000012
    secret = "test-only-not-a-real-bot"
    values = {"api": {"TELEGRAM_BOT_TOKEN": secret},
              "telegram": {"TELEGRAM_STORAGE_CHAT_ID": str(channel)}}
    prompts = iter([str(channel), confirm])
    monkeypatch.setattr(wizard.getpass, "getpass", lambda _: next(prompts))
    monkeypatch.setattr(wizard, "read_music", lambda _: data)
    monkeypatch.setattr(wizard, "run_path", lambda _: {
        "ROOT": None, "read_env": lambda _, key: values[key], "target": lambda x: (int(x), None)})
    fake = Mock(return_value=SimpleNamespace(returncode=0, stdout=json.dumps({
        "mode": "test_channel", "test_message_deleted": True, "source_sha256": digest,
        "first_fetch_sha256": digest, "second_fetch_sha256": digest})))
    monkeypatch.setattr(wizard.subprocess, "run", fake)
    if not confirm:
        with pytest.raises(ValueError):
            wizard.upload()
        fake.assert_not_called()
    else:
        assert wizard.upload() == 0
        args, kw = fake.call_args
        assert secret not in repr(args) and secret not in repr(kw["env"])
        packet, raw = kw["input"].split(b"\n", 1)
        assert json.loads(packet)["TELEGRAM_BOT_TOKEN"] == secret and raw == data
    assert secret not in capsys.readouterr().out


@pytest.mark.parametrize("responses,code,count", [
    ([200], 0, 1), ([302], 0, 1), ([503, 200], 0, 2), ([404], 2, 1), ([429], 2, 1),
    ([500], 2, 1), ([503, 503], 2, 2),
    ([OSError("private"), TimeoutError("private")], 2, 2),
])
def test_proxy_only_before_token(wizard, monkeypatch, capsys, responses, code, count):
    client = Mock()
    client.return_value.getresponse.side_effect = [
        SimpleNamespace(status=r) if isinstance(r, int) else r for r in responses]
    monkeypatch.setattr(wizard, "run_path", lambda name: {
        "proxy_url": lambda: "socks5h://127.0.0.1:10808",
        "TelegramHTTPSConnection": client})
    monkeypatch.setattr(wizard, "trusted", lambda path: None)
    monkeypatch.setattr(wizard.time, "sleep", Mock())
    monkeypatch.setattr(wizard.sys, "argv", ["wizard", "--preflight"])
    monkeypatch.setattr(wizard, "sys", SimpleNamespace(argv=["wizard", "--preflight"],
                                                       flags=SimpleNamespace(isolated=True)))
    assert wizard.main() == code
    assert client.call_count == count == client.return_value.close.call_count
    client.assert_called_with("api.telegram.org", timeout=6)
    client.return_value.request.assert_called_with("HEAD", "/", headers={"Connection": "close"})
    assert "private" not in capsys.readouterr().out


def test_bad_proxy_no_network(wizard, monkeypatch):
    client = Mock(side_effect=AssertionError("not allowed"))
    monkeypatch.setattr(wizard, "trusted", lambda path: None)
    monkeypatch.setattr(wizard, "run_path", lambda name: {
        "proxy_url": lambda: "", "TelegramHTTPSConnection": client})
    assert wizard.preflight() == 2
    client.assert_not_called()


@pytest.mark.parametrize("stdout,expected", [
    (b"route=relay TLS=verified HTTP=302 elapsed_ms=8\n", True),
    (b"route=socks5h TLS=verified HTTP=302 elapsed_ms=8\n", False),
    (b"route=relay TLS=verified HTTP=405 elapsed_ms=8\n", False),
    (b"secret\n", False),
])
def test_real_transport_required(wizard, monkeypatch, capsys, stdout, expected):
    fake = Mock(return_value=SimpleNamespace(returncode=0, stdout=stdout))
    monkeypatch.setattr(wizard.subprocess, "run", fake)
    assert wizard.image_ready("check-123456789abc") is expected
    command = fake.call_args.args[0]
    assert "--network=none" in command
    assert "--env=TELEGRAM_PROXY_URL=unix:///run/zrd-telegram/api.sock" in command
    assert "--mount=type=volume,src=zrd-telegram-socket,dst=/run/zrd-telegram,readonly" in command
    assert command[-3:] == ["python", "-m", "services.bot.route_check"]
    assert "secret" not in capsys.readouterr().out


def test_preparation_does_not_run_app_or_use_env_files(wizard, monkeypatch):
    monkeypatch.setattr(wizard, "prepare_image", Mock(return_value=True))
    monkeypatch.setattr(wizard, "image_ready", Mock(return_value=True))
    fake = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(wizard.subprocess, "run", fake)
    assert wizard.prepare_route("check-123456789abc") == 0
    args, kw = fake.call_args
    assert args[0][-1] == "relay" and "--no-build" in args[0]
    assert "api" not in args[0] and "/dev/null" in args[0]
    assert set(kw["env"]) == {"HOME", "PATH", "ZRD_RELEASE", "TELEGRAM_PROXY_URL"}


def test_full_wizard_stops_before_settings_on_network_failure(wizard, monkeypatch):
    monkeypatch.setattr(wizard, "sys", SimpleNamespace(argv=["wizard"], flags=SimpleNamespace(isolated=True)))
    monkeypatch.setattr(wizard.os, "geteuid", lambda: 0)
    monkeypatch.setattr(wizard.os, "isatty", lambda fd: True)
    monkeypatch.setattr(wizard.os, "umask", lambda mask: None)
    monkeypatch.setattr(wizard.resource, "setrlimit", lambda *args: None)
    monkeypatch.setattr(wizard.warnings, "simplefilter", lambda *args: None)
    monkeypatch.setattr(wizard, "trusted", lambda path: None)
    monkeypatch.setattr(wizard, "preflight", lambda: 2)
    monkeypatch.setattr(wizard, "configure", Mock(side_effect=AssertionError("secret access")))
    assert wizard.main() == 2


@pytest.mark.parametrize("webhook,status,allowed", [
    (True, 0, False), (None, 0, False), (False, 2, False), (False, 0, True)
])
def test_activated_webhook_blocks_all_active_probes(wizard, monkeypatch, webhook, status, allowed):
    def connect(directory, on_webhook):
        if webhook is not None:
            on_webhook(webhook)
        return status
    menu = Mock(return_value=0)
    monkeypatch.setattr(wizard, "menu", menu)
    monkeypatch.setattr(wizard, "run_path", lambda _: {
        "connect": connect, "ROOT": None,
        "read_topics": lambda _: {"topics": [{"message_thread_id": 146}]}})
    assert wizard.configure() == (0 if allowed else 2)
    assert menu.call_count == int(allowed)
    if allowed:
        menu.assert_called_once_with(["146"])


def test_menu_rejects_unlisted_topic_before_probe(wizard, monkeypatch):
    inputs = iter(["4", "999", "0"])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    monkeypatch.setattr(wizard.subprocess, "call", Mock(side_effect=AssertionError("probe")))
    assert wizard.menu(["146"]) == 0


def test_container_preflight_before_music_and_token(wizard, monkeypatch):
    runner = Mock(return_value=SimpleNamespace(returncode=2))
    monkeypatch.setattr(wizard.subprocess, "run", runner)
    monkeypatch.setattr(wizard, "read_music", Mock(side_effect=AssertionError("audio")))
    monkeypatch.setattr(wizard, "run_path", Mock(side_effect=AssertionError("credentials")))
    assert wizard.upload() == 2
    args, opts = runner.call_args
    assert args[0][-3:] == ["python", "-m", "services.bot.route_check"]
    assert "--network=none" in args[0] and set(opts["env"]) == {"HOME", "PATH"}
    assert "never" in args[0] and "--log-driver=none" in args[0]

@pytest.mark.parametrize("active,links,choice,code,calls", [
    (True, 0, "MP3", 0, 1), (False, 0, "MP3", 0, 1), (False, 2, "MP3", 0, 1),
    (False, 3, None, 3, 0), (True, 0, "", 2, 0)
])
def test_one_command_never_polls_or_proceeds_after_mismatch(wizard, monkeypatch, active,
                                                            links, choice, code, calls):
    def setup(directory, on_webhook):
        on_webhook(active)
        return 0
    monkeypatch.setattr(wizard, "run_path", lambda _: {
        "connect": setup, "ROOT": None, "verify_invites": lambda _, **kw: links})
    monkeypatch.setattr(wizard, "menu", Mock(side_effect=AssertionError("polling forbidden")))
    monkeypatch.setattr(wizard, "check_owner", Mock(return_value=True))
    monkeypatch.setattr("builtins.input", Mock(return_value=choice) if choice is not None
                        else Mock(side_effect=AssertionError("stopped")))
    upload = Mock(return_value=0)
    monkeypatch.setattr(wizard, "upload", upload)
    assert wizard.configure(initial=True) == code
    assert upload.call_count == calls
    assert wizard.check_owner.call_count == int(links != 3)
    if calls:
        upload.assert_called_once_with(initial=True)


def test_initial_rejects_substitute_audio_before_docker(wizard, monkeypatch):
    monkeypatch.setattr(wizard.pwd, "getpwnam", lambda _: SimpleNamespace(pw_uid=9999))
    monkeypatch.setattr(wizard, "read_music", lambda _: b"x"*20_000_000)
    assert wizard.upload(initial=True) == 2
    wizard.subprocess.run.assert_not_called()


def test_docker_build_confined_to_verified_context(wizard, monkeypatch):
    fake = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(wizard.subprocess, "run", fake)
    assert wizard.prepare_image("check-123456789abc")
    argv, kwargs = fake.call_args
    assert argv[0] == ["/usr/bin/docker", "build", "--quiet", "--target", "staging",
                       "-f", "infra/Dockerfile", "-t", "zrd-staging:check-123456789abc", "."]
    assert kwargs["cwd"] == wizard.BASE and set(kwargs["env"]) == {"PATH", "HOME"}
    with pytest.raises(ValueError):
        wizard.prepare_image("other")
    fake.assert_called_once()

@pytest.mark.parametrize("admin,expected", [(True, True), (False, False)])
def test_both_approved_people_checked(wizard, monkeypatch, admin, expected):
    check = Mock(side_effect=[True, admin])
    monkeypatch.setattr(wizard, "check_member", check)
    helper = {"closed_binding": lambda: {"owner": "101", "admin": "102"}}
    assert wizard.check_owner(helper) is expected
    assert [call.args[1:] for call in check.call_args_list] == [("owner", 101), ("admin", 102)]


def test_resuming_menu_does_not_repeat_database_or_mp3(wizard, monkeypatch):
    wizard.BASE.mkdir(parents=True)
    tag = wizard.BASE.parent.name
    pair = ("first", "second")
    def configured(*, initial, verified_links):
        assert initial
        verified_links.append(pair)
        return 0
    setup = Mock(side_effect=configured)
    monkeypatch.setattr(wizard, "configure", setup)
    revoke = Mock()
    monkeypatch.setattr(wizard, "revoke_finished", revoke)
    launch, site, menu = Mock(return_value=0), Mock(return_value=0), Mock(side_effect=[2, 0])
    helper = {}
    modules = {wizard.CONNECT: helper, wizard.LAUNCH: {"launch": launch},
               wizard.SITE: {"activate": site}, wizard.MENU: {"configure": menu}}
    monkeypatch.setattr(wizard, "run_path", lambda name: modules[wizard.BASE.__class__(name)])
    assert wizard.closed_steps(tag) == 2
    assert not (wizard.BASE.parent / "finished").exists()
    revoke.assert_not_called()
    assert wizard.closed_steps(tag) == 0
    launch.assert_called_once_with(helper, tag, pair)
    setup.assert_called_once()
    site.assert_called_once()
    assert menu.call_count == 2 and (wizard.BASE.parent / "finished").exists()
    revoke.assert_called_once_with(tag)


def test_failed_closed_launch_never_changes_site_or_menu(wizard, monkeypatch):
    wizard.BASE.mkdir(parents=True)
    monkeypatch.setattr(wizard, "configure", Mock(return_value=0))
    monkeypatch.setattr(wizard, "run_path", lambda name: {str(wizard.CONNECT): {},
                        str(wizard.LAUNCH): {"launch": lambda *args: 2}}[name])
    assert wizard.closed_steps(wizard.BASE.parent.name) == 2
    assert not (wizard.BASE.parent / "app-ready").exists()


@pytest.mark.parametrize("value,ok", [(True, True), (False, False), (1, False), (None, False)])
def test_diagnostic_owner_status_no_session(wizard, value, ok, capsys):
    api = Mock()
    person = {"id": 123456, "is_bot": False}
    api.call.side_effect = [dict(user=person, status="restricted", is_member=value),
                            dict(user=person, status="creator")]
    helper = {"ROOT": None, "Telegram": lambda _: api, "Stop": ValueError,
              "membership_chats": lambda: [-10, -11],
              "read_env": lambda *args: {"OWNER_TELEGRAM_ID": "123456", "TELEGRAM_BOT_TOKEN": "fake"}}
    assert wizard.check_member(helper, "owner", 123456) is ok
    assert [c.args for c in api.call.call_args_list] == [
        ("getChatMember", {"chat_id": c, "user_id": 123456}) for c in (-10, -11)]
    out = capsys.readouterr().out
    assert "123456" not in out and "fake" not in out


@pytest.mark.parametrize("outcome", ["expired", "ambiguous", "ok"])
def test_verify_audio_after_confirmation_and_never_repeat(wizard, monkeypatch, outcome):
    data = b"x"*20_000_000
    digest = hashlib.sha256(data).hexdigest()
    wizard.BASE.mkdir(parents=True)
    monkeypatch.setattr(wizard, "CC0_SHA256", digest)
    monkeypatch.setattr(wizard, "image_ready", lambda _: True)
    monkeypatch.setattr(wizard.pwd, "getpwnam", lambda _: SimpleNamespace(pw_uid=9999))
    monkeypatch.setattr(wizard, "read_music", Mock(side_effect=[data,
                        FileNotFoundError() if outcome == "expired" else data]))
    answers = iter(["-1000000000012", "TEST"])
    monkeypatch.setattr(wizard.getpass, "getpass", lambda _: next(answers))
    values = {"api": {"TELEGRAM_BOT_TOKEN": "fixture"},
              "telegram": {"TELEGRAM_STORAGE_CHAT_ID": "-1000000000012"}}
    monkeypatch.setattr(wizard, "run_path", lambda _: {
        "ROOT": None, "read_env": lambda _, key: values[key], "target": lambda x: (int(x), None)})
    fake = Mock(return_value=SimpleNamespace(returncode=int(outcome != "ok"), stdout=json.dumps({
        "mode": "test_channel", "test_message_deleted": True, "source_sha256": digest,
        "first_fetch_sha256": digest, "second_fetch_sha256": digest})))
    monkeypatch.setattr(wizard.subprocess, "run", fake)
    if outcome == "expired":
        with pytest.raises(FileNotFoundError):
            wizard.upload(initial=True)
        fake.assert_not_called()
        return
    for _ in range(2):
        assert wizard.upload(initial=True) == (0 if outcome == "ok" else 2)
    fake.assert_called_once()
