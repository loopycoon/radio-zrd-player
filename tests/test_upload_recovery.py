from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from uuid import uuid4

from sqlalchemy import text
from starlette.requests import ClientDisconnect

from services.api import uploads
from tests.test_api import login
from tests.test_live_uploads import AUTHOR, FORM, UPLOAD, _draft, _submit, live, mp3  # noqa: F401
from tests.test_studio import meta, studio  # noqa: F401


def _draft_attempt(api, headers):
    request_id = str(uuid4())
    values = {"request_id":request_id, "details":meta()}
    draft = _draft(api, headers, **values)
    return UPLOAD + "/attempts/" + request_id, draft, values


def test_cancel_after_validation_before_claim_does_not_send(studio, mp3, engine, monkeypatch):  # noqa: F811
    api = studio.api
    author, staff = login(api, AUTHOR), login(api)
    attempt, draft, original = _draft_attempt(api, author)
    assert api.get(attempt, headers=staff).json() == {"status":"missing"}
    assert api.delete(attempt, headers=staff).json() == {"status":"missing"}
    assert api.get(attempt, headers=author).json()["status"] == "draft"

    ready, proceed = Event(), Event()
    prepare = uploads.prepare_track

    @contextmanager
    def wait_after_validation(*args, **kwargs):
        with prepare(*args, **kwargs) as result:
            ready.set()
            assert proceed.wait(10)
            yield result

    monkeypatch.setattr(uploads, "prepare_track", wait_after_validation)
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(_submit, api, author, draft, mp3[0])
        try:
            assert ready.wait(10)
            assert api.delete(attempt, headers=author).json()["status"] == "cancelled"
            assert api.delete(attempt, headers=author).json()["status"] == "cancelled"
        finally:
            proceed.set()
        result = running.result(10)
    assert result.status_code == 409 and result.json()["error"]["code"] == "upload_cancelled"
    assert not studio.put.called and not studio.files
    assert _submit(api, author, draft, mp3[0]).status_code == 409
    resumed = api.post(UPLOAD, json={**FORM, **original}, headers=author)
    assert resumed.json() == {"upload_id":draft, "status":"cancelled"}
    with engine.connect() as db:
        assert db.scalar(text("SELECT claimed_at FROM live_uploads WHERE upload_id=:id"), {"id":draft}) is None


def test_cancel_cannot_remove_a_track_already_claimed(studio, mp3):  # noqa: F811
    api = studio.api
    author = login(api, AUTHOR)
    attempt, draft, _ = _draft_attempt(api, author)
    ready, proceed = Event(), Event()
    store = studio.put.side_effect

    def wait_after_claim(path, key):
        ready.set()
        assert proceed.wait(10)
        return store(path, key)

    studio.put.side_effect = wait_after_claim
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(_submit, api, author, draft, mp3[0])
        try:
            assert ready.wait(10)
            assert api.delete(attempt, headers=author).json()["status"] == "processing"
        finally:
            proceed.set()
        assert running.result(10).status_code == 200
    assert api.delete(attempt, headers=author).json()["status"] == "pending"
    assert len(studio.files) == 1 and studio.put.call_count == 1


def test_disconnected_body_preserves_draft_then_same_request_retries(studio, mp3, monkeypatch):  # noqa: F811
    api = studio.api
    author = login(api, AUTHOR)
    attempt, draft, values = _draft_attempt(api, author)

    def interrupted(_request):
        yield mp3[0][:4096]
        raise ClientDisconnect

    with monkeypatch.context() as context:
        context.setattr(uploads, "_chunks", interrupted)
        result = _submit(api, author, draft, mp3[0])
    assert result.status_code == 400 and result.json()["error"]["code"] == "upload_interrupted"
    assert not studio.put.called
    assert api.get(attempt, headers=author).json()["status"] == "draft"
    assert api.post(UPLOAD, json={**FORM, **values}, headers=author).json()["upload_id"] == draft
    assert _submit(api, author, draft, mp3[0]).status_code == 200
    assert _submit(api, author, draft, mp3[0]).status_code == 200
    assert studio.put.call_count == 1 and len(studio.files) == 1
