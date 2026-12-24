"""Version-origin declarations, immutable legacy launch boundary and independent AI queue."""
from unittest.mock import Mock
from uuid import uuid4

import httpx
from sqlalchemy import text

from services.api import ai_labels
from services.radio import live as radio
from tests.test_api import URL, login
from tests.test_live_rotation import _flag
from tests.test_live_uploads import (  # noqa: F401
    AUTHOR, BOT, CHANNEL, FORM, REVIEW, UPLOAD, _draft, _review, _submit, icecast, live, mp3
)
from tests.test_studio import meta, studio  # noqa: F401


AI = URL+"/radio/ai"
MOD = URL+"/moderation/ai"


def test_mixed_slots_prevent_ai_transfer_before_storage(studio, engine, mp3, monkeypatch):  # noqa: F811
    import pytest
    from fastapi import HTTPException
    from services.api import publication_read

    author = login(studio.api, AUTHOR)
    ticket = _draft(studio.api,author,details=meta(),used_ai=True)
    peer = Mock(return_value=False)
    monkeypatch.setattr(publication_read,"slot_contracts",peer)
    with engine.begin() as db:
        with pytest.raises(HTTPException) as exc:
            ai_labels.before_audio(db,ticket,require_pair=True)
        assert (exc.value.status_code,exc.value.detail)==(503,"ai_rollout")
        peer.assert_called_once_with(require_ai=True)
        assert not studio.put.called
        peer.return_value=True
        ai_labels.before_audio(db,ticket,require_pair=True)


def test_origin_required_and_immutable_before_audio(studio, engine, mp3):  # noqa: F811
    api = studio.api
    author = login(api, AUTHOR)
    payload = dict(FORM,request_id=str(uuid4()),details=meta())
    del payload["used_ai"]
    for patch in ({}, *({"used_ai":v} for v in [None,0,1,"true","false",{},[]]),
                  {"used_ai":False,"ai_tools":"text"},{"used_ai":True,"ai_tools":"\x00"}):
        assert api.post(UPLOAD,headers=author,json={**payload,**patch}).status_code==422
    ticket = _draft(api,author,**payload,used_ai=True,ai_tools="Synth")
    assert api.post(UPLOAD,headers=author,json={**payload,"used_ai":False}).status_code==409
    with engine.begin() as db:
        db.execute(text("DELETE FROM zrd_extensions.track_ai"))
    assert _submit(api,author,ticket,mp3[0]).status_code==409
    assert not studio.put.called


def test_split_fallback_rotation_personal_and_legacy_worker(studio, engine, mp3, monkeypatch):  # noqa: F811
    api = studio.api
    owner, author = login(api), login(api,AUTHOR)
    assert api.get(AI).status_code == 401
    assert api.get(AI,headers=author).json()["eligible"]==0
    monkeypatch.setattr(radio,"redis",Mock(return_value=False))
    versions = []
    tickets = []
    for index in (0,1):
        key = _draft(api,author,details=meta(),used_ai=bool(index),ai_tools="Tool" if index else None)
        tickets.append(key)
        versions.append(_submit(api,author,key,mp3[index]).json()["track_version_id"])
        assert _review(api,owner,key).status_code==200
    regular, ai = versions
    assert api.get(MOD,headers=owner).json()["population"]=={"ai":1,"ordinary":1,"unknown":0}
    assert api.get(AI,headers=author).json()["eligible"]==1
    review = api.get(REVIEW,headers=owner).json()["items"]
    assert {row["track_version_id"]:row["used_ai"] for row in review} == {regular:False,ai:True}
    assert {row["broadcast_allowed"] for row in review}=={True}
    for weighted in [False,True]:
        if weighted:
            assert _flag(api,owner).status_code==200
        with engine.connect() as db:
            for station, version in (("main",regular),("rock",regular),("ai",ai)):
                chosen,_ = radio.select_track(db,BOT,CHANNEL,station=station)
                assert chosen.version == version
                assert bool(chosen.decision)==weighted
            assert db.scalars(text("SELECT track_version_id FROM track_versions WHERE broadcast_allowed")).all()==[regular]
        for is_ai,version in ((True,ai),(False,regular)):
            results = api.post(URL+"/radio/selection",headers=author,
                               json={"filters": {"ai":True} if is_ai else {}})
            assert results.status_code==200,results.text
            assert [(r["id"],r["used_ai"]) for r in results.json()["items"]]==[(version,is_ai)]
    for route,station in ((tickets[0],"main"),(tickets[1],"ai")):
        url = REVIEW+f"/{route}/broadcast"
        assert api.put(url,headers=owner,json={"enabled":False}).status_code==200
        with engine.connect() as db:
            assert radio.select_track(db,BOT,CHANNEL,station=station)[0] is None
        assert api.put(url,headers=owner,json={"enabled":True}).status_code==200
    with engine.connect() as db:
        assert not db.scalar(text("SELECT broadcast_allowed FROM track_versions WHERE track_version_id=:v"),{"v":ai})


