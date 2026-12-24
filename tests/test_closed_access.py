"""Staging admission precedes memberships and applies to previously issued credentials."""

import json
import os
import secrets
import stat
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from services.api import __main__ as stage
from services.api.main import create_app
from services.api.settings import InitialRoles, bootstrap
from services.bot.membership import MembershipUnavailable
from tests import test_api
from tests.fixtures import OWNER_ID, signed
from tests.test_api import CONFIG, ORIGIN, URL
from tests.test_membership_api import AUTH, BOTH, CHECK, auth

ADMIN_ID = OWNER_ID + 1
OTHER = OWNER_ID + 2
PAIR = (OWNER_ID, ADMIN_ID)
ROLES = InitialRoles(*PAIR)
COOKIE = "__Secure-zrd-radio"
SECRET = b"123456:synthetic-test-secret\n"


@pytest.fixture
def environment(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://radio-zrd.example.invalid")
    monkeypatch.setenv("OWNER_TELEGRAM_ID", str(OWNER_ID))
    monkeypatch.setenv("INITIAL_ADMIN_TELEGRAM_ID", str(ADMIN_ID))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN_FILE", "/run/secrets/telegram_token")
    monkeypatch.setenv("TELEGRAM_INVITES_FILE", "/run/secrets/verified_invites")
    monkeypatch.setenv("DATABASE_URL", "synthetic")
    engine = MagicMock()
    monkeypatch.setattr(stage, "create_engine", engine)
    for name in ("bootstrap", "create_app", "mount_web"):
        monkeypatch.setattr(stage, name, Mock())
    monkeypatch.setattr(stage.uvicorn, "run", Mock())
    return engine


@pytest.mark.parametrize("name", ["OWNER_TELEGRAM_ID", "INITIAL_ADMIN_TELEGRAM_ID"])
@pytest.mark.parametrize("value", [
    None, "", "0", "01234", "100 ", "+100", "-100", "١٢٣", "123.4", str(2**52), "9" * 100,
])
def test_invalid_closed_ids_stop_before_credentials_or_db(environment, monkeypatch, name, value):
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)
    read_token = Mock()
    monkeypatch.setattr(stage, "telegram_token", read_token)
    with pytest.raises(SystemExit, match="^Invalid closed access configuration$"):
        stage.main()
    read_token.assert_not_called()
    environment.assert_not_called()


def test_staging_passes_exactly_two_distinct_ids_and_verified_invites(environment, monkeypatch):
    monkeypatch.setattr(stage, "telegram_token", lambda: "synthetic")
    monkeypatch.setattr(stage, "verified_invites", lambda: ["", ""])
    monkeypatch.setenv("INITIAL_ADMIN_TELEGRAM_ID", str(OWNER_ID))
    with pytest.raises(SystemExit, match="Invalid closed access"):
        stage.main()
    environment.assert_not_called()
    monkeypatch.setenv("INITIAL_ADMIN_TELEGRAM_ID", str(ADMIN_ID))
    stage.main()
    stage.bootstrap.assert_called_once_with(
        environment().begin().__enter__(), OWNER_ID, initial_admin_id=ADMIN_ID,
        verified_invites=["", ""],
    )
    stage.create_app.assert_called_once_with(
        environment(), "synthetic", "https://radio-zrd.example.invalid",
        local_proxy=True, initial_roles=ROLES,
    )
    assert stage.uvicorn.run.call_args.kwargs["access_log"] is False


@pytest.mark.parametrize("path", [None, "", "/tmp/other", "/run/secrets/../secrets/telegram_token"])
def test_only_approved_secret_mount_no_env_fallback(environment, monkeypatch, path):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", SECRET.decode().rstrip())
    if path is None:
        monkeypatch.delenv("TELEGRAM_BOT_TOKEN_FILE")
    else:
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN_FILE", path)
    unopened = Mock()
    monkeypatch.setattr(stage, "open", unopened, raising=False)
    with pytest.raises(SystemExit, match="^Telegram credentials required$"):
        stage.main()
    unopened.assert_not_called()
    environment.assert_not_called()


@pytest.fixture
def file_mount(tmp_path, monkeypatch, environment):
    path = tmp_path / "synthetic-credential"
    path.write_bytes(SECRET)
    metadata = SimpleNamespace(st_mode=stat.S_IFREG | 0o440, st_uid=0, st_gid=10001)

    def opener(name, flags):
        assert name in ("/run/secrets/telegram_token", "/run/secrets/verified_invites")
        assert flags & os.O_NOFOLLOW and flags & os.O_NONBLOCK
        return os.open(path, flags)

    monkeypatch.setattr(stage, "os", SimpleNamespace(
        environ=os.environ, O_NOFOLLOW=os.O_NOFOLLOW, O_NONBLOCK=os.O_NONBLOCK,
        open=opener, fstat=lambda _: metadata,
    ))
    return path, metadata


