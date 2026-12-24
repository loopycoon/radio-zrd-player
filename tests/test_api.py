"""Exercise the actual PostgreSQL dialect. Isolate each test in a fresh schema."""

import hashlib
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from services.api.main import create_app
from services.api.settings import bootstrap, current
from services.worker.synthetic import write_mp3
from tests.fixtures import OWNER_ID, MemberFixture, seed_cities, signed

URL = "/api/v1"
CONFIG = URL + "/admin/config"
ORIGIN = "http://testserver"


@pytest.fixture
def engine():
    dsn = os.getenv("ZRD_TEST_DSN")
    if not dsn:
        pytest.skip("isolated PostgreSQL required")
    base = create_engine(dsn, hide_parameters=True)
    name = "test_" + uuid4().hex
    with base.begin() as db:
        db.execute(text(f"CREATE SCHEMA {name}"))
    engine = create_engine(dsn, connect_args={"options": f"-csearch_path={name}"},
                           hide_parameters=True)
    try:
        with engine.begin() as db:
            cfg = Config("alembic.ini")
            cfg.attributes["connection"] = db
            command.upgrade(cfg, "head")
            bootstrap(db, OWNER_ID)
            seed_cities(db)
        yield engine
    finally:
        engine.dispose()
        with base.begin() as db:
            db.execute(text(f"DROP SCHEMA {name} CASCADE"))
        base.dispose()


@pytest.fixture
def api(engine):
    secret = secrets.token_hex(32)
    with TestClient(create_app(engine, secret, ORIGIN, membership_client=MemberFixture())) as client:
        client.synthetic_secret = secret
        yield client


def login(api, uid=OWNER_ID, *, city=True):
    blob = signed(api.synthetic_secret, uid)
    response = api.post(URL + "/auth/telegram", json={"init_data": blob})
    assert response.status_code == 200
    headers = {"Authorization": "Bearer " + response.json()["access_token"]}
    if city:
        options = api.get(URL + "/cities", params={"q": "Шир"}, headers=headers).json()["items"]
        assert len(options) == 1
        patch = api.patch(URL + "/me", json={"city_id": options[0]["id"]}, headers=headers)
        assert patch.status_code == 200
    return headers


def test_auth_city_replay_logout(api, engine):
    path = URL + "/auth/telegram"
    assert api.get(CONFIG).status_code == 401
    raw = signed(api.synthetic_secret, 13)
    for forged in [{"init_data": raw, "role": "owner"}, {"telegram_id": OWNER_ID},
                   {"init_data": raw[:-1]}, {"init_data": raw + "&hash=1"}]:
        response = api.post(path, json=forged)
        assert response.status_code in (401, 422)
        assert raw not in response.text and api.synthetic_secret not in response.text
    result = api.post(path, json={"init_data": raw})
    assert result.json()["me"] == {"role": "user", "city_id": None}
    assert api.post(path, json={"init_data": "&".join(reversed(raw.split("&")))}).status_code == 401
    headers = login(api, city=False)
    assert api.get(CONFIG, headers=headers).status_code == 403
    rows = api.get(URL + "/cities?q=совет", headers=headers).json()["items"]
    assert len(rows) == 2 and rows[0]["region_name"] != rows[1]["region_name"]
    assert api.get(URL + "/cities?q=missing", headers=headers).json()["items"] == []
    for invalid in [{"city_id": str(uuid4())}, {"city_id": rows[1]["id"], "role": "admin"}]:
        assert api.patch(URL + "/me", json=invalid, headers=headers).status_code == 422
    selected = rows[1]["id"]
    assert api.patch(URL + "/me", json={"city_id": selected}, headers=headers).status_code == 200
    assert api.post(URL + "/auth/logout", headers=headers).status_code == 200
    assert api.get(URL + "/me", headers=headers).status_code == 401
    headers = login(api, city=False)
    assert api.get(URL + "/me", headers=headers).json()["city_id"] == selected
    assert api.get(CONFIG, headers={**headers, "Origin": "https://bad.invalid"}).status_code == 403
    with engine.begin() as db:
        db.execute(text("UPDATE sessions SET expires_at=now()"))
    assert api.get(CONFIG, headers=headers).status_code == 401


def test_auth_limit(api):
    for _ in range(30):
        assert api.post(URL + "/auth/telegram", json={"init_data": "x"}).status_code == 401
    assert api.post(URL + "/auth/telegram", json={"init_data": "x"}).status_code == 429


