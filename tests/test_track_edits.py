"""Isolated approved tracks only. No test interacts with a production account or bot."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.test_api import URL
from tests.test_community_artwork import _sample
from tests.test_live_uploads import live, mp3  # noqa: F401
from tests.test_music import RELEASE, ROOT
from tests.test_retag_preview import _mpeg, _source, _transport
from tests.test_studio import studio  # noqa: F401


def _cover(api,author,n):
    r = api.put(URL+"/studio/images/cover",headers={**author,"Content-Type":"image/png"},
                content=_sample(n,n))
    assert r.status_code == 200
    return r.json()["id"]


def _action(revision,**fields):
    return {"request_id":str(uuid4()),"expected_revision":revision,**fields}


@pytest.mark.parametrize("legacy",[True,False])
def test_author_editor_full_cycle_is_private_and_never_resets_airings(
        studio,mp3,engine,monkeypatch,legacy):  # noqa: F811
    api,author,staff,row,ref,audio = _source(studio,mp3,engine)
    version = row.track_version_id
    _transport(monkeypatch,ref,audio)
    with engine.begin() as db:
        if legacy:
            db.execute(text("DELETE FROM zrd_extensions.upload_details"))
        db.execute(text("""
            INSERT INTO playback_sessions(playback_session_id,track_version_id,station_id,sequence)
            SELECT gen_random_uuid(),:v,'main',n FROM generate_series(2,270) n
        """),{"v":version})
        db.execute(text("""
            INSERT INTO zrd_extensions.listens(event_id,user_id,version_id)
            SELECT gen_random_uuid(),id,:v FROM users WHERE role='owner'
        """), {"v":version})
    release = api.post(ROOT+"/releases",headers=author,json=dict(RELEASE,track_version_id=version))
    assert release.status_code == 200,release.text
    favorite = ROOT+"/releases/"+release.json()["id"]+"/favorite"
    assert api.put(favorite,headers=staff,json={"favorite":True}).status_code == 200
    path = URL+"/studio/edits/"+version
    original = api.get(path,headers=author).json()
    assert original["revision"]==0 and not original["publication_available"]
    assert bool(original["details"]) is not legacy
    assert api.get(path).status_code == 401
    assert api.get(path,headers=staff).status_code == 404
    assert api.put(path,headers=staff,json=_action(0,title="Forbidden")).status_code == 404
    assert api.get(path+"/history",headers=staff).status_code == 404

    def snapshot():
        with engine.connect() as db:
            assert db.scalar(text("SELECT count(*) FROM playback_sessions WHERE track_version_id=:v"),
                             {"v":version})==270
            data = [db.execute(text("SELECT * FROM "+table+" ORDER BY 1")).all() for table in (
                "tracks","track_versions","live_uploads","feedback_versions","feedback_events",
                "feedback_comments","playback_sessions","release_favorites","zrd_extensions.upload_details",
                "zrd_extensions.listens")]
        assert studio.files == {ref:audio}
        card = api.get(ROOT+"/tracks/"+str(row.track_id),headers=staff)
        assert card.status_code==200 and card.json()["versions"][0]["likes"]==1
        return data,card.json(),api.get(ROOT+"/favorites",headers=staff).json()

    before = snapshot()
    first,second,other = _cover(api,author,161),_cover(api,author,188),_cover(api,staff,201)
    assert api.get(URL+"/studio/images/"+first,headers=staff).status_code == 404
    assert api.put(path,headers=author,json=_action(0,details={"cover":first})).status_code==422
    assert api.put(path,headers=author,json=_action(0,details={"cover":other,"rights_cover":True})).status_code==422

    def save(n,*,draft=True,**fields):
        body = _action(n,**fields)
        r = api.put(path,headers=author,json=body)
        assert r.status_code == 200,r.text
        latest = r.json()
        assert latest["status"]==("draft" if draft else "published") and latest["revision"]==n+1
        assert latest["has_draft"] is draft
        assert api.put(path,headers=author,json=body).json()==latest
        assert api.get(path,headers=author).json()==latest
        assert api.put(path,headers=author,json={**body,"artist":"Conflict"}).status_code==409
        assert api.put(path,headers=author,json=_action(n,title="Stale")).status_code==409
        assert snapshot()==before
        return latest

    added = save(0,details={"cover":first,"rights_cover":True})
    assert added["details"]=={**original["details"],"cover":first,"rights_cover":True}
    replaced = save(1,details={"cover":second,"rights_cover":True})
    shown = api.post(path+"/preview",headers=author,json={"expected_revision":2,
                     "details":{"cover":first,"rights_cover":True}})
    assert shown.status_code==200,shown.text
    assert shown.json()["cover"]["sha256"] and shown.json()["mpeg_sha256"]==sha256(_mpeg(audio)).hexdigest()
    # Cancelling an unsaved preview must not persist it.
    assert api.get(path,headers=author).json()==replaced and snapshot()==before
    standard = save(2,details={"cover":"standard"})
    assert standard["details"]["cover"]=="standard" and "rights_cover" not in standard["details"]
    title = save(3,title="Updated recording")
    assert title["details"]==standard["details"]
    full = save(4,artist="Band",details={
        "tags":["night"], "genres":["Ambient","Rock"], "styles":["Atmosphere"],"version_label":"Sunset remix",
        "credits":{"composers":[{"name":"Composer"}],"performers":[{"name":"Keys"}]},
        "description":"Description","bpm":120.5,"bpm_state":"known","key":"5A","key_mode":"camelot",
        "released":True,"release_date":"2026-02-01","city":"Town","links":["https://music.yandex.ru/"]})
    assert full["genre"]=="Ambient" and full["style"]=="Atmosphere"
    report = api.post(path+"/preview",headers=author,json={"expected_revision":5})
    assert report.status_code==200,report.text
    assert "Sunset remix" in report.text and "Composer" in report.text
    assert report.json()["cover"]["sha256"] and report.json()["mpeg_unchanged"]
    cleared = save(5,details={"description":"","tags":[],"bpm":None,"bpm_state":"unknown"})
    assert not cleared["details"]["description"] and cleared["details"]["city"]=="Town"
    restored = save(6,restore_revision=1)
    assert restored["details"]==added["details"] and restored["title"]==added["title"]
    assert len(api.get(path+"/history",headers=author).json()["items"])==7
    reset = save(7,restore_revision=0,draft=False)
    assert reset["details"]==original["details"]
    assert snapshot()==before
    assert api.post(path+"/preview",headers=author,json={"expected_revision":1}).status_code==409
    assert api.post(path+"/preview",headers=staff,json={"expected_revision":7}).status_code==404


def test_private_edits_serialize_and_media_failure_does_not_replace_source(
        studio,mp3,engine,monkeypatch):  # noqa: F811
    api,author,_,row,ref,audio = _source(studio,mp3,engine)
    path = URL+"/studio/edits/"+row.track_version_id
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda name:api.put(path,headers=author,json=_action(0,title=name)).status_code,
                                ("First writer","Second writer")))
    assert sorted(results)==[200,409]
    _transport(monkeypatch,ref,b"X"+audio[1:])
    assert api.post(path+"/preview",headers=author,json={"expected_revision":1}).status_code==503
    assert api.get(path,headers=author).json()["revision"]==1
    assert studio.files=={ref:audio}
    for bad in [{"key":"22X","key_mode":"camelot"},{"bpm":0},{"rights_cover":True},
                {"links":["http://localhost/"]},{"genres":["Pop","pop"]},{"previous_track":str(row.track_id)}]:
        assert api.put(path,headers=author,json=_action(1,details=bad)).status_code==422
