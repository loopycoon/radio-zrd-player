"""Staff directory contracts in isolated PostgreSQL, with locally signed Telegram fixtures."""

import json
import time
from hashlib import sha256
from unittest.mock import Mock
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError

from services.api import directory
from services.api.beta_channel_policy import BETA_CHANNEL_ID
from services.api.main import create_app
from services.bot.membership import MembershipUnavailable
from services.worker.artwork import standard
from tests.fixtures import OWNER_ID, signed
from tests.test_api import ORIGIN, URL, login
from tests.test_closed_access import COOKIE, OTHER, ROLES
from tests.test_closed_group import build
from tests.test_live_uploads import live  # noqa: F401
from tests.test_studio import image, studio  # noqa: F401

BASE = URL + "/admin/users"
SEARCH = BASE + "/search"


def search(api, actor, **values):
    response = api.post(SEARCH,headers=actor,json=values)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


def by_id(api, actor, telegram_id):
    one, = search(api,actor,q=str(telegram_id))["items"]
    return one


def launch(api, uid, *, age=0, **info):
    data = signed(api.synthetic_secret,uid,stamp=int(time.time())-age,
                  user=json.dumps(dict(id=uid,**info),ensure_ascii=False))
    response = api.post(URL + "/auth/telegram",json={"init_data":data})
    assert response.status_code == 200, response.text
    return response.json()


