"""Closed upload to manual review. PostgreSQL, actual MP3 frames and offline transport."""

import hashlib
import secrets
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from services.api import listen, preview, uploads
from services.api.feedback import register_airing
from services.api.main import create_app
from services.bot.storage import MediaRef, StorageError
from services.worker.audio import _syncsafe
from services.worker.synthetic import write_mp3
from tests.fixtures import OWNER_ID, MemberFixture, signed
from tests.test_api import CONFIG, ORIGIN, URL, login


AUTHOR = 710001
CHANNEL = -1000000000911
BOT = 123456
UPLOAD = URL + "/uploads"
REVIEW = URL + "/moderation/tracks"
MANUAL = URL + "/cities/manual"
MOUNT = "/radio/first"
STATUS = URL + MOUNT
FORM = dict(artist="Тестовый проект", title="Тест эфира", genre="Рок", style="Инди",
            rights_music=True, rights_radio=True, used_ai=False)


@pytest.fixture(scope="module")
def mp3(tmp_path_factory):
    root = tmp_path_factory.mktemp("closed-mp3")
    sounds = []
    for index, rate in enumerate([44100, 48000]):
        path = root / f"{index}.mp3"
        write_mp3(path, seconds=8, sample_rate=rate, frequency=440+index*300)
        sounds.append(path.read_bytes())
    return sounds


@pytest.fixture
def live(engine, monkeypatch):
    token = f"{BOT}:" + secrets.token_hex(24)
    monkeypatch.setenv("TELEGRAM_STORAGE_CHAT_ID", str(CHANNEL))
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "synthetic_bot")
    provider = MagicMock()
    pool = Mock()
    monkeypatch.setattr(uploads, "TelegramStorage", provider)
    monkeypatch.setattr(uploads, "PreviewPool", lambda: pool)
    monkeypatch.setattr(preview, "PreviewPool", lambda: pool)
    put = provider.return_value.__enter__.return_value.put
    files = {}

    def store(path, idempotency_key):
        body = path.read_bytes()
        n = len(files) + 1
        ref = MediaRef(BOT, CHANNEL, n, f"hidden_file_{n}", f"hidden_unique_{n}",
                       len(body), hashlib.sha256(body).hexdigest())
        assert path.stat().st_mode & 0o777 == 0o600
        files[ref] = body
        return ref

    def load(ref, key, chat_id):
        assert key == token and chat_id == CHANNEL
        return files[ref]

    put.side_effect = store
    pool.load.side_effect = load
    app = create_app(engine, token, ORIGIN, membership_client=MemberFixture(),
                     closed_ids=(OWNER_ID, AUTHOR))
    with TestClient(app, base_url="https://testserver") as client:
        client.synthetic_secret = token
        yield SimpleNamespace(api=client, files=files, provider=provider, put=put, pool=pool,
                              store=store, load=load)


def _publish_profile(api, headers):
    profile = api.get(URL + "/professional/me",headers=headers)
    if profile.is_success and not profile.json()["active"]:
        page = URL + "/music/me/page"
        current = api.get(page,headers=headers).json()
        prepared = api.put(page,headers=headers,json={
            "action":"publish", "expected_revision":current["revision"],
            "form":{"name":current["form"].get("name") or FORM["artist"], "genres":[FORM["genre"]]}
        })
        assert prepared.status_code == 200, prepared.text


def _draft(api, headers, **values):
    _publish_profile(api,headers)
    body = {**FORM, "request_id": str(uuid4()), **values}
    if body.get("used_ai"):
        body.setdefault("ai_origin","partial")
    response = api.post(UPLOAD, json=body, headers=headers)
    assert response.status_code == 200 and response.json()["status"] == "draft", response.text
    return response.json()["upload_id"]


def _submit(api, headers, upload_id, data, **extra):
    return api.put(f"{UPLOAD}/{upload_id}/audio", content=data,
                   headers={**headers, "Content-Type": "audio/mpeg",
                            "X-ZRD-Material-Rights": ("2026-12-15.1;composition,performance,recording,placement,"
                                                      "on_demand,first_airing,repeat_airing,cover,images,vocals,"
                                                      "lyrics,no_samples,no_derivative"), **extra})


def _review(api, headers, upload_id, decision="approved"):
    return api.post(f"{REVIEW}/{upload_id}", headers=headers, json={"decision": decision})


def _error(response, status, code):
    assert response.status_code == status and response.json()["error"]["code"] == code, response.text


def _role(engine, role):
    with engine.begin() as db:
        db.execute(text("UPDATE users SET role=:role WHERE telegram_id=:uid"),
                   {"uid": AUTHOR, "role": role})


