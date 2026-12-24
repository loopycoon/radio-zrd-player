"""Library integration against the same authenticated router and extension DDL as the beta."""

from uuid import uuid4

from sqlalchemy import text

from tests.test_api import URL, login
from tests.test_community import ARTIST, GUEST, LISTENER, api, artist, uid  # noqa: F401


BASE = URL + "/music/library"


def seed(engine, owner, track=None, n=1):
    track = track or str(uuid4())
    version = str(uuid4())
    with engine.begin() as db:
        params = {"id": track, "version": version, "uid": owner, "n": n}
        db.execute(text("INSERT INTO tracks(id,owner_id) VALUES (:id,:uid) ON CONFLICT DO NOTHING"), params)
        db.execute(text("INSERT INTO feedback_versions VALUES (:version,:uid)"), params)
        db.execute(text("""
            INSERT INTO track_versions(track_version_id,owner_id,track_id,title,genre,style,version_no,
                                       status,approved_at)
            VALUES (:version,:uid,:id,'Harbor','Рок','Инди',:n,'demo',now())
        """), params)
    return track, version


def test_distinct_tracks_visibility_and_favorites(api, engine):  # noqa: F811
    _, owner = artist(api, engine)
    listener = login(api, LISTENER)
    guest = login(api, GUEST)
    assert api.get(BASE).status_code == 401
    track, v1 = seed(engine, owner)
    second, v2 = seed(engine, owner)
    assert api.put(BASE+"/favorites/"+track, headers=listener, json={"favorite": 1}).status_code == 422

    def favorite(key):
        return api.put(BASE+"/favorites/"+key, headers=listener, json={"favorite": True})

    for key in (track, second, track):
        assert favorite(key).is_success
    assert api.get(BASE, headers=listener).json()["favorites"] == [second, track]
    assert api.get(BASE, headers=guest).json()["favorites"] == []
    _, v3 = seed(engine, owner, track, 2)
    with engine.begin() as db:
        db.execute(text("""INSERT INTO zrd_extensions.track_ai(upload_id,track_version_id,used_ai)
                         VALUES(gen_random_uuid(),:v,true)"""), {"v": v3})
    rows = api.post(BASE+"/tracks", headers=listener, json={"source": "favorites", "q": "harBor"}).json()
    assert [r["track_version_id"] for r in rows["items"]] == [v2, v3]
    assert rows["items"][1]["used_ai"] is True and rows["items"][0]["audio_url"] is None
    versions = api.post(BASE+"/versions", headers=guest, json={"versions": [v3, v1]}).json()
    assert [r["track_id"] for r in versions] == [track, track]
    with engine.begin() as db:
        db.execute(text("UPDATE tracks SET visible=false WHERE id=:id"), {"id": track})
        db.execute(text("UPDATE track_versions SET withdrawn_at=now() WHERE track_id=:id"), {"id": second})
    assert favorite(track).status_code == favorite(second).status_code == 404
    assert api.get(BASE, headers=listener).json()["favorites"] == []
    assert api.post(BASE+"/versions", headers=guest, json={"versions": [v3, v2]}).json() == []
    assert api.post(BASE+"/tracks", headers=guest, json={"source": "catalog"}).json()["items"] == []


def test_private_playlists_order_dedup_and_revision(api, engine):  # noqa: F811
    _, owner = artist(api, engine)
    auth, other = login(api, LISTENER), login(api, GUEST)
    a, _ = seed(engine, owner)
    b, _ = seed(engine, owner)
    lists = BASE+"/playlists"
    with engine.begin() as db:
        assert not db.scalar(text("""
            SELECT has_column_privilege('zrd_runtime','zrd_extensions.playlists','owner_id','UPDATE')
        """))
        cover = str(db.scalar(text("""
            INSERT INTO zrd_extensions.artwork(owner_id,kind,state,bot_id,chat_id,message_id,file_id,file_unique_id,
                 sha256,size_bytes,width,height)
            VALUES(:uid,'cover','ready',1,-10010,42,'file','unique',repeat('0',64),100,12,12) RETURNING id
        """), {"uid": uid(engine, LISTENER)}))
    body = {"name": "Ночь", "cover": cover, "tracks": [a, a]}
    assert api.post(lists, headers=other, json=body).status_code == 422
    assert api.post(lists, headers=auth, json={**body, "name": "   "}).status_code == 422
    assert api.post(lists, headers=auth, json={**body, "tracks": [a, str(uuid4())]}).status_code == 404
    assert not api.get(BASE, headers=auth).json()["playlists"]
    first = api.post(lists, headers=auth, json=body).json()["id"]
    second = api.post(lists, headers=auth, json={**body, "name": "День"}).json()["id"]
    assert not api.get(BASE, headers=other).json()["playlists"]
    path = lists+"/"+first
    query = {"source": "playlist", "playlist_id": first}
    assert api.post(BASE+"/tracks", headers=other, json=query).status_code == 404
    assert api.put(path, headers=other, json={"action": "delete", "expected_revision": 1}).status_code == 404

    def change(rev, action, **kwargs):
        return api.put(path, headers=auth, json={"expected_revision": rev, "action": action, **kwargs})

    def tracks():
        return [r["track_id"] for r in api.post(BASE+"/tracks", headers=auth, json=query).json()["items"]]

    assert change(1, "add", tracks=[b, a, b]).json()["revision"] == 2
    assert change(1, "delete").status_code == 409
    assert not change(2, "add", tracks=[b]).json()["changed"]
    assert tracks() == [a, b]
    assert change(2, "swap", track=a, other=b).is_success
    for value in (True, False):
        assert api.put(BASE+"/favorites/"+b, headers=auth, json={"favorite": value}).is_success
    assert tracks() == [b, a]
    assert change(3, "edit", name="Список", cover=None).is_success
    item = api.get(BASE, headers=auth).json()["playlists"][1]
    assert item["name"] == "Список" and item["count"] == 2 and item["cover"] is None
    assert change(4, "remove", track=b).is_success
    assert tracks() == [a]
    assert change(5, "delete").is_success
    assert api.get(BASE, headers=auth).json()["playlists"][0]["id"] == second
    assert len(api.post(BASE+"/tracks", headers=auth, json={"source": "catalog"}).json()["items"]) == 2
