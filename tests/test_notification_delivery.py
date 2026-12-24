"""Changes to subscription interest and current visibility in the in-app inbox."""

from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import text

from services.api.feedback import register_airing
from tests.test_api import URL, login
from tests.test_community import GUEST, LISTENER, ROOT, api, artist, create, uid  # noqa: F401
from tests.test_live_uploads import (AUTHOR, REVIEW, _draft, _error, _review,
                                    _submit, live, mp3)  # noqa: F401
from tests.test_studio import meta, studio  # noqa: F401

INBOX = URL + "/notifications"


def inbox(client, headers, kind):
    response = client.get(INBOX, headers=headers)
    assert response.status_code == 200, response.text
    return [row for row in response.json()["items"] if row["kind"] == kind]


def follow(client, headers, kind, subject, enabled=True):
    response = client.put(ROOT + "/follows", headers=headers,
                          json={"kind": kind, "subject": subject, "enabled": enabled})
    assert response.status_code == 200, response.text


def test_interest_posts_only_after_follow_and_while_visible(api, engine):  # noqa: F811
    author, artist_id = artist(api, engine)
    subscriber = login(api, LISTENER)
    city_subscriber = login(api, GUEST)
    city = api.get(URL + "/cities", headers=author, params={"q": "Шир"}).json()["items"][0]["canonical_name"]
    create(api, author, title="Публикация до подписки")
    follow(api, subscriber, "artist", artist_id)
    follow(api, subscriber, "genre", "Электроника")
    follow(api, subscriber, "style", "Даунтемпо")
    follow(api, city_subscriber, "city", city)
    public, _ = create(api, author, title="Новый релиз", kind="release")
    create(api, author, title="Личный черновик", visibility="private")
    event, = inbox(api, subscriber, "interest_post")
    assert event["title"] == "Новый релиз" and event["href"] == "#releases"
    assert not inbox(api, city_subscriber, "interest_post")
    with engine.begin() as db:
        db.execute(text("""
            UPDATE zrd_extensions.artist_details SET info=jsonb_set(info,'{public_city}','true') WHERE user_id=:id
        """), {"id": artist_id})
    assert inbox(api, city_subscriber, "interest_post")[0]["title"] == "Новый релиз"
    mark = INBOX + "/read/" + event["id"]
    assert api.put(mark, headers=subscriber).json() == {"read": True}
    assert api.patch(public, headers=author, json={"visibility": "private"}).status_code == 200
    assert not inbox(api, subscriber, "interest_post")
    assert not inbox(api, city_subscriber, "interest_post")
    _error(api.put(mark, headers=subscriber), 404, "not_found")


def test_legacy_project_follow_produces_no_new_notification(api, engine):  # noqa: F811
    author, _ = artist(api, engine)
    subscriber = login(api, LISTENER)
    project, _ = create(api, author)
    body={"kind":"project","subject":project.rsplit("/",1)[1],"enabled":True}
    assert api.put(ROOT+"/follows",headers=subscriber,json=body).status_code==422
    assert not inbox(api,subscriber,"project_activity")


