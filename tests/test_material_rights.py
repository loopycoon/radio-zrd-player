"""End-to-end evidence of exactly which bytes were authorized by which author."""
import hashlib

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from services.api import material_rights
from tests.test_api import login
from tests.test_live_uploads import AUTHOR, UPLOAD, _draft, _submit, live, mp3  # noqa: F401
from tests.test_studio import meta, studio  # noqa: F401
from tests.test_track_edits import _cover
from tests.test_publication import Studio


def test_rights_before_audio_privileges_and_checksums(studio,engine,mp3):  # noqa: F811
    api = studio.api
    author = login(api,AUTHOR)
    cover = _cover(api,author,1)
    ticket = _draft(api,author,details=meta(cover=cover,subgenres=["Liquid funk"]))
    path = UPLOAD+f"/{ticket}/audio"
    headers = {**author,"Content-Type":"audio/mpeg"}
    claims = sorted(material_rights.MANDATORY|{"images","cover","derivative","no_samples","vocals","lyrics"})
    revision = api.get(UPLOAD+"/options",headers=author).json()["rights_revision"]
    valid = revision+";"+",".join(claims)
    for raw in [None,"",valid.replace(revision,"earlier"),valid+",cover",valid+",invalid",valid+",samples",
                *(revision+";"+",".join(s for s in claims if s!=omitted) for omitted in claims)]:
        response = api.put(path,headers=headers if raw is None else {**headers,material_rights.HEADER:raw},
                           content=mp3[0])
        assert response.status_code in {409,422},response.text
        assert response.json()["error"]["code"] in {"rights_required","rights_changed"}
    assert not studio.put.called
    result = _submit(api,author,ticket,mp3[0],**{material_rights.HEADER:valid})
    assert result.status_code==200,result.text
    version = result.json()["track_version_id"]
    with engine.begin() as db:
        owner = db.scalar(text("SELECT id FROM users WHERE telegram_id=:uid"),{"uid":AUTHOR})
        db.execute(text("SET LOCAL ROLE zrd_runtime"))
        rows = db.execute(text("""
            SELECT * FROM zrd_extensions.material_rights
            WHERE actor_id=:uid AND version=:v AND object_id=:id
        """),{"uid":owner,"v":version,"id":str(ticket)}).all()
        assert {r.material for r in rows}=={"cover","source_audio","tagged_audio"}
        for row in rows:
            assert row.acknowledged_at and row.terms_revision==revision
            if row.material=="source_audio":
                assert row.sha256==hashlib.sha256(mp3[0]).hexdigest() and row.permissions==claims
            if row.material=="tagged_audio":
                assert row.sha256==next(iter(studio.files)).sha256 and row.permissions==claims
        for sql in ["DELETE FROM zrd_extensions.material_rights",
                    "UPDATE zrd_extensions.material_rights SET permissions=ARRAY['cover']"]:
            with pytest.raises(DBAPIError), db.begin_nested():
                db.execute(text(sql))
        with pytest.raises(HTTPException) as conflict:
            material_rights.record(db,owner,"source_audio",ticket,version,"0"*64,claims)
        assert conflict.value.status_code==409


def test_new_cover_recorded_once_and_reused_after_reopen(studio,engine,mp3,monkeypatch):  # noqa: F811
    run = Studio(studio,mp3,engine,monkeypatch,legacy=True)
    cover = _cover(run.api,run.author,2)
    draft = run.draft(0,details={"cover":cover,"rights_cover":True})
    assert draft["revision"]==1
    with engine.connect() as db:
        record = db.execute(text("""
            SELECT m.sha256=a.sha256 AS matches,m.permissions FROM zrd_extensions.material_rights m
            JOIN zrd_extensions.artwork a ON a.id::text=m.object_id AND a.owner_id=m.actor_id
            WHERE m.material='cover' AND m.version=:v
        """),{"v":run.row.track_version_id+":1"}).one()
        assert record.matches and "images" in record.permissions
    assert run.api.get(run.path,headers=run.author).json()["has_draft"]
    run.approve(run.submit(1))
    assert run.published(1)
    with engine.connect() as db:
        assert db.scalar(text("""
            SELECT count(*) FROM zrd_extensions.material_rights WHERE material='cover' AND object_id=:id
        """),{"id":cover})==1
