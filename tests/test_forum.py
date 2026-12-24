"""Private previews, offline queue and versioned forum configuration on PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from sqlalchemy import text

from services.api.feedback import register_airing
from services.bot.menu import GROUP
from tests.test_api import URL, login
from tests.test_live_uploads import (AUTHOR, _draft, _error, _review, _role,
                                     _submit, live, mp3)  # noqa: F401
from tests.test_studio import meta, studio  # noqa: F401

FORUM = URL + "/forum"
CHANNEL = -GROUP - 1_000_000_000_000


def test_restricted_config_and_idempotent_airing_queue(studio, mp3, engine):  # noqa: F811
    api = studio.api
    author, owner = login(api, AUTHOR), login(api)
    _error(api.get(FORUM, headers=author), 403, "forbidden")
    config = api.get(FORUM, headers=owner).json()
    assert config["forum_id"] == GROUP and config["queue_enabled"] is False
    assert (config["delivery"], config["topic_verification"]) == ("disabled", "unconfirmed")
    assert config["bindings"] == {} and config["queue"] == []
    upload = _draft(api, author, details=meta())
    assert _submit(api, author, upload, mp3[0]).status_code == 200
    assert _review(api, owner, upload).status_code == 200
    airing = uuid4()
    with engine.begin() as db:
        version = db.execute(text("""
            SELECT owner_id,track_version_id FROM live_uploads WHERE upload_id=:id
        """), {"id": upload}).one()
        register_airing(db, "main", 1, airing, version.track_version_id, version.owner_id)
    chosen = {"kind": "airing", "source": str(airing)}
    candidate = api.get(FORUM + "/sources?kind=airing", headers=owner).json()["items"][0]
    assert candidate["id"] == str(airing) and candidate["sequence"] == 1 and candidate["station"] == "main"
    before = api.post(FORUM + "/preview", headers=owner, json=chosen).json()
    assert before["thread_id"] is None
    assert before["version_id"] == version.track_version_id and before["airing_id"] == airing.hex
    assert "Тестовый проект" in before["text"] and "https://t.me/" in before["launch_url"]
    _error(api.post(FORUM + "/queue", headers=owner, json={**chosen, "digest": before["digest"]}),
           409, "forum_queue_disabled")
    binding = {"revision": 0, "queue_enabled": True, "bindings": [
        {"key": "airing:main", "message_link": f"https://t.me/c/{CHANNEL}/42/600"}
    ]}
    _role(engine, "admin")
    staff = login(api, AUTHOR)
    assert api.post(FORUM + "/preview", headers=staff, json=chosen).status_code == 200
    _error(api.put(FORUM + "/settings", headers=staff, json=binding), 403, "forbidden")
    foreign = {**binding, "bindings": [
        {"key": "airing:main", "message_link": f"https://t.me/c/{CHANNEL + 1}/42/600"}
    ]}
    _error(api.put(FORUM + "/settings", headers=owner, json=foreign), 422, "forum_topic_invalid")
    duplicate = {**binding, "bindings": binding["bindings"] * 2}
    _error(api.put(FORUM + "/settings", headers=owner, json=duplicate), 422, "forum_duplicate_binding")
    configured = api.put(FORUM + "/settings", headers=owner, json=binding).json()
    assert configured["revision"] == 1 and configured["bindings"] == {"airing:main": 42}
    assert "t.me/c" not in str(configured)
    _error(api.put(FORUM + "/settings", headers=owner, json=binding), 409, "stale_revision")
    _error(api.post(FORUM + "/queue", headers=staff, json={**chosen, "digest": before["digest"]}),
           409, "forum_preview_stale")
    ready = api.post(FORUM + "/preview", headers=staff, json=chosen).json()
    assert ready["thread_id"] == 42
    body = {**chosen, "digest": ready["digest"]}

    def enqueue(_):
        response = api.post(FORUM + "/queue", headers=staff, json=body)
        assert response.status_code == 200, response.text
        return response.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, retry = pool.map(enqueue, [1, 2])
    assert first == retry and first["state"] == "queued"
    assert first["forum_id"] == GROUP and first["card"]["version_id"] == version.track_version_id
    binding.update(revision=1, queue_enabled=False)
    assert api.put(FORUM + "/settings", headers=owner, json=binding).status_code == 200
    assert enqueue(0) == first
    for _ in range(2):
        response = api.delete(FORUM + "/queue/" + first["id"], headers=staff)
        assert response.status_code == 200 and response.json()["status"] == "cancelled"
    assert enqueue(0)["state"] == "cancelled"
    with engine.begin() as db:
        actions = db.execute(text("SELECT action FROM audit_log WHERE action LIKE 'forum.%'")).scalars().all()
        assert sorted(actions) == ["forum.cancel", "forum.queue", "forum.settings", "forum.settings"]
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.forum_queue")) == 1
        assert db.scalar(text("""
            SELECT NOT has_table_privilege('zrd_runtime','zrd_extensions.forum_queue','DELETE')
        """))


def test_chart_and_community_use_only_eligible_source_data(studio, mp3, engine):  # noqa: F811
    api = studio.api
    author, owner = login(api, AUTHOR), login(api)
    _error(api.post(FORUM + "/preview", headers=owner, json={"kind": "chart"}), 404, "forum_no_chart")
    upload = _draft(api, author, details=meta())
    assert _submit(api, author, upload, mp3[0]).status_code == 200
    assert _review(api, owner, upload).status_code == 200
    air, project, secret = uuid4(), uuid4(), uuid4()
    with engine.begin() as db:
        version = db.execute(text("""
            SELECT owner_id,track_version_id FROM live_uploads WHERE upload_id=:id
        """), {"id": upload}).one()
        register_airing(db, "main", 1, air, version.track_version_id, version.owner_id)
        db.execute(text("""
            WITH voters AS (
                INSERT INTO users(telegram_id) SELECT 810000+n FROM generate_series(1,10) n RETURNING id
            )
            INSERT INTO feedback_requests(voter_id,request_id,body_hash)
            SELECT id,gen_random_uuid(),:hash FROM voters
        """), {"hash": b"a" * 32})
        db.execute(text("""
            INSERT INTO feedback_events(voter_id,request_id,playback_session_id,track_version_id,
                                        selection,value,active,revision)
            SELECT voter_id,request_id,:air,:version,'cursor',1,true,1 FROM feedback_requests
        """), {"air": air, "version": version.track_version_id})
        db.execute(text("""
            INSERT INTO zrd_extensions.community_posts
                (id,author_id,request_id,kind,title,body,links,visibility)
            VALUES(:project,:uid,gen_random_uuid(),'boost','Открытый проект','Частный черновик тела',
                '["https://example.invalid/"]','members'),
                  (:secret,:uid,gen_random_uuid(),'boost','Скрытый проект','Оставить в приложении','[]','private')
        """), {"project": project, "secret": secret, "uid": version.owner_id})
    chart = api.post(FORUM + "/preview", headers=owner, json={"kind": "chart"}).json()
    assert "10 оценок" in chart["text"] and chart["thread_id"] is None
    assert api.get(FORUM+"/sources?kind=boost",headers=owner).status_code==422
    for target in (project,secret):
        assert api.post(FORUM+"/preview",headers=owner,json={"kind":"boost","source":str(target)}).status_code==422
