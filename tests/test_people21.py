"""City-first public catalogue, privacy and playable artist selections."""
from uuid import uuid4

from sqlalchemy import text

from tests.test_api import URL, login
from tests.test_community import GUEST, LISTENER, ROOT, api, artist, create, uid  # noqa: F401
from tests.test_library import seed
from tests.test_listeners import PUBLIC, change, find


def test_city_selection_and_tracks(api, engine):  # noqa: F811
    author, owner = artist(api, engine)
    viewer = login(api, LISTENER)
    other = login(api, GUEST)
    with engine.begin() as db:
        city = str(db.scalar(text("SELECT city_id FROM users WHERE id=:id"), {"id": owner}))
        db.execute(text("UPDATE cities SET canonical_name='Ижевск' WHERE id=:id"), {"id": city})
    assert find(api, viewer, city_id=city)["total"] == 0
    change(api, other, display_name="Сосед", public_city=True)
    prefs = {"name":"Искра","genres":["Поп"],"specialties":["Вокалист"],"public_city":True}
    saved = api.put(URL+"/music/me/page", headers=author,
                    json={"action":"publish","expected_revision":0,"form":prefs})
    assert saved.is_success, saved.text
    assert find(api, viewer, city_id=city)["total"] == 2
    assert find(api, viewer, city="Ижевск", profession="вокалист")["total"] == 1
    assert find(api, viewer, city_id=uuid4())["total"] == 0

    tracks = [seed(engine, owner) for _ in range(7)]
    extra = seed(engine, owner, tracks[0][0], 2)
    with engine.begin() as db:
        db.execute(text("""
            UPDATE track_versions SET preview_allowed=true,telegram_file_id='sample',
                telegram_file_unique_id='unique',size_bytes=2048,sha256=repeat('a',64),
                telegram_message_id=1,bot_id=2,chat_id=-10012
        """))
        db.execute(text("UPDATE tracks SET visible=false WHERE id=:track"), {"track": tracks[1][0]})
        db.execute(text("UPDATE track_versions SET preview_allowed=false WHERE track_id=:track"),
                   {"track": tracks[2][0]})
        db.execute(text("UPDATE track_versions SET withdrawn_at=now() WHERE track_id=:track"),
                   {"track": tracks[3][0]})
    def card():
        return find(api, viewer, city_id=city, profession="Вокалист")["items"][0]

    initial = card()
    assert initial["track_count"] == 4
    assert [t["track_id"] for t in initial["tracks"]] == [extra[0], tracks[6][0], tracks[5][0]]
    assert initial["tracks"][0]["track_version_id"] == extra[1]
    assert "telegram_file" not in str(initial)
    path = URL+"/music/me/order/demos"
    order = api.get(path, headers=author).json()
    keys = [v["id"] for v in order["items"]]
    picks = [tracks[i][0] for i in [4,1,5,6,2,0]]
    result = api.put(path, headers=author,
                     json={"positions":[keys.index(k) for k in picks],"expected":order["revision"]})
    assert result.is_success
    assert [t["track_id"] for t in card()["tracks"]] == [picks[0], picks[2], extra[0]]
    with engine.begin() as db:
        db.execute(text("UPDATE tracks SET visible=false WHERE owner_id=:uid"), {"uid": owner})
    assert card()["tracks"] == [] and card()["track_count"] == 0


def test_listener_page_only_shared_activity_and_profile_links(api, engine):  # noqa: F811
    author, _ = artist(api, engine)
    guest = login(api, GUEST)
    user = login(api, LISTENER)
    change(api, user, display_name="Берег", interests={"visible":True, "music":"Фолк"})
    key = find(api, guest, q="Берег")["items"][0]["id"]
    url = PUBLIC + key
    for who in [guest, author]:
        assert api.put(ROOT+"/follows", headers=who,
                       json={"kind":"listener","subject":key,"enabled":True}).is_success
    post, _ = create(api, author)
    comment = api.post(post+"/comments", headers=user, json={"body":"Вместе!","request_id":str(uuid4())})
    assert comment.is_success
    page = api.get(url, headers=guest).json()
    assert page["followers"] == 2 and page["subscriptions"] == 0
    assert page["comments"] == 1 and page["reputation"] == 0
    assert page["interests"]["music"] == "Фолк"
    change(api, guest, discoverable=False)
    change(api, user, interests={"visible":False,"music":"Личное"})
    profile = api.get(url, headers=author).json()
    assert profile["followers"] == 1 and "Личное" not in str(profile)
    account = uid(engine, LISTENER)
    entry, = api.get(post+"/comments", headers=author).json()["items"]
    assert entry["author_id"] == key and entry["author_kind"] == "listener"
    assert account not in str(profile) and account not in str(entry)
    change(api, user, discoverable=False)
    assert api.get(url, headers=author).status_code == 404
    entry, = api.get(post+"/comments", headers=author).json()["items"]
    assert not entry["author_id"] and "Берег" not in str(entry)
