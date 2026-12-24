"""Check actual sources, privacy and distinct counts for every card type and radio station."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from uuid import uuid4

from sqlalchemy import text

from services.api.analytics import _calendar, Report, ZONE
from tests.test_analytics import EVENT, REPORT
from tests.test_api import URL, login
from tests.test_community import ARTIST, LISTENER, api, uid, create  # noqa: F401
from tests.test_library import BASE
from tests.test_moments import setup_record
from tests.test_music import RELEASE, ROOT
from tests.test_professional_platform import WORKS
from tests.test_projects import invite, proposal


def test_card_sources_and_export_perimeters(api,engine):  # noqa: F811
    artist,listener,recording=setup_record(api,engine)
    owner=login(api)
    author=uid(engine,ARTIST)
    release=api.post(ROOT+"/releases",headers=artist,json=RELEASE).json()["id"]
    playlist=api.post(BASE+"/playlists",headers=artist,json={"name":"Сборник","public":True,
                      "tracks":[recording["track_id"]]}).json()["id"]
    post,_=create(api,artist,kind="collaboration",attrs={"direction":"offer","role":"Вокал"},
                  work_mode="remote",compensation="creative")
    work=api.post(WORKS,headers=artist,json={"title":"Песня","role":"Вокалист","description":"Запись",
                                                "rights":True,"placement":True}).json()["id"]
    invite(api,listener,proposal(author))
    for name,target in (("account",author),("post",post.rsplit("/",1)[1]),("track",recording["track_id"]),
                        ("release",release),("playlist",playlist),("work",work)):
        query={"scope":name,"target":target}
        for actor in (artist,listener,listener):
            assert api.post(EVENT,headers=actor,json={**query,"event":"view"}).status_code==204
        private=api.post(REPORT,headers=artist,json=query)
        assert private.status_code==200,private.text[:64]
        assert private.json()["total"]["visitors"]==private.json()["total"]["view"]==1
        assert uid(engine,LISTENER) not in private.text
        assert api.post(REPORT,headers=listener,json={**query,"export":"xlsx"}).status_code==403
        assert api.post(REPORT,headers=owner,json=query).status_code==200
    own=api.post(REPORT,headers=artist,json={}).json()["total"]
    for key in ("proposals","ad_views","posts_seen","works","track_views","playlist_views","release_views","view"):
        assert own[key]==1,key
    assert api.post(REPORT,headers=listener,json={}).json()["total"]["sent"]==1
    global_report=api.post(REPORT,headers=owner,json={"scope":"global"}).json()
    assert global_report["now"]["Композиции"]==1
    assert global_report["total"]["uploads"]==1


def test_listener_and_station_breakdowns_without_duplicate_observations(api,engine):  # noqa: F811
    artist,user,data=setup_record(api,engine)
    owner=login(api)
    view={"event":"view","scope":"track","target":data["track_id"]}
    with ThreadPoolExecutor(3) as pool:
        statuses=list(pool.map(lambda _:api.post(EVENT,headers=user,json=view).status_code,range(3)))
    assert statuses==[204]*3
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.stats_plays(actor,version_id,airing,station,opened,seen,point_ms,heard_ms)
            SELECT :actor,'take-1',gen_random_uuid(),station,now()-ago,now()-ago+interval '5 seconds',5000,5000
            FROM (VALUES ('main',interval '19 seconds'),('main',interval '13 seconds'),
                         ('ai',interval '7 seconds')) history(station,ago)
        """),{"actor":uid(engine,LISTENER)})
    assert api.get(URL+"/stats/radio",headers=artist).json()["stations"]==[{"station":"ai","listeners":1}]
    report=api.post(REPORT,headers=owner,json={"scope":"global"}).json()
    details=report["details"]
    assert details["Слушатели по станциям"]["Общий эфир"]==1
    assert details["Запуски по станциям"]["Общий эфир"]==2
    assert details["Среднее прослушивание по станциям, с"]["Общий эфир"]==5
    assert details["Слушают сейчас"]=={"Общий эфир":0,"Релизы":0,"ИИ":1}
    assert report["total"]["radio_users"]==1 and report["total"]["radio"]==3
    before=api.post(REPORT,headers=owner,json={"scope":"global","period":"day","start":"2010-01-01"}).json()
    assert before["details"]["Запуски по станциям"]["Общий эфир"] is None
    request={"station_id":"first","sequence":1,"track_version_id":"take-1","selection":"cursor",
             "playback_session_id":data["playback_id"],"request_id":str(uuid4()),"comment":"Хороший тембр",
             "value":None,"position_ms":95000}
    assert api.post(URL+"/feedback",headers=user,json=request).status_code==200
    track=api.post(REPORT,headers=artist,json={"scope":"track","target":data["track_id"]}).json()
    assert track["timeline"]==[{"second":95,"version":1,"comments":1,"emoji":0}]
    assert track["total"]["view"]==1


