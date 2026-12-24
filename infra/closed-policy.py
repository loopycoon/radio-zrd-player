"""Root-only, one-time handoff of the existing uncompleted wizard. No token handling."""

import fcntl
import os
from pathlib import Path
import re
from runpy import run_path
import stat
import subprocess
import sys

BASE = Path(__file__).absolute().parents[1]
RELEASE = BASE.parent
DECISION = "owner-scope"
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root"}


def require(condition):
    if not condition:
        raise ValueError("closed handoff refused")


def environment():
    if not os.path.lexists(RELEASE / DECISION):
        return ""
    require(os.geteuid() == 0 and sys.flags.isolated and sys.flags.dont_write_bytecode
            and re.fullmatch(r"/opt/radio-zrd/check-[0-9a-f]{12}/app", str(BASE)))
    helper = run_path(str(BASE / "infra/connect-telegram.py"))
    group = helper["read_env"](helper["ROOT"], "telegram")["TELEGRAM_GROUP_CHAT_ID"]
    require(helper["read_file"](RELEASE, DECISION) == group)
    require(int(group) == helper["membership_chats"]()[0])
    return f"CLOSED_MAIN_GROUP_ID={group}\n"


def active():
    return bool(environment())


def prior_rule(prior, path):
    meta = path.lstat()
    require(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1 and meta.st_uid == meta.st_gid == 0
            and stat.S_IMODE(meta.st_mode) == 0o440 and meta.st_size < 512)
    suffix = (" NOPASSWD: NOSETENV: NOLOG_INPUT: NOLOG_OUTPUT: /usr/bin/python3 -I -B "
              + str(prior / "app/infra/telegram-setup.py") + " --initial\n")
    require(re.fullmatch(r"zrd-deploy ALL=\(root\) NOTAFTER=[0-9]{14}Z" + re.escape(suffix),
                         path.read_text("ascii")))
    return meta


def swap(prior):
    """Only retire the previous exact initial rule. Never leave both wizards authorized."""
    directory = Path("/etc/sudoers.d")
    old = directory / ("zrd-owner-" + prior.name[6:])
    parked = directory / ("." + old.name + ".superseded")
    new = directory / ("zrd-owner-" + RELEASE.name[6:])
    require(not os.path.lexists(new) and not os.path.lexists(parked))
    info = prior_rule(prior, old)
    require(os.path.samestat(info, old.lstat()))
    os.link(old, parked, follow_symlinks=False)
    old.unlink()
    try:
        subprocess.run(["/usr/bin/python3", "-I", "-B", str(BASE / "infra/grant-wizard.py")],
                       stdin=subprocess.DEVNULL, env=ENV, check=True, timeout=150)
    except BaseException:
        if not os.path.lexists(new) and not os.path.lexists(old) and os.path.samestat(info, parked.lstat()):
            os.link(parked, old, follow_symlinks=False)
            parked.unlink()
        raise


def check_state(helper, prior):
    root = helper["ROOT"]
    helper["protected"](root)
    for name in ("api.env", "owner.env", "telegram.env", "topics.json"):
        # Check only metadata. No secret is read by this installation command.
        info = (root / name).lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1
                and stat.S_IMODE(info.st_mode) == 0o600 and 0 < info.st_size <= 262144)
    require(not any(os.path.lexists(root / name) for name in
                    ("closed.env", "postgres.env", "runtime.env", "migration.env")))
    require(not any(os.path.lexists(prior / name) for name in
                    ("mp3-pending", "finished", "app-ready", "site-ready")))
    require(helper["read_file"](BASE / "infra", "closed-binding.json") ==
            helper["read_file"](prior / "app/infra", "closed-binding.json"))
    require(helper["membership_chats"]() == [-1000000008102, -1000000008104])


def services(live):
    run, docker = live["run"], live["DOCKER"]
    for service in ("docker", "nginx"):
        for state in ("is-active", "is-enabled"):
            run("/usr/bin/systemctl", state, "--quiet", service)
    fields = "{{.State.Running}} {{.HostConfig.NetworkMode}} {{.HostConfig.RestartPolicy.Name}}"
    require(run(docker, "inspect", "--type=container", "--format", fields,
                "radio-zrd-xray", output=subprocess.PIPE) == b"true host unless-stopped")
    run(docker, "volume", "inspect", "--format", "{{.Name}}", "zrd-telegram-socket")
    print("xray=running socket=present docker=enabled nginx=enabled", flush=True)


def main():
    require(sys.argv[1:] == ["--resume", "--main-group-only"] and all(os.isatty(fd) for fd in (0, 1, 2)))
    live = run_path(str(BASE / "infra/live-activate.py"))
    site = live["runtime"]()
    prior = live["PRIOR"]
    helper = run_path(str(BASE / "infra/connect-telegram.py"))
    step = "previous_session"
    try:
        lock = os.open(prior / "app", os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        step = "saved_bindings"
        check_state(helper, prior)
        prior_rule(prior, Path("/etc/sudoers.d") / ("zrd-owner-" + prior.name[6:]))
        require(not os.path.lexists(RELEASE / DECISION))
        step = "inventory"
        require(site["inventory"]())
        require(site["_curl"]("/radio/first") == b"404")
        services(live)
        print("Сохранённые привязки найдены. Повторный ввод токена не нужен.")
        group = helper["read_env"](helper["ROOT"], "telegram")["TELEGRAM_GROUP_CHAT_ID"]
        topics = helper["read_topics"](helper["ROOT"])
        require(int(group) == topics["community_group_id"] == helper["membership_chats"]()[0])
        require(any(row["message_thread_id"] == 1 for row in topics["topics"]))
        print("Закрытая сборка для двух участников. Обязательна только основная группа.")
        step = "images"
        live["prepare"]()
        step = "scope"
        helper["save"](RELEASE, DECISION, group)
        require(active())
        if os.path.lexists(prior / "mp3-verified"):
            require(helper["read_file"](prior, "mp3-verified") == "")
            helper["save"](RELEASE, "mp3-verified", "")
        step = "grant"
        swap(prior)
        print("resume=ready. Продолжайте в личном PowerShell.")
        return 0
    except (Exception, KeyboardInterrupt):
        print(f"resume=blocked stage={step}. Данные не удалялись.")
        return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (Exception, KeyboardInterrupt):
        raise SystemExit("resume=blocked stage=terminal_or_archive") from None
