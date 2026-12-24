"""Role boundaries, real PostgreSQL aggregations and actual grouped distinct counts."""
from base64 import b64decode
from datetime import date, datetime
from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile

from sqlalchemy import text

from services.api.analytics import Report, ZONE, _calendar
from tests.test_api import URL, login
from tests.test_community import api, LISTENER, ARTIST, uid  # noqa: F401
from tests.test_moments import setup_record

REPORT=URL+"/stats/report"
EVENT=URL+"/stats/observe"


def test_catalogue_duration_counts_each_recording_once_and_preserves_unknown_origin(api,engine):  # noqa: F811
    artist,listener,_=setup_record(api,engine)
    owner=login(api)
    now=api.post(REPORT,headers=artist,json={}).json()["now"]
    assert now["Музыка, сек"] is None and now["Без декларации ИИ, сек"] is None
    assert now["С ИИ, сек"]==now["Релизы без ИИ, сек"]==now["Демки без ИИ, сек"]==0
    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET withdrawn_at=now() WHERE track_version_id='take-2'"))
        db.execute(text("UPDATE track_versions SET broadcast_allowed=false WHERE track_version_id='take-1'"))
    now=api.post(REPORT,headers=artist,json={}).json()["now"]
    assert now["Без декларации ИИ, сек"]==now["Музыка, сек"]==165.7
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.track_ai(upload_id,track_version_id,used_ai,requested_broadcast)
            SELECT upload_id,track_version_id,true,false FROM live_uploads WHERE track_version_id='take-1'
        """))
    for headers,query in [(artist,{}),(owner,{"scope":"global"})]:
        now=api.post(REPORT,headers=headers,json=query).json()["now"]
        assert now["С ИИ, сек"]==now["Музыка, сек"]==165.7
        assert now["Демки без ИИ, сек"]==now["Релизы без ИИ, сек"]==now["Без декларации ИИ, сек"]==0
    assert api.post(REPORT,headers=listener,json={}).json()["now"]["Музыка, сек"]==0


def test_playback_from_air_including_an_ai_only_recording(api,engine):  # noqa: F811
    _,listener,_=setup_record(api,engine)
    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET broadcast_allowed=false WHERE track_version_id='take-1'"))
        db.execute(text("""
            INSERT INTO zrd_extensions.track_ai(upload_id,track_version_id,used_ai,requested_broadcast)
            SELECT upload_id,track_version_id,true,true FROM live_uploads WHERE track_version_id='take-1'
        """))
        db.execute(text("""
            INSERT INTO playback_sessions(playback_session_id,track_version_id,station_id,sequence)
            VALUES(gen_random_uuid(),'take-1','ai',1)
        """))
        aired=str(db.scalar(text("SELECT playback_session_id FROM playback_sessions WHERE station_id='ai'")))
    payload={"event":"play","version":"take-1","airing":aired}
    assert api.post(EVENT,headers=listener,json={**payload,"position_ms":0}).status_code==204
    with engine.begin() as db:
        db.execute(text("""
            UPDATE zrd_extensions.stats_plays
            SET opened=opened-interval '15 seconds',seen=seen-interval '15 seconds'
        """))
    assert api.post(EVENT,headers=listener,json={**payload,"position_ms":15100}).status_code==204
    assert api.get(URL+"/stats/radio",headers=listener).json()["stations"]==[{"station":"ai","listeners":1}]
    with engine.begin() as db:
        db.execute(text("UPDATE zrd_extensions.track_ai SET requested_broadcast=false"))
        db.execute(text("""
            UPDATE zrd_extensions.stats_plays
            SET opened=opened-interval '60 seconds',seen=seen-interval '60 seconds'
        """))
    assert api.post(EVENT,headers=listener,json={**payload,"position_ms":31000}).status_code==204
    assert api.get(URL+"/stats/radio",headers=listener).json()["stations"]==[]
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.stats_plays"))==1


def test_roles_period_and_timeline(api,engine):  # noqa: F811
    artist,listener,data=setup_record(api,engine)
    owner=login(api)
    target=uid(engine,ARTIST)
    by_track={"scope":"track","target":data["track_id"]}
    assert api.post(REPORT,json={}).status_code==401
    assert api.post(REPORT,headers=listener,json={"scope":"global"}).status_code==403
    assert api.post(REPORT,headers=listener,json=by_track).status_code==403
    assert api.post(REPORT,headers=listener,json={"target":target}).status_code==403
    assert api.post(REPORT,headers=listener,json={"target":target,"export":"csv"}).status_code==403
    assert api.post(EVENT,headers=listener,json={"event":"view","actor":target}).status_code==422
    action={"scope":"account","target":target,"event":"view"}
    for headers in (artist,listener,listener):
        assert api.post(EVENT,headers=headers,json=action).status_code==204
    assert api.post(URL+"/moments/take-1/items",headers=listener,json=data).status_code==200
    result=api.post(REPORT,headers=artist,json={"period":"today"})
    assert result.status_code==200,result.text[:100]
    assert result.json()["total"]["visitors"]==1 and result.json()["total"]["view"]==1
    assert result.json()["total"]["comments"]==1
    assert result.json()["total"]["plays"]==0
    assert len(result.json()["points"])==24
    assert uid(engine,LISTENER) not in result.text
    track=api.post(REPORT,headers=artist,json=by_track).json()
    assert track["timeline"]==[{"second":83,"version":1,"comments":1,"emoji":0}]
    assert track["total"]["aired"]==2
    platform=api.post(REPORT,headers=owner,json={"scope":"global","compare":True}).json()
    assert platform["total"]["visits"]==3
    assert platform["total"]["uploads"]==1 and platform["total"]["approved"]==1
    assert platform["previous"]["visits"] is None
    assert platform["total"]["plays"]==0 and platform["total"]["radio"]==0
    assert "telegram" not in str(platform)


def test_distinct_and_runtime_rights(api,engine):  # noqa: F811
    owner=login(api)
    with engine.begin() as db:
        db.execute(text("""
            UPDATE zrd_extensions.stats_origin SET started_at=now()-interval '16 days';
            INSERT INTO zrd_extensions.stats_visits(actor,opened,seen)
            SELECT id,now()-interval '2 days',now()-interval '2 days' FROM users WHERE role='owner'
        """))
        assert db.scalar(text("""SELECT has_table_privilege('zrd_runtime','zrd_extensions.stats_plays','SELECT')
             AND NOT has_table_privilege('zrd_runtime','zrd_extensions.stats_plays','DELETE')"""))
    report=api.post(REPORT,headers=owner,json={"scope":"global","period":"15d","compare":True}).json()
    assert report["total"]["unique"]==1 and report["total"]["visits"]==2
    assert report["total"]["returning"]==1 and sum(p["unique"] for p in report["points"])==2
    assert report["previous"]["unique"]==0
    day=api.post(REPORT,headers=owner,json={"scope":"global","period":"day","start":"2000-01-01"}).json()
    assert day["total"]["unique"] is None and day["total"]["uploads"] is None


def test_calendar():
    now=datetime(2026,12,15,11,30,tzinfo=ZONE)
    for p in ("today","yesterday","day","7d","15d","1m","3m","6m","1y","all","range"):
        current=_calendar(Report(period=p,start=date(2026,5,4),end=date(2026,6,4)),now,now)
        assert current["until"]<=now and all(t.tzinfo==ZONE for t in current["points"])
        if p in ("today","yesterday","day"):
            assert len(current["points"])==24


def test_exports_admin_restrictions_observations_and_audio(api,engine):  # noqa: F811
    artist,listener,data=setup_record(api,engine)
    target=uid(engine,ARTIST)
    by_track={"scope":"track","target":data["track_id"]}
    assert api.post(REPORT,headers=listener,json={**by_track,"export":"xlsx"}).status_code==403
    assert api.post(REPORT,headers=artist,json={"period":"range","start":"2026-01-03","end":"2026-01-01"}).status_code==422
    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET preview_allowed=true,broadcast_allowed=true"))
        db.execute(text("""INSERT INTO zrd_extensions.track_favorites(user_id,track_id)
            VALUES(:user,:id)"""),{"user":uid(engine,LISTENER),"id":data["track_id"]})
        db.execute(text("""INSERT INTO zrd_extensions.community_follows(user_id,kind,subject)
            VALUES(:user,'artist',:id)"""),{"user":uid(engine,LISTENER),"id":target})
        db.execute(text("DELETE FROM zrd_extensions.community_follows WHERE subject=:id"),{"id":target})
    payload={"event":"play","position_ms":900,"version":"take-1","airing":data["playback_id"]}
    assert api.post(EVENT,headers=listener,json=payload).status_code==204
    assert api.post(EVENT,headers=listener,json={**payload,"position_ms":120000}).status_code==204
    assert api.post(REPORT,headers=artist,json=by_track).json()["total"]["plays"]==0
    with engine.begin() as db:
        db.execute(text("""
            UPDATE zrd_extensions.stats_plays
            SET opened=opened-interval '16 seconds',seen=seen-interval '16 seconds'
        """))
    assert api.post(EVENT,headers=listener,json={**payload,"position_ms":15900}).status_code==204
    own=api.post(REPORT,headers=artist,json={}).json()
    assert own["total"]["plays"]==1 and own["total"]["avg_s"]==15 and own["total"]["listeners"]==1
    assert own["total"]["favorite"]==1 and own["total"]["follow"]==own["total"]["unfollow"]==1
    assert own["now"]["Подписчики"]==0
    with engine.begin() as db:
        db.execute(text("UPDATE users SET role='admin' WHERE id=:u"),{"u":uid(engine,LISTENER)})
    response=api.post(REPORT,headers=listener,json={**by_track,"export":"csv"})
    assert "Прослушивания" in b64decode(response.json()["base64"]).decode("utf-8-sig")
    excel=api.post(REPORT,headers=listener,json={"scope":"global","export":"xlsx"})
    with ZipFile(BytesIO(b64decode(excel.json()["base64"]))) as book:
        assert not book.testzip()
        sheet=book.read("xl/worksheets/sheet1.xml")
        ElementTree.fromstring(sheet)
        assert "Уникальные пользователи" in sheet.decode() and target not in sheet.decode()
    assert api.post(REPORT,headers=listener,json={"target":target}).status_code==200
    with engine.begin() as db:
        db.execute(text("UPDATE users SET role='moderator' WHERE id=:u"),{"u":uid(engine,LISTENER)})
    assert api.post(REPORT,headers=listener,json={"target":target}).status_code==403
    assert api.post(REPORT,headers=listener,json={"scope":"global"}).status_code==403
