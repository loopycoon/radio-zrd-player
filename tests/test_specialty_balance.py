"""Private collaboration ratings reuse the current ledger and only signed participant roles."""

from tests.test_api import URL, login
from tests.test_community import GUEST, LISTENER, api, artist, complete_collaboration  # noqa: F401
from tests.test_projects import invite, proposal
from tests.test_teams import _act

DETAIL = URL + "/reputation/specialties"


def test_contribution_ledger_and_personal_review_visibility(api, engine):  # noqa: F811
    partner, handle = artist(api, engine)
    host, other, staff = login(api, LISTENER), login(api, GUEST), login(api)
    project = invite(api, host, proposal(handle))
    change = _act(api, project)
    change(partner, "accept", 1)
    assert api.get(DETAIL).status_code == 401
    assert not api.get(DETAIL,headers=partner).json()["items"]
    _, row = complete_collaboration(api, host, partner)
    revision = row["revision"]
    before = api.get(DETAIL, headers=partner)
    assert before.is_success, before.text
    assert "no-store" in before.headers["cache-control"]
    assert before.json()["specialties"] == [{"role":"Звукорежиссёр","works":1,"reviews":0,"points":0}]
    change(host, "credit", revision)
    change(partner, "review", revision+1, note="Приватный ответ")
    change(host, "review", revision+2, note="Чистый баланс")
    change(host, "review", revision+3, note="Отличное сведение")
    change(partner, "archive", revision+4)
    for _ in range(2):
        response = api.get(DETAIL,headers=partner)
        assert response.is_success, response.text
        body = response.json()
        assert body["specialties"] == [{"role":"Звукорежиссёр","works":1,"reviews":1,"points":20}]
        work, = body["items"]
        assert work["reviews"] == [{"role":"Автор", "body":"Отличное сведение"}]
        assert "Приватный ответ" not in str(work) and "terms" not in work
        assert work["points"] == api.get(URL+"/reputation",headers=partner).json()["total"]
    assert "Приватный ответ" in api.get(DETAIL,headers=host).text
    for headers in (other,staff):
        assert not api.get(DETAIL,headers=headers,params={"uid":handle}).json()["items"]
    change(host, "dispute", revision+5, note="Для проверки")
    after = api.get(DETAIL,headers=partner).json()
    assert after == {"items":[],"has_more":False,"specialties":[]}
