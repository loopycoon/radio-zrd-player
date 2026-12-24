from fastapi.testclient import TestClient
from sqlalchemy import text

from services.api.main import create_app
from tests.test_api import URL, login


def test_paging_identical_small_towns(api, engine):
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO cities(canonical_name,region_name,external_ref)
            SELECT 'Посёлок','Регион '||k,'test-page-'||k
            FROM generate_series(1,63) AS k
        """))
    h = login(api, city=False)
    first = api.get(URL+"/cities", params={"q": "посёлок"}, headers=h).json()
    assert first["next_cursor"] is not None
    second = api.get(URL+"/cities", params={
        "q": "посёлок", "cursor": first["next_cursor"]
    }, headers=h).json()
    assert second["next_cursor"] is None
    assert len({c["id"] for c in first["items"] + second["items"]}) == 63
    assert len(api.get(URL+"/cities", params={"q": "регион 63"}, headers=h).json()["items"]) == 1
    assert api.patch(URL + "/me", json={"city_id": second["items"][-1]["id"]},
                     headers=h).status_code == 200


def test_separate_proxied_rate_limits(engine):
    for behind_proxy in (True, False):
        with TestClient(create_app(engine, "test", "http://testserver",
                                   local_proxy=behind_proxy)) as test:
            def failed(key):
                return test.post(URL + "/auth/telegram", json={"init_data": "x"},
                                 headers={"X-Real-IP": key}).status_code
            for _ in range(30):
                assert failed("192.0.2.1") == 401
            assert failed("192.0.2.1") == 429
            assert failed("192.0.2.2") == (401 if behind_proxy else 429)
