"""Local P0-F experiment for one test airing. No webhook or message archive."""

import hmac
from dataclasses import dataclass, field


def _positive(value) -> bool:
    return type(value) is int and value > 0


@dataclass
class TopicProbe:
    chat_id: int
    topic_id: int
    card_id: int
    start_utc: int
    end_utc: int
    secret: str = field(repr=False)
    _seen: set[int] = field(default_factory=set, init=False)
    _links: dict[int, str] = field(default_factory=dict, init=False)

    def __post_init__(self):
        if (
            type(self.chat_id) is not int
            or not -1_997_852_516_352 <= self.chat_id < -1_000_000_000_000
            or not all(_positive(i) for i in (self.topic_id, self.card_id, self.start_utc, self.end_utc))
            or self.start_utc >= self.end_utc
            or not self.secret
        ):
            raise ValueError("invalid_binding")

    @property
    def card_link(self) -> str:
        # Private message links use the MTProto channel ID, not the Bot API chat ID.
        channel = -self.chat_id - 1_000_000_000_000
        return f"https://t.me/c/{channel}/{self.topic_id}/{self.card_id}"

    def _allowed(self, message) -> bool:
        if not isinstance(message, dict):
            return False
        chat = message.get("chat")
        return (
            isinstance(chat, dict)
            and chat.get("type") == "supergroup"
            and chat.get("id") == self.chat_id
            and message.get("message_thread_id") == self.topic_id
            and message.get("is_topic_message") is True
            and _positive(message.get("message_id"))
        )

    def classify(self, secret: str, update: dict) -> str | None:
        if not isinstance(secret, str) or not hmac.compare_digest(secret.encode(), self.secret.encode()):
            raise PermissionError("invalid_secret")
        if not isinstance(update, dict):
            return None
        uid = update.get("update_id")
        if not _positive(uid) or uid in self._seen:
            return None
        message = update.get("message", update.get("edited_message"))
        if not self._allowed(message):
            return None
        mid = message["message_id"]
        sent = message.get("date")
        if mid == self.card_id or not _positive(sent) or sent < self.start_utc:
            return None
        self._seen.add(uid)
        if mid in self._links:
            # Edits retain their original link. Use send time, never edit time.
            return self._links[mid]
        reply = message.get("reply_to_message")
        if self._allowed(reply) and (
            reply["message_id"] == self.card_id or self._links.get(reply["message_id"]) == "exact_reply"
        ):
            self._links[mid] = "exact_reply"
        elif sent < self.end_utc:
            self._links[mid] = "time_window"
        return self._links.get(mid)
