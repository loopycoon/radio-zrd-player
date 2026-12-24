"""Staging entry point. No demo signer, test IDs, migrations or implicit DDL."""

import json
import os
import re
import stat

import uvicorn
from sqlalchemy import create_engine

from .main import create_app, mount_web
from .rollout import check_release
from .settings import InitialRoles, bootstrap, valid_invite

TOKEN_PATH = "/run/secrets/telegram_token"
INVITES_PATH = "/run/secrets/verified_invites"


def closed_access():
    ids = []
    for name in ("OWNER_TELEGRAM_ID", "INITIAL_ADMIN_TELEGRAM_ID"):
        value = os.environ.get(name, "")
        if not re.fullmatch(r"[1-9][0-9]{0,15}", value) or int(value) >= 2**52:
            raise SystemExit("Invalid closed access configuration")
        ids.append(int(value))
    if ids[0] == ids[1]:
        raise SystemExit("Invalid closed access configuration")
    return InitialRoles(*ids)


def _secret(name, path):
    def secure_open(path, flags):
        return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)

    if os.environ.get(name) != path:
        raise SystemExit("Telegram credentials required")
    try:
        with open(path, "rb", opener=secure_open) as credentials:
            meta = os.fstat(credentials.fileno())
            if (stat.S_ISREG(meta.st_mode) and stat.S_IMODE(meta.st_mode) == 0o440
                    and meta.st_uid == 0 and meta.st_gid == 10001):
                raw = credentials.read(4097)
                if 0 < len(raw) <= 4096:
                    return raw
    except OSError:
        pass
    raise SystemExit("Telegram credentials unavailable")


def telegram_token():
    raw = _secret("TELEGRAM_BOT_TOKEN_FILE", TOKEN_PATH)
    if (re.fullmatch(rb"[1-9][0-9]{4,15}:[A-Za-z0-9_-]{20,128}\n", raw)
            and int(raw.partition(b":")[0]) < 2**52):
        return raw[:-1].decode("ascii")
    raise SystemExit("Telegram credentials unavailable")


def verified_invites():
    raw = _secret("TELEGRAM_INVITES_FILE", INVITES_PATH)
    try:
        values = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        values = None
    if (isinstance(values, list) and len(values) == 2 and all(map(valid_invite, values))
            and (values == ["", ""] or (all(values) and values[0] != values[1]))):
        return values
    raise SystemExit("Invalid Telegram invitation configuration")


def main():
    origin = os.environ["PUBLIC_BASE_URL"].rstrip("/")
    if origin != "https://radio-zrd.example.invalid":
        raise SystemExit("Unapproved origin")
    roles = closed_access()
    token = telegram_token()
    invites = verified_invites()
    engine = create_engine(os.environ["DATABASE_URL"], hide_parameters=True, pool_pre_ping=True)
    with engine.begin() as db:
        bootstrap(db, roles.owner, initial_admin_id=roles.admin, verified_invites=invites)
    group = os.environ.get("CLOSED_MAIN_GROUP_ID")
    if group and group != os.environ.get("TELEGRAM_GROUP_CHAT_ID"):
        raise SystemExit("Closed group binding mismatch")
    app = create_app(engine, token, origin, local_proxy=True, initial_roles=roles,
                     **({"main_group": int(group)} if group else {}))
    app.state.rollout = check_release(engine, token, group)
    mount_web(app)
    uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