def test_closed_manual_city_and_explicit_rights(live, api, engine):
    place = {"city": "Тестовый город", "region": "Тестовая область"}
    _error(api.post(MANUAL, headers=login(api), json=place), 403, "forbidden")
    client = live.api
    assert client.post(URL+"/auth/telegram", json={
        "init_data": signed(client.synthetic_secret, AUTHOR+1),
    }).status_code == 403
    author = login(client, AUTHOR, city=False)
    body = dict(FORM, request_id=str(uuid4()))
    assert client.get(UPLOAD + "/options").status_code == 401
    _error(client.get(UPLOAD + "/options", headers=author), 403, "city_required")
    _error(client.post(UPLOAD, headers=author, json=body), 403, "city_required")
    assert client.post(MANUAL, headers=author, json=dict(place, city="=test")).status_code == 422
    first = client.post(MANUAL, headers=author, json=place)
    assert first.status_code == 200
    again = client.post(MANUAL, headers=author, json=dict(place, city=place["city"].upper()))
    assert again.json()["city_id"] == first.json()["city_id"]
    options = client.get(UPLOAD+"/options", headers=author).json()
    assert options["city"] == place["city"] and not options["recent"]
    assert options["max_file_bytes"] == 24_000_000 and options["max_duration_seconds"] == 480
    for field in ("rights_music", "rights_radio"):
        _error(client.post(UPLOAD, headers=author, json={**body, field: False}),
               422, "rights_required")
    for patch in ({"genre": " "}, {"style": ""}, {"rights_music": 1}, {"owner_id": str(uuid4())},
                  {"artist": "test\0test"}, {"title": "test\nname"}):
        assert client.post(UPLOAD, headers=author, json={**body, **patch}).status_code == 422
    with engine.begin() as db:
        assert not db.scalar(text("SELECT count(*) FROM live_uploads"))
        assert db.scalar(text("SELECT count(*) FROM cities WHERE external_ref LIKE 'manual:%'")) == 1
    live.provider.assert_not_called()


def test_closed_real_mp3_idempotent_manual_approval(live, engine, tmp_path):
    api = live.api
    owner, author = login(api), login(api, AUTHOR)
    request_id = str(uuid4())
    key = _draft(api, author, request_id=request_id)
    assert _draft(api, author, request_id=request_id) == key
    _error(api.post(UPLOAD, headers=author, json=dict(FORM, request_id=request_id, title="Другое")),
           409, "request_conflict")
    path = tmp_path / "source.mp3"
    write_mp3(path, seconds=480, size_bytes=24_000_000)
    data = path.read_bytes()
    _error(_submit(api, owner, key, b"wrong owner"), 404, "not_found")
    response = _submit(api, author, key, data)
    assert response.status_code == 200, response.text
    record = response.json()
    assert record["status"] == "pending" and record["upload_id"] == key
    assert record["source_size_bytes"] == 24_000_000
    assert record["source_sha256"] == hashlib.sha256(data).hexdigest()
    assert record["size_bytes"] < 20_000_000
    stored = next(iter(live.files.values()))
    assert record["sha256"] == hashlib.sha256(stored).hexdigest()
    assert stored[:6] == b"ID3\x03\0\0"
    raw = data[10+_syncsafe(data[6:10]):]
    assert stored[10+_syncsafe(stored[6:10]):] == raw
    assert record["audio_sha256"] == hashlib.sha256(raw).hexdigest()
    for value in (record["track_id"], record["track_version_id"], FORM["title"], FORM["artist"]):
        assert value.encode("utf-16-le") in stored[:1000]
    assert _submit(api, author, key, data).json() == record
    assert api.post(UPLOAD, headers=author, json=dict(FORM, request_id=request_id)).json() == {
        "upload_id": key, "status": "pending",
    }
    live.provider.assert_called_once_with(api.synthetic_secret, CHANNEL, username="synthetic_bot")
    assert live.put.call_count == 1 and not live.put.call_args.args[0].exists()
    assert live.put.call_args.args[1] == key
    review = f"{REVIEW}/{key}/audio"
    track = URL + "/music/tracks/" + record["track_id"]
    assert api.get(track, headers=author).status_code == 404
    assert api.get(REVIEW, headers=author).status_code == 403
    assert api.get(review, headers=author).status_code == 403
    assert _review(api, author, key).status_code == 403
    live.pool.load.assert_not_called()
    queue = api.get(REVIEW, headers=owner)
    assert queue.json()["items"][0]["upload_id"] == key
    for value in (api.synthetic_secret, str(CHANNEL), "hidden_file", "hidden_unique"):
        assert value not in response.text and value not in queue.text
    listen = api.get(review, headers=owner)
    assert listen.status_code == 200 and listen.content == stored
    assert listen.headers["content-type"] == "audio/mpeg" and "no-store" in listen.headers["cache-control"]
    with engine.begin() as db:
        before = db.execute(text("SELECT * FROM track_versions")).one()
        assert before.approved_at is None and not before.broadcast_allowed
        assert db.scalar(text("SELECT fingerprint FROM live_uploads"))
        assert not db.scalar(text("SELECT count(*) FROM playback_sessions"))
    for _ in range(2):
        assert _review(api, owner, key).json() == {"status": "approved"}
    _error(_review(api, owner, key, "rejected"), 409, "reviewed")
    assert api.get(review, headers=owner).status_code == 404
    assert api.get(track, headers=owner).json()["versions"][0]["title"] == FORM["title"]
    assert api.get(UPLOAD + "/options", headers=author).json()["recent"] == [
        {"genre": FORM["genre"], "style": FORM["style"]}]
    with engine.begin() as db:
        after = db.execute(text("SELECT * FROM track_versions")).one()
        assert after.approved_at and after.broadcast_allowed and after.sha256 == record["sha256"]
        event = db.execute(text("SELECT * FROM audit_log WHERE action='tracks.review'")).one()
        assert str(event.target_id) == key and event.diff["status"] == ["pending", "approved"]


