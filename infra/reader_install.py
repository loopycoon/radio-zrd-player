"""Pinned, one-time scheduler-only upgrade. Executed from verified bytes as root, never by sudo."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
from runpy import run_path
import stat
import sys
import tempfile
import time
import zipfile


ROOT = Path("/opt/radio-zrd/ops")
STATE = ROOT / "publication-v1"
MOUNT = STATE / "gate"
FLAG = MOUNT / "enabled"
OVERLAY = STATE / "scheduler.yaml"
PIN = "REPLACE_WITH_RELEASE_SHA256"
MANAGER = "3c53a5227fecd159c50ff1c815103437c8ffac07b966854faa69b7ccb55fe0c2"
TAG = "check-5b0d5566ee3e"
DOCKER = "/usr/bin/docker"
UP = ("up", "-d", "--pull", "never", "--no-build", "--no-deps", "--force-recreate",
      "--wait", "--wait-timeout", "25", "scheduler")
STEP = "entry"
ON = b"contract=1\n"


def require(value):
    if not value:
        raise ValueError("check failed")


def stage(label):
    global STEP
    STEP = label
    print("step=" + label, flush=True)


def trusted(path, directory=False):
    info = path.lstat()
    require(info.st_uid == 0 and not info.st_mode & 0o022)
    if directory:
        require(stat.S_ISDIR(info.st_mode) and path.resolve() == path)
    else:
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)


def put(path, contents, mode=0o600):
    trusted(path.parent, True)
    if os.path.lexists(path):
        trusted(path)
        require(path.read_bytes() == contents and stat.S_IMODE(path.stat().st_mode) == mode)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as dst:
        dst.write(contents)
        os.fchmod(dst.fileno(), mode)
        dst.flush()
        os.fsync(dst.fileno())
    os.replace(dst.name, path)


def release_digest(folder):
    # Reproduce scripts/app-bundle.py from the immutable root-owned extraction.
    trusted(folder, True)
    contents = io.BytesIO()
    with zipfile.ZipFile(contents, "w") as bundle:
        for item in sorted(folder.rglob("*"), key=lambda p:p.as_posix()):
            if item.is_dir():
                trusted(item, True)
                continue
            trusted(item)
            require(item.stat().st_size <= 8*1024*1024)
            record = zipfile.ZipInfo(item.relative_to(folder).as_posix())
            record.create_system = 3
            record.external_attr = (stat.S_IFREG | 0o644) << 16
            bundle.writestr(record, item.read_bytes())
            require(contents.tell() <= 8*1024*1024)
    return hashlib.sha256(contents.getvalue()).hexdigest()


def overlay(folder):
    # A read-only source mount in the already pinned non-root runtime. No new capabilities.
    return f"""services:
  scheduler:
    environment:
      ZRD_PUBLICATION_READER: "1"
    volumes:
      - {folder}/services:/app/services:ro
      - {MOUNT}:/run/zrd-reader:ro
    healthcheck:
      test: ["CMD", "python", "-m", "services.radio.live", "health"]
      interval: 3s
      timeout: 3s
      retries: 6