def test_file_mount_accepts_only_single_ascii_token_line(file_mount):
    path, _ = file_mount
    assert stage.telegram_token().encode() + b"\n" == SECRET
    for invalid in (b"", SECRET.rstrip(), SECRET * 2, b" " + SECRET, b"\xff" + SECRET,
                    SECRET + b"\x00", SECRET.replace(b"\n", b"\r\n"), b"9" * 256 + SECRET):
        path.write_bytes(invalid)
        with pytest.raises(SystemExit, match="^Telegram credentials unavailable$") as exc:
            stage.telegram_token()
        assert exc.value.__context__ is None
    path.unlink()
    with pytest.raises(SystemExit, match="^Telegram credentials unavailable$") as exc:
        stage.telegram_token()
    assert exc.value.__context__ is None


def synthetic_invites():
    # Build synthetic names in memory. No real destination is needed by these tests.
    return ["https://" + "t.me/+synthetic_" + code for code in ("One", "Two")]


def test_invite_file_requires_verified_pair_or_two_empty_strings(file_mount):
    path, _ = file_mount
    for accepted in (["", ""], synthetic_invites()):
        path.write_bytes(json.dumps(accepted).encode() + b"\n")
        assert stage.verified_invites() == accepted
    good = synthetic_invites()[0]
    for invalid in (None, {}, [], ["", good], [good, ""], [good, good], ["", "", ""],
                    [1, 2], [good, good + "/extra"], [good, "javascript:alert(1)"]):
        path.write_bytes(json.dumps(invalid).encode())
        with pytest.raises(SystemExit, match="^Invalid Telegram invitation configuration$"):
            stage.verified_invites()
    for raw in (b"{}", b"[[", b"\xff", b" " * 4097, b"[" * 1500 + b"]" * 1500):
        path.write_bytes(raw)
        with pytest.raises(SystemExit) as exc:
            stage.verified_invites()
        assert exc.value.__context__ is None


def test_invites_path_required_and_cannot_reuse_token_path(monkeypatch, environment):
    monkeypatch.setattr(stage, "telegram_token", lambda: "synthetic")
    for value in (None, "", stage.TOKEN_PATH, "/tmp/test-invites"):
        if value is None:
            monkeypatch.delenv("TELEGRAM_INVITES_FILE")
        else:
            monkeypatch.setenv("TELEGRAM_INVITES_FILE", value)
        with pytest.raises(SystemExit, match="Telegram credentials required"):
            stage.main()
        environment.assert_not_called()


@pytest.mark.parametrize("attr, value", [
    ("st_uid", 10001), ("st_gid", 0), ("st_mode", stat.S_IFREG | 0o444),
    ("st_mode", stat.S_IFREG | 0o640), ("st_mode", stat.S_IFIFO | 0o440),
])
def test_mount_requires_regular_root_group_readonly_file(file_mount, attr, value):
    _, meta = file_mount
    setattr(meta, attr, value)
    with pytest.raises(SystemExit, match="^Telegram credentials unavailable$"):
        stage.telegram_token()
    with pytest.raises(SystemExit, match="^Telegram credentials unavailable$"):
        stage.verified_invites()


@pytest.mark.parametrize("ids", [(), (OWNER_ID,), (OWNER_ID, OWNER_ID), (True, OWNER_ID),
                                 (-1, OWNER_ID), (*PAIR, OTHER), (OWNER_ID, 2**52)])
def test_bad_application_policy_never_opens_access(ids):
    with pytest.raises(ValueError, match="invalid closed access"):
        create_app(None, "synthetic", ORIGIN, closed_ids=ids)


