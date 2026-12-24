"""One interactive, root-only entry point. Never modify updates, webhook or BotFather."""

import fcntl
import getpass
import hashlib
import http.client
import json
import os
import pwd
import re
import resource
import ssl
import stat
import subprocess
import sys
import time
import warnings
from pathlib import Path
from runpy import run_path

BASE = Path(__file__).resolve().parent.parent
CONNECT = BASE / "infra/connect-telegram.py"
TOPICS = BASE / "services/bot/topic_probe.py"
PYTHON = "/usr/bin/python3"
SHM = Path("/dev/shm")
API = "api.telegram.org"
CC0_SHA256 = "760d4dba26182a32d850797cc68a3ffddf628470080c6195bdd2cb26c150b6b9"
DOCKER_ENV = {"PATH": "/usr/bin:/bin", "HOME": "/root"}


TRANSPORT = BASE / "services/bot/telegram_transport.py"
RELAY = BASE / "infra/telegram-relay.yaml"
LAUNCH = BASE / "infra/closed-launch.py"
MENU = BASE / "infra/private-menu.py"
SITE = BASE / "infra/closed-site.py"
TAG = r"check-[a-f0-9]{12}"


def preflight():
    """Only Telegram, only through the approved tunnel. No lookup of Telegram DNS here."""
    print("UTC", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    start = time.monotonic()
    stage, result = "proxy", "failed"
    try:
        # telegram-setup.py can also run unprivileged from a verified SSH checkout.
        if os.geteuid() == 0:
            trusted(TRANSPORT)
        route = run_path(str(TRANSPORT))
        require(route["proxy_url"]().startswith("socks5h://"))
        for attempt in range(2):
            try:
                conn = route["TelegramHTTPSConnection"](API, timeout=6)
                try:
                    conn.request("HEAD", "/", headers={"Connection": "close"})
                    status = conn.getresponse().status
                    if type(status) is not int or not 100 <= status <= 599:
                        break
                    if status in (200, 301, 302, 303, 307, 308):
                        stage, result = "ok", str(status)
                        break
                    stage, result = "http", str(status)
                    if status not in (502, 503, 504):
                        break
                finally:
                    conn.close()
            except ssl.SSLError:
                stage, result = "tls", "failed"
                break
            except (OSError, http.client.HTTPException):
                stage, result = "proxy", "unavailable"
            if not attempt:
                time.sleep(0.25)
    except (OSError, ValueError):
        pass
    print(f"host={API} route=xray elapsed_ms={int((time.monotonic()-start)*1000)} "
          f"stage={stage} result={result}")
    return 0 if stage == "ok" else 2


def require(ok):
    if not ok:
        raise ValueError("unsafe or incomplete configuration")


def trusted(path):
    for p in [path, *path.parents]:
        info = p.lstat()
        require(not p.is_symlink() and info.st_uid == 0 and not info.st_mode & 0o022)


def read_music(uid):
    folder = SHM / ("radio-zrd-" + str(uid))
    directory = os.open(folder, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory)
        require(info.st_uid == uid and stat.S_IMODE(info.st_mode) == 0o700)
        fd = os.open("test.mp3", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_uid == uid and info.st_nlink == 1
                    and stat.S_IMODE(info.st_mode) == 0o600 and 0 < info.st_size <= 20_000_000)
            data = source.read(20_000_001)
            require(len(data) == info.st_size)
            return data
    finally:
        os.close(directory)


def image_command(tag):
    require(re.fullmatch("check-[a-f0-9]{12}", tag))
    return ["/usr/bin/docker", "run", "--rm", "-i", "--pull", "never",
            "--read-only", "--tmpfs", "/tmp:noexec,nosuid,nodev,size=64m", "--shm-size=96m",
            "--memory=768m", "--pids-limit=160", "--cap-drop=ALL", "--log-driver=none",
            "--security-opt=no-new-privileges", "--network=none",
            "--env=TELEGRAM_PROXY_URL=unix:///run/zrd-telegram/api.sock",
            "--mount=type=volume,src=zrd-telegram-socket,dst=/run/zrd-telegram,readonly",
            "zrd-staging:"+tag]


def image_ready(tag):
    """Exercise the actual HTTPX client under network=none. Only the Unix relay is mounted."""
    try:
        result = subprocess.run([*image_command(tag), "python", "-m", "services.bot.route_check"],
                                cwd=BASE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=25, env=DOCKER_ENV, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if not result.returncode and re.fullmatch(
            rb"route=relay TLS=verified HTTP=(200|301|302|303|307|308) elapsed_ms=[0-9]{1,6}\n",
            result.stdout):
        print("docker", result.stdout.decode("ascii").strip(), flush=True)
        return True
    print("docker=blocked. Проверьте шлюз Telegram. Секреты в контейнер не переданы.")
    return False


def prepare_route(tag):
    if not prepare_image(tag):
        print("build=failed")
        return 2
    env = dict(DOCKER_ENV, ZRD_RELEASE=tag,
               TELEGRAM_PROXY_URL=os.environ.get("TELEGRAM_PROXY_URL", "socks5h://127.0.0.1:10808"))
    result = subprocess.run(
        ["/usr/bin/docker", "compose", "--env-file", "/dev/null", "-f", str(RELAY),
         "up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "65", "relay"],
        cwd=BASE, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, timeout=100)
    if result.returncode:
        print("relay=failed")
        return 2
    return 0 if image_ready(tag) else 2


def prepare_image(tag):
    """Build from the checked archive only. No env files or host ports."""
    image_command(tag)
    try:
        print("Сборка локального образа staging. Секреты и аудио в сборку не передаются.", flush=True)
        result = subprocess.run(
            ["/usr/bin/docker", "build", "--quiet", "--target", "staging", "-f", "infra/Dockerfile",
             "-t", "zrd-staging:"+tag, "."], cwd=BASE, env=DOCKER_ENV, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1200)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def installed_initial(initial):
    return (initial is True and re.fullmatch(TAG, BASE.parent.name) is not None
            and BASE == Path("/opt/radio-zrd") / BASE.parent.name / "app")


def single_community():
    policy = BASE / "infra/closed-policy.py"
    trusted(policy)
    return run_path(str(policy))["active"]() is True


def upload(*, initial=False):
    tag = BASE.parent.name
    pending = BASE.parent / "mp3-pending"
    verified = BASE.parent / "mp3-verified"
    if initial:
        if verified.exists():
            print("mp3=already_verified. Повторной отправки нет.")
            return 0
        if pending.exists():
            print("mp3=uncertain. До сверки канала администратором повторы заблокированы.")
            return 2
        try:
            data = read_music(pwd.getpwnam("zrd-deploy").pw_uid)
            require(len(data) == 20_000_000 and hashlib.sha256(data).hexdigest() == CC0_SHA256)
        except (OSError, ValueError, KeyError):
            print("mp3=not_staged. Срок временной копии истёк либо хеш не совпал. Отправки не было.")
            return 2
    if not image_ready(tag):
        print("Проверьте локальный образ Docker и доступ к API из контейнера. Файл не отправлялся.")
        return 2
    if not initial:
        try:
            data = read_music(int(os.environ["SUDO_UID"]))
        except (OSError, ValueError, KeyError):
            print("Проверьте test.mp3 в /dev/shm, владельца, размер и права 0700/0600. Файл не отправлялся.")
            return 2
    helper = run_path(str(CONNECT))
    root = helper["ROOT"]
    chats = helper["read_env"](root, "telegram")
    token = helper["read_env"](root, "api")["TELEGRAM_BOT_TOKEN"]
    target = int(chats["TELEGRAM_STORAGE_CHAT_ID"])
    digest = hashlib.sha256(data).hexdigest()
    print("Файл для проверки", len(data), "байт. SHA-256", digest)
    print("Только с правом передачи, в закрытый технический канал без аудитории.")
    print("Бот отправит один документ и после двух чтений удалит своё тестовое сообщение.")
    if not installed_initial(initial):
        value = getpass.getpass("Подтвердите канал ссылкой на его сообщение или числовым ID > ")
        require(helper["target"](value.strip())[0] == target)
    require(getpass.getpass("При согласии на эти действия введите TEST > ") == "TEST")
    if initial:
        # The temporary upload might have expired while the operator was answering.
        del data
        data = read_music(pwd.getpwnam("zrd-deploy").pw_uid)
        require(len(data) == 20_000_000 and hashlib.sha256(data).hexdigest() == CC0_SHA256)
        pending.touch(mode=0o600, exist_ok=False)
    settings = dict(chats, TELEGRAM_BOT_TOKEN=token, TELEGRAM_TEST_CHANNEL_ID=str(target))
    # Do not inherit arbitrary Docker contexts, tracing or proxy settings.
    command = [*image_command(tag),
               "python", "-m", "services.bot.roundtrip", "--licensed-file", "-",
               "--settings-stdin", "--send-to-test-channel", "--confirm-no-audience",
               "--delete-test-message"]
    result = subprocess.run(command, cwd=BASE, env={"PATH": "/usr/bin:/bin", "HOME": "/root"},
                            input=json.dumps(settings).encode()+b"\n"+data,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=400)
    if result.returncode:
        print("Тест не подтверждён. Сверьте канал до повтора. Доставка могла состояться.")
        return 2
    report = json.loads(result.stdout)
    require(report.get("mode") == "test_channel" and report.get("test_message_deleted") is True)
    for key in ("source_sha256", "first_fetch_sha256", "second_fetch_sha256"):
        require(report.get(key) == digest)
    if initial:
        pending.rename(verified)
        if SHM == Path("/dev/shm"):
            cleaned = cleanup_audio(pwd.getpwnam("zrd-deploy").pw_uid)
            print("audio_cleanup=removed" if cleaned else "audio_cleanup=ttl_guard")
    print("mp3=verified downloads=2 sha256=" + digest)
    for key in ("put_and_verify_ms", "fetch_ms"):
        if type(report.get(key)) is int and 0 <= report[key] <= 240000:
            print(f"{key}={report[key]}")
    print("Загрузка и оба чтения подтверждены. Хеши совпали. Тестовое сообщение удалено.")
    return 0


def check_member(helper, label, owner, *, first_only=False):
    """Read-only diagnostic for one approved tester. Never grants a session."""
    directory = helper["ROOT"]
    api = helper["Telegram"](helper["read_env"](directory, "api")["TELEGRAM_BOT_TOKEN"])
    confirmed = True
    chats = helper["membership_chats"]()
    for number, chat in enumerate(chats[:1] if first_only is True else chats, 1):
        status = "unknown"
        try:
            member = api.call("getChatMember", {"chat_id": chat, "user_id": owner})
            person = member.get("user")
            if (isinstance(person, dict) and type(person.get("id")) is int
                    and person["id"] == owner and person.get("is_bot") is False):
                role = member.get("status")
                if role in ("member", "administrator", "creator"):
                    status = "member"
                elif role == "restricted" and type(member.get("is_member")) is bool:
                    status = "member" if member["is_member"] else "missing"
                elif role in ("left", "kicked", "pending", "join_request"):
                    status = "missing"
        except (helper["Stop"], OSError, http.client.HTTPException):
            pass
        print(f"{label}_membership_{number}={status}")
        confirmed = confirmed and status == "member"
    return confirmed


def check_owner(helper, *, first_only=False):
    pair = helper["closed_binding"]()
    opts = {"first_only": True} if first_only is True else {}
    results = [check_member(helper, label, int(pair[label]), **opts) for label in ("owner", "admin")]
    return all(results)


def configure(*, initial=False, verified_links=None):
    helper = run_path(str(CONNECT))
    webhook = []
    installed = installed_initial(initial)
    first_only = installed and single_community()
    options = {"first_only": True} if first_only else {}
    if first_only:
        print("В закрытой сборке для двух участников обязательна только первая подписка.")
    try:
        status = helper["connect"](helper["ROOT"], on_webhook=webhook.append, **options)
    except helper["Stop"] as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if status:
        return status
    if initial:
        require(webhook in ([True], [False]))
        if first_only:
            print("invites=not_saved. Приглашения не сохраняются.")
        else:
            links = helper["verify_invites"](
                helper["ROOT"], on_verified=verified_links.append if verified_links is not None else None
            )
            if links == 3:
                print("invites=mismatch. Дальнейшие проверки прекращены. Сообщите владельцу.")
                return 3
            require(links in (0, 2))
            print("invites=verified" if not links else "invites=unconfirmed")
        owner_ready = check_owner(helper, **options)
        if not owner_ready:
            if first_only:
                print("membership=blocked. Нужна первая подписка обоих участников.")
            else:
                print("membership=blocked. Для закрытого теста необходимы обе подписки обоих участников.")
            return 2
        print("topics=ids_only. Входящие события и публикации группы не проверены.")
        if webhook[0]:
            print("webhook=active. Меню polling отключено. Проверьте с оператором, "
                  "что технический канал не запускает сторонние публикации.")
        else:
            print("webhook=absent. Автоматического запуска polling нет.")
        print("Telegram не перечисляет других потребителей getUpdates. Polling не запускается.")
        print("Подтверждайте MP3 только для закрытого канала без аудитории и внешней рассылки.")
        if (BASE.parent / "mp3-verified").exists():
            print("mp3=already_verified")
            return 0
        if not installed and input("Проверить один тестовый MP3? MP3 или Enter для пропуска > ") != "MP3":
            print("mp3=skipped")
            return 2
        return upload(initial=True)
    if webhook != [False]:
        print("active_probes=blocked. Получение событий проверяет оператор текущего webhook. "
              "Меню отправки и polling отключено.")
        return 2
    topics = helper["read_topics"](helper["ROOT"])
    return menu([str(row["message_thread_id"]) for row in topics["topics"]])


def menu(topics):
    print("Если есть другой получатель обновлений или это неизвестно, завершите работу клавишей Enter.")
    print("Пробы разрешены только в согласованных закрытых тестовых местах. Рабочая группа исключена.")
    while True:
        print("0. Закончить   1. Проверить MP3   2. Получить channel_post")
        print("3. Получить сообщение темы   4. Доставить в закрытую тестовую тему")
        choice = input("Выбор [0] > ").strip()
        if choice in ("", "0"):
            return 0
        if choice == "1":
            if upload():
                return 2
        elif choice in ("2", "3", "4"):
            args = [PYTHON, "-I", "-B", str(TOPICS),
                    "send-test" if choice == "4" else "observe", "--exclusive-polling"]
            if choice != "2":
                print("Зарегистрированные ID тем", ", ".join(topics))
                topic = input("ID отдельно разрешённой тестовой темы > ").strip()
                if topic not in topics:
                    print("Нужен ID из списка. Проба не запущена.")
                    continue
                args.extend(["--test-thread", topic])
            if subprocess.call(args, cwd=BASE):
                return 2
        else:
            print("Выберите один из перечисленных пунктов.")


def revoke_finished(tag):
    """Remove only the exact root-owned grant for this completed release."""
    try:
        require(re.fullmatch(TAG, tag) and BASE == Path("/opt/radio-zrd") / tag / "app"
                and (BASE.parent / "finished").is_file())
        path = Path("/etc/sudoers.d") / ("zrd-owner-" + tag[6:])
        trusted(path)
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o440
                and info.st_gid == 0 and info.st_nlink == 1 and info.st_size < 512)
        fixed = " NOPASSWD: NOSETENV: NOLOG_INPUT: NOLOG_OUTPUT: /usr/bin/python3 -I -B "
        command = str(BASE / "infra/telegram-setup.py") + " --initial\n"
        require(re.fullmatch(r"zrd-deploy ALL=\(root\) NOTAFTER=[0-9]{14}Z" +
                             re.escape(fixed + command), path.read_text(encoding="ascii")))
        require(os.path.samestat(info, path.lstat()))
        path.unlink()
        print("wizard_grant=revoked")
    except (OSError, ValueError):
        print("wizard_grant=check_expiry. Мастер завершён, повторный запуск защищён.")


def closed_steps(tag):
    root = BASE.parent
    helper = run_path(str(CONNECT))
    if not (root / "app-ready").exists():
        confirmed = []
        status = configure(initial=True, verified_links=confirmed)
        if status:
            return status
        print("CLOSED разрешает запуск двух учётных записей и подключение маршрутов "
              "/closed/, /assets/, /api/v1/ и /radio/first к сайту после проверки API.")
        result = run_path(str(LAUNCH))["launch"](helper, tag, confirmed[0] if confirmed else None)
        if result:
            return result
        (root / "app-ready").touch(mode=0o600, exist_ok=False)
    if not (root / "site-ready").exists():
        if run_path(str(SITE))["activate"]():
            return 2
        (root / "site-ready").touch(mode=0o600, exist_ok=False)
    if run_path(str(MENU))["configure"](helper):
        return 2
    (root / "finished").touch(mode=0o600, exist_ok=False)
    revoke_finished(tag)
    print("closed_setup=complete. Обоим участникам нужно открыть личное меню бота и войти.")
    return 0


def cleanup_audio(uid):
    # Drop privileges before touching the only temporary test file. Its guard removes the
    # empty directory, or the exact original inode on expiry if the cleanup was interrupted.
    try:
        if uid != pwd.getpwnam("zrd-deploy").pw_uid or uid <= 0:
            return False
        result = subprocess.run(
            ["/usr/sbin/runuser", "-u", "zrd-deploy", "--", "/usr/bin/unlink",
             str(SHM / f"radio-zrd-{uid}" / "test.mp3")], env=DOCKER_ENV, cwd="/",
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=10)
        return result.returncode == 0
    except (OSError, KeyError, subprocess.SubprocessError):
        return False


def main():
    try:
        if sys.argv[1:] == ["--preflight"] and sys.flags.isolated:
            return preflight()
        require(sys.flags.isolated and sys.argv[1:] in ([], ["--prepare"], ["--initial"])
                and os.geteuid() == 0 and all(os.isatty(i) for i in (0, 1, 2)))
        for path in (Path(__file__).resolve(), CONNECT, TOPICS, TRANSPORT, RELAY, LAUNCH, MENU, SITE,
                     BASE / "infra/secrets.py", BASE / "infra/staging.yaml"):
            trusted(path)
        os.umask(0o077)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        warnings.simplefilter("error", getpass.GetPassWarning)
        if sys.argv[1:]:
            tag = BASE.parent.name
            require(re.fullmatch(TAG, tag) and BASE == Path("/opt/radio-zrd") / tag / "app")
            os.chdir(BASE)
            os.environ.clear()
            os.environ.update(DOCKER_ENV)
            # One operator at a time, including over multiple SSH connections.
            lock = os.open(BASE, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if (BASE.parent / "finished").exists():
                print("Мастер уже завершён. Повторная отправка отключена.")
                return 0
        if preflight():
            return 2
        if sys.argv[1:] == ["--prepare"]:
            run_path(str(CONNECT))["closed_binding"]()
            if not run_path(str(SITE))["inventory"]():
                print("site=changed. Виртуальный хост требует повторной инвентаризации.")
                return 2
            return prepare_route(tag)
        if sys.argv[1:] == ["--initial"]:
            if not image_ready(tag):
                return 2
            return closed_steps(tag)
        return configure()
    except (Exception, KeyboardInterrupt):
        print("Операция не подтверждена. Проверьте доступ, права и возможную доставку до повтора.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
