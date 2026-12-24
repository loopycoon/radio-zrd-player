"""Coverage of manual canonicalisation and the opt-in, fixed settlement snapshot."""
import hashlib
from io import BytesIO
import secrets

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from services.api import cities, city_directory, city_ops, city_search
from services.api.main import create_app
from tests.fixtures import MemberFixture, OWNER_ID
from tests.test_api import URL, ORIGIN, login


HEAD = "external_id,canonical_name,region_name\n"
DATA = (HEAD+"12345678-9abc-4def-8012-345678901234,Ижевск,Удмуртская Республика\n"
        "12345678-9abc-4def-8012-345678901232,Москва,Тверская область\n"
        "12345678-9abc-4def-8012-345678901231,Москва,Москва\n"
        "12345678-9abc-4def-8012-345678901235,Пычас,Удмуртская Республика\n").encode()


@pytest.fixture
def beta(engine):
    secret = secrets.token_hex(32)
    app = create_app(engine, secret, ORIGIN, membership_client=MemberFixture(),
                     closed_ids=(OWNER_ID, 9720))
    with TestClient(app) as client:
        client.synthetic_secret = secret
        yield client


def test_manual_login_repeat_match_and_permissions(beta,engine,api):
    old_header = login(api,city=False)
    assert not api.get(URL+"/cities",headers=old_header).json()["manual_allowed"]
    auth = login(beta,uid=9720,city=False)

    def manual(name, region):
        return beta.post(URL+"/cities/manual",headers=auth,json={"city":name,"region":region})

    first = manual("Ижевск", "Удмуртия").json()["city_id"]
    with engine.begin() as db:
        result = cities.import_csv(BytesIO(DATA),source="gar",release=city_directory.DATE,license_id="FNS-open-data",
                                   sha256=hashlib.sha256(DATA).hexdigest(),db=db,owner_id=OWNER_ID)
        assert result["matched"]==1
    page = beta.get(URL+"/cities?q=ижеВск",headers=auth).json()
    assert page["manual_allowed"] and page["gar_release"]==str(city_directory.DATE)
    assert [c["id"] for c in page["items"]]==[first]
    assert manual(" ИЖЕВСК  ","удмуртская республика").json()["city_id"]==first
    result = beta.get(URL+"/cities?q=Москва",headers=auth).json()["items"]
    assert [r["region_name"] for r in result]==["Москва","Тверская область"]
    assert manual("Москва", "г. Москва").json()["city_id"]==result[0]["id"]
    assert manual("Москва", "Тверская обл.").json()["city_id"]==result[1]["id"]
    new=manual("Ёлки","Иной регион").json()["city_id"]
    assert manual("елки","Иной регион").json()["city_id"]==new
    assert beta.post(URL+"/auth/logout",headers=auth).is_success
    auth=login(beta,uid=9720,city=False)
    assert beta.get(URL+"/me",headers=auth).json()["city_id"]==new
    with engine.begin() as db:
        db.execute(text("UPDATE cities SET active=false WHERE id=:id"),{"id":first})
    assert manual("Ижевск","Удмуртия").status_code==422
    assert beta.get(URL+"/me",headers=auth).json()["city_id"]==new


def test_read_only_directory_selection_and_no_reassignment(engine, beta, monkeypatch):
    monkeypatch.setattr(city_directory,"COUNT",4)
    monkeypatch.setattr(city_directory,"SHA256",hashlib.sha256(DATA).hexdigest())
    with pytest.raises(ValueError,match="checksum_mismatch"):
        city_directory.Directory(DATA[:-1])
    directory = city_directory.Directory(DATA)
    monkeypatch.setattr(city_search,"directory",lambda:directory)
    monkeypatch.setattr(city_ops,"directory",lambda:directory)
    h = login(beta,uid=9720,city=False)
    with engine.begin() as db:
        db.execute(text("DELETE FROM cities WHERE external_ref LIKE 'test-%'"))
        item=db.scalar(text("""
            INSERT INTO cities(canonical_name,region_name,external_ref)
            VALUES ('Ижевск','Удмуртия','manual:old') RETURNING id
        """))
        db.execute(text("UPDATE users SET city_id=:c WHERE telegram_id=:u"),{"c":item,"u":OWNER_ID})
    app=FastAPI()

    def connection():
        with engine.begin() as db:
            yield db

    city_ops.attach(app,connection)
    path="/_maintenance/city-check"
    with TestClient(app,base_url="http://127.0.0.1:18781") as client:
        for host in ({"host":"example.org"},{"x-forwarded-for":"127.0.0.1"}):
            assert client.get(path,headers=host).status_code==404
        stats=client.get(path).json()
        assert stats["exact"]["Москва"]["regions"]==2 and stats["exact"]["Ижевск"]["count"]==1
        assert stats["active"]==1 and stats["manual"]==1 and stats["index_size"]==4
        assert client.post("/_maintenance/city-seed").status_code==404
    result=beta.get(URL+"/cities",headers=h).json()
    assert len(result["items"])==4
    assert result["gar_release"]=="2026-12-08"
    assert next(r["id"] for r in result["items"] if r["canonical_name"]=="Ижевск")==str(item)
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM cities"))==1
    saved=beta.patch(URL+"/me",headers=h,json={"city_id":"12345678-9abc-4def-8012-345678901234"})
    assert saved.json()["city_id"]==str(item)
    village=beta.get(URL+"/cities?q=пычас",headers=h).json()["items"][0]
    assert beta.patch(URL+"/me",headers=h,json={"city_id":village["id"]}).is_success
    assert beta.post(URL+"/auth/logout",headers=h).is_success
    h=login(beta,uid=9720,city=False)
    assert beta.get(URL+"/me",headers=h).json()["city_id"]==village["id"]
    assert beta.post(URL+"/cities/manual",headers=h,json={
        "city":" ПЫЧАС ", "region":"Удмуртия"
    }).json()["city_id"]==village["id"]
    with engine.begin() as db:
        assert db.scalar(text("SELECT city_id FROM users WHERE telegram_id=:u"),{"u":OWNER_ID})==item
        assert db.scalar(text("SELECT count(*) FROM cities"))==2
        db.execute(text("UPDATE cities SET active=false WHERE id=:id"),{"id":village["id"]})
    assert not beta.get(URL+"/cities?q=пычас",headers=h).json()["items"]
    assert beta.patch(URL+"/me",headers=h,json={"city_id":village["id"]}).status_code==422


def test_untrusted_seed_module_does_not_load(tmp_path):
    from runpy import run_path
    seed = run_path("scripts/gar-seed.py")["compile_snapshot"]
    path=tmp_path / "unique.csv"
    path.write_bytes(DATA)
    with pytest.raises(ValueError):
        seed(path)