def test_closed_admission_uses_signed_user_before_challenge_or_external_lookup(engine):
    secret, verifier, ids = secrets.token_hex(32), Mock(), list(PAIR)
    app = create_app(engine, secret, ORIGIN, membership_client=verifier, closed_ids=ids)
    ids[1] = OTHER  # An external mutable container cannot enlarge this app's policy.
    with TestClient(app) as api:
        wrong = signed(secret, OTHER)
        forged = wrong.replace(str(OTHER), str(ADMIN_ID))
        assert forged != wrong
        assert api.post(AUTH, json={"init_data": forged}).status_code == 401
        result = api.post(AUTH, json={"init_data": wrong})
        assert result.status_code == 403 and result.json()["error"]["code"] == "forbidden"
        assert "set-cookie" not in result.headers
        assert all(field not in result.text for field in
                   (wrong, str(OTHER), str(OWNER_ID), str(ADMIN_ID), "invite_url", "check_token"))
        verifier.check.assert_not_called()
    with engine.begin() as db:
        assert not db.scalar(text("SELECT count(*) FROM membership_checks"))
        assert not db.scalar(text("SELECT count(*) FROM replay_guard"))
        assert not db.scalar(text("SELECT count(*) FROM sessions"))
        assert db.scalar(text("SELECT count(*) FROM users")) == 1


def open_session(api, secret, uid):
    entered = api.post(AUTH, json={"init_data": signed(secret, uid)})
    if entered.json().get("membership_required"):
        entered = api.post(CHECK, json={"check_token": entered.json()["check_token"]})
    headers = auth(entered.json()["access_token"])
    cookie = {"Cookie": COOKIE + "=" + entered.cookies[COOKIE]}
    city = api.get(URL + "/cities", headers=headers).json()["items"][0]["id"]
    profile = api.patch(URL + "/me", json={"city_id": city}, headers=headers)
    assert profile.status_code == 200 and str(uid) not in profile.text
    assert api.get(URL + "/radio/access", headers=cookie).status_code == 204
    return headers, cookie


def test_allowlist_without_initial_roles_never_elevates_users(engine):
    secret, verifier = secrets.token_hex(32), Mock()
    verifier.check.side_effect = [(True, False), BOTH] * 2
    app = create_app(engine, secret, ORIGIN, membership_client=verifier, closed_ids=PAIR)
    with TestClient(app) as api:
        for uid, role in [(OWNER_ID, "owner"), (ADMIN_ID, "user")]:
            headers, _ = open_session(api, secret, uid)
            profile = api.get(URL + "/me", headers=headers).json()
            assert profile["role"] == role and set(profile) == {"role", "city_id"}
            assert api.get(CONFIG, headers=headers).status_code == (200 if role == "owner" else 403)
        assert [call.args[0] for call in verifier.check.call_args_list] == [
            OWNER_ID, OWNER_ID, ADMIN_ID, ADMIN_ID,
        ]


def test_preexisting_bearer_radio_and_membership_handle_rejected(engine):
    secret, verifier = secrets.token_hex(32), Mock()
    verifier.check.side_effect = [BOTH, (True, False)]
    with TestClient(create_app(engine, secret, ORIGIN, membership_client=verifier)) as api:
        headers, cookie = open_session(api, secret, OTHER)
        gate = api.post(AUTH, json={"init_data": signed(secret, OTHER)}).json()
    verifier.reset_mock()
    app = create_app(engine, secret, ORIGIN, membership_client=verifier, closed_ids=PAIR)
    with TestClient(app) as api:
        for path in ("/me", "/cities", "/radio/on-air", "/music/me", "/admin/config"):
            assert api.get(URL + path, headers=headers).status_code == 401
        assert api.get(URL + "/radio/access", headers=cookie).status_code == 401
        recheck = api.post(CHECK, json={"check_token": gate["check_token"]})
        assert recheck.status_code == 403 and "set-cookie" not in recheck.headers
        assert "communities" not in recheck.text and "check_token" not in recheck.text
        verifier.check.assert_not_called()
    with engine.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM sessions")) == 1


def test_identity_rechecked_after_membership_network_call(engine):
    secret, verifier = secrets.token_hex(32), Mock()

    def change_identity(uid, chats):
        with engine.begin() as db:
            db.execute(text("UPDATE membership_checks SET telegram_id=:uid"), {"uid": OTHER})
        return BOTH

    verifier.check.side_effect = change_identity
    app = create_app(engine, secret, ORIGIN, membership_client=verifier, closed_ids=PAIR)
    with TestClient(app) as api:
        denied = api.post(AUTH, json={"init_data": signed(secret, ADMIN_ID)})
        assert denied.status_code == 403
        assert "access_token" not in denied.text and "invite_url" not in denied.text
    with engine.begin() as db:
        assert not db.scalar(text("SELECT count(*) FROM sessions"))


@pytest.fixture
def stage_engine(monkeypatch, request):
    # Keep the shared fixture's disposable schema and migrations, seed only staging settings.
    def seed(db, owner_id):
        bootstrap(db, owner_id, initial_admin_id=ADMIN_ID, verified_invites=["", ""])
        assert not db.scalar(text("SELECT count(*) FROM users"))

    monkeypatch.setattr(test_api, "bootstrap", seed)
    return request.getfixturevalue("engine")


