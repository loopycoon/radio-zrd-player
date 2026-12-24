"""Real PostgreSQL profile, discovery, media consent and permission boundaries."""
from uuid import uuid4

from sqlalchemy import text
from tests.test_community import ROOT, ARTIST, LISTENER, GUEST, api, uid, artist  # noqa:F401
from tests.test_library import seed
from tests.test_api import URL, login
from tests.test_live_uploads import FORM
from tests.test_studio import meta

WORKS=URL+"/music/works"
PAGE=URL+"/music/me/page"
ME=URL+"/professional/me"


def profile(client, headers, job, **more):
    result=client.put(PAGE,headers=headers,json={"expected_revision":0,"action":"publish",
        "form":{"name":job,"specialties":[job],**more}})
    assert result.is_success, result.text


def test_new_listener_ads_profile_and_exact_specialist_search(api,engine):  # noqa:F811
    user,reader=login(api,ARTIST),login(api,LISTENER)
    assert not api.get(ME,headers=user).json()["active"]
    post={"request_id":str(uuid4()),"kind":"experience","title":"Запись","body":"Работа над записью"}
    assert api.post(ROOT+"/posts",headers=user,json=post).status_code==403
    assert api.post(URL+"/uploads",headers=user,json={**FORM,"request_id":str(uuid4())}).status_code==403
    assert api.post(WORKS,headers=user,json=dict(title="Track",role="Вокал",description="Основная партия",
        placement=True,rights=True)).status_code==403
    ad={**post,"kind":"collaboration","attrs":{"direction":"offer","role":"Вокал"},
        "work_mode":"remote","compensation":"creative"}
    key=api.post(ROOT+"/posts",headers=user,json=ad).json()["id"]
    assert api.get(ROOT+"/posts?section=news",headers=reader).json()["items"]==[]
    assert api.get(ROOT+"/posts?direction=offer",headers=reader).json()["items"][0]["id"]==key
    edit=ROOT+"/posts/"+key+"/edition"
    patch={"edition":1,"title":"Новый текст","body":"Предлагаю записать вокал"}
    assert api.put(edit,headers=reader,json=patch).status_code==403
    assert api.put(edit,headers=user,json=patch).json()=={"edition":2}
    assert api.put(edit,headers=user,json=patch).status_code==409
    for title in ["Нужен диджей","Ищу DJ"]:
        assert api.post(ROOT+"/posts",headers=user,json={**ad,"title":title,"request_id":str(uuid4())}).status_code==422
    author=login(api,GUEST)
    profile(api,author,"Звукорежиссёр",genres=["Trip-Hop"],styles=["Downtempo"],software="FL Studio 21",
            offering="Сведение вокала",conditions=["Бесплатно","Для портфолио"],country="Россия")
    assert api.get(ME,headers=author).json()["active"]
    query=dict(kind="specialist",profession="audio engineer,пианист",genre="Trip-Hop",style="Downtempo",
               daw="fl studio",terms="Бесплатно",service="Сведение",country="Россия")
    result=api.get(ROOT+"/people",params=query,headers=reader).json()
    assert result["total"]==1 and result["items"][0]["id"]==uid(engine,GUEST)
    for k,v in (("terms","Платно"),("daw","Logic"),("profession","Гитарист")):
        assert api.get(ROOT+"/people",params={**query,k:v},headers=reader).json()["total"]==0
    assert api.post(ROOT+"/posts",headers=author,json=post).is_success


