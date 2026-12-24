import httpx
import pytest

from services.bot.ids import parse_message_link
from services.bot.storage import BotAPI, StorageError
from tests.test_telegram_storage import CHAT, TOKEN, ok


@pytest.mark.parametrize("link, result", [
    ("https://t.me/c/912/17", (CHAT, None)),
    ("t.me/c/912/44/17", (CHAT, 44)),
    ("t.me/c/912/17?thread=44", (CHAT, 44)),
    ("https://t.me/Example_Group/58/99", ("Example_Group", 58)),
    ("https://t.me/Example_Group/58", ("Example_Group", None)),
])
def test_private_and_public_links(link, result):
    assert parse_message_link(link) == result


@pytest.mark.parametrize("link", [
    "https://t.me/+token", "t.me/joinchat/888", "https://t.me.invalid/c/912/17",
    "https://t.me/c/912/8/15?thread=44", "https://t.me/c/997852516353/11",
    "https://t.me/c/912/8?thread=0", "t.me/Example/8?comment=22", "t.me/c/1",
])
def test_refuse_invites_invalid_or_ambiguous(link):
    with pytest.raises(ValueError):
        parse_message_link(link)


def test_lookup_uses_only_public_name():
    def handle(request):
        assert request.url.path.endswith("/getChat")
        assert request.read() == b"chat_id=%40Example"
        return ok({"type": "supergroup", "is_forum": True, "id": CHAT})

    with BotAPI(TOKEN, transport=httpx.MockTransport(handle)) as api:
        assert api.public_forum_id("Example") == CHAT
        with pytest.raises(StorageError, match="invalid_forum"):
            api.public_forum_id("https://t.me/Example/123")
