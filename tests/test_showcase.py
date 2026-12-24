"""Showcase entries are references to currently public, agreed portfolio material."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from sqlalchemy import text

from services.api.portfolio import Selection
from tests.test_api import login
from tests.test_community import ARTIST, GUEST, api, uid  # noqa:F401
from tests.test_moments import setup_record
from tests.test_professional_platform import WORKS, profile
from tests.test_work40 import entry, make_image

SAVE = WORKS + "/showcase"


def test_showcase_limits_and_order():
    examples = [str(uuid4()) for _ in range(10)]
    photos = [{"work": examples[0], "image": str(uuid4())} for _ in range(10)]
    selected = Selection(music=examples, photos=photos)
    assert selected.model_dump(mode="json") == {"music": examples, "photos": photos}


def test_showcase_requires_permission_and_rechecks_public_projection(api, engine):  # noqa:F811
    author, visitor, _ = setup_record(api, engine)
    owner = uid(engine, ARTIST)
    artist = login(api, GUEST)
    peer = uid(engine, GUEST)
    profile(api, artist, "Гитарист")
    photo = make_image(engine, owner)

    def add(person, **fields):
        saved = api.post(WORKS, headers=person, json={**entry(), **fields})
        assert saved.is_success, saved.text
        return saved.json()["id"]

    first = add(author, version="take-1", marker_ms=1200, gallery=[photo], image_rights=True)
    second = add(author, title="Трек", public_work_url="https://example.org/music", external_rights=True)
    third = add(author, title="Титры")
    credited = add(artist, version="take-2", credits=[{"artist":owner,"role":"Композитор"}])
    selected = {"revision":0, "music":[first,second], "photos":[{"work":first,"image":photo}]}
    public = WORKS + "?owner=" + owner

    def read():
        result = api.get(public, headers=visitor)
        assert result.is_success, result.text
        data = result.json()["showcase"]
        assert "revision" not in data
        return data

    assert not read()["music"]
    assert api.put(SAVE, headers=visitor, json=selected).status_code == 403
    assert api.put(SAVE, headers=artist, json=selected).status_code == 409
    for patch in ({"music":[first,first]}, {"music":[str(uuid4()) for _ in range(11)]},
                  {"photos":selected["photos"]*2}, {"photos":selected["photos"]*11}, {"owner_id":peer}):
        assert api.put(SAVE, headers=author, json={**selected,**patch}).status_code == 422
    for patch in ({"music":[credited]}, {"music":[third]}, {"photos":[{"work":second,"image":photo}]}):
        assert api.put(SAVE, headers=author, json={**selected,**patch}).status_code == 409
    with ThreadPoolExecutor(2) as jobs:
        attempts = list(jobs.map(lambda _:api.put(SAVE,headers=author,json=selected),range(2)))
    assert sorted(r.status_code for r in attempts)==[200,409]
    result = read()
    assert result["photos"] == [{"work":first, "image":photo, "title":"Вместе"}]
    assert [w["id"] for w in result["music"]] == [first,second]
    assert result["music"][0]["marker_ms"] == 1200
    assert result["music"][1]["external"] == "https://example.org/music"
    assert "file_id" not in str(result)
    assert api.get(WORKS,headers=author).json()["showcase"]["revision"] == 1
    confirm = WORKS + "/" + credited + "/decision"
    assert api.put(confirm,headers=author,json={"decision":"accepted","public_credit":True}).is_success
    ordered = dict(selected,revision=1,music=[second,credited,first])
    assert api.put(SAVE,headers=author,json=ordered).is_success
    assert [w["id"] for w in read()["music"]] == ordered["music"]
    assert api.put(confirm,headers=author,json={"decision":"revoked"}).is_success
    assert [w["id"] for w in read()["music"]] == [second,first]
    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET withdrawn_at=now() WHERE track_version_id='take-1'"))
        assert not db.scalar(text("""
            SELECT has_column_privilege('zrd_runtime','zrd_extensions.profile_showcase','owner_id','UPDATE')
              OR has_table_privilege('zrd_runtime','zrd_extensions.profile_showcase','DELETE')
        """))
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.artwork WHERE id=:id"),{"id":photo})==1
    assert [w["id"] for w in read()["music"]] == [second]
    assert not read()["photos"]
    assert api.put(SAVE, headers=author, json={"revision":2,"photos":[],"music":[]}).is_success
    assert not read()["music"]
    assert {r["id"] for r in api.get(public,headers=visitor).json()["items"]} == {second,third}