def test_four_artist_credits_keep_a_single_master_and_respect_consent(api,engine):  # noqa:F811
    original,owner=artist(api,engine)
    track,version=seed(engine,owner)
    viewer=login(api,LISTENER)
    participants=[]
    for i,job in enumerate(["Вокалист","Сонграйтер","Композитор","Звукорежиссёр"]):
        member=login(api,9000+i)
        profile(api,member,job)
        body=dict(title="Общая работа",description="Участие в создании",role=job,version=version,placement=True)
        assert api.post(WORKS,headers=member,json={**body,"rights":False}).status_code==422
        assert api.post(WORKS,headers=member,json={**body,"rights":True,"lyrics":"куплет"}).status_code==422
        response=api.post(WORKS,headers=member,json={**body,"rights":True})
        assert response.is_success and response.json()["status"]=="pending",response.text
        decision=WORKS+"/"+response.json()["id"]+"/decision"
        assert api.put(decision,headers=member,json={"decision":"accepted"}).status_code==404
        assert api.put(decision,headers=viewer,json={"decision":"accepted"}).status_code==404
        participants.append((member,decision))
    public=WORKS+"?version="+version
    assert not api.get(public,headers=viewer).json()["items"]
    assert len(api.get(WORKS+"?inbox=true",headers=original).json()["items"])==4
    for _,decision in participants:
        assert api.put(decision,headers=original,json={"decision":"accepted"}).is_success
    items=api.get(public,headers=viewer).json()["items"]
    assert len(items)==4 and len({i["owner_id"] for i in items})==4
    assert all(i["track_id"]==track and i["status"]=="confirmed" for i in items)
    assert api.put(participants[0][1],headers=original,json={"decision":"revoked"}).is_success
    assert len(api.get(public,headers=viewer).json()["items"])==3
    with engine.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM track_versions WHERE track_id=:id"),{"id":track})==1
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.material_rights WHERE material='portfolio'"))==4
        db.execute(text("UPDATE tracks SET visible=false WHERE id=:id"),{"id":track})
    assert not api.get(public,headers=viewer).json()["items"]


def test_new_job_requires_review_and_cannot_be_self_confirmed(api):  # noqa:F811
    user,owner,viewer=login(api,LISTENER),login(api),login(api,GUEST)
    path=URL+"/professional/suggestions"
    title="Редактор вокальных сессий"
    assert api.post(path,headers=user,json={"title":"Turntablist"}).status_code==422
    key=api.post(path,headers=user,json={"title":title}).json()["id"]
    assert api.get(path,headers=viewer).status_code==403
    data={"status":"approved","reason":"Полезное направление"}
    assert api.post(path+"/"+key,headers=user,json=data).status_code==403
    assert api.post(path+"/"+key,headers=owner,json=data).is_success
    assert [title] in api.get(URL+"/professional/catalog",headers=user).json()["items"]


def radio_cookie(client):
    token=client.cookies.get("__Secure-zrd-radio",path="/api/v1/radio/")
    assert token
    return {"Cookie":"__Secure-zrd-radio="+token}


def test_first_card_listener_then_two_specialties(api,engine):  # noqa:F811
    user=login(api,ARTIST,city=False)
    assert api.get(URL+"/me",headers=user).json()["profile_ready"] is False
    assert api.put(ROOT+"/listener",headers=user,json={"display_name":"Тест"}).status_code==403
    city=api.get(URL+"/cities",headers=user).json()["items"][0]["id"]
    state=api.patch(URL+"/me",headers=user,json={"city_id":city}).json()
    assert state["role"]=="user" and not state["profile_ready"]
    stream=radio_cookie(api)
    assert api.get(ROOT+"/listener",headers=user).is_success
    assert api.get(URL+"/radio/access",headers=stream).status_code==403
    assert api.put(ROOT+"/listener",headers=user,json={"role":"admin"}).status_code==422
    assert api.put(ROOT+"/listener",headers=user,json={"display_name":"Север"}).is_success
    assert api.get(URL+"/me",headers=user).json()["profile_ready"]
    assert api.get(URL+"/radio/access",headers=stream).status_code==204
    assert not api.get(ME,headers=user).json()["active"]
    assert api.post(URL+"/uploads",headers=user,json={**FORM,"request_id":str(uuid4())}).status_code==403
    assert api.put(PAGE,headers=user,json={"action":"publish","expected_revision":0,
                   "form":{"name":"Север","specialties":["Слушатель"]}}).status_code==422
    cards=[{"specialty":"Вокалист","since":2000,"focus":"Альт"},
           {"specialty":"Автор текста","focus":"Тексты на русском"}]
    data={"name":"Север","specialties":["Вокалист","Автор текста"],"specialty_cards":cards}
    for invalid in [[cards[0]]*2,[{"specialty":"Продюсер"}],[dict(cards[0],since=3000)]]:
        response=api.put(PAGE,headers=user,json={"action":"draft","expected_revision":0,
                         "form":dict(data,specialty_cards=invalid)})
        assert response.status_code==422
    for revision,action in enumerate(["draft","publish"]):
        response=api.put(PAGE,headers=user,json={"action":action,"expected_revision":revision,"form":data})
        assert response.is_success,response.text
        assert api.get(ME,headers=user).json()["active"]==(action=="publish")
        attempt=api.post(URL+"/uploads",headers=user,json={**FORM,"request_id":str(uuid4()),"details":meta()})
        if action=="draft":
            assert attempt.status_code==403 and attempt.json()["error"]["code"]=="professional_profile_required"
        else:
            assert attempt.is_success and attempt.json()["status"]=="draft", attempt.text
    assert api.get(URL+"/me",headers=user).json()["role"]=="user"
    assert api.get(URL+"/me",headers=login(api,ARTIST)).json()["profile_ready"]
    viewer=login(api,LISTENER)
    published=api.get(URL+"/music/artists/"+uid(engine,ARTIST),headers=viewer).json()["profile"]
    assert [c["focus"] for c in published["specialty_cards"]]==["Альт","Тексты на русском"]


