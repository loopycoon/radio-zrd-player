"""PostgreSQL archive reads across both sources, track versions and airings."""
from uuid import uuid4

from sqlalchemy import text

from tests.test_api import URL, login
from tests.test_community import api, uid, LISTENER, GUEST  # noqa: F401
from tests.test_moments import setup_record

ROOT=URL+"/feedback/archive/"
PAGE=ROOT+"items"
ACTION=ROOT+"action"


def send_air(transport,headers,data,body,value=None):
    event={"station_id":"first","sequence":1,"track_version_id":"take-1","selection":"history",
           "playback_session_id":data["playback_id"],"request_id":str(uuid4()),"value":value,"comment":body}
    answer=transport.post(URL+"/feedback",headers=headers,json=event)
    assert answer.status_code==200,answer.text[:90]


def test_both_sources_votes_and_artist_inbox(api,engine):  # noqa: F811
    artist,guest,source=setup_record(api,engine)
    other=login(api,GUEST)
    send_air(api,guest,source,"Спасибо за тёплый аналоговый звук. Отдельно понравился ритм.",1)
    timed=api.post(URL+"/moments/take-1/items",headers=other,json=source).json()["id"]
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.version_votes(voter_id,request_id,track_version_id,value,active,
                    source_moment,revision) VALUES(:uid,gen_random_uuid(),'take-1',-1,true,:moment,1)
        """),{"uid":uid(engine,GUEST),"moment":timed})
    plain={"request_id":str(uuid4()),"track_id":source["track_id"],"body":"Вторая версия очень нравится."}
    assert api.post(URL+"/moments/take-2/items",headers=guest,json=plain).status_code==200
    base={"version":"take-2"}
    assert api.post(PAGE,json=base).status_code==401
    assert api.get(ROOT+"mine",headers=guest).json()["items"]==[]
    totals=api.post(ROOT+"counts",headers=guest,json={"versions":["take-1","take-2"]}).json()["items"]
    assert len(totals)==2 and all(r["total"]==3 for r in totals)
    inbox,=api.get(ROOT+"mine",headers=artist).json()["items"]
    assert inbox["total"]==3 and inbox["unread"]==3 and inbox["plain"]==1
    assert inbox["timed"]==1 and inbox["likes"]==inbox["dislikes"]==1 and inbox["airings"]==2
    rows=api.post(PAGE,headers=guest,json={**base,"airing":source["playback_id"]}).json()["items"]
    assert len(rows)==2 and sorted(row["score"] for row in rows)==[-1,1]
    assert all(r["version"]=="take-1" and r["unread"] is None and "author" not in r for r in rows)
    first=next(r for r in rows if r["score"]==1)
    assert api.post(PAGE,headers=guest,json={**base,"read":"unread"}).status_code==403
    assert api.post(PAGE,headers=guest,json={**base,"exact_version":"take-2"}).json()["total"]==1
    history=api.get(ROOT+"airings/take-2",headers=artist).json()["items"]
    assert sorted(i["total"] for i in history)==[0,2]
    for review in (first["id"],timed):
        key={"version":"take-1","review":review}
        assert api.post(ACTION,headers=guest,json={**key,"action":"read"}).status_code==403
        assert api.post(ACTION,headers=artist,json={**key,"action":"read"}).status_code==200
        assert api.post(ACTION,headers=artist,json={**key,"action":"useful"}).status_code==200
        body={**key,"action":"reply","body":"Учту в следующей версии!","request_id":str(uuid4())}
        for _ in range(2):
            assert api.post(ACTION,headers=artist,json=body).status_code==200
        assert api.post(ACTION,headers=artist,json={**body,"body":"Повтор"}).status_code==409
        replies=api.post(PAGE,headers=guest,json={**base,"parent":review}).json()["items"]
        assert len(replies)==1 and replies[0]["artist"] and replies[0]["version"]=="take-1"
    refreshed,=api.get(ROOT+"mine",headers=artist).json()["items"]
    assert refreshed["total"]==3 and refreshed["useful"]==2 and refreshed["replies"]==2
    assert refreshed["unread"]==1
    assert api.post(PAGE,headers=artist,json={**base,"read":"unread"}).json()["total"]==1
    assert "moment_reply" in [r["kind"] for r in api.get(URL+"/notifications",headers=guest).json()["items"]]
    with engine.begin() as db:
        db.execute(text("UPDATE tracks SET visible=false"))
    assert api.post(PAGE,headers=guest,json=base).status_code==404


def test_all_the_way_to_first_message_with_keyset(api,engine):  # noqa: F811
    artist,guest,source=setup_record(api,engine)
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.moments(author,request_id,fingerprint,track_id,version,body,created_at)
            SELECT :uid,gen_random_uuid(),sha256(int4send(n)),:track,'take-1','Отзыв '||n,
                   now()-n*interval '1 minute' FROM generate_series(1,46) n
        """),{"uid":uid(engine,LISTENER),"track":source["track_id"]})
    start={"version":"take-1"}
    keys=[]
    cursor=None
    for _ in range(3):
        page=api.post(PAGE,headers=artist,json={**start,"cursor":cursor}).json()
        keys.extend(row["id"] for row in page["items"])
        cursor=page["next"]
    assert len(set(keys))==46 and cursor is None
    old=api.post(PAGE,headers=guest,json={**start,"order":"old"}).json()["items"]
    assert old[0]["id"]==keys[-1] and old[0]["body"]=="Отзыв 46"
    empty=api.post(PAGE,headers=guest,json={**start,"through":"2000-01-01"}).json()
    assert empty["total"]==0 and not empty["items"]


def test_measured_playhead_is_preserved_only_on_first_live_comment(api,engine):  # noqa: F811
    artist,guest,track=setup_record(api,engine)
    request={"station_id":"first","sequence":1,"track_version_id":"take-1","selection":"cursor",
             "playback_session_id":track["playback_id"],"request_id":str(uuid4()),"comment":"Хороший тембр",
             "value":None,"position_ms":501}
    for pos in (501,822):
        result=api.post(URL+"/feedback",headers=guest,json={**request,"request_id":str(uuid4()),"position_ms":pos})
        assert result.is_success,result.text
    archive=api.post(PAGE,headers=artist,json={"version":"take-1"}).json()
    assert archive["total"]==1 and archive["items"][0]["position_ms"]==501
