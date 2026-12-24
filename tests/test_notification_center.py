"""Projection, privacy and in-app navigation against migrated PostgreSQL tables."""

from uuid import uuid4

from sqlalchemy import text

from tests.test_api import URL, login
from tests.test_community import GUEST, LISTENER, api, artist, create, uid  # noqa: F401
from tests.test_music import RELEASE
from tests.test_notification_delivery import INBOX, follow, inbox
from tests.test_professional_platform import WORKS, profile
from tests.test_reports import REPORTS, _release, _uid
from tests.test_work40 import entry


def test_release_publication_once_and_revocable_visibility(api, engine):  # noqa: F811
    author, owner = artist(api, engine)
    fan, stranger = login(api, LISTENER), login(api, GUEST)
    follow(api, fan, "artist", owner)
    path = URL + "/music/releases"
    saved = api.post(path, headers=author, json=dict(RELEASE, visible=False))
    assert saved.status_code == 200, saved.text
    key = saved.json()["id"]
    assert not inbox(api, fan, "release")
    assert api.put(path + "/" + key, headers=author, json=RELEASE).is_success
    alert, = inbox(api, fan, "release")
    assert alert["href"] == "#artist/" + owner and alert["focus"] == key
    assert not inbox(api, stranger, "release")
    assert api.post(path, headers=author, json=dict(RELEASE, title="Альбом")).is_success
    result = api.get(URL + "/music/artists/" + owner, params={"release_id": key}, headers=fan).json()
    assert [row["id"] for row in result["releases"]] == [key]
    assert api.put(INBOX + "/read/" + alert["id"], headers=stranger).status_code == 404
    assert api.put(INBOX + "/read/" + alert["id"], headers=fan).is_success
    for visible in (False, True, True):
        new = dict(RELEASE, visible=visible, title="Новое имя")
        assert api.put(path + "/" + key, headers=author, json=new).is_success
        notices = [row for row in inbox(api, fan, "release") if row["focus"] == key]
        assert len(notices) == int(visible)
        if visible:
            assert notices[0]["id"] == alert["id"] and notices[0]["read_at"]


def test_comments_participation_and_owner_only_material_decisions(api, engine):  # noqa: F811
    author, owner = artist(api, engine)
    writer, visitor = login(api, LISTENER), login(api, GUEST)
    profile(api, writer, "Автор текста")
    partner = uid(engine, LISTENER)
    post, _ = create(api, author)
    comment = {"body": "Здорово", "request_id": str(uuid4())}
    response = api.post(post + "/comments", headers=writer, json=comment)
    assert response.is_success
    alert, = inbox(api, author, "post_comment")
    assert alert["href"] == "#events" and alert["focus"] == post.rsplit("/", 1)[-1]
    assert not inbox(api, visitor, "post_comment")
    assert api.delete(post + "/comments/" + response.json()["id"], headers=writer).is_success
    assert not inbox(api, author, "post_comment")
    body = entry(credits=[{"artist": partner, "role": "Автор текста"}])
    work = api.post(WORKS, headers=author, json=body)
    assert work.status_code == 200, work.text
    work_id = work.json()["id"]
    notice, = inbox(api, writer, "contribution")
    assert notice["href"] == "#works" and notice["focus"] == work_id
    assert not inbox(api, visitor, "contribution")
    consent = {"decision": "accepted", "public_credit": True}
    assert api.put(WORKS + "/" + work_id + "/decision", headers=writer, json=consent).is_success
    assert not inbox(api, writer, "contribution")
    confirmation, = inbox(api, author, "work_confirmed")
    assert confirmation["focus"] == work_id
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.material_decisions
                (kind,object_id,owner_id,actor,action,note,revision,previous,blocked,fingerprint)
            VALUES ('work',:work,:owner,:actor,'returned','private note',1,'public',true,sha256('fixture'))
        """), {"work": work_id, "owner": owner, "actor": _uid(db, GUEST)})
    decision, = inbox(api, author, "material_returned")
    assert decision["focus"] == work_id and decision["href"] == "#materials"
    assert decision["object_kind"] == "work"
    assert "private note" not in str(decision)
    assert not inbox(api, writer, "material_returned")


def test_moderation_links_respect_owner_and_case_parties(api, engine):  # noqa: F811
    author, owner = artist(api, engine)
    reporter, admin, stranger = login(api, LISTENER), login(api, 7721), login(api, GUEST)
    with engine.begin() as db:
        db.execute(text("UPDATE users SET role='admin' WHERE telegram_id=7721"))
        _release(db, owner, _uid(db, 7721))
    alert, = inbox(api, author, "approved")
    target = {"upload_id": alert["focus"]}
    own = URL + "/uploads/moderation"
    queue = URL + "/moderation/tracks"
    assert api.get(own, params=target, headers=author).json()["items"][0]["upload_id"] == alert["focus"]
    assert not api.get(own, params=target, headers=stranger).json()["items"]
    assert api.get(queue, params=target, headers=reporter).status_code == 403
    assert api.get(queue, params=target, headers=admin).json()["items"][0]["upload_id"] == alert["focus"]
    form = {"kind": "profile", "target": owner, "category": "other", "reason": "Confidential issue"}
    case = api.post(REPORTS, headers=reporter, json=form)
    assert case.is_success, case.text
    key = case.json()["id"]
    decision = {"outcome": "supported", "reason": "Confidential decision"}
    assert api.post(REPORTS + "/" + key + "/decision", headers=admin, json=decision).is_success
    for headers in (author, reporter):
        event, = inbox(api, headers, "report_decision")
        assert event["focus"] == key and event["href"] == "#reports" and "Confidential" not in str(event)
    assert not inbox(api, stranger, "report_decision")


def test_decision_and_label_focus_never_override_scope(api, engine):  # noqa: F811
    from tests.test_materials45 import BASE, act, rows

    author, owner = artist(api, engine)
    staff, stranger = login(api), login(api, GUEST)
    create(api, author)
    row, = rows(api, staff, "post")
    act(api, staff, "post", row, "returned")
    notice, = inbox(api, author, "material_returned")
    assert notice["object_kind"] == "post" and notice["focus"] == row["id"]
    focus = {"object_id": notice["focus"], "scope": "mine"}
    assert api.get(BASE+"post", headers=author, params=focus).json()["items"][0]["id"] == row["id"]
    assert not api.get(BASE+"post", headers=stranger, params=focus).json()["items"]
    assert api.get(BASE+"post", headers=stranger, params=dict(focus, scope="public")).status_code == 403
    assert not api.get(BASE+"post", headers=author, params=dict(focus, object_id=str(uuid4()))).json()["items"]
    selection = URL + "/label/cases"
    case = api.post(selection, headers=staff, json={"artist_id": owner})
    assert case.is_success, case.text
    request = {"id": str(uuid4()), "kind": "cover", "message": "Private message"}
    assert api.post(selection + "/" + case.json()["id"] + "/requests", headers=staff, json=request).is_success
    note, = inbox(api, author, "material")
    assert note["focus"] == request["id"] and "Private message" not in str(note)
    requests = URL + "/label/requests"
    lookup = {"request_id": note["focus"]}
    details = api.get(requests, headers=author, params=lookup)
    assert "no-store" in details.headers["cache-control"]
    assert "no-store" in api.get(INBOX, headers=author).headers["cache-control"]
    assert details.json()["items"][0]["message"] == request["message"]
    assert not api.get(requests, headers=stranger, params=lookup).json()["items"]
    assert not api.get(requests, headers=author, params={"request_id":str(uuid4())}).json()["items"]
