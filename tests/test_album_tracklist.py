"""Use the same approved MP3 and signed sessions when attaching an album entry."""

from sqlalchemy import text

from services.worker.artwork import standard
from tests.test_api import URL, login
from tests.test_live_uploads import (AUTHOR, _draft, _error, _review, _submit, _publish_profile,
                                     live, mp3)  # noqa: F401
from tests.test_music import RELEASE, ROOT
from tests.test_studio import image, meta, studio  # noqa: F401


def _edit(entries, **overrides):
    return {**RELEASE, "kind":"album", "tracks":entries, **overrides}


def _items(api, session, release):
    response = api.get(release + "/tracks", headers=session)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def test_ordered_album_reuses_the_authorized_preview_and_masks_hidden_links(studio, mp3, engine):  # noqa: F811
    api = studio.api
    owner, author = login(api), login(api, AUTHOR)
    first = _draft(api, author, details=meta())
    submitted = _submit(api, author, first, mp3[0]).json()
    version_id, track_id = submitted["track_version_id"], submitted["track_id"]
    attachment = {"title":"Связанная композиция", "track_version_id":version_id}
    external_only = {"title":"Изданный трек"}
    _error(api.post(ROOT+"/releases", json=_edit([attachment]), headers=author), 422, "invalid_version")
    assert _review(api, owner, first).status_code == 200
    _error(api.post(ROOT+"/releases", json=_edit([attachment]), headers=owner), 403, "professional_profile_required")
    _publish_profile(api,owner)
    _error(api.post(ROOT+"/releases", json=_edit([attachment]), headers=owner), 422, "invalid_version")
    create = api.post(ROOT+"/releases", json=_edit([attachment, external_only]), headers=author)
    assert create.status_code == 200, create.text
    release = ROOT + "/releases/" + create.json()["id"]
    assert api.get(ROOT+"/me", headers=author).json()["tracklists"] is True
    assert api.get(release+"/tracks").status_code == 401
    assert api.put(release, json=_edit([external_only]), headers=owner).status_code == 404
    linked, entry = _items(api, owner, release)
    assert (linked["position"], linked["title"], linked["track_id"], linked["audio_url"]) == (
        1, attachment["title"], track_id, None)
    assert entry == {"position":2, "title":external_only["title"], "track_version_id":None,
                     "track_id":None, "audio_url":None, "unavailable":False}

    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET preview_allowed=true WHERE track_version_id=:version"),
                   {"version":version_id})
    linked = _items(api, owner, release)[0]
    stream = api.get(linked["audio_url"], headers=owner)
    assert stream.status_code == 200 and stream.content == next(iter(studio.files.values()))
    assert studio.put.call_count == 1
    hide = ROOT + "/tracks/" + track_id + "/visibility"
    assert api.put(hide, json={"visible":False}, headers=author).status_code == 200
    assert api.get(linked["audio_url"], headers=owner).status_code == 404
    visible, = _items(api, owner, release)
    assert visible["position"] == 1 and visible["title"] == external_only["title"]
    assert api.get(release+"/tracks?preview=true", headers=author).json() == {"items":[visible]}
    unavailable, _ = _items(api, author, release)
    assert unavailable["unavailable"] and unavailable["audio_url"] is None and unavailable["track_id"] is None
    _error(api.post(ROOT+"/releases", json=_edit([attachment]), headers=author), 422, "invalid_version")
    swapped = api.put(release, json=_edit([external_only, attachment]), headers=author)
    assert swapped.status_code == 200, swapped.text
    assert api.put(hide, json={"visible":True}, headers=author).status_code == 200
    assert [row["title"] for row in _items(api, owner, release)] == [external_only["title"], attachment["title"]]
    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET withdrawn_at=clock_timestamp() WHERE track_version_id=:version"),
                   {"version":version_id})
    assert [row["title"] for row in _items(api, owner, release)] == [external_only["title"]]
    assert studio.put.call_count == 1


