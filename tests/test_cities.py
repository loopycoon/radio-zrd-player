import hashlib
from datetime import date
from io import BytesIO

import pytest
from sqlalchemy import text

from services.api import cities
from tests.fixtures import OWNER_ID
from tests.test_api import URL, login

HEADER = b"external_id,canonical_name,region_name\n"
ROWS = "Q1,Бережок,Первая область\nQ2,Бережок,Вторая область\nQ3,Малый Лог,Первый край\n"
RELEASE = date(2026, 1, 1)


def load(payload, **options):
    params = dict(
        source="wikidata", license_id="CC0-1.0", release=RELEASE,
        sha256=hashlib.sha256(payload).hexdigest(),
    )
    return cities.import_csv(BytesIO(payload), **(params | options))


def test_t02_manual_search_and_preserve_uuid(api, engine):
    data = b"\xef\xbb\xbf" + HEADER + ROWS.encode()
    assert load(data)["applied"] is False
    with engine.begin() as db:
        with pytest.raises(PermissionError):
            load(data, db=db, owner_id=123)
        args = dict(db=db, owner_id=OWNER_ID)
        assert load(data, **args)["changed"] == 3
        assert load(data, **args)["changed"] == 0
    headers = login(api, uid=120, city=False)
    assert api.get(URL + "/cities").status_code == 401
    both = api.get(URL + "/cities", params={"q": "бережок"}, headers=headers).json()["items"]
    assert {row["region_name"] for row in both} == {"Первая область", "Вторая область"}
    assert all("external_ref" not in row for row in both)
    small = api.get(URL + "/cities", params={"q": "малый лог"}, headers=headers).json()["items"]
    assert len(small) == 1
    chosen = small[0]["id"]
    assert api.patch(URL + "/me", json={"city_id": chosen}, headers=headers).status_code == 200
    with engine.begin() as db:
        db.execute(text("UPDATE cities SET active=false WHERE external_ref='wikidata:Q2'"))
        newer = data.replace("Лог".encode(), "Яр".encode())
        assert load(newer, db=db, owner_id=OWNER_ID, release=date(2026, 1, 2))["changed"] == 1
        with pytest.raises(ValueError, match="stale_release"):
            load(data, db=db, owner_id=OWNER_ID)
        assert db.scalar(text("SELECT count(*) FROM audit_log WHERE action='cities.import.wikidata'")) == 3
    assert api.get(URL + "/me", headers=headers).json()["city_id"] == chosen
    renamed = api.get(URL + "/cities", params={"q": "малый яр"}, headers=headers).json()["items"]
    assert renamed[0]["id"] == chosen
    active = api.get(URL + "/cities", params={"q": "бережок"}, headers=headers).json()["items"]
    assert len(active) == 1


def test_gar_csv_and_atomic_duplicate_failure(engine):
    row = '12345678-9abc-4def-8012-345678901234,Село,"Регион, район"\n'
    data = HEADER + row.encode()
    args = dict(source="gar", license_id="FNS-open-data", owner_id=OWNER_ID)
    with engine.begin() as db:
        with pytest.raises(ValueError, match="duplicate_reference"):
            load(data + row.upper().encode(), db=db, **args)
        assert db.scalar(text("SELECT count(*) FROM cities WHERE external_ref LIKE 'gar:%'")) == 0
        assert load(data, db=db, **args)["changed"] == 1


def test_city_import_audit_owner_panel_contract(engine, api):
    payload = HEADER + ROWS.encode()
    for day in (1, 2):
        with engine.begin() as db:
            load(payload, db=db, owner_id=OWNER_ID, release=date(2026, 1, day))
    response = api.get(URL + "/admin/audit", headers=login(api))
    assert response.status_code == 200
    entries = response.json()["items"]
    assert len(entries) == 2
    for item in entries:
        assert item["action"] == "cities.import.wikidata"
        assert all(isinstance(pair, list) and len(pair) == 2 for pair in item["diff"].values())
    assert entries[1]["diff"]["rows"] == ["—", 3]
    assert entries[0]["diff"]["release"] == ["2026-01-01", "2026-01-02"]
    assert entries[0]["diff"]["changed"] == [3, 0]


@pytest.mark.parametrize("data", [
    b"", HEADER, HEADER + b"\xff", b"wrong,columns\n",
    HEADER + b"Q1,Name,\n", HEADER + b"Q2,Bad,Region,Overflow\n",
    HEADER + b'Q1,"unclosed,region\n', HEADER + b"Q1,\\N,Region\n",
    HEADER + b"Q1,=COMMAND(),Region\n", HEADER + b"Q1,<script>,Region\n",
    HEADER + b"Q1,abc\x00,Region\n", HEADER + b"Q-3,Name,Region\n",
])
def test_bad_csv(data):
    with pytest.raises(ValueError):
        load(data)


def test_integrity_license_and_limits(monkeypatch):
    data = HEADER + ROWS.encode()
    for params in [{"license_id": ""}, {"sha256": "bad"}, {"release": date.max}]:
        with pytest.raises(ValueError):
            load(data, **params)
    monkeypatch.setattr(cities, "MAX_ROWS", 1)
    with pytest.raises(ValueError, match="invalid_row_or_limit"):
        load(data)
    monkeypatch.setattr(cities, "MAX_BYTES", 16)
    with pytest.raises(ValueError, match="oversized_dataset"):
        load(data)
