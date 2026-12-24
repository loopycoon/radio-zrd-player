import base64
from contextlib import contextmanager
from hashlib import sha256
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text

from services.api import preview, retag
from services.api.feedback import register_airing
from services.worker.audio import _syncsafe
from tests.test_api import URL, login
from tests.test_community_artwork import _sample
from tests.test_live_uploads import AUTHOR, _draft, _review, _submit, live, mp3  # noqa: F401
from tests.test_studio import meta, studio  # noqa: F401


def _source(lab, mp3_files, engine):
    api = lab.api
    author, staff = login(api, AUTHOR), login(api)
    draft = _draft(api, author, details=meta())
    assert _submit(api, author, draft, mp3_files[0]).status_code == 200
    assert _review(api, staff, draft).status_code == 200
    with engine.begin() as db:
        row = db.execute(text("""
            SELECT owner_id,track_id,track_version_id FROM live_uploads WHERE upload_id=:id
        """), {"id":draft}).one()
        airing = uuid4()
        register_airing(db, "main", 1, airing, row.track_version_id, row.owner_id)
    action = api.post(URL + "/feedback", headers=staff, json={
        "request_id":str(uuid4()),"station_id":"main","sequence":1,"playback_session_id":str(airing),
        "track_version_id":row.track_version_id,"selection":"history","value":1,
        "comment":"The recording is clearly balanced.",
    })
    assert action.status_code == 200
    ref, audio = next(iter(lab.files.items()))
    return api, author, staff, row, ref, audio


def _transport(monkeypatch, ref, audio, *, after=None):
    observed = []
    real = preview.PreviewSource

    def handle(request):
        assert request.url.host == "api.telegram.org"
        operation = request.url.path.split("/")[-1] if request.method == "POST" else "download"
        observed.append(operation)
        if operation == "getFile":
            return httpx.Response(200, json={"ok":True,"result":{
                "file_path":"documents/fixture.mp3","file_size":ref.size,"file_unique_id":ref.file_unique_id,
            }})
        assert operation == "download"
        if after is not None:
            after()
        return httpx.Response(200, content=audio)

    monkeypatch.setattr(preview, "PreviewSource", lambda token, channel: real(
        token, channel, transport=httpx.MockTransport(handle), sleep=lambda _: None))
    return observed


def _mpeg(payload):
    return payload[10+_syncsafe(payload[6:10]):]


def test_retag_describes_verified_id3_without_audio_or_replacing_voted_version(studio, mp3, engine, monkeypatch):  # noqa: F811
    api, author, staff, row, ref, original = _source(studio, mp3, engine)
    calls = _transport(monkeypatch, ref, original)
    path = URL + "/studio/retag/" + row.track_version_id
    catalogue = URL + "/music/tracks/" + str(row.track_id)
    before = api.get(catalogue, headers=author).json()
    assert before["versions"][0]["likes"] == 1
    assert api.get(path).status_code == 401
    assert api.get(path, headers=staff).status_code == 404
    prefs = api.get(path, headers=author).json()
    assert prefs["mode"] == "preview_only" and prefs["storage_replace_available"] is False
    assert prefs["sha256"] == ref.sha256

    cover = api.put(URL + "/studio/images/cover", headers={**author,"Content-Type":"image/png"},
                    content=_sample(120,120)).json()["id"]
    assert api.post(path + "/preview", headers=author, json={
        "expected_sha256":ref.sha256,"cover":cover,
    }).status_code == 422
    assert api.post(path + "/preview", headers=author, json={"expected_sha256":"a"*64}).status_code == 409
    assert not calls
    output = []
    real = retag.prepare_track

    @contextmanager
    def checked(*args, **kwargs):
        with real(*args, **kwargs) as result:
            output.append(result.path.read_bytes())
            yield result

    monkeypatch.setattr(retag, "prepare_track", checked)
    response = api.post(path + "/preview", headers=author, json={
        "expected_sha256":ref.sha256,"title":"Новое название","description":"Новые сведения",
        "cover":cover,"rights_cover":True,
    })
    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]
    assert response.headers["Content-Type"].startswith("application/json")
    result = response.json()
    assert set(result) == {"mode","storage_replace_available","mpeg_unchanged","source_sha256",
                           "prepared_sha256","mpeg_sha256","size_bytes","duration_seconds","fields","cover"}
    assert result["storage_replace_available"] is False and result["mpeg_unchanged"]
    assert result["source_sha256"] == sha256(original).hexdigest()
    assert result["prepared_sha256"] == sha256(output[0]).hexdigest() != result["source_sha256"]
    assert _mpeg(output[0]) == _mpeg(original)
    assert result["mpeg_sha256"] == sha256(_mpeg(original)).hexdigest()
    decoded = {field["label"]:field["value"] for field in result["fields"]}
    assert decoded["TIT2"] == "Новое название" and decoded["DESCRIPTION"] == "Новые сведения"
    assert decoded["RADIO_ZRD_VERSION_ID"] == row.track_version_id
    jpeg = base64.b64decode(result["cover"]["base64"])
    assert jpeg.startswith(b"\xff\xd8") and jpeg in output[0]
    assert result["cover"]["sha256"] == sha256(jpeg).hexdigest()
    assert [*studio.files] == [ref] and studio.put.call_count == 1
    assert calls == ["getFile","download"]
    assert ref.file_id not in response.text and api.synthetic_secret not in response.text
    assert api.get(catalogue, headers=author).json() == before


@pytest.mark.parametrize("change,status", [("title",409), ("rights",404), ("integrity",503)])
def test_retag_rechecks_source_and_permission_after_read(change, status, studio, mp3, engine, monkeypatch):  # noqa: F811
    api, author, _, row, ref, original = _source(studio, mp3, engine)

    def conflict():
        with engine.begin() as db:
            if change == "title":
                db.execute(text("UPDATE track_versions SET title='Changed fixture' WHERE track_version_id=:id"),
                           {"id":row.track_version_id})
            elif change == "rights":
                db.execute(text("""
                    UPDATE track_versions SET withdrawn_at=clock_timestamp() WHERE track_version_id=:id
                """),
                           {"id":row.track_version_id})

    changed = bytes([original[0] ^ 1]) + original[1:] if change == "integrity" else original
    _transport(monkeypatch, ref, changed, after=conflict)
    response = api.post(URL + "/studio/retag/" + row.track_version_id + "/preview",
                        headers=author, json={"expected_sha256":ref.sha256,"title":"Preview title"})
    assert response.status_code == status and "fields" not in response.json()
    assert studio.put.call_count == 1
