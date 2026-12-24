from uuid import uuid4

from sqlalchemy import text

from services.api.feedback import register_airing
from services.api.studio_ops import author_check
from tests.test_api import login
from tests.test_charts import recording
from tests.test_community import ARTIST, LISTENER, api, artist  # noqa: F401


def test_airing_ownership_is_not_derived_from_artist_name(api, engine):  # noqa: F811
    _, uid = artist(api,engine)
    login(api,LISTENER)
    with engine.begin() as db:
        assert author_check(db,ARTIST)=={"matched_rows":0}
        track = recording(db,uid,"legacy","Дебют")
        register_airing(db,"main",1,uuid4(),"legacy",uid)
        register_airing(db,"main",2,uuid4(),"legacy",uid)
    with engine.begin() as db:
        result = author_check(db,ARTIST)
        assert result["mine"]==result["preview"]==result["inventory"]==1
        assert result["music_shortcut"] and not result["editable"]
        assert result["airings"]==2 and result["feedback_matches"]
        assert result["upload_matches"] is None
        assert result["track_matches"] and result["version_matches"]
        assert not any(value in str(result) for value in (uid,str(track),"legacy","Дебют"))
        assert not author_check(db,LISTENER)["track_matches"]
        db.execute(text("UPDATE tracks SET visible=false WHERE id=:id"), {"id":track})
        hidden = author_check(db,ARTIST)
        assert hidden["mine"]==1 and hidden["preview"]==0
        assert not author_check(db,LISTENER)["mine"]


def test_private_inventory_keeps_hidden_pending_denied_and_old_versions(api,engine):  # noqa: F811
    from tests.test_api import URL
    auth, uid = artist(api,engine)
    other = login(api,LISTENER)
    path = URL+"/music/me/tracks"
    with engine.begin() as db:
        track = recording(db,uid,"demo1","Черновое название")
        recording(db,uid,"demo2","Последняя версия",track=track,number=2)
        recording(db,uid,"private","Скрытая",public=False)
        recording(db,uid,"lost","Снятая",withdrawn=True)
        pending = recording(db,uid,"pending","Новая",approved=False)
        db.execute(text("""
            INSERT INTO live_uploads(request_id,owner_id,artist,title,genre,style,rights_music,rights_radio,
                status,track_id,track_version_id,reviewer_id,reviewed_at)
            VALUES(gen_random_uuid(),:uid,'Тест','Новая','Рок','Инди',true,true,
                'rejected',:pending,'pending',:uid,now()),
                (gen_random_uuid(),:uid,'Тест','Личная','Рок','Инди',true,true,'draft',null,null,null,null)
        """), {"uid":uid,"pending":pending})
    assert api.get(path).status_code==401
    assert not api.get(path,headers=other).json()["items"]
    result = api.get(path,headers=auth)
    assert "no-store" in result.headers["cache-control"]
    items = result.json()["items"]
    assert len(items)==5
    song = next(i for i in items if i["id"]==str(track))
    assert [v["version_no"] for v in song["versions"]]==[2,1]
    assert song["versions"][0]["used_ai"] is None
    for state in ["approved","hidden","withdrawn","rejected","draft"]:
        page = api.get(path+"?state="+state,headers=auth).json()
        assert len(page["items"])==1
        assert page["items"][0]["versions"][0]["state"]==state
    assert not api.get(path+"?category=ai",headers=auth).json()["items"]
    assert not api.get(path+"?category=releases",headers=auth).json()["items"]
    public = api.get(URL+"/music/artists/"+str(uid)+"?category=demos",headers=other).json()
    assert len(public["demos"])==public["page"]["demo_count"]==1
    assert public["demos"][0]["track_version_id"]=="demo2"
    assert not public["mine"]
    with engine.begin() as db:
        db.execute(text("DELETE FROM zrd_extensions.artist_details WHERE user_id=:id"),{"id":uid})
    info = api.get(URL+"/professional/me",headers=auth).json()
    assert not info["active"] and info["has_music"]
    assert "has_music" not in api.get(URL+"/professional/me",headers=other).json()
    assert len(api.get(path,headers=auth).json()["items"])==5
    assert api.get(URL+"/studio/edits/demo2",headers=other).status_code==404
