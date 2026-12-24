from tests.test_api import login
from tests.test_community import GUEST, LISTENER, api  # noqa: F401
from tests.test_listeners import OWN, PUBLIC, change, find


def test_short_bio_and_music_require_discovery_and_explicit_consent(api):  # noqa: F811
    me, other = login(api, LISTENER), login(api, GUEST)
    sample = {"bio":"Гитарист на выходных","music":"Мелодичный хип-хоп","genres":"Джаз","styles":"Боп"}
    profile=change(api,me,display_name="Слушатель 49",interests=sample)
    assert profile["interests"] == dict(sample,visible=False)
    person, = find(api,other,q="Слушатель 49")["items"]
    url=PUBLIC+person["id"]
    assert "interests" not in person
    assert "interests" not in api.get(url,headers=other).json()
    change(api,me,interests=dict(sample,visible=True))
    assert api.get(url,headers=other).json()["interests"]==dict(sample,visible=True)
    change(api,me,discoverable=False)
    assert api.get(url,headers=other).status_code==404
    assert api.get(OWN,headers=me).json()["interests"]["bio"]==sample["bio"]
    for invalid in ({"visible":1},{"styles":"a"*321},{"bio":"https://t.me/+privateTestLink1234"}):
        assert api.put(OWN,headers=me,json={"interests":invalid}).status_code==422