def test_validation_precedes_storage(live, engine, mp3, monkeypatch):
    api = live.api
    author = login(api, AUTHOR)
    key = _draft(api, author)
    _error(_submit(api, author, key, mp3[0], **{"Content-Type": "audio/wav"}), 415, "invalid_format")
    _error(_submit(api, author, key, b"x", **{"Content-Length": "24000001"}), 413, "too_large")
    _error(_submit(api, author, key, b"RIFF"), 422, "invalid_format")
    _error(_submit(api, author, key, mp3[0][:-1]), 422, "corrupt_audio")
    monkeypatch.delenv("TELEGRAM_STORAGE_CHAT_ID")
    _error(_submit(api, author, key, mp3[0]), 503, "media_unavailable")
    with engine.begin() as db:
        assert db.scalar(text("SELECT status FROM live_uploads")) == "draft"
        assert db.scalar(text("SELECT claimed_at FROM live_uploads")) is None
    live.provider.assert_not_called()


@pytest.mark.parametrize("failure", ["delivery_unknown", "wrong_hash", "wrong_channel", "no_unique_id"])
def test_uncertain_transfer_not_repeated_with_same_or_new_request(live, engine, mp3, failure):
    api = live.api
    author = login(api, AUTHOR)
    key = _draft(api, author)

    def fail(path, idempotency_key):
        if failure == "delivery_unknown":
            raise StorageError(failure)
        ref = live.store(path, idempotency_key)
        if failure == "wrong_hash":
            return replace(ref, sha256="0"*64)
        if failure == "wrong_channel":
            return replace(ref, chat_id=CHANNEL-1)
        return replace(ref, file_unique_id=None)

    live.put.side_effect = fail
    _error(_submit(api, author, key, mp3[0]), 503, "upload_uncertain")
    _error(_submit(api, author, key, mp3[0]), 409, "upload_uncertain")
    another = _draft(api, author, title="Повтор")
    changed = mp3[0].replace(b"RADIO ZRD synthetic", b"RADIO ZRD different")
    assert changed != mp3[0]
    _error(_submit(api, author, another, changed), 409, "duplicate_audio")
    assert live.put.call_count == 1 and not live.put.call_args.args[0].exists()
    with engine.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM live_uploads WHERE status='uncertain'")) == 1
        assert not db.scalar(text("SELECT count(*) FROM tracks"))


def test_claim_visible_during_upload_and_release_on_rejection(live, engine, mp3):
    api = live.api
    owner, author = login(api), login(api, AUTHOR)
    key = _draft(api, author)
    started, finish = Event(), Event()

    def delayed(path, idempotency_key):
        started.set()
        assert finish.wait(10)
        return live.store(path, idempotency_key)

    live.put.side_effect = delayed
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(_submit, api, author, key, mp3[0])
        try:
            assert started.wait(10)
            _error(_submit(api, author, key, mp3[0]), 409, "upload_processing")
        finally:
            finish.set()
        assert future.result(timeout=10).status_code == 200
    assert live.put.call_count == 1
    _role(engine, "moderator")
    _error(_review(api, author, key), 403, "forbidden")
    assert _review(api, owner, key, "rejected").json() == {"status": "rejected"}
    _error(_review(api, owner, key), 409, "reviewed")
    with engine.begin() as db:
        denied = db.execute(text("SELECT * FROM track_versions")).one()
        assert not denied.broadcast_allowed and denied.approved_at is None
    live.put.side_effect = live.store
    assert _submit(api, author, _draft(api, author), mp3[0]).status_code == 200


