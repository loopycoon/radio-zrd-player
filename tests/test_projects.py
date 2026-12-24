"""Projects must retain contribution evidence, even on repeated clicks and disputes."""
from uuid import uuid4

from sqlalchemy import text

from tests.test_api import URL,login
from tests.test_community import GUEST,LISTENER,ROOT,api,artist,complete_collaboration,create,uid  # noqa:F401

PROJ=URL+"/projects"


def proposal(target,**fields):
    return {"target":target,"title":"Неоновый город","task":"Голос к финальной версии",
            "terms":"Условие сторон","partner_role":"Вокалист","initiator_role":"Автор",
            "request_id":str(uuid4()),**fields}


def cards(client,auth,tab):
    reply=client.get(PROJ,headers=auth,params={"tab":tab})
    assert reply.status_code==200,reply.text
    assert "no-store" in reply.headers.get("cache-control","")
    return reply.json()["items"]


def invite(client,auth,request):
    reply=client.post(PROJ,headers=auth,json=request)
    assert reply.status_code==200,reply.text
    return PROJ+"/"+reply.json()["id"]


def test_invitation_clicks_authority_confirmation_credit_dispute_and_consent(api,engine):  # noqa:F811
    partner,artist_id=artist(api,engine)
    host=login(api,LISTENER)
    other=login(api,GUEST)
    mod=login(api)
    data=proposal(artist_id)
    assert api.post(PROJ,headers=partner,json=data).status_code==403
    path=invite(api,host,data)
    assert path==invite(api,host,data)
    assert api.post(PROJ,headers=host,json={**data,"title":"Подмена"}).status_code==409
    assert api.post(PROJ,headers=host,json=proposal(artist_id)).status_code==409
    assert not cards(api,other,"incoming")
    assert len(cards(api,host,"outgoing"))==1
    assert len(cards(api,partner,"incoming"))==1
    notes=api.get(URL+"/notifications",headers=partner).json()["items"]
    notice,=[n for n in notes if n["kind"]=="project_invite"]
    assert notice["href"]=="#projects" and data["terms"] not in str(notes)
    assert api.put(URL+"/notifications/read/"+notice["id"],headers=other).status_code==404
    assert api.put(URL+"/notifications/read/"+notice["id"],headers=partner).status_code==200
    assert api.get(PROJ,headers=other,params={"tab":"moderate"}).status_code==403
    def change(auth,action,revision,expected=200,**fields):
        response=api.patch(path,headers=auth,json={"action":action,"revision":revision,**fields})
        assert response.status_code==expected,response.text
        return response.json()
    change(other,"accept",1,404)
    change(host,"accept",1,403)
    change(partner,"accept",1)
    change(partner,"confirm",2,409)
    ready,row=complete_collaboration(api,host,partner)
    assert ready==path
    assert "project_confirm" in str(api.get(URL+"/notifications",headers=host).json()["items"])
    rev=row["revision"]
    change(other,"credit",rev,404)
    change(partner,"credit",rev,403)
    change(host,"credit",rev)
    change(host,"credit",rev,409)
    change(partner,"review",rev+1,note="Приватный отзыв")
    change(host,"publish",rev+2)
    public=PROJ+"/public/"+artist_id
    def found(minimum):
        result = api.get(ROOT+"/people",headers=other,params={"completed":minimum})
        assert result.status_code==200, result.text
        assert data["terms"] not in result.text and "author_id" not in result.text
        return artist_id in [p["id"] for p in result.json()["items"]]

    assert not found(1)
    assert api.get(public,headers=other).json()["items"]==[]
    change(partner,"publish",rev+3)
    assert found(1) and not found(2)
    item,=api.get(public,headers=other).json()["items"]
    assert set(item)=={"title","role","finished_at"} and item["role"]=="Звукорежиссёр"
    assert api.get(URL+"/reputation",headers=partner).json()["total"]==20
    change(partner,"archive",rev+4)
    assert cards(api,partner,"archive") and not cards(api,partner,"completed")
    assert cards(api,host,"completed")
    change(host,"dispute",rev+5,note="Нужна проверка")
    assert not found(1)
    dispute,=cards(api,mod,"moderate")
    assert dispute["reason"]=="Нужна проверка" and not dispute["terms"]
    assert "Приватный отзыв" not in str(dispute)
    assert not api.get(public,headers=other).json()["items"]
    assert api.get(URL+"/reputation",headers=partner).json()["total"]==0
    change(other,"resolve",rev+6,404,decision="cancel",note="Нет")
    change(mod,"resolve",rev+6,decision="resume",note="Уточнить состав")
    assert all(not r["approved_at"] for r in cards(api,host,"active")[0]["members"])
    change(host,"confirm",rev+7)
    assert change(partner,"confirm",rev+8)["state"]=="completed"
    change(host,"credit",rev+9)
    assert api.get(URL+"/reputation",headers=partner).json()["total"]==20
    assert not api.get(public,headers=other).json()["items"]
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.reputation_events"))==1
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.collaboration_events WHERE action='resolve'"))==1
        assert not db.scalar(text("""SELECT has_column_privilege('zrd_runtime',
            'zrd_extensions.collaboration_projects','partner','UPDATE') OR
            has_table_privilege('zrd_runtime','zrd_extensions.collaboration_events','DELETE')"""))
    for headers in [partner,host]:
        result=api.post(URL+"/stats/report",headers=headers,json={"scope":"account","period":"7d"})
        assert result.status_code==200,result.text
        assert result.json()["total"]["completed"]==1


