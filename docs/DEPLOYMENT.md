# Развёртывание и эксплуатация

Не запускать production и не арендовать VPS без Owner. Эта инструкция — проект runbook, команды и compose-конфигурацию предстоит реализовать и проверить в P0/P1. Не передавать секреты в чат, git, screenshots или журналы.

## Инфраструктура

Стартовый VPS: Ubuntu 24.04 LTS / KVM, 4 vCPU, 8 GB RAM, 60 GB NVMe, публичный IPv4, желательно 1 Gbit/s и безлимитный исходящий трафик. Проверить ограничения провайдера на длительное радиовещание, fair use, скорость и доступ к Telegram, AcoustID, DNS/TLS. Аренда только по согласованию. Один сервер не является high-availability кластером. Планировать нагрузочные тесты до обещания аудитории.

Домен не покупаем. Бесплатный поддомен DuckDNS (точный адрес проверяет Owner), HTTPS Let's Encrypt + Certbot. DNS A record → публичный IP VPS; DDNS update secret хранить в защищённом config, не выводить в логи. Не использовать Cloudflare Origin CA как общедоверенный сертификат на прямом адресе. Для Mini App важен HTTPS именно веб-приложения и audio endpoint, а не только Telegram. Доступ через Telegram proxy не гарантирует доступ к VPS; проверить сети/VPN на реальных устройствах. Если выбранный поддомен недоступен, предложить бесплатную альтернативу и согласовать.

## Входные данные Owner (без значений в репозитории)

