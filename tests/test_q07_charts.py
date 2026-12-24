"""Verify optional Q07 charts with real extension migrations and authorization."""

import json
from datetime import timedelta

from sqlalchemy import text

from services.api.music import COMMENT_KEY
from services.worker.rules import track_score
from tests.test_api import CONFIG, login
from tests.test_charts import ROOT, air, event, identity, recording
from tests.test_live_uploads import live  # noqa: F401
from tests.test_reputation import POSTS, REP, _post
from tests.test_studio import studio  # noqa: F401

FLAG = "feature_flags.experimental_rankings"


def patch_flag(api, owner, **values):
    return api.patch(CONFIG, headers=owner, json={
        "expected_revision": 1, "reason": "Проверка экспериментальных рейтингов",
        "patch": {FLAG: True, **values},
    })


def chart(api, headers, kind, **filters):
    response = api.get(ROOT, headers=headers, params={"kind": kind, **filters})
    assert response.status_code == 200, response.text
    return response.json()


def test_experimental_rankings_are_owner_only_and_quiet_without_the_extension(api):
    owner, ordinary = login(api), login(api, 4391)
    assert not chart(api, ordinary, "reviewers")["ranked"]
    assert patch_flag(api, ordinary).status_code == 403
    assert patch_flag(api, owner).status_code == 503
    assert patch_flag(api, owner, **{FLAG: "true"}).status_code == 422
    assert not chart(api, ordinary, "participants")["ranked"]


def test_artist_rank_uses_mean_wilson_active_versions_filters_and_real_votes(studio, api, engine):  # noqa: F811
    owner, artist, peer = login(api), login(api, 4392), login(api, 4393)
    with engine.begin() as db:
        uid, other = identity(db, 4392), identity(db, 4393)
        voters = db.execute(text("INSERT INTO users(telegram_id) SELECT generate_series(4410,4429) RETURNING id"))
        voters = voters.scalars().all()
        now = db.scalar(text("SELECT clock_timestamp()"))
        past = now - timedelta(days=40)
        newer = recording(db, uid, "first-old", "Предыдущая версия")
        recording(db, uid, "first", "Первая запись", track=newer, number=2)
        recording(db, uid, "second", "Вторая запись")
        recording(db, uid, "small", "Девять голосов")
        retired = recording(db, uid, "archived-old", "Старая отозванной")
        recording(db, uid, "archived", "Отозвана", track=retired, number=2, withdrawn=True)
        recording(db, uid, "hidden", "Скрыта", public=False)
        recording(db, other, "single", "Единственная запись")
        for key, likes, dislikes, stamp in [
            ("first-old", 20, 0, now), ("first", 10, 0, now), ("second", 6, 6, past),
            ("small", 9, 0, now), ("archived-old", 20, 0, now), ("hidden", 20, 0, now),
            ("single", 12, 0, now),
        ]:
            s = air(db, key, past)
            for idx, voter in enumerate(voters[:likes + dislikes]):
                if idx < likes:
                    event(db, voter, key, s, stamp)
                else:
                    event(db, voter, key, s, stamp, vote=-1, comment="Отзыв с замечанием.")
        event(db, uid, "first", air(db, "first", now), now)
    assert not chart(api, artist, "artists")["ranked"]
    change = patch_flag(api, owner, **{"ratings.time_zone": "Europe/Moscow"})
    assert change.status_code == 200, change.text
    result = chart(api, artist, "artists")
    assert result["ranked"] and result["time_zone"] == "Europe/Moscow"
    assert [row["artist_id"] for row in result["items"]] == [str(other), str(uid)]
    item, = result["mine"]
    assert (item["rank"], item["tracks"], item["charted_tracks"], item["votes"]) == (2, 3, 2, 22)
    settings = {"ratings": {"wilson_z": result["wilson_z"], "chart_min_votes": result["minimum_votes"],
                            "track_chart_method": "wilson_lower_bound"}}
    expected = [track_score(settings, likes=a, dislikes=b).chart_score for a, b in [(10, 0), (6, 6)]]
    assert item["score"] == sum(expected) / 2
    today = chart(api, artist, "artists", period="day", genre="рок", style="инди")["mine"][0]
    assert (today["charted_tracks"], today["votes"]) == (1, 10)
    assert chart(api, peer, "artists", genre="Джаз")["items"] == []


def give_review(api, author, session, receipt):
    result = api.put(f"{REP}/reviews/{receipt}/useful", headers=author,
                     json={"scope": "author", "airing_id": str(session)})
    assert result.status_code == 200, result.text


