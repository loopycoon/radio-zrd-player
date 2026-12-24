"""All decisions operate on isolated public records and their real visibility flags."""
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text

from tests.test_api import URL, login
from tests.test_community import api,artist,create,uid,GUEST,LISTENER  # noqa:F401
from tests.test_moments import setup_record
from tests.test_professional_platform import PAGE,profile,WORKS
from tests.test_work40 import entry,make_image

BASE=URL+"/materials/"


def rows(client,who,kind,scope="public"):
    r=client.get(BASE+kind,headers=who,params={"scope":scope})
    assert r.status_code==200,r.text
    assert "no-store" in r.headers["cache-control"]
    return r.json()["items"]


def act(client,who,kind,row,action,expected=200,note="Нужно уточнить авторство"):
    data={"revision":row["revision"],"fingerprint":row["fingerprint"],"action":action,"note":note}
    r=client.post(BASE+kind+"/"+row["id"],headers=who,json=data)
    if expected is not None:
        assert r.status_code==expected,r.text
    return r


def test_claim_appeal_and_restore_have_independent_roles(api,engine):  # noqa:F811
    author,_=artist(api,engine)
    user,owner,mod=login(api,LISTENER),login(api),login(api,GUEST)
    with engine.begin() as db:
        db.execute(text("UPDATE users SET role='moderator' WHERE telegram_id=:t"),{"t":GUEST})
    path,_=create(api,author)
    create(api,author,visibility="private",title="Private")
    assert api.get(BASE+"post",headers=user,params={"scope":"public"}).status_code==403
    assert api.get(BASE+"playlist",headers=mod,params={"scope":"public"}).status_code==403
    row,=rows(api,mod,"post")
    assert path.endswith(row["id"]) and "owner_id" not in row
    act(api,user,"post",row,"hidden",403)
    act(api,mod,"post",row,"returned",422,note=" ")
    act(api,mod,"post",row,"taken",note="")
    act(api,mod,"post",row,"approved",409)
    act(api,mod,"post",rows(api,mod,"post")[0],"returned")
    mine,=rows(api,author,"post","mine")
    assert "resubmit" in mine["choices"] and mine["note"]
    act(api,author,"post",mine,"resubmit")
    row,=rows(api,mod,"post")
    with ThreadPoolExecutor(2) as pool:
        statuses=list(pool.map(lambda _:act(api,mod,"post",row,"trashed",None).status_code,range(2)))
    assert sorted(statuses)==[200,409]
    assert not rows(api,owner,"post")
    assert api.get(path+"/comments",headers=user).status_code==404
    mine,=rows(api,author,"post","mine")
    act(api,author,"post",mine,"appeal")
    item,=rows(api,owner,"post","bin")
    act(api,mod,"post",item,"restored",403)
    act(api,owner,"post",item,"restored")
    assert api.get(path+"/comments",headers=user).status_code==200
    history=BASE+"post/"+row["id"]
    assert api.get(history,headers=user).status_code==404
    assert len(api.get(history,headers=author).json()["items"])==6
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM audit_log WHERE action LIKE 'material.%'"))==6
        assert not db.scalar(text("SELECT has_table_privilege('zrd_runtime','zrd_extensions.material_decisions','DELETE')"))


def test_queue_follows_artist_banner_consent_and_ignores_private_drafts(api,engine):  # noqa:F811
    author,admin=login(api,LISTENER),login(api)
    with engine.begin() as db:
        cover=str(db.scalar(text("""
            INSERT INTO zrd_extensions.profile_artwork(owner_id,kind,state,bot_id,chat_id,message_id,
                file_id,file_unique_id,sha256,size_bytes,width,height)
            VALUES(:owner,'profile','ready',1,-10010,47,'sample','sample',repeat('4',64),110,100,50)
            RETURNING id
        """),{"owner":uid(engine,LISTENER)}))
    profile(api,author,"Гитарист",profile_cover=cover,public_cover=False)
    assert rows(api,admin,"artist")[0]["images"]==[]
    for action,public,visible in (("draft",True,False),("publish",True,True),("publish",False,False)):
        state=api.get(PAGE,headers=author).json()
        updated=api.put(PAGE,headers=author,json={"expected_revision":state["revision"],"action":action,
                        "form":{"public_cover":public,"profile_cover":cover}})
        assert updated.is_success,updated.text
        entry,=rows(api,admin,"artist")
        assert entry["images"]==([{"kind":"profile","id":cover}] if visible else [])


