"""Exercise separate account sessions, catalogue visibility and real PostgreSQL timing."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import text

from services.api import moments
from services.worker.synthetic import write_mp3
from tests.test_api import URL, login
from tests.test_charts import recording
from tests.test_community import LISTENER, GUEST, api, artist  # noqa: F401
from tests.test_preview import client, source, VERSION  # noqa: F401

BASE = URL + "/moments/"
FIRST = BASE + "take-1/items"
MARKERS = BASE + "take-1/markers"


def setup_record(transport,engine):
    author,uid = artist(transport,engine)
    listener = login(transport,LISTENER)
    playback = str(uuid4())
    with engine.begin() as db:
        track = recording(db,uid,"take-1","Космос")
        recording(db,uid,"take-2","Космос",track=track,number=2)
        db.execute(text("""
            INSERT INTO live_uploads(request_id,owner_id,artist,title,genre,style,rights_music,rights_radio,
                reviewed_at,reviewer_id,status,duration_seconds,track_id,track_version_id)
            VALUES(gen_random_uuid(),:uid,'Северный дуэт','Космос','Рок','Инди',true,true,now(),
                   :uid,'approved',165.7,:track,'take-1')
        """),{"uid":uid,"track":track})
        db.execute(text("""
            INSERT INTO playback_sessions(playback_session_id,track_version_id,station_id,sequence)
            VALUES(:id,'take-1','first',1),(gen_random_uuid(),'take-2','first',2)
        """),{"id":playback})
    return author,listener,{"track_id":str(track),"playback_id":playback,"position_ms":83000,
                            "request_id":str(uuid4()),"body":"Какая партия баса!"}


def test_anchored_message_replay_after_track_change_and_markers(api,engine):  # noqa: F811
    author,user,event = setup_record(api,engine)
    assert api.get(MARKERS).status_code==401
    assert api.post(FIRST,headers=user,json={**event,"position_ms":165700}).status_code==422
    assert api.post(FIRST,headers=user,json={**event,"position_ms":False}).status_code==422
    assert api.post(BASE+"take-2/items",headers=user,json=event).status_code==409
    assert api.post(FIRST,headers=user,json={**event,"track_id":str(uuid4())}).status_code==409
    result = api.post(FIRST,headers=user,json=event)
    assert result.status_code==200,result.text
    assert api.post(FIRST,headers=user,json=event).json()==result.json()
    assert api.post(BASE+"take-2/items",headers=user,json=event).status_code==409
    assert api.post(FIRST,headers=user,json={**event,"body":"Другое"}).status_code==409
    key = result.json()["id"]
    mark = api.get(MARKERS,headers=user).json()
    hit, = mark["items"]
    assert hit["first"]==key and hit["ms"]==83000 and hit["total"]==1 and not hit["emoji"]
    assert not hit["photo_url"] and not hit["avatar"] and "author" not in hit
    assert api.get(MARKERS+"?revision=1",headers=user).json()=={"revision":1}
    assert api.get(BASE+"take-2/markers",headers=user).json()["items"]==[]
    path = FIRST+"/"+key
    assert api.patch(path,headers=author,json={"body":"Подмена"}).status_code==403
    assert api.delete(path,headers=author).status_code==403
    assert api.patch(path,headers=user,json={"body":"Отличный бас"}).status_code==200
    row, = api.get(FIRST,headers=author).json()["items"]
    assert row["position_ms"]==83000 and row["edited_at"] and row["name"]=="Слушатель"
    assert not row["mine"] and not row["artist"] and row["body"]=="Отличный бас"
    assert "author" not in row and "telegram_id" not in row
    assert "moment" in [n["kind"] for n in api.get(URL+"/notifications",headers=author).json()["items"]]
    reply = api.post(FIRST,headers=author,json={**event,"position_ms":105000,
        "request_id":str(uuid4()),"parent_id":key,"body":"Спасибо!"})
    assert reply.status_code==200,reply.text
    child, = api.get(FIRST+"?parent="+key,headers=user).json()["items"]
    assert child["artist"] and child["position_ms"]==83000 and child["parent_id"]==key
    assert "moment_reply" in [n["kind"] for n in api.get(URL+"/notifications",headers=user).json()["items"]]
    with engine.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM feedback_events"))==0
        db.execute(text("UPDATE tracks SET visible=false"))
    assert api.get(FIRST,headers=user).status_code==404
    assert api.post(FIRST,headers=user,json=event).status_code==404
    assert not api.get(URL+"/notifications",headers=user).json()["items"]


def test_timed_reactions_privacy_settings_and_review(api,engine):  # noqa: F811
    author,user,event = setup_record(api,engine)
    staff = login(api)
    other = login(api,GUEST)
    prefs = BASE+"preferences"
    assert api.get(prefs,headers=user).json()=={"enabled":False}
    assert api.put(prefs,headers=user,json={"enabled":"true"}).status_code==422
    assert api.put(prefs,headers=user,json={"enabled":True}).json()=={"enabled":True}
    assert api.get(prefs,headers=login(api,LISTENER)).json()["enabled"]
    assert not api.get(prefs,headers=other).json()["enabled"]
    event.pop("body")
    event.update(emoji="🔥",position_ms=134000)
    assert api.post(FIRST,headers=user,json={**event,"emoji":"abc"}).status_code==422
    assert api.post(FIRST,headers=user,json={**event,"position_ms":None}).status_code==422
    key = api.post(FIRST,headers=user,json=event).json()["id"]
    assert api.post(FIRST,headers=user,json={**event,"request_id":str(uuid4())}).status_code==409
    assert api.post(FIRST,headers=other,json={**event,"request_id":str(uuid4())}).status_code==200
    group, = api.get(MARKERS,headers=user).json()["items"]
    assert group["ms"]==134000 and group["total"]==2 and group["emoji"]=="🔥"
    path = FIRST+"/"+key+"/reaction"
    assert api.put(path,headers=user,json={"emoji":"❤️"}).status_code==403
    for _ in range(2):
        assert api.put(path,headers=author,json={"emoji":"❤️"}).status_code==200
    row = api.get(FIRST+"?sort=popular",headers=author).json()["items"][0]
    assert row["id"]==key and row["reactions"]==[{"emoji":"❤️","mine":True,"total":1}]
    assert api.put(path,headers=author,json={"emoji":None}).status_code==200
    report = api.post(URL+"/reports",headers=other,json={"kind":"comment","target":key,
        "category":"spam","reason":"Проверка жалобы"})
    assert report.status_code==200,report.text
    case = report.json()["id"]
    assert api.get(URL+"/reports/"+case,headers=staff).json()["moment"]["body"]=="🔥"
    action = URL+"/moment-reports/"+case
    assert api.post(action,headers=author,json={"hidden":True,"reason":"Тест"}).status_code==404
    assert api.post(action,headers=other,json={"hidden":True,"reason":"Тест"}).status_code==403
    assert api.post(action,headers=staff,json={"hidden":True,"reason":""}).status_code==422
    for hide in (True,False):
        assert api.post(action,headers=staff,json={"hidden":hide,"reason":"Проверка"}).status_code==200
        assert len(api.get(FIRST,headers=other).json()["items"])==(1 if hide else 2)
    assert api.delete(FIRST+"/"+key,headers=user).status_code==200
    assert api.post(action,headers=staff,json={"hidden":False,"reason":"Тест"}).status_code==404
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.moment_reviews"))==2
        assert db.scalar(text("SELECT count(*) FROM feedback_events"))==0


def test_real_peaks_never_generated_for_invalid_data(api,engine,tmp_path):  # noqa: F811
    author,_,_ = setup_record(api,engine)
    data = tmp_path/"audio.mp3"
    write_mp3(data,seconds=3)
    peaks = moments.amplitudes(data)
    assert len(peaks)==1024 and max(peaks)>0
    assert moments.amplitudes(data.read_bytes())==peaks
    assert not moments.amplitudes(b"invalid")
    with engine.begin() as db:
        moments.remember(db,"take-1",peaks)
    route = URL+"/music/versions/take-1/peaks"
    assert api.get(route).status_code==401
    assert api.get(route,headers=author).json()=={"peaks":list(peaks)}


@pytest.mark.usefixtures("api")
@pytest.mark.parametrize("revoke,code",[
    ("UPDATE track_versions SET withdrawn_at=now()",404),
    ("UPDATE track_versions SET preview_allowed=false",404),
    ("UPDATE sessions SET membership_verified=false",401),
    ("DELETE FROM sessions",401),
    (None,200),
])
def test_old_peaks_require_access_after_download(revoke,code,client,source,engine,tmp_path,monkeypatch):  # noqa: F811
    monkeypatch.delenv("TELEGRAM_BOT_USERNAME",raising=False)
    music = tmp_path/"old.mp3"
    write_mp3(music,seconds=2)
    source.content = music.read_bytes()
    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET sha256=:sha,size_bytes=:n"),
                   {"sha":sha256(source.content).hexdigest(),"n":len(source.content)})
    url = URL+"/music/versions/"+VERSION+"/peaks"
    headers = login(client)

    def revoke_access():
        if revoke:
            with engine.begin() as db:
                db.execute(text(revoke))

    source.before_delivery = revoke_access
    assert client.get(url).status_code==401
    result = client.get(url,headers=headers)
    assert result.status_code==code,result.text[:100]
    assert source.calls==["POST","GET"]
    if revoke:
        with engine.connect() as db:
            assert db.scalar(text("SELECT count(*) FROM zrd_extensions.moment_streams"))==0
    else:
        assert len(result.json()["peaks"])==1024
        assert client.get(url,headers=headers).json()==result.json()
        with engine.begin() as db:
            db.execute(text("UPDATE track_versions SET preview_allowed=false"))
        assert client.get(url,headers=headers).status_code==404
        assert source.calls==["POST","GET"]


def test_optional_schema_absent(api,engine):  # noqa: F811
    author,user,_ = setup_record(api,engine)
    with engine.begin() as db:
        db.execute(text("ALTER TABLE zrd_extensions.moments RENAME TO absent_moments"))
        moments.remember(db,"take-1",b"abc")
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.moment_streams"))==0
    assert api.get(FIRST,headers=user).status_code==503
    assert api.get(URL+"/notifications",headers=author).status_code==200


def test_membership_rechecked_if_blocked_by_another_write(api,engine,monkeypatch):  # noqa: F811
    _,user,event = setup_record(api,engine)
    arrived = Event()
    resume = Event()
    original = moments.acquire_writer

    def wait(db,uid):
        arrived.set()
        assert resume.wait(timeout=5)
        original(db,uid)

    monkeypatch.setattr(moments,"acquire_writer",wait)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(api.post,FIRST,headers=user,json=event)
        assert arrived.wait(timeout=5)
        with engine.begin() as db:
            db.execute(text("UPDATE sessions SET membership_verified=false"))
        resume.set()
        assert future.result(timeout=10).status_code==401
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.moments"))==0


@pytest.mark.usefixtures("api")
def test_wave_busy_then_cached(client,source,engine,tmp_path):  # noqa: F811
    music = tmp_path/"cold.mp3"
    write_mp3(music,seconds=2)
    source.content = music.read_bytes()
    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET sha256=:sha,size_bytes=:n"),
                   {"sha":sha256(source.content).hexdigest(),"n":len(source.content)})
    url = URL+"/music/versions/"+VERSION+"/peaks"
    headers = login(client)
    arrived, resume = Event(), Event()

    def hold_download():
        arrived.set()
        assert resume.wait(timeout=10)

    source.before_delivery = hold_download
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(client.get,url,headers=headers)
        try:
            assert arrived.wait(timeout=5)
            assert client.get(url,headers=headers).json()=={"peaks":[],"state":"busy"}
        finally:
            resume.set()
        result = first.result(timeout=10).json()
    assert len(result["peaks"])==1024
    assert client.get(url,headers=headers).json()==result
    assert source.calls==["POST","GET"]


@pytest.mark.usefixtures("api")
def test_wave_decode_failure_and_unavailable_source(client,source,engine):  # noqa: F811
    # Fixture bytes match the receipt but are not an MP3. Never invent or cache a graph.
    url = URL+"/music/versions/"+VERSION+"/peaks"
    headers = login(client)
    assert client.get(url,headers=headers).json()=={"peaks":[],"state":"decode_failed"}
    with engine.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.moment_streams"))==0
        db.execute(text("UPDATE track_versions SET preview_allowed=false"))
    assert client.get(url,headers=headers).json()=={"peaks":[],"state":"unavailable"}
    assert source.calls==["POST","GET"]


def test_prime_requires_real_main_airing_and_never_enables_preview(api,engine,tmp_path):  # noqa: F811
    from threading import BoundedSemaphore

    author,_,_ = setup_record(api,engine)
    endpoint = URL+"/music/versions/take-1/peaks"
    data = tmp_path/"approved.mp3"
    write_mp3(data,seconds=2)
    raw = data.read_bytes()
    slots = BoundedSemaphore(1)

    class Reader:
        calls = 0

        def load(self,ref,token,channel):
            self.calls += 1
            assert ref.chat_id==channel and ref.sha256==sha256(raw).hexdigest()
            return raw

    reader = Reader()
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TELEGRAM_STORAGE_CHAT_ID","-1000000000011")
        with engine.begin() as db:
            assert moments.prime_current(db,slots,reader,None)["state"]=="unavailable"
            db.execute(text("""
                UPDATE track_versions SET telegram_message_id=10,telegram_file_id='fixture',
                    telegram_file_unique_id='unique',bot_id=1,chat_id=-1000000000011,
                    sha256=:sha,size_bytes=:n,broadcast_allowed=true,preview_allowed=false
                WHERE track_version_id='take-1'
            """), {"sha":sha256(raw).hexdigest(),"n":len(raw)})
            db.execute(text("""
                INSERT INTO playback_sessions(playback_session_id,track_version_id,station_id,sequence,ends_at)
                VALUES(gen_random_uuid(),'take-1','main',501,now()+interval '2 minutes')
            """))
        for expected in ("computed","cached"):
            with engine.begin() as db:
                result = moments.prime_current(db,slots,reader,None)
                assert result["state"]==expected and result["bins"]==1024 and "peaks" not in result
        assert reader.calls==1
        assert api.get(endpoint).status_code==401
        assert api.get(endpoint,headers=author).json()["peaks"]==list(moments.amplitudes(raw))
        assert api.get(URL+"/music/audio/take-1",headers=author).status_code==404
        with engine.begin() as db:
            db.execute(text("UPDATE track_versions SET withdrawn_at=now()"))
            assert moments.prime_current(db,slots,reader,None)["state"]=="unavailable"
        assert api.get(endpoint,headers=author).status_code==404
