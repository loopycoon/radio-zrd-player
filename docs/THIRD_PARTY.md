# Сторонние компоненты RADIO ZRD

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
|---|---|---|---|---|
| `nginx:stable-alpine` | 1.30.9-r1 | 2-clause BSD-like license | Alpine APK | `f0727776f9401cbf050049551a438f4a5343b007220b14c9432af54a0bb9a849` |
| `node:22.15.0-bookworm-slim` | 22.15.0 | MIT | /usr/local/LICENSE | `557e52a0fcb928ee113df7e1fb5d4f60c1341dbda53f55e3d815ca10807efdce` |
| `postgres:16.11-bookworm` | 16.11 | PostgreSQL | postgresql-16/copyright | `a2420e9555e2224583fe84d0bb3f0b967e69354ae3a0be55a9c14e251388c4eb` |
| `python:3.12.12-slim-bookworm` | 3.12.12 | PSF-2.0 | Python LICENSE.txt в zrd-p0 | `593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c` |
| `savonet/liquidsoap-alpine:v2.4.7` | 2.4.7-r2 | GPL-2.0-only | Alpine APK | `fc9153b567ea95fa120e92bba2ef74aef978d1b7a384ef30076b346daa858a05` |

## Мультимедиа в zrd-p0

Версии из dpkg. Для FFmpeg проверен вывод `ffmpeg -L`, для остальных указан раздел
`Files: *` в `/usr/share/doc/<пакет>/copyright`. Отдельные файлы имеют другие лицензии.

| Пакет | Версия Debian | Лицензия |
|---|---|---|
| `ffmpeg` | 7:5.1.9-0+deb12u1 | GPL-2.0-or-later |
| `icecast2` | 2.4.4-4+b1 | GPL-2 |
| `libchromaprint-tools` | 1.5.1-2+b1 | Expat |

## Python

Установленные дистрибутивы из `importlib.metadata`. Версии сверены с `infra/requirements.lock.txt`.
Лицензии взяты из полей License-Expression и License, для Ruff из классификатора MIT.

| Пакет | Версия | Лицензия | Источник |
|---|---|---|---|
| `alembic` | 1.17.2 | MIT | lock |
| `annotated-doc` | 0.0.7 | MIT | lock |
| `annotated-types` | 0.8.0 | MIT | lock |
| `anyio` | 4.16.0 | MIT | lock |
| `certifi` | 2026.11.20 | MPL-2.0 | lock |
| `click` | 8.5.1 | BSD-3-Clause | lock |
| `fastapi` | 0.168.0 | MIT | lock |
| `greenlet` | 3.5.6 | MIT AND PSF-2.0 | lock |
| `h11` | 0.16.0 | MIT | lock |
| `httpcore` | 1.0.9 | BSD-3-Clause | lock |
| `httpx` | 0.28.1 | BSD-3-Clause | lock |
| `idna` | 3.22 | BSD-3-Clause | lock |
| `iniconfig` | 2.3.1 | MIT | lock |
| `Mako` | 1.4.3 | MIT | lock |
| `MarkupSafe` | 3.0.4 | BSD-3-Clause | lock |
| `opentelemetry-api` | 1.46.1 | Apache-2.0 | lock |
| `packaging` | 26.4 | Apache-2.0 OR BSD-2-Clause | lock |
| `pip` | 25.0.1 | MIT | образ |
| `pluggy` | 1.7.0 | MIT | lock |
| `psycopg-binary` | 3.3.2 | LGPL-3.0-only | lock |
| `psycopg` | 3.3.2 | LGPL-3.0-only | lock |
| `pydantic` | 2.12.5 | MIT | lock |
| `pydantic_core` | 2.41.5 | MIT | lock |
| `Pygments` | 2.21.0 | BSD-2-Clause | lock |
| `pytest` | 9.2.0 | MIT | lock |
| `ruff` | 0.14.10 | MIT | lock |
| `SQLAlchemy` | 2.0.45 | MIT | lock |
| `starlette` | 1.10.0 | BSD-3-Clause | lock |
| `typing-inspection` | 0.4.5 | MIT | lock |
| `typing_extensions` | 4.16.0 | PSF-2.0 | lock |
| `uvicorn` | 0.40.0 | BSD-3-Clause | lock |

## JavaScript

Все сторонние записи `apps/web/package-lock.json`, включая сборку, тесты и платформенные варианты.
Состав поставляемого браузеру файла может быть меньше.

