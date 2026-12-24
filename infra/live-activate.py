"""An additive, fixed upgrade of the verified two-person installation. No sudo grant."""

import fcntl
import hashlib
import os
from pathlib import Path
import re
from runpy import run_path
import subprocess
import sys
import time

BASE = Path(__file__).absolute().parents[1]
RELEASE = BASE.parent
PRIOR = Path("/opt/radio-zrd/check-6e450a868876")
TAG = RELEASE.name
DOCKER = "/usr/bin/docker"
COMPOSE = (DOCKER, "compose", "--env-file", "/dev/null", "-f", "infra/staging.yaml",
           "-f", "infra/live/compose.yaml")
ORIGINAL = "6e450a8688765af13594b60ffb3dabf010e450ab7ff5f0c7ab51d36f1d9975bb"


def require(condition):
    if not condition:
        raise ValueError("live check failed")


def render(site, original):
    """Only add a closed stream and the exact ingest cap to the known HTTPS server."""
    legacy = site["render"](original)
    require(legacy.count(b"client_max_body_size 21m;") == 3)
    updated = legacy.replace(b"client_max_body_size 21m;", b"client_max_body_size 24000000;")
    updated = updated.replace(b"location ^~ /api/v1/ {",
                              b"location ^~ /api/v1/ {\n        proxy_read_timeout 300s;")
    stream = b"""
    location = /radio/first {
        access_log off;
        limit_except GET { deny all; }
        proxy_http_version 1.1;
        proxy_set_header Host radio-zrd.example.invalid;
        proxy_set_header Connection "";
        proxy_set_header Cookie $http_cookie;
        proxy_set_header Icy-MetaData $http_icy_metadata;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_buffering off;
        proxy_cache off;
        proxy_pass http://127.0.0.1:18780;
    }
"""
    index = updated.index(b"    location = /closed/")
    return updated[:index] + stream + updated[index:]


def run(*args, timeout=90, output=subprocess.DEVNULL):
    result = subprocess.run(
        args, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
        env={"PATH": "/usr/bin:/bin", "HOME": "/root", "ZRD_RELEASE": TAG, "LC_ALL": "C"},
        cwd=BASE, timeout=timeout, check=True,
    )
    return result.stdout.strip() if output == subprocess.PIPE else None


def runtime():
    require(sys.flags.isolated and sys.flags.dont_write_bytecode and os.geteuid() == 0
            and re.fullmatch("check-[0-9a-f]{12}", TAG)
            and RELEASE == Path("/opt/radio-zrd") / TAG and RELEASE != PRIOR)
    os.umask(0o077)
    os.chdir(BASE)
    site = run_path(str(BASE / "infra/closed-site.py"))
    site["_trusted_dirs"](BASE / "infra/live")
    site["_trusted_dirs"](PRIOR)
    require(hashlib.sha256((PRIOR / "source.zip").read_bytes()).hexdigest() == ORIGINAL)
    return site


def prepare():
    # Keep the original root master immutable, including its scope, command and revocation.
    setup = run_path(str(BASE / "infra/telegram-setup.py"))
    require(setup["prepare_image"](TAG))
    (BASE / "infra/live/main.liq").chmod(0o644)
    overlay = (BASE / "infra/live/compose.yaml").read_text(encoding="utf-8")
    images = re.findall(r"^    image: ([a-z0-9./:-]+@sha256:[0-9a-f]{64})$", overlay, re.M)
    require(len(images) == 2 and images[0].startswith("redis:")
            and images[1].startswith("savonet/liquidsoap-alpine:"))
    database = (BASE / "infra/staging.yaml").read_text(encoding="utf-8")
    postgres = re.findall(r"^    image: (postgres:[a-z0-9.-]+@sha256:[0-9a-f]{64})$", database, re.M)
    require(len(postgres) == 1)
    for image in [*images, *postgres]:
        for attempt in range(3):
            try:
                run(DOCKER, "image", "inspect", "--format", "{{.Id}}", image)
                break
            except subprocess.CalledProcessError:
                if attempt == 2:
                    raise
                print("image=pull name=" + image.split(":")[0], flush=True)
                try:
                    run(DOCKER, "pull", image, timeout=600)
                except subprocess.SubprocessError:
                    time.sleep(2)
    require(setup["image_ready"](TAG))
    print("live_images=ready relay=verified", flush=True)