def test_main_split_does_not_relabel_previous_listens(api,engine):  # noqa: F811
    _,user,_=setup_record(api,engine)
    owner=login(api)
    for seq in (1,2):
        with engine.begin() as db:
            if seq==2:
                db.execute(text("""
                    INSERT INTO zrd_extensions.publication_readers(station_id,generation,contract,ready_at)
                    VALUES('main-split','isolated-test',3,clock_timestamp())
                """))
            db.execute(text("UPDATE track_versions SET broadcast_allowed=true WHERE track_version_id='take-1'"))
            aired=db.scalar(text("""
                INSERT INTO playback_sessions(playback_session_id,track_version_id,station_id,sequence)
                VALUES(gen_random_uuid(),'take-1','main',:seq) RETURNING playback_session_id
            """),{"seq":seq})
        body={"event":"play","version":"take-1","airing":str(aired)}
        assert api.post(EVENT,headers=user,json={**body,"position_ms":0}).status_code==204
        with engine.begin() as db:
            db.execute(text("""
                UPDATE zrd_extensions.stats_plays SET opened=opened-interval '5 seconds',
                    seen=seen-interval '5 seconds' WHERE airing=:aired
            """),{"aired":aired})
        assert api.post(EVENT,headers=user,json={**body,"position_ms":5000}).status_code==204
        if seq==1:
            with engine.begin() as db:
                db.execute(text("""
                    UPDATE zrd_extensions.stats_plays SET opened=opened-interval '50 seconds',
                        seen=seen-interval '50 seconds'
                """))
    assert api.get(URL+"/stats/radio",headers=user).json()["stations"]==[{"station":"main","listeners":1}]
    history=api.get(URL+"/history/listens",headers=user).json()["items"]
    assert [item["station"] for item in history]==["main","main"]
    for expired in (False,True):
        if expired:
            with engine.begin() as db:
                db.execute(text("UPDATE zrd_extensions.publication_readers SET ready_at=now()-interval '1 hour'"))
        report=api.post(REPORT,headers=owner,json={"scope":"global"}).json()
        assert report["total"]["radio_users"]==1 and report["total"]["radio"]==2
        details=report["details"]
        for key in ("Запуски по станциям","Пик за минуту","Слушатели по станциям"):
            assert details[key]["Общий эфир"]==details[key]["Демки"]==1
        assert details["Слушают сейчас"]["Демки"]==1


def test_izhevsk_intervals_cover_leap_day_and_short_month():
    now=datetime(2024,3,30,18,41,tzinfo=ZONE)
    first=datetime(2023,6,1,tzinfo=ZONE)
    for period in ("today","yesterday","day","7d","15d","1m","3m","6m","1y","all","range"):
        result=_calendar(Report(period=period,compare=True,start="2024-02-29",end="2024-03-07"),now,first)
        assert result["points"][0]<=result["since"]<=result["until"]<=now
        assert all(p.utcoffset().total_seconds()==14400 for p in result["points"])
        if period!="all":
            assert result["prev_end"]-result["old"]==result["until"]-result["since"]
        if period=="day":
            assert len(result["points"])==24 and result["points"][0].date().isoformat()=="2024-02-29"
