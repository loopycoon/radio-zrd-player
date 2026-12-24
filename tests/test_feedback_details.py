"""Real DB, two versions and separate accounts. No real Telegram traffic."""
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

from sqlalchemy import text

from tests.test_api import URL, login
from tests.test_community import api, GUEST, LISTENER, uid  # noqa: F401
from tests.test_feedback_archive import ROOT, PAGE, ACTION
from tests.test_moments import FIRST, MARKERS, setup_record


WRITE = ROOT+"details"
SECTIONS = {"impression":"Классная вещь", "liked":"Мелодия", "improve":"Сократить вступление",
            "vocals":"Воздушный тембр", "arrangement":"Саксофон", "sound":"Тепло",
            "mix":"Приподнять вокал", "mastering":"Больше воздуха", "comment":"Жду релиз 🎹"}


def payload(**patch):
    return {"version":"take-1", "confidential":True, "request_id":str(uuid4()),
            "fields":{"mix":"Чуть ярче гитару"}, **patch}


def test_private_feedback_stays_between_sender_and_track_owner(api,engine):  # noqa: F811
    artist,listener,record=setup_record(api,engine)
    visitor,staff=login(api,GUEST),login(api)
    body=payload(fields=SECTIONS,airing=record["playback_id"],position_ms=82000)
    with ThreadPoolExecutor(3) as pool:
        saved=list(pool.map(lambda _:api.post(WRITE,headers=listener,json=body),range(3)))
    assert all(s.status_code==200 for s in saved)
    assert len({row.json()["id"] for row in saved})==1
    key=saved[0].json()["id"]
    # A private conversation cannot influence the public chart even for its participants.
    for viewer in (artist, listener, visitor, staff):
        chart=api.get(URL+"/charts",headers=viewer,params={"kind":"discussed"})
        assert chart.status_code==200
        assert chart.json()["items"]==[]
    query={"version":"take-2","airing":record["playback_id"],"focus":key}
    for actor in (artist,listener):
        message,=api.post(PAGE,headers=actor,json=query).json()["items"]
        assert message["version"]=="take-1" and message["position_ms"]==82000
        assert message["fields"]==SECTIONS and message["confidential"] and message["id"]==key
    for actor in (visitor,staff):
        assert api.post(PAGE,headers=actor,json=query).json()["total"]==0
        assert api.post(ROOT+"counts",headers=actor,json={"versions":["take-2"]}).json()["items"][0]["total"]==0
        assert all(row["total"]==0 for row in api.get(ROOT+"airings/take-1",headers=actor).json()["items"])
    assert api.post(WRITE,headers=listener,json={**body,"confidential":False}).status_code==409
    assert api.get(ROOT+"mine",headers=artist).json()["items"][0]["confidential"]==1
    act={"version":"take-1","review":key,"action":"useful"}
    assert api.post(ACTION,headers=artist,json=act).status_code==200
    assert api.post(ACTION,headers=staff,json=act).status_code==403
    assert api.post(PAGE,headers=artist,json={**query,"rating":"private"}).json()["items"][0]["useful"]
    answer={**act,"action":"reply","request_id":str(uuid4()),"body":"Это исправлю в релизе"}
    for _ in range(2):
        assert api.post(ACTION,headers=artist,json=answer).status_code==200
    assert api.post(ACTION,headers=artist,json={**answer,"body":"Ещё"}).status_code==409
    thread={"version":"take-1","parent":key}
    for actor in (artist,listener,visitor,staff):
        permitted=actor in (artist,listener)
        response=api.post(PAGE,headers=actor,json=thread)
        assert response.json()["total"]==int(permitted)
        assert (answer["body"] in response.text)==permitted
        for path in (FIRST,MARKERS,URL+"/feedback?track_version_id=take-1",URL+"/ratings/take-1"):
            visible=api.get(path,headers=actor)
            assert visible.status_code==200 and key not in visible.text
            assert answer["body"] not in visible.text and SECTIONS["impression"] not in visible.text
        notices=api.get(URL+"/notifications",headers=actor)
        assert SECTIONS["impression"] not in notices.text and answer["body"] not in notices.text
        kinds=[i["kind"] for i in notices.json()["items"] if i.get("focus")==key]
        assert kinds==(["feedback_private"] if actor==artist else ["feedback_reply"] if actor==listener else [])
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.feedback_details"))==2
        assert not db.scalar(text("SELECT count(*) FROM zrd_extensions.moments"))
        assert not db.scalar(text("SELECT has_table_privilege('zrd_runtime','zrd_extensions.feedback_details','UPDATE')"))
    # A later public comment must not cause the private review to enter regular history or exports.
    assert api.post(FIRST,headers=listener,json=record).is_success
    history=api.get(URL+"/history/comments",headers=listener)
    assert history.status_code==200 and SECTIONS["impression"] not in history.text
    query={"scope":"track","target":record["track_id"]}
    report=api.post(URL+"/stats/report",headers=artist,json=query).json()
    assert report["total"]["feedback"]==report["total"]["comments"]==1
    for fmt in ("csv","xlsx"):
        route=URL+"/stats/report"
        assert api.post(route,headers=visitor,json={**query,"export":fmt}).status_code==403
        response=api.post(route,headers=staff,json={**query,"export":fmt})
        exported=b64decode(response.json()["base64"])
        if fmt=="xlsx":
            with ZipFile(BytesIO(exported)) as workbook:
                exported=b"".join(workbook.read(name) for name in workbook.namelist())
        assert "Подробный фидбэк".encode() in exported
        for secret in (*SECTIONS.values(),key,answer["body"],uid(engine,LISTENER)):
            assert secret.encode() not in exported


