"""Owner-controlled playlist visibility, direct URLs, public projections and stable order."""

from sqlalchemy import text

from services.api.library import cover_predicate
from tests.test_api import login
from tests.test_community import GUEST, LISTENER, api, artist, uid  # noqa: F401
from tests.test_library import BASE, seed
from tests.test_music import RELEASE, ROOT


def test_editorial_search_never_includes_private_unapproved_or_withdrawn(api, engine):  # noqa: F811
    manager, creator = artist(api, engine)
    peer, guest, owner = login(api, GUEST), login(api, LISTENER), login(api)
    public, version = seed(engine, creator)
    hidden, _ = seed(engine, creator)
    pending, _ = seed(engine, creator)
    withdrawn, _ = seed(engine, creator)
    with engine.begin() as db:
        db.execute(text("UPDATE tracks SET visible=false WHERE id=:track"), {"track": hidden})
        db.execute(text("UPDATE track_versions SET approved_at=NULL WHERE track_id=:track"), {"track": pending})
        db.execute(text("UPDATE track_versions SET withdrawn_at=now() WHERE track_id=:track"), {"track": withdrawn})
        db.execute(text("UPDATE users SET role='admin' WHERE id=:account"), {"account": creator})
        db.execute(text("UPDATE users SET role='moderator' WHERE telegram_id=:tg"), {"tg": GUEST})
    data = {"source": "catalog", "q": "harbor", "editorial": True}
    for headers in (guest, peer):
        assert api.post(BASE+"/tracks", json=data, headers=headers).status_code == 403
    for headers in (manager, owner):
        row, = api.post(BASE+"/tracks", json=data, headers=headers).json()["items"]
        assert row["visible"] and row["track_id"] == public and row["track_version_id"] == version
        assert not row["audio_url"]
        assert not api.post(BASE+"/tracks", json={**data, "q": "нет"}, headers=headers).json()["items"]
    personal = api.post(BASE+"/tracks", json={"source":"catalog"}, headers=manager).json()["items"]
    assert {r["track_id"] for r in personal} == {public, hidden}


def test_playlist_visibility_saved_links_and_private_titles(api, engine):  # noqa: F811
    _, creator = artist(api, engine)
    auth, visitor = login(api, LISTENER), login(api, GUEST)
    owner = uid(engine, LISTENER)
    one, first = seed(engine, creator)
    two, second = seed(engine, creator)
    three, third = seed(engine, creator)
    with engine.begin() as db:
        handle = db.scalar(text("SELECT encode(sha256(uuid_send(CAST(:id AS uuid))),'hex')"), {"id": owner})
        db.execute(text("""
            INSERT INTO zrd_extensions.track_ai(upload_id,track_version_id,used_ai)
            VALUES(gen_random_uuid(),:version,true)
        """), {"version": second})
        assert not db.scalar(text("SELECT has_column_privilege('zrd_runtime',"
                                  "'zrd_extensions.playlist_visibility','playlist_id','UPDATE')"))
    lists = BASE+"/playlists"
    card = {"name": "Утро", "description": "Моя музыка", "cover": None}
    response = api.post(lists, json={**card, "tracks": [one, two, three]}, headers=auth)
    assert response.is_success, response.text
    key = response.json()["id"]
    path = lists+"/"+key
    profile = BASE+"/public/"+handle
    query = {"source": "playlist", "playlist_id": key}
    assert api.get(path).status_code == 401

    def cannot_read():
        assert api.get(path, headers=visitor).status_code == 404
        assert api.post(BASE+"/tracks", headers=visitor, json=query).status_code == 404
        assert api.post(BASE+"/versions", headers=visitor, json={
            "versions": [third], "playlist_id": key
        }).status_code == 404
        assert api.put(path+"/save", headers=visitor, json={"saved": True}).status_code == 404
        assert not api.get(profile, headers=visitor).json()["items"]
        assert not api.get(BASE, headers=visitor).json()["saved"]

    cannot_read()
    private = api.get(path, headers=auth).json()
    assert private["mine"] and not private["public"]
    assert private["description"] == card["description"] and private["count"] == 3
    edit = dict(card, action="edit", expected_revision=1, public=True)
    assert api.put(path, headers=visitor, json=edit).status_code == 404
    assert api.put(path, headers=auth, json=edit).is_success
    public = api.get(path, headers=visitor).json()
    assert public["public"] and not public["mine"] and not public["saved"]
    assert public["author_id"] == handle and "owner_id" not in public
    assert public["updated_at"] >= public["created_at"]
    assert api.get(profile, headers=visitor).json()["items"] == [public]
    assert api.put(path+"/save", headers=auth, json={"saved": True}).status_code == 422
    assert api.put(path, headers=visitor, json={"action": "delete", "expected_revision": 2}).status_code == 404
    for save in (True, True, False, True):
        assert api.put(path+"/save", headers=visitor, json={"saved": save}).is_success
        assert len(api.get(BASE, headers=visitor).json()["saved"]) == int(save)
    assert api.put(path, headers=auth, json={"action": "move", "expected_revision": 2,
                                             "track": three, "other": one}).is_success
    items = api.post(BASE+"/tracks", headers=visitor, json=query).json()["items"]
    assert [x["track_version_id"] for x in items] == [third, first, second]
    assert items[2]["used_ai"]
    with engine.begin() as db:
        db.execute(text("UPDATE tracks SET visible=false WHERE id=:id"), {"id": one})
        db.execute(text("UPDATE track_versions SET withdrawn_at=now() WHERE track_id=:id"), {"id": two})
    assert api.get(path, headers=visitor).json()["count"] == 1
    assert len(api.post(BASE+"/tracks", headers=visitor, json=query).json()["items"]) == 1
    heard = api.post(BASE+"/versions", headers=visitor, json={
        "versions": [first, second, third], "playlist_id": key
    }).json()
    assert [entry["track_version_id"] for entry in heard] == [third]
    assert api.put(path, headers=auth, json=dict(edit, expected_revision=3, public=False)).is_success
    cannot_read()


