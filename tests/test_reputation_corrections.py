from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from sqlalchemy import text

from services.api.feedback import register_airing
from tests.test_api import CONFIG, login
from tests.test_live_uploads import live  # noqa: F401
from tests.test_reputation import REP, _feedback, _uid
from tests.test_studio import studio  # noqa: F401

AWARDS = REP + "/awards"
CANCEL = REP + "/corrections"
FLAG = "feature_flags.reputation_corrections"


def test_reversal_is_confirmed_by_owner_scoped_to_original_tiers_and_once_only(studio, api, engine):  # noqa: F811
    owner = login(api)
    author, reviewer, staff = [login(api, n) for n in (9101,9102,9103)]
    mark_id = uuid4()
    artist = _uid(engine,9101)
    with engine.begin() as db:
        db.execute(text("UPDATE users SET role='admin' WHERE telegram_id=9103"))
        register_airing(db, "first", 1, mark_id, "reputation-fixture", artist)
    _feedback(api, reviewer, mark_id, "Полезно проверить громкость второго куплета.")
    review, = api.get(REP + "/reviews", headers=author).json()["items"]
    path = REP + "/reviews/" + review["id"] + "/useful"
    body = {"scope":"author","airing_id":str(mark_id)}
    assert api.put(path, headers=author, json=body).status_code == 200
    assert api.get(AWARDS, headers=owner).status_code == 409
    assert api.get(AWARDS, headers=staff).status_code == 403
    assert api.patch(CONFIG, headers=owner, json={
        "expected_revision":1, "reason":"Check corrections", "patch":{FLAG:True},
    }).status_code == 200
    assert api.get(REP, headers=owner).json()["can_correct"]
    assert "can_correct" not in api.get(REP, headers=staff).json()
    award, = api.get(AWARDS, headers=owner).json()["items"]
    assert award["total"] == 5 and "source_id" not in award and "beneficiary_id" not in award
    old = {"ids":award["ids"], "total":5, "reason":"mistake", "confirm":True}
    assert api.put(path, headers=staff, json={**body, "scope":"moderator"}).status_code == 200
    assert api.post(CANCEL, headers=owner, json=old).status_code == 409
    updated, = api.get(AWARDS, headers=owner).json()["items"]
    assert len(updated["ids"]) == 2 and updated["total"] == 10
    current = {**old, "ids":updated["ids"], "total":10}
    for bad in [{"confirm":False}, {"reason":"custom penalty"}, {"total":-500}, {"ids":[]}, {"actor_id":artist}]:
        assert api.post(CANCEL, headers=owner, json={**current, **bad}).status_code == 422
    for headers in [reviewer,staff,author]:
        assert api.post(CANCEL, headers=headers, json=current).status_code == 403
    assert api.get(REP, headers=reviewer).json()["total"] == 10

    def undo(_):
        row = api.post(CANCEL, headers=owner, json=current)
        assert row.status_code == 200, row.text
        return row.json()

    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(undo,[0,1])
    assert a == b and a["points"] == -10
    assert api.get(AWARDS, headers=owner).json()["items"] == []
    history = api.get(REP,headers=reviewer).json()
    assert history["total"] == 0
    assert sorted(i["points"] for i in history["items"]) == [-10,5,5]
    assert api.put(path, headers=author, json=body).status_code == 409
    corrected, = api.get(REP + "/reviews", headers=author).json()["items"]
    assert corrected["corrected"] and not corrected["marked"] and not corrected["points"]
    assert api.post(CONFIG + "/rollback", headers=owner, json={
        "revision":1, "expected_revision":2, "reason":"Disable corrections",
    }).status_code == 200
    assert api.post(CANCEL, headers=owner, json=current).status_code == 409
    assert api.get(REP,headers=reviewer).json()["total"] == 0
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.reputation_events")) == 2
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.effective_reputation")) == 0
        assert db.scalar(text("SELECT count(*) FROM audit_log WHERE action='reputation.corrected'")) == 1
        assert not db.scalar(text("""
            SELECT has_table_privilege('zrd_runtime','zrd_extensions.reputation_corrections','UPDATE')
                OR has_table_privilege('zrd_runtime','zrd_extensions.reputation_corrections','DELETE')
        """))