def test_draft_is_not_registration_and_legacy_cards_keep_their_work(api,engine):  # noqa:F811
    auth=login(api,ARTIST)
    key=uid(engine,ARTIST)
    cookie=radio_cookie(api)
    for label in ("Диджеинг","DJ","Djing","ди-джей","Певец / DJ","тёрнтейблист"):
        for attr in ("skills","specialties"):
            assert api.put(PAGE,headers=auth,json={"action":"draft","expected_revision":0,
                           "form":{attr:[label]}}).status_code==422
    assert api.put(PAGE,headers=auth,json={"action":"draft","expected_revision":0,
                   "form":{"name":"Проба","specialties":["Композитор"]}}).is_success
    assert not api.get(URL+"/me",headers=auth).json()["profile_ready"]
    assert api.get(URL+"/radio/access",headers=cookie).status_code==403
    data={"name":"DJ Север","started_year":2000,"specialties":["Композитор"],"skills":["Сведение"]}
    assert api.put(PAGE,headers=auth,json={"action":"publish","expected_revision":1,"form":data}).is_success
    assert api.get(URL+"/radio/access",headers=cookie).status_code==204
    assert api.put(ROOT+"/profile",headers=auth,json={"discoverable":True,"skills":["Диджеинг"]}).status_code==422
    with engine.begin() as db:
        db.execute(text("""
            UPDATE zrd_extensions.artist_pages
            SET published=published || jsonb_build_object('dj_year',2008,'specialties',
                jsonb_build_array('Композитор','Диджей')) WHERE user_id=:uid
        """),{"uid":key})
        db.execute(text("""
            UPDATE zrd_extensions.community_profiles SET skills=jsonb_build_array('Диджеинг','Сведение')
            WHERE user_id=:uid
        """),{"uid":key})
    result=api.get(PAGE,headers=auth).json()["form"]
    assert "dj_year" not in result and result["started_year"]==2000
    assert result["specialties"]==["Композитор"] and result["skills"]==["Сведение"]
    viewer=login(api,LISTENER)
    page=api.get(URL+"/music/artists/"+key,headers=viewer).json()
    assert page["name"]=="DJ Север" and page["activity"]["skills"]==["Сведение"]
    for attr in ("skill","profession"):
        assert api.get(ROOT+"/people",headers=viewer,params={attr:"Диджеинг"}).json()["total"]==0
    with engine.connect() as db:
        assert db.scalar(text("SELECT published->>'dj_year' FROM zrd_extensions.artist_pages WHERE user_id=:u"),
                         {"u":key})=="2008"
