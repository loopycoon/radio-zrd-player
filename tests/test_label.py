from uuid import uuid4

from sqlalchemy import text

from tests.test_api import URL, login
from tests.test_live_uploads import live  # noqa: F401
from tests.test_studio import studio  # noqa: F401

LABEL = URL + "/label"


def _catalog(db, uid, version=None, approved=True):
    artist = db.scalar(text("SELECT id FROM users WHERE telegram_id=:uid"), {"uid": uid})
    db.execute(text("INSERT INTO artist_profiles(user_id,name) VALUES(:artist,'Artist fixture')"), {"artist": artist})
    if version:
        track = db.scalar(text("INSERT INTO tracks(owner_id) VALUES(:artist) RETURNING id"), {"artist": artist})
        args = {"artist": artist, "track": track, "version": version, "approved": approved}
        db.execute(text("INSERT INTO feedback_versions VALUES(:version,:artist)"), args)
        db.execute(text("""
            INSERT INTO track_versions(track_version_id,track_id,owner_id,title,genre,style,version_no,status,approved_at)
            VALUES(:version,:track,:artist,'Title fixture','Rock','Indie',1,'demo',CASE WHEN :approved THEN now() END)
        """), args)
    return str(artist)


def test_exclusive_selection_explicit_requests_and_privacy(studio, api, engine):  # noqa: F811
    owner, author, guest, admin, moderator = (login(api), login(api, 831), login(api, 832),
                                              login(api, 833), login(api, 834))
    with engine.begin() as db:
        db.execute(text("UPDATE users SET role='admin' WHERE telegram_id=833"))
        db.execute(text("UPDATE users SET role='moderator' WHERE telegram_id=834"))
        artist = _catalog(db, 831, "approved-fixture")
        _catalog(db, 832, "unapproved-fixture", approved=False)
        assert not db.scalar(text("SELECT has_table_privilege('zrd_runtime','zrd_extensions.label_cases','DELETE')"))

    cases = LABEL + "/cases"
    requests = LABEL + "/requests"
    assert api.get(cases).status_code == 401
    for rejected in (author, guest, moderator):
        assert api.get(cases, headers=rejected).status_code == 403
        assert api.get(LABEL + "/candidates?kind=track", headers=rejected).status_code == 403
        assert api.post(cases, headers=rejected, json={"artist_id":artist}).status_code == 403
    assert api.get(LABEL + "/candidates?kind=track&q=title", headers=admin).json()["items"][0][
        "version_id"] == "approved-fixture"
    assert len(api.get(LABEL + "/candidates?kind=artist&q=artist", headers=owner).json()["items"]) == 2
    assert api.post(cases, headers=owner, json={"version_id":"unapproved-fixture"}).status_code == 404
    assert api.post(cases, headers=owner, json={"artist_id":artist, "version_id":"approved-fixture"}).status_code == 422

    selection = {"version_id":"approved-fixture"}
    created = api.post(cases, headers=admin, json=selection).json()
    assert created == api.post(cases, headers=owner, json=selection).json()
    assert api.post(cases, headers=admin, json={"artist_id":artist}).json() != created
    item = cases + "/" + created["id"]
    assert api.get(requests, headers=author).json()["items"] == []
    assert api.get(item, headers=author).status_code == 403
    assert api.patch(item, headers=owner, json={"status":"review","revision":1}).json() == {
        "status":"review", "revision":2,
    }
    assert api.patch(item, headers=admin, json={"status":"agreed","revision":1}).status_code == 409

    note = {"id":str(uuid4()), "message":"Private staff observations"}
    for _ in range(2):
        assert api.post(item + "/notes", headers=admin, json=note).status_code == 200
    assert len(api.get(item, headers=owner).json()["notes"]) == 1
    assert api.get(requests, headers=author).json()["items"] == []

    material = {"id":str(uuid4()), "kind":"wav", "message":"Could we hear your master?"}
    for _ in range(2):
        assert api.post(item + "/requests", headers=admin, json=material).status_code == 200
    duplicate = api.post(item + "/requests", headers=owner, json={**material, "id":str(uuid4())})
    assert duplicate.status_code == 409
    delivered = api.get(requests, headers=author).json()["items"]
    assert len(delivered) == 1 and delivered[0]["id"] == material["id"]
    assert set(delivered[0]) == {"id", "kind", "message", "created_at", "received_at", "title"}
    assert delivered[0]["message"] == material["message"]
    notices = api.get(URL + "/notifications", headers=author).json()["items"]
    assert [row["href"] for row in notices if row["kind"] == "material"] == ["#requests"]
    assert note["message"] not in str(notices) and material["message"] not in str(notices)
    assert api.get(requests, headers=guest).json()["items"] == []

    current = api.get(item, headers=owner).json()
    assert current["status"] == "originals_requested"
    got = item + "/requests/" + material["id"] + "/received"
    assert api.patch(got, headers=author).status_code == 403
    for _ in range(2):
        assert api.patch(got, headers=owner).status_code == 200
    assert api.get(item, headers=owner).json()["status"] == "received"
    assert api.get(requests, headers=author).json()["items"][0]["received_at"]

    with engine.begin() as db:
        db.execute(text("UPDATE users SET role='user' WHERE telegram_id=833"))
        patches = str(db.execute(text("SELECT diff FROM audit_log WHERE action LIKE 'label.%'")).all())
        assert note["message"] not in patches and material["message"] not in patches
    assert api.get(item, headers=admin).status_code == 403
    assert api.post(item + "/notes", headers=admin, json=note).status_code == 403
