"""Old uploads without studio rows, approved documents, both slots and a separate listener."""
from dataclasses import asdict
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import text

from services.api import publication_read as reader, selection
from services.api.main import create_app
from services.bot.storage import MediaRef
from services.radio import live as scheduler
from tests.fixtures import MemberFixture
from tests.test_api import ORIGIN, URL, login
from tests.test_live_uploads import live, mp3  # noqa: F401
from tests.test_publication import Studio
from tests.test_studio import studio  # noqa: F401
from tests.test_track_edits import _cover


def test_saved_old_draft_stays_private_until_reader_is_fresh(studio,engine,mp3,monkeypatch):  # noqa: F811
    """Check the real DB gate across an update without touching the draft or the source audio."""
    from services.api import publication
    from tests.test_track_edits import _action

    run = Studio(studio,mp3,engine,monkeypatch,legacy=True)
    monkeypatch.setattr(publication,"ready",reader.ready)
    monkeypatch.setattr(reader,"slot_contracts",lambda:True)
    cover = _cover(run.api,run.author,193)
    before = run.snapshot()
    run.draft(0,details={"cover":cover,"rights_cover":True})
    for age,expected in ((18,False),(0,True),(21,False)):
        with engine.begin() as db:
            _pulse(db,age)
        draft=run.edition()
        assert draft["publication_available"] is expected
        assert draft["revision"]==1 and draft["has_draft"] and draft["status"]=="draft"
        if not expected:
            assert draft["reason"]=="scheduler_not_upgraded"
            assert run.api.post(run.path+"/publish",headers=run.author,json=_action(1)).status_code==503
        assert run.head() is None and run.snapshot()==before
        assert "sendDocument" not in run.channel.calls
    with engine.begin() as db:
        _pulse(db)
    request = run.submit(1)
    assert not run.head()
    with engine.begin() as db:
        _pulse(db)
    run.approve(request)
    run.published(1)
    assert run.head().document["details"]["cover"]==cover
    assert run.snapshot()==before
    assert run.channel.calls.count("sendDocument")==1


def _pulse(db, age=0):
    db.execute(text("""
        INSERT INTO zrd_extensions.publication_readers(station_id,generation,contract,ready_at)
        VALUES('main','test',1,clock_timestamp()-:age * interval '1 second')
        ON CONFLICT(station_id) DO UPDATE SET ready_at=excluded.ready_at
    """),{"age":age})


def test_reader_proof_requires_two_compatible_slots_and_live_scheduler(studio, engine, monkeypatch):  # noqa: F811
    api=studio.api
    path="/_maintenance/publication-reader"
    assert api.get(path).status_code==404
    assert api.get(path,headers={"host":"api-a:8000","x-forwarded-for":"127.0.0.1"}).status_code==404
    instance=api.get(path,headers={"host":"api-a:8000"}).json()
    assert instance=={"contract":1,"instance":reader.INSTANCE,"ai":True}
    transport=httpx.Client
    peer={"instance":"0"*32,"contract":1}

    def reply(request):
        assert request.url.host in ("api-a","api-b") and request.url.path==path
        return httpx.Response(200,json=instance if request.url.host=="api-a" else peer)

    monkeypatch.setattr(reader.httpx,"Client",lambda **kw:transport(transport=httpx.MockTransport(reply),**kw))
    with engine.begin() as db:
        assert not reader.ready(db)
        _pulse(db,16)
        assert not reader.ready(db)
        _pulse(db,-5)
        assert not reader.ready(db)
        _pulse(db)
        assert reader.ready(db)
        from fastapi import HTTPException
        from services.api.ai_labels import require_compatible_slots
        with pytest.raises(HTTPException) as err:
            require_compatible_slots()
        assert err.value.detail=="ai_rollout"
        peer.update(ai=True)
        require_compatible_slots()
        peer.update(contract=2)
        assert not reader.ready(db)
        peer.update(instance=reader.INSTANCE,contract=1)
        assert not reader.ready(db)
        peer.update(instance="0"*32)
    with engine.begin() as a, engine.begin() as b:
        a.execute(text("SELECT pg_advisory_xact_lock(hashtext('zrd.publication.readers'))"))
        assert not reader.ready(b)
    with engine.begin() as db:
        with pytest.raises(ValueError):
            reader.effective(db, "UPDATE track_versions SET title='no' WHERE false")


