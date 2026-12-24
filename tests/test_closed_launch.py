"""First-launch tests. Synthetic settings, fake Docker and curl, no sockets or database."""

import fcntl
import importlib.util
import json
import os
from pathlib import Path
from runpy import run_path
import stat
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


TAG = "check-123456abcdef"
TOKEN = "123456:" + "x" * 30
OWNER = "44445555"
ADMIN = "77778888"
CHAT = "-1000000000099"
PRIVATE = b"synthetic-private-diagnostic"
INVITES = ("https://t.me/+SyntheticPrivate_99", "https://t.me/Synthetic_Public")


@pytest.fixture
def lab(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("closed", "infra/closed-launch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    helper = run_path("infra/connect-telegram.py")
    root = tmp_path / "settings"
    root.mkdir(mode=0o700)
    helper["ROOT"] = root
    helper["closed_binding"] = Mock(return_value={
        "owner": OWNER, "admin": ADMIN, "bot": "syntheticbot",
    })
    helper["save_env"](root, "api", TELEGRAM_BOT_TOKEN=TOKEN, PUBLIC_BASE_URL=helper["ORIGIN"])
    helper["save_env"](root, "owner", OWNER_TELEGRAM_ID=OWNER)
    helper["save_env"](root, "telegram", TELEGRAM_STORAGE_CHAT_ID="-1000000000088",
                       TELEGRAM_GROUP_CHAT_ID=CHAT, TELEGRAM_BOT_USERNAME="SyntheticBot")
    helper["save"](root, "topics.json",
                   '{"schema_version":1,"community_group_id":' + CHAT +
                   ',"topics":[{"name":"demo","message_thread_id":42}]}')

    def forbidden(*args, **kwargs):
        pytest.fail("No real commands or sockets")

    monkeypatch.setattr(mod.subprocess, "run", forbidden)
    monkeypatch.setattr(mod.socket, "socket", forbidden)
    mod.BASE = Path("/opt/radio-zrd") / TAG / "app"
    mod.ROOT = root
    mod.sys = SimpleNamespace(flags=SimpleNamespace(isolated=True))
    mod.os = SimpleNamespace(**vars(os))
    mod.os.geteuid = lambda: 0
    mod.os.isatty = lambda n: True
    mod.os.fchown = Mock()
    mod.Path = Mock(wraps=Path)
    mod.Path.cwd.return_value = mod.BASE
    state = SimpleNamespace(
        mod=mod, root=root, helper=helper, calls=[], ids=(0, 10001), confirmation="CLOSED",
        conflict=None, failure=None, health=b"200", admin=b"401",
        binding=b"127.0.0.1:18780", route=b"route=relay TLS=verified HTTP=302 elapsed_ms=27\n",
    )

    def fstat(fd):
        original = os.fstat(fd)
        if stat.S_IMODE(original.st_mode) != 0o440:
            return original
        fields = list(original)
        fields[stat.ST_UID], fields[stat.ST_GID] = state.ids
        return os.stat_result(fields)

    mod.os.fstat = fstat
    probe = Mock()
    probe.__enter__ = Mock(return_value=probe)
    probe.__exit__ = Mock(return_value=False)
    mod.socket = SimpleNamespace(socket=Mock(return_value=probe), AF_INET=2, SOCK_STREAM=1)
    state.bind = probe.bind
    state.prompt = Mock(side_effect=lambda _: state.confirmation)
    monkeypatch.setattr("builtins.input", state.prompt)
    monkeypatch.setattr("getpass.getpass", forbidden)

    def provision(directory):
        assert directory == root
        for name in mod.DATABASE_FILES:
            with (root / name).open("x") as handle:
                handle.write("synthetic-test\n")

    state.init = Mock(side_effect=provision)
    mod.run_path = Mock(return_value={"init_database": state.init})

    def run(argv, **kwargs):
        state.calls.append((argv, kwargs))
        assert argv[0] in ("/usr/bin/docker", "/usr/bin/curl")
        assert kwargs["cwd"] == mod.BASE and 0 < kwargs["timeout"] <= 600
        assert kwargs["env"] == {"PATH": "/usr/bin:/bin", "HOME": "/root", "ZRD_RELEASE": TAG}
        assert kwargs["stdin"] == kwargs["stderr"] == mod.subprocess.DEVNULL
        assert kwargs["stdout"] in (mod.subprocess.PIPE, mod.subprocess.DEVNULL)
        assert not kwargs.get("shell")
        output = b""
        if "--filter" in argv and state.conflict == argv[1]:
            output = b"existing-installation"
        if argv[0].endswith("curl"):
            assert argv[1] == "-q" and "--noproxy" in argv and "--location" not in argv
            assert argv[-1].startswith("http://127.0.0.1:18780/api/v1/")
            output = state.health if argv[-1].endswith("/health") else state.admin
        if "port" in argv:
            output = state.binding
        if "exec" in argv:
            output = state.route
        if state.failure in argv:
            return SimpleNamespace(returncode=1, stdout=PRIVATE, stderr=PRIVATE)
        return SimpleNamespace(returncode=0, stdout=output)

    mod.subprocess = SimpleNamespace(DEVNULL=mod.subprocess.DEVNULL, PIPE=mod.subprocess.PIPE,
                                     run=Mock(side_effect=run))
    state.launch = lambda invites=None: mod.launch(helper, TAG, invites=invites)
    state.commands = lambda: [args for args, _ in state.calls]
    return state


def snapshot(root):
    return {p.name: (p.stat().st_ino, p.read_bytes()) for p in root.iterdir()}


def private(lab, capsys):
    out, err = capsys.readouterr()
    assert not err
    for data in (TOKEN, OWNER, ADMIN, CHAT, PRIVATE.decode(), *INVITES):
        assert data not in out + repr(lab.calls) + repr(lab.prompt.call_args_list)
    return out


def test_closed_launch_provisions_new_database_once_and_only_loopback(lab, capsys):
    assert lab.launch() == 0
    lab.helper["closed_binding"].assert_called_once_with()
    lab.prompt.assert_called_once()
    assert "CLOSED" in lab.prompt.call_args.args[0]
    lab.init.assert_called_once_with(lab.root)
    lab.bind.assert_called_once_with(("127.0.0.1", 18780))
    lab.mod.run_path.assert_called_once_with(str(lab.mod.BASE / "infra/secrets.py"))
    assert lab.mod.os.fchown.call_count == 2
    assert lab.mod.os.fchown.call_args.args[1:] == (0, 10001)
    for name, mode, text in (("telegram-token", 0o440, TOKEN + "\n"),
                             ("verified-invites", 0o440, '["",""]'),
                             ("closed.env", 0o600, f"INITIAL_ADMIN_TELEGRAM_ID={ADMIN}\n")):
        path = lab.root / name
        assert path.read_text() == text
        assert stat.S_IMODE(path.stat().st_mode) == mode and path.stat().st_nlink == 1
    commands = lab.commands()
    compose = [a for a in commands if a[:2] == ["/usr/bin/docker", "compose"] and "version" not in a]
    assert all(a[:len(lab.mod.COMPOSE)] == list(lab.mod.COMPOSE) for a in compose)
    start = [a for a in compose if "up" in a or "run" in a]
    assert [a[-1] for a in start] == ["db", "migration", "liquidsoap", "api"]
    assert "--wait" in start[0] and "--wait" in start[3]
    assert {"--rm", "--no-deps", "-T", "--profile", "maintenance"}.issubset(start[1])
    assert {"--no-build", "--pull", "never", "--no-deps"}.issubset(start[3])
    assert commands[-1][-6:] == ["exec", "-T", "api", "python", "-m", "services.bot.route_check"]
    message = private(lab, capsys)
    assert "closed=ready" in message
    assert "Артём — Owner" in message and "Станислав — Admin" in message
    assert "только при входе в Mini App" in message
    before = snapshot(lab.root)
    lab.calls.clear()
    assert lab.launch() == 2 and not lab.calls and snapshot(lab.root) == before
    lab.init.assert_called_once()


@pytest.mark.parametrize("reason", ["tty", "uid", "isolation", "tag", "directory", "cancel", "lock"])
def test_blocked_before_commands_or_binding_lookup(lab, reason, capsys):
    tag = TAG
    mod = lab.mod
    lock = None
    if reason == "tty":
        mod.os.isatty = lambda n: False
    if reason == "uid":
        mod.os.geteuid = lambda: 10001
    if reason == "isolation":
        mod.sys.flags.isolated = False
    if reason == "tag":
        tag = "check-123456abcdef/.."
    if reason == "directory":
        lab.root.chmod(0o750)
    if reason == "cancel":
        lab.confirmation = ""
    if reason == "lock":
        lock = os.open(lab.root, os.O_DIRECTORY | os.O_RDONLY)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        assert mod.launch(lab.helper, tag) == 2
        assert not lab.calls
        lab.helper["closed_binding"].assert_not_called()
        lab.init.assert_not_called()
        private(lab, capsys)
    finally:
        if lock is not None:
            os.close(lock)


@pytest.mark.parametrize("value", ["", "0", "-1", "12\nX=bad", "0004", OWNER, "123456", str(2**52),
                                   None, True, 987654])
def test_denies_invalid_or_duplicate_admin_binding(lab, value, capsys):
    lab.helper["closed_binding"].return_value["admin"] = value
    before = snapshot(lab.root)
    assert lab.launch() == 2 and snapshot(lab.root) == before
    lab.init.assert_not_called()
    private(lab, capsys)


@pytest.mark.parametrize("changes", [
    {"owner": "22223333"}, {"owner": None}, {"bot": "AnotherBot"}, {"bot": None},
    {"bot": "syntheticbot\n"}, {"extra": "unknown"},
])
def test_owner_or_bot_conflict_blocks_every_write(lab, changes, capsys):
    lab.helper["closed_binding"].return_value.update(changes)
    before = snapshot(lab.root)
    assert lab.launch() == 2 and snapshot(lab.root) == before
    lab.init.assert_not_called()
    lab.mod.os.fchown.assert_not_called()
    assert "access_configuration" in private(lab, capsys)


def test_missing_package_binding_has_no_prompt_fallback(lab, capsys):
    lab.helper["closed_binding"].side_effect = ValueError(PRIVATE.decode())
    before = snapshot(lab.root)
    assert lab.launch() == 2 and snapshot(lab.root) == before
    lab.prompt.assert_called_once()
    lab.init.assert_not_called()
    private(lab, capsys)


@pytest.mark.parametrize("file", ["postgres.env", "migration.env", "runtime.env", "dangling"])
def test_even_one_database_file_prevents_all_changes(lab, file):
    if file == "dangling":
        (lab.root / "postgres.env").symlink_to("missing")
    else:
        (lab.root / file).write_bytes(PRIVATE)
    assert lab.launch() == 2 and not lab.calls
    lab.init.assert_not_called()
    assert not (lab.root / "telegram-token").exists()


@pytest.mark.parametrize("resource", ["volume", "container", "network", "port"])
def test_existing_installation_is_never_touched(lab, resource, capsys):
    lab.conflict = resource
    if resource == "port":
        lab.bind.side_effect = OSError(PRIVATE)
    before = snapshot(lab.root)
    assert lab.launch() == 2 and snapshot(lab.root) == before
    lab.init.assert_not_called()
    assert all("up" not in a and "run" not in a for a in lab.commands())
    assert "existing_project_or_port" in private(lab, capsys)


@pytest.mark.parametrize("problem", ["ok", "owner", "group", "mode", "token", "link", "admin"])
def test_existing_reusable_access_files_require_exact_match(lab, problem, capsys):
    path = lab.root / "telegram-token"
    path.write_text((TOKEN if problem != "token" else TOKEN.upper()) + "\n")
    path.chmod(0o600 if problem == "mode" else 0o440)
    if problem == "link":
        os.link(path, lab.root / "other")
    if problem == "group":
        lab.ids = (0, 0)
    if problem == "owner":
        lab.ids = (1, 10001)
    stored = lab.root / "verified-invites"
    stored.write_bytes(b'["",""]')
    stored.chmod(0o440)
    lab.helper["save"](lab.root, "closed.env",
                       "INITIAL_ADMIN_TELEGRAM_ID=" + (OWNER if problem == "admin" else ADMIN) + "\n")
    before = snapshot(lab.root)
    assert lab.launch() == (0 if problem == "ok" else 2)
    assert {k: v for k, v in snapshot(lab.root).items() if k in before} == before
    assert lab.init.call_count == int(problem == "ok")
    lab.mod.os.fchown.assert_not_called()
    private(lab, capsys)


@pytest.mark.parametrize("existing", [True, False])
def test_verified_invites_are_a_private_json_secret_only(lab, existing, capsys):
    path = lab.root / "verified-invites"
    expected = json.dumps(INVITES, separators=(",", ":")).encode("utf-8")
    if existing:
        path.write_bytes(expected)
        path.chmod(0o440)
        inode = path.stat().st_ino
    assert lab.launch(INVITES) == 0
    assert path.read_bytes() == expected
    assert stat.S_IMODE(path.stat().st_mode) == 0o440 and path.stat().st_nlink == 1
    if existing:
        assert path.stat().st_ino == inode
    for other in lab.root.glob("*.env"):
        assert all(link.encode() not in other.read_bytes() for link in INVITES)
    private(lab, capsys)


@pytest.mark.parametrize("problem", ["content", "mode", "owner", "group", "link", "newline", "empty"])
def test_invite_secret_conflict_blocks_all_writes(lab, problem, capsys):
    path = lab.root / "verified-invites"
    data = INVITES[::-1] if problem == "content" else INVITES
    path.write_text(json.dumps(data, separators=(",", ":")) + ("\n" if problem == "newline" else ""))
    path.chmod(0o600 if problem == "mode" else 0o440)
    if problem == "owner":
        lab.ids = (1, 10001)
    if problem == "group":
        lab.ids = (0, 0)
    if problem == "link":
        os.link(path, lab.root / "other")
    before = snapshot(lab.root)
    assert lab.launch(None if problem == "empty" else INVITES) == 2
    assert snapshot(lab.root) == before
    lab.init.assert_not_called()
    lab.mod.os.fchown.assert_not_called()
    private(lab, capsys)


@pytest.mark.parametrize("invalid", [
    (), INVITES[:1], INVITES + INVITES, list(INVITES), ("", INVITES[1]), (INVITES[0], None),
    (INVITES[0], "https://invalid.example/test"), (INVITES[0] + "\n", INVITES[1]),
])
def test_no_partial_or_malformed_invites(lab, capsys, invalid):
    before = snapshot(lab.root)
    assert lab.launch(invalid) == 2 and snapshot(lab.root) == before
    lab.init.assert_not_called()
    private(lab, capsys)


@pytest.mark.parametrize("step", ["inspect", "config", "db", "migration", "api", "exec"])
def test_abort_on_first_error_no_cleanup_reset_or_automatic_resume(lab, step, capsys):
    lab.failure = step
    assert lab.launch() == 2
    assert step in lab.commands()[-1]
    assert not any(set(a) & {"down", "prune", "rm", "stop", "restart"} for a in lab.commands())
    if lab.init.called:
        before = snapshot(lab.root)
        lab.calls.clear()
        assert lab.launch() == 2 and not lab.calls
        assert snapshot(lab.root) == before
    assert "closed=blocked" in private(lab, capsys)


@pytest.mark.parametrize("field,value", [
    ("binding", b"0.0.0.0:18780"), ("health", b"302"), ("admin", b"200"),
    ("admin", b"403"), ("route", b"route=socks5h TLS=verified HTTP=200 elapsed_ms=27"),
    ("route", PRIVATE),
])
def test_unexpected_postcondition_never_reports_success(lab, field, value, capsys):
    setattr(lab, field, value)
    assert lab.launch() == 2
    assert "closed=ready" not in private(lab, capsys)
