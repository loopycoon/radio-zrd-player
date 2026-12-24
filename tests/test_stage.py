"""Staging migration checks in a fresh dedicated database on the disposable lab."""

import os
import secrets
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from infra.secrets import init_database
from services.api.main import create_app
from services.api.migrate import migrate
from services.api.settings import InitialRoles, bootstrap, current, revise
from tests.fixtures import OWNER_ID, signed


def test_initialization_refuses_overwrite(tmp_path):
    init_database(tmp_path)
    paths = list(tmp_path.iterdir())
    assert len(paths) == 3 and all(not path.stat().st_mode & 0o077 for path in paths)
    with pytest.raises(ValueError):
        init_database(tmp_path)


def test_runtime_permissions():
    url = os.getenv("ZRD_TEST_DSN")
    if url != "postgresql+psycopg://zrd:local-disposable@db/zrd_lab":
        pytest.skip("requires private lab")
    admin = create_engine(url, isolation_level="AUTOCOMMIT", hide_parameters=True)
    name = "stage_" + uuid4().hex
    pw = secrets.token_hex(32)
    with admin.connect() as db:
        if db.scalar(text("SELECT true FROM pg_roles WHERE rolname='zrd_runtime'")):
            pytest.fail("stage test needs isolated cluster without runtime role")
        db.execute(text(f"CREATE DATABASE {name}"))
    stage = create_engine(admin.url.set(database=name), hide_parameters=True)
    api = create_engine(stage.url.set(username="zrd_runtime", password=pw), hide_parameters=True)
    try:
        migrate(stage, pw)
        migrate(stage, pw)
        roles = InitialRoles(OWNER_ID, OWNER_ID + 1)
        invites = ["https://" + "t.me/+synthetic_" + code for code in ("One", "Two")]
        with api.begin() as db:
            bootstrap(db, roles.owner, initial_admin_id=roles.admin, verified_invites=invites)
            assert current(db).settings["membership"]["invite_urls"] == invites
            assert not db.scalar(text("SELECT count(*) FROM users"))
        verifier = Mock()
        verifier.check.side_effect = [(True, False), (True, True), (True, True), (True, True)]
        secret = secrets.token_hex(32)
        app = create_app(api, secret, "http://testserver", membership_client=verifier,
                         initial_roles=roles)
        with TestClient(app) as http:
            auth = http.post("/api/v1/auth/telegram", json={"init_data": signed(secret)})
            assert auth.status_code == 200 and auth.json()["membership_required"]
            assert [entry["invite_url"] for entry in auth.json()["communities"]] == invites
            with api.begin() as db:
                assert not db.scalar(text("SELECT count(*) FROM users"))
            retry = http.post("/api/v1/auth/membership",
                              json={"check_token": auth.json()["check_token"]})
            assert retry.status_code == 200 and retry.json()["me"]["role"] == "owner"
            assert http.get("/api/v1/me", headers={
                "Authorization": "Bearer "+retry.json()["access_token"]
            }).status_code == 200
            admin_login = http.post("/api/v1/auth/telegram", json={
                "init_data": signed(secret, roles.admin),
            })
            assert admin_login.status_code == 200 and admin_login.json()["me"]["role"] == "admin"
            owner = {"Authorization": "Bearer " + retry.json()["access_token"]}
            assert http.post("/api/v1/cities/manual", headers=owner,
                             json={"city": "Тест", "region": "Область"}).status_code == 200
            testers = "/api/v1/admin/testers"
            uid = roles.admin + 1
            entry = {"telegram_id": str(uid)}
            assert http.post(testers, headers=owner, json=entry).status_code == 200
            assert http.get(testers, headers=owner).json() == {
                "items": [entry], "revision": 1, "group_beta": False}
            tester = http.post("/api/v1/auth/telegram", json={"init_data": signed(secret, uid)})
            assert tester.json()["me"]["role"] == "user"
            assert http.delete(testers + "/" + str(uid), headers=owner).status_code == 200
            assert http.get("/api/v1/me", headers={
                "Authorization": "Bearer " + tester.json()["access_token"]
            }).status_code == 401
        with api.begin() as db:
            current_group = current(db).settings["membership"]["chat_ids"][0]
        verifier.check_first.return_value = True
        app = create_app(api, secret, "http://testserver", membership_client=verifier,
                         initial_roles=roles, main_group=current_group)
        with TestClient(app) as http:
            group = testers + "/group-beta"
            assert http.post(group, headers=owner, json={
                "enabled": True, "expected_revision": 1}).status_code == 200
            member = http.post("/api/v1/auth/telegram", json={"init_data": signed(secret, uid)}).json()
            assert member["me"]["group_beta"] is True and member["me"]["role"] == "user"
            assert http.post(group, headers=owner, json={
                "enabled": False, "expected_revision": 2}).status_code == 200
            assert http.get("/api/v1/me", headers={
                "Authorization": "Bearer " + member["access_token"]
            }).status_code == 401
        with api.begin() as db:
            actor = db.scalar(text("SELECT id FROM users WHERE role='owner'"))
            assert db.scalar(text("SELECT count(*) FROM audit_log WHERE action='role.initial'")) == 2
            revise(db, actor, uuid4(), 1, "test", patch={"uploads.daily_limit_per_user": 4})
            bootstrap(db, roles.owner, initial_admin_id=roles.admin, verified_invites=["", ""])
            assert current(db).revision == 2
            assert current(db).settings["membership"]["invite_urls"] == invites
        for query in ["DELETE FROM users", "TRUNCATE audit_log", "CREATE TABLE unsafe(i int)",
                      "DELETE FROM closed_testers", "UPDATE closed_testers SET telegram_id=123",
                      "DELETE FROM beta_access", "UPDATE beta_access SET id=gen_random_uuid()",
                      "UPDATE beta_access SET operator_group_id=NULL",
                      "UPDATE beta_access SET operator_approved_at=NULL"]:
            with pytest.raises(DBAPIError), api.begin() as db:
                db.execute(text(query))
    finally:
        stage.dispose()
        api.dispose()
        with admin.connect() as db:
            db.execute(text(f"DROP DATABASE {name}"))
            db.execute(text("DROP ROLE IF EXISTS zrd_runtime"))
        admin.dispose()
