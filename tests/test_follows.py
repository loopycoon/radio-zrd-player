"""A listener and a professional share one, consent-aware subscription graph."""
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text

from tests.test_api import login
from tests.test_community import (GUEST, LISTENER, ROOT, api, artist, complete_collaboration,  # noqa:F401
                                  create, uid)
from tests.test_listeners import change, find
from tests.test_notification_delivery import INBOX, follow, inbox

PEOPLE = ROOT + "/subscriptions"


def page(client, session, tab="following", **params):
    response = client.get(PEOPLE, headers=session, params={"tab": tab, **params})
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["cache-control"]
    return response.json()["items"]


def test_listener_follow_uses_public_key_and_survives_becoming_artist(api, engine):  # noqa:F811
    listener, fan, visitor = login(api, LISTENER), login(api, GUEST), login(api, 47361)
    change(api, listener, display_name="Слушатель на Волге")
    change(api, fan, display_name="Поклонник проекта")
    target, = find(api, fan, q="Слушатель на Волге")["items"]
    follower, = find(api, listener, q="Поклонник проекта")["items"]
    recipient = uid(engine, LISTENER)
    private_key = uid(engine, GUEST)
    assert target["kind"] == "listener" and len(target["id"]) == 64
    subscription = {"subject": target["id"], "kind": "listener", "enabled": True}
    assert api.put(ROOT + "/follows", headers=listener, json=subscription).status_code == 404
    assert api.put(ROOT + "/follows", headers=fan,
                   json=dict(subscription, subject=recipient)).status_code == 422
    assert api.get(PEOPLE).status_code == 401
    with ThreadPoolExecutor(2) as pool:
        changed = list(pool.map(lambda _:api.put(ROOT+"/follows", headers=fan, json=subscription),range(2)))
    assert [row.status_code for row in changed] == [200,200]
    stored, = page(api, fan)
    assert stored["following"] and stored["id"] == target["id"] and recipient not in str(stored)
    detail = api.get(ROOT+"/listeners/"+target["id"], headers=fan).json()
    assert detail["following"]
    sub, = page(api, listener, "followers")
    assert sub["id"] == follower["id"] and private_key not in str(sub)
    assert not page(api, visitor, "followers", focus=follower["id"])
    assert not page(api, visitor, "history")
    notice, = inbox(api, listener, "follow")
    assert notice["focus"] == follower["id"] and notice["related_href"] == "#following"
    assert private_key not in str(notice)
    assert api.put(INBOX+"/read/"+notice["id"], headers=listener).is_success
    change(api, fan, discoverable=False)
    assert not page(api, listener, "followers")
    hidden, = inbox(api, listener, "follow")
    assert "focus" not in hidden and "Поклонник проекта" not in str(hidden)
    change(api, fan, display_name="Поклонник проекта", discoverable=True)
    change(api, listener, discoverable=False)
    assert not page(api, fan) and not page(api, fan, "history")
    assert api.put(ROOT+"/follows", headers=visitor, json=subscription).status_code == 404
    change(api, listener, discoverable=True)
    with engine.begin() as db:
        db.execute(text("INSERT INTO artist_profiles(user_id,name) VALUES(:id,'Волга')"), {"id":recipient})
    professional, = page(api, fan)
    assert professional["id"] == recipient and professional["kind"] == "artist"
    follow(api, fan, "artist", recipient)
    assert len(page(api, fan, "history")) == 1
    for _ in range(2):
        follow(api, fan, "listener", target["id"], False)
    assert not page(api, fan) and not inbox(api, listener, "follow")
    assert [row["action"] for row in page(api, fan, "history")] == ["unfollow","follow"]
    follow(api, fan, "artist", recipient)
    repeated, = inbox(api, listener, "follow")
    assert repeated["id"] == notice["id"] and repeated["read_at"]


def test_completed_response_not_doubled_and_bulk_read_excludes_disabled_categories(api,engine):  # noqa:F811
    author, owner = artist(api, engine)
    helper, visitor = login(api, LISTENER), login(api, GUEST)
    post, _ = create(api, author, kind="collaboration", work_mode="remote", compensation="barter")
    path = post + "/responses"
    assert api.post(path, headers=helper, json={"body":"Участвую"}).is_success
    assert api.patch(path + "/" + uid(engine, LISTENER), headers=author, json={"state":"accepted"}).is_success
    complete_collaboration(api,author,helper)
    current = api.get(INBOX, headers=author).json()
    assert [item["kind"] for item in current["items"]] == ["response"]
    assert "Результат подтверждён" in current["items"][0]["title"]
    assert {item["kind"] for item in api.get(INBOX,headers=helper).json()["items"]} == {
        "response_accepted","response_completed"}
    follow(api, visitor, "artist", owner)
    category = api.get(INBOX, headers=author, params={"category":"subscription"}).json()
    assert [r["kind"] for r in category["items"]] == ["follow"] and category["unread"] == 2
    assert api.get(INBOX, headers=author, params={"category":"unauthorized"}).status_code == 422
    disabled = current["preferences"]
    disabled["categories"]["subscription"] = False
    revision = api.put(INBOX+"/preferences", headers=author, json=disabled).json()["revision"]
    assert api.put(INBOX+"/read", headers=author).json() == {"read": True, "count": 1}
    assert api.put(INBOX+"/read", headers=author).json()["count"] == 0
    assert api.get(INBOX, headers=helper).json()["unread"] == 2
    assert api.get(INBOX, headers=visitor).json()["unread"] == 0
    disabled["categories"]["subscription"] = True
    assert api.put(INBOX+"/preferences", headers=author, json=dict(disabled, revision=revision)).is_success
    assert api.get(INBOX, headers=author).json()["unread"] == 1
    assert api.put(INBOX+"/read", headers=author).json()["count"] == 1
    assert not api.get(INBOX, headers=author, params={"unread":True}).json()["items"]
