"""Check public discography order, hidden rows, pin and release metadata in a real PostgreSQL schema."""

from sqlalchemy import text

from tests.test_api import login
from tests.test_community import LISTENER, api, artist  # noqa: F401
from tests.test_library import seed
from tests.test_music import RELEASE, ROOT


def test_author_order_is_a_permutation_not_a_write_to_tracks(api, engine):  # noqa: F811
    auth, uid = artist(api, engine)
    reader = login(api, LISTENER)
    ids = [seed(engine, uid)[0] for _ in range(3)]
    with engine.begin() as db:
        db.execute(text("UPDATE tracks SET visible=false WHERE id=:id"), {"id": ids[1]})
    path = ROOT+"/me/order/demos"
    assert api.get(path).status_code == 401
    response = api.get(path, headers=auth)
    assert response.is_success, response.text
    data = response.json()
    body = {"positions": [2, 1, 0], "expected": data["revision"]}
    assert api.put(path, headers=reader, json=body).status_code == 409
    assert api.put(path, headers=auth, json={**body, "positions": [2, 1, 1]}).status_code == 422
    assert api.put(path, headers=auth, json=body).is_success
    assert api.put(path, headers=auth, json=body).status_code == 409
    public = ROOT+"/artists/"+uid+"?category=demos"
    visible = api.get(public, headers=reader).json()["demos"]
    assert [x["track_id"] for x in visible] == [ids[0], ids[2]]
    assert len(api.get(path, headers=auth).json()["items"]) == 3
    assert api.put(ROOT+"/me/pin", headers=auth, json={"track_id": ids[2]}).is_success
    assert any(i["id"] == ids[2] and i["pinned"] for i in api.get(path, headers=auth).json()["items"])


def test_formats_cursor_album_entries_and_public_links(api, engine):  # noqa: F811
    auth, uid = artist(api, engine)
    reader = login(api, LISTENER)
    track, version = seed(engine, uid)
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.track_ai(upload_id,track_version_id,used_ai)
            VALUES(gen_random_uuid(),:version,true)
        """), {"version": version})
    links = ["https://music.yandex.ru/album/1", "https://music.youtube.com/watch?v=demo",
             "https://vk.com/music/album/1", "https://www.youtube.com/watch?v=demo"]
    lp = dict(RELEASE, kind="lp", title="Два", genres=["Электроника"], description="Полевые записи",
              links=links, tracks=[{"title": "A", "track_version_id": version}, {"title": "Б"}])
    response = api.post(ROOT+"/releases", headers=auth, json=lp)
    assert response.is_success, response.text
    key = response.json()["id"]
    path = ROOT+"/releases/"+key
    for index in range(25):
        payload = dict(RELEASE, kind=["album", "ep", "remix"][index % 3], title=str(index))
        assert api.post(ROOT+"/releases", headers=auth, json=payload).is_success
    source = ROOT+"/artists/"+uid
    data = api.get(source+"?format=lp&genre=Электроника", headers=reader).json()["releases"]
    assert len(data) == 1 and data[0]["kind"] == "lp"
    assert data[0]["description"] == lp["description"] and data[0]["links"] == links
    for fmt, kind in [("tracks", "remix"), ("ep", "ep"), ("album", "album")]:
        rows = api.get(source+"?format="+fmt, headers=reader).json()["releases"]
        assert rows and {r["kind"] for r in rows} == {kind}
    items = api.get(path+"/tracks", headers=reader).json()["items"]
    assert items[0]["used_ai"] is True and items[0]["track_id"] == track
    assert api.put(path, headers=auth, json=dict(lp, tracks=lp["tracks"][::-1])).is_success
    assert api.get(path+"/tracks", headers=reader).json()["items"][1]["track_version_id"] == version
    order = ROOT+"/me/order/releases"
    current = api.get(order, headers=auth).json()
    perm = list(range(len(current["items"])))[::-1]
    assert api.put(order, headers=auth, json={"positions": perm, "expected": current["revision"]}).is_success
    page = api.get(source, headers=reader).json()
    after = api.get(source+"?cursor="+page["next_cursor"], headers=reader).json()
    actual = [row["id"] for row in page["releases"]+after["releases"]]
    assert actual == [current["items"][i]["id"] for i in perm]
    assert len(set(actual)) == 26
    assert api.put(path, headers=auth, json=dict(lp, description="https://t.me/+abcdefghijklmnopqrst")).status_code == 422
