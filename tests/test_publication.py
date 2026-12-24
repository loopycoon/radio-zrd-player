"""Publish isolated versions via actual MP3 processing and an offline Telegram transport."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256

import httpx
import pytest
from sqlalchemy import text

from services.api import publication
from services.api.retag import inspect_written_tag
from services.bot import storage
from tests.test_api import URL
from tests.test_live_uploads import live, mp3  # noqa: F401
from tests.test_retag_preview import _mpeg, _source
from tests.test_retag_storage import Channel
from tests.test_studio import studio  # noqa: F401
from tests.test_telegram_storage import ok
from tests.test_track_edits import _action, _cover


class _Telegram(Channel):
    def __init__(self, ref, audio):
        super().__init__()
        self.chat["id"] = ref.chat_id
        self.bot_id = ref.bot_id
        self.files[ref.file_id] = ref,audio
        self.after_read = None

    def __call__(self, request):
        operation = request.url.path.split("/")[-1]
        if operation == "getMe":
            return ok({"id":self.bot_id,"is_bot":True,"username":"synthetic_bot"})
        if operation == "getChatMember":
            return ok({"status":"administrator","can_post_messages":True,"user":{"id":self.bot_id}})
        result = super().__call__(request)
        if operation.startswith("doc_") and request.method=="GET" and self.after_read:
            self.after_read()
        return result


class Studio:
    def __init__(self, lab, audio, engine, monkeypatch, *, legacy=False):
        self.api,self.author,self.staff,self.row,self.ref,self.audio = _source(lab,audio,engine)
        self.engine = engine
        self.channel = _Telegram(self.ref,self.audio)
        monkeypatch.setattr(storage,"telegram_http",lambda _:httpx.MockTransport(self.channel))
        self.ready = True
        monkeypatch.setattr(publication,"ready",lambda db:self.ready)
        self.path = URL+"/studio/edits/"+self.row.track_version_id
        self.review = URL+"/studio/publications"
        with engine.begin() as db:
            if legacy:
                db.execute(text("DELETE FROM zrd_extensions.upload_details"))
            db.execute(text("""
                INSERT INTO playback_sessions(playback_session_id,track_version_id,station_id,sequence)
                SELECT gen_random_uuid(),:v,'main',n FROM generate_series(2,270) n
            """), {"v":self.row.track_version_id})
            db.execute(text("""
                INSERT INTO zrd_extensions.listens(event_id,user_id,version_id)
                SELECT gen_random_uuid(),id,:v FROM users WHERE role='owner'
            """), {"v":self.row.track_version_id})

    def snapshot(self):
        with self.engine.connect() as db:
            return {table:db.execute(text("SELECT * FROM "+table+" ORDER BY 1")).all()
                    for table in ("tracks","track_versions","live_uploads","feedback_versions",
                                  "feedback_events","feedback_comments","playback_sessions",
                                  "release_favorites","zrd_extensions.listens","zrd_extensions.upload_details")}

    def draft(self, expected, **edit):
        resp = self.api.put(self.path,headers=self.author,json=_action(expected,**edit))
        assert resp.status_code==200,resp.text
        assert resp.json()["has_draft"]
        return resp.json()

    def edition(self):
        return self.api.get(self.path,headers=self.author).json()

    def submit(self, rev):
        body = _action(rev)
        for _ in range(2):
            result = self.api.post(self.path+"/publish",headers=self.author,json=body)
            assert result.status_code==200,result.text
            assert result.json()["status"]=="pending"
        response = self.api.get(self.review,headers=self.staff)
        assert response.status_code==200,response.text
        items = response.json()["items"]
        assert len(items)==1 and items[0]["can_review"]
        assert "file_id" not in response.text
        return self.review+"/"+items[0]["id"]

    def approve(self, request, expected=200):
        response = self.api.post(request+"/decision",headers=self.staff,json={"decision":"approve"})
        assert response.status_code==expected,response.text
        if expected==200:
            assert response.json()["status"]=="published"
        return response.json()

    def head(self):
        with self.engine.connect() as db:
            return db.execute(text("SELECT * FROM zrd_extensions.track_publications")).one_or_none()

    def published(self, rev):
        edition = self.edition()
        assert edition["status"]=="published" and not edition["has_draft"]
        assert edition["revision"]==edition["published_revision"]==rev
        head = self.head()
        assert head.track_id==self.row.track_id and head.track_version_id==self.row.track_version_id
        assert head.revision==rev and head.source_sha256==self.ref.sha256
        assert head.receipt["chat_id"]==self.ref.chat_id
        data = self.channel.files[head.receipt["file_id"]][1]
        assert sha256(data).hexdigest()==head.receipt["sha256"]
        assert head.receipt["size"]==len(data)<=20_000_000
        assert _mpeg(data)==_mpeg(self.audio)
        return data


def test_old_recording_keeps_editorial_position_and_archive(studio,mp3,engine,monkeypatch):  # noqa: F811
    run = Studio(studio,mp3,engine,monkeypatch,legacy=True)
    version = run.row.track_version_id
    top = URL+"/music/editorial"
    page = URL+"/feedback/archive/items"
    result = run.api.post(top,headers=run.staff,json={"action":"add","version":version})
    assert result.status_code == 200,result.text
    first = run.api.post(page,headers=run.author,json={"version":version}).json()
    assert first["total"] == 1
    cover = _cover(run.api,run.author,155)
    for rev, image in enumerate((cover,"standard"),1):
        run.draft(rev-1,title=f"Edition {rev}",details={"cover":image,"rights_cover":True})
        run.approve(run.submit(rev))
        state = run.api.get(top,headers=run.staff).json()
        assert state["revision"] == 1
        item, = state["items"]
        assert item["track_version_id"] == version and item["track_id"] == str(run.row.track_id)
        assert item["title"] == f"Edition {rev}" and item["cover"] == image
        after = run.api.post(page,headers=run.author,json={"version":version}).json()
        assert after["total"] == 1 and after["items"] == first["items"]


def test_old_track_moderated_covers_rollback_history_and_votes(
        studio,mp3,engine,monkeypatch,tmp_path):  # noqa: F811
    run = Studio(studio,mp3,engine,monkeypatch,legacy=True)
    first = _cover(run.api,run.author,153)
    second = _cover(run.api,run.author,185)
    before = run.snapshot()
    assert len(before["playback_sessions"])==270 and before["feedback_comments"]
    run.ready = False
    draft = run.draft(0,details={"cover":first,"rights_cover":True})
    assert draft["publication_available"] is False
    submit = run.path+"/publish"
    assert run.api.post(submit,json=_action(1),headers=run.author).status_code==503
    run.ready = True
    assert run.api.post(submit,json=_action(1)).status_code==401
    assert run.api.post(submit,json=_action(1),headers=run.staff).status_code==404
    assert run.api.get(run.review,headers=run.author).status_code==403
    request = run.submit(1)
    def visible(image, status):
        response = run.api.get(URL+"/studio/images/"+image,headers=run.staff)
        assert response.status_code==status

    visible(first,404)
    assert run.api.post(request+"/preview",headers=run.author).status_code==403
    assert run.api.post(request+"/decision",json={"decision":"approve"},headers=run.author).status_code==403
    preview = run.api.post(request+"/preview",headers=run.staff,json={})
    assert preview.status_code==200,preview.text
    assert "file_id" not in preview.text and preview.json()["cover"]["sha256"]
    assert run.head() is None and run.snapshot()==before
    run.approve(request)
    run.approve(request)
    assert run.channel.calls.count("sendDocument")==1
    first_bytes = run.published(1)
    visible(first,200)
    assert run.head().receipt["sha256"]==preview.json()["prepared_sha256"]
    run.draft(1,title="Новый трек",details={"cover":second,"rights_cover":True,
        "collective":"Коллектив","remix":"Ремиксер","vocalists":["Вера","Витя"],
        "subgenres":["Дрим"],"label":"Лейбл"})
    run.approve(run.submit(2))
    replacement = run.published(2)
    visible(first,404)
    visible(second,200)
    assert replacement != first_bytes
    path = tmp_path/"verified.mp3"
    path.write_bytes(replacement)
    fields,cover = inspect_written_tag(path)
    tags = {r["label"]:r["value"] for r in fields}
    assert tags["TPE2"]=="Коллектив" and tags["TPE4"]=="Ремиксер" and tags["TPUB"]=="Лейбл"
    assert tags["VOCALISTS"]=="Вера, Витя" and tags["SUBGENRES"]=="Дрим"
    assert cover["mime"]=="image/jpeg"
    run.draft(2,details={"cover":"standard"})
    run.approve(run.submit(3))
    assert run.published(3)!=replacement
    assert run.head().document["details"]["cover"]=="standard"
    visible(second,404)
    count = run.channel.calls.count("sendDocument")
    run.draft(3,restore_revision=1)
    run.approve(run.submit(4))
    assert run.published(4)==first_bytes
    visible(first,200)
    run.draft(4,restore_revision=0)
    run.approve(run.submit(5))
    assert run.published(5)==run.audio
    visible(first,404)
    assert run.channel.calls.count("sendDocument")==count
    assert run.snapshot()==before
    assert len(run.api.get(run.path+"/history",headers=run.author).json()["items"])==5
    with engine.connect() as db:
        assert db.scalar(text("""
          SELECT count(*) FROM zrd_extensions.track_publication_events WHERE status='published'
        """))==5


def test_queue_conflicts_and_rejected_drafts(studio,mp3,engine,monkeypatch):  # noqa: F811
    run = Studio(studio,mp3,engine,monkeypatch)
    run.draft(0,title="One")
    first = run.submit(1)
    run.draft(1,title="Two")
    run.approve(first,409)
    second = run.submit(2)
    reject = {"decision":"reject","reason":"Проверьте данные"}
    assert run.api.post(second+"/decision",headers=run.staff,json={"decision":"reject"}).status_code==422
    assert run.api.post(second+"/decision",headers=run.staff,json=reject).status_code==200
    assert run.edition()["moderation_reason"]==reject["reason"]
    run.approve(second,409)
    run.draft(2,title="Three")
    third = run.submit(3)
    assert run.api.post(run.path+"/publish",headers=run.author,json=_action(1)).status_code==409
    run.ready=False
    run.approve(third,503)
    assert run.head() is None and "sendDocument" not in run.channel.calls
    run.ready=True

    def submit(_):
        return run.api.post(third+"/decision",headers=run.staff,json={"decision":"approve"}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(submit,range(2)))
    assert 200 in codes and set(codes)<={200,409}
    assert run.channel.calls.count("sendDocument")==1
    run.published(3)


@pytest.mark.parametrize("failure",["unknown","corrupt","readers","expired"])
def test_publication_failure_never_replaces_active_head_or_repeats_delivery(
        studio,mp3,engine,monkeypatch,failure):  # noqa: F811
    run = Studio(studio,mp3,engine,monkeypatch)
    run.draft(0,title="First")
    run.approve(run.submit(1))
    run.published(1)
    head = run.head()
    run.draft(1,title="Edited")
    request = run.submit(2)
    if failure=="unknown":
        run.channel.answers["sendDocument"]=[httpx.ReadTimeout("delivery")]
    elif failure=="corrupt":
        run.channel.break_read=True
    elif failure=="readers":
        run.channel.after_read=lambda:setattr(run,"ready",False)
    else:
        def expire():
            with engine.begin() as db:
                db.execute(text("DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE role='owner')"))
        run.channel.after_read=expire
    run.approve(request,401 if failure=="expired" else 503)
    assert run.head()==head
    assert run.channel.calls.count("sendDocument")==2
    if failure=="unknown":
        assert run.edition()["status"]=="uncertain"
        run.approve(request,409)
    else:
        assert run.edition()["status"]=="verifying"
        run.channel.break_read=False
        run.channel.after_read=None
        run.ready=True
        if failure=="expired":
            from tests.test_api import login
            run.staff=login(run.api)
        run.approve(request)
        run.published(2)
    assert run.channel.calls.count("sendDocument")==2


def test_restore_already_published_card_and_reused_request_key(
        studio,mp3,engine,monkeypatch):  # noqa: F811
    run = Studio(studio,mp3,engine,monkeypatch)
    run.draft(0,title="Edited")
    path = run.path+"/publish"
    submit = _action(1)
    assert run.api.post(path,headers=run.author,json=submit).status_code==200
    run.approve(run.submit(1))
    run.draft(1,title="Different")
    assert run.api.post(path,headers=run.author,json={**submit,"expected_revision":2}).status_code==409
    run.ready=False
    restored = run.api.put(run.path,headers=run.author,json=_action(2,restore_revision=1)).json()
    assert restored["status"]=="published" and not restored["has_draft"]
    assert restored["published_revision"]==1 and restored["revision"]==3
    run.ready=True
    assert run.api.post(path,headers=run.author,json=_action(3)).status_code==409
    assert run.channel.calls.count("sendDocument")==1
