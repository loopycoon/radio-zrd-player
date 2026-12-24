"""One shared hand-picked collection, separate from chart scores and track metadata."""
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text

from tests.test_api import URL, login
from tests.test_community import LISTENER, GUEST, artist, api  # noqa: F401
from tests.test_library import seed
from tests.test_charts import air, event

TOP=URL+"/music/editorial"


def test_editorial_shared_revision_and_visibility(api,engine):  # noqa: F811
    author,user=artist(api,engine)
    owner,reader=login(api),login(api,LISTENER)
    tracks=[seed(engine,user) for _ in range(12)]

    def add(index,headers=owner,**extra):
        return api.post(TOP,headers=headers,json={"action":"add","version":tracks[index][1],**extra})

    assert api.get(TOP).status_code==401
    for headers in (author,reader):
        assert add(0,headers).status_code==403
    assert api.get(TOP,headers=reader).json()=={"revision":0,"items":[]}
    with ThreadPoolExecutor(3) as pool:
        assert sorted(pool.map(lambda _:add(0).json()["result"],range(3)))==["add","present","present"]
    for index in range(1,10):
        assert add(index).json()["revision"]==index+1
    state=add(10).json()
    assert state["result"]=="choose_replacement" and state["revision"]==10
    assert len(state["items"])==10
    assert add(10,replace=tracks[0][0]).status_code==409
    assert add(10,revision=10,replace=tracks[0][0]).json()["items"][0]["track_id"]==tracks[10][0]
    assert add(11,revision=10,replace=tracks[1][0]).status_code==409
    move=dict(action="move",revision=11,track=tracks[2][0],position=1)
    assert api.post(TOP,headers=reader,json=move).status_code==403
    assert api.post(TOP,headers=owner,json=move).json()["revision"]==12
    assert api.post(TOP,headers=owner,json=move).status_code==409
    assert api.get(TOP,headers=reader).json()["items"][0]["track_id"]==tracks[2][0]
    with engine.begin() as db:
        db.execute(text("UPDATE tracks SET visible=false WHERE id=:id"),{"id":tracks[2][0]})
        db.execute(text("UPDATE track_versions SET withdrawn_at=now() WHERE track_id=:id"),{"id":tracks[10][0]})
        db.execute(text("UPDATE track_versions SET approved_at=NULL WHERE track_id=:id"),{"id":tracks[11][0]})
    assert add(2).status_code==add(10).status_code==add(11).status_code==404
    assert len(api.get(TOP,headers=author).json()["items"])==8
    remove={"action":"remove","track":tracks[1][0],"revision":12}
    assert len(api.post(TOP,headers=owner,json=remove).json()["items"])==7
    with engine.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.editorial"))==13
        assert db.scalar(text("SELECT count(*) FROM audit_log WHERE action LIKE 'editorial.%'"))==13
        assert db.scalar(text("SELECT count(*) FROM tracks WHERE owner_id=:uid"),{"uid":user})==12


def test_editorial_admin_not_moderator(api,engine):  # noqa: F811
    _,user=artist(api,engine)
    track,version=seed(engine,user)
    login(api,GUEST)
    for role,status in (("moderator",403),("admin",200)):
        with engine.begin() as db:
            db.execute(text("UPDATE users SET role=:role WHERE telegram_id=:id"),{"role":role,"id":GUEST})
        resp=api.post(TOP,headers=login(api,GUEST),json={"action":"add","version":version})
        assert resp.status_code==status
    assert resp.json()["items"][0]["track_id"]==track


def test_editorial_rating_never_changes_order(api,engine):  # noqa: F811
    _, author = artist(api,engine)
    owner, listener = login(api), login(api,LISTENER)
    first, second = (seed(engine,author) for _ in range(2))
    for _,version in (first,second):
        assert api.post(TOP,headers=owner,json={"action":"add","version":version}).status_code == 200
    with engine.begin() as db:
        stamp = db.scalar(text("SELECT now()"))
        voters = db.execute(text("""
            INSERT INTO users(telegram_id) SELECT generate_series(8510,8519) RETURNING id
        """)).scalars().all()
        for version, count in ((first[1],9),(second[1],10)):
            session = air(db,version,stamp)
            for voter in voters[:count]:
                event(db,voter,version,session,stamp)
    editorial = api.get(TOP,headers=listener).json()
    automatic = api.get(URL+"/charts",headers=listener,params={"leaders":"3"}).json()
    assert editorial["revision"] == 2
    assert [s["track_id"] for s in editorial["items"]] == [first[0],second[0]]
    assert editorial["items"][0]["score"] is None
    assert automatic["total"] == 1 and automatic["items"][0]["track_id"] == second[0]
    assert editorial["items"][1]["score"] == automatic["items"][0]["score"]
