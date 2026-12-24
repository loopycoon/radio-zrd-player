"""Verify authenticated, account-scoped reads and field-level updates."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from sqlalchemy import text

from services.api.feedback import register_airing
from tests.test_api import URL, login
from tests.test_live_uploads import AUTHOR, _error, live  # noqa: F401
from tests.test_studio import studio  # noqa: F401

PATH = URL + "/radio/player-preferences"
DEFAULTS = {"station_id": None, "volume": 15, "visualization": "off", "autoplay": True}


def test_defaults_and_validation(studio, engine):  # noqa: F811
    api = studio.api
    author = login(api, AUTHOR)
    _error(api.get(PATH), 401, "invalid_session")
    assert api.get(PATH, headers=author).json() == DEFAULTS
    with engine.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.player_preferences")) == 0
    bad = [{"volume": -1}, {"volume": 101}, {"volume": True}, {"volume": "50"},
           {"visualization": "fake"}, {"autoplay": None}, {"autoplay": "false"},
           {"station_id": "../../radio"}, {"station_id": "https://example.test/"},
           {"user_id": str(uuid4())}]
    for body in bad:
        _error(api.patch(PATH, json=body, headers=author), 422, "invalid_body")
    _error(api.patch(PATH, json={"station_id": "unknown"}, headers=author), 422, "unknown_station")
    assert api.patch(PATH, json={}, headers=author).json() == DEFAULTS
    assert api.patch(PATH, json={"volume": 0, "station_id": "main"}, headers=author).json() == {
        **DEFAULTS, "volume": 0, "station_id": "main"
    }


def test_concurrent_partial_updates_preserve_the_account_scope(studio, engine):  # noqa: F811
    api = studio.api
    author, owner = login(api, AUTHOR), login(api)
    with engine.begin() as db:
        uid = db.scalar(text("SELECT id FROM users WHERE telegram_id=:uid"), {"uid": AUTHOR})
        register_airing(db, "verified-station", 1, uuid4(), uuid4(), uid)

    def update(edit):
        response = api.patch(PATH, json=edit, headers=author)
        assert response.status_code == 200, response.text

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(update, ({"station_id": "verified-station"}, {"volume": 66, "autoplay": False})))
    update({"visualization": "spectrum"})
    assert api.get(PATH, headers=author).json() == {
        "station_id": "verified-station", "volume": 66, "autoplay": False, "visualization": "spectrum"
    }
    assert api.get(PATH, headers=owner).json() == DEFAULTS
    for _ in range(2):
        assert api.patch(PATH, json={"station_id": None}, headers=author).json()["station_id"] is None
    with engine.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.player_preferences")) == 1
        assert db.scalar(text("""
            SELECT NOT has_table_privilege('zrd_runtime','zrd_extensions.player_preferences','DELETE')
        """))
