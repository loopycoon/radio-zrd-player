from sqlalchemy import text

from tests.test_api import URL, api, engine, login  # noqa: F401
from tests.fixtures import OWNER_ID


def test_t22_staff_revocation(api, engine):  # noqa: F811
    owner = login(api)
    ordinary = login(api, 31)
    other = login(api, 32)
    with engine.begin() as db:
        people = dict(db.execute(text("SELECT telegram_id, id FROM users")).all())

    def change(actor, uid, rev, role=None, cap=None, enable=True):
        body = {"reason": "Тест отзыва", "expected_revision": rev}
        if role:
            body.update(role=role)
        else:
            body.update(capability=cap, enable=enable)
        path = f"{URL}/admin/users/{people[uid]}/" + ("role" if role else "grants")
        return api.post(path, headers=actor, json=body).status_code

    def can(headers):
        return api.get(URL + "/me/capabilities", headers=headers)

    assert api.get(URL + "/admin/users", headers=ordinary).status_code == 403
    assert change(ordinary, 31, 1, "admin") == 403
    assert change(owner, OWNER_ID, 1, "user") == 403
    assert change(owner, 31, 1, "owner") == 422
    assert change(owner, 31, 1, "admin") == 200
    assert can(ordinary).status_code == 401
    admin = login(api, 31)
    assert change(admin, OWNER_ID, 1, "user") == 403
    assert change(admin, 32, 1, "admin") == 403
    assert change(admin, 31, 2, "user") == 403
    assert change(admin, 32, 1, "moderator") == 200
    assert can(other).status_code == 401
    moderator = login(api, 32)
    assert "stations" not in can(moderator).json()["capabilities"]
    assert change(moderator, 31, 2, "user") == 403
    assert change(admin, 32, 2, cap="stations") == 403
    for invalid in ("assign_admin", "assign_moderator", "config", "first_track", "audit", "shell"):
        assert change(owner, 32, 2, cap=invalid) == 403
    assert change(owner, 32, 2, cap="stations") == 200
    assert change(owner, 32, 2, cap="stations") == 409
    assert can(moderator).status_code == 401
    moderator = login(api, 32)
    assert "stations" in can(moderator).json()["capabilities"]
    assert change(owner, 32, 3, cap="stations", enable=False) == 200
    assert can(moderator).status_code == 401
    moderator = login(api, 32)
    assert "stations" not in can(moderator).json()["capabilities"]
    assert change(owner, 31, 2, "user") == 200
    assert can(admin).status_code == 401
    assert api.get(URL + "/admin/audit", headers=moderator).status_code == 403
    audit = api.get(URL + "/admin/audit", headers=owner).json()["items"]
    assert len(audit) == 5
    assert all(row["reason"] == "Тест отзыва" for row in audit)
    assert all("telegram_id" not in row for row in audit)