def approvals(engine):
    with engine.begin() as db:
        rows = db.execute(text("""
            SELECT actor_id, target_id, request_id, diff, reason FROM audit_log
            WHERE action='role.initial'
        """)).all()
    for row in rows:
        assert row.actor_id == row.target_id and row.request_id
        assert all(str(uid) not in str(row.diff) + row.reason for uid in PAIR)
        assert row.diff in ({"role": [None, "owner"]}, {"role": [None, "admin"]})
    return sorted(row.diff["role"][1] for row in rows)


@pytest.mark.parametrize("order", [PAIR, tuple(reversed(PAIR))])
def test_staging_first_login_both_orders_and_admin_revocation(stage_engine, order):
    secret, verifier, accounts = secrets.token_hex(32), Mock(), {}
    verifier.check.side_effect = [(True, False), BOTH] * 2 + [BOTH, BOTH]
    with TestClient(create_app(stage_engine, secret, ORIGIN, membership_client=verifier,
                               initial_roles=ROLES)) as api:
        for index, uid in enumerate(order):
            headers, cookie = open_session(api, secret, uid)
            accounts[uid] = (headers, cookie)
            role = "owner" if uid == OWNER_ID else "admin"
            assert api.get(URL + "/me", headers=headers).json()["role"] == role
            assert api.get(CONFIG, headers=headers).status_code == (200 if role == "owner" else 403)
            assert api.get(URL + "/admin/users", headers=headers).status_code == 200
            if not index:
                assert approvals(stage_engine) == [role]
                with stage_engine.begin() as db:
                    assert db.scalar(text("SELECT count(*) FROM users")) == 1
        assert approvals(stage_engine) == ["admin", "owner"]
        owner_headers, _ = accounts[OWNER_ID]
        admin_headers, admin_cookie = accounts[ADMIN_ID]
        target, = api.get(URL + "/admin/users", headers=owner_headers).json()["items"]
        assert target["role"] == "admin"
        revoked = api.post(URL + "/admin/users/" + target["id"] + "/role",
                           json={"expected_revision": target["access_revision"],
                                 "role": "user", "reason": "Synthetic test"},
                           headers=owner_headers)
        assert revoked.status_code == 200
        assert api.get(URL + "/me", headers=admin_headers).status_code == 401
        assert api.get(URL + "/radio/access", headers=admin_cookie).status_code == 401
    with stage_engine.begin() as db:
        bootstrap(db, OWNER_ID, initial_admin_id=ADMIN_ID)
    with TestClient(create_app(stage_engine, secret, ORIGIN, membership_client=verifier,
                               initial_roles=ROLES)) as api:
        for uid, expected in ((ADMIN_ID, "user"), (OWNER_ID, "owner")):
            headers, _ = open_session(api, secret, uid)
            assert api.get(URL + "/me", headers=headers).json()["role"] == expected
            if uid == ADMIN_ID:
                assert api.get(URL + "/admin/users", headers=headers).status_code == 403
    assert approvals(stage_engine) == ["admin", "owner"]
    with pytest.raises(ValueError, match="initial roles mismatch"), stage_engine.begin() as db:
        bootstrap(db, OWNER_ID, initial_admin_id=OTHER)


@pytest.mark.parametrize("uid", PAIR)
def test_no_staging_roles_for_rejected_forged_or_unverified_identity(stage_engine, uid):
    secret, verifier = secrets.token_hex(32), Mock()
    verifier.check.side_effect = [(False, True), (True, False), (False, False),
                                  MembershipUnavailable(), (True, 1)]
    with TestClient(create_app(stage_engine, secret, ORIGIN, membership_client=verifier,
                               initial_roles=ROLES)) as api:
        raw = signed(secret, uid)
        forged = signed(secret, OTHER).replace(str(OTHER), str(uid))
        for launch in (forged, signed("wrong", uid), raw + "x"):
            assert api.post(AUTH, json={"init_data": launch}).status_code == 401
        assert api.post(AUTH, json={"init_data": raw, "role": "owner"}).status_code == 422
        assert api.post(AUTH, json={"init_data": signed(secret, OTHER)}).status_code == 403
        verifier.check.assert_not_called()
        challenge = api.post(AUTH, json={"init_data": raw}).json()
        handle = challenge["check_token"]
        assert api.post(AUTH, json={"init_data": raw}).status_code == 401
        assert api.post(CHECK, json={"check_token": handle, "telegram_id": OWNER_ID}).status_code == 422
        for _ in range(4):
            retry = api.post(CHECK, json={"check_token": handle})
            assert retry.json()["membership_required"] and "access_token" not in retry.json()
        assert [call.args[0] for call in verifier.check.call_args_list] == [uid] * 5
    with stage_engine.begin() as db:
        assert not db.scalar(text("SELECT count(*) FROM users"))
        assert not db.scalar(text("SELECT count(*) FROM sessions"))
    assert approvals(stage_engine) == []


