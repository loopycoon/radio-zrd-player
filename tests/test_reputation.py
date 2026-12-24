from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from sqlalchemy import text

from services.api.feedback import register_airing
from tests.test_api import URL, login
from tests.test_live_uploads import live  # noqa: F401
from tests.test_studio import studio  # noqa: F401

REP = URL + "/reputation"
POSTS = URL + "/community/posts"


def _uid(engine, telegram_id):
    with engine.connect() as db:
        return str(db.scalar(text("SELECT id FROM users WHERE telegram_id=:uid"), {"uid": telegram_id}))


def _feedback(api, headers, playback, text, vote=None):
    response = api.post(URL + "/feedback", headers=headers, json={
        "request_id": str(uuid4()), "station_id":"first", "sequence":1, "playback_session_id":str(playback),
        "track_version_id":"reputation-fixture", "selection":"history", "value":vote, "comment":text,
    })
    assert response.status_code == 200, response.text


def test_review_idempotency_roles_filters_and_tier_promotion(studio, api, engine):  # noqa: F811
    author, reviewer, staff, visitor = (login(api, 901), login(api, 902), login(api, 903), login(api, 904))
    owner = _uid(engine, 901)
    playback = uuid4()
    with engine.begin() as db:
        db.execute(text("UPDATE users SET role='moderator' WHERE telegram_id=903"))
        register_airing(db, "first", 1, playback, "reputation-fixture", owner)
    _feedback(api, visitor, playback, "Хорошо слышно каждый инструмент и вокал.", 1)
    assert api.get(REP, headers=visitor).json()["total"] == 0
    _feedback(api, reviewer, playback, "Припев звучит слишком громко, и мелодия тонет под ударными", -1)
    _feedback(api, reviewer, playback, "Этот отзыв без оценки относится к той же версии")
    assert api.get(REP, headers=reviewer).json()["total"] == 0
    assert api.get(REP + "/reviews", headers=visitor).json()["items"] == []
    assert api.get(REP + "/reviews?scope=moderator", headers=visitor).status_code == 403
    result = api.get(REP + "/reviews", headers=author,
                     params={"version":"reputation-fixture", "period":"day", "dislike":True})
    review, = result.json()["items"]
    assert review["dislike"] and "voter_id" not in review
    mark = REP + "/reviews/" + review["id"] + "/useful"
    payload = {"scope":"author", "airing_id":str(playback)}
    assert api.put(mark, headers=visitor, json=payload).status_code == 404
    assert api.put(mark, headers=reviewer, json={"scope":"moderator","airing_id":str(playback)}).status_code == 403
    assert api.put(mark, headers=author, json={**payload,"airing_id":str(uuid4())}).status_code == 404
    for _ in range(2):
        assert api.put(mark, headers=author, json=payload).status_code == 200
    assert api.get(REP, headers=reviewer).json()["total"] == 5
    assert api.put(mark, headers=staff, json={**payload,"scope":"moderator"}).status_code == 200
    assert api.get(REP, headers=reviewer).json()["total"] == 10
    marked, = api.get(REP + "/reviews?useful=true", headers=author).json()["items"]
    assert marked["id"] == review["id"]

    remaining = api.get(REP + "/reviews?useful=false", headers=author).json()["items"]
    assert len(remaining) == 2
    unmarked, = [r for r in remaining if r["comment"].startswith("Этот отзыв")]
    other = REP + "/reviews/" + unmarked["id"] + "/useful"
    with ThreadPoolExecutor(2) as pool:
        def claim(values):
            scope, header = values
            return api.put(other, headers=header, json={**payload, "scope":scope}).status_code
        assert list(pool.map(claim, [("moderator", staff), ("author", author)])) == [200, 200]
    assert api.get(REP, headers=reviewer).json()["total"] == 20


def _post(api, owner, **values):
    result = api.post(POSTS, headers=owner, json={
        "request_id":str(uuid4()), "kind":"event", "title":"Тест проекта", "body":"Нужна помощь с музыкой.",
        **values,
    })
    assert result.status_code == 200, result.text
    return result.json()["id"]


def test_contribution_requires_distinct_author_confirmation_and_persists_revision(studio, api, engine):  # noqa: F811
    account, artist, helper, visitor = (login(api), login(api, 911), login(api, 912), login(api, 913))
    beneficiary = _uid(engine, 912)
    assert account and visitor
    past=str(uuid4())
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.reputation_events
              (kind,source_id,beneficiary_id,actor_id,points,config_revision,evidence)
            VALUES('confirmed_project_support',:post,:uid,:owner,12,1,'materials')
        """), {"post":past,"uid":beneficiary,"owner":_uid(engine,911)})
    assert api.get(REP,headers=helper).json()["total"]==12
    assert api.get(REP+"/contributions",headers=artist).json()["items"]==[]
    retired=REP+"/contributions/"+past+"/"+beneficiary
    assert api.put(retired,headers=artist,json={"evidence":"materials"}).status_code==404

    joint = _post(api, artist, kind="collaboration", work_mode="remote", compensation="barter")
    path = POSTS + "/" + joint + "/responses"
    assert api.post(path, headers=helper, json={"body":"Участвую в работе"}).status_code == 200
    acknowledge = REP + "/contributions/" + joint + "/" + beneficiary
    assert api.put(acknowledge, headers=artist, json={"evidence":"completed"}).status_code == 409
    from tests.test_community import complete_collaboration
    assert api.patch(path + "/" + beneficiary, headers=artist, json={"state":"accepted"}).status_code == 200
    complete_collaboration(api,artist,helper)
    assert api.get(REP, headers=helper).json()["total"] == 12
    assert api.put(acknowledge, headers=artist, json={"evidence":"completed"}).status_code == 200
    assert api.get(REP, headers=helper).json()["total"] == 32
    inbox = URL + "/notifications"
    notes = api.get(inbox, headers=artist).json()["items"]
    assert {row["kind"] for row in notes} == {"response"}
    assert "Передал материалы" not in str(notes) and beneficiary not in str(notes)
    assert api.get(inbox, headers=visitor).json()["unread"] == 0
    inbox_rows = api.get(inbox, headers=helper).json()["items"]
    assert sorted(row["kind"] for row in inbox_rows) == [
        "award", "award", "response_accepted", "response_completed",
    ]
    assert all(row["href"] == "#collaboration" for row in inbox_rows if row["kind"].startswith("response_"))
    awards = [row for row in inbox_rows if row["kind"] == "award"]
    assert len(awards) == 2 and all(row["href"] == "#reputation" for row in awards)
    assert api.put(inbox+"/read/"+notes[0]["id"], headers=visitor).status_code == 404