def test_moderators_can_open_only_current_public_illustrations(api,engine):  # noqa:F811
    author,person=artist(api,engine)
    admin=login(api)
    image=make_image(engine,person)
    with engine.begin() as db:
        unused=str(db.scalar(text("""
            INSERT INTO zrd_extensions.artwork(owner_id,kind,state,bot_id,chat_id,message_id,file_id,file_unique_id,
                 sha256,size_bytes,width,height)
            VALUES(:uid,'cover','ready',1,-10010,43,'other','other',repeat('1',64),100,12,12) RETURNING id
        """),{"uid":person}))
    path,_=create(api,author,image_id=image,rights_image=True)
    post,=rows(api,admin,"post")
    assert post["images"]==[{"kind":"project","id":path.rsplit("/",1)[1]}]
    assert image not in str(post)
    result=api.post(WORKS,headers=author,json=entry(public_work_url="https://example.org/art",
                    external_rights=True,gallery=[image],image_rights=True))
    assert result.is_success,result.text
    work,=rows(api,admin,"work")
    assert work["images"]==[{"kind":"cover","id":image}]
    assert unused not in str(work)
    with engine.begin() as db:
        playlist=db.scalar(text("""
            INSERT INTO zrd_extensions.playlists(owner_id,name,cover)
            VALUES (:uid,'Итоги',:image) RETURNING id
        """),{"uid":person,"image":image})
        db.execute(text("INSERT INTO zrd_extensions.playlist_visibility(playlist_id,is_public) VALUES (:id,true)"),
                   {"id":playlist})
    assert rows(api,admin,"playlist")[0]["images"]==[]
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.playlist_art_rights(playlist_id,revision,owner_id,artwork_id,sha256,terms)
            SELECT p.id,p.revision,p.owner_id,a.id,a.sha256,'playlist-public-cover-v1'
            FROM zrd_extensions.playlists p JOIN zrd_extensions.artwork a ON p.cover=a.id WHERE p.id=:id
        """),{"id":playlist})
    shared,=rows(api,admin,"playlist")
    assert shared["images"]==[{"kind":"cover","id":image}]
    for kind,item in (("post",post),("work",work),("playlist",shared)):
        act(api,admin,kind,item,"hidden")
        assert not rows(api,admin,kind)
        assert rows(api,admin,kind,"bin")[0]["images"]==[]
        assert rows(api,author,kind,"mine")[0]["images"]==[]


def test_work_playlist_artist_comment_and_moment_visibility(api,engine):  # noqa:F811
    author,listener,payload=setup_record(api,engine)
    owner=login(api)
    pro=login(api,42911)
    profile(api,pro,"Гитарист")
    path,_=create(api,author)
    assert api.post(path+"/comments",headers=listener,json={"request_id":payload["request_id"],"body":"Обсуждаем запись"}).is_success
    assert api.post(URL+"/moments/take-1/items",headers=listener,json=payload).is_success
    work=api.post(WORKS,headers=pro,json=entry(public_work_url="https://example.org/new",external_rights=True))
    assert work.is_success,work.text
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.playlist_visibility(playlist_id,is_public)
            SELECT id,true FROM zrd_extensions.playlists WHERE owner_id=:owner
        """),{"owner":uid(engine,LISTENER)})
        key=db.scalar(text("INSERT INTO zrd_extensions.playlists(owner_id,name) VALUES (:uid,'Test') RETURNING id"),
                      {"uid":uid(engine,LISTENER)})
        db.execute(text("INSERT INTO zrd_extensions.playlist_visibility(playlist_id,is_public) VALUES (:id,true)"),{"id":key})
    for kind in ("comment","moment","playlist","work","artist"):
        row,=rows(api,owner,kind)
        assert row["images"]==[]
        act(api,owner,kind,row,"hidden")
        assert not rows(api,owner,kind)
        hidden,=rows(api,owner,kind,"bin")
        if kind=="playlist":
            with engine.connect() as db:
                revision=db.scalar(text("SELECT revision FROM zrd_extensions.playlists WHERE id=:key"),{"key":key})
            attempt=api.put(URL+"/music/library/playlists/"+str(key),headers=listener,json={
                "action":"edit","name":"Private","expected_revision":revision,"cover":None,"public":False})
            assert attempt.status_code==409 and attempt.json()["error"]["code"]=="moderated_material",attempt.text
            assert rows(api,owner,"playlist","bin")==[hidden]
        if kind=="artist":
            page=api.get(PAGE,headers=pro).json()
            assert api.put(PAGE,headers=pro,json={"expected_revision":page["revision"],"action":"show"}).status_code==409
        act(api,owner,kind,hidden,"restored")
        assert rows(api,owner,kind)[0]["id"]==row["id"]
