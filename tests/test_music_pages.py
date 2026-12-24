"""Music cursors must stay inside the current viewer, filters and Owner settings."""

from uuid import uuid4

from sqlalchemy import text

from services.api.music import PAGE
from tests.test_api import CONFIG, URL, login

MUSIC = URL + "/music"


def test_music_cursor_visibility_and_toggle(api, engine):
    owner, author, visitor = login(api), login(api, 503), login(api, 504)
    uid = api.get(MUSIC + "/me", headers=author).json()["artist_id"]
    profile = MUSIC + "/artists/" + uid
    ids = sorted(str(uuid4()) for _ in range(PAGE + 3))
    with engine.begin() as db:
        db.execute(
            text("""
                INSERT INTO releases
                    (id, owner_id, kind, title, release_date, genre, style, visible, links)
                VALUES (:id, :uid, 'single', 'Проверка', '2026-01-01', 'Rock', :style, :visible, '[]')
            """),
            [
                {"id": key, "uid": uid, "style": "Pop" if i == 1 else "Indie", "visible": i != 0}
                for i, key in enumerate(ids)
            ],
        )

    def read(**params):
        response = api.get(profile, params={"style": "indie", **params}, headers=visitor)
        assert response.status_code == 200
        data = response.json()
        return [row["id"] for row in data["releases"]], data["next_cursor"]

    for order, expected in [("asc", ids[2:]), ("desc", ids[2:][::-1])]:
        first, cursor = read(order=order)
        assert first == expected[:PAGE] and cursor == first[-1]
        assert read(order=order, cursor=cursor) == (expected[PAGE:], None)
    for outside in (ids[0], ids[1], str(uuid4())):
        assert read(cursor=outside) == ([], None)
    assert read(favorites=True, cursor=ids[3]) == ([], None)
    assert api.get(profile + "?cursor=bad", headers=visitor).status_code == 422

    def toggle(revision, enabled):
        body = {
            "expected_revision": revision,
            "reason": "Проверка видимости музыки",
            "patch": {"feature_flags.artist_music": enabled},
        }
        assert api.patch(CONFIG, headers=author, json=body).status_code == 403
        assert api.patch(CONFIG, headers=owner, json=body).status_code == 200

    toggle(1, False)
    assert api.get(profile, params={"cursor": cursor}, headers=visitor).status_code == 403
    assert api.get(MUSIC + "/favorites", headers=visitor).status_code == 403
    assert api.put(MUSIC + "/me/name", headers=author, json={"name": "Тест"}).status_code == 403
    toggle(2, True)
    assert read(cursor=cursor) == ([ids[2]], None)
    assert api.get(MUSIC + "/me", headers=author).json()["name"] == ""
