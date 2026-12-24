"""Station isolation for two real uploaded MP3 versions under the PostgreSQL test role."""
from unittest.mock import Mock

from sqlalchemy import text

from services.api import station_catalog
from services.radio import live as radio
from services.radio.station_preflight import inventory
from tests.test_api import URL, login
from tests.test_live_rotation import _flag
from tests.test_live_uploads import AUTHOR, BOT, CHANNEL, _draft, _review, _submit, icecast, live, mp3  # noqa: F401
from tests.test_studio import meta, studio  # noqa: F401

SEL = URL+"/radio/selection"
RELEASE = URL+"/radio/release"


def test_mixed_catalog_and_private_filters(studio,engine,mp3,monkeypatch):  # noqa: F811
    api = studio.api
    owner, author = login(api), login(api,AUTHOR)
    monkeypatch.setattr(radio,"redis",Mock(return_value=False))
    versions = []
    for i in (0,1):
        ticket = _draft(api,author,details=meta(released=bool(i),instrumental=not i,
                        release_date="2024-01-10" if i else None,lyricist="Человек" if i else None))
        response = _submit(api,author,ticket,mp3[i])
        assert response.status_code == 200,response.text
        versions.append(response.json()["track_version_id"])
        assert _review(api,owner,ticket).status_code==200
    demo, release = versions
    result = inventory(engine,BOT,CHANNEL)
    assert result["tracks"]=={"main":1,"release":1,"ai":0}
    assert {"ai_empty","release_reader","ai_reader"} <= set(result["blockers"])
    unreachable = inventory(engine,BOT,CHANNEL-1)
    assert unreachable["tracks"]=={"main":0,"release":0,"ai":0}
    assert "main_empty" in unreachable["blockers"]
    monkeypatch.setenv("ZRD_SPLIT_STATIONS","1")
    for weighted in [False,True]:
        if weighted:
            assert _flag(api,owner).status_code==200
        with engine.begin() as db:
            for key, version in (("main",demo),("release",release)):
                assert station_catalog.count(db,key)==1
                assert radio.select_track(db,BOT,CHANNEL,station=key)[0].version==version
            assert station_catalog.count(db,"ai")==0
    for headers,station,version in [(author,"main",demo),(owner,"release",release)]:
        filters = {"station":station,"genres":["Неизвестно","Electronic"],"styles":["Инди"],
                   "keywords":["Dream","Неизвестно"],"instrumental":station=="main"}
        if station=="release":
            filters["year"] = 2024
        result = api.post(SEL,headers=headers,json={"filters":filters})
        assert result.status_code==200,result.text
        assert [r["id"] for r in result.json()["items"]]==[version]
        assert api.post(SEL,headers=headers,json={"filters":dict(filters,keywords=["Только другое"]),
                                                   "offset":32}).json()["total"]==0
    for headers, station in [(author,"main"),(owner,"release")]:
        pref = api.get(URL+"/radio/preferences",headers=headers)
        assert pref.status_code==200,pref.text
        assert pref.json()["filters"]["station"]==station and "Dream" in pref.json()["keywords"]
    assert api.get(URL+"/radio/personal/main/"+release).status_code==404
    assert api.get(URL+"/radio/personal/release/"+demo).status_code==404
    assert api.get(URL+"/radio/personal/main/"+demo,headers={"Range":"bytes=0-1023"}).status_code==206
    for filters in ({"year":1},{"year":"2024"},{"instrumental":1},{"station":"unknown"},
                    {"station":"release","ai":True},{"genres":["Рок","рок"]}):
        assert api.post(SEL,headers=owner,json={"filters":filters}).status_code==422


def test_release_is_not_exposed_before_main_split(studio,engine,icecast):  # noqa: F811
    api = studio.api
    assert api.get(RELEASE+"/stream").status_code==401
    user = login(api)
    assert api.get(RELEASE+"/stream").status_code==403
    assert api.put(URL+"/community/listener",headers=user,json={"display_name":"Слушатель"}).is_success
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.publication_readers VALUES('release','release3',3,clock_timestamp())
        """))
    assert not api.get(RELEASE,headers=user).json()["ready"]
    assert api.get(RELEASE+"/stream").status_code==503
    icecast.assert_not_called()
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.publication_readers VALUES('main-split','main3',3,clock_timestamp())
        """))
    current = api.get(RELEASE,headers=user).json()
    assert current["ready"] and current["eligible"]==0 and not current["active"]
