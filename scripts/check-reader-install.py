"""Offline test of the signed installer logic and physical switch. No SSH, user music or host ports."""
from hashlib import sha256
import io
from pathlib import Path
import os
import runpy
import subprocess
import sys
import tempfile
from unittest.mock import Mock
import zipfile


ROOT = Path(__file__).resolve().parents[1]
module = runpy.run_path(str(ROOT / "infra/reader_install.py"))
Upgrade = module["Upgrade"]
code = Upgrade.execute.__globals__
pack = runpy.run_path(str(ROOT / "scripts/pack-scheduler.py"))
LAB = "zrd-reader-e2e-1512"
BASE = ("docker", "compose", "-p", LAB, "-f", "tests/live_lab.yaml")
OLD = (*BASE, "-f", "tests/station_old.yaml")
NEW = (*BASE, "-f", "tests/station_new.yaml")
LISTENER = LAB + "-observer"


def shell(*cmd, data=b"", timeout=240):
    return subprocess.run(cmd, cwd=ROOT, check=True, input=data, stdout=subprocess.PIPE,
                          timeout=timeout).stdout


def checks():
    body = b"print(123)\n"
    command = pack["command"](sha256(body).hexdigest())
    bootstrap = command.split(" -IBc '")[1].rstrip("'")
    for data, ok in ((body, True), (b"print(456)", False)):
        result = subprocess.run([sys.executable, "-IBc", bootstrap], input=data,
                                capture_output=True, timeout=8)
        assert (result.stdout.strip() == b"123") == ok
        assert ok or result.returncode and b"blocked=hash" in result.stderr
    code["trusted"] = lambda path, directory=False: None  # Windows host, no root fixture.
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        file = folder / "hello.py"
        file.write_bytes(body)
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            e = zipfile.ZipInfo("hello.py")
            e.create_system = 3
            e.external_attr = 0o100644 << 16
            z.writestr(e, body)
        digest = sha256(data.getvalue()).hexdigest()
        assert module["release_digest"](folder) == digest
        file.write_bytes(body+b" ")
        assert module["release_digest"](folder) != digest
    ops = {k:Mock() for k in ("sql", "run", "health", "current")}
    ops["DC"] = ("dc",)
    obj = Upgrade(ops)
    ops["sql"].return_value = b"f"
    try:
        obj.no_heads()
        raise AssertionError
    except ValueError:
        pass
    assert "--no-deps" in code["UP"] and code["UP"][-1] == "scheduler"
    obj.installed = Mock(return_value=True)
    obj.verify = Mock()
    obj.fence = Mock()
    obj.fenced = float("-inf")
    with tempfile.TemporaryDirectory() as temp:
        flag = Path(temp)/"enabled"
        old_flag, code["FLAG"] = code["FLAG"], flag
        flag.write_bytes(code["ON"])
        try:
            obj.rollback()
            raise AssertionError("rollback over a published head")
        except ValueError:
            assert flag.read_bytes() == code["ON"]
            ops["run"].assert_not_called()
        flag.unlink()
        ops["sql"].return_value = b"t"
        obj.rollback()
        obj.fence.assert_called_once()
        obj.verify.assert_called_once_with(False)
        ops["run"].assert_called_once_with("dc", *code["UP"], seconds=55)
        code["FLAG"] = old_flag
    print("checked=bootstrap,canonical_zip,tampered_bytes,published_head_guard,no_dependencies,rollback")


class PrivateLab(Upgrade):
    # Host identity, root-only filesystem, trusted API slots and service names differ from the VPS.
    def __init__(self):
        super().__init__({"run": self.execute_command, "sql": self.query, "backup": self.backup,
                          "DC": OLD})
        self.updated = NEW
        self.switched = False

    def query(self, data):
        if not self.switched and code["FLAG"].exists():
            shell(*NEW, "run", "--rm", "--no-deps", "--pull", "never", "-T", "activation")
            self.switched = True
        return shell(*NEW, "exec", "-T", "db", "psql", "-X", "-v", "ON_ERROR_STOP=1", "-Atq",
                     "-U", "zrd", "-d", "zrd_lab", data=data).strip()

    def backup(self):
        data = shell(*NEW, "exec", "-T", "db", "pg_dump", "-Fc", "-U", "zrd", "-d", "zrd_lab")
        assert data[:5] == b"PGDMP"
        entries = shell(*NEW, "exec", "-T", "db", "pg_restore", "--list", data=data)
        assert b"track_publications" in entries
        print("lab=backup_verified", flush=True)

    def execute_command(self, *command, seconds):
        if command[-2:] in (("services.radio.handoff", "fence"), ("services.radio.handoff", "verify")):
            command = (*command[:-2], "tests.station_rollout", command[-1])
        assert command[:len(NEW)] in (OLD, NEW)
        return shell(*command, timeout=seconds).strip()

    def service(self, name, field):
        assert name in ("scheduler", "redis", "db", "icecast", "liquidsoap")
        return shell("docker", "inspect", "--format", field, LAB+"-"+name+"-1").strip()

    def unchanged(self):
        return {s:self.service(s, "{{.Id}} {{.State.StartedAt}} {{.State.Running}}")
                for s in ("liquidsoap", "icecast", "redis", "db")}

    def slots(self, initial=True):
        pass  # No production API, no real accounts.

    def installed(self):
        return b"new" in self.service("scheduler", "{{json .Config.Cmd}}")


def exercise():
    os.environ["ZRD_RELEASE"] = "local"
    assert not shell(*NEW, "ps", "-aq").strip()
    for path in (ROOT / ".tmp/air-handoff/activation", ROOT / ".tmp/air-handoff"):
        path.mkdir(parents=True,exist_ok=True)
    old = shell("git", "show", "5a8eb18:services/radio/live.py")
    (ROOT/".tmp/air-handoff/live.py").write_bytes(old)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        fixture = root/"fixture"
        fixture.mkdir()
        source = (ROOT/"infra/reader_install.py").read_bytes()
        (fixture / "install.py").write_bytes(source)
        pin = code["release_digest"](fixture)
        (root/"releases").mkdir()
        fixture.rename(root/"releases"/pin)
        code.update(ROOT=root, STATE=root/"state", MOUNT=root/"state/gate", FLAG=root/"state/gate/enabled",
                    OVERLAY=root/"state/scheduler.yaml", PIN=pin, put=lambda path,body,mode=0o600:path.write_bytes(body))
        try:
            shell(*OLD, "up", "-d", "--pull", "never", "--no-build", "--wait", "--wait-timeout",
                  "65", "db", "redis", "icecast", "scheduler")
            shell(*NEW, "run", "--name", LISTENER, "-d", "--no-deps", "--pull", "never", "-T",
                  "scheduler", "python", "-m", "tests.station_rollout", "observe")
            shell(*OLD, "up", "-d", "--pull", "never", "--no-build", "--no-deps", "liquidsoap")
            lab = PrivateLab()
            lab.execute(source)
            result = shell("docker", "wait", LISTENER).strip()
            print(shell("docker", "logs", LISTENER).decode(), flush=True)
            assert result == b"0"
            assert lab.unchanged() == lab.started
            print("physical_handoff=ok", flush=True)
        finally:
            shell(*NEW, "down", "--volumes", "--remove-orphans")


if __name__ == "__main__":
    checks()
    if sys.argv[1:] == ["lab"]:
        exercise()
