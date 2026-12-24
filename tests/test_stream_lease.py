"""Optional playback election across separate API pools using the real PostgreSQL dialect."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import anyio
import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from services.api.main import create_app
from tests.fixtures import OWNER_ID, MemberFixture
from tests.test_api import CONFIG, ORIGIN, URL, login
from tests.test_live_uploads import (AUTHOR, MOUNT, _draft, _error, _review,
                                     _submit, icecast, live, mp3)  # noqa: F401
from tests.test_studio import meta, studio  # noqa: F401


def _activate(api, headers, enabled=True, revision=1):
    response = api.patch(CONFIG, headers=headers, json={
        "expected_revision": revision, "reason": "Проверка изолированного переключения",
        "patch": {"feature_flags.single_stream": enabled}
    })
    assert response.status_code == 200, response.text


def _query(api, auth, *, personal=False, prior=None):
    source = "/radio/preferences" if personal else "/radio/first"
    mode = api.get(URL + source, headers=auth).json()
    assert mode["single_stream"] is True
    result = {"scope": mode["lease_scope"], "lease": str(uuid4())}
    if prior:
        result["previous"] = prior["lease"]
    return result


def _slot(engine, secret):
    with engine.connect() as db:
        schema = db.scalar(text("SELECT current_schema()"))
    other = create_engine(engine.url, connect_args={"options": f"-csearch_path={schema}"}, hide_parameters=True)
    app = create_app(other, secret, ORIGIN, membership_client=MemberFixture(), closed_ids=(OWNER_ID, AUTHOR))
    client = TestClient(app, base_url="https://testserver")
    client.synthetic_secret = secret
    return client, other


def _audio(content):
    async def body():
        yield content
    return httpx.Response(200, headers={"Content-Type": "audio/mpeg"}, content=body())


def test_flag_cannot_be_enabled_before_the_optional_migration(live):  # noqa: F811
    api = live.api
    owner = login(api)
    response = api.patch(CONFIG, headers=owner, json={
        "expected_revision": 1, "reason": "Проверка отсутствия схемы",
        "patch": {"feature_flags.single_stream": True}
    })
    _error(response, 503, "stream_lease_unavailable")
    config = api.get(CONFIG, headers=owner).json()
    assert config["revision"] == 1 and config["values"]["feature_flags.single_stream"] is False


def test_off_mode_is_unchanged_and_live_winner_is_shared_between_slots(studio, icecast, engine):  # noqa: F811
    a = studio.api
    admin = login(a)
    assert a.get(CONFIG, headers=admin).json()["values"]["feature_flags.single_stream"] is False
    author_a = login(a, AUTHOR)
    assert a.get(MOUNT).status_code == 403
    for account in (admin, author_a):
        assert a.put(URL + "/community/listener", headers=account, json={"display_name":"Слушатель"}).is_success
    assert "single_stream" not in a.get(URL + "/radio/first", headers=author_a).json()
    icecast.return_value = _audio(b"original")
    assert a.get(MOUNT).content == b"original"
    with engine.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.stream_intents")) == 0
    _activate(a, admin)
    _error(a.get(MOUNT), 409, "stream_lease_required")
    older = _query(a, author_a)
    b, slot = _slot(engine, a.synthetic_secret)
    started, replaced = Event(), Event()

    async def old():
        yield b"old"
        started.set()
        assert await anyio.to_thread.run_sync(replaced.wait, 6)
        yield b"forbidden"

    try:
        with b:
            owner_b = login(b)
            another = _query(b, owner_b)
            icecast.side_effect = [
                httpx.Response(200, headers={"Content-Type": "audio/mpeg"}, content=old()),
                _audio(b"other member"), _audio(b""), _audio(b"new device"), _audio(b"owner continues"),
                _audio(b"manual restart"), _audio(b"original again"),
            ]
            with ThreadPoolExecutor(max_workers=1) as tasks:
                first = tasks.submit(a.get, MOUNT, params=older)
                try:
                    assert started.wait(5)
                    assert b.get(MOUNT, params=another).content == b"other member"
                    assert not first.done()
                    author_b = login(b, AUTHOR)
                    _error(b.get(MOUNT, params=_query(b, author_b)), 503, "off_air")
                    assert not first.done()
                    winner = _query(b, author_b)
                    assert winner["scope"] != older["scope"]
                    assert b.get(MOUNT, params=winner).content == b"new device"
                finally:
                    replaced.set()
                old_output = first.result(timeout=6)
            assert old_output.status_code == 200 and old_output.content == b"old"
            _error(a.get(MOUNT, params=older), 409, "stream_replaced")
            winner_owner = _query(b, login(b))
            assert b.get(MOUNT, params=winner_owner).content == b"owner continues"
            assert a.get(MOUNT, params=_query(a, author_a)).content == b"manual restart"
            _activate(a, admin, False, revision=2)
            assert a.get(MOUNT).content == b"original again"
    finally:
        slot.dispose()


def test_personal_ranges_share_a_lease_and_autoplay_cannot_reclaim_it(studio, mp3, engine):  # noqa: F811
    a = studio.api
    owner, author = login(a), login(a, AUTHOR)
    upload = _draft(a, author, details=meta())
    result = _submit(a, author, upload, mp3[0]).json()
    assert _review(a, owner, upload).status_code == 200
    path = URL + "/radio/personal/" + result["track_version_id"]
    original = next(iter(studio.files.values()))
    _activate(a, owner)
    ticket = _query(a, author, personal=True)
    b, slot = _slot(engine, a.synthetic_secret)
    try:
        with b:
            author_b = login(b, AUTHOR)
            new = _query(b, author_b, personal=True)
            def read_range(pair):
                requested, expected = pair
                response = a.get(path, params=ticket, headers={"Range": requested})
                assert response.status_code == 206 and response.content == expected
                assert response.headers["accept-ranges"] == "bytes" and response.headers["content-range"]

            with ThreadPoolExecutor(max_workers=2) as requests:
                list(requests.map(read_range, [("bytes=0-9", original[:10]), ("bytes=-10", original[-10:])]))
            rejected = b.get(path, params=new, headers={"Range": f"bytes={len(original)}-"})
            assert rejected.status_code == 416 and rejected.headers["content-range"] == f"bytes */{len(original)}"
            assert a.get(path, params=ticket, headers={"Range": "bytes=4-8"}).content == original[4:9]
            assert b.get(path, params=new, headers={"Range": "bytes=0-9"}).content == original[:10]
            _error(a.get(path, params=ticket, headers={"Range": "bytes=0-4"}), 409, "stream_replaced")
            missing = _query(a, author, personal=True, prior=ticket)
            _error(a.get(path, params=missing, headers={"Range": "bytes=0-4"}), 409, "stream_replaced")
            # A different valid radio cookie cannot reuse another device's discriminator.
            _error(b.get(path, params=ticket, headers={"Range": "bytes=0-4"}), 409, "stream_replaced")
            successor = _query(b, author_b, personal=True, prior=new)
            assert b.get(path, params=successor, headers={"Range": "bytes=0-9"}).content == original[:10]
            assert b.get(path, params=successor, headers={"Range": "bytes=-6"}).content == original[-6:]
            _error(b.get(path, params=new, headers={"Range": "bytes=-6"}), 409, "stream_replaced")
        with engine.begin() as db:
            assert db.scalar(text("SELECT count(*) FROM zrd_extensions.stream_intents")) == 3
            assert db.scalar(text("SELECT count(*) FROM zrd_extensions.stream_active")) == 1
    finally:
        slot.dispose()