def test_admin_review_rechecks_role_after_preview(live, engine, mp3):
    api = live.api
    owner, reviewer = login(api), login(api, AUTHOR)
    key = _draft(api, owner)
    assert _submit(api, owner, key, mp3[0]).status_code == 200
    path = f"{REVIEW}/{key}/audio"
    _role(engine, "admin")
    live.pool.load.side_effect = StorageError("unavailable")
    _error(api.get(path, headers=reviewer), 503, "media_unavailable")

    def demote(*args):
        _role(engine, "moderator")
        return live.load(*args)

    live.pool.load.side_effect = demote
    _error(api.get(path, headers=reviewer), 401, "invalid_session")
    _error(_review(api, reviewer, key), 403, "forbidden")
    _role(engine, "admin")
    assert _review(api, reviewer, key).json() == {"status": "approved"}


def test_changed_owner_policy_blocks_transfer_before_claim(live, mp3, monkeypatch):
    api = live.api
    owner, author = login(api), login(api, AUTHOR)
    key = _draft(api, author)
    prepare = uploads.prepare_track

    @contextmanager
    def changed(*args, **kwargs):
        with prepare(*args, **kwargs) as item:
            result = api.patch(CONFIG, headers=owner, json={
                "expected_revision": 1, "reason": "Проверка лимита",
                "patch": {"uploads.daily_limit_per_user": 2},
            })
            assert result.status_code == 200
            yield item

    monkeypatch.setattr(uploads, "prepare_track", changed)
    _error(_submit(api, author, key, mp3[0]), 409, "stale_revision")
    live.provider.assert_not_called()


def test_owner_limits_and_existing_airing_free_queue_slot(live, engine, mp3):
    api = live.api
    owner, author = login(api), login(api, AUTHOR)
    assert api.patch(CONFIG, headers=owner, json={
        "expected_revision": 1, "reason": "Проверка очереди",
        "patch": {"uploads.queue_limit_per_user": 1, "uploads.daily_limit_per_user": 2},
    }).status_code == 200
    first, second = _draft(api, author), _draft(api, author, title="Второй")
    receipt = _submit(api, author, first, mp3[0]).json()
    assert _submit(api, author, second, mp3[1]).status_code == 200
    assert _review(api, owner, first).status_code == 200
    _error(_review(api, owner, second), 409, "queue_full")
    _error(_submit(api, author, _draft(api, author), mp3[0]), 429, "upload_quota")
    assert live.put.call_count == 2
    with engine.begin() as db:
        uid = db.scalar(text("SELECT owner_id FROM live_uploads WHERE upload_id=:id"), {"id": UUID(first)})
        register_airing(db, "test", 1, uuid4(), receipt["track_version_id"], uid)
    assert _review(api, owner, second).status_code == 200


def test_closed_first_only_current_main_airing(live, engine, mp3):
    api = live.api
    assert api.get(STATUS).status_code == 401
    _error(api.get(STATUS, headers=login(api, AUTHOR, city=False)), 403, "city_required")
    owner, author = login(api), login(api, AUTHOR)
    silent = dict(active=False, artist=None, title=None, marker=None, sequence=None,
                  playback_session_id=None, track_version_id=None)
    assert api.get(STATUS, headers=author).json() == silent
    key = _draft(api, author)
    receipt = _submit(api, author, key, mp3[1]).json()
    assert _review(api, owner, key).json() == {"status": "approved"}
    assert api.get(STATUS, headers=author).json() == silent
    version = receipt["track_version_id"]
    playback = uuid4()
    with engine.begin() as db:
        uid = db.scalar(text("SELECT owner_id FROM live_uploads WHERE upload_id=:id"), {"id": key})
        register_airing(db, "main", 3, playback, version, uid)
        register_airing(db, "test", 4, uuid4(), version, uid)
        db.execute(text("UPDATE playback_sessions SET ends_at=clock_timestamp()+interval '1 minute'"))
    assert api.get(STATUS, headers=author).json() == dict(
        active=True, artist=FORM["artist"], title=FORM["title"], marker=f"3-{version}-{playback.hex}",
        sequence=3, playback_session_id=str(playback), track_version_id=version,
    )
    with engine.begin() as db:
        db.execute(text("UPDATE playback_sessions SET ends_at=clock_timestamp() WHERE station_id='main'"))
    assert api.get(STATUS, headers=author).json() == silent


