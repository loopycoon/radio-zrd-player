"""Personal audio range handling and stream cleanup on disconnection."""

from types import SimpleNamespace
from unittest.mock import Mock

import anyio
import pytest
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect

from services.api import selection
from services.api.main import create_app
from services.api.selection import PersonalStream, byte_range
from tests.fixtures import OWNER_ID, signed
from tests.test_api import ORIGIN, URL, login
from tests.test_closed_access import COOKIE, OTHER, ROLES
from tests.test_live_uploads import AUTHOR, _draft, _review, _submit, live, mp3  # noqa: F401
from tests.test_membership_api import AUTH, CHATS, CHECK, auth
from tests.test_studio import meta, studio  # noqa: F401


@pytest.mark.parametrize(("range_value", "expected"), [
    (None, (0, 999)),
    ("bytes=4-10", (4, 10)),
    ("bytes=0-343434", (0, 999)),
    ("bytes=10-", (10, 999)),
    ("bytes=-10", (990, 999)),
    ("bytes=-10000", (0, 999)),
])
def test_single_audio_range(range_value, expected):
    assert byte_range(range_value, 1000) == expected


@pytest.mark.parametrize("range_value", [
    "", "bytes=-0", "bytes=-", "bytes=17-16", "bytes=1000-", "bytes=0-1,4-5", "bytes=١-٢",
])
def test_reject_unsatisfiable_range(range_value):
    with pytest.raises(ValueError):
        byte_range(range_value, 1000)


@pytest.mark.parametrize("fail_at", [None, "http.response.start", "http.response.body"])
def test_stream_releases_seat_even_without_full_iteration(fail_at):
    released = []

    async def content():
        yield b"mp3"

    async def receive():
        pytest.fail("ASGI 2.4 does not need to poll receive to handle the send failure")

    async def send(message):
        if message["type"] == fail_at:
            raise OSError("closed")

    response = PersonalStream(content(), release=lambda: released.append(True))
    scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
    if fail_at:
        with pytest.raises(ClientDisconnect):
            anyio.run(response, scope, receive, send)
    else:
        anyio.run(response, scope, receive, send)
    assert released == [True]


def test_ordinary_subscriber_loses_personal_audio_after_slow_download(studio, mp3, engine, monkeypatch):  # noqa: F811
    upload_api = studio.api
    draft = _draft(upload_api, login(upload_api, AUTHOR), details=meta())
    receipt = _submit(upload_api, login(upload_api, AUTHOR), draft, mp3[0]).json()
    assert _review(upload_api, login(upload_api), draft).is_success
    version = receipt["track_version_id"]
    path = URL + "/radio/personal/" + version
    key = upload_api.synthetic_secret
    verifier = Mock()
    verifier.check_first.return_value = True
    verifier.group_invite.return_value = None
    app = create_app(engine, key, ORIGIN, membership_client=verifier, main_group=CHATS[0],
                     initial_roles=ROLES)
    with TestClient(app, base_url="https://testserver") as api:
        api.synthetic_secret = key
        owner = login(api, OWNER_ID)
        assert api.post(URL + "/admin/testers/group-beta", headers=owner,
                        json={"enabled": True, "expected_revision": 1}).is_success
        api.cookies.clear()
        verifier.check_first.return_value = False
        gate = api.post(AUTH, json={"init_data": signed(key, OTHER)}).json()
        assert gate["membership_state"] == "missing" and "access_token" not in gate
        assert api.get(path).status_code == 401
        verifier.check_first.return_value = True
        joined = api.post(CHECK, json={"check_token": gate["check_token"]})
        assert joined.json()["me"] == {
            "role":"user", "group_beta":True, "city_id":None, "profile_ready":False,
        }
        user = auth(joined.json()["access_token"])
        assert api.get(path).status_code == 403
        city = api.get(URL + "/cities", headers=user).json()["items"][0]["id"]
        assert api.patch(URL + "/me", headers=user, json={"city_id":city}).json()["profile_ready"] is False
        assert api.get(path).status_code == 403
        assert api.put(URL + "/community/listener", headers=user, json={"display_name":"Слушатель"}).is_success
        page = api.post(URL + "/radio/selection", headers=user,
                        json={"filters": {"genre": "рОк"}, "offset": 32})
        assert page.json() == {"total": 1, "items": []}
        content = next(iter(studio.files.values()))
        # A browser can request the final bytes without downloading the whole body.
        response = api.get(path, headers={"Range": "bytes=-12"})
        assert response.status_code == 206 and response.content == content[-12:]
        invalid = api.get(path, headers={"Range": f"bytes={len(content)}-"})
        assert invalid.status_code == 416 and invalid.headers["Content-Range"] == f"bytes */{len(content)}"
        clock = Mock(return_value=100)
        monkeypatch.setattr(selection, "time", SimpleNamespace(monotonic=clock))

        def finish_download(ref, token, chat_id):
            verifier.check_first.return_value = False
            clock.return_value += 13
            return studio.load(ref, token, chat_id)

        studio.pool.load.side_effect = finish_download
        assert api.get(path, headers={"Range": "bytes=0-10"}).status_code == 403
        # The old cookie no longer grants any access even before the next login attempt.
        assert api.get(path, headers={"Cookie": COOKIE + "=" + joined.cookies.get(
            COOKIE, path="/api/v1/radio/")}).status_code == 401