def test_no_owner_bootstrap_by_login_or_override(api, engine):
    headers = login(api, uid=23)
    payload = dict(expected_revision=1, patch={"uploads.daily_limit_per_user": 4}, reason="test")
    for role in ["user", "moderator", "admin"]:
        with engine.begin() as db:
            db.execute(text("UPDATE users SET role=:role WHERE telegram_id=23"), {"role": role})
        assert api.get(CONFIG, headers=headers).status_code == 403
        assert api.patch(CONFIG, headers=headers, json=payload).status_code == 403
        assert api.get(CONFIG + "/history", headers=headers).status_code == 403
        assert api.post(CONFIG + "/rollback", headers=headers,
                        json=dict(expected_revision=1, revision=1, reason="x")).status_code == 403
    with pytest.raises(ValueError), engine.begin() as db:
        bootstrap(db, 23)
    for statement in ["UPDATE users SET role='admin'", "DELETE FROM users"]:
        with pytest.raises(DBAPIError), engine.begin() as db:
            db.execute(text(statement + " WHERE role='owner'"))


def test_settings_rollback_and_restart(api, engine, tmp_path):
    headers = login(api)
    initial = api.get(CONFIG, headers=headers).json()
    assert initial["revision"] == 1 and initial["values"]["uploads.daily_limit_per_user"] == 5
    assert initial["values"]["uploads.max_file_bytes"] == 24_000_000
    assert initial["values"]["uploads.max_storage_bytes"] == 20_000_000
    assert "secret" not in str(initial).lower()

    def patch(changes, revision=1):
        return api.patch(CONFIG, headers=headers, json={
            "expected_revision": revision, "reason": "Проверка T23", "patch": changes
        })

    for invalid in [{"radio.rotation_weights_percent.top": 0}, {"uploads.max_file_bytes": 24_000_001},
                    {"uploads.max_storage_bytes": 20_000_001}, {"uploads.max_storage_bytes": 1000},
                    {"uploads.max_duration_seconds": 481}, {"uploads.max_storage_bytes": False},
                    {"uploads.max_file_bytes": 1000}, {"unknown": 1}, {"roles": ["owner"]},
                    {"moderation.initial_manual_approved_tracks": 0},
                    {"ratings.wilson_z": -1}, {"uploads.daily_limit_per_user": True},
                    {"moderation.fail_closed_on_unavailable": False},
                    {"uploads.rights_confirmation_required": False}]:
        assert patch(invalid).status_code == 422
    changes = {"uploads.daily_limit_per_user": 4, "radio.min_repeat_interval_hours": 3,
               "uploads.max_file_bytes": 20_000_001, "uploads.max_storage_bytes": 19_900_000,
               "radio.rotation_weights_percent.top": 45,
               "radio.rotation_weights_percent.under_rated": 15,
               "moderation.mode": "manual", "ratings.chart_min_votes": 15}
    assert patch(changes).status_code == 200
    assert patch(changes).status_code == 409
    with engine.begin() as db:
        bootstrap(db, OWNER_ID, tmp_path / "does_not_exist")
    config = api.get(CONFIG, headers=headers).json()
    assert config["revision"] == 2 and config["values"] == initial["values"] | changes
    result = api.post(CONFIG + "/rollback", headers=headers, json={
        "revision": 1, "expected_revision": 2, "reason": "Восстановление"
    })
    assert result.json()["revision"] == 3
    assert api.get(CONFIG, headers=headers).json()["values"] == initial["values"]
    rows = api.get(CONFIG + "/history", headers=headers).json()["items"]
    assert [r["revision"] for r in rows] == [3, 2, 1]
    assert rows[0]["diff"]["uploads.daily_limit_per_user"] == [4, 5]
    for statement in ["DELETE FROM audit_log", "UPDATE config_versions SET revision=4"]:
        with pytest.raises(DBAPIError), engine.begin() as db:
            db.execute(text(statement))


def test_concurrent_revision(api):
    headers = login(api)

    def update(limit):
        with TestClient(api.app) as other:
            return other.patch(CONFIG, json={
                "expected_revision": 1, "patch": {"uploads.daily_limit_per_user": limit},
                "reason": "Race"
            }, headers=headers).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(update, [3, 4])) == [200, 409]


