from datetime import datetime, timedelta, timezone

from tests.test_api import URL, login
from tests.test_charts import air, event, identity, recording
from tests.test_community import ARTIST, LISTENER, ROOT, artist, create
from tests.test_community import api  # noqa: F401


def test_artist_activity_uses_only_visible_approved_recordings(api, engine):  # noqa: F811
    author, artist_id = artist(api, engine)
    viewer = login(api, LISTENER)
    route = URL + "/music/artists/" + artist_id
    style = {"discoverable": True, "skills": ["Сведение"], "formats": ["remote"]}
    assert api.put(ROOT + "/profile", headers=author, json=style).status_code == 200
    assert api.get(route).status_code == 401
    with engine.begin() as db:
        listener, owner = identity(db, LISTENER), identity(db, ARTIST)
        for i, flags in enumerate(({}, {"public": False}, {"approved": False}, {"withdrawn": True}, {})):
            version = f"song-{i}"
            recording(db, owner, version, "Demo", **flags)
            stamp = datetime.now(timezone.utc) - timedelta(days=i+1)
            session = air(db, version, stamp)
            event(db, listener, version, session, stamp, vote=1, active=i != 4, comment="Public" if not i else None)
    card = api.get(route, headers=viewer).json()
    assert card["activity"] == {**style, "following": False, "points": None,
                               "likes": 1, "dislikes": 0, "airings": 2, "reviews": 1}
    assert card["profile"]["city"] is None
    own = api.get(URL + "/music/me", headers=author).json()["activity"]
    assert own == {**card["activity"], "points": 0}
    assert api.put(ROOT + "/follows", headers=viewer, json={
        "kind": "artist", "subject": artist_id, "enabled": True,
    }).status_code == 200
    assert api.get(route, headers=viewer).json()["activity"]["following"]
    assert api.put(ROOT + "/profile", headers=author, json={**style, "discoverable": False}).status_code == 200
    assert "activity" not in api.get(route, headers=viewer).json()
    assert not api.get(route, headers=author).json()["activity"]["discoverable"]


def test_artist_project_filter_preserves_audience_and_directory_opt_out(api, engine):  # noqa: F811
    author, artist_id = artist(api, engine)
    viewer = login(api, LISTENER)
    route = ROOT + "/posts"
    params = {"kind": "event", "artist": artist_id}
    assert api.get(route, params=params).status_code == 401
    create(api, author, title="Private", visibility="private")
    create(api, author, title="Public")
    assert api.put(URL+"/music/me/page",headers=viewer,json={"action":"publish","expected_revision":0,
                   "form":{"name":"Artist","genres":["Pop"]}}).status_code==200
    create(api, viewer, title="Another")
    create(api, author, title="Other", kind="collaboration", work_mode="remote", compensation="paid")

    def read(who):
        result = api.get(route, headers=who, params=params)
        assert result.status_code == 200
        return sorted(item["title"] for item in result.json()["items"])

    assert read(viewer) == ["Public"]
    assert read(author) == ["Private", "Public"]
    assert api.get(route, headers=viewer, params={"artist": "invalid"}).status_code == 422
    assert api.put(ROOT + "/profile", headers=author, json={"discoverable": False}).status_code == 200
    assert read(viewer) == [] and read(author) == ["Private", "Public"]