""".encode("ascii")


def host():
    require(os.geteuid() == 0 and sys.flags.isolated and sys.flags.dont_write_bytecode)
    require(os.uname().nodename.split(".")[0] == "radio-zrd" and re.fullmatch("[0-9a-f]{64}", PIN))
    os.umask(0o077)
    os.chdir("/")
    os.environ.clear()
    os.environ.update(PATH="/usr/sbin:/usr/bin:/sbin:/bin", HOME="/root", LC_ALL="C")
    for path in (*ROOT.parents, ROOT, ROOT / "releases", ROOT / "backups"):
        trusted(path, True)
    require(stat.S_IMODE(ROOT.stat().st_mode) == 0o700)
    manager = ROOT / "manage.py"
    trusted(manager)
    require(hashlib.sha256(manager.read_bytes()).hexdigest() == MANAGER)
    ops = run_path(str(manager))
    return ops, ops["runtime"]()


class Upgrade:
    def __init__(self, ops):
        self.ops = ops
        self.run, self.sql = ops["run"], ops["sql"]
        self.dc = ops["DC"]
        self.updated = (*self.dc, "-f", str(OVERLAY))
        self.folder = ROOT / "releases" / PIN

    def service(self, name, field):
        return self.run(DOCKER, "inspect", "--format", field, "zrd-staging-" + name + "-1")

    def unchanged(self):
        return {s:self.service(s, "{{.Id}} {{.State.StartedAt}} {{.State.Running}}")
                for s in ("liquidsoap", "icecast", "db", "redis", "api-a", "api-b")}

    def slots(self, initial=True):
        slot = self.ops["current"]()
        require(slot in ("api-a", "api-b"))
        if initial:
            require(self.ops["digest_for"](slot) == PIN)
        for name in ("api-a", "api-b"):
            self.ops["health"](name)
            url = "http://127.0.0.1:" + str(self.ops["PORTS"][name])
            data = self.run("/usr/bin/curl", "-q", "--noproxy", "*", "-fsS", "--max-time", "5",
                            "--max-filesize", "65536", url + "/api/v1/health")
            studio = json.loads(data)["studio"]
            require(studio["publication_contract"] == 1 and
                    studio["subscription_channel"] == -1000000008101 and
                    {"publish23", "readers24"}.issubset(studio["extensions"]))
            report = self.run("/usr/bin/curl", "-q", "--noproxy", "*", "-fsS", "--max-time", "8",
                              "--max-filesize", "65536", url + "/_maintenance/studio")
            require(json.loads(report)["publication_readers"]["api_pair"] is True)

    def installed(self):
        expected = b"zrd-staging:" + TAG.encode()
        require(self.service("scheduler", "{{.Config.Image}}") == expected)
        require(self.service("scheduler", "{{.Config.User}} {{.HostConfig.ReadonlyRootfs}}")
                == b"10001:10001 true")
        require(self.service("scheduler", "{{.Image}}") ==
                self.run(DOCKER, "image", "inspect", "--format", "{{.Id}}", expected.decode()))
        current = self.service("scheduler",
            '{{range .Mounts}}{{if eq .Destination "/app/services"}}{{.Source}} {{.RW}}{{end}}{{end}}')
        if not current:
            return False
        require(current == str(self.folder / "services").encode() + b" false")
        return True

    def no_heads(self):
        # Both publication writers and this rollback hold the same advisory lock
        # until commit. A stale reader lease cannot authorize a subsequent writer.
        require(self.sql(b"""
            BEGIN;
            SET LOCAL lock_timeout='4s';
            SELECT pg_advisory_xact_lock(hashtext('zrd.publication.readers'));
            SELECT NOT EXISTS (SELECT FROM zrd_extensions.track_publications)
               AND NOT EXISTS (SELECT FROM zrd_extensions.track_publication_attempts
                                 WHERE status IN ('sending','verifying','uncertain'))
               AND NOT EXISTS (SELECT FROM zrd_extensions.publication_readers WHERE station_id='main'
                    AND ready_at>=clock_timestamp()-interval '15 seconds');
            COMMIT;
        """) == b"t")

    def solo(self, mode):
        return self.run(*self.updated, "run", "--rm", "--no-deps", "--pull", "never", "-T",
                        "scheduler", "python", "-B", "-m", "services.radio.handoff", mode,
                        seconds=530 if mode == "fence" else 26)

    def fence(self):
        stage("wait_for_confirmed_boundary")
        require(self.solo("fence") == b"reader=fence")
        self.fenced = time.monotonic()

    def verify(self, updated):
        require(self.installed() == updated and self.unchanged() == self.started)
        require(self.service("scheduler", "{{.State.Health.Status}}") == b"healthy")
        require(self.solo("verify") == b"reader=verify")
        self.slots(False)

    def activate(self):
        stage("confirm_scheduler")
        self.verify(True)
        put(FLAG, ON, 0o644)
        for _ in range(12):
            if self.sql(b"""
                SELECT EXISTS (SELECT FROM zrd_extensions.publication_readers
                  WHERE station_id='main' AND contract=1 AND ready_at
                  BETWEEN clock_timestamp()-interval '15 seconds' AND clock_timestamp());
            """) == b"t":
                print("result=ok reader=1 release=" + PIN, flush=True)
                return
            time.sleep(1)
        raise ValueError("no lease")

    def rollback(self):
        stage("rollback_guard")
        if FLAG.exists():
            trusted(FLAG)
            require(FLAG.read_bytes() == ON)
            require(self.sql(b"SELECT NOT EXISTS (SELECT FROM zrd_extensions.track_publications);") == b"t")
            FLAG.unlink()
            try:
                time.sleep(18)
                self.no_heads()
            except BaseException:
                put(FLAG, ON, 0o644)
                raise
        else:
            self.no_heads()
        if not self.installed():
            require(self.service("scheduler", "{{.State.Health.Status}}") == b"healthy")
            return
        # Never interrupt a newly issued reservation after the initial gate expired.
        if time.monotonic() - self.fenced > 25:
            self.fence()
        self.no_heads()
        stage("rollback_scheduler")
        self.run(*self.dc, *UP, seconds=55)
        self.verify(False)
        print("rollback=original_scheduler", flush=True)

    def execute(self, source, rollback=False):
        stage("verify_pair")
        self.slots(not rollback)
        self.started = self.unchanged()
        require(all(row.endswith(b" true") for row in self.started.values()))
        self.fenced = float("-inf")
        stage("verify_release")
        require(release_digest(self.folder) == PIN)
        installed = self.installed()
        STATE.mkdir(mode=0o700, exist_ok=True)
        trusted(STATE, True)
        MOUNT.mkdir(mode=0o700, exist_ok=True)
        trusted(MOUNT, True)
        MOUNT.chmod(0o755)
        put(OVERLAY, overlay(self.folder))
        put(STATE / "install.py", source)
        if rollback:
            self.ops["backup"]()
            self.rollback()
            return
        if installed:
            self.activate()
            return
        require(not os.path.lexists(FLAG))
        stage("verify_storage")
        self.no_heads()
        require(self.solo("verify") == b"reader=verify")
        stage("backup")
        self.ops["backup"]()
        self.no_heads()
        self.fence()
        try:
            self.no_heads()
            stage("replace_scheduler_only")
            self.run(*self.updated, *UP, seconds=55)
            self.activate()
        except BaseException:
            failed = STEP
            self.rollback()
            stage(failed)
            raise


def main():
    stage("verified_entry")
    ops, lock = host()
    try:
        rollback = sys.argv[1:] == ["rollback"]
        if rollback:
            script = STATE / "install.py"
            require(Path(__file__) == script)
            trusted(script)
            source = script.read_bytes()
        else:
            source = globals().get("verified")
            require(sys.argv == ["-c"] and isinstance(source, bytes))
        Upgrade(ops).execute(source, rollback)
    finally:
        os.close(lock)


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt):
        raise SystemExit("result=blocked stage=" + STEP) from None