| Переменная (ПРОЕКТ) | Источник |
|---|---|
| `PUBLIC_BASE_URL` | Поддомен DuckDNS после назначения |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_BOT_USERNAME` | BotFather, локально в secret/env |
| `TELEGRAM_WEBHOOK_SECRET` | Сгенерированный случайный секрет |
| `OWNER_TELEGRAM_ID` | Проверенный ID владельца |
| `TELEGRAM_STORAGE_CHAT_ID` | ID существующего закрытого техканала; проверить права бота |
| `TELEGRAM_GROUP_CHAT_ID` | ID сообщества; темы задаются в Owner/Admin Panel |
| `ACOUSTID_APP_KEY` | Зарегистрированное приложение; пользовательские ключи/связь — по разрешённому способу |
| `DATABASE_URL`, `REDIS_URL`, `SESSION_SECRET` | Внутренние сервисы |
| `ICECAST_SOURCE_PASSWORD`, `ICECAST_ADMIN_PASSWORD` | Раздельные случайные секреты |
| `BACKUP_DESTINATION`, `BACKUP_ENCRYPTION_KEY` | ОТКРЫТО: отдельное внешнее защищённое хранилище |
| `DUCKDNS_TOKEN` | DDNS secret, если требуется обновление |
| `AI_PROVIDER_*` | Необязательно, по умолчанию модуль выключен |

## Последовательность

1. Подготовить локальную сборку, тестовые контейнеры, `.env.example`, migration scripts и CI. Production credentials не нужны для unit/mocks.
2. Создать тестового бота/канал/группу или согласовать тестовую область. Проверить `getMe`, права публикации, скачивание/удаление, topics, privacy mode и доступ. Технический канал существует; не добавлять туда публичных участников. Не выдавать лишние права боту.
3. После согласования VPS: обновления ОС, отдельный deploy user, SSH keys, запрет пароля/root login после проверки доступа, firewall 80/443 и ограниченный SSH; Docker/Compose из доверенного источника. DB/Redis/Icecast admin не публиковать. Ограничить ресурсы worker и radio; отдельные volumes и quotas. Health checks, graceful shutdown.
4. Настроить DuckDNS и проверить разрешение A/AAAA (не оставлять ошибочный IPv6). Выпустить Let's Encrypt через поддерживаемый ACME challenge (HTTP-01 с открытым 80 или автоматизированный DNS-01). Certbot scheduler (`systemctl list-timers` либо cron) и deploy hook reload Nginx. Выполнить `certbot renew --dry-run` и проверить expiry alert. Не полагаться на фиксированный срок сертификата: правила CA могут измениться.
5. Nginx: HTTPS static SPA и `/api/v1`, upload max body > допустимого файла на overhead, фактический лимит в backend; `/radio/` без proxy buffering/caching и с long-lived connection timeout, CORS/headers для Web Audio если нужен. Не отдавать токены в URL. SSL/redirect/HSTS после теста. Проверить public TLS chain.
6. Заполнить secrets, deploy закреплённые версии, DB migrations и seed defaults только для новой БД. Bootstrap Owner по проверенному ID. Установить BotFather Mini App URL/short name или main app, проверить авторизацию и deeplink из Telegram. Настроить webhook либо polling, не оба сразу.
7. Настроить тестовую станцию, привязку темы и разрешённые оригинальные MP3. Проверить P0/P1/P2 в тестовом окружении. Включение реальных станций только с лицензированной/разрешённой фонотекой. Автоматическую публикацию и уведомления включать постепенно.
8. Пройти smoke, security, recovery, load и device matrix из TESTING; проверить реальный поток, не только health process. Зафиксировать результаты, откат, версия образов и согласование Owner перед публичным запуском.

## Хранение и кеш

В постоянных VPS volumes только БД, техконфиги, ограниченные logs. MP3 и artwork — внешнее хранилище/Telegram; временная обработка и prefetch в выделенном кеш-директории с квотой, TTL и очисткой. ПРОЕКТ: 2 GB кеш аудио на старте (корректировать по числу станций), отдельный лимит ingestion, удалять файл после использования, не чистить active file; startup recovery удаляет orphan cache. Метрики объёма/возраста, алерт при high watermark. Не включать кеш в backups. Если media provider недоступен — текущие разрешённые кеш-файлы до окончания, затем доступные кандидаты; честно offline при полном отсутствии. Не заменять на непроверенное аудио.

## Бэкапы

Обязательно автоматическое резервное копирование БД вне VPS. Место и бюджет — решение Owner, не считать Telegram надёжным бэкапом по умолчанию. ПРОЕКТ: ежедневно `pg_dump` custom format + шифрование, копия конфигураций/миграций без plaintext secrets, retention 7 дневных + 4 недельных, проверка checksum и ежемесячный restore на изолированный postgres. Ориентиры RPO 24h/RTO 4h — согласовать Q10. Восстановление проверяет пользователя, настройки, очередь, ссылки на media_ref, историю, голос и ledger. Потеря Telegram-файлов не решается одним backup БД: оригиналы остаются у авторов, способ восстановления фонотеки и резервного внешнего хранения согласовать отдельно. Если не выбрано внешнее место копий, production gate не пройден.

## Мониторинг и алерты

CPU, RAM, disk/free, network egress, listeners/connections, station audio heartbeat, current airing age, queue/backlog, prefetch miss, cache size, dropped/failed uploads, Telegram 429/403/5xx, AcoustID status, DB/Redis health, webhook age, outbox failures, backup age/restore result, TLS expiry. Owner Panel показывает actual metrics или unknown. ПРОЕКТ пороги: disk >80%, RAM >85% sustained, TLS expiry <14d, backup age >26h, отсутствие звука/heartbeat >30s. Dedup/cooldown, recover notice. Алерты Telegram с разрешением, при сбое Telegram — локальный мониторинг и статус панели; не обещать доставку через сломанный сервис. Логи структурированные, rotation, без токенов/контента приватных сообщений. Админ-интерфейс не имеет произвольной shell-команды.

## Обновление и откат

Версии приложений/образов/миграций закреплять, проверять в staging, резервная копия до миграции, совместимый rollout API и web; при невозможности обратной миграции использовать восстановление по согласованному runbook, не удалять production volumes. Изменения настроек Owner — отдельные DB revisions, применение на границе трека если нужен restart. Maintenance mode сообщает причину и доступность радио; права и аварийные функции сохраняются. Регулярно проверять сертификат, Telegram access, AcoustID terms, дисковую квоту, восстановление бэкапа и бюджет трафика.