def test_ep_owner_can_edit_clear_hide_and_use_legacy_payload(studio, engine):  # noqa: F811
    api = studio.api
    owner, author = login(api), login(api, AUTHOR)
    _publish_profile(api,author)
    album = _edit([{"title":"Вступление"}, {"title":"Финал"}], kind="ep", visible=False)
    res = api.post(ROOT+"/releases", json=album, headers=author)
    assert res.status_code == 200, res.text
    release = ROOT + "/releases/" + res.json()["id"]
    assert api.get(release+"/tracks", headers=owner).status_code == 404
    _error(api.put(release, json=_edit([{"title":"  "}]), headers=author), 422, "invalid_body")
    before = _items(api, author, release)
    assert len(before) == 2
    with engine.begin() as db:
        assert db.scalar(text("""
            SELECT has_column_privilege('zrd_runtime','zrd_extensions.release_tracklists','entries','UPDATE')
            AND NOT has_column_privilege('zrd_runtime','zrd_extensions.release_tracklists','owner_id','UPDATE')
            AND NOT has_table_privilege('zrd_runtime','zrd_extensions.release_tracklists','DELETE')
        """))
    assert api.put(release, json=RELEASE, headers=author).status_code == 200
    assert _items(api, owner, release) == []
    assert api.put(release, json={**RELEASE, "kind":"ep"}, headers=author).status_code == 200
    assert _items(api, owner, release) == before
    assert api.put(release, json=_edit([], kind="ep"), headers=author).status_code == 200
    assert _items(api, owner, release) == []


def test_missing_extension_keeps_old_release_contract_and_rolls_back_new_payload(api):
    author = login(api, 107)
    assert "tracklists" not in api.get(ROOT+"/me", headers=author).json()
    assert api.post(ROOT+"/releases", json=RELEASE, headers=author).status_code == 200
    _error(api.post(ROOT+"/releases", json=_edit([{"title":"Трек"}]), headers=author),
           503, "tracklists_unavailable")
    assert len(api.get(ROOT+"/me", headers=author).json()["releases"]) == 1


def test_remix_cover_keeps_legacy_link_and_requires_own_art(studio):  # noqa: F811
    api = studio.api
    author, visitor = login(api, AUTHOR), login(api)
    _publish_profile(api,author)
    _publish_profile(api,visitor)
    target = ROOT+"/releases"
    cover = image(api, author, "cover", standard().jpeg)
    picture = URL + "/studio/images/" + cover
    remix = {**RELEASE, "kind":"remix", "cover":cover, "label":"Тестовый лейбл"}
    assert api.get(picture, headers=visitor).status_code == 404
    _error(api.post(target, json=remix, headers=author), 422, "cover_rights_required")
    remix["rights_cover"] = True
    _error(api.post(target, json=remix, headers=visitor), 422, "invalid_cover")
    _error(api.post(target, json={**remix, "tracks":[{"title":"Лишняя"}]}, headers=author),
           422, "invalid_tracklist")
    res = api.post(target, json=remix, headers=author)
    assert res.status_code == 200, res.text
    release = target + "/" + res.json()["id"]
    own = api.get(ROOT+"/me", headers=author).json()
    artist = ROOT+"/artists/"+own["artist_id"]
    row, = api.get(artist, headers=visitor).json()["releases"]
    for field in ("kind", "cover", "cover_url", "label", "links", "release_date"):
        assert row[field] == remix[field]
    assert api.get(picture, headers=visitor).status_code == 200
    assert api.put(release + "/favorite", headers=visitor, json={"favorite":True}).is_success
    favorite, = api.get(ROOT+"/favorites", headers=visitor).json()["releases"]
    assert (favorite["cover"],favorite["kind"]) == (cover,"remix")
    assert api.put(release, json={**RELEASE, "visible":False}, headers=author).is_success
    assert not api.get(artist, headers=visitor).json()["releases"]
    assert not api.get(ROOT+"/favorites", headers=visitor).json()["releases"]
    assert api.get(picture, headers=visitor).status_code == 404
    assert api.get(picture, headers=author).status_code == 200
    mine, = api.get(ROOT+"/me", headers=author).json()["releases"]
    assert (mine["cover"],mine["label"],mine["kind"]) == (cover,remix["label"],"remix")
    assert api.put(release, json={**RELEASE, "label":None, "cover":None}, headers=author).is_success
    public, = api.get(artist, headers=visitor).json()["releases"]
    assert public["cover"] is None and public["label"] is None and public["kind"] == "single"
    assert public["cover_url"] == RELEASE["cover_url"]
    assert api.get(picture, headers=visitor).status_code == 404
