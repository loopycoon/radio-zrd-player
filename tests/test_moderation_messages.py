"""Use real PostgreSQL and HTTP. Telegram media delivery is stubbed by the studio fixture."""

from uuid import uuid4

from sqlalchemy import text

from tests.test_api import login
from tests.test_live_uploads import (AUTHOR, REVIEW, UPLOAD, _draft, _error, _review,
                                     _submit, live, mp3)  # noqa: F401
from tests.test_studio import meta, studio  # noqa: F401


def test_private_clarification_and_documented_rejection(studio, mp3, engine):  # noqa: F811
    api = studio.api
    reviewer, author = login(api), login(api, AUTHOR)
    review_list = REVIEW
    author_path = f"{UPLOAD}/moderation"
    upload = _draft(api, author, details=meta())
    assert _submit(api, author, upload, mp3[0]).status_code == 200
    review_path = f"{review_list}/{upload}"
    answer_path = f"{UPLOAD}/{upload}/clarification"
    question = {"decision": "clarification", "request_id": str(uuid4()),
                "message": "Укажите соавторов записи."}
    _error(api.post(review_path, json=question, headers=author), 403, "forbidden")
    for _ in range(2):
        assert api.post(review_path, json=question, headers=reviewer).json() == {
            "status": "clarification"
        }
    _error(api.post(review_path, json={**question, "message": "Другой текст"}, headers=reviewer),
           409, "request_conflict")
    _error(_review(api, reviewer, upload), 409, "clarification_pending")
    _error(api.post(review_path, json={**question, "request_id": str(uuid4())}, headers=reviewer),
           409, "clarification_pending")
    assert api.get(author_path, headers=reviewer).json() == {"items": []}
    item = api.get(author_path, headers=author).json()["items"][0]
    assert item["status"] == "pending" and item["messages"][0]["id"] == question["request_id"]
    assert item["messages"][0]["message"] == question["message"]
    answer = {"request_id": str(uuid4()), "reply_to": question["request_id"],
              "message": "У записи два соавтора."}
    _error(api.post(answer_path, json=answer, headers=reviewer), 404, "not_found")
    _error(api.post(answer_path, json={**answer, "reply_to": str(uuid4())}, headers=author),
           409, "clarification_closed")
    for _ in range(2):
        assert api.post(answer_path, json=answer, headers=author).json() == {"status": "answered"}
    _error(_review(api, reviewer, upload, "rejected"), 422, "moderation_message_required")
    rejection = {"decision": "rejected", "request_id": str(uuid4()),
                 "message": "Требуется подтверждение прав соавторов."}
    for _ in range(2):
        assert api.post(review_path, json=rejection, headers=reviewer).json() == {"status": "rejected"}
    item = api.get(author_path, headers=author).json()["items"][0]
    assert item["status"] == "rejected"
    assert [row["kind"] for row in item["messages"]] == ["rejected", "answer", "clarification"]
    assert item["messages"][0]["message"] == rejection["message"]
    review = api.get(review_list, headers=reviewer).json()
    assert review["moderation_messages"] and review["items"][0]["messages"] == item["messages"]
    with engine.begin() as db:
        audit = db.execute(text("SELECT action,diff,reason FROM audit_log ORDER BY created_at")).all()
        assert {row.action for row in audit} == {
            "artist.publish", "tracks.clarification", "tracks.clarification_answer", "tracks.review"
        }
        assert len(audit) == 4
        assert all(rejection["message"] not in str(row) and answer["message"] not in str(row)
                   for row in audit)
        assert db.scalar(text("""
            SELECT NOT has_table_privilege('zrd_runtime','zrd_extensions.moderation_messages','UPDATE')
        """))
