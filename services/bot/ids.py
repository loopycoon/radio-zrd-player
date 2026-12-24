"""TTY-only helper for the Owner. Accept message links, never invite links."""

import argparse
import getpass
import os
import re
import sys
import warnings

from services.bot.storage import BotAPI, StorageError


def parse_message_link(link: str) -> tuple[int | str, int | None]:
    fields = re.fullmatch(
        r"(?:https://)?t\.me/(?:c/([1-9][0-9]{0,11})|([a-zA-Z0-9_]{1,32}))/"
        r"(?:([1-9][0-9]{0,9})/)?[1-9][0-9]{0,9}(?:\?thread=([1-9][0-9]{0,9}))?",
        link.strip(),
    )
    if not fields:
        raise ValueError("invalid_message_link")
    channel, username, path_thread, query_thread = fields.groups()
    if (path_thread and query_thread) or (channel and int(channel) > 997_852_516_352):
        raise ValueError("invalid_message_link")
    if username and username.casefold() in {"c", "joinchat", "addlist", "proxy", "s"}:
        raise ValueError("invalid_message_link")
    thread = path_thread or query_thread
    return (
        -1_000_000_000_000 - int(channel) if channel else username,
        int(thread) if thread else None,
    )


def show_ids(link: str, *, public_token: str | None = None) -> int:
    try:
        target, topic = parse_message_link(link)
        if isinstance(target, str):
            if not public_token:
                print("Для публичной группы нужна команда stage.sh ids-public.")
                return 2
            with BotAPI(public_token) as api:
                target = api.public_forum_id(target)
        print(f"Chat ID = {target}")
        print(f"Topic ID = {topic}" if topic else "В ссылке нет явного ID темы.")
        return 0
    except (ValueError, EOFError, OSError, getpass.GetPassWarning, StorageError):
        print("Проверьте ссылку на сообщение и доступ к группе.")
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--lookup-public-group", action="store_true")
    args = parser.parse_args()
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("Нужен личный интерактивный терминал.")
        return 1
    try:
        # Refuse the fallback which echoes input if a terminal lacks masking.
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            link = getpass.getpass("Ссылка на сообщение (ввод скрыт) > ")
        token = os.environ.get("TELEGRAM_BOT_TOKEN") if args.lookup_public_group else None
        return show_ids(link, public_token=token)
    except (EOFError, OSError, getpass.GetPassWarning):
        print("Проверьте терминал.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
