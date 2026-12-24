"""Root-only, interactive secret setup on the VPS. No arguments contain secrets."""

import argparse
import getpass
import json
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

ROOT = Path("/etc/radio-zrd")
BOT_ACTIONS = ("ids-public", "preflight", "roundtrip-test-channel")
ORIGIN = "https://radio-zrd.example.invalid"
GROUPS = {
    "telegram": {
        "TELEGRAM_BOT_USERNAME": r"[a-zA-Z0-9_]{5,32}",
        "TELEGRAM_STORAGE_CHAT_ID": r"-1[0-9]{12}",
        "TELEGRAM_GROUP_CHAT_ID": r"-1[0-9]{12}",
    },
    "owner": {
        "OWNER_TELEGRAM_ID": r"[1-9][0-9]{0,15}",
    },
    "api": {
        "TELEGRAM_BOT_TOKEN": r"[1-9][0-9]{4,15}:[A-Za-z0-9_-]{20,128}",
    },
    "acoustid-test": {
        "ACOUSTID_APP_KEY": r"[a-zA-Z0-9_-]{4,128}",
        "ACOUSTID_TEST_USER_KEY": r"[a-zA-Z0-9_-]{4,128}",
    },
}


def collect(group, ask=getpass.getpass):
    result = {key: ask(key + " (ввод скрыт) > ") for key in GROUPS[group]}
    if group == "api":
        result["PUBLIC_BASE_URL"] = ORIGIN
    return validate(group, result)


def validate(group, result):
    expected = set(GROUPS[group])
    if group == "api":
        expected.add("PUBLIC_BASE_URL")
        if result.get("PUBLIC_BASE_URL") != ORIGIN:
            raise ValueError("Проверьте адрес приложения")
    if result.keys() != expected:
        raise ValueError("Неверный набор полей в " + group + ".env")
    for key, pattern in GROUPS[group].items():
        if not re.fullmatch(pattern, result[key]):
            raise ValueError(f"Недопустимый формат поля {key}")
    if group == "telegram" and result["TELEGRAM_GROUP_CHAT_ID"] == result["TELEGRAM_STORAGE_CHAT_ID"]:
        raise ValueError("Канал и группа должны отличаться")
    if group == "telegram" and any(
        not -1_997_852_516_352 <= int(result[key]) <= -1_000_000_000_001
        for key in ("TELEGRAM_STORAGE_CHAT_ID", "TELEGRAM_GROUP_CHAT_ID")
    ):
        raise ValueError("Неверный ID канала или супергруппы")
    if group == "owner":
        if int(result["OWNER_TELEGRAM_ID"]) >= 2**52:
            raise ValueError("Некорректный Owner ID")
    return result


def private_directory(directory):
    metadata = directory.lstat()
    if (not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.geteuid()
            or metadata.st_mode & 0o077):
        raise ValueError("Каталог должен быть закрыт для остальных пользователей")


def read_group(directory, group):
    """Only for the two files created by collect. Never source shell expressions."""
    if group not in ("api", "telegram"):
        raise ValueError("Неизвестный набор параметров")
    private_directory(directory)
    path = directory / (group + ".env")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_nlink != 1 or info.st_size > 2048):
            raise ValueError("Проверьте права и размер " + path.name)
        raw = source.read(2049)
    if not raw.isascii() or len(raw) > 2048:
        raise ValueError("Неверный формат " + path.name)
    values = {}
    for line in raw.decode("ascii").splitlines():
        key, sep, value = line.partition("=")
        if not sep or key in values:
            raise ValueError("Неверный формат " + path.name)
        values[key] = value
    return validate(group, values)


