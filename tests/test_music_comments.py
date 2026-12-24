"""The first page in the discography must agree with every continuation."""

import hashlib
import re
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from services.api.feedback import register_airing
from services.api.music import PAGE
from tests.test_api import CONFIG, URL, login

ROOT = URL + "/music"
VERSION = "Тест + 2/3"
EMPTY = {"comments": [], "next_cursor": None}


@pytest.fixture
def discussion(api, engine):
    author, visitor = login(api, 711), login(api, 712)
    artist = UUID(api.get(ROOT + "/me", headers=author).json()["artist_id"])
    voter = UUID(api.get(ROOT + "/me", headers=visitor).json()["artist_id"])
    track = uuid4()
    expected = []
    with engine.begin() as db:
        db.execute(text("INSERT INTO tracks(id, owner_id) VALUES (:track, :artist)"),
                   {"track": track, "artist": artist})
        for number, version in enumerate(("empty", "exact", VERSION, "pending", "withdrawn"), 1):
            airing = uuid4()
            register_airing(db, "rock", number, airing, version, artist)
            db.execute(text("""
                INSERT INTO track_versions(track_version_id, owner_id, track_id, title,
                                           genre, style, version_no, status, approved_at, withdrawn_at)
                VALUES (:version, :artist, :track, 'Тест', 'Рок', 'Инди', :number, 'demo',
                        CASE WHEN :number<>4 THEN now() END, CASE WHEN :number=5 THEN now() END)
            """), {"version": version, "artist": artist, "track": track, "number": number})
            count = {"empty": 0, "exact": PAGE, VERSION: PAGE * 2 + 1}.get(version, 1)
            if not count:
                continue
            # Equal timestamps and the same voter in the same airing force the
            # database to break ties on the last part of the comment key.
            records = []
            for i in range(count):
                body = f"Отзыв {version} №{i}"
                digest = hashlib.sha256(body.encode()).digest()
                records.append(dict(body=body, digest=digest, voter=voter, airing=airing))
                if version == VERSION:
                    expected.append((digest, body))
            db.execute(text("""
                INSERT INTO feedback_comments(voter_id, playback_session_id, comment_hash,
                                              comment, created_at)
                VALUES (:voter, :airing, :digest, :body, now()-interval '1 minute')
            """), records)
    return author, visitor, ROOT + "/tracks/" + str(track), [b for _, b in sorted(expected, reverse=True)]


def test_comments_page_boundary_and_new_feedback(api, engine, discussion):
    author, visitor, track, expected = discussion
    path = track + "/comments"

    def read(version=VERSION, **params):
        response = api.get(path, headers=visitor, params={"track_version_id": version, **params})
        assert response.status_code == 200
        return response.json()

    first = read()
    assert first["comments"] == expected[:PAGE]
    cursor = first["next_cursor"]
    assert re.fullmatch(r"[a-f0-9]{64}", cursor)
    versions = api.get(track, headers=visitor).json()["versions"]
    demo = api.get(ROOT + "/me?category=demos", headers=author).json()["demos"][0]
    for row in [versions[0], demo]:
        assert row["comments"] == first["comments"] and row["comments_next_cursor"] == cursor
    assert read("empty") == EMPTY
    assert read("exact") == {"comments": versions[1]["comments"], "next_cursor": None}
    assert len(versions[1]["comments"]) == PAGE and versions[1]["comments_next_cursor"] is None
    assert read("exact", cursor=cursor) == read(cursor="0" * 64) == EMPTY

    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO feedback_comments(voter_id, playback_session_id, comment_hash, comment)
            SELECT voter_id, playback_session_id, :digest, 'Новый'
            FROM feedback_comments JOIN playback_sessions USING(playback_session_id)
            WHERE track_version_id=:version LIMIT 1
        """), {"version": VERSION, "digest": hashlib.sha256("Новый".encode()).digest()})
    assert read()["comments"][0] == "Новый"
    second = read(cursor=cursor)
    assert second["comments"] == expected[PAGE:2*PAGE] and second["next_cursor"] != cursor
    assert read(cursor=second["next_cursor"]) == {"comments": expected[2*PAGE:], "next_cursor": None}


def test_comments_recheck_access_for_each_page(api, engine, discussion):
    author, visitor, track, _ = discussion
    path = track + "/comments"
    params = {"track_version_id": VERSION}
    assert api.get(path, params=params).status_code == 401
    assert api.get(path, params=params, headers=login(api, 713, city=False)).status_code == 403
    for bad in ({}, {"track_version_id": ""}, {"track_version_id": "a\x00b"},
                dict(params, cursor="bad"), dict(params, cursor="g" * 64)):
        assert api.get(path, params=bad, headers=visitor).status_code == 422
    cursor = api.get(path, headers=visitor, params=params).json()["next_cursor"]
    params["cursor"] = cursor
    wrong = ROOT + "/tracks/" + str(uuid4()) + "/comments"
    assert api.get(wrong, params=params, headers=visitor).status_code == 404
    for version in ("pending", "withdrawn", "unknown"):
        for headers in (author, visitor):
            assert api.get(path, params=dict(params, track_version_id=version),
                           headers=headers).status_code == 404

    owner = login(api)
    assert api.put(track + "/visibility", headers=author, json={"visible": False}).is_success
    for headers in (owner, visitor):
        assert api.get(path, params=params, headers=headers).status_code == 404
    assert api.get(path, params=params, headers=author).status_code == 200
    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET withdrawn_at=now() WHERE track_version_id=:id"),
                   {"id": VERSION})
    assert api.get(path, params=params, headers=author).status_code == 404
    body = {"expected_revision": 1, "reason": "Отключение музыки",
            "patch": {"feature_flags.artist_music": False}}
    assert api.patch(CONFIG, headers=owner, json=body).is_success
    assert api.get(path, params={"track_version_id": "exact"}, headers=author).status_code == 403