def backup():
    # Dump to a new root-only file, never to the terminal or the journal.
    destination = RELEASE / "before-live.dump"
    with destination.open("xb") as target:
        run(*COMPOSE, "exec", "-T", "db", "pg_dump", "--format=custom", "-U", "zrd",
            "-d", "zrd", timeout=180, output=target)
        target.flush()
        os.fsync(target.fileno())
    with destination.open("rb") as source:
        require(source.read(5) == b"PGDMP")
    with destination.open("rb") as source:
        subprocess.run(
            [*COMPOSE, "exec", "-T", "db", "pg_restore", "--list"],
            env={"PATH": "/usr/bin:/bin", "HOME": "/root", "ZRD_RELEASE": TAG},
            cwd=BASE, timeout=60, stdin=source, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, check=True,
        )


def authorize_site(site):
    original = site["_read"](PRIOR / "nginx-radio-zrd.original", 0o600)
    require(hashlib.sha256(original).hexdigest() == site["ORIGINAL"])
    previous = site["render"](original)
    before = site["_site"]()
    require(before == previous)
    site["_test"](previous)
    site["_verify"](active=True, reloaded=False)
    require(site["_curl"]("/radio/first") == b"404")
    return before, render(site, original)


def publish(site, previous, changed):
    installed = False
    try:
        require(site["_curl"]("/radio/first", local=True) == b"401")
        require(site["_curl"]("/api/v1/uploads/options", local=True) == b"401")
        site["_write"](site["BACKUP"], previous, 0o600)
        installed = True
        site["_write"](site["SITE"], changed, 0o644, replace=previous)
        site["_reload"](changed, active=True)
        require(site["_curl"]("/radio/first") == b"401")
        require(site["_curl"]("/api/v1/uploads/options") == b"401")
    except BaseException:
        if installed and site["_site"]() == changed:
            site["_write"](site["SITE"], previous, 0o644, replace=changed)
            site["_reload"](previous, active=True)
        raise


def stage(value):
    flag = RELEASE / ".first-live"
    flag.write_text(value + "\n", encoding="ascii")
    flag.replace(RELEASE / "first-live.status")
    print("first_live=" + value, flush=True)


def activate(site):
    stage("inventory")
    require(all((PRIOR / name).is_file()
                for name in ("app-ready", "mp3-verified", "site-ready", "finished")))
    previous, changed = authorize_site(site)
    run(*COMPOSE, "--profile", "maintenance", "config", "--quiet")
    require(run(*COMPOSE, "images", "-q", "api", output=subprocess.PIPE))
    require(run(*COMPOSE, "port", "api", "8000", output=subprocess.PIPE) == b"127.0.0.1:18780")
    stage("db_backup")
    backup()
    # Additive migrations only. No reset, role reassignment, replacement of credentials or data.
    stage("migration")
    run(*COMPOSE, "--profile", "maintenance", "run", "--rm", "--no-deps", "--pull",
        "never", "-T", "migration", timeout=180)
    stage("radio")
    run(*COMPOSE, "up", "-d", "--no-recreate", "--no-build", "--pull", "never", "--wait",
        "--wait-timeout", "120", "icecast", "redis", "scheduler", "liquidsoap", timeout=180)
    stage("api")
    run(*COMPOSE, "up", "-d", "--no-deps", "--no-build", "--pull", "never", "--wait",
        "--wait-timeout", "100", "api", timeout=140)
    result = run(*COMPOSE, "exec", "-T", "api", "python", "-m", "services.bot.route_check",
                 timeout=25, output=subprocess.PIPE)
    require(result.startswith(b"route=relay TLS=verified HTTP="))
    stage("site")
    publish(site, previous, changed)
    stage("closed_waiting_for_tracks")


def main():
    site = runtime()
    with (RELEASE / ".live.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if sys.argv[1:] == ["--install"]:
            require(not (RELEASE / "first-live.status").exists())
            stage("prepare")
            prepare()
            stage("waiting_for_wizard")
            # This job cannot be called via sudo by zrd-deploy. It has only one fixed payload.
            fcntl.flock(lock, fcntl.LOCK_UN)
            run("/usr/bin/systemd-run", "--unit=zrd-first-" + TAG, "--collect",
                "--property=RuntimeMaxSec=25h", "--property=LimitCORE=0",
                "--working-directory=" + str(BASE), "/usr/bin/python3", "-I", "-B",
                str(BASE / "infra/live-activate.py"), "--after-wizard")
            print("live_install=armed. Ждём завершения мастера. Автозапуск без доступа к Docker.")
            return
        require(sys.argv[1:] == ["--after-wizard"])
        require((RELEASE / "first-live.status").read_text("ascii").strip() == "waiting_for_wizard")
        deadline = time.monotonic() + 86400
        while not (PRIOR / "finished").is_file():
            require(time.monotonic() < deadline)
            time.sleep(5)
        activate(site)


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt):
        print("live_install=blocked. Сверьте последний этап. Повтор и сброс отключены.")
        raise SystemExit(2) from None