def test_no_implicit_public_cover_or_foreign_artwork(api, engine):  # noqa: F811
    auth = login(api, LISTENER)
    with engine.begin() as db:
        cover = str(db.scalar(text("""
            INSERT INTO zrd_extensions.artwork(owner_id,kind,state,bot_id,chat_id,message_id,file_id,file_unique_id,
                 sha256,size_bytes,width,height)
            VALUES(:uid,'cover','ready',1,-10010,42,'file','unique',repeat('0',64),100,12,12) RETURNING id
        """), {"uid": uid(engine, LISTENER)}))

    def visible():
        with engine.connect() as db:
            return db.scalar(text(f"SELECT {cover_predicate(db)} FROM zrd_extensions.artwork a WHERE a.id=:c"),
                             {"c": cover})
    body = {"name": "Плёнка", "cover": cover, "public": True}
    lists = BASE+"/playlists"
    assert not visible()
    assert api.post(lists, json=body, headers=auth).status_code == 422
    assert not api.get(BASE, headers=auth).json()["playlists"]
    body["rights_cover"] = True
    assert api.post(lists, json=body, headers=login(api, GUEST)).status_code == 422
    key = api.post(lists, json=body, headers=auth).json()["id"]
    assert visible()
    assert api.put(lists+"/"+key, headers=auth, json={"action": "delete", "expected_revision": 1}).is_success
    assert not visible()
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.playlist_art_rights")) == 1


def test_favorite_queries_and_collection(api, engine):  # noqa: F811
    auth, creator = artist(api, engine)
    viewer = login(api, LISTENER)
    one, v1 = seed(engine, creator)
    two, v2 = seed(engine, creator)
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.track_ai(upload_id,track_version_id,used_ai)
            VALUES(gen_random_uuid(),:version,false)
        """), {"version": v2})
        db.execute(text("UPDATE track_versions SET title='Север',bpm=121,key='Am' WHERE track_id=:id"),
                   {"id": one})
    for key in (one, two):
        assert api.put(BASE+"/favorites/"+key, headers=viewer, json={"favorite": True}).is_success

    def rows(**opts):
        return api.post(BASE+"/tracks", headers=viewer, json={"source": "favorites", **opts}).json()["items"]

    items = rows(genre="РОК", style="Инди", q="север", ai="unknown")
    assert len(items) == 1 and items[0]["version_no"] == 1
    assert float(items[0]["bpm"]) == 121 and items[0]["key"] == "Am"
    assert len(rows(ai="no")) == 1 and not rows(ai="yes")
    assert rows(order="oldest")[0]["track_id"] == one
    assert not rows(playable=True)
    body = dict(RELEASE, kind="collection", participants=["Север", "Маяк"],
                tracks=[{"title": title, "track_version_id": version} for title, version in [("А", v1), ("Б", v2)]])
    assert api.post(ROOT+"/releases", headers=viewer, json=body).status_code == 403
    res = api.post(ROOT+"/releases", headers=auth, json=body)
    assert res.is_success, res.text
    catalogue = ROOT+"/artists/"+creator
    assert not api.get(catalogue+"?format=album", headers=viewer).json()["releases"]
    item = api.get(catalogue+"?format=collection", headers=viewer).json()["releases"][0]
    assert item["kind"] == "collection" and item["participants"] == body["participants"]
    assert len(api.get(ROOT+"/releases/"+item["id"]+"/tracks", headers=viewer).json()["items"]) == 2
