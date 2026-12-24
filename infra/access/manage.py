"""Pinned operator entry point. Never evaluate an uploaded command or Compose file."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path("/opt/radio-zrd/ops")
TAG = "check-5b0d5566ee3e"
BASE = ROOT.parent / TAG / "app"
RELEASES = ROOT / "releases"
NGINX = "e35a143feec6056fbc3fee8b74d2c9f652d956a108505a478bd96e54cd209b28"
DC = ("/usr/bin/docker", "compose", "--env-file", "/dev/null", "-f", "infra/staging.yaml",
      "-f", "infra/live/compose.yaml")
OPS = (*DC, "-f", str(ROOT / "overlay.yaml"))
PORTS = {"api": 18780, "api-a": 18781, "api-b": 18782}
STATION = ("redis", "icecast", "scheduler", "liquidsoap")
ACTIONS = ("status", "logs", "deploy", "restart", "migrate", "rollback", "telegram", "activate",
           *("restart-" + s for s in STATION))
CURL = ("/usr/bin/curl", "-q", "--noproxy", "*", "-sS", "--max-time", "7",
        "--output", "/dev/null", "--write-out", "%{http_code}")
HASH = r"[0-9a-f]{64}"
stage = "entry"


def require(value):
    if not value:
        raise ValueError("operation refused")


def mark(value):
    global stage
    stage = value
    print("step=" + value, flush=True)


def runtime():
    require(os.geteuid() == 0 and sys.flags.isolated and sys.flags.dont_write_bytecode)
    require(Path(__file__).absolute() == ROOT / "manage.py")
    os.umask(0o077)
    os.chdir(ROOT)
    for directory in (ROOT, BASE, BASE / "infra", *ROOT.parents, BASE.parent):
        info = directory.lstat()
        require(directory.resolve() == directory and info.st_uid == 0 and not info.st_mode & 0o022)
    lock = os.open(ROOT, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return lock


def binding():
    data = json.loads((BASE / "infra/closed-binding.json").read_bytes())
    require(data["bot"] == "radio_zrd_example_bot" and re.fullmatch(HASH, data["invite_digest"]))
    return data


def run(*args, folder=None, seconds=60, data=b"", output=subprocess.PIPE, check=True):
    env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root", "ZRD_RELEASE": TAG,
           "LC_ALL": "C", "ZRD_APP": str(folder or ROOT),
           "TELEGRAM_MAIN_INVITE_SHA256": binding()["invite_digest"],
           "ZRD_BOUND_ADMIN": str(int(binding()["admin"])), "ZRD_BOUND_OWNER": str(int(binding()["owner"]))}
    res = subprocess.run(list(args), input=data, cwd=BASE, env=env, timeout=seconds,
                         stdout=output, stderr=subprocess.DEVNULL, check=check)
    return (res.stdout or b"").strip()


def sql(data):
    return run(*DC, "exec", "-T", "db", "psql", "-X", "-v", "ON_ERROR_STOP=1", "-Atq",
               "-U", "zrd", "-d", "zrd", data=data)


def backup():
    mark("backup")
    dump = ROOT / "backups" / (str(time.time_ns()) + ".dump")
    require(shutil.disk_usage(ROOT).free > 2**30)
    with dump.open("xb") as out:
        run(*DC, "exec", "-T", "db", "pg_dump", "-Fc", "-U", "zrd", "-d", "zrd",
            output=out, seconds=240)
        out.flush()
        os.fsync(out.fileno())
    # pg_restore inherits the OS offset, not the BufferedReader's logical position.
    with dump.open("rb", buffering=0) as inp:
        require(inp.read(5) == b"PGDMP")
        require(os.lseek(inp.fileno(), 0, os.SEEK_SET) == 0)
        mark("backup_verify")
        subprocess.run([*DC, "exec", "-T", "db", "pg_restore", "--list"], stdin=inp, cwd=BASE,
                       env={"PATH": "/usr/bin:/bin", "HOME": "/root", "ZRD_RELEASE": TAG},
                       check=True, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def site():
    return run_path(str(BASE / "infra/closed-site.py"))


def render(original, service):
    before = b"proxy_pass http://127.0.0.1:18780"
    require(hashlib.sha256(original).hexdigest() == NGINX and original.count(before) == 4)
    return original.replace(before, b"proxy_pass http://127.0.0.1:" + str(PORTS[service]).encode())


def current():
    data = site()["_site"]()
    original = (ROOT / "original.nginx").read_bytes()
    return next(s for s in PORTS if data == render(original, s))


def write(name, value):
    with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as pending:
        pending.write(value.encode("ascii"))
        pending.flush()
        os.fsync(pending.fileno())
    os.replace(pending.name, ROOT / name)


def digest_for(slot):
    if slot == "api":
        return "original"
    digest = (ROOT / slot).read_text("ascii")
    require(re.fullmatch(HASH, digest))
    return digest


def import_release(digest, data=None):
    require(re.fullmatch(HASH, digest))
    target = RELEASES / digest
    if target.is_dir():
        return target
    require(shutil.disk_usage(ROOT).free > 2**30)
    source = run_path(str(ROOT / "bundle.py"))
    with tempfile.TemporaryDirectory(dir=RELEASES) as temporary:
        path = Path(temporary) / "app"
        path.mkdir(mode=0o700)
        if data is None:
            source["receive"](digest, path)
        else:
            require(hashlib.sha256(data).hexdigest() == digest)
            source["unpack"](data, path)
        path.rename(target)
    return target


def health(slot):
    url = "http://127.0.0.1:" + str(PORTS[slot])
    for path, status in [("/", b"200"), ("/api/v1/health", b"200"),
                         ("/api/v1/uploads/options", b"401"), ("/radio/first", b"401")]:
        require(run(*CURL, url + path) == status)
    if slot != "api":
        require(run(*CURL, url + "/api/v1/admin/testers") == b"401")


def prepare(slot, digest):
    mark("prepare_" + slot)
    require(slot in ("api-a", "api-b") and slot != current() and re.fullmatch(HASH, digest))
    folder = RELEASES / digest
    require(folder.is_dir())
    # Refuse to replace a slot with a draining listener or upload.
    in_use = run("/usr/bin/ss", "-Htn", "state", "established", "dport", "=",
                 ":" + str(PORTS[slot]))
    require(not in_use)
    run(*OPS, "up", "-d", "--no-build", "--pull", "never", "--no-deps", "--force-recreate",
        "--wait", "--wait-timeout", "75", slot, folder=folder, seconds=110)
    health(slot)
    write(slot, digest)


def switch(slot, previous):
    mark("switch_" + slot)
    helpers = site()
    original = (ROOT / "original.nginx").read_bytes()
    before, after = render(original, previous), render(original, slot)
    require(previous != slot and helpers["_site"]() == before)
    helpers["_test"](before)
    health(slot)
    try:
        helpers["_write"](helpers["SITE"], after, 0o644, replace=before)
        helpers["_reload"](after, active=True)
        if slot != "api":
            for delay in (0, .3, 1):
                time.sleep(delay)
                if helpers["_curl"]("/api/v1/admin/testers") == b"401":
                    break
            else:
                raise RuntimeError
        write("previous", digest_for(previous))
    except BaseException:
        if helpers["_site"]() == after:
            helpers["_write"](helpers["SITE"], before, 0o644, replace=after)
            helpers["_reload"](before, active=True)
        raise
    print("app=ready release=" + digest_for(slot), flush=True)


def probe(mode):
    require(mode in ("check", "menu"))
    mark("telegram_" + mode)
    raw = run(*OPS, "run", "--rm", "--no-deps", "--pull", "never", "-T", "ops-probe",
              "python", "-B", "-m", "ops_probe", mode, seconds=125, check=False)
    for line in raw.splitlines():
        if re.fullmatch(rb"(?:group=verified bot=administrator|(?:admin|owner)(?:_menu)?="
                        rb"(?:member|missing|unavailable|verified|other|unknown)|"
                        rb"invite=(?:verified|unconfirmed)|menu=verified|telegram=ready|"
                        rb"blocked=(?:binding|identity|group|admin|owner|invite|read_menu|menu))", line):
            print(line.decode("ascii"), flush=True)
    require((b"telegram=ready" if mode == "check" else b"menu=verified") in raw.splitlines())


def activate():
    # Only the pinned, one-time Owner approval. A later Dashboard decision wins.
    initial = (ROOT / "first").read_text("ascii")
    before = current()
    require(re.fullmatch(HASH, initial))
    mode = sql(b"SELECT revision,coalesce(chat_id,0) FROM beta_access WHERE singleton;")
    require(mode in (b"1|0", b"2|-1000000008102"))
    probe("check")
    if before == "api":
        prepare("api-a", initial)
    else:
        require(digest_for(before) == initial)
    if mode == b"1|0":
        mark("owner_approval")
        require(sql((ROOT / "approve.psql").read_bytes()) == b"group_beta=active")
    if before == "api":
        switch("api-a", before)
    probe("menu")
    print("beta=active polling=off", flush=True)


def report(slot, logs=False):
    print("active=" + slot + " release=" + digest_for(slot))
    for name in (slot, *STATION, "db"):
        fmt = "{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}"
        state = run("/usr/bin/docker", "inspect", "--format", fmt,
                    "zrd-staging-" + name + "-1", check=False)
        if re.fullmatch(rb"[a-z]+(?: [a-z]+)?", state):
            print(name + "=" + state.decode("ascii"))
        if logs:
            # Never forward application-controlled log text or terminal escapes.
            raw = run("/usr/bin/docker", "logs", "--tail", "200", "--since", "6h",
                      "zrd-staging-" + name + "-1", check=False)
            for code in (b"membership_unavailable", b"membership_required", b"invalid_launch",
                         b"invalid_session", b"forbidden", b"off_air", b"slow_down",
                         b"media_unavailable", b"upload_uncertain", b"ERROR", b"Traceback"):
                count = raw.count(code)
                if count:
                    print(f"{name} {code.decode()}={count}")
    health(slot)
    print("health=ok protected=yes")


def command(action):
    require(action in ACTIONS)
    lock = runtime()
    try:
        now = current()
        if action in ("status", "logs"):
            report(now, action == "logs")
        elif action == "telegram":
            probe("check")
        elif action == "activate":
            activate()
        elif action.startswith("restart-"):
            name = action.removeprefix("restart-")
            require(name in STATION)
            run(*DC, "restart", "--no-deps", name, seconds=90)
        else:
            if action in ("deploy", "migrate"):
                import select
                require(select.select([sys.stdin], [], [], 10)[0])
                digest = sys.stdin.buffer.readline(68).decode("ascii").strip()
                folder = import_release(digest)
                if action == "migrate":
                    require(any((folder / "migrations/extensions").glob("*.py")))
                    backup()
                    mark("extension_migration")
                    out = run(*OPS, "--profile", "extensions", "run", "--rm", "--no-deps",
                              "--pull", "never", "-T", "ops-ddl", folder=folder, seconds=180)
                    require(out == b"extension_migration=ready")
                    return
            elif action == "rollback":
                digest = (ROOT / "previous").read_text("ascii")
            else:
                require(action == "restart" and now != "api")
                digest = digest_for(now)
            if digest == "original":
                slot = "api"
            else:
                slot = "api-b" if now == "api-a" else "api-a"
                prepare(slot, digest)
            switch(slot, now)
        print("result=ok")
    finally:
        os.close(lock)


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 2)
        command(sys.argv[1])
    except (Exception, KeyboardInterrupt):
        print("result=blocked stage=" + stage)
        sys.exit(2)