def test_core_only_directory_and_pagination(api,engine):  # noqa: F811
    owner = login(api)
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO users(telegram_id,created_at)
            SELECT 9000+i,now()-i*interval '1 minute' FROM generate_series(1,57) i
        """))
        db.execute(text("""
            INSERT INTO artist_profiles(user_id,name)
            SELECT id,'Дальний Ёж' FROM users WHERE telegram_id=9057
        """))
    pages = [search(api,owner,page=page) for page in (1,2,3,4)]
    assert [p["total"] for p in pages] == [57]*4
    assert [p["has_more"] for p in pages] == [True,True,False,False]
    assert [len(p["items"]) for p in pages] == [25,25,7,0]
    assert len({p["id"] for page in pages for p in page["items"]}) == 57
    legacy = api.get(BASE,headers=owner).json()
    assert len(legacy["items"]) == 50 and legacy["next_cursor"]
    next_page = api.get(BASE,headers=owner,params={"after":legacy["next_cursor"]}).json()
    assert len(next_page["items"]) == 7 and next_page["next_cursor"] is None
    assert search(api,owner,q="дАЛьНиЙ ёЖ")["items"] == [pages[2]["items"][-1]]
    assert search(api,owner,sort="registered_asc")["items"][0]["telegram_id"] == "9057"
    assert search(api,owner,q="905")["total"] == 0
    old = by_id(api,owner,9001)
    for key in ("first_name","last_name","artist_name","username","last_activity_at","membership_confirmed",
                "membership_checked_at","city","avatar","profile_id"):
        assert old[key] is None
    assert old["account_status"] == "onboarding" and old["created_at"]
    for body in ({"page":0}, {"page":True}, {"q":"\x00"}, {"sort":"id;drop"}, {"q":"x"*129}):
        assert api.post(SEARCH,headers=owner,json=body).status_code == 422


def test_directory_rollback_retains_signed_identity(studio,api,engine):  # noqa: F811
    owner = login(api)
    launch(api,9101,first_name="Иван")
    with pytest.raises(DBAPIError, match="preserve measured activity"), engine.begin() as db:
        db.execute(text("SET LOCAL search_path = zrd_extensions"))
        cfg = Config()
        cfg.set_main_option("script_location", "migrations")
        cfg.set_main_option("version_locations", "migrations/extensions")
        cfg.attributes["connection"] = db
        command.downgrade(cfg, "edits18")
    # Newer analytics guard blocks the chain before it reaches directory19.
    # Exercise the separate directory guard without deleting measured activity.
    with pytest.raises(DBAPIError, match="retain directory data"), engine.begin() as db:
        with Operations.context(MigrationContext.configure(db)):
            ScriptDirectory.from_config(cfg).get_revision("directory19").module.downgrade()
    assert by_id(api,owner,9101)["first_name"] == "Иван"


def test_signed_identity_no_raw_data_or_stale_username(studio,api,engine):  # noqa: F811
    owner = login(api)
    for uid in (9101,9102):
        launch(api,uid,first_name="Иван",last_name="Поддубный",username=f"Demo_{uid}",phone_number="NoContact",
               photo_url="https://invalid.example/private")
    people = search(api,owner,q="иВАН поДДУБный")["items"]
    assert {row["telegram_id"] for row in people} == {"9101","9102"}
    assert {row["username"] for row in people} == {"Demo_9101","Demo_9102"}
    assert search(api,owner,q="пОдДуБныЙ")["total"] == 2
    for query in ("@DEMO_9102", "demo_9102", "9102"):
        assert search(api,owner,q=query)["items"][0]["telegram_id"] == "9102"
    assert search(api,owner,q="@")["total"] == 0
    assert search(api,owner,q="%_")["total"] == 0
    assert search(api,owner,q="@Иван")["total"] == 0
    assert search(api,owner,sort="activity_desc")["items"][0]["telegram_id"] == "9102"
    assert search(api,owner,sort="activity_asc")["items"][0]["telegram_id"] == "9101"
    changed = launch(api,9101,first_name="Валерия",username="RealName")
    assert "username" not in changed["me"]
    row = by_id(api,owner,9101)
    assert row["first_name"] == "Валерия" and row["username"] == "RealName" and row["last_name"] is None
    assert row["membership_confirmed"] is True and row["membership_checked_at"] and row["last_activity_at"]
    assert search(api,owner,q="@Demo_9101")["total"] == 0
    launch(api,9101,first_name="Валерия")
    assert by_id(api,owner,9101)["username"] is None and not search(api,owner,q="realname")["total"]
    raw = signed(api.synthetic_secret,9101,user=json.dumps({"id":9101,"first_name":"Ivan"}))
    forged = {"init_data":raw.replace("Ivan","Forged")}
    assert api.post(URL+"/auth/telegram",json=forged).status_code == 401
    assert by_id(api,owner,9101)["first_name"] == "Валерия"
    with engine.connect() as db:
        assert not db.scalar(text("SELECT count(*) FROM zrd_extensions.directory_pending"))
        captured = str(db.execute(text("SELECT * FROM zrd_extensions.account_directory")).all())
        assert not any(field in captured for field in ("NoContact","https://","query_id","auth_date","hash="))


def test_challenge_order_last_confirmed_check_only(studio,api,engine):  # noqa: F811
    owner = login(api)
    verifier = Mock()
    with TestClient(create_app(engine,api.synthetic_secret,ORIGIN,membership_client=verifier)) as other:
        other.synthetic_secret = api.synthetic_secret
        verifier.check.return_value = (False,True)
        first = launch(other,9103,age=20,first_name="Earlier",username="previous")
        assert search(api,owner,q="previous")["total"] == 0
        verifier.check.return_value = (True,True)
        launch(other,9103,first_name="Latest",username="now")
        check = other.post(URL+"/auth/membership",json={"check_token":first["check_token"]})
        assert check.status_code == 200 and "access_token" in check.json()
        row = by_id(api,owner,9103)
        assert row["first_name"] == "Latest" and row["username"] == "now"
        verifier.check.return_value = (True,False)
        missing = launch(other,9103,first_name="Not yet confirmed")
        denied = by_id(api,owner,9103)
        assert denied["first_name"] == "Latest" and denied["membership_confirmed"] is False
        assert denied["last_activity_at"] == row["last_activity_at"]
        verifier.check.side_effect = MembershipUnavailable()
        wait = other.post(URL+"/auth/membership",json={"check_token":missing["check_token"]})
        assert wait.json()["membership_state"] == "unavailable"
        assert by_id(api,owner,9103) == denied
        verifier.check.side_effect = None
        verifier.check.return_value = (True,True)
        assert "access_token" in other.post(URL+"/auth/membership",
                                           json={"check_token":missing["check_token"]}).json()
        restored = by_id(api,owner,9103)
        assert restored["membership_confirmed"] and restored["username"] is None
        assert restored["first_name"] == "Not yet confirmed"
        with engine.begin() as db:
            directory.record_membership(db,9103,False)
        assert by_id(api,owner,9103)["membership_confirmed"] is False
        count = verifier.check.call_count
        search(api,owner,q="confirmed")
        assert verifier.check.call_count == count


def test_public_artist_only_and_count_real_tracks(studio,api,engine):  # noqa: F811
    owner,artist = login(api),login(api,9104)
    avatar = image(api,artist,"avatar",standard().jpeg)
    with engine.begin() as db:
        uid = db.scalar(text("SELECT id FROM users WHERE telegram_id=9104"))
        args = {"uid":uid,"avatar":avatar}
        db.execute(text("INSERT INTO artist_profiles VALUES(:uid,'Sample Alias')"),args)
        db.execute(text("""
            INSERT INTO zrd_extensions.artist_details(user_id,info,avatar)
            VALUES(:uid, jsonb_build_object('public_city',false),:avatar)
        """),args)
        for approved,visible,versions in ((True,True,2),(False,True,1),(True,False,1)):
            track = db.scalar(text("""
                INSERT INTO tracks(owner_id,visible) VALUES(:uid,:visible) RETURNING id
            """),{**args,"visible":visible})
            for n in range(versions):
                entry = {**args,"track":track,"version":uuid4().hex,"number":n+1,"approved":approved}
                db.execute(text("INSERT INTO feedback_versions VALUES(:version,:uid)"),entry)
                db.execute(text("""
                    INSERT INTO track_versions
                        (track_version_id,track_id,owner_id,title,genre,style,version_no,status,approved_at)
                    VALUES(:version,:track,:uid,'Title','Genre','Style',:number,'demo',
                           CASE WHEN :approved THEN now() END)
                """),entry)
        db.execute(text("""
            INSERT INTO live_uploads(request_id,owner_id,artist,title,genre,style,rights_music,rights_radio)
            VALUES(gen_random_uuid(),:uid,'Test','Draft','Genre','Style',true,true)
        """),args)
    row, = search(api,owner,q="alias")["items"]
    assert row["artist_name"] == "Sample Alias" and row["first_name"] == "Тест"
    assert row["avatar"] == avatar and row["profile_id"] == str(uid)
    assert row["uploaded_tracks"] == 2 and row["approved_tracks"] == 1
    assert row["account_status"] == "registered" and row["city"] is None
    with engine.begin() as db:
        db.execute(text("UPDATE zrd_extensions.artist_details SET info=jsonb_build_object('public_city',true)"))
    assert by_id(api,owner,9104)["city"] == "Ширяево"
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO zrd_extensions.community_profiles(user_id,discoverable,skills,formats)
            VALUES(:uid,false,'[]','[]')
        """),args)
    assert search(api,owner,q="alias")["total"] == 0
    assert all(by_id(api,owner,9104)[field] is None for field in ("artist_name","city","profile_id","avatar"))
    # Emulate the version with community privacy but without the directory.
    with engine.begin() as db:
        db.execute(text("ALTER TABLE zrd_extensions.account_directory RENAME TO not_installed"))
    assert search(api,owner,q="alias")["total"] == 0
    after = by_id(api,owner,9104)
    assert all(after[field] is None for field in ("first_name","artist_name","city","profile_id","avatar"))