def test_visibility_listener_refused_old_revision_and_linked_post(api,engine):  # noqa:F811
    author,artist_id=artist(api,engine)
    who=login(api,LISTENER)
    other=login(api,GUEST)
    settings=ROOT+"/listener"
    def status(available,discover=True):
        response=api.put(settings,headers=who,json={"display_name":"Любитель","availability":available,
                                                   "discoverable":discover})
        assert response.status_code==200,response.text
        assert response.json()["availability"]==available
    status("closed")
    entry,=api.get(ROOT+"/people",params={"q":"Любитель"},headers=author).json()["items"]
    assert not entry["collaboration"] and entry["availability"]=="closed"
    target=entry["id"]
    assert target!=uid(engine,LISTENER) and len(target)==64
    assert api.post(PROJ,headers=author,json=proposal(target)).status_code==409
    status("paid",False)
    assert api.post(PROJ,headers=author,json=proposal(target)).status_code==404
    status("joint")
    post,_=create(api,author)
    key=post.rsplit("/",1)[-1]
    assert api.post(PROJ,headers=other,json=proposal(target,post=key)).status_code==404
    assert api.post(PROJ,headers=other,json=proposal(target,work=str(uuid4()))).status_code==404
    assert api.post(PROJ,headers=other,json=proposal(target,track=str(uuid4()))).status_code==404
    path=invite(api,who,proposal(artist_id,post=key))
    assert cards(api,author,"incoming")[0]["post_title"]=="Сборка альбома"
    assert api.patch(path,headers=author,json={"revision":1,"action":"decline"}).status_code==200
    assert not cards(api,author,"incoming") and cards(api,who,"archive")
    path=invite(api,author,proposal(target))
    assert api.patch(path,headers=author,json={"revision":1,"action":"withdraw"}).status_code==200
    assert cards(api,who,"archive")[0]["state"]=="withdrawn"


def test_pair_credit_limit_is_prospective_and_a_copied_work_never_counts_twice(api,engine):  # noqa:F811
    partner,artist_id=artist(api,engine)
    author=login(api,LISTENER)
    owner=login(api)
    def finish(title):
        path=invite(api,author,proposal(artist_id,title=title))
        assert api.patch(path,headers=partner,json={"revision":1,"action":"accept"}).status_code==200
        _,row=complete_collaboration(api,author,partner)
        return lambda:api.patch(path,headers=author,json={"revision":row["revision"],"action":"credit"})
    assert finish("Снег")().status_code==200
    replay=finish("Снег")
    assert replay().status_code==409
    another=finish("Солнце")
    assert another().status_code==429
    config=URL+"/admin/config"
    old=api.get(config,headers=owner).json()
    updated={"expected_revision":old["revision"],"reason":"Два разных проекта",
             "patch":{"community.daily_pair_credits":2}}
    assert api.patch(config,headers=author,json=updated).status_code==403
    assert api.patch(config,headers=owner,json=updated).status_code==200
    assert another().status_code==200
    assert replay().status_code==409
    assert api.get(URL+"/reputation",headers=partner).json()["total"]==40