@pytest.mark.parametrize("uid", PAIR)
def test_concurrent_first_entries_mint_one_role(stage_engine, uid):
    secret, verifier, ready = secrets.token_hex(32), Mock(), Barrier(2)

    def check(user_id, chats):
        assert user_id == uid
        ready.wait(timeout=10)
        return BOTH

    verifier.check.side_effect = check
    with TestClient(create_app(stage_engine, secret, ORIGIN, membership_client=verifier,
                               initial_roles=ROLES)) as api, ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(api.post, AUTH, json={"init_data": signed(secret, uid)})
                   for _ in range(2)]
        replies = [future.result(timeout=15).json() for future in futures]
    role = "owner" if uid == OWNER_ID else "admin"
    assert [reply["me"]["role"] for reply in replies] == [role, role]
    assert len({reply["account_id"] for reply in replies}) == 1
    assert approvals(stage_engine) == [role]


@pytest.mark.parametrize("original", [None, InitialRoles(OWNER_ID, OTHER),
                                      InitialRoles(ADMIN_ID, OWNER_ID)])
def test_stale_challenge_cannot_acquire_new_privileges(stage_engine, original):
    secret, verifier = secrets.token_hex(32), Mock()
    verifier.check.side_effect = [(False, True)]
    with TestClient(create_app(stage_engine, secret, ORIGIN, membership_client=verifier,
                               initial_roles=original)) as api:
        check_token = api.post(AUTH, json={"init_data": signed(secret)}).json()["check_token"]
    with TestClient(create_app(stage_engine, secret, ORIGIN, membership_client=verifier,
                               initial_roles=ROLES)) as api:
        assert api.post(CHECK, json={"check_token": check_token}).status_code == 401
    assert verifier.check.call_count == 1 and approvals(stage_engine) == []


def test_swap_between_allowed_ids_during_lookup_cannot_issue_or_reuse_challenge(stage_engine):
    secret, verifier = secrets.token_hex(32), Mock()

    def replace_admin(uid, chats):
        assert uid == ADMIN_ID
        with stage_engine.begin() as db:
            db.execute(text("UPDATE membership_checks SET telegram_id=:uid"), {"uid": OWNER_ID})
        return BOTH

    verifier.check.side_effect = [(True, False)]
    with TestClient(create_app(stage_engine, secret, ORIGIN, membership_client=verifier,
                               initial_roles=ROLES)) as api:
        gate = api.post(AUTH, json={"init_data": signed(secret, ADMIN_ID)}).json()
        verifier.check.side_effect = replace_admin
        for _ in range(2):
            assert api.post(CHECK, json={"check_token": gate["check_token"]}).status_code == 401
    assert verifier.check.call_count == 2 and approvals(stage_engine) == []


@pytest.mark.parametrize("uid,role", [(OTHER, "owner"), (OWNER_ID, "user")])
def test_owner_conflicts_fail_at_startup_and_while_signing_in(stage_engine, uid, role):
    with stage_engine.begin() as db:
        db.execute(text("INSERT INTO users(telegram_id,role) VALUES (:id,:role)"),
                   {"id": uid, "role": role})
    with pytest.raises(ValueError, match="initial roles mismatch"), stage_engine.begin() as db:
        bootstrap(db, OWNER_ID, initial_admin_id=ADMIN_ID)
    secret, verifier = secrets.token_hex(32), Mock()
    verifier.check.return_value = BOTH
    with TestClient(create_app(stage_engine, secret, ORIGIN, membership_client=verifier,
                               initial_roles=ROLES)) as api:
        for candidate in PAIR:
            assert api.post(AUTH, json={"init_data": signed(secret, candidate)}).status_code == 403
    assert approvals(stage_engine) == []
    with stage_engine.begin() as db:
        assert not db.scalar(text("SELECT count(*) FROM sessions"))
        assert db.scalar(text("SELECT count(*) FROM users")) == 1
