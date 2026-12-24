"""Read-only checks for develop -> main. Pin this clone with git config --local zrd.repository OWNER/REPO."""

import argparse
import json
import re
import subprocess
import sys

WORKFLOW = ".github/workflows/test.yml"
NAME = "zrd-local"


class Blocked(Exception):
    """Safe operator messages only. Never print subprocess output or API payloads."""


def require(condition, message):
    if not condition:
        raise Blocked(message)


def command(*argv):
    try:
        process = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        raise Blocked("Проверьте доступность git и gh, авторизацию и сеть.") from None
    if process.returncode:
        raise Blocked("Команда чтения не выполнена. Проверьте репозиторий и доступ gh.") from None
    return process.stdout.decode("utf-8", errors="replace").strip()


def git(*args):
    return command("git", "--no-optional-locks", "--no-replace-objects", *args)


def repository():
    hint = "Задайте точное имя командного репозитория командой git config --local zrd.repository OWNER/REPO"
    try:
        repo = git("config", "--local", "--no-includes", "--get-all", "zrd.repository")
    except Blocked:
        raise Blocked(hint) from None
    pattern = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}"
    require(re.fullmatch(pattern, repo) and repo.split("/")[1] not in (".", "..")
            and not repo.lower().endswith(".git"), hint)
    return repo


def github(repo, path=""):
    # gh handles the credential. Do not read it, pass it on the command line or log stderr.
    try:
        data = json.loads(command("gh", "api", "--hostname", "github.com", "--method", "GET",
                                  f"repos/{repo}" + (f"/{path}" if path else "")))
    except (ValueError, RecursionError):
        raise Blocked("Некорректный ответ GitHub.") from None
    require(isinstance(data, dict), "Неизвестный формат ответа GitHub.")
    return data


def local(repo, develop, main):
    pattern = r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
    for flags in ((), ("--push",)):
        remote = git("remote", "get-url", *flags, "--all", "origin")
        require(re.fullmatch(pattern + re.escape(repo) + r"(?:\.git)?", remote, re.I),
                "Адрес origin не соответствует локальной настройке zrd.repository.")
    require(git("rev-parse", "--is-shallow-repository") == "false", "Нужна полная история Git.")
    require(git("symbolic-ref", "--quiet", "--short", "HEAD") == "develop",
            "Выберите локальную ветку develop.")
    require(not git("status", "--porcelain=v1", "--untracked-files=all", "--ignore-submodules=none"),
            "Рабочая копия или индекс содержат изменения.")
    for ref, expected in (("HEAD", develop), ("refs/remotes/origin/develop", develop),
                          ("refs/remotes/origin/main", main)):
        require(git("rev-parse", "--verify", ref + "^{commit}") == expected,
                f"{ref} не совпадает с проверяемой ревизией.")
    require(git("merge-base", main, develop) == main, "История develop не включает выбранный main.")
    git("cat-file", "-e", f"{develop}:{WORKFLOW}")


def branches(repo, develop, main):
    info = github(repo)
    require(info.get("full_name") == repo and info.get("private") is True,
            "GitHub не подтвердил точное имя и приватность репозитория команды.")
    for name, sha in (("main", main), ("develop", develop)):
        data = github(repo, f"branches/{name}")
        commit = data.get("commit")
        require(data.get("name") == name and isinstance(commit, dict) and commit.get("sha") == sha,
                f"Ветка {name} на GitHub отличается от ожидаемого SHA.")


def positive(number):
    return type(number) is int and number > 0


def ci(repo, develop):
    workflow = github(repo, "actions/workflows/test.yml")
    identifier = workflow.get("id")
    require(positive(identifier) and workflow.get("path") == WORKFLOW
            and workflow.get("name") == NAME and workflow.get("state") == "active",
            "Не подтверждён действующий процесс zrd-local.")
    # No status filter: a newer failed or running job must block an older successful result.
    data = github(repo, f"actions/workflows/{identifier}/runs"
                  f"?branch=develop&event=push&head_sha={develop}&per_page=100")
    runs = data.get("workflow_runs")
    require(isinstance(runs, list) and positive(data.get("total_count"))
            and 0 < len(runs) == data["total_count"] <= 100,
            "Нет подтверждённой полной истории проверок данного SHA.")
    for run in runs:
        require(isinstance(run, dict) and positive(run.get("id"))
                and positive(run.get("run_number")) and positive(run.get("run_attempt"))
                and run.get("workflow_id") == identifier and run.get("name") == NAME
                and run.get("path") == WORKFLOW and run.get("event") == "push"
                and run.get("head_branch") == "develop" and run.get("head_sha") == develop,
                "Запуск CI не соответствует проверяемому кандидату.")
        for key in ("repository", "head_repository"):
            source = run.get(key)
            require(isinstance(source, dict) and source.get("full_name") == repo,
                    "Не подтверждён источник запуска CI.")
    latest = max(runs, key=lambda run: (run["run_number"], run["run_attempt"]))
    require(latest.get("status") == "completed" and latest.get("conclusion") == "success",
            "Последний запуск CI не завершился успешно.")
    return latest["id"]


def check(develop, main):
    require(all(re.fullmatch("[0-9a-f]{40}", sha) for sha in (develop, main)),
            "Укажите оба полных SHA из 40 строчных шестнадцатеричных символов.")
    require(develop != main, "Ветки уже совпадают.")
    repo = repository()
    local(repo, develop, main)
    branches(repo, develop, main)
    run = ci(repo, develop)
    branches(repo, develop, main)
    local(repo, develop, main)
    require(repository() == repo, "Настройка zrd.repository изменилась во время проверки.")
    return repo, run


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--develop", required=True)
    parser.add_argument("--main", required=True)
    args = parser.parse_args(argv)
    try:
        repo, run = check(args.develop, args.main)
    except Blocked as error:
        print(f"Проверка не пройдена. {error}", file=sys.stderr)
        return 1
    print(f"Проверены main {args.main} и develop {args.develop}.")
    print(f"Успешный CI https://github.com/{repo}/actions/runs/{run}")
    print("Слияние выполняется отдельно после ручного согласования.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
