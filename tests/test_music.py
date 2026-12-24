"""The public profile, versions, feedback and music editor share the same user IDs."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from services.api.feedback import register_airing
from tests.test_api import CONFIG, URL, login

ROOT = URL + "/music"
RELEASE = dict(kind="single", title="Тест", release_date="2026-12-12", genre="Рок", style="Инди",
               links=["https://open.spotify.com/"], visible=True, cover_url="https://example.org/a.jpg")


def test_public_music(api):
    assert api.get(ROOT + "/me").status_code == 401
    owner = login(api)
    author = login(api, 33)
    viewer = login(api, 45)
    assert api.get(ROOT + "/me", headers=login(api, 46, city=False)).status_code == 403
    mine = api.get(ROOT + "/me", headers=author).json()
    assert mine["mine"] and not mine["releases"]
    profile = ROOT + "/artists/" + mine["artist_id"]
    assert api.put(ROOT+"/me/name", json={"name": "Мой проект"}, headers=author).is_success
    for i, kind in enumerate(("ep", "album", "single")):
        body = dict(RELEASE, kind=kind, release_date=f"2026-01-0{i+1}", visible=i != 1)
        res = api.post(ROOT + "/releases", json=body, headers=author)
        assert res.status_code == 200
    path = ROOT + "/releases/" + res.json()["id"]
    data = api.get(profile + "?genre=Рок&style=Инди", headers=viewer).json()
    assert data["name"] == "Мой проект" and not data["mine"]
    assert [r["kind"] for r in data["releases"]] == ["single", "ep"]
    assert api.get(profile+"?order=asc", headers=viewer).json()["releases"][0]["kind"] == "ep"
    assert not api.get(profile+"?genre=Pop", headers=viewer).json()["releases"]
    assert api.put(path, headers=viewer, json=RELEASE).status_code == 404
    for _ in range(2):
        assert api.put(path+"/favorite", headers=viewer, json={"favorite": True}).is_success
    assert len(api.get(ROOT+"/favorites", headers=viewer).json()["releases"]) == 1
    assert api.put(path, headers=author, json=dict(RELEASE, visible=False)).is_success
    assert not api.get(ROOT+"/favorites", headers=viewer).json()["releases"]
    assert api.put(path+"/favorite", headers=viewer, json={"favorite": True}).status_code == 404
    patch = {"expected_revision": 1, "reason": "проверка",
             "patch": {"feature_flags.artist_music": False}}
    assert api.patch(CONFIG, headers=owner, json=patch).is_success
    assert api.get(profile, headers=viewer).status_code == 403
    assert api.post(ROOT+"/releases", headers=author, json=RELEASE).status_code == 403


@pytest.mark.parametrize("bad", ["http://example.org","javascript:alert(1)", "https://localhost/",
                                 "https://127.0.0.1/", "https://user:pw" + "@example.org/",
                                 "https://api.telegram.org/file", "file:///private",
                                 "https://example.org/?access_token=example",
                                 "https://example.org/%3Fkey%3Dexample"])
def test_links(api, bad):
    author = login(api, 21)
    for extra in [dict(cover_url=bad), dict(links=[bad]), dict(telegram_file_id=bad)]:
        assert api.post(ROOT+"/releases", headers=author, json=dict(RELEASE, **extra)).status_code == 422


def test_discography_shares_playback_and_votes(api, engine):
    author = login(api, 12)
    viewer = login(api, 13)
    uid = api.get(ROOT + "/me", headers=author).json()["artist_id"]
    profile = ROOT+"/artists/"+uid+"?category=demos"
    track, event = uuid4(), uuid4()
    detail = ROOT + "/tracks/" + str(track)
    with engine.begin() as db:
        db.execute(text("INSERT INTO tracks(id,owner_id) VALUES (:track,:uid)"),
                   {"uid": uid, "track": track})
        for n in range(1, 5):
            version = f"demo-{n}"
            db.execute(text("INSERT INTO feedback_versions VALUES (:id,:uid)"),
                       {"id": version, "uid": uid})
            db.execute(text("""
                INSERT INTO track_versions(track_version_id,owner_id,track_id,title,genre,style,
                    version_no,status,approved_at,withdrawn_at)
                VALUES (:id,:uid,:track,'Тест','Рок','Инди',:n,'demo',
                    CASE WHEN :n<>3 THEN now() END, CASE WHEN :n=4 THEN now() END)
            """), {"id": version, "n": n, "track": track, "uid": uid})
        register_airing(db, "rock", 1, event, "demo-2", UUID(uid))
        db.execute(text("UPDATE playback_sessions SET ends_at=now()+interval '3 min'"))
    station = api.get(URL+"/radio/on-air", headers=viewer).json()["rock"]
    assert station["airing_id"] == event.hex and station["state"] == "live"
    vote = dict(station_id="rock", sequence=1, request_id=str(uuid4()), selection="cursor",
                playback_session_id=event.hex, track_version_id="demo-2", value=1,
                comment="Проверка обсуждения второй версии")
    assert api.post(URL+"/feedback", headers=viewer, json=vote).is_success
    latest = api.get(profile, headers=viewer).json()["demos"]
    assert len(latest) == 1 and latest[0]["track_version_id"] == "demo-2"
    assert latest[0]["likes"] == latest[0]["plays"] == 1 and latest[0]["rating"] > 0
    assert latest[0]["comments"] == [vote["comment"]]
    versions = api.get(detail, headers=viewer).json()["versions"]
    assert [v["version_no"] for v in versions] == [2, 1]
    assert not versions[1]["comments"] and not versions[1]["plays"]
    for version, headers in [("demo-3", author), ("demo-4", author), ("demo-2", viewer)]:
        assert api.post(ROOT+"/releases", json=dict(RELEASE, track_version_id=version),
                        headers=headers).status_code == 422
    assert api.post(ROOT+"/releases", json=dict(RELEASE, track_version_id="demo-2"),
                    headers=author).is_success
    hide = detail + "/visibility"
    assert api.put(hide, headers=viewer, json={"visible": False}).status_code == 404
    assert api.put(hide, headers=author, json={"visible": False}).is_success
    assert api.get(detail, headers=viewer).status_code == 404
    assert api.get(detail, headers=author).status_code == 200
    assert not api.get(profile, headers=viewer).json()["demos"]
    item = api.get(ROOT+"/artists/"+uid, headers=viewer).json()["releases"][0]
    assert not item["track_version_id"] and not item["track_id"] and not item["audio_url"]
