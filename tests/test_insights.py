"""Staff statistics tested against the same authenticated API and PostgreSQL schema."""

from uuid import uuid4

from sqlalchemy import text

from services.api import insights
from services.api.feedback import register_airing
from tests.test_api import URL, login
from tests.test_live_uploads import (AUTHOR, REVIEW, _draft, _error, _review, _role,
                                     _submit, live, mp3)  # noqa: F401
from tests.test_studio import meta, studio  # noqa: F401

INSIGHTS = URL + "/admin/insights"


def test_staff_statistics_use_database_counts_and_hide_owner_details(live, mp3, engine):  # noqa: F811
    api = live.api
    author, owner = login(api, AUTHOR), login(api)
    _error(api.get(INSIGHTS, headers=author), 403, "forbidden")
    _error(api.get(INSIGHTS + "/services", headers=author), 403, "forbidden")
    upload = _draft(api, author)
    assert _submit(api, author, upload, mp3[0]).status_code == 200
    assert _review(api, owner, upload).status_code == 200
    before = api.get(INSIGHTS, headers=owner)
    assert before.status_code == 200 and before.headers["cache-control"] == "no-store"
    summary = before.json()
    assert summary["accounts"] == {"accounts": 2, "accounts_24h": 2}
    assert summary["uploads"]["approved"] == 1 and summary["approved_unplayed"] == 1
    assert summary["airings_24h"] == {"starts": 0, "distinct_versions": 0}
    assert summary["last_main_airing"] is None and summary["awaiting_clarification"] is None
    assert summary["modules"]["media"] == "schema_unavailable" and summary["forum_pending"] is None
    assert "owner_view" in summary and summary["owner_view"]["configuration"] == 1
    _role(engine, "admin")
    staff = login(api, AUTHOR)
    with engine.begin() as db:
        version = db.execute(text("""
            SELECT owner_id,track_version_id FROM live_uploads WHERE upload_id=:id
        """), {"id": upload}).one()
        for sequence in (1, 2):
            register_airing(db, "main", sequence, uuid4(), version.track_version_id, version.owner_id)
    staff_summary = api.get(INSIGHTS, headers=staff).json()
    assert staff_summary["airings_24h"] == {"starts": 2, "distinct_versions": 1}
    assert staff_summary["approved_unplayed"] == 0 and staff_summary["last_main_airing"]["started_at"]
    assert "owner_view" not in staff_summary and "listeners" not in staff_summary
    assert version.track_version_id not in str(staff_summary) and upload not in str(staff_summary)


def test_owner_cache_aggregates_real_bytes_and_never_returns_paths(live):  # noqa: F811
    api = live.api
    owner = login(api)
    artwork = api.app.state.studio_artwork
    source = artwork.pool.cache
    with artwork.cache_lock:
        now = insights.monotonic()
        artwork.cache["private-file"] = (now + 10, b"data")
        artwork.cache["expired-data"] = (now - 10, b"expired")
    with source.store([b"preview"], limit=16):
        state = api.get(INSIGHTS, headers=owner).json()["owner_view"]
        assert state["cache"]["image_entries"] == 1 and state["cache"]["image_bytes"] == 4
        assert state["cache"]["temporary_media"]["files"] >= 1
        assert state["cache"]["temporary_media"]["bytes"] >= 7
        assert state["volume"]["scope"] == "api_preview_cache"
        assert state["volume"]["total_bytes"] >= state["volume"]["free_bytes"] >= 0
        assert str(source.root) not in str(state) and "private-file" not in str(state)


def test_module_readiness_and_pending_clarification(studio, mp3):  # noqa: F811
    api = studio.api
    owner, author = login(api), login(api, AUTHOR)
    upload = _draft(api, author, details=meta())
    assert _submit(api, author, upload, mp3[0]).status_code == 200
    assert api.post(f"{REVIEW}/{upload}", headers=owner, json={
        "decision": "clarification", "request_id": str(uuid4()), "message": "Укажите соавторов."
    }).status_code == 200
    data = api.get(INSIGHTS, headers=owner).json()
    assert data["uploads"]["pending"] == data["awaiting_clarification"] == 1
    assert data["modules"]["media"] == data["modules"]["moderation"] == "available"
    assert "Укажите соавторов" not in str(data)


def test_services_only_run_for_configured_runtime_and_keep_evidence_scoped(live, monkeypatch):  # noqa: F811
    api = live.api
    owner = login(api)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    checked = []
    monkeypatch.setattr(insights, "_scheduler_status", lambda: checked.append("scheduler") or "checks_passed")
    monkeypatch.setattr(insights, "_icecast_status", lambda: checked.append("icecast") or "tcp_reachable")
    path = INSIGHTS + "/services"
    local = api.get(path, headers=owner).json()
    assert local["scheduler"] == local["icecast"] == "not_checked" and checked == []
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://radio-zrd.example.invalid")
    deployed = api.get(path, headers=owner).json()
    assert checked == ["scheduler", "icecast"]
    assert deployed["scheduler"] == "checks_passed" and deployed["redis"] == "checked_by_scheduler"
    assert deployed["icecast"] == "tcp_reachable"
    assert deployed["liquidsoap"] == deployed["telegram"] == "not_checked"
