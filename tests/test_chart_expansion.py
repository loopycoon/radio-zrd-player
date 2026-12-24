"""Real PostgreSQL authorization and independence of the new automatic charts."""
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text

from tests.test_api import URL,login
from tests.test_community import api,artist,complete_collaboration,LISTENER,GUEST,ROOT,uid  # noqa:F401
from tests.test_moments import setup_record
from tests.test_projects import invite,proposal
from tests.test_feedback_archive import send_air


def chart(api,headers,name,**kwargs):  # noqa:F811
    result=api.get(URL+"/charts",params={"kind":name,**kwargs},headers=headers)
    assert result.status_code==200,result.text
    return result.json()


def test_charts_protect_aggregates_and_keep_editorial_separate(api,engine):  # noqa:F811
    artist_session,reader,source=setup_record(api,engine)
    send_air(api,reader,source,"Очень нравится финальная смена ритма, особенно на фоне этой мелодии.")
    assert api.post(URL+"/moments/take-1/items",headers=reader,json=source).status_code==200
    with engine.begin() as db:
        db.execute(text("INSERT INTO zrd_extensions.track_favorites(user_id,track_id) VALUES (:id,:t)"),
                   {"id":uid(engine,LISTENER),"t":source["track_id"]})
    for kind in ("favorites","discussed"):
        page=chart(api,artist_session,kind)
        row,=page["items"]
        assert row["track_id"]==str(source["track_id"]) and row["audience"]==1
        assert "user_id" not in row and "author" not in row and "voter_id" not in row
        assert not chart(api,artist_session,kind,genre="Absent")["items"]
    assert chart(api,reader,"debut")["items"]
    for kind in ("demos","releases","ai"):
        assert not chart(api,reader,kind)["items"]
    assert api.get(URL+"/music/editorial",headers=reader).json()["revision"]==0
    with engine.begin() as db:
        db.execute(text("UPDATE tracks SET visible=false WHERE id=:id"),{"id":source["track_id"]})
    for kind in ("favorites","discussed","debut"):
        assert not chart(api,reader,kind)["items"]


def test_specialist_preview_consent_no_impact_on_reputation_and_conflict(api,engine):  # noqa:F811
    pro,handle=artist(api,engine)
    host,other,owner=login(api,LISTENER),login(api,GUEST),login(api)
    route=URL+"/charts/coefficients"
    assert api.get(route,headers=host).status_code==403
    assert api.get(route,headers=owner).json()["revision"]==0
    path=invite(api,host,proposal(handle))
    assert api.patch(path,headers=pro,json={"action":"accept","revision":1}).status_code==200
    path,row=complete_collaboration(api,host,pro)
    rev=row["revision"]
    def step(who,action,**fields):
        nonlocal rev
        r=api.patch(path,headers=who,json=dict(action=action,revision=rev,**fields))
        assert r.status_code==200,r.text
        rev=r.json()["revision"]
    step(host,"credit")
    step(host,"publish")
    assert not chart(api,other,"collaborations")["items"]
    proposal_data=dict(action="preview",revision=0,work_weight=3,partner_weight=5)
    def change(who,**fields):
        return api.post(route,headers=who,json={**proposal_data,**fields})
    assert change(other).status_code==403
    empty=change(owner).json()
    assert empty["affected"]==0
    step(pro,"publish")
    assert change(owner,action="approve",preview=empty["preview"]).status_code==409
    impact=change(owner).json()
    assert impact["affected"]==1 and impact["examples"][0]["after"]==8
    assert not chart(api,other,"specialists")["ranked"]
    assert change(owner,action="approve",preview=impact["preview"],work_weight=4).status_code==409
    with ThreadPoolExecutor(2) as pool:
        statuses=list(pool.map(lambda _:change(owner,action="approve",preview=impact["preview"]).status_code,range(2)))
    assert sorted(statuses)==[200,409]
    entry,=chart(api,other,"specialists")["items"]
    assert entry["id"]==handle and entry["score"]==8 and "author_id" not in entry
    assert api.get(URL+"/reputation",headers=pro).json()["total"]==20
    assert len(chart(api,other,"collaborations")["items"])==2
    for score,num in ((8,1),(9,0)):
        page=api.get(ROOT+"/people",headers=other,params={"specialist_score":score})
        assert page.status_code==200 and page.json()["total"]==num,page.text
    step(host,"dispute",note="Проверка результата")
    assert not chart(api,other,"specialists")["items"]
    assert not chart(api,other,"collaborations")["items"]
