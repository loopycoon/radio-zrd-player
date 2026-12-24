"""Root installer. Provision a separate login without sharing the core migration DSN."""

import base64
import hashlib
import hmac
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys


ROOT = Path("/etc/radio-zrd")
TAG = "check-5b0d5566ee3e"
BASE = Path("/opt/radio-zrd") / TAG / "app"


def _verifier(password):
    salt = secrets.token_bytes(16)
    key = hashlib.pbkdf2_hmac("sha256", password, salt, 16384)
    stored = hashlib.sha256(hmac.digest(key, b"Client Key", "sha256")).digest()
    server = hmac.digest(key, b"Server Key", "sha256")
    encode = base64.b64encode
    return b"SCRAM-SHA-256$16384:" + encode(salt) + b"$" + encode(stored) + b":" + encode(server)


def init_ddl():
    if not (sys.flags.isolated and sys.flags.dont_write_bytecode and os.geteuid() == 0):
        raise ValueError("isolated root installer required")
    meta = ROOT.lstat()
    if (not stat.S_ISDIR(meta.st_mode) or meta.st_uid != 0
            or stat.S_IMODE(meta.st_mode) != 0o700 or ROOT.resolve() != ROOT):
        raise ValueError("unsafe configuration directory")
    script = Path(__file__).with_name("migrator.psql").read_bytes()
    if script.count(b"@VERIFIER@") != 1:
        raise ValueError("invalid credential template")
    password = secrets.token_hex(32).encode("ascii")
    # O_EXCL refuses existing files, including symlinks. Keep this credential
    # on ambiguous DB failure, never silently rotate an existing login.
    fd = os.open(ROOT / "migrator.env", os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as target:
        target.write(b"ZRD_MIGRATOR_PASSWORD=" + password + b"\n")
        target.flush()
        os.fsync(target.fileno())
    directory = os.open(ROOT, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    result = subprocess.run(
        ["/usr/bin/docker", "compose", "--env-file", "/dev/null", "-f", "infra/staging.yaml",
         "-f", "infra/live/compose.yaml", "exec", "-T", "db",
         "psql", "-X", "-v", "ON_ERROR_STOP=1", "-Atq", "-U", "zrd", "-d", "zrd"],
        cwd=BASE, env={"PATH": "/usr/bin:/bin", "HOME": "/root", "ZRD_RELEASE": TAG},
        input=script.replace(b"@VERIFIER@", _verifier(password)), timeout=40,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    if result.returncode or result.stdout.strip() != b"migrator=ready":
        raise RuntimeError("migrator provisioning unconfirmed")