| Пакет | Версия | Лицензия | Назначение |
|---|---|---|---|
| `@jridgewell/resolve-uri` | 3.1.3 | MIT | dev |
| `@jridgewell/sourcemap-codec` | 1.6.0 | MIT | dev |
| `@jridgewell/trace-mapping` | 0.3.31 | MIT | dev |
| `@oxc-project/types` | 0.161.0 | MIT | dev |
| `@rolldown/binding-android-arm-eabi` | 1.4.0 | MIT | dev, optional |
| `@rolldown/binding-android-arm64` | 1.4.0 | MIT | dev, optional |
| `@rolldown/binding-darwin-arm64` | 1.4.0 | MIT | dev, optional |
| `@rolldown/binding-darwin-x64` | 1.4.0 | MIT | dev, optional |
| `@rolldown/binding-freebsd-x64` | 1.4.0 | MIT | dev, optional |
| `@rolldown/binding-linux-arm-gnueabihf` | 1.4.0 | MIT | dev, optional |
| `@rolldown/binding-linux-arm64-gnu` | 1.4.0 | MIT | dev, optional |
| `@rolldown/binding-linux-arm64-musl` | 1.4.0 | MIT | dev, optional |
| `@rolldown/binding-linux-ppc64-gnu` | 1.4.0 | MIT | dev, optional |
| `@rolldown/binding-linux-s390x-gnu` | 1.4.0 | MIT | dev, optional |
| `@rolldown/binding-linux-x64-gnu` | 1.4.0 | MIT | dev, optional |
| `@rolldown/binding-linux-x64-musl` | 1.4.0 | MIT | dev, optional |
| `@rolldown/binding-openharmony-arm64` | 1.4.0 | MIT | dev, optional |
| `@rolldown/binding-wasm32-wasi` | 1.4.0 | MIT | dev, optional |
| `@rolldown/binding-win32-arm64-msvc` | 1.4.0 | MIT | dev, optional |
| `@rolldown/binding-win32-x64-msvc` | 1.4.0 | MIT | dev, optional |
| `@rolldown/pluginutils` | 1.1.2 | MIT | dev |
| `@types/chai` | 5.2.3 | MIT | dev |
| `@types/deep-eql` | 4.0.2 | MIT | dev |
| `@types/estree` | 1.0.11 | MIT | dev |
| `@types/node` | 26.6.12 | MIT | dev |
| `@types/react` | 19.3.3 | MIT | приложение |
| `@types/react-dom` | 19.3.0 | MIT | dev |
| `@types/whatwg-mimetype` | 3.0.2 | MIT | dev |
| `@types/ws` | 8.18.2 | MIT | dev |
| `@typescript/typescript-aix-ppc64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-darwin-arm64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-darwin-x64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-freebsd-arm64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-freebsd-x64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-linux-arm` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-linux-arm64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-linux-loong64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-linux-mips64el` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-linux-ppc64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-linux-riscv64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-linux-s390x` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-linux-x64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-netbsd-arm64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-netbsd-x64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-openbsd-arm64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-openbsd-x64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-sunos-x64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-win32-arm64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@typescript/typescript-win32-x64` | 7.0.2 | Apache-2.0 | dev, optional |
| `@vitest/mocker` | 5.1.2 | MIT | dev |
| `@vitest/spy` | 5.1.2 | MIT | dev |
| `assertion-error` | 2.0.1 | MIT | dev |
| `buffer-image-size` | 0.6.4 | MIT | dev |
| `chai` | 6.3.0 | MIT | dev |
| `csstype` | 3.2.4 | MIT | приложение |
| `detect-libc` | 2.1.2 | Apache-2.0 | dev |
| `entities` | 7.0.1 | BSD-2-Clause | dev |
| `es-module-lexer` | 2.3.2 | MIT | dev |
| `estree-walker` | 3.0.3 | MIT | dev |
| `expect-type` | 1.4.0 | Apache-2.0 | dev |
| `fdir` | 6.5.0 | MIT | dev |
| `fsevents` | 2.3.3 | MIT | dev, optional |
| `happy-dom` | 21.0.4 | MIT | dev |
| `lightningcss` | 1.33.0 | MPL-2.0 | dev |
| `lightningcss-android-arm64` | 1.33.0 | MPL-2.0 | dev, optional |
| `lightningcss-darwin-arm64` | 1.33.0 | MPL-2.0 | dev, optional |
| `lightningcss-darwin-x64` | 1.33.0 | MPL-2.0 | dev, optional |
| `lightningcss-freebsd-x64` | 1.33.0 | MPL-2.0 | dev, optional |
| `lightningcss-linux-arm-gnueabihf` | 1.33.0 | MPL-2.0 | dev, optional |
| `lightningcss-linux-arm64-gnu` | 1.33.0 | MPL-2.0 | dev, optional |
| `lightningcss-linux-arm64-musl` | 1.33.0 | MPL-2.0 | dev, optional |
| `lightningcss-linux-x64-gnu` | 1.33.0 | MPL-2.0 | dev, optional |
| `lightningcss-linux-x64-musl` | 1.33.0 | MPL-2.0 | dev, optional |
| `lightningcss-win32-arm64-msvc` | 1.33.0 | MPL-2.0 | dev, optional |
| `lightningcss-win32-x64-msvc` | 1.33.0 | MPL-2.0 | dev, optional |
| `lucide-react` | 1.91.0 | ISC | приложение |
| `magic-string` | 1.4.5 | MIT | dev |
| `nanoid` | 3.3.20 | MIT | dev |
| `napi-windows-process-start-time` | 0.1.0 | MIT | dev, optional |
| `obug` | 3.0.0 | MIT | dev |
| `picocolors` | 1.1.1 | ISC | dev |
| `picomatch` | 4.0.7 | MIT | dev |
| `postcss` | 8.5.35 | MIT | dev |
| `react` | 19.3.1 | MIT | приложение |
| `react-dom` | 19.3.1 | MIT | приложение |
| `rolldown` | 1.4.0 | MIT | dev |
| `scheduler` | 0.28.0 | MIT | приложение |
| `source-map-js` | 1.3.0 | BSD-3-Clause | dev |
| `std-env` | 4.3.0 | MIT | dev |
| `tinybench` | 6.2.5 | MIT | dev |
| `tinyexec` | 1.5.1 | MIT | dev |
| `tinyglobby` | 0.2.17 | MIT | dev |
| `typescript` | 7.0.2 | Apache-2.0 | dev |
| `undici-types` | 8.9.0 | MIT | dev |
| `vite` | 8.4.2 | MIT | dev |
| `vitest` | 5.1.2 | MIT | dev |
| `whatwg-mimetype` | 3.0.0 | MIT | dev |
| `why-is-node-running` | 3.2.1 | MIT | dev |
| `ws` | 8.23.2 | MIT | dev |
