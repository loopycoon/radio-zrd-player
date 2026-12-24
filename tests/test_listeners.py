"""Public identity, signed changes, opt-outs and full-directory filters on isolated accounts."""

from uuid import uuid4

from sqlalchemy import text

from services.worker.artwork import standard
from tests.test_api import URL, login
from tests.test_api import api as no_schema  # noqa: F401
from tests.test_community import ARTIST, GUEST, LISTENER, ROOT, api, artist, uid  # noqa: F401
from tests.test_directory import launch
from tests.test_live_uploads import live  # noqa: F401
from tests.test_studio import image, studio  # noqa: F401

OWN = ROOT + "/listener"
PUBLIC = OWN + "s/"
PEOPLE = ROOT + "/people"
PHOTO = "https://t.me/i/userpic/320/ABc_91-U.jpg"
LINKS = [{"label": "Сайт", "url": "https://example.org/test"}]


def find(client, viewer, **params):
    response = client.get(PEOPLE, params=params, headers=viewer)
    assert response.status_code == 200, response.text
    return response.json()


def change(client, who, **data):
    response = client.put(OWN, headers=who, json=data)
    assert response.status_code == 200, response.text
    return response.json()


def test_listener_name_and_logged_out_privacy(api, engine):  # noqa: F811
    assert api.get(OWN).status_code == 401
    observer = login(api, GUEST)
    me = login(api, LISTENER, city=False)
    assert api.get(OWN, headers=me).status_code == 403
    assert find(api, observer)["total"] == 1
    me = login(api, LISTENER)
    launch(api, LISTENER, first_name="Ёлка", last_name="Ветра", username="Sunny21", photo_url=PHOTO)
    self_view = api.get(OWN, headers=me).json()
    assert self_view["name"] == "Ёлка Ветра" and self_view["telegram"]["photo_url"] == PHOTO
    account = uid(engine, LISTENER)
    assert account not in str(self_view)
    assert not find(api, observer, q="ёлка")["total"]
    assert not find(api, observer, q="@Sunny")["total"]
    assert not find(api, observer, city=self_view["city"])["total"]
    assert not find(api, observer, kind="artist")["total"]
    update = change(api, me, public_name=True, public_username=True, public_photo=True,
                    links=LINKS, public_city=True)
    card, = find(api, observer, kind="listener", q="ёЛКА ВеТра", city=update["city"])["items"]
    assert find(api, observer, q="@suNNy")["items"] == [card]
    assert find(api, observer, q="sunny21")["items"] == [card]
    assert card["username"] == "Sunny21" and card["photo_url"] == PHOTO
    assert card["name"] == "Ёлка Ветра" and card["kind"] == "listener"
    assert len(card["id"]) == 64 and account not in str(card)
    assert {"telegram_id","id_user","user_id","checked_at","role","membership","telegram",
            "activity","last_login_at","membership_confirmed"}.isdisjoint(card)
    public = PUBLIC + card["id"]
    assert api.get(public).status_code == 401
    assert api.get(PUBLIC + account, headers=observer).status_code == 404
    assert api.get(public, headers=observer).json()["links"] == []
    assert api.put(public, headers=observer, json={"display_name":"Stolen"}).status_code == 405
    for forged in ({"user_id":account}, {"username":"Fake"}, {"telegram":{"first_name":"Forged"}},
                   {"photo_url":PHOTO}, {"role":"admin"}, {"avatar":str(uuid4())},
                   {"links":[{"url":"http://invalid.example","label":"URL"}]}):
        assert api.put(OWN, headers=observer, json=forged).status_code == 422
    change(api, me, display_name="Полдень", public_links=True)
    launch(api, LISTENER, first_name="Новое", photo_url="https://t.me.evil.example/i/userpic/320/a.jpg")
    changed = api.get(public, headers=observer).json()
    assert changed["name"] == "Полдень" and not changed["photo_url"] and not changed["username"]
    assert changed["links"] == LINKS
    assert not find(api, observer, q="Новое")["total"]
    assert not find(api, observer, q="@sunny")["total"]
    assert change(api, me, display_name="")["name"] == "Новое"
    assert api.get(public, headers=observer).json()["name"] == "Новое"
    change(api, me, discoverable=False)
    assert not find(api, observer, q="Новое")["total"]
    assert api.get(public, headers=observer).status_code == 404
    assert api.get(OWN, headers=me).json()["links"] == LINKS
    with engine.connect() as db:
        assert not db.scalar(text("SELECT count(*) FROM artist_profiles"))


