"""Search, server preferences and community playlist boundaries."""
import json

from sqlalchemy import text

from tests.test_api import login
from tests.test_community import GUEST, LISTENER, api, artist, uid  # noqa: F401
from tests.test_library import BASE, seed
from tests.test_music import RELEASE, ROOT


def test_music_search_fields_and_private_city(api,engine):  # noqa: F811
    musician,owner = artist(api,engine)
    listener=login(api, LISTENER)
    song,version = seed(engine,owner)
    demo,dv = seed(engine,owner)
    ai,av = seed(engine,owner)
    with engine.begin() as db:
        city = db.scalar(text("""
            SELECT c.canonical_name FROM users u JOIN cities c ON c.id=u.city_id WHERE u.id=:owner
        """), {"owner":owner})
        assert city
        db.execute(text("UPDATE track_versions SET bpm=125,key='Am',title='Белый шум' WHERE track_id=:s"),
                   {"s":song})
        db.execute(text("""
            INSERT INTO live_uploads(request_id,owner_id,artist,title,genre,style,rights_music,rights_radio,
                status,reviewed_at,reviewer_id,duration_seconds,track_version_id,track_id)
            VALUES(gen_random_uuid(),:owner,'Звезда','Белый шум','Рок','Инди',true,true,
                'approved',clock_timestamp(),:owner,180,:version,:song)
        """), {"owner":owner,"version":version,"song":song})
        db.execute(text("""
            INSERT INTO zrd_extensions.upload_details(upload_id,details)
              SELECT upload_id,CAST(:details AS jsonb) FROM live_uploads WHERE track_id=:s
        """),{"s":song,"details":json.dumps(dict(genres=["Панк"],styles=["Альтернатива"],
               subgenres=["Гитарный рок"],tags=["Путешествие"],description="Рассвет над озером",
               instrumental=False,city="НЕ ПОКАЗЫВАТЬ",released=False))})
        db.execute(text("""
            INSERT INTO zrd_extensions.track_ai(upload_id,track_version_id,used_ai)
                VALUES(gen_random_uuid(),:v,true)
        """), {"v":av})
    body = dict(RELEASE, kind="album", title="Ночью в горах", release_date="2025-03-17",
                tracks=[{"title":"Белый шум","track_version_id":version},
                        {"title":"Электро","track_version_id":av}])
    saved=api.post(ROOT+"/releases",headers=musician,json=body)
    assert saved.is_success, saved.text

    def find(**filters):
        data=api.post(BASE+"/tracks",headers=listener,json={"source":"catalog",**filters})
        assert data.is_success,data.text
        return data.json()["items"]

    query=dict(artist="звез",title="Белый",album="горах",description="ОЗЕРО",
               genres=["Панк","Фолк"],styles=["Электро","альтернатива"],subgenres=["Гитарный рок"],
               keywords=["Дорога","путешествие"],minimum=124,maximum=125,key="am",year=2025,
               instrumental=False,station="release")
    row,=find(**query)
    assert row["city"] is None and row["track_id"]==song and row["category"]=="release"
    assert row["album"]=="Ночью в горах" and row["release_year"]=="2025"
    assert find(q="ОЗЕРО шум ПУТЕШЕСТВИЕ горах")[0]["track_id"]==song
    assert find(q="124–126 BPM")[0]["track_id"]==song
    assert find(station="main")[0]["track_id"]==demo
    assert find(station="ai")[0]["track_id"]==ai
    for incompatible in (dict(instrumental=True),dict(genres=["Фолк"]),dict(maximum=124),
                         dict(city=city),dict(city="НЕ ПОКАЗЫВАТЬ"),dict(key="G"),dict(year=2024)):
        assert not find(**{**query,**incompatible})
    with engine.begin() as db:
        db.execute(text("""
            UPDATE zrd_extensions.artist_details SET info=jsonb_set(info,'{public_city}','true'::jsonb)
            WHERE user_id=:owner
        """),{"owner":owner})
    assert find(city=city,**query)[0]["city"]==city
    with engine.begin() as db:
        db.execute(text("UPDATE releases SET visible=false WHERE owner_id=:owner"),{"owner":owner})
    assert not find(album="горах")
    assert not find(q="горах")
    assert len(find(station="main"))==2
    for bad in (dict(minimum=130,maximum=120),dict(instrumental=0),dict(station="other"),
                dict(year=10000),dict(keywords=["А"]*13)):
        assert api.post(BASE+"/tracks",headers=listener,json={"source":"catalog",**bad}).status_code==422


def test_search_preferences_are_account_private_and_separate_from_radio(api,engine):  # noqa: F811
    path=BASE+"/preferences"
    first,other=login(api,LISTENER),login(api,GUEST)
    assert api.get(path).status_code==401
    owner=uid(engine,LISTENER)
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.preferences(user_id,filters) VALUES (:owner,CAST(:f AS jsonb))
        """),{"owner":owner,"f":json.dumps({"station":"ai"})})
    filters={"q":"Дом","styles":["Инди","Гараж"],"instrumental":False,"station":"main"}
    assert api.put(path,headers=first,json=filters).is_success
    assert api.get(path,headers=first).json()["filters"]==filters
    assert api.get(path,headers=other).json()["filters"]=={}
    assert api.put(path,headers=first,json={}).is_success
    assert api.get(path,headers=first).json()["filters"]=={}
    with engine.connect() as db:
        assert db.scalar(text("SELECT filters FROM zrd_extensions.preferences WHERE user_id=:id"),
                         {"id":owner})=={"station":"ai"}


def test_community_playlists_list_only_explicitly_public(api,engine):  # noqa: F811
    mine,theirs=login(api,LISTENER),login(api,GUEST)
    path=BASE+"/community"
    assert api.get(path).status_code==401
    for public in [False,True]:
        result=api.post(BASE+"/playlists",headers=mine,
                        json={"public":public,"name":"Приватный" if not public else "Открытый"})
        assert result.is_success
    key=result.json()["id"]
    def visible():
        return api.get(path,headers=theirs).json()["items"]
    item,=visible()
    assert item["name"]=="Открытый" and item["id"]==key and not item["mine"]
    assert not api.get(path+"?offset=1",headers=theirs).json()["items"]
    assert api.put(BASE+"/playlists/"+key+"/save",headers=theirs,json={"saved":True}).is_success
    assert visible()[0]["saved"]
    assert api.put(BASE+"/playlists/"+key,headers=mine,json={
        "expected_revision":1,"action":"edit","name":"Закрытый","cover":None,"public":False}).is_success
    assert visible()==[]
    assert not api.get(BASE,headers=theirs).json()["saved"]