def test_collaboration_changes_have_actual_times_audience_and_no_replay(api, engine):  # noqa: F811
    author, _ = artist(api, engine)
    applicant, stranger = login(api, LISTENER), login(api, GUEST)
    url, _ = create(api, author, kind="collaboration", work_mode="remote", compensation="barter")
    response_url = url + "/responses"
    assert api.post(response_url, headers=applicant, json={"body": "Личный контакт и идея"}).status_code == 200
    assert len(inbox(api, author, "response")) == 1
    applicant_id = uid(engine, LISTENER)
    decision_url = response_url + "/" + applicant_id
    # The real runtime can update the response, and the extension trigger alone can write the event.
    with engine.begin() as db:
        db.execute(text("SET LOCAL ROLE zrd_runtime"))
        assert db.scalar(text("""
            SELECT has_table_privilege('zrd_extensions.community_response_events','SELECT')
                AND NOT has_table_privilege('zrd_extensions.community_response_events','INSERT')
                AND NOT has_function_privilege('zrd_extensions.capture_community_response_event()','EXECUTE')
        """))
        db.execute(text("""
            UPDATE zrd_extensions.community_responses SET state='accepted' WHERE post_id=:post AND applicant_id=:id
        """), {"post": url.rsplit("/", 1)[1], "id": applicant_id})
    from tests.test_community import complete_collaboration
    assert api.patch(decision_url,headers=author,json={"state":"accepted"}).status_code==200
    complete_collaboration(api,author,applicant)
    for state in ("completed", "completed"):
        assert api.patch(decision_url, headers=author, json={"state": state}).json() == {"state": state}
    accepted, = inbox(api, applicant, "response_accepted")
    completed, = inbox(api, applicant, "response_completed")
    assert accepted["happened_at"] < completed["happened_at"] and "Личный контакт" not in str(accepted)
    assert not inbox(api, stranger, "response_accepted")
    assert not inbox(api, author, "response_accepted")
    assert api.patch(url, headers=author, json={"visibility": "private"}).status_code == 200
    assert not inbox(api, applicant, "response_accepted")
    _error(api.put(INBOX + "/read/" + accepted["id"], headers=applicant), 404, "not_found")


def test_interest_track_queue_and_air_events_use_real_play_markers(studio, mp3, engine):  # noqa: F811
    client = studio.api
    author, listener = login(client, AUTHOR), login(client)
    follow(client, listener, "genre", "Electronic")
    follow(client, listener, "style", "Инди")
    upload = _draft(client, author, details=meta())
    assert _submit(client, author, upload, mp3[0]).status_code == 200
    assert not inbox(client, listener, "interest_track")
    assert _review(client, listener, upload).status_code == 200
    item, = inbox(client, listener, "interest_track")
    assert item["href"].startswith("#track/")
    broadcast = f"{REVIEW}/{upload}/broadcast"
    assert client.put(broadcast, headers=listener, json={"enabled": True}).status_code == 200
    approved, = inbox(client, author, "approved")
    assert approved["waiting_for_first_air"] and "eta" not in approved
    assert not inbox(client, author, "air_start")
    with engine.begin() as db:
        version = db.execute(text("""
            SELECT owner_id,track_id,track_version_id FROM live_uploads WHERE upload_id=:id
        """), {"id": upload}).one()
        play = uuid4()
        register_airing(db, "main", 1, play, version.track_version_id, version.owner_id)
        db.execute(text("UPDATE playback_sessions SET ends_at=created_at WHERE playback_session_id=:id"), {"id": play})
        register_airing(db, "other", 1, uuid4(), version.track_version_id, version.owner_id)
    assert "waiting_for_first_air" not in inbox(client, author, "approved")[0]
    assert len(inbox(client, author, "air_start")) == 2
    assert not inbox(client, author, "air_end")
    with engine.begin() as db:
        register_airing(db, "main", 2, uuid4(), version.track_version_id, version.owner_id)
        db.execute(text("UPDATE tracks SET visible=false WHERE id=:id"), {"id": version.track_id})
    assert len(inbox(client, author, "air_end")) == 1
    assert not inbox(client, listener, "interest_track")
    # This current-visibility change does not invent a removal of a track that already reached the air.
    assert len(inbox(client, author, "air_start")) == 3


def test_existing_notification_api_reads_without_extension_17(api, engine):  # noqa: F811
    # Reach the legacy version before login writes identity data protected by directory19.
    with engine.begin() as db:
        db.execute(text("SET LOCAL ROLE zrd_community_test_ddl; SET LOCAL search_path=zrd_extensions"))
        cfg = Config()
        cfg.set_main_option("script_location", "migrations")
        cfg.set_main_option("version_locations", "migrations/extensions")
        cfg.attributes["connection"] = db
        command.downgrade(cfg, "correct16")
    user = login(api, LISTENER)
    response = api.get(INBOX, headers=user)
    assert response.status_code == 200 and not response.json()["items"]