def test_privileged_search_and_audit_scope(studio,api,engine):  # noqa: F811
    owner,person = login(api),login(api,9105)
    login(api,9106)
    login(api,9107)
    with engine.begin() as db:
        db.execute(text("UPDATE users SET role='admin' WHERE telegram_id IN (9106,9107)"))
        ids = dict(db.execute(text("SELECT telegram_id,id FROM users")).all())
    admin = login(api,9106)
    target = f"{BASE}/{ids[9105]}"
    history = target + "/history"
    assert api.post(SEARCH,headers=person,json={}).status_code == 403
    assert api.get(history,headers=person).status_code == 403
    assert search(api,owner,role="admin")["total"] == 2
    assert api.post(SEARCH,headers=admin,json={"role":"admin"}).status_code == 403
    for uid in (9106,9107,OWNER_ID):
        assert search(api,admin,q=str(uid))["total"] == 0
        assert api.get(f"{BASE}/{ids[uid]}/history",headers=admin).status_code == 403
    assert search(api,admin)["total"] == 1
    body = {"role":"moderator","expected_revision":1,"reason":"Staff assignment"}
    assert api.post(target+"/role",headers=admin,json=body).status_code == 200
    assert api.post(target+"/role",headers=owner,json=body).status_code == 409
    assert api.get(URL+"/me",headers=person).status_code == 401
    mod = login(api,9105)
    assert api.post(SEARCH,headers=mod,json={}).status_code == 403
    assert api.get(history,headers=mod).status_code == 403
    grant = {"expected_revision":2,"reason":"Limited delegation","capability":"genres","enable":True}
    assert api.post(target+"/grants",headers=admin,json=grant).status_code == 403
    assert api.post(target+"/grants",headers=owner,json=grant).status_code == 200
    assert by_id(api,admin,9105)["grants"] == ["genres"]
    assert api.post(target+"/role",headers=owner,json={**body,"role":"admin","expected_revision":3}).status_code == 200
    assert api.get(history,headers=admin).status_code == 403 and not search(api,admin)["total"]
    assert api.post(target+"/role",headers=owner,json={**body,"role":"user","expected_revision":4}).status_code == 200
    log = api.get(history,headers=owner).json()["items"]
    assert len(log) == 3 and log[1]["revoked_grants"] == ["genres"]
    assert all(record["reason"] == body["reason"] for record in log)
    entry, = api.get(history,headers=admin).json()["items"]
    assert entry["from_role"] == "user" and entry["to_role"] == "moderator"
    assert entry["reason"] is None and "actor_id" not in entry


