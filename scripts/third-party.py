"""Produce a deterministic, offline inventory inside the project's lab image."""

import argparse
import json
from importlib.metadata import distributions
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
UNKNOWN = "неизвестно"

# Observed locally in the corresponding images. Never reuse a license for an unverified digest.
IMAGES = {
    "593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c":
        ("3.12.12", "PSF-2.0", "Python LICENSE.txt в zrd-p0"),
    "557e52a0fcb928ee113df7e1fb5d4f60c1341dbda53f55e3d815ca10807efdce":
        ("22.15.0", "MIT", "/usr/local/LICENSE"),
    "a2420e9555e2224583fe84d0bb3f0b967e69354ae3a0be55a9c14e251388c4eb":
        ("16.11", "PostgreSQL", "postgresql-16/copyright"),
    "f0727776f9401cbf050049551a438f4a5343b007220b14c9432af54a0bb9a849":
        ("1.30.9-r1", "2-clause BSD-like license", "Alpine APK"),
    "fc9153b567ea95fa120e92bba2ef74aef978d1b7a384ef30076b346daa858a05":
        ("2.4.7-r2", "GPL-2.0-only", "Alpine APK"),
}


def images():
    references = set()
    for path in ("infra/Dockerfile", "compose.yaml", "infra/staging.yaml",
                 "infra/liquidsoap/compose.yaml"):
        data = (ROOT / path).read_text(encoding="utf-8")
        for ref in re.findall(r"(?m)^\s*(?:FROM|image:)\s+(\S+)", data):
            if ":" in ref and not ref.startswith("zrd-"):
                references.add(ref)
    for ref in sorted(references):
        name, _, digest = ref.partition("@sha256:")
        version, license_id, source = IMAGES.get(digest, (UNKNOWN,) * 3)
        print(f"| `{name}` | {version} | {license_id} | {source} | `{digest or UNKNOWN}` |")


def debian():
    for package in ("ffmpeg", "icecast2", "libchromaprint-tools"):
        result = subprocess.run(["dpkg-query", "-W", "-f=${Version}", package],
                                capture_output=True, text=True)
        version = result.stdout if not result.returncode else UNKNOWN
        path = Path("/usr/share/doc") / package / "copyright"
        license_id = UNKNOWN
        if package == "ffmpeg":
            if version == "7:5.1.9-0+deb12u1":  # Checked with ffmpeg -L for this build.
                license_id = "GPL-2.0-or-later"
        elif path.is_file():
            match = re.search(r"(?ms)^Files: \*\n.*?^License: ([^\n]+)", path.read_text())
            if match:
                license_id = match[1]
        print(f"| `{package}` | {version} | {license_id} |")


def python_packages():
    pinned = (ROOT / "infra/requirements.lock.txt").read_text().splitlines()
    expected = {line.strip().lower() for line in pinned if line.strip()}
    installed = {}
    for dist in distributions():
        meta = dist.metadata
        license_id = meta.get("License-Expression") or meta.get("License")
        if not license_id and "License :: OSI Approved :: MIT License" in (
            meta.get_all("Classifier") or []
        ):
            license_id = "MIT"
        installed[f"{dist.name}=={dist.version}".lower()] = (
            dist.name, dist.version, license_id or UNKNOWN
        )
    if expected - installed.keys():
        raise SystemExit("Python image does not match infra/requirements.lock.txt")
    for key, (name, version, license_id) in sorted(installed.items()):
        source = "lock" if key in expected else "образ"
        print(f"| `{name}` | {version} | {license_id} | {source} |")


def javascript():
    packages = json.loads((ROOT / "apps/web/package-lock.json").read_text())["packages"]
    for path, data in sorted(packages.items()):
        if not path:
            continue
        name = data.get("name") or path.rsplit("node_modules/", 1)[-1]
        scope = "dev" if data.get("dev") else "приложение"
        if data.get("optional"):
            scope += ", optional"
        print(f"| `{name}` | {data.get('version') or UNKNOWN} | "
              f"{data.get('license') or UNKNOWN} | {scope} |")


def inventory():
    print("""# Сторонние компоненты RADIO ZRD

Обновление из локального образа без скачиваний. Выполнить из корня в PowerShell.
Для проверки добавить `--check` в конце команды.

```powershell
docker run --pull never --rm --network none --read-only --cap-drop ALL -v "${PWD}:/src:ro" zrd-p0:local python /src/scripts/third-party.py
```

## Базовые и сервисные образы

Единая лицензия каждого образа неизвестна. В таблице указана лицензия основной программы.
Системные библиотеки и встроенные компоненты могут иметь собственные условия.
Теги и SHA-256 взяты из Dockerfile и Compose, сведения о программах сверены локально по версии образа.

| Образ | Версия | Лицензия | Источник | SHA-256 |
|---|---|---|---|---|""")
    images()
    print("""
## Мультимедиа в zrd-p0

Версии из dpkg. Для FFmpeg проверен вывод `ffmpeg -L`, для остальных указан раздел
`Files: *` в `/usr/share/doc/<пакет>/copyright`. Отдельные файлы имеют другие лицензии.

| Пакет | Версия Debian | Лицензия |
|---|---|---|""")
    debian()
    print("""
## Python

Установленные дистрибутивы из `importlib.metadata`. Версии сверены с `infra/requirements.lock.txt`.
Лицензии взяты из полей License-Expression и License, для Ruff из классификатора MIT.

| Пакет | Версия | Лицензия | Источник |
|---|---|---|---|""")
    python_packages()
    print("""
## JavaScript

Все сторонние записи `apps/web/package-lock.json`, включая сборку, тесты и платформенные варианты.
Состав поставляемого браузеру файла может быть меньше.

| Пакет | Версия | Лицензия | Назначение |
|---|---|---|---|""")
    javascript()


if __name__ == "__main__":
    from contextlib import redirect_stdout
    from io import StringIO

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    if parser.parse_args().check:
        with redirect_stdout(StringIO()) as output:
            inventory()
        if (ROOT / "docs/THIRD_PARTY.md").read_text(encoding="utf-8") != output.getvalue():
            raise SystemExit("docs/THIRD_PARTY.md is out of date")
        print("docs/THIRD_PARTY.md OK")
    else:
        inventory()