def test_old_recording_same_visible_cover_file_and_identity_everywhere(
        studio, mp3, engine, monkeypatch):  # noqa: F811
    run = Studio(studio, mp3, engine, monkeypatch,legacy=True)
    monkeypatch.setattr(scheduler,"redis",lambda *args:False)
    track, version, artist = str(run.row.track_id), run.row.track_version_id, str(run.row.owner_id)
    first, second = [_cover(run.api,run.author,n) for n in (156,180)]
    with engine.begin() as db:
        # The synthetic uploader now supplies an explicit answer. A historical upload predates ai25.
        db.execute(text("DELETE FROM zrd_extensions.track_ai WHERE track_version_id=:v"), {"v": version})
        db.execute(text("UPDATE track_versions SET preview_allowed=true"))
        db.execute(text("UPDATE playback_sessions SET ends_at=clock_timestamp()+interval '5 minutes' WHERE sequence=270"))
    before=run.snapshot()
    # A separate instance with its own signed listener, neither the creator nor a staff member.
    app=create_app(engine,run.api.synthetic_secret,ORIGIN,membership_client=MemberFixture())
    app.state.studio_artwork.pool=run.api.app.state.studio_artwork.pool
    with TestClient(app,base_url="https://testserver") as other:
        other.synthetic_secret=run.api.synthetic_secret
        guest=login(other,847599)
        assert other.put(URL+"/community/listener",headers=guest,json={"display_name":"Слушатель"}).is_success
        def read(path):
            r=other.get(URL+path,headers=guest)
            assert r.status_code==200,r.text
            assert "telegram_file_id" not in r.text and "file_unique_id" not in r.text
            return r.json()
        def visible(key):
            return other.get(URL+"/studio/images/"+key,headers=guest).status_code==200

        clock=read("/music/edition")
        assert read("/me")["role"]=="user"
        assert not visible(first) and not visible(second)
        assert read("/radio/first")["details"]["cover"] is None
        library = URL + "/music/library"
        assert other.put(library+"/favorites/"+track,headers=guest,json={"favorite":True}).is_success
        playlist = other.post(library+"/playlists",headers=guest,json={"name":"Для эфира","tracks":[track]})
        assert playlist.is_success, playlist.text
        selectors = [{"source":"favorites"},{"source":"playlist","playlist_id":playlist.json()["id"]}]
        message = other.post(URL+"/moments/"+version+"/items",headers=guest,json={
            "request_id":str(uuid4()),"track_id":track,"position_ms":100,"body":"Точное вступление",
            "playback_id":read("/radio/first")["playback_session_id"]})
        assert message.is_success, message.text
        marker = read("/moments/"+version+"/markers")
        assert marker["items"][0]["first"]==message.json()["id"]
        last=None
        for rev, cover in enumerate([first,second,"standard"],1):
            title=f"Старая запись {rev}"
            run.draft(rev-1,artist="Артист",title=title,genre="Ambient",details={
                "cover":cover, "rights_cover":True,"bpm":117,"bpm_state":"known"})
            assert run.edition()["details"]["cover"]==cover
            request = run.submit(rev)
            assert read("/music/edition")==clock
            assert read("/radio/first")["details"]["cover"]==last
            if cover!="standard":
                assert not visible(cover)
            run.approve(request)
            assert read("/music/edition")!=clock
            clock=read("/music/edition")
            if last:
                assert not visible(last)
            assert visible(cover)
            last=cover
            demo,=read("/music/artists/"+artist+"?category=demos")["demos"]
            detail,=read("/music/tracks/"+track)["versions"]
            for item in (demo,detail):
                assert item["title"]==title and item["details"]["cover"]==cover
                assert item["artist"]=="Артист" and item["bpm"]==117
                assert item["plays"]==270 and item["likes"]==1
                assert item["track_id"]==track and item["track_version_id"]==version
            air=read("/radio/first")
            assert air["details"]["cover"]==cover and air["details"]["genre"]=="Ambient"
            assert air["title"]==title and air["track_version_id"]==version and air["sequence"]==270
            assert run.api.get(URL+"/radio/preferences",headers=run.staff).json()["history"][0]["cover"]==cover
            response=other.post(URL+"/radio/selection/cards",headers=guest,json={"versions":[version]})
            assert response.json()["items"][0]["cover"]==cover
            assert read("/moments/"+version+"/markers")==marker
            for selector in selectors:
                saved, = other.post(library+"/tracks",headers=guest,json=selector).json()["items"]
                assert saved["track_version_id"]==version and saved["track_id"]==track
                assert saved["cover"]==cover and saved["title"]==title
                assert saved["used_ai"] is None
            head=run.head()
            ref=MediaRef(**head.receipt)
            _,data=run.channel.files[ref.file_id]
            assert ref.bot_id==run.ref.bot_id and ref.chat_id==run.ref.chat_id
            studio.files[ref]=data
            with engine.connect() as db:
                song,_=scheduler.select_track(db,ref.bot_id,ref.chat_id,genre="Ambient")
                assert song is not None
                assert song.version==version and asdict(song.ref)==head.receipt
                assert selection.receipt(db,other.synthetic_secret,version)==ref
            received=other.get(URL+"/music/audio/"+version,headers=guest)
            assert received.status_code==200 and received.content==data
            assert run.snapshot()==before

        with engine.begin() as db:
            db.execute(text("UPDATE tracks SET visible=false"))
        assert other.get(URL+"/music/tracks/"+track,headers=guest).status_code==404
        assert other.get(URL+"/music/audio/"+version,headers=guest).status_code==404
        assert not visible(first) and not visible(second)
