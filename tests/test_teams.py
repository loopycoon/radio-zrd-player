"""Real PostgreSQL team workflow. Telegram identities are locally signed fixtures."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from sqlalchemy import text

from tests.test_api import URL,login
from tests.test_community import GUEST,LISTENER,ROOT,api,artist,uid  # noqa:F401
from tests.test_projects import PROJ,cards,invite,proposal


def _profile(client, headers, label):
    answer=client.put(ROOT+"/listener",headers=headers,json={
        "display_name":label,"availability":"joint","discoverable":True})
    assert answer.status_code==200,answer.text
    (entry,)=client.get(ROOT+"/people",params={"q":label},headers=headers).json()["items"]
    return entry["id"]


def _act(client,path):
    def patch(auth,action,revision,expected=200,**params):
        result=client.patch(path,headers=auth,json=dict(action=action,revision=revision,**params))
        assert result.status_code==expected,result.text
        return result.json()
    return patch


def _key(client, auth):
    (current,)=cards(client,auth,"active")
    return next(m["key"] for m in current["members"] if m["mine"])


def test_multi_party_consent_private_reviews_public_portfolio_and_credit(api,engine):  # noqa:F811
    vocalist,handle=artist(api,engine)
    writer,producer=login(api,LISTENER),login(api,GUEST)
    staff=login(api)
    name=_profile(api,producer,"Ритм")
    path=invite(api,writer,proposal(handle))
    change=_act(api,path)
    change(vocalist,"accept",1)
    change(vocalist,"invite",2,403,target=name,role="Монтаж")
    change(writer,"invite",2,target=name,role="Монтаж")
    assert cards(api,producer,"incoming")==[]
    change(producer,"join",3,404)
    change(producer,"dispute",3,404,note="Проверка")
    change(producer,"edit",3,404,role="Нет",contribution="Нет",terms="Нет")
    (row,)=cards(api,vocalist,"active")
    pending,=[m for m in row["members"] if m["pending"]]
    assert not pending["ready"]
    peer=pending["key"]
    change(vocalist,"allow",3,member=peer)
    (brief,)=cards(api,producer,"incoming")
    assert len(brief["members"])==2
    assert "Условие сторон" not in str(brief) and not brief["terms"]
    assert not any(m["username"] for m in brief["members"])
    assert "project_invite" in str(api.get(URL+"/notifications",headers=producer).json()["items"])
    change(producer,"join",4)
    change(producer,"join",5,404)
    assert _key(api,producer)==peer
    partner=_key(api,vocalist)
    leader=_key(api,writer)
    values={"terms":"Частные условия","result":"Сведение готово","role":"Музыкант","contribution":"Запись"}
    change(producer,"edit",5,422,helps=peer,**values)
    change(producer,"edit",5,404,helps=str(uuid4()),**values)
    change(producer,"edit",5,helps=leader,**{**values,"role":"Звукорежиссёр"})
    change(vocalist,"edit",6,**values)
    change(writer,"edit",7,**values)
    change(writer,"confirm",8)
    assert change(vocalist,"confirm",9)["state"]=="active"
    change(writer,"credit",10,409,member=peer)
    assert change(producer,"confirm",10)["state"]=="completed"
    for member in (writer, vocalist, producer):
        notices = api.get(URL+"/notifications", headers=member).json()["items"]
        completed, = [row for row in notices if "Проект завершён" in row["title"]]
        assert completed["href"] == "#projects"
        selected = api.get(URL+"/projects", headers=member,
                           params={"tab":"incoming","project_id":completed["focus"]})
        assert [row["id"] for row in selected.json()["items"]] == [completed["focus"]]
    change(writer,"credit",11,403,member=leader)
    change(producer,"credit",11,403,member=partner)
    change(writer,"credit",11,member=peer)
    change(writer,"credit",12,member=peer)
    change(writer,"credit",13,member=partner)
    for auth in [producer,vocalist]:
        assert api.get(URL+"/reputation",headers=auth).json()["total"]==20
    change(producer,"review",14,403,member=peer,note="О себе")
    change(producer,"review",14,member=partner,note="Отличная партия")
    change(producer,"review",15,member=partner,note="Личный отзыв")
    change(vocalist,"review",16,member=peer,note="Чистое сведение")
    assert "Личный отзыв" not in str(cards(api,writer,"completed"))
    assert "Личный отзыв" in str(cards(api,vocalist,"completed"))
    assert "Чистое сведение" in str(cards(api,producer,"completed"))
    def reviews(auth):
        return [item for item in api.get(URL+"/notifications",headers=auth).json()["items"]
                if item["kind"]=="project_review"]
    assert len(reviews(vocalist))==len(reviews(producer))==1
    assert not reviews(writer)
    own=api.get(URL+"/reputation/specialties",headers=producer).json()
    assert own["specialties"]==[{"role":"Звукорежиссёр","works":1,"points":20,"reviews":1}]
    assert "Чистое сведение" in str(own) and "Личный отзыв" not in str(own)
    assert "Личный отзыв" in api.get(URL+"/reputation/specialties",headers=vocalist).text
    assert "Личный отзыв" not in api.get(URL+"/reputation/specialties",headers=writer).text
    change(producer,"publish",17)
    change(vocalist,"publish",18)
    public=PROJ+"/public/"+name
    assert not api.get(public,headers=staff).json()["items"]
    change(writer,"publish",19)
    item,=api.get(public,headers=staff).json()["items"]
    assert item["role"]=="Звукорежиссёр"
    assert set(item)=={"title","role","finished_at"}
    for auth in [writer,vocalist,producer]:
        report=api.post(URL+"/stats/report",headers=auth,json={"scope":"account","period":"7d"})
        assert report.status_code==200,report.text
        counters=report.json()["total"]
        assert counters["started"]==counters["completed"]==1
        assert counters["help"]==int(auth==producer)
    change(producer,"dispute",20,note="Нужны изменения")
    assert not api.get(public,headers=staff).json()["items"]
    (moderation,)=cards(api,staff,"moderate")
    assert "Личный отзыв" not in str(moderation) and "Частные условия" not in str(moderation)
    assert api.get(URL+"/reputation",headers=producer).json()["total"]==0
    change(staff,"resolve",21,note="Уточнить",decision="resume")
    for auth in [writer,vocalist,producer]:
        current,=cards(api,auth,"active")
        assert all(not m["publish"] and not m["approved_at"] for m in current["members"])
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.collaboration_reviews"))==2
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.reputation_events"))==2
        assert not db.scalar(text("""SELECT has_table_privilege('zrd_runtime',
          'zrd_extensions.collaboration_reviews','DELETE') OR has_column_privilege('zrd_runtime',
          'zrd_extensions.collaboration_members','user_id','UPDATE')"""))
    assert str(uid(engine,GUEST)) not in str(current)


def test_refusal_and_concurrent_team_requests(api,engine):  # noqa:F811
    guest,handle=artist(api,engine)
    host,other=login(api,LISTENER),login(api,GUEST)
    name=_profile(api,other,"Ритм")
    path=invite(api,host,proposal(handle))
    change=_act(api,path)
    change(guest,"accept",1)
    def nominate(_):
        return api.patch(path,headers=host,json={"action":"invite","revision":2,"role":"Мастеринг",
                                                   "target":name}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(nominate,range(2)))==[200,409]
    pending,=[m for m in cards(api,guest,"active")[0]["members"] if m["pending"]]
    change(guest,"allow",3,member=pending["key"])
    change(other,"refuse",4)
    change(other,"join",5,404)
    assert not cards(api,other,"incoming") and not cards(api,other,"active")
    change(host,"invite",5,409,role="Мастеринг",target=name)
    assert len(cards(api,host,"active")[0]["members"])==2
    values=dict(role="Автор",terms="Бесплатно",result="Запись",contribution="Слова")
    change(host,"edit",5,**values)
    change(guest,"edit",6,**values)
    change(host,"confirm",7)
    assert change(guest,"confirm",8)["state"]=="completed"
    assert not cards(api,other,"completed")
