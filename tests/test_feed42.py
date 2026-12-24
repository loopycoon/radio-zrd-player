"""Private/public transitions, cross-catalogue references and complete ad editing."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from sqlalchemy import text

from tests.test_api import URL, login
from tests.test_community import ROOT, LISTENER, GUEST, artist, api  # noqa: F401
from tests.test_library import BASE, seed
from tests.test_music import RELEASE

POSTS=ROOT+"/posts"
ATTACH=ROOT+"/media"


def pages(client, user, **params):
    response=client.get(POSTS,headers=user,params=params)
    assert response.is_success,response.text
    return response.json()["items"]


def test_all_classified_fields_search_ownership_and_reopen(api, engine):  # noqa: F811
    author=login(api,LISTENER)
    peer=login(api,GUEST)
    draft=dict(request_id=str(uuid4()),title="Вечер",body="Исходная запись",kind="collaboration",
               attrs=dict(direction="seek"),work_mode="remote",compensation="arranged")
    created=api.post(POSTS,headers=author,json=draft)
    assert created.status_code==200,created.text
    post=POSTS+"/"+created.json()["id"]
    edit=post+"/edition"
    attrs=dict(direction="offer",role="Вокалистка",category="Вокал",genres="Trip-Hop",styles="Downtempo",
               tags="Тихий голос",examples="Трек",deadline="Июль",budget="Без оплаты",terms="Для портфолио")
    change=dict(title="Новая запись",body="Вокал для ваших композиций",links=["https://example.org/voice"],
                attrs=attrs,place="Ижевск",work_mode="either",compensation="arranged",edition=1)
    assert api.put(edit,headers=peer,json=change).status_code==403
    assert api.put(edit,headers=author,json={**change,"kind":"experience"}).status_code==422
    assert api.put(edit,headers=author,json={**change,"attrs":{**attrs,"tags":"DJ"}}).status_code==422
    assert api.put(edit,headers=author,json={**change,"links":["file:///data"]}).status_code==422
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda _:api.put(edit,headers=author,json=change).status_code,range(2)))
    assert sorted(results)==[200,409]
    filters=dict(direction="offer",q="ТИХИй",genre="trip",role="вокал",category="ВОКАЛ",city="Иже",
                 style="Downtempo",mode="remote",terms="Для портфолио",state="open")
    row,=pages(api,peer,**filters)
    assert row["edition"]==2 and row["attrs"]==attrs and row["links"]==change["links"]
    assert pages(api,peer,post_id=row["id"])==[row]
    assert pages(api,peer,post_id=str(uuid4()))==[]
    assert row["author_kind"]=="listener" and len(row["author_id"])==64
    for key,value in [("role","Сведение"),("city","Москва"),("terms","Платно"),("q","%"),("direction","seek")]:
        assert not pages(api,peer,**{**filters,key:value})
    assert api.put(post+"/saved",headers=peer,json={"enabled":True}).is_success
    assert api.post(post+"/responses",headers=peer,json={"body":"Могу записать"}).is_success
    assert api.patch(post,headers=author,json={"state":"closed"}).is_success
    assert not pages(api,peer,**filters)
    assert api.patch(post,headers=peer,json={"state":"open"}).status_code==403
    for _ in range(2):
        assert api.patch(post,headers=author,json={"state":"open"}).is_success
    current,=pages(api,peer,feed="saved")
    assert current["published_at"]>row["published_at"] and current["id"]==row["id"]
    assert current["saved"] and current["responses"]==1
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.post_reopens"))==1
        assert not db.scalar(text("SELECT has_table_privilege('zrd_runtime','zrd_extensions.post_reopens','UPDATE')"))
    assert api.put(edit,headers=author,json={**change,"edition":2,"visibility":"private"}).is_success
    assert not pages(api,peer,feed="saved") and not pages(api,peer,**filters)
    assert not pages(api,peer,post_id=row["id"])
    assert api.put(edit,headers=peer,json={**change,"edition":3}).status_code==404


def test_news_and_media_keep_visibility_and_original_ids(api,engine):  # noqa: F811
    author,owner=artist(api,engine)
    visitor=login(api,LISTENER)
    track,version=seed(engine,owner)
    album=api.post(URL+"/music/releases",headers=author,json=RELEASE)
    assert album.is_success,album.text
    release=album.json()["id"]
    card=dict(name="Утренний плейлист",description="Любимые записи",cover=None)
    created=api.post(BASE+"/playlists",headers=author,json={**card,"tracks":[track]})
    assert created.is_success,created.text
    playlist=created.json()["id"]
    path=BASE+"/playlists/"+playlist
    links=dict(track=[track],release=[release],playlist=[playlist])
    post=dict(kind="release",topic="premiere",request_id=str(uuid4()),title="Премьера",
              body="Первые отзывы",attachments=links)
    assert api.get(ATTACH,params={"kind":"track"}).status_code==401
    assert api.post(POSTS,headers=visitor,json=post).status_code==403
    assert api.post(POSTS,headers=author,json=post).status_code==422
    assert api.post(POSTS,headers=author,json={**post,"kind":"experience","topic":"official"}).status_code==403
    assert api.put(path,headers=author,json=dict(card,action="edit",expected_revision=1,public=True)).is_success
    for name,key in links.items():
        results=api.get(ATTACH,headers=visitor,params={"kind":name})
        assert results.status_code==200,results.text
        assert [v["id"] for v in results.json()["items"]]==key
    assert not api.get(ATTACH,headers=visitor,params={"kind":"track","q":"нет такого"}).json()["items"]
    published=api.post(POSTS,headers=author,json=post)
    assert published.is_success,published.text
    assert api.post(POSTS,headers=author,json=post).json()==published.json()
    assert api.post(POSTS,headers=author,json={**post,"attachments":{}}).status_code==409
    row,=pages(api,visitor,topic="premiere",section="news")
    assert {m["kind"]:m["id"] for m in row["attachments"]}=={k:v[0] for k,v in links.items()}
    assert "file_id" not in str(row)
    item,=[m for m in row["attachments"] if m["kind"]=="track"]
    assert item["version"]==version and item["audio_url"] is None
    target=POSTS+"/"+row["id"]+"/edition"
    update=dict(title="Концерт",body="Приглашаем",kind="event",topic="event",edition=1)
    assert api.put(target,headers=author,json=update).json()=={"edition":2}
    assert not pages(api,visitor,topic="premiere")
    assert len(pages(api,visitor,topic="event")[0]["attachments"])==3
    assert api.put(path,headers=author,json=dict(card,action="edit",expected_revision=2,public=False)).is_success
    assert api.put(URL+"/music/releases/"+release,headers=author,json={**RELEASE,"visible":False}).is_success
    with engine.begin() as db:
        db.execute(text("UPDATE tracks SET visible=false WHERE id=:id"),{"id":track})
    for reader in (visitor,author):
        feed,=pages(api,reader)
        assert feed["attachments"]==[]
        for name in links:
            result=api.get(ATTACH,headers=reader,params={"kind":name})
            assert result.json()["items"]==[]
    assert api.put(target,headers=author,json={**update,"edition":2,"attachments":links}).status_code==422
    assert api.put(target,headers=author,json={**update,"edition":2,"attachments":{}}).is_success
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM track_versions"))==1
        assert db.scalar(text("SELECT count(*) FROM zrd_extensions.post_editions"))==3
