"""Approved music only. Test real database permissions with a mock Telegram transport."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from services.api import preview
from services.api.main import create_app
from services.worker.audio_cache import AudioCache
from services.worker.synthetic import write_mp3
from tests.fixtures import OWNER_ID, MemberFixture
from tests.test_api import CONFIG, ORIGIN, URL, login
from tests.test_closed_access import OTHER, ROLES, open_session, stage_engine  # noqa: F401
from tests.test_closed_group import build
from tests.test_telegram_storage import CHAT, TOKEN, error, ok

VERSION = "synthetic-music-preview"
ENDPOINT = URL + "/music/audio/" + VERSION
FILE_ID = "private-media-reference"
UNIQUE = "private-unique-reference"


class Download:
    def __init__(self):
        self.calls = []
        self.content = b"synthetic-test-fixture"
        self.before_delivery = lambda: None
        self.result = {"file_path": "documents/private-name.mp3", "file_unique_id": UNIQUE}

    def __call__(self, request):
        assert request.url.host == "api.telegram.org"
        assert "authorization" not in request.headers
        self.calls.append(request.method)
        if request.method == "POST":
            assert request.url.path.endswith("/getFile")
            assert parse_qs(request.read()) == {b"file_id": [FILE_ID.encode()]}
            if self.result is None:
                return error(403)
            return ok(self.result)
        assert request.url.path.endswith("/documents/private-name.mp3")
        self.before_delivery()
        return httpx.Response(200, content=self.content)


@pytest.fixture
def source(engine, tmp_path, monkeypatch):
    download = Download()
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **_: httpx.MockTransport(download))
    monkeypatch.setenv("TELEGRAM_STORAGE_CHAT_ID", str(CHAT))
    monkeypatch.setattr(preview, "AudioCache",
                        lambda root, **kw: AudioCache(tmp_path / "preview", **kw))
    with engine.begin() as db:
        owner = db.scalar(text("SELECT id FROM users WHERE role='owner'"))
        track = db.scalar(text("INSERT INTO tracks(owner_id) VALUES (:id) RETURNING id"),
                          {"id": owner})
        db.execute(text("INSERT INTO feedback_versions VALUES (:version,:owner)"),
                   {"version": VERSION, "owner": owner})
        db.execute(text("""
            INSERT INTO track_versions (
                track_version_id, track_id, owner_id, title, genre, style, version_no, status,
                approved_at, preview_allowed, telegram_file_id, telegram_file_unique_id,
                telegram_message_id, bot_id, chat_id, size_bytes, sha256
            ) VALUES (
                :version, :track, :owner, 'Test', 'Test', 'Test', 1, 'demo',
                now(), true, :file, :unique, 15, 712, :chat, :size, :sha
            )
        """), {"version": VERSION, "track": track, "owner": owner, "file": FILE_ID,
               "unique": UNIQUE, "chat": CHAT, "size": len(download.content),
               "sha": hashlib.sha256(download.content).hexdigest()})
    yield download
    assert not list((tmp_path / "preview").iterdir())


@pytest.fixture
def client(engine, source):
    with TestClient(create_app(engine, TOKEN, ORIGIN, membership_client=MemberFixture())) as api:
        api.synthetic_secret = TOKEN
        yield api


def test_playlist_audio_checks_bearer_user_even_without_radio_cookie(stage_engine, request):  # noqa: F811
    from unittest.mock import Mock
    from services.bot.membership import MembershipUnavailable

    check = Mock()
    check.check_first.return_value = True
    check.group_invite.return_value = "https://t.me/+example_invite"
    with build(stage_engine, TOKEN, check, initial_roles=ROLES, local_proxy=True) as api:
        owner, _ = open_session(api, TOKEN, OWNER_ID)
        assert api.post("/api/v1/admin/testers/group-beta", headers=owner,
                        json={"enabled": True, "expected_revision": 1}).status_code == 200
    source = request.getfixturevalue("source")
    with build(stage_engine, TOKEN, check, initial_roles=ROLES, local_proxy=True) as api:
        headers, _ = open_session(api, TOKEN, OTHER)
        api.cookies.clear()
        check.check_first.side_effect = MembershipUnavailable()
        assert api.get(ENDPOINT, headers=headers).status_code == 503
        assert check.check_first.call_args.args[0] == OTHER
        check.check_first.side_effect = None
        check.check_first.return_value = False
        assert api.get(ENDPOINT, headers=headers).status_code == 403
        assert api.get(ENDPOINT, headers=headers).status_code == 401
        assert source.calls == []
        check.check_first.return_value = True
        restored, _ = open_session(api, TOKEN, OTHER)
        api.cookies.clear()
        assert api.get(ENDPOINT, headers=restored).content == source.content


def test_approved_eight_minute_mp3(engine, client, source, tmp_path, caplog):
    path = tmp_path / "synthetic.mp3"
    write_mp3(path, seconds=480, bitrate=320, size_bytes=20_000_000)
    source.content = path.read_bytes()
    sha = hashlib.sha256(source.content).hexdigest()
    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET size_bytes=20000000,sha256=:sha"), {"sha": sha})
    response = client.get(ENDPOINT, headers=login(client, OWNER_ID + 1))
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.headers["content-length"] == "20000000"
    assert "no-store" in response.headers["cache-control"]
    assert sha == hashlib.sha256(response.content).hexdigest()
    assert source.calls == ["POST", "GET"]
    for private in [TOKEN, FILE_ID, UNIQUE, "api.telegram.org", "private-name.mp3"]:
        assert private not in repr(response.headers) + caplog.text


def test_authenticated_route_and_channel(client, source, monkeypatch):
    assert client.get(ENDPOINT).status_code == 401
    no_city = login(client, OWNER_ID + 1, city=False)
    assert client.get(ENDPOINT, headers=no_city).status_code == 403
    headers = login(client)
    assert client.get(ENDPOINT+"?file_id=another", headers=headers).status_code == 422
    assert client.get(ENDPOINT+"-missing", headers=headers).status_code == 404
    assert client.post(ENDPOINT, headers=headers, json={}).status_code == 405
    for chat in ["", str(CHAT-1), "abc"]:
        monkeypatch.setenv("TELEGRAM_STORAGE_CHAT_ID", chat)
        assert client.get(ENDPOINT, headers=headers).status_code == 503
    assert not source.calls


def test_owner_can_pause_and_restore_access(client, source):
    headers = login(client)
    for revision, enabled in [(1, False), (2, True)]:
        result = client.patch(CONFIG, headers=headers, json={
            "patch": {"feature_flags.artist_music": enabled},
            "expected_revision": revision, "reason": "Проверка доступа к превью",
        })
        assert result.status_code == 200
        response = client.get(ENDPOINT, headers=headers)
        if not enabled:
            assert response.status_code == 403
            assert not source.calls
        else:
            assert response.content == source.content
            assert source.calls == ["POST", "GET"]


def test_hidden_track_only_for_artist(client, engine, source):
    with engine.begin() as db:
        db.execute(text("UPDATE tracks SET visible=false"))
    assert client.get(ENDPOINT, headers=login(client, OWNER_ID + 1)).status_code == 404
    assert not source.calls
    assert client.get(ENDPOINT, headers=login(client)).content == source.content


@pytest.mark.parametrize("assignment,code", [
    ("approved_at=NULL", 404), ("withdrawn_at=now()", 404), ("preview_allowed=false", 404),
    ("telegram_file_id=NULL", 404), ("telegram_file_id='file://untrusted'", 503),
    ("telegram_file_unique_id=NULL", 503), ("size_bytes=20000001", 503), ("sha256=NULL", 503),
    ("bot_id=713", 503), ("chat_id=-1000000000913", 503), ("telegram_message_id=NULL", 503),
])
def test_permissions_and_receipt_checked_before_download(assignment, code, client, engine, source):
    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET " + assignment))
    assert client.get(ENDPOINT, headers=login(client)).status_code == code
    assert not source.calls


@pytest.mark.parametrize("fault", ["forbidden", "path", "missing", "id", "sha", "size"])
def test_corruption_never_delivers_bytes(client, source, fault):
    if fault == "forbidden":
        source.result = None
    if fault == "path":
        source.result["file_path"] = "https://untrusted.invalid/private-name.mp3"
    if fault == "missing":
        source.result.pop("file_unique_id")
    if fault == "id":
        source.result["file_unique_id"] = "another"
    if fault == "sha":
        source.content = b"x" * len(source.content)
    if fault == "size":
        source.content += b"x"
    response = client.get(ENDPOINT, headers=login(client))
    assert response.status_code == 503 and response.json()["error"]["code"] == "media_unavailable"
    assert source.calls == (["POST", "GET"] if fault in ("sha", "size") else ["POST"])
    assert all(x not in response.text for x in [TOKEN, FILE_ID, UNIQUE, "private-name.mp3"])


@pytest.mark.parametrize("action,code", [("withdraw", 404), ("logout", 401), ("disable", 403)])
def test_authorization_rechecked_before_serving(client, source, engine, action, code):
    headers = login(client)

    def revoke():
        with engine.begin() as db:
            if action == "withdraw":
                db.execute(text("UPDATE track_versions SET withdrawn_at=now()"))
            if action == "logout":
                db.execute(text("DELETE FROM sessions"))
            if action == "disable":
                db.execute(text("""
                    WITH disabled AS (
                        INSERT INTO config_versions(revision,settings,change_reason)
                        SELECT 2, jsonb_set(settings,'{feature_flags,artist_music}','false'), 'test'
                        FROM config_versions WHERE revision=1 RETURNING id
                    ) UPDATE config_head SET current_id=(SELECT id FROM disabled)
                """))

    source.before_delivery = revoke
    assert client.get(ENDPOINT, headers=headers).status_code == code
    assert source.calls == ["POST", "GET"]


def test_parallel_requests_share_download(client, source, monkeypatch):
    headers = login(client)
    joined = Event()
    original = preview.Future

    class Signal(original):
        def result(self, *a, **kw):
            joined.set()
            return super().result(*a, **kw)

    def wait_for_follower():
        assert joined.wait(timeout=5)

    monkeypatch.setattr(preview, "Future", Signal)
    source.before_delivery = wait_for_follower
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(client.get, ENDPOINT, headers=headers) for _ in range(2)]
        assert all(job.result(timeout=10).content == source.content for job in jobs)
    assert source.calls == ["POST", "GET"]
