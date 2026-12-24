"""Compatibility of draft metadata and standards-compliant ID3 credit frames."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from services.api import studio
from services.worker.audio import _syncsafe
from services.worker.tags import _tag


OLD = dict(
    city="Ижевск", genres=["Рок"], styles=["Инди"], tags=[], description="",
    bpm=125, key="Am", instrumental=False, released=False, album="", release_date=None,
    links=[], composer="Анна", lyricist="Борис", cover="standard",
    rights_cover=True, previous_track=None,
)


def new_card(**changes):
    credit = dict(
        composers=[dict(name="Анна", links={"telegram": "https://t.me/sample_artist"}),
                   dict(name="Виктор", links={"website": "https://example.com/музыка"})],
        lyricists=[dict(name="Борис", links={"vk": "https://vk.com/sample_artist"}),
                   dict(name="Мария")],
        performers=[dict(name="Анна"), dict(name="Мария", links={
            "other": ["https://example.net/artist"]
        })],
    )
    return {**OLD, "credits": credit, **changes}


def frames(tag):
    index = 10
    result = {}
    while index < 10 + _syncsafe(tag[6:10]):
        name = tag[index:index + 4].decode("ascii")
        length = int.from_bytes(tag[index + 4:index + 8], "big")
        data = tag[index + 10:index + 10 + length]
        assert data[0] == 1
        if name == "WXXX":
            end = next(position for position in range(3, len(data), 2)
                       if data[position:position + 2] == b"\0\0")
            label = data[1:end].decode("utf-16")
            result[label] = data[end + 2:].decode("latin-1")
        elif name == "TXXX":
            label, value = data[1:].decode("utf-16").rstrip("\0").split("\0\ufeff")
            result[label] = value
        else:
            result[name] = data[1:].decode("utf-16").rstrip("\0")
        index += 10 + length
    return result


def card_tags(metadata):
    return frames(_tag(dict(artist="Ансамбль", title="Песня", track_id="track-1",
                            version_id="demo-1") | studio.sound_tags(metadata.stored(), "Ансамбль")))


def test_legacy_retry_matches_saved_draft(monkeypatch):
    metadata = studio.Metadata.model_validate(OLD)
    assert metadata.stored() == OLD
    assert card_tags(metadata)["TCOM"] == OLD["composer"]
    db = Mock()
    db.scalar.return_value = OLD
    monkeypatch.setattr(studio, "active", lambda _: True)
    studio.submit_details(db, SimpleNamespace(upload_id="draft-1"), SimpleNamespace(details=metadata))
    db.execute.assert_not_called()


def test_credits_and_music_fields_in_id3():
    metadata = studio.Metadata.model_validate(new_card(bpm=125.25, bpm_state="known",
                                                       key="8A", key_mode="camelot"))
    assert metadata.stored()["credits"]["composers"][1]["name"] == "Виктор"
    tags = card_tags(metadata)
    assert tags["TPE1"] == "Ансамбль/Анна/Мария"
    assert tags["TCOM"] == "Анна/Виктор"
    assert tags["TEXT"] == "Борис/Мария"
    assert tags["TKEY"] == "Am" and tags["CAMELOT_KEY"] == "8A"
    assert tags["TBPM"] == "125" and tags["BPM_EXACT"] == "125.25"
    assert tags["COMPOSER_LINKS: Анна telegram"] == "https://t.me/sample_artist"
    assert tags["COMPOSER_LINKS: Виктор website"] == "https://example.com/%D0%BC%D1%83%D0%B7%D1%8B%D0%BA%D0%B0"
    assert tags["LYRICIST_LINKS: Борис vk"] == "https://vk.com/sample_artist"
    assert tags["ARTIST_LINKS: Мария other 1"] == "https://example.net/artist"


@pytest.mark.parametrize("state", ["unknown", "not_applicable"])
def test_explicit_none_is_saved_without_invented_tags(state):
    metadata = studio.Metadata.model_validate(new_card(bpm=None, bpm_state=state, key=None, key_mode=state))
    assert metadata.stored()["bpm_state"] == metadata.stored()["key_mode"] == state
    tags = card_tags(metadata)
    assert "TBPM" not in tags and "TKEY" not in tags


def test_manual_key_keeps_user_value_and_unexpected_values_are_rejected():
    metadata = studio.Metadata.model_validate(new_card(key="Рага Бхайрав", key_mode="manual"))
    tags = card_tags(metadata)
    assert "TKEY" not in tags and tags["MANUAL_KEY"] == "Рага Бхайрав"
    for fields in ({"bpm_state": "unknown"}, {"key": "13A", "key_mode": "camelot"},
                   {"key": "8A", "key_mode": "notation"}, {"key": None, "key_mode": "manual"}):
        with pytest.raises(ValidationError):
            studio.Metadata.model_validate(new_card(**fields))


def test_rejects_unconfirmed_credits_and_private_links():
    for card in (new_card(lyricist="Другой"), new_card(instrumental=True)):
        with pytest.raises(ValidationError):
            studio.Metadata.model_validate(card)
    card = new_card()
    card["credits"]["performers"].append(dict(name="анна"))
    with pytest.raises(ValidationError):
        studio.Metadata.model_validate(card)
    card = new_card()
    card["credits"]["composers"][0]["links"]["telegram"] = "https://t.me/+" + "syntheticTestInvite"
    with pytest.raises(ValidationError):
        studio.Metadata.model_validate(card)