def test_legacy_owner_correction_approval_drain_and_audit(studio, engine, mp3, monkeypatch):  # noqa: F811
    api = studio.api
    owner, author = login(api),login(api,AUTHOR)
    monkeypatch.setattr(radio,"redis",Mock(return_value=False))
    first = _draft(api,author,details=meta())
    receipt = _submit(api,author,first,mp3[0]).json()
    version = receipt["track_version_id"]
    assert _review(api,owner,first).status_code==200
    path = URL+"/music/versions/"+version+"/ai"
    card = URL+"/music/tracks/"+receipt["track_id"]
    with engine.begin() as db:
        db.execute(text("DELETE FROM zrd_extensions.track_ai"))
    assert api.get(card,headers=author).json()["versions"][0]["used_ai"] is None
    assert api.put(path,headers=owner,json={"used_ai":True,"ai_origin":"full","ai_parts":["music"]}).status_code==404
    changed = api.put(path,headers=author,json={"used_ai":True,"ai_origin":"full","ai_parts":["music"]}).json()
    assert changed==api.put(path,headers=author,json={"used_ai":True,"ai_origin":"full","ai_parts":["music"]}).json()
    assert api.get(card,headers=author).json()["versions"][0]["ai_pending"]
    assert api.get(MOD,headers=author).status_code==403
    assert api.get(MOD,headers=owner).json()["items"][0]["previous"] is None
    decision = MOD+"/"+changed["id"]
    approve = {"decision":"approved"}
    assert api.post(decision,headers=owner,json=approve).status_code==409
    second = _draft(api,author,details=meta())
    assert _submit(api,author,second,mp3[1]).status_code==200
    assert _review(api,owner,second).status_code==200
    assert api.post(decision,headers=owner,json=approve).json()=={"status":"draining"}
    assert api.post(decision,headers=owner,json=approve).status_code==409
    assert api.put(REVIEW+f"/{first}/broadcast",headers=owner,json={"enabled":True}).status_code==409
    with engine.begin() as db:
        assert radio.select_track(db,BOT,CHANNEL,station="ai")[0] is None
        assert radio.select_track(db,BOT,CHANNEL)[0].version!=version
        db.execute(text("UPDATE zrd_extensions.ai_reviews SET available_at=now()-interval '1 second'"))
    assert api.post(decision,headers=owner,json=approve).json()=={"status":"approved"}
    assert api.get(card,headers=author).json()["versions"][0]["used_ai"] is True
    assert studio.put.call_count==2
    with engine.connect() as db:
        assert radio.select_track(db,BOT,CHANNEL,station="ai")[0].version==version
        assert db.scalar(text("SELECT count(*) FROM audit_log WHERE action LIKE 'music.ai_%'"))==3


def test_ai_live_cannot_fall_back_to_main(studio, engine, mp3, icecast):  # noqa: F811
    api = studio.api
    path = AI+"/stream"
    assert api.get(path).status_code==401
    owner, author = login(api),login(api,AUTHOR)
    assert api.get(path).status_code==403
    assert api.put(URL+"/community/listener",headers=author,json={"display_name":"Слушатель"}).is_success
    assert api.get(path).status_code==503
    icecast.assert_not_called()
    ticket = _draft(api,author,used_ai=True,details=meta())
    version = _submit(api,author,ticket,mp3[1]).json()["track_version_id"]
    assert _review(api,owner,ticket).status_code==200
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.publication_readers VALUES('ai','one',2,clock_timestamp())
        """))
        assert ai_labels.station_ready(db)
        db.execute(text("""
            INSERT INTO playback_sessions(playback_session_id,track_version_id,station_id,sequence,ends_at)
            VALUES(gen_random_uuid(),:version,'ai',1,clock_timestamp()+interval '45 seconds')
        """), {"version":version})
    current = api.get(AI,headers=author).json()
    assert current["ready"] and current["active"] and current["used_ai"] and current["airings"]==1
    assert current["details"]["used_ai"] and current["details"]["duration_seconds"]>0
    assert not api.get(URL+"/radio/first",headers=author).json()["active"]
    async def data():
        yield mp3[1]
    icecast.return_value = httpx.Response(200,headers={"content-type":"audio/mpeg"},content=data())
    response = api.get(path)
    assert response.status_code==200 and response.content==mp3[1]
    assert str(icecast.call_args.args[0].url)=="http://icecast-ai:8000/main.mp3"
    assert api.post(URL+"/auth/logout",headers=author).status_code==200
    assert api.get(path).status_code==401
