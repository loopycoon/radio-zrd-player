"""Portfolio consent, privacy and media identity, using PostgreSQL and signed test sessions."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from sqlalchemy import text

from services.api.portfolio import cover_predicate
from tests.test_api import login
from tests.test_community import ARTIST, GUEST, LISTENER, ROOT, api, artist, uid  # noqa: F401
from tests.test_moments import setup_record
from tests.test_professional_platform import WORKS, profile


def entry(**more):
    return dict(title="Вместе",description="Живая гитара",role="Гитарист",format="part",rights=True,
                placement=True,request_id=str(uuid4()),**more)


def make_image(engine,owner):
    with engine.begin() as db:
        return str(db.scalar(text("""
            INSERT INTO zrd_extensions.artwork(owner_id,kind,state,bot_id,chat_id,message_id,file_id,file_unique_id,
                 sha256,size_bytes,width,height)
            VALUES(:uid,'cover','ready',1,-10010,42,'file','unique',repeat('0',64),100,12,12) RETURNING id
        """),{"uid":owner}))


def test_external_group_credit_and_revocation(api,engine):  # noqa: F811
    author,owner=artist(api,engine)
    writer,editor,viewer=login(api,41201),login(api,41202),login(api,LISTENER)
    profile(api,writer,"Автор текста")
    profile(api,editor,"Звукорежиссёр")
    a,b=uid(engine,41201),uid(engine,41202)
    art=make_image(engine,owner)
    body=entry(public_work_url="https://example.org/release",external_rights=True,
               lyrics="Сквозь огни",text_rights=True,gallery=[art],image_rights=True,
               credits=[{"artist":a,"role":"Автор текста"},{"artist":b,"role":"Сведение"}])
    for patch in ({"credits":body["credits"]*2},{"image_rights":False},{"external_rights":False},
                  {"gallery":[art,art]},{"public_work_url":"http://example.org/post"},{"text_rights":False},
                  {"credits":[{"artist":b,"role":"DJ"}]}):
        assert api.post(WORKS,headers=author,json={**body,**patch}).status_code==422
    for target in (owner,uid(engine,LISTENER),str(uuid4())):
        assert api.post(WORKS,headers=author,json=entry(credits=[{"artist":target,"role":"Бас"}])).status_code==404
    assert api.post(WORKS,headers=writer,json=entry(gallery=[art],image_rights=True)).status_code==422
    with ThreadPoolExecutor(2) as pool:
        created=list(pool.map(lambda _:api.post(WORKS,headers=author,json=body),range(2)))
    assert all(c.status_code==200 for c in created),created[0].text
    resp=created[0].json()
    assert resp==created[1].json() and resp["status"]=="pending"
    assert api.post(WORKS,headers=author,json={**body,"outcome":"Новый текст"}).status_code==409
    decision=WORKS+"/"+resp["id"]+"/decision"

    def visible(target):
        return api.get(WORKS,params={"owner":target},headers=viewer).json()["items"]

    def allowed(tg):
        with engine.connect() as db:
            return db.scalar(text(f"SELECT {cover_predicate(db)} FROM zrd_extensions.artwork a WHERE a.id=:c"),
                             {"c":art,"uid":uid(engine,tg)})

    assert not visible(owner) and not visible(a)
    assert allowed(41201) and not allowed(LISTENER)
    request,=api.get(WORKS,params={"inbox":True},headers=writer).json()["items"]
    assert request["my_role"]=="Автор текста" and request["credits"]==[]
    assert b not in str(request)
    consent={"decision":"accepted","public_credit":True}
    for headers in (viewer,author):
        assert api.put(decision,headers=headers,json=consent).status_code==404
    assert api.put(decision,headers=writer,json={"decision":"accepted"}).status_code==404
    assert api.put(decision,headers=writer,json=consent).is_success
    assert not visible(owner) and not visible(a) and not allowed(LISTENER)
    assert api.put(decision,headers=editor,json=consent).is_success
    for target in (owner,a,b):
        row,=visible(target)
        assert row["status"]=="confirmed" and row["owner_id"]==owner
        assert {c["id"]:c["role"] for c in row["credits"]}=={a:"Автор текста",b:"Сведение"}
        assert row["details"]["public_work_url"]==body["public_work_url"]
        assert row["details"]["gallery"]==[art]
    assert allowed(LISTENER)
    assert api.put(ROOT+"/profile",headers=editor,json={"discoverable":False}).is_success
    assert not visible(owner) and not visible(b) and not allowed(LISTENER)
    assert api.put(ROOT+"/profile",headers=editor,json={"discoverable":True}).is_success
    assert visible(a)
    assert api.put(decision,headers=editor,json={"decision":"revoked"}).is_success
    assert not visible(owner) and not visible(a) and not visible(b) and not allowed(LISTENER)
    assert api.put(decision,headers=editor,json=consent).status_code==404
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.portfolio_works"))==1
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.material_rights WHERE material='portfolio_credit'"))==2
        assert not db.scalar(text("SELECT has_column_privilege('zrd_runtime','zrd_extensions.work_reviews','contributor_role','UPDATE')"))


def test_instrumental_part_markers_and_owner_consent(api,engine):  # noqa: F811
    producer,viewer,info=setup_record(api,engine)
    musician=login(api,GUEST)
    profile(api,musician,"Гитарист")
    part={"position_ms":95000,"label":"Соло"}
    body=entry(version="take-1",comparison="take-2",marker_ms=17000,cues=[part])
    for patch in ({"marker_ms":95000},{"cues":[part,part]},{"cues":[{**part,"position_ms":165700}]},
                  {"version":None},{"comparison":"take-1"}):
        assert api.post(WORKS,headers=musician,json={**body,**patch}).status_code==422
    resp=api.post(WORKS,headers=musician,json=body)
    assert resp.status_code==200 and resp.json()["status"]=="pending",resp.text
    decision=WORKS+"/"+resp.json()["id"]+"/decision"
    assert api.put(decision,headers=producer,json={"decision":"accepted","public_credit":True}).status_code==404
    assert api.put(decision,headers=producer,json={"decision":"accepted"}).is_success
    row,=api.get(WORKS+"?version=take-1",headers=viewer).json()["items"]
    assert row["details"]["cues"]==[part] and row["comparison"]=="take-2"
    assert row["recording_artist"]==uid(engine,ARTIST) and row["track_id"]==info["track_id"]
    assert row["credits"]==[]
    with engine.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM track_versions"))==2
        db.execute(text("UPDATE track_versions SET withdrawn_at=now() WHERE track_version_id='take-2'"))
    assert not api.get(WORKS+"?version=take-1",headers=viewer).json()["items"]
