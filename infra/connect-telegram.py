"""Root-only Telegram setup for Ubuntu 24.04. Python stdlib, read-only Bot API."""

import getpass
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import resource
from runpy import run_path
import ssl
import stat
import sys
import tempfile
from types import SimpleNamespace
from urllib.parse import urlencode
import warnings

ROOT = Path("/etc/radio-zrd")
DEFAULTS = Path(__file__).resolve().parents[1] / "config" / "defaults.json"
ORIGIN = "https://radio-zrd.example.invalid"
TOKEN = r"[1-9][0-9]{4,15}:[A-Za-z0-9_-]{20,128}"
USERNAME = r"[a-zA-Z0-9_]{5,32}"
READ_ONLY = {"getMe", "getWebhookInfo", "getChat", "getChatMember"}
FILE_LIMIT = 256 * 1024


class Stop(Exception):
    """Only safe static messages may be shown to the operator."""


def require(condition, message):
    if not condition:
        raise Stop(message)


def protected(directory):
    info = directory.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("unsafe directory")


def read_file(directory, filename):
    protected(directory)
    fd = os.open(directory / filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise ValueError("unsafe file")
        data = source.read(FILE_LIMIT + 1)
    if len(data) > FILE_LIMIT:
        raise ValueError("oversize file")
    return data.decode("utf-8")


def save(directory, filename, content):
    """No overwrite, even if another invocation just created the destination."""
    protected(directory)
    data = content.encode("utf-8")
    if len(data) > FILE_LIMIT:
        raise ValueError("oversize file")
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as output:
        temporary = Path(output.name)
        try:
            os.fchmod(output.fileno(), 0o600)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
            os.link(temporary, directory / filename)
        finally:
            temporary.unlink(missing_ok=True)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def valid_chat(value):
    return type(value) is int and -1_997_852_516_352 <= value < -1_000_000_000_000


def validate_env(group, values):
    if group == "api":
        valid = (values.keys() == {"TELEGRAM_BOT_TOKEN", "PUBLIC_BASE_URL"}
                 and re.fullmatch(TOKEN, values["TELEGRAM_BOT_TOKEN"])
                 and values["PUBLIC_BASE_URL"] == ORIGIN)
    elif group == "owner":
        valid = (values.keys() == {"OWNER_TELEGRAM_ID"}
                 and re.fullmatch("[1-9][0-9]{0,15}", values["OWNER_TELEGRAM_ID"])
                 and int(values["OWNER_TELEGRAM_ID"]) < 2**52)
    elif group == "telegram":
        ids = ("TELEGRAM_STORAGE_CHAT_ID", "TELEGRAM_GROUP_CHAT_ID")
        valid = (values.keys() == {"TELEGRAM_BOT_USERNAME", *ids}
                 and re.fullmatch(USERNAME, values["TELEGRAM_BOT_USERNAME"])
                 and all(re.fullmatch("-1[0-9]{12}", values[k]) and valid_chat(int(values[k]))
                         for k in ids) and values[ids[0]] != values[ids[1]])
    else:
        valid = False
    if not valid:
        raise ValueError("invalid configuration")
    return values


def read_env(directory, group):
    if group not in ("api", "telegram", "owner"):
        raise ValueError("unsupported group")
    values = {}
    for line in read_file(directory, group + ".env").splitlines():
        name, sep, value = line.partition("=")
        if not sep or name in values:
            raise ValueError("invalid file")
        values[name] = value
    return validate_env(group, values)


def save_env(directory, group, **values):
    validate_env(group, values)
    save(directory, group + ".env", "".join(f"{k}={v}\n" for k, v in values.items()))


def validate_topics(data):
    if (not isinstance(data, dict) or data.keys() != {"schema_version", "community_group_id", "topics"}
            or type(data["schema_version"]) is not int or data["schema_version"] != 1
            or not valid_chat(data["community_group_id"])
            or not isinstance(data["topics"], list) or not data["topics"]):
        raise ValueError("invalid topics")
    seen = set()
    for row in data["topics"]:
        if (not isinstance(row, dict) or row.keys() != {"name", "message_thread_id"}
                or not isinstance(row["name"], str) or not row["name"].strip()
                or not row["name"].isprintable() or len(row["name"]) > 128):
            raise ValueError("invalid topic")
        topic = row["message_thread_id"]
        if type(topic) is not int or not 0 < topic < 2**31 or topic in seen:
            raise ValueError("invalid thread")
        seen.add(topic)
    return data


def read_topics(directory):
    return validate_topics(json.loads(read_file(directory, "topics.json")))


def optional(reader, *args):
    try:
        return reader(*args)
    except FileNotFoundError:
        return None


def load_transport():
    """Load only the checked release source, also under python -I with no project on sys.path."""
    source = Path(__file__).resolve(strict=True).parents[1] / "services/bot/telegram_transport.py"
    for path in (source, *source.parents):
        info = path.lstat()
        expected = stat.S_ISREG if path == source else stat.S_ISDIR
        require(expected(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                "Нужна защищённая копия транспорта Telegram.")
    module = run_path(str(source))
    return SimpleNamespace(TelegramHTTPSConnection=module["TelegramHTTPSConnection"],
                           tls_context=module["tls_context"])


def exchange(method, path, params=None):
    """Only read-only requests via the checked local Telegram tunnel. No redirects."""
    require((method == "HEAD" and path == "/")
            or (method == "POST" and path.rsplit("/", 1)[-1] in READ_ONLY),
            "Доступно только чтение.")
    transport = load_transport()
    for attempt in range(2):
        try:
            connection = transport.TelegramHTTPSConnection("api.telegram.org", timeout=10)
            try:
                if method == "HEAD":
                    connection.request("HEAD", "/")
                else:
                    connection.request("POST", path, urlencode(params or {}),
                                       {"Content-Type": "application/x-www-form-urlencoded"})
                response = connection.getresponse()
                if not attempt and response.status in (502, 503, 504):
                    continue
                return response.status, response.read(FILE_LIMIT + 1)
            finally:
                connection.close()
        except ssl.SSLError:
            raise Stop("Ошибка TLS. Проверьте часы VPS и доверенные сертификаты.") from None
        except (TimeoutError, ConnectionError, http.client.IncompleteRead):
            if attempt:
                raise Stop("Нет ответа Telegram. Проверьте локальный прокси.") from None
        except (OSError, http.client.HTTPException):
            raise Stop("Нет связи с Telegram. Проверьте локальный прокси.") from None


def reachability():
    status, _ = exchange("HEAD", "/")
    require(status in (200, 301, 302, 303, 307, 308, 404, 405),
            "Telegram недоступен или ограничил запросы. Повторите позднее.")


class Telegram:
    def __init__(self, token):
        require(re.fullmatch(TOKEN, token), "Неверный формат BOT_TOKEN.")
        self._token = token

    def call(self, method, params=None):
        require(method in READ_ONLY, "Доступно только чтение сведений о боте и чатах.")
        status, body = exchange("POST", f"/bot{self._token}/{method}", params)
        require(status != 429, "Telegram ограничил частоту. Повторите проверку позднее.")
        require(status != 401, "Telegram отклонил токен. Проверьте действующий API Token.")
        require(status not in (400, 403), "Проверьте ID, наличие бота в чате и его доступ.")
        require(status == 200 and len(body) <= FILE_LIMIT, "Telegram не подтвердил запрос.")
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            raise Stop("Неверный формат ответа Telegram.") from None
        require(isinstance(data, dict) and data.get("ok") is True
                and isinstance(data.get("result"), dict), "Telegram не подтвердил операцию.")
        return data["result"]


def parse_link(raw):
    """An ordinary message id is never treated as a thread id."""
    match = re.fullmatch(
        r"(?:https://)?t\.me/(?:c/([1-9][0-9]{0,11})|([a-zA-Z0-9_]{1,32}))/"
        r"(?:([1-9][0-9]{0,9})/)?[1-9][0-9]{0,9}(?:\?thread=([1-9][0-9]{0,9}))?", raw
    )
    if not match:
        raise ValueError("message link required")
    channel, name, path_id, query_id = match.groups()
    if ((path_id and query_id) or (channel and int(channel) > 997_852_516_352)
            or (name and name.lower() in {"c", "joinchat", "addlist", "proxy", "s"})):
        raise ValueError("ambiguous link")
    topic = int(path_id or query_id or "0")
    if topic >= 2**31:
        raise ValueError("invalid thread")
    return (-1_000_000_000_000 - int(channel) if channel else "@" + name, topic or None)


def target(raw):
    if re.fullmatch("-1[0-9]{12}", raw) and valid_chat(int(raw)):
        return int(raw), None
    return parse_link(raw)


def inspect_chat(api, bot, reference, *, channel):
    chat = api.call("getChat", {"chat_id": reference})
    chat_id = chat.get("id")
    require(valid_chat(chat_id) and (isinstance(reference, str) or chat_id == reference),
            "ID чата не подтверждён.")
    member = api.call("getChatMember", {"chat_id": chat_id, "user_id": bot["id"]})
    user = member.get("user")
    require(isinstance(user, dict) and user.get("id") == bot["id"], "Участник не подтверждён.")
    admin = member.get("status") == "administrator"
    if channel:
        require(chat.get("type") == "channel" and not any(chat.get(k) for k in (
            "username", "active_usernames", "linked_chat_id", "message_auto_delete_time"
        )), "Нужен закрытый технический канал без связанной группы и автоудаления.")
        require(admin and member.get("can_post_messages") is True,
                "У бота нет права публикации в техническом канале.")
        if any(k.startswith("can_") and k not in {"can_post_messages", "can_manage_chat"}
               and v is True for k, v in member.items()):
            print("Сверьте дополнительные права бота в канале с владельцем.")
        print("Закрытый канал и право публикации подтверждены.")
    else:
        require(chat.get("type") == "supergroup" and chat.get("is_forum") is True,
                "Указанная группа не является форумом.")
        restricted = member.get("status") == "restricted" and member.get("is_member") is True
        require(admin or member.get("status") == "member" or restricted,
                "Бот не состоит в указанном форуме.")
        print("Участие бота в форуме подтверждено.")
        rights = member if restricted else chat.get("permissions")
        if not admin and (not isinstance(rights, dict)
                          or not all(rights.get(k) is True for k in
                                     ("can_send_messages", "can_send_photos"))):
            print("Не подтверждены права на отправку текста и фото в группе.")
        if not admin and bot.get("can_read_all_group_messages") is not True:
            print("Полное чтение сообщений группы не подтверждено. Настройки не менялись.")
    return chat_id


def membership_chats():
    """Read only the two agreed chat IDs from this release. No invite URLs or credentials."""
    parent = DEFAULTS.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode):
        raise ValueError("invalid config directory")
    fd = os.open(DEFAULTS, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > FILE_LIMIT:
            raise ValueError("invalid config")
        if os.geteuid() == 0 and any(s.st_uid != 0 or s.st_mode & 0o022 for s in (parent, info)):
            raise ValueError("untrusted config")
        settings = json.loads(source.read(FILE_LIMIT + 1))
    chats = settings["membership"]["chat_ids"]
    if (not isinstance(chats, list) or len(chats) != 2 or not all(map(valid_chat, chats))
            or chats[0] == chats[1]):
        raise ValueError("invalid membership chat ids")
    return chats


def inspect_membership_admin(api, bot, *, first_only=False):
    """Check bot administration only in the communities enabled for this build."""
    try:
        chats = membership_chats()
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        print("Проверка чатов подписки недоступна. Проверьте membership.chat_ids и права "
              "на config/defaults.json.")
        return False
    confirmed = True
    for position, chat_id in enumerate(chats[:1] if first_only is True else chats, start=1):
        label = f"Чат подписки № {position}."
        try:
            member = api.call("getChatMember", {"chat_id": chat_id, "user_id": bot["id"]})
            user = member.get("user")
            if (not isinstance(user, dict) or type(user.get("id")) is not int
                    or user["id"] != bot["id"] or user.get("is_bot") is not True):
                raise Stop("Бот не подтверждён.")
            if member.get("status") == "administrator":
                print(label, "Бот является администратором.")
                continue
            if member.get("status") not in ("member", "restricted", "left", "kicked"):
                raise Stop("Статус не подтверждён.")
            print(label, "У бота нет статуса администратора.")
        except (Stop, OSError, http.client.HTTPException):
            print(label, "Не удалось подтвердить статус бота. Проверьте доступ и повторите позже.")
        confirmed = False
    return confirmed


def release_settings():
    # The SHA-256 verified operator package contains only the approved pair, bot name,
    # public username and a digest of the invitation. No credentials or private link.
    try:
        values = json.loads(read_file(Path(__file__).resolve().parent, "closed-binding.json"))
        if (not isinstance(values, dict) or set(values) !=
                {"owner", "admin", "bot", "public_name", "invite_digest"}
                or not all(type(v) is str for v in values.values())
                or any(not re.fullmatch("[1-9][0-9]{0,15}", values[k])
                       or int(values[k]) >= 2**52 for k in ("owner", "admin"))
                or values["owner"] == values["admin"]
                or not re.fullmatch("[a-f0-9]{64}", values["invite_digest"])
                or not re.fullmatch(USERNAME, values["public_name"])
                or values["bot"] != "radio_zrd_example_bot"):
            raise ValueError
        return values
    except (OSError, ValueError, RecursionError):
        raise Stop("Не подтверждена привязка ролей проверенной сборки.") from None


def closed_binding():
    values = release_settings()
    return {k: values[k] for k in ("owner", "admin", "bot")}


def identify(api, token):
    bot = api.call("getMe")
    require(bot.get("is_bot") is True and type(bot.get("id")) is int
            and bot["id"] == int(token.partition(":")[0])
            and isinstance(bot.get("username"), str) and re.fullmatch(USERNAME, bot["username"]),
            "Бот не подтверждён через getMe.")
    binding = closed_binding()
    require(bot["username"].casefold() == binding["bot"].casefold()
            and str(bot["id"]) not in (binding["owner"], binding["admin"]),
            "Токен принадлежит другому боту. Нужен @radio_zrd_example_bot. Настройки не изменены.")
    return bot


def check_saved_admin(directory):
    saved = optional(read_env, directory, "api")
    require(saved, "Для отдельной проверки сначала подключите бота.")
    token = saved["TELEGRAM_BOT_TOKEN"]
    api = Telegram(token)
    return 0 if inspect_membership_admin(api, identify(api, token)) else 2


def verify_invites(directory, ask=None, *, on_verified=None):
    """Check both release bindings without storing links or sending the private invite."""
    try:
        private_id, public_id = membership_chats()
        api = Telegram(read_env(directory, "api")["TELEGRAM_BOT_TOKEN"])
        private = None
        if ask is None:
            settings = release_settings()
            public = "https://t.me/" + settings["public_name"]
        else:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                private = ask("Закрытая ссылка (ввод скрыт) > ")
                public = ask("Публичная ссылка (ввод скрыт) > ")
            require(isinstance(private, str) and isinstance(public, str), "Нужны обе ссылки.")
    except (Stop, OSError, ValueError, TypeError, KeyError, RecursionError, getpass.GetPassWarning):
        print("Обе ссылки не проверены. Проверьте настройки и защищённый ввод.")
        return 2

    match = re.fullmatch(r"https://t\.me/([a-zA-Z0-9_]{1,32})", public)
    if not match or match[1].lower() in {"c", "s", "joinchat", "proxy", "addlist", "share"}:
        print("Публичная ссылка не подтверждена. Закрытая не проверялась.")
        return 2
    name = match[1]
    confirmed = True
    for label, expected, reference in (
        ("Публичная ссылка", public_id, "@" + name),
        ("Закрытая ссылка", private_id, private_id),
    ):
        if expected == private_id and private is not None and not re.fullmatch(
            r"https://t\.me/(?:\+|joinchat/)[A-Za-z0-9_-]{1,256}", private
        ):
            print("Закрытая ссылка не подтверждена. Проверьте формат приглашения.")
            return 2
        try:
            chat = api.call("getChat", {"chat_id": reference})
        except (Stop, OSError, http.client.HTTPException, ValueError, RecursionError):
            print(label, "не подтверждена. Не удалось получить сведения у Telegram.")
            if expected == public_id:
                print("Закрытая ссылка не проверялась.")
            return 2
        chat_id = chat.get("id")
        if type(chat_id) is int and 0 < abs(chat_id) < 2**52 and chat_id != expected:
            print(label, "указывает на другой чат. Остановитесь и сверьте привязку с владельцем.")
            if expected == public_id:
                print("Закрытая ссылка не проверялась.")
            return 3
        valid = type(chat_id) is int and chat_id == expected and chat.get("type") in (
            "channel", "supergroup"
        )
        if expected == public_id:
            aliases = chat.get("active_usernames", [])
            if isinstance(aliases, list):
                names = [*aliases]
                if "username" in chat:
                    names.append(chat["username"])
                valid = (valid and all(isinstance(n, str) and n.isascii() for n in names)
                         and any(n.casefold() == name.casefold() for n in names))
            else:
                valid = False
        else:
            # Telegram may expose only this bot's own primary invitation.
            candidate = chat.get("invite_link")
            if ask is None:
                if (isinstance(candidate, str) and re.fullmatch(
                        r"https://t\.me/\+[A-Za-z0-9_-]{1,256}", candidate)
                        and hmac.compare_digest(hashlib.sha256(candidate.encode()).hexdigest(),
                                                settings["invite_digest"])):
                    private = candidate
            valid = valid and bool(private) and candidate == private
        if valid:
            print(label, "подтверждена.")
        else:
            print(label, "не подтверждена. Расхождение не доказано.")
            confirmed = False
    if confirmed and on_verified is not None:
        on_verified((private, public))
    return 0 if confirmed else 2


def collect_topics(api, group_id, first, ask):
    threads = [first] if first else []
    print("Добавьте только нужные темы. Пустой ввод завершит список.")
    while True:
        raw = ask("Ссылка из темы или проверенный message_thread_id > ").strip()
        if not raw:
            break
        if re.fullmatch("[1-9][0-9]{0,9}", raw) and int(raw) < 2**31:
            thread = int(raw)
        else:
            try:
                reference, thread = parse_link(raw)
            except ValueError:
                print("Нужна ссылка на сообщение в теме. Приглашения не подходят.")
                continue
            if not thread:
                print("В ссылке нет явного ID темы. Номер сообщения не используется.")
                continue
            if isinstance(reference, str):
                reference = api.call("getChat", {"chat_id": reference}).get("id")
            if reference != group_id:
                print("Ссылка из другого чата пропущена. Введите верную ссылку.")
                continue
        if thread not in threads:
            threads.append(thread)
        print(f"Различных ID тем в списке — {len(threads)}.")
    if not threads:
        return None
    return validate_topics({"schema_version": 1, "community_group_id": group_id,
                            "topics": [{"name": str(n), "message_thread_id": n} for n in threads]})


def connect(directory, ask=getpass.getpass, *, on_webhook=None, first_only=False):
    binding = closed_binding()
    reachability()
    print("Доступ к Telegram по HTTPS есть. Все поля вводятся скрыто.")
    directory.mkdir(mode=0o700, exist_ok=True)
    protected(directory)
    saved = optional(read_env, directory, "api")
    owner = optional(read_env, directory, "owner")
    chats = optional(read_env, directory, "telegram")
    topics = optional(read_topics, directory)
    require(not owner or owner["OWNER_TELEGRAM_ID"] == binding["owner"],
            "Сохранённая привязка владельца отличается. Перезапись запрещена.")
    token = saved["TELEGRAM_BOT_TOKEN"] if saved else ask("Действующий BOT_TOKEN > ")
    api = Telegram(token)
    bot = identify(api, token)
    username = bot.get("username")
    require(not chats or username.casefold() == chats["TELEGRAM_BOT_USERNAME"].casefold(),
            "Имя бота отличается от сохранённой привязки. Файлы не заменены.")
    if not saved:
        save_env(directory, "api", TELEGRAM_BOT_TOKEN=token, PUBLIC_BASE_URL=ORIGIN)
    print("Бот подтверждён через getMe. Действующий токен находится в защищённом api.env.")
    webhook = api.call("getWebhookInfo")
    require(isinstance(webhook.get("url"), str), "Не удалось проверить действующий webhook.")
    if on_webhook is not None:
        on_webhook(bool(webhook["url"]))
    if webhook["url"]:
        print("Webhook уже настроен. Не запускайте polling и не меняйте получателя.")
    else:
        print("Webhook не указан. Наличие другого потребителя getUpdates пока неизвестно.")
    if webhook.get("last_error_date"):
        print("Telegram сообщает о прошлой ошибке доставки.")
    if not owner:
        save_env(directory, "owner", OWNER_TELEGRAM_ID=binding["owner"])
    channel = (int(chats["TELEGRAM_STORAGE_CHAT_ID"]) if chats else
               target(ask("Закрытый канал, ссылка на сообщение или Chat ID > ").strip())[0])
    require(type(channel) is int, "Требуется закрытый канал с числовым ID.")
    storage = inspect_chat(api, bot, channel, channel=True)
    reference, first = ((int(chats["TELEGRAM_GROUP_CHAT_ID"]), None) if chats else
                        target(ask("Форум, ссылка на сообщение в теме или Chat ID > ").strip()))
    group = inspect_chat(api, bot, reference, channel=False)
    require(group != storage, "Канал хранения и форум должны различаться.")
    require(not topics or topics["community_group_id"] == group,
            "Сохранённые темы относятся к другой группе.")
    options = {"first_only": True} if first_only is True else {}
    confirmed = inspect_membership_admin(api, bot, **options)
    if not confirmed:
        target_chats = "в первом сообществе" if first_only is True else "в обоих сообществах"
        print(f"Для getChatMember нужен статус администратора {target_chats}. "
              "Удаление сообщений, блокировка и управление администраторами не требуются.")
    if not chats:
        save_env(directory, "telegram", TELEGRAM_BOT_USERNAME=username,
                 TELEGRAM_STORAGE_CHAT_ID=str(storage), TELEGRAM_GROUP_CHAT_ID=str(group))
    if not topics:
        if first:
            print("ID темы из первой ссылки включён в список.")
        topics = collect_topics(api, group, first, ask)
        if not topics:
            print("ID тем пока не получены. Повторите запуск, когда появятся ссылки или ID.")
            return 2
        save(directory, "topics.json", json.dumps(topics, ensure_ascii=False, indent=2) + "\n")
    print(f"В topics.json сохранено ID тем — {len(topics['topics'])}.")
    print("Требуется отдельная сверка тем. Сообщений и изменений в Telegram нет.")
    if not confirmed:
        print("Подключение не завершено. После проверки прав повторите запуск. Вводить токен заново не нужно.")
        return 2
    return 0


def main():
    try:
        require(sys.flags.isolated and os.geteuid() == 0 and all(os.isatty(i) for i in (0, 1, 2)),
                "Нужен личный терминал и запуск sudo python3 -I infra/connect-telegram.py.")
        require(sys.argv[1:] in ([], ["--check-membership-admin"]),
                "Допустим только параметр --check-membership-admin.")
        script = Path(__file__).resolve(strict=True)
        for path in (script, *script.parents):
            info = path.stat()
            require(info.st_uid == 0 and not info.st_mode & 0o022,
                    "Используйте проверенную копию root в защищённом каталоге.")
        os.umask(0o077)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        warnings.simplefilter("error", getpass.GetPassWarning)
        return check_saved_admin(ROOT) if sys.argv[1:] else connect(ROOT)
    except Stop as exc:
        print(str(exc), file=sys.stderr)
    except (ValueError, RecursionError):
        print("Проверьте формат ID, ссылок, конфигурации и права 0700/0600.", file=sys.stderr)
    except (OSError, EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        print("Проверьте терминал и доступ к файлам. Перезаписи не было.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
