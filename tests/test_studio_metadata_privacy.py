"""Private Telegram links must stay out of public cards and ID3 metadata."""

from urllib.parse import quote

import pytest
from pydantic import ValidationError

from services.api.music import Artist, Release, clean, external
from services.api.studio import Profile
from services.worker.audio import AudioError
from services.worker.tags import _tag


INVITE = "https://t.me/+" + "syntheticTestInvite"
PUBLIC_PROFILE = "https://t.me/sample_artist"
PUBLIC_POST = PUBLIC_PROFILE + "/12"


@pytest.mark.parametrize("url", [
    pytest.param(INVITE, id="invite"),
    pytest.param("https://telegram.me/joinchat/" + "syntheticTestInvite", id="legacy-invite"),
    pytest.param("https://telegram.dog/c/10111213/42", id="private-post"),
    pytest.param("https://t.me/addlist/" + "syntheticFolder", id="folder-invite"),
    pytest.param("tg:join?invite=" + "syntheticTestInvite", id="app-invite"),
    pytest.param("tg://privatepost?channel=10111213&post=42", id="app-private-post"),
    pytest.param("tg://resolve?profile&phone=123456", id="app-phone"),
    pytest.param(INVITE.replace("+", "%2B"), id="encoded-invite"),
    pytest.param("https://example.com/?target=" + quote(quote(INVITE, safe=""), safe=""),
                 id="double-encoded-nested-invite"),
])
def test_private_links_rejected_in_public_urls_and_text(url):
    with pytest.raises(ValueError, match="^private_link$"):
        external(url)
    with pytest.raises(ValidationError):
        Profile(name="Artist", bio=f"Contact: {url}")
    with pytest.raises(ValidationError):
        Artist(name=f"Artist ({url})")
    with pytest.raises(AudioError, match="^invalid_metadata$"):
        _tag(dict(title="Song", artist="Artist", genre="Rock", style="Indie",
                  track_id="track-1", version_id="version-1", description=f"Contact: {url}"))


def test_public_links_supported_and_legacy_private_release_links_filtered():
    release = Release(kind="single", title="Song", release_date="2026-01-01",
                      genre="Rock", style="Indie", visible=True,
                      links=[PUBLIC_PROFILE, PUBLIC_POST])
    assert release.links == [PUBLIC_PROFILE, PUBLIC_POST]
    assert Profile(name="Artist", telegram=PUBLIC_PROFILE, bio=f"Listen: {PUBLIC_POST}").telegram == PUBLIC_PROFILE
    card = clean(dict(cover_url=INVITE, audio_url=None, links=[PUBLIC_POST, INVITE]))
    assert card == {"cover_url": None, "audio_url": None, "links": [PUBLIC_POST]}
    tag = _tag(dict(title="Song", artist="Artist", genre="Rock", style="Indie",
                    track_id="track-1", version_id="version-1", links=PUBLIC_POST))
    assert PUBLIC_POST.encode("utf-16-le") in tag