def test_public_sections_have_one_moderatable_comment_and_survive_reopening(api,engine):  # noqa: F811
    artist,listener,record=setup_record(api,engine)
    guest=login(api,GUEST)
    body=payload(fields=SECTIONS,confidential=False)
    result=api.post(WRITE,headers=listener,json=body)
    assert result.status_code==200
    assert api.post(WRITE,headers=listener,json=body).json()==result.json()
    key=result.json()["id"]
    query={"version":"take-2","rating":"structured"}
    item,=api.post(PAGE,headers=guest,json=query).json()["items"]
    assert item["id"]==key and item["fields"]==SECTIONS and not item["confidential"]
    assert item["airing"] is None and item["position_ms"] is None
    assert api.post(PAGE,headers=guest,json={**query,"rating":"private"}).json()["total"]==0
    assert len(api.get(FIRST,headers=guest).json()["items"])==1
    assert api.get(ROOT+"mine",headers=artist).json()["items"][0]["total"]==1
    totals=api.post(URL+"/stats/report",headers=artist,json={}).json()["total"]
    assert totals["feedback"]==1 and totals["comments"]==0
    assert api.patch(FIRST+"/"+key,headers=listener,json={"body":"Исправлено"}).status_code==200
    page=api.post(PAGE,headers=guest,json={"version":"take-1"}).json()
    assert page["items"][0]["fields"] is None and page["items"][0]["body"]=="Исправлено"
    with engine.begin() as db:
        db.execute(text("UPDATE zrd_extensions.moments SET state='hidden' WHERE id=:id"),{"id":key})
    assert api.post(PAGE,headers=guest,json={"version":"take-2"}).json()["total"]==0
    assert api.get(ROOT+"mine",headers=artist).json()["items"][0]["structured"]==0


def test_prevent_wrong_airing_invalid_fields_and_stale_recipient(api,engine):  # noqa: F811
    artist,listener,record=setup_record(api,engine)
    assert api.post(WRITE,json=payload()).status_code==401
    assert api.post(WRITE,headers=artist,json=payload()).status_code==403
    for patch in ({"fields":{}},{"fields":{"vocals":"   "}},{"fields":{"mastering":"я"*1001}},
                  {"fields":{"unrecognized":"вокал"}},{"confidential":1},{"position_ms":165700},
                  {"author":uid(engine,LISTENER)}):
        assert api.post(WRITE,headers=listener,json=payload(**patch)).status_code==422
    request=payload(airing=record["playback_id"],version="take-2",position_ms=8000)
    assert api.post(WRITE,headers=listener,json=request).status_code==409
    saved=api.post(WRITE,headers=listener,json={**request,"version":"take-1","confidential":False})
    assert saved.status_code==200
    marks=api.get(MARKERS,headers=artist).json()["items"]
    assert len(marks)==1 and marks[0]["ms"]==8000
    reaction={"request_id":str(uuid4()),"track_id":record["track_id"],"position_ms":9900,"emoji":"🎸"}
    assert api.post(FIRST,headers=listener,json=reaction).status_code==200
    row,=api.post(PAGE,headers=artist,json={"version":"take-1","rating":"emoji"}).json()["items"]
    assert row["emoji"]=="🎸"
    with engine.begin() as db:
        db.execute(text("UPDATE tracks SET visible=false"))
    assert api.post(WRITE,headers=listener,json=payload()).status_code==404
