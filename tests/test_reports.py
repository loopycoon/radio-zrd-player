from uuid import uuid4

from sqlalchemy import text

from tests.test_api import URL, login
from tests.test_live_uploads import live  # noqa: F401
from tests.test_studio import studio  # noqa: F401

REPORTS = URL + "/reports"


def _uid(db, telegram_id):
    return db.scalar(text("SELECT id FROM users WHERE telegram_id=:uid"), {"uid":telegram_id})


def _release(db, artist, reviewer):
    track = db.scalar(text("INSERT INTO tracks(owner_id) VALUES(:artist) RETURNING id"), {"artist":artist})
    args = {"track":track, "artist":artist, "reviewer":reviewer, "request":uuid4()}
    db.execute(text("INSERT INTO feedback_versions VALUES('test-version',:artist)"), args)
    db.execute(text("""
        INSERT INTO track_versions(track_version_id,track_id,owner_id,title,genre,style,version_no,status,approved_at)
        VALUES('test-version',:track,:artist,'Title fixture','Rock','Indie',1,'demo',now())
    """), args)
    db.execute(text("""
        INSERT INTO live_uploads(request_id,owner_id,artist,title,genre,style,rights_music,rights_radio,
                                 track_id,track_version_id,status,reviewer_id,reviewed_at)
        VALUES(:request,:artist,'Artist fixture','Title fixture','Rock','Indie',true,true,
               :track,'test-version','approved',:reviewer,now())
    """), args)


def test_existing_receipt_decision_and_distinct_reviewer_keep_privacy(studio, api, engine):  # noqa: F811
    artist, reporter, mod, independent, visitor = (login(api,950), login(api,951), login(api,952),
                                                   login(api,953), login(api,954))
    with engine.begin() as db:
        db.execute(text("UPDATE users SET role='moderator' WHERE telegram_id=952"))
        db.execute(text("UPDATE users SET role='admin' WHERE telegram_id=953"))
        _release(db, _uid(db, 950), _uid(db, 952))
    evidence = "Private evidence from the reporter"
    original = api.post(URL + "/studio/cases/test-version", headers=reporter,
                        json={"kind":"complaint","reason":evidence})
    assert original.status_code == 200
    assert evidence not in api.get(URL + "/studio/cases", headers=independent).text
    existing, = api.get(REPORTS, headers=reporter).json()["items"]
    assert existing["evidence"] == evidence
    complaint = {"kind":"track", "target":"test-version", "category":"rights", "reason":"A repeated submission"}
    assert api.post(REPORTS, headers=reporter, json=complaint).json()["id"] == existing["id"]
    item = REPORTS + "/" + existing["id"]
    for denied in (artist, visitor):
        assert api.get(item, headers=denied).status_code == 404
        assert api.get(REPORTS, headers=denied).json()["items"] == []
    assert api.get(REPORTS + "?scope=staff", headers=reporter).status_code == 403
    assert api.get(REPORTS + "?scope=staff&state=open", headers=mod).json()["items"][0][
        "id"] == existing["id"]

    answer = {"outcome":"supported", "reason":"The case is supported by submitted facts."}
    assert api.post(item + "/decision", headers=reporter, json=answer).status_code == 403
    for _ in range(2):
        assert api.post(item + "/decision", headers=mod, json=answer).status_code == 200
    visible = api.get(item, headers=artist).json()
    assert "creator" not in visible and "decider" not in visible
    assert visible["evidence"] is None and visible["can_appeal"]
    assert visible["history"][0]["reason"] == answer["reason"]

    appeal = {"reason":"Private explanation from the artist"}
    assert api.post(item + "/appeal", headers=reporter, json=appeal).status_code == 409
    for _ in range(2):
        assert api.post(item + "/appeal", headers=artist, json=appeal).status_code == 200
    assert [row["phase"] for row in api.get(item, headers=reporter).json()["history"]] == ["decision"]
    assert api.get(item, headers=mod).json()["can_review"] is False
    assert api.get(item, headers=independent).json()["can_review"] is True
    response = {"outcome":"overturn", "reason":"The second reviewer checked additional evidence."}
    assert api.post(item + "/review", headers=mod, json=response).status_code == 403
    assert api.post(item + "/review", headers=independent, json=response).status_code == 200
    public_result = api.get(item, headers=artist).json()
    assert public_result["state"] == "reviewed" and public_result["review"] == "overturn"
    assert [row["phase"] for row in public_result["history"]] == ["decision","appeal","review"]
    assert api.get(item, headers=visitor).status_code == 404
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.cases WHERE kind='complaint'")) == 1
        assert db.scalar(text("SELECT status FROM live_uploads WHERE track_version_id='test-version'")) == "approved"
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.reputation_events")) == 0
        assert appeal["reason"] not in str(db.execute(text("SELECT diff FROM audit_log")).all())


def test_accepts_visible_extended_targets_and_rejects_self_or_hidden(studio, api, engine):  # noqa: F811
    artist, reporter = login(api,960), login(api,961)
    with engine.begin() as db:
        owner = _uid(db,960)
        db.execute(text("INSERT INTO artist_profiles(user_id,name) VALUES(:artist,'Artist fixture')"), {"artist":owner})
        args = {"artist":owner, "request":uuid4()}
        post = db.scalar(text("""
            INSERT INTO zrd_extensions.community_posts(author_id,request_id,kind,title,body,links,visibility)
            VALUES(:artist,:request,'boost','Test project','Example project','[]','members') RETURNING id
        """), args)
        comment = db.scalar(text("""
            INSERT INTO zrd_extensions.community_comments(post_id,author_id,request_id,body)
            VALUES(:post,:artist,:request,'Example comment') RETURNING id
        """), {**args,"post":post})
    for kind, target in (("profile",owner), ("project",post), ("comment",comment)):
        body = {"kind":kind, "target":str(target), "category":"other", "reason":"Verified test report"}
        assert api.post(REPORTS, headers=artist, json=body).status_code == 403
        assert api.post(REPORTS, headers=reporter, json=body).status_code == 200
    with engine.begin() as db:
        db.execute(text("UPDATE zrd_extensions.community_posts SET visibility='private' WHERE id=:id"), {"id":post})
    assert api.post(REPORTS, headers=reporter, json={
        "kind":"project", "target":str(post), "category":"other", "reason":"A private source",
    }).status_code == 404
