from dataclasses import replace
from datetime import UTC, datetime

import pytest

from services.bot.card import Card
from services.bot.topics import TopicProbe
from services.radio.probe import Airing

CHAT = -1001234567890


def message(mid, sent=100, **fields):
    return {
        "chat": {"type": "supergroup", "id": CHAT},
        "message_id": mid,
        "message_thread_id": 88,
        "is_topic_message": True,
        "date": sent,
        **fields,
    }


@pytest.fixture
def topic():
    return TopicProbe(CHAT, 88, 89, 100, 120, "synthetic-webhook-secret")


def deliver(topic, uid, msg, *, edited=False):
    key = "edited_message" if edited else "message"
    return topic.classify(topic.secret, {"update_id": uid, key: msg})


def test_topic_card_nested_and_late(topic):
    assert topic.card_link == "https://t.me/c/1234567890/88/89"
    assert deliver(topic, 1, message(90, reply_to_message=message(89))) == "exact_reply"
    assert deliver(topic, 2, message(91, 150, reply_to_message=message(90))) == "exact_reply"
    assert deliver(topic, 3, message(92, 161, reply_to_message=message(89))) == "exact_reply"
    assert deliver(topic, 4, message(93, 120)) is None
    assert deliver(topic, 5, message(94, 99)) is None
    assert deliver(topic, 6, message(95, 119)) == "time_window"
    assert deliver(topic, 7, message(96, 119, reply_to_message=message(95))) == "time_window"


def test_replay_edit_and_secret(topic):
    with pytest.raises(PermissionError):
        topic.classify("mismatch", {"update_id": 1, "message": message(90)})
    assert deliver(topic, 1, message(90)) == "time_window"
    assert deliver(topic, 1, message(90)) is None
    assert deliver(topic, 2, message(90, edit_date=125), edited=True) == "time_window"
    assert "synthetic-webhook-secret" not in repr(topic)


@pytest.mark.parametrize("msg", [
    message(90, message_thread_id=99),
    message(90, chat={"id": CHAT - 1, "type": "supergroup"}),
    message(90, chat={"id": 5, "type": "private"}),
    message(90, is_topic_message=False),
    message(90, 150, reply_to_message=message(89, message_thread_id=99)),
    message(90, 150, external_reply=message(89)),
    message(0),
    {},
])
def test_unrelated_or_malformed(topic, msg):
    assert deliver(topic, 1, msg) is None
    assert deliver(topic, 2, message(91, 150, reply_to_message=message(90))) is None


def test_bad_forum_id():
    with pytest.raises(ValueError):
        TopicProbe(-100, 88, 89, 100, 120, "test")


def test_card_preview_bound_to_source_event_and_respects_privacy():
    event = Airing(1, "v1", 0, 0.1, datetime.now(UTC))
    data = Card(
        event.airing_id, event.version_id, 1, "Проверка", "Синтетика", "Тест", "Сигнал",
        "Город", False, "Описание", "Оценить звук", 0, 0, "private-ref",
    )
    preview = data.preview(event, "Synthetic_bot")
    assert preview["launch_url"] == f"https://t.me/Synthetic_bot?startapp={event.airing_id}"
    assert preview["started_at"] == event.server_start_at.isoformat()
    assert "Оценить звук" in preview["text"] and "Город" not in preview["text"]
    assert "Город" in replace(data, city_public=True).preview(event, "Synthetic_bot")["text"]
    assert "private-ref" not in str(preview)
    with pytest.raises(ValueError, match="invalid_airing"):
        data.preview(replace(event, sequence=2), "Synthetic_bot")
    with pytest.raises(ValueError, match="unknown_rating"):
        replace(data, likes=-1).preview(event, "Synthetic_bot")
    with pytest.raises(ValueError, match="card_too_long"):
        replace(data, description="и" * 1025).preview(event, "Synthetic_bot")