def test_upgrade_downgrade_on_disposable_schema(engine):
    with engine.begin() as db:
        cfg = Config("alembic.ini")
        cfg.attributes["connection"] = db
        command.downgrade(cfg, "base")
        assert db.scalar(text("SELECT to_regclass('users')")) is None
        command.upgrade(cfg, "head")
        bootstrap(db, OWNER_ID)
        seeded = current(db)
        assert seeded.revision == 1
        assert seeded.settings["uploads"]["max_file_bytes"] == 24_000_000
        assert seeded.settings["uploads"]["max_storage_bytes"] == 20_000_000


def test_split_limits_downgrade_and_reupgrade_preserve_budgets(api, engine):
    headers = login(api)
    patch = {"uploads.max_file_bytes": 21_500_000, "uploads.max_storage_bytes": 19_700_000}
    assert api.patch(CONFIG, headers=headers, json={
        "expected_revision": 1, "reason": "Тест лимитов", "patch": patch,
    }).status_code == 200
    with engine.begin() as db:
        cfg = Config("alembic.ini")
        cfg.attributes["connection"] = db
        original = current(db)
        command.downgrade(cfg, "0006")
        old = current(db)
        assert old.revision == 3 and old.previous_id == original.id
        assert old.settings["uploads"]["max_file_bytes"] == 19_700_000
        assert "max_storage_bytes" not in old.settings["uploads"]
        command.upgrade(cfg, "head")
        restored = current(db)
        assert restored.revision == 4 and restored.previous_id == old.id
        assert restored.settings == original.settings
        assert db.scalar(text("SELECT count(*) FROM config_versions")) == 4
        assert db.scalar(text("SELECT count(*) FROM audit_log WHERE action IN "
                              "('config.migration.0007','config.downgrade.0007')")) == 2
    rollback = api.post(CONFIG + "/rollback", headers=headers, json={
        "revision": 3, "expected_revision": 4, "reason": "Восстановление единого лимита",
    })
    assert rollback.status_code == 200
    values = api.get(CONFIG, headers=headers).json()["values"]
    assert values["uploads.max_file_bytes"] == values["uploads.max_storage_bytes"] == 19_700_000


def test_split_limits_before_closed_owner_first_login(engine):
    with engine.begin() as db:
        cfg = Config("alembic.ini")
        cfg.attributes["connection"] = db
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "0006")
        bootstrap(db, OWNER_ID, initial_admin_id=OWNER_ID+1)
        assert not db.scalar(text("SELECT count(*) FROM users"))
        db.execute(text("""
            WITH legacy AS (
                INSERT INTO config_versions(revision,settings,previous_id,change_reason)
                SELECT 2,jsonb_set(settings #- '{uploads,max_storage_bytes}',
                                   '{uploads,max_file_bytes}','20000000'),id,'Legacy'
                FROM config_versions WHERE revision=1 RETURNING id
            ) UPDATE config_head SET current_id=(SELECT id FROM legacy)
        """))
        command.upgrade(cfg, "head")
        active = current(db)
        assert active.revision == 3 and active.created_by is None
        assert active.settings["uploads"]["max_file_bytes"] == 24_000_000
        assert active.settings["uploads"]["max_storage_bytes"] == 20_000_000
        assert not db.scalar(text("SELECT count(*) FROM users"))


def test_audio_http_probe(api, tmp_path):
    path = tmp_path / "boundary.mp3"
    write_mp3(path, seconds=480, size_bytes=24_000_000)
    data = path.read_bytes()
    url = URL + "/admin/probe/audio"
    headers = login(api) | {"Content-Type": "audio/mpeg"}
    assert api.put(url, headers=login(api, 15), content=b"test").status_code == 403
    assert api.put(url, headers=headers, content=data+b"x").status_code == 413
    assert api.put(url, headers=headers, content=b"RIFF").status_code in (415, 422)
    result = api.put(url, headers=headers, content=data)
    assert result.status_code == 200, result.text
    info = result.json()
    assert info["sha256"] == hashlib.sha256(data).hexdigest()
    assert info["moderation"] == info["storage"] == "pending"
    assert info["duration_seconds"] == 480
    updated = api.patch(CONFIG, json={"expected_revision": 1,
                        "patch": {"uploads.max_duration_seconds": 479}, "reason": "test"},
                        headers={"Authorization": headers["Authorization"]})
    assert updated.status_code == 200
    assert api.put(url, headers=headers, content=data).status_code == 422
