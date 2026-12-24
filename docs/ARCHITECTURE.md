# Архитектура

Цель: модульный монолит + отдельные workers и radio processes на одном VPS, возможность разделить инфраструктуру без изменения бизнес-логики. Это проект технической реализации, не готовый код.

```
Telegram Mini App (React/TypeScript)
        HTTPS (DuckDNS + Let's Encrypt)
                  |
                Nginx ---- /radio/* ---- Icecast (MP3 streams)
                  |                           ^
             FastAPI API                      | source per station
                  |                           |
            PostgreSQL <---- radio scheduler / Liquidsoap
                  |                   ^
            outbox/jobs --- Redis --- bounded audio cache
                  |                   ^
             workers (FFmpeg/FFprobe/Chromaprint) -- AcoustID lookup
                  |                   ^
        Aiogram / Telegram Bot API --- private storage channel
                  |
             existing forum topics / private notifications
```

## Компоненты и границы

| Компонент | Ответственность |
|---|---|
| Frontend | Telegram SDK, маршрутизация 5 вкладок, auth bootstrap, state of player across routes, API client, доступные экраны. Не доверяет клиентским ролям. |
| Nginx | HTTPS, static assets, API proxy, upload limits, отдельный streaming location без буферизации, корректные таймауты. |
| FastAPI | Auth, профиль, RBAC, CRUD, настройки, загрузочные reservations, голоса, комментарии, отчёты, каталоги, админ endpoints. |
| PostgreSQL | Source of truth, транзакции, outbox, история, рейтинг, очередь, конфигурация и audit. |
| Redis | Кеш, rate limits, координация jobs, pub/sub события. Не единственный источник очереди или голосов. |
| Worker | Валидация аудио, fingerprint, storage adapter, moderation, jobs, charts, notification delivery, backup coordination. |
| Radio scheduler | Один лидер на станцию, leases, планирование, приоритеты, актуальные разрешения, подача файлов. |
| Liquidsoap | Непрерывный аудио source, переключение на границе трека, управление форматом; вариант требует P0. |
| Icecast | Раздача одного потока на станцию многим слушателям. Реальные показатели соединений. |
| Bot integration | Сохранение файла, публикации в темах, входящие Telegram updates, личные уведомления. |
| Owner Panel | UI управления, RBAC, мониторинг, безопасные команды в backend; не прямой shell/SQL. |

## Решения по развёртыванию

Контейнеры Docker Compose: web/proxy, api, worker, bot (можно объединить worker-процесс на раннем этапе), postgres, redis, radio-manager, liquidsoap/icecast, backup job, мониторинг. Образы закрепить по проверенным версиям. Отдельные сети: публичный только Nginx (80/443); DB, Redis, Icecast admin/source, управляющий интерфейс Liquidsoap — внутренние. Персистентные volumes для БД и технической конфигурации, не для постоянной музыки. Кеш в отдельном ограниченном volume/tmpfs, не монтировать в backups. Не публиковать raw Icecast админские пароли.

### Медиа

`StorageProvider` абстракция: put(stream, metadata, idempotency), fetch(ref, destination), verify(ref, hash), delete(ref), health(). Первичная реализация TelegramStorage (стандартный Bot API). Ref содержит ID бота/канала/сообщения, file_id, file_unique_id при наличии, bytes, sha256. Хранить отдельно user-facing artwork и audio; отсутствие обложки — брендовый placeholder. Хранить картинки вне VPS либо в лимитированном временном кеше (ПРОЕКТ; объём/политика ещё не выбраны). Для картинок использовать безопасный серверный прокси, не raw Telegram file URL. Нет прямых ссылок на неопубликованные MP3, нет загрузки чужих файлов по произвольным URL. Файлы временно попадают на VPS при обработке и перед эфиром. Объект не считается сохранённым до подтверждения Telegram и проверки целостности. Ошибка не должна оставлять бесконечные orphan temp files.

### События и консистентность

Outbox в транзакции с изменением состояния, обработка at least once, идемпотентность бизнес-операций и отправок. PostgreSQL locks/leases для очереди и scheduler, fencing token для защиты от двойного запуска. HTTP запросы короткие, тяжёлые проверки в jobs. SSE/WebSocket (ПРОЕКТ) для состояния эфира, очереди, счётчиков и уведомлений; при реконнекте получить snapshot и события после sequence, при разрыве — refetch. Не создавать внешнюю публикацию внутри незавершённой DB-транзакции. Telegram sendMessage не гарантирует exactly-once; при неопределённом результате отмечать delivery_unknown, не делать слепых повторов, журналировать и дать оператору сверку.

### Аудиоданные и синхронизация

Плеер получает публичный либо авторизованный поток через Nginx по `/radio/{station_slug}`. Выбрать режим access в P0; для защищённого потока использовать короткоживущую авторизацию без секретов Telegram. Не проксировать поток через Python на каждого слушателя. Метаданные с `airing_id`, `version_id`, `server_start_at`, длительностью и sequence; связать с реально слышимым аудио, учитывая буферизацию. Не обещать точность без эксперимента. Если событие неоднозначно, кнопки явно показывают версию, пользователь может открыть нужную из истории.

### Telegram

Технический бот необходим для Mini App через BotFather, хранения и группового взаимодействия. Не строить основное пользовательское меню в чате. Стандартный Bot API; webhook HTTPS с secret token или polling (один режим), в локальных тестах mock. На каждой привязке настроить group_chat_id/topic_id, проверить права/доступ, проверить deep link. Отдельный закрытый технический канал не совпадает с публичной группой. Бот может быть добавлен в тестовые чаты, не менять реальные темы без согласования. Нативный RTMP-эфир публичного канала — опциональное дальнейшее расширение, не часть обязательного основного плейера.

### Безопасность и устойчивость

Auth и матрица в SECURITY. Никаких токенов в браузере или client logs. Внешние вызовы имеют timeout, rate limit, retry/backoff, circuit breaker. Перегрузка модерации не должна останавливать радио. Ограничить CPU/RAM обработчиков, отдельные worker queues. Сервис в режиме degraded, когда Telegram/AcoustID недоступен; если все разрешённые файлы недоступны, UI сообщает о проблеме, а не воспроизводит произвольную музыку. Автоматические рестарты и healthchecks; не считать процесс running доказательством звучания.

## Предлагаемое дерево репозитория

```
apps/web/                   # React TS
services/api/               # FastAPI, доменные модули
services/worker/            # ingestion, moderation, jobs
services/bot/               # aiogram
services/radio/             # scheduler, adapters, configs
packages/contracts/         # schema/openapi or generated types
migrations/                 # Alembic
infra/                      # Dockerfiles, compose, nginx, scripts
config/                     # approved defaults, seed taxonomy draft
tests/                     # unit, integration, e2e, load
 docs/                      # проектные документы и ADR
```

ПРОЕКТ: Python + SQLAlchemy/Alembic, Pydantic, React + TypeScript + Vite, pytest, Playwright. Выбрать версии при начале работ, не устанавливать пакеты вслепую. Данные в PostgreSQL, schema migrations. OpenAPI генерируется из рабочего API после реализации. Масштабирование: сначала вынести обработку и radio delivery, затем DB, cache/replica; хранение музыки остаётся внешним, не включать CDN/платные сервисы без Owner.