@pytest.fixture
def icecast(monkeypatch):
    """Run the actual HTTP client with an in-process transport and no DNS/socket access."""
    origin = Mock()
    clients = []

    def offline(**kwargs):
        assert kwargs["trust_env"] is False
        client = httpx.AsyncClient(transport=httpx.MockTransport(origin), **kwargs)
        clients.append(client)
        return client

    monkeypatch.setattr(listen, "httpx", SimpleNamespace(
        AsyncClient=offline, Timeout=httpx.Timeout, HTTPError=httpx.HTTPError,
    ))
    yield origin
    assert all(client.is_closed for client in clients)


def test_first_mount_secure_cookie_fixed_upstream_and_no_credential_forwarding(live, icecast, mp3):
    api = live.api
    _error(api.get(MOUNT), 401, "invalid_session")
    login(api, AUTHOR, city=False)
    _error(api.get(MOUNT), 401, "invalid_session")
    author = login(api, AUTHOR)
    _error(api.get(MOUNT + "?url=test"), 400, "invalid_body")
    _error(api.get(MOUNT, headers={"Origin": "https://other.invalid"}), 403, "forbidden")
    icecast.assert_not_called()

    async def body():
        yield mp3[0][:1024]
        yield mp3[0][1024:]

    for icy in (False, True):
        headers = {"Content-Type": "audio/mpeg", "X-Internal": "private"}
        request = {**author, "X-Custom": "private"}
        if icy:
            headers["icy-metaint"] = "16384"
            request["Icy-MetaData"] = "1"
        icecast.return_value = httpx.Response(200, headers=headers, content=body())
        stream = api.get(MOUNT, headers=request)
        assert stream.status_code == 200 and stream.content == mp3[0]
        assert stream.headers["content-type"] == "audio/mpeg"
        assert "no-store" in stream.headers["cache-control"]
        assert stream.headers["x-accel-buffering"] == "no" and "x-internal" not in stream.headers
        assert stream.headers.get("icy-metaint") == ("16384" if icy else None)
        outgoing = icecast.call_args.args[0]
        assert outgoing.method == "GET" and str(outgoing.url) == "http://icecast:8000/main.mp3"
        assert outgoing.headers.get("icy-metadata") == ("1" if icy else None)
        assert outgoing.headers["accept-encoding"] == "identity"
        assert not {"authorization", "cookie", "x-custom"} & set(outgoing.headers)
    assert api.post(URL + "/auth/logout", headers=author).status_code == 200
    _error(api.get(MOUNT), 401, "invalid_session")
    assert icecast.call_count == 2


def test_first_mount_off_air_or_bad_upstream(live, icecast):
    api = live.api
    login(api)
    audio = {"Content-Type": "audio/mpeg"}
    for code, headers, request in (
        (404, audio, {}), (302, {**audio, "Location": "https://other.invalid"}, {}),
        (200, {"Content-Type": "text/plain"}, {}),
        (200, {**audio, "icy-metaint": "8192"}, {}),
        (200, {**audio, "icy-metaint": "0"}, {"Icy-MetaData": "1"}),
        (200, {**audio, "icy-metaint": "1048577"}, {"Icy-MetaData": "1"}),
    ):
        icecast.return_value = httpx.Response(code, headers=headers, content=b"internal error")
        response = api.get(MOUNT, headers=request)
        _error(response, 503, "off_air")
        assert "internal error" not in response.text
    icecast.side_effect = httpx.ReadTimeout("internal error")
    _error(api.get(MOUNT), 503, "off_air")


def test_first_mount_stops_stream_after_revocation(live, icecast, engine, mp3, monkeypatch):
    api = live.api
    login(api, AUTHOR)
    clock = Mock(return_value=100)
    monkeypatch.setattr(listen, "time", SimpleNamespace(monotonic=clock))

    async def source():
        yield mp3[1][:4096]
        with engine.begin() as db:
            db.execute(text("DELETE FROM sessions WHERE user_id IN "
                            "(SELECT id FROM users WHERE telegram_id=:uid)"), {"uid": AUTHOR})
        clock.return_value = 105
        yield mp3[1][4096:]

    icecast.return_value = httpx.Response(200, headers={"Content-Type": "audio/mpeg"},
                                         content=source())
    stream = api.get(MOUNT)
    assert stream.status_code == 200 and stream.content == mp3[1][:4096]
    _error(api.get(MOUNT), 401, "invalid_session")
    icecast.assert_called_once()
