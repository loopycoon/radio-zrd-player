"""Exercise actual PostgreSQL publication, privacy and legacy music contracts."""

from datetime import date

from sqlalchemy import text

from tests.test_api import URL, login
from tests.test_charts import recording
from tests.test_community import ARTIST, LISTENER, ROOT, api, artist, uid  # noqa: F401
from tests.test_music import RELEASE

ME = URL + "/music/me"
PAGE = ME + "/page"
ARTISTS = URL + "/music/artists/"
LINKS = [
    {"label":"YouTube","url":"https://www.youtube.com/@demo"},
    {"label":"Яндекс Музыка","url":"https://music.yandex.ru/artist/123"},
    {"label":"YouTube Music","url":"https://music.youtube.com/channel/sample"},
    {"label":"VK Музыка","url":"https://vk.com/music/artist/sample"},
    {"label":"Букинг","url":"https://example.org/hidden","visible":False},
]


def change(client, auth, rev, op, fields=None, status=200):
    body = {"action":op,"expected_revision":rev}
    if fields is not None:
        body["form"] = fields
    response = client.put(PAGE,headers=auth,json=body)
    assert response.status_code == status, response.text
    return response.json()


def test_specialty_links_are_private_ordered_and_compatible(api, engine):  # noqa: F811
    author = login(api, ARTIST)
    reader = login(api, LISTENER)
    route = ARTISTS + uid(engine, ARTIST)
    artist, engineer = "Артист", "Звукорежиссёр"
    demo = {"label": "Сингл", "url": "https://example.org/song"}
    mix = {"label": "Сведение", "url": "https://example.org/mix"}
    hidden = {"label": "Черновик", "url": "https://example.org/private", "visible": False}
    form = {"name": "Имя", "specialties": [artist, engineer], "links": LINKS,
            "specialty_cards": [{"specialty": artist, "links": [demo, hidden]},
                                {"specialty": engineer, "links": [mix, demo]}]}
    for url in ["file:///tmp", "http://example.org", "https://name@host.org", "https://example.org/?token=x"]:
        bad = [{"specialty": artist, "links": [{"label": "Клип", "url": url}]}]
        change(api, author, 0, "preview", {**form, "specialty_cards": bad}, 422)
    for links in ([demo, demo], [{**demo, "visible": 1}], [{**demo, "label": ""}]):
        change(api, author, 0, "draft", {**form, "specialty_cards": [{"specialty": artist, "links": links}]}, 422)
    change(api, author, 0, "draft", form)
    loaded = api.get(PAGE, headers=author).json()["form"]
    assert loaded["specialty_cards"][0]["links"][1] == hidden
    assert demo["url"] not in api.get(route, headers=reader).text
    preview = change(api, author, 1, "preview", form)["form"]
    assert len(preview["specialty_cards"][0]["links"]) == 1
    assert hidden["url"] not in str(preview)
    legacy = {"specialties": [engineer, artist], "specialty_cards": [{"specialty": engineer}, {"specialty": artist}]}
    change(api, author, 1, "publish", legacy)
    page = api.get(route, headers=reader).json()["profile"]
    assert [entry["label"] for entry in page["links"]] == [entry["label"] for entry in LINKS[:-1]]
    assert [[entry["label"] for entry in card["links"]] for card in page["specialty_cards"]] == [
        ["Сведение", "Сингл"], ["Сингл"]]
    assert hidden["url"] not in str(page)
    legacy["specialty_cards"][0]["links"] = []
    change(api, author, 2, "publish", legacy)
    current = api.get(PAGE, headers=author).json()["form"]["specialty_cards"]
    assert current[0]["links"] == [] and current[1]["links"][1] == hidden