def bot_check(directory, action, release, ask=getpass.getpass):
    """Send only the required fields over a pipe, never Docker args or Config.Env."""
    if action not in BOT_ACTIONS or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", release):
        raise ValueError("Неверное имя проверки или сборки")
    values = read_group(directory, "api")
    if action == "ids-public":
        values = {"TELEGRAM_BOT_TOKEN": values["TELEGRAM_BOT_TOKEN"],
                  "link": ask("Ссылка на сообщение публичной группы (ввод скрыт) > ")}
    else:
        values.update(read_group(directory, "telegram"))
    if action == "roundtrip-test-channel":
        expected = ask("Для отправки и удаления одного MP3 введите ID тестового канала > ")
        if expected != values["TELEGRAM_STORAGE_CHAT_ID"]:
            raise ValueError("Канал не подтверждён. Отправки нет.")
        del values["PUBLIC_BASE_URL"]
    command = [
        "docker", "run", "--rm", "-i", "--pull", "never", "--log-driver", "none",
        "--network=none", "--env=TELEGRAM_PROXY_URL=unix:///run/zrd-telegram/api.sock",
        "--mount=type=volume,src=zrd-telegram-socket,dst=/run/zrd-telegram,readonly",
        "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--tmpfs", "/tmp:size=256m,noexec,nosuid,nodev",
        "zrd-staging:" + release, "python", "-m", "services.bot.diagnostics", action,
    ]
    return subprocess.run(command, input=json.dumps(values).encode("ascii")).returncode


def write_group(directory, group, values, rotate=False):
    directory.mkdir(mode=0o700, exist_ok=True)
    private_directory(directory)
    path = directory / (group + ".env")
    if path.is_symlink() or path.exists() != rotate:
        raise ValueError("Проверьте наличие файла и режим --rotate")
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as target:
        temp = Path(target.name)
        try:
            for name, value in values.items():
                target.write(f"{name}={value}\n")
            target.flush()
            os.fsync(target.fileno())
            if rotate:
                os.replace(temp, path)
            else:
                os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def init_database(directory):
    """Provision new staging credentials exactly once. Never reset an existing DB."""
    for group in ("postgres", "runtime", "migration"):
        if (directory / (group + ".env")).exists():
            raise ValueError("Существующая конфигурация БД. Автоматический сброс запрещён.")
    # This file is named secrets.py and must also run directly as a script.
    admin, runtime = os.urandom(32).hex(), os.urandom(32).hex()
    write_group(directory, "postgres", {
        "POSTGRES_USER": "zrd", "POSTGRES_DB": "zrd", "POSTGRES_PASSWORD": admin
    })
    write_group(directory, "migration", {
        "DATABASE_URL": f"postgresql+psycopg://zrd:{admin}@db/zrd",
        "ZRD_INITIAL_PASSWORD": runtime
    })
    write_group(directory, "runtime", {
        "DATABASE_URL": f"postgresql+psycopg://zrd_runtime:{runtime}@db/zrd"
    })


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("group", choices=list(GROUPS) + ["database", *BOT_ACTIONS])
    parser.add_argument("--release", default="")
    parser.add_argument("--rotate", action="store_true")
    args = parser.parse_args()
    if os.geteuid() != 0 or not os.isatty(0) or not os.isatty(2):
        raise SystemExit("Требуются root и интерактивный терминал")
    os.umask(0o077)
    try:
        # Never allow getpass to fall back to echoed input.
        import warnings
        warnings.simplefilter("error", getpass.GetPassWarning)
        if args.group in BOT_ACTIONS:
            if args.rotate or not args.release or not os.isatty(1):
                raise ValueError("Проверку запускайте через stage.sh в личном терминале.")
            raise SystemExit(bot_check(ROOT, args.group, args.release))
        if args.release:
            raise ValueError("Параметр --release предназначен для проверок.")
        if args.group == "database":
            if args.rotate:
                raise ValueError("Пароль БД меняется отдельно и синхронно с ролью PostgreSQL.")
            init_database(ROOT)
        elif args.group == "owner" and args.rotate:
            raise ValueError("Смена Owner требует отдельной процедуры.")
        else:
            values = collect(args.group)
            write_group(ROOT, args.group, values, args.rotate)
    except UnicodeError:
        raise SystemExit("Некорректная кодировка ввода.") from None
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    except (OSError, EOFError, getpass.GetPassWarning):
        raise SystemExit("Запись не выполнена. Проверьте терминал и права.") from None
    print("Сохранено вне репозитория. Пересоздайте только затронутый сервис.")


if __name__ == "__main__":
    main()