def test_people_rank_anonymity_consent_filters_and_compensated_confirmations(studio, api, engine):  # noqa: F811
    owner, author, public, private, stranger = (login(api), *(login(api, uid) for uid in range(4394, 4398)))
    assert patch_flag(api, owner).status_code == 200
    with engine.begin() as db:
        creator, reviewer, anonymous = (identity(db, uid) for uid in (4394, 4395, 4396))
        town = db.scalar(text("""
            SELECT c.canonical_name FROM users u JOIN cities c ON c.id=u.city_id WHERE u.id=:uid
        """), {"uid": reviewer})
        for uid, name, visible in [(reviewer, "Открытый профиль", True), (anonymous, "Закрытый профиль", False)]:
            db.execute(text("INSERT INTO artist_profiles(user_id,name) VALUES(:uid,:name)"),
                       {"uid": uid, "name": name})
            db.execute(text("""
                INSERT INTO zrd_extensions.community_profiles(user_id,discoverable,skills,formats)
                VALUES(:uid,:visible,'[]','[]')
            """), {"uid": uid, "visible": visible})
            db.execute(text("""
                INSERT INTO zrd_extensions.artist_details(user_id,info) VALUES(:uid,CAST(:info AS jsonb))
            """), {"uid": uid, "info": json.dumps({"genres": ["Джаз"], "styles": ["Свинг"], "public_city": False})})
        now = db.scalar(text("SELECT clock_timestamp()"))
        past = now - timedelta(days=40)
        for version, subject, voter, message, stamp, visible in [
            ("valid", "В эфире", reviewer, "Конкретное предложение автору", now, True),
            ("optout", "Вторая композиция", anonymous, "Отзыв закрытого участника", now, True),
            ("old", "Третья композиция", reviewer, "Отзыв за прошлый период", past, True),
            ("private", "Скрыта", reviewer, "Отзыв только автору", now, False),
            ("masked", "Четвёртая композиция", reviewer, "Приватная ссылка https://t.me/+" + "TestOnly123", now, True),
            ("reverted", "Пятая композиция", reviewer, "Ошибочно начисленные баллы", now, True),
        ]:
            recording(db, creator, version, subject, public=visible)
            airing = air(db, version, stamp)
            event(db, voter, version, airing, stamp, vote=-1, comment=message)
        receipts = dict(db.execute(text(f"""
            SELECT p.track_version_id,ARRAY[c.playback_session_id::text,{COMMENT_KEY}]
            FROM feedback_comments c JOIN playback_sessions p USING(playback_session_id)
        """)).all())
    for session, receipt in receipts.values():
        give_review(api, author, session, receipt)
    with engine.begin() as db:
        db.execute(text("UPDATE zrd_extensions.reputation_events SET created_at=:stamp WHERE source_id=:id"),
                   {"stamp": past, "id": receipts["old"][1]})
        db.execute(text("""
            INSERT INTO zrd_extensions.reputation_corrections(source_id,beneficiary_id,kind,points,
                actor_id,reason,config_revision)
            SELECT source_id,beneficiary_id,kind,-points,actor_id,'mistake',config_revision
            FROM zrd_extensions.reputation_events WHERE source_id=:receipt
        """), {"receipt": receipts["reverted"][1]})
        db.execute(text("SET LOCAL ROLE zrd_runtime"))
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.effective_reputation")) == 5
    from tests.test_community import complete_collaboration
    post = _post(api, author, kind="collaboration", work_mode="remote", compensation="barter")
    responses = f"{POSTS}/{post}/responses"
    assert api.post(responses, headers=public, json={"body": "Подготовил материалы."}).is_success
    assert api.patch(responses+"/"+str(reviewer), headers=author, json={"state": "accepted"}).is_success
    complete_collaboration(api, author, public)
    assert api.put(f"{REP}/contributions/{post}/{reviewer}", headers=author,
                   json={"evidence": "completed"}).status_code == 200
    other_tab = chart(api, stranger, "reviewers")
    assert other_tab["ranked"] and other_tab["mine"] == [] and other_tab["total"] == 1
    assert other_tab["items"] == [{"rank": 1, "points": 10, "events": 2, "public": True}]
    assert str(reviewer) not in str(other_tab) and town not in str(other_tab)
    current = chart(api, private, "reviewers", period="day", genre="рок")
    assert current["items"][0]["points"] == 5
    assert current["mine"][0]["points"] == 5 and not current["mine"][0]["public"]
    assert chart(api, public, "reviewers", city=town)["items"] == []
    assert chart(api, public, "reviewers", genre="джаз")["items"] == []
    participants = chart(api, stranger, "participants", genre="джаз", style="свинг")
    person, = participants["items"]
    assert person["name"] == "Открытый профиль" and person["city"] is None
    assert person["points"] > 10 and person["events"] == 3 and participants["mine"] == []
    assert str(anonymous) not in str(participants) and "Закрытый профиль" not in str(participants)
    assert chart(api, stranger, "participants", city=town)["items"] == []
    with engine.begin() as db:
        db.execute(text("UPDATE zrd_extensions.community_posts SET state='hidden' WHERE id=:key"), {"key": post})
        db.execute(text("""
            UPDATE zrd_extensions.artist_details SET info=info || jsonb_build_object('public_city',true)
            WHERE user_id=:uid
        """), {"uid": reviewer})
    item, = chart(api, stranger, "participants", city=town)["items"]
    assert item["points"] == 10 and item["city"] == town