def test_publish_preview_anonymous_listener_and_link_privacy(api,engine):  # noqa: F811
    author = login(api, ARTIST)
    other = login(api, LISTENER)
    key = uid(engine, ARTIST)
    route = ARTISTS + key
    assert api.get(PAGE).status_code==401
    assert api.get(PAGE,headers=author).json()["revision"]==0
    change(api, author,0,"publish",{"name":"Песок"},422)
    for bad in ({"specialties":["DJ"]},{"started_year":date.today().year+1}, {"role":"admin"}, {"user_id":key},
                {"links":[{"url":"javascript:alert(0)","label":"Уроки"}]},
                {"links":[{"url":"https://music.youtube.com.example.org","label":"YouTube Music"}]}):
        change(api,author,0,"draft",bad,422)
    data = {"name":"Песок","genres":["Инди"],"subgenres":["Электроника"],"bio":"один\nдва",
            "specialties":["Композитор","Продюсер"],"started_year":2012,"collaboration":True,"links":LINKS}
    assert change(api,author,0,"draft",data)["has_draft"]
    assert api.get(PAGE,headers=other).json()["form"]["name"]==""
    assert "Песок" not in api.get(route,headers=other).text
    assert api.get(route+"?preview=true",headers=other).status_code==403
    assert api.get(ROOT+"/people",params={"q":"Песок"},headers=other).json()["items"]==[]
    with engine.connect() as db:
        assert not db.scalar(text("SELECT 1 FROM artist_profiles WHERE user_id=:k"),{"k":key})
    assert api.get(PAGE,headers=author).json()["form"]["started_year"]==2012
    assert len(change(api,author,1,"preview",data)["form"]["links"])==4
    assert change(api,author,1,"publish",data)["published"]
    change(api,author,1,"publish",{"name":"Дубль"},409)
    change(api,author,2,"draft",{"name":"Личный черновик"})
    public = api.get(route,headers=other)
    assert public.json()["name"]=="Песок" and public.json()["profile"]["city"] is None
    assert "черновик" not in public.text and "example.org" not in public.text
    assert "has_draft" not in public.json()["page"] and "revision" not in public.json()["page"]
    assert [x["label"] for x in public.json()["profile"]["links"]]==[x["label"] for x in LINKS[:4]]
    listed = api.get(ROOT+"/people",params={"q":"Песок","kind":"artist","collaboration":True},headers=other).json()
    assert len(listed["items"])==1 and listed["items"][0]["kind"]=="artist"
    assert change(api,author,3,"discard")["form"]["name"]=="Песок"
    assert change(api,author,4,"hide")["hidden"]
    assert api.get(route,headers=other).status_code==404
    assert "Песок" not in api.get(ROOT+"/people",headers=other).text
    assert api.put(ME+"/name",headers=author,json={"name":"дубль"}).status_code==409
    assert change(api,author,5,"show")["published"]
    assert api.get(route,headers=other).json()["profile"]["bio"]=="один\nдва"
    assert api.get(PAGE,headers=author).json()["form"]["links"][-1]["visible"] is False
    with engine.connect() as db:
        assert db.scalar(text("SELECT role FROM users WHERE id=:key"),{"key":key})=="user"


def test_legacy_page_counts_preview_pin_and_preserve_music(api,engine):  # noqa: F811
    author, key = artist(api,engine)
    viewer = login(api,LISTENER)
    route = ARTISTS + key + "?category=demos"
    with engine.begin() as db:
        first = recording(db,key,"one","Демо")
        recording(db,key,"two","Вторая",track=first,number=2)
        hidden = recording(db,key,"private","Закрытая",public=False)
        recording(db,key,"never","Не принята",approved=False)
        recording(db,key,"withdrawn","Отозвана",withdrawn=True)
    for visibility in [True,False]:
        assert api.post(URL+"/music/releases",headers=author,json={**RELEASE,"visible":visibility}).is_success
    assert api.get(PAGE,headers=author).json()["published"]
    assert change(api,author,0,"publish",{"influences":"Джаз"})["form"]["genres"]==["Электроника"]
    for auth,track,code in [(viewer,first,404),(author,hidden,404),(author,first,200)]:
        assert api.put(ME+"/pin",headers=auth,json={"track_id":str(track)}).status_code==code
    assert api.get(route,headers=author).json()["page"]["demo_count"]==2
    for auth,path in [(viewer,route),(author,ME+"?category=demos&preview=true")]:
        response = api.get(path,headers=auth)
        page = response.json()["page"]
        assert page["demo_count"]==page["release_count"]==1
        assert page["pinned"]["track_version_id"]=="two"
        assert "Закрытая" not in response.text and "Отозвана" not in response.text
        assert not response.json()["mine"]
    assert api.put(URL+"/music/tracks/"+str(first)+"/visibility",headers=author,json={"visible":False}).is_success
    assert not api.get(route,headers=viewer).json()["page"].get("pinned")
    assert api.put(URL+"/music/tracks/"+str(first)+"/visibility",headers=author,json={"visible":True}).is_success
    assert not api.get(route,headers=viewer).json()["page"].get("pinned")
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM track_versions"))==5