def test_legacy_accounts_directory_pagination_no_fake_artists(api, engine):  # noqa: F811
    viewer = login(api, LISTENER)
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO users(telegram_id,city_id) SELECT 98000+n,(SELECT city_id FROM users WHERE city_id IS NOT NULL LIMIT 1)
            FROM generate_series(1,35) n
        """))
    first = find(api, viewer, kind="listener")
    second = find(api, viewer, kind="listener", offset=first["next"])
    assert first["total"] == second["total"] == 36 and second["next"] is None
    assert len(first["items"]) == 30 and len(second["items"]) == 6
    assert len({item["id"] for item in first["items"] + second["items"]}) == 36
    assert all(item["name"] == "Слушатель" and not item["photo_url"] for item in second["items"])
    assert find(api, viewer, offset=90)["total"] == 36
    # UUID order can put the viewer on either page. We need two different namesakes.
    target = next(item for item in second["items"] if not item["mine"])
    with engine.begin() as db:
        subject = db.scalar(text("""
            SELECT telegram_id FROM users WHERE encode(sha256(uuid_send(id)),'hex')=:handle
        """), {"handle": target["id"]})
    assert subject is not None and subject != LISTENER
    named = login(api, subject)
    change(api, named, display_name="Дальний свет")
    change(api, viewer, display_name="Дальний свет")
    names = find(api, viewer, q="сВЕТ")
    assert names["total"] == 2 and target["id"] in {r["id"] for r in names["items"]}
    assert api.get(PUBLIC + target["id"], headers=viewer).json()["name"] == "Дальний свет"
    change(api, named, discoverable=False)
    assert find(api, viewer, q="Свет")["total"] == 1


def test_artist_takes_precedence_and_drafts_are_private(api, engine):  # noqa: F811
    member, artist_id = artist(api, engine)
    viewer = login(api, LISTENER)
    change(api, member, display_name="Личное имя", public_city=True, public_photo=True)
    launch(api, ARTIST, first_name="Новое", username="Legacy", photo_url=PHOTO)
    people = find(api, viewer)
    assert people["total"] == 2 and find(api, viewer, kind="listener")["total"] == 1
    original, = find(api, viewer, kind="artist")["items"]
    assert original["id"] == artist_id and original["name"] == "Северный дуэт"
    assert not original["photo_url"] and not original["city"]
    assert not find(api, viewer, q="Личное")["total"]
    assert not find(api, viewer, q="Новое")["total"]
    route = URL + "/music/me/page"
    form = {"name":"Летний дуэт","genres":["Поп"],"skills":["Сведение"],
            "specialties":["Вокалист"],"subgenres":["Диско"],"collaboration":True,"formats":["remote"]}
    assert api.put(route, headers=member, json={"action":"draft","expected_revision":0, "form":form}).status_code == 200
    assert not find(api, viewer, q="Летний")["total"] and not find(api, viewer, skill="Вокалист")["total"]
    assert api.put(route, headers=member, json={"action":"publish","expected_revision":1, "form":form}).status_code == 200
    visible, = find(api, viewer, q="Летний", collaboration=True, skill="вокалист", work_mode="remote",
                    genre="поп", style="диско")["items"]
    assert visible["id"] == artist_id and visible["skills"] == ["Сведение"]
    assert not find(api, viewer, kind="artist", collaboration=False)["total"]
    assert api.put(route, headers=member, json={"action":"hide","expected_revision":2}).status_code == 200
    assert not find(api, viewer, kind="artist")["total"]
    change(api, member, discoverable=True)
    assert not find(api, viewer, q="Летний")["total"]
    assert not find(api, viewer, skill="Вокалист")["total"] and not find(api, viewer, genre="Поп")["total"]
    assert not find(api, viewer, skill="Сведение")["total"]
    assert find(api, viewer, q="личное имя")["total"] == 1


def test_listener_avatar_control_without_artist_page(studio, no_schema):  # noqa: F811
    api = no_schema  # noqa: F811
    api.app.state.studio_artwork.pool = studio.api.app.state.studio_artwork.pool
    me, observer = login(api, LISTENER), login(api, GUEST)
    launch(api, LISTENER, first_name="Участник", photo_url=PHOTO)
    avatar = image(api, me, "avatar", standard().main)
    path = URL + "/studio/images/" + avatar
    change(api, me, avatar=avatar, display_name="Берег")
    assert api.get(path, headers=observer).status_code == 404
    assert api.put(OWN, headers=observer, json={"avatar":avatar}).status_code == 422
    change(api, me, public_photo=True)
    assert api.get(path, headers=observer).status_code == 200
    who, = find(api, observer, q="Берег")["items"]
    assert who["avatar"] == avatar and who["photo_url"] is None
    launch(api, LISTENER, first_name="Новое", photo_url=PHOTO)
    assert api.get(OWN, headers=me).json()["avatar"] == avatar
    change(api, me, avatar=None)
    assert api.get(path, headers=observer).status_code == 404
    assert find(api, observer, q="Берег")["items"][0]["photo_url"] == PHOTO
    launch(api, LISTENER, first_name="Новое")
    assert find(api, observer, q="Берег")["items"][0]["photo_url"] is None