def test_directory_constant_query_count(studio,api,engine):  # noqa: F811
    owner = login(api)
    with engine.begin() as db:
        db.execute(text("INSERT INTO users(telegram_id) VALUES(9200)"))
    statements = []

    def tally(*args):
        statements.append(True)

    event.listen(engine,"before_cursor_execute",tally)
    try:
        assert search(api,owner)["total"] == 1
        one = len(statements)
        with engine.begin() as db:
            db.execute(text("INSERT INTO users(telegram_id) SELECT generate_series(9201,9300)"))
        statements.clear()
        assert search(api,owner,page=3)["total"] == 101
        assert len(statements) == one
    finally:
        event.remove(engine,"before_cursor_execute",tally)


def test_staff_view_of_cookie_revocation_and_membership_policy_change(studio,api,engine):  # noqa: F811
    owner = login(api)
    member = login(api,OTHER)
    assert api.put(URL+"/community/listener",headers=member,json={"display_name":"Слушатель"}).is_success
    initial = by_id(api,owner,OTHER)
    assert initial["membership_confirmed"]
    invite = "https://t.me/" + "+synthetic_invite"
    binding = {"chat_id": BETA_CHANNEL_ID, "invite_url":invite, "sha256":sha256(invite.encode()).hexdigest()}
    with engine.begin() as db:
        db.execute(text("""
            WITH rev AS (
                INSERT INTO config_versions(revision,settings,previous_id,change_reason)
                SELECT revision+1,
                      jsonb_set(settings,'{membership,beta_channel}',CAST(:binding AS jsonb)),id,'Fixture'
                FROM config_versions JOIN config_head ON id=current_id
                RETURNING id
            ) UPDATE config_head SET current_id=(SELECT id FROM rev)
        """), {"binding":json.dumps(binding)})
        db.execute(text("""
            UPDATE beta_access SET revision=2,chat_id=(
                SELECT CAST(settings->'membership'->'chat_ids'->>0 AS bigint)
                FROM config_versions JOIN config_head ON id=current_id
            )
        """))
    old = by_id(api,owner,OTHER)
    assert old["membership_confirmed"] is None and old["membership_checked_at"] is None
    verifier = Mock()
    verifier.check_first.return_value = True
    with build(engine,api.synthetic_secret,verifier,initial_roles=ROLES) as listener:
        result = listener.post(URL+"/auth/telegram",json={"init_data":signed(api.synthetic_secret,OTHER)})
        assert result.status_code == 200 and result.json()["me"]["role"] == "user"
        cookie = {"Cookie":COOKIE+"="+result.cookies.get(COOKIE,path="/radio/")}
        admitted = by_id(api,owner,OTHER)
        assert admitted["membership_confirmed"]
        verifier.check_first.side_effect = MembershipUnavailable()
        assert listener.get(URL+"/radio/access",headers=cookie).status_code == 503
        assert by_id(api,owner,OTHER) == admitted
        verifier.check_first.side_effect = None
        verifier.check_first.return_value = False
        assert listener.get(URL+"/radio/access",headers=cookie).status_code == 403
        assert listener.get(URL+"/radio/access",headers=cookie).status_code == 401
        denied = by_id(api,owner,OTHER)
        assert denied["membership_confirmed"] is False
        assert denied["membership_checked_at"] >= admitted["membership_checked_at"]
        assert all(args[0]==OTHER and args[1][0]==BETA_CHANNEL_ID for args,_ in verifier.check_first.call_args_list)
