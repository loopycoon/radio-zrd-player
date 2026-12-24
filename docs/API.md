# API и контракты (проект)

REST JSON `/api/v1`, OpenAPI из FastAPI; типизированный TS client. Медиа загрузка multipart/stream, отдельный streaming endpoint Nginx. Все записи authenticated, onboarding_complete где нужно, capability check на backend. Public profiles только разрешённые поля, даже при прямом ID. UTC ISO8601, cursor pagination (`items,next_cursor`), `Idempotency-Key` для повторяемых mutations, server-generated request ID. Ошибки: `{error:{code,message,field_errors?,retry_after_seconds?,request_id}}`, русские сообщения интерфейса, технические детали в защищённых логах.

## Основные endpoints

| Метод и path | Назначение |
|---|---|
| POST `/auth/telegram` | raw initData → серверная проверка + session + profile/onboarding. |
| POST `/auth/logout` | Отзыв session. |
| GET `/me`; PATCH `/me` | Собственные данные; город, псевдоним, разрешённые поля. |
| GET/PATCH `/me/settings` | Privacy, уведомления, playback; whitelist схемы. |
| GET `/cities?q=&cursor=` | Поиск справочника (не geolocation). |
| GET `/genres`; GET `/genres/{id}/styles` | Активный каталог. |
| GET `/people`; GET `/people/{id}` | Фильтры city,genre,style,competency,q. |
| POST/DELETE `/subscriptions/{type}/{id}` | Подписка / отписка. |
| GET `/me/feed` | Персональная лента. |
| GET `/me/upload-quota` | remaining, pending, queued, reset_at, limit. |
| POST `/uploads/reservations` | Метаданные, genre/style, rights version, declared bytes, track_id optional → reservation. |
| PUT `/uploads/{id}/file` | Поток ≤ лимита, MIME/bytes; worker job on completion. |
| DELETE `/uploads/{id}` | Отменить reservation; cleanup. |
| GET `/uploads/{id}` | Статус и причины, version_id. |
| GET `/me/tracks`; GET `/tracks/{id}`; GET `/versions/{id}` | Каталог своих и разрешённые данные версии. |
| PATCH `/tracks/{id}` | Разрешённые метаданные, владелец; существенные правки через повторную проверку. |
| POST `/tracks/{id}/versions` | Инициация новой версии через общий pipeline/reservation. |
| POST `/versions/{id}/withdraw` | Убрать из будущего эфира, revoke rights; история по политике. |
| GET `/tracks/{id}/versions` | История и сравнение. |
| GET `/stations`; GET `/stations/{id}` | Список, health, stream metadata. |
| GET `/stations/{id}/now` | Snapshot эфира. |
| GET `/stations/{id}/queue`; GET `/stations/{id}/history` | ETA и реальные эфиры. |
| POST `/listening/sessions` | Подключить/заменить активную сессию, stream route/token если нужен. |
| POST `/listening/sessions/{id}/heartbeat`; DELETE `/listening/sessions/{id}` | Состояние, оценка прослушивания, stop. |
| GET `/events` | SSE/WebSocket проект; авторизованные события и восстановление. |
| PUT `/versions/{id}/vote` | value=1/-1, comment при dislike, airing_id optional. |
| DELETE `/versions/{id}/vote` | Отзыв своего голоса. |
| POST `/versions/{id}/feedback`; GET `/versions/{id}/feedback` | Комментарии, cursor, фильтры; ownership/visibility. |
| PATCH/DELETE `/feedback/{id}` | Правки/удаление автором по правилам; дизлайк проверяется. |
| PUT/DELETE `/feedback/{id}/useful` | Отметка полезности по роли, транзакция ledger. |
| GET `/airings/{id}/conversation` | Архив доступной переписки, точные ответы и time window отдельно. |
| GET `/me/feedback`; GET `/me/ratings` | Персональный архив и позиции. |
| POST `/versions/{id}/feedback-summary` | Необязательный feature flag, разрешённые данные, асинхронно. |
| GET `/charts?type=&period=&genre=&style=&city=` | Wilson и другие согласованные формулы, snapshot/config version. |
| PUT/DELETE `/favorites/{id}`; GET `/me/favorites`; GET `/me/listening-history` | Личная библиотека. |
| GET/POST `/collaborations`; GET/PATCH `/collaborations/{id}` | Лента/создание/редактирование. |
| POST `/collaborations/{id}/responses`; PATCH `/responses/{id}` | Отклик, переход состояния по ролям. |
| POST `/responses/{id}/confirm-completion` | Подтверждение сотрудничества; защита от дублей. |
| GET/POST `/projects`; GET/PATCH/DELETE `/projects/{id}` | Живая лента буста. |
| POST `/projects/{id}/support`; GET `/me/support` | Отметка типа/target, статус pending; не начислять автоматически. |
| GET/POST `/community/{type}`; PATCH/DELETE `/community/posts/{id}` | Релизы, мероприятия, опыт. |
| POST `/reports`; GET `/me/cases`; POST `/cases/{id}/appeals` | Жалоба, свои решения, обжалование. |
| GET `/notifications`; POST `/notifications/read` | Лента и отметка прочтения. |
| POST `/integrations/telegram/webhook` | Проверенный Bot API update, dedup, очереди. Не публичный user endpoint. |

## Привилегированные endpoints

Префикс `/admin`, проверка capability по SECURITY. `GET /dashboard`, `/stations`, `/queue`, `/tracks`, `/moderation/cases`, `/users`, `/reports`, `/appeals`, `/analytics`, `/ops`, `/audit`. Mutations:
- `POST/PATCH /stations`, `POST /stations/{id}/actions` (enable/disable/skip/manual queue, reason); `PATCH /queue/{id}`; `POST /tracks/{id}/suspend`.
- `POST/PATCH /genres`, `/styles`, `/bindings`; `POST /bindings/{id}/verify` (в тестовом чате при разрешении).
- `POST /moderation/cases/{id}/decision`, `/reports/{id}/resolve`, `/appeals/{id}/resolve`, `/support/{id}/confirm` (только согласованный механизм, evidence).
- `POST /users/{id}/restrictions`, `/restrictions/{id}/revoke`, `/users/{id}/role`, `/users/{id}/grants`; защита Owner, отсутствие privilege escalation.
- `GET /config`; `PATCH /config` (expected_revision, patch whitelist, reason); `GET /config/history`; `POST /config/rollback` (revision → new version); `POST /maintenance`; `POST /backups/run` (безопасный job, не произвольная команда).
- Все модификации с audit, optimistic concurrency/transaction, явной причиной в важных действиях. Резервное копирование и делегирование Owner-only по умолчанию. Не выдавать secrets через config.

## Примеры контрактов (условные данные)

`GET /stations/{id}/now`:
```json
{"station_id":"station-id","state":"live","sequence":125,"airing_id":"airing-id","version_id":"version-id","track":{"title":"Demo","artist":"Artist","genre":"Techno","style":"Hypnotic Techno","duration_ms":320000,"cover_url":null},"server_start_at":"2026-12-13T12:00:00Z","estimated_end_at":"2026-12-13T12:05:20Z","bitrate_kbps":320,"sync_quality":"estimated","listener_count":null,"discussion_url":null}
```
Если слушателей нельзя измерить, null, не число из воздуха. `sync_quality` confirmed/estimated/unknown (ПРОЕКТ). `discussion_url` только при успешной публикации и проверенной привязке.

`PUT /versions/{id}/vote`:
```json
{"value":-1,"comment":"Мне кажется, бас перекрывает ритмическую секцию во второй половине.","airing_id":"airing-id"}
```
Ответ: действующий голос, feedback ID, counts, approval, chart_score, version_id, revision. 422 для короткого/отсутствующего текста; 403 self/restricted; 409 если версия/сессия не соответствует. Голос привязан к отправленному version_id даже при смене эфира.

`POST /uploads/reservations` принимает `artist,title,genre_id,style_id,track_kind,bpm?,musical_key?,feedback_topics?,author_note?,cover_ref?,rights_terms_version,rights_confirmed,replay_allowed,declared_bytes,track_id?`. Отдельное поле preview_allowed по согласию. Ответ содержит reservation_id, expires_at, effective_limits; клиентские duration/bitrate никогда не authoritative. Не принимать пользовательский owner_id.

## События

`track.submitted`, `checks.completed`, `moderation.decided`, `storage.verified`, `premiere.queued`, `queue.changed`, `airing.started`, `airing.ended`, `station.degraded`, `vote.changed`, `feedback.created`, `reputation.changed`, `chart.published`, `collaboration.responded`, `project.published`, `support.confirmed`, `notification.created`, `config.changed`, `role.revoked`, `report.resolved`. Envelope: event_id, type, occurred_at UTC, entity_id, actor_id?, sequence/revision, data минимального объёма. Outbox и consumer dedup. Telegram send/update — отдельные состояния. Секреты и полные тексты жалоб/приватных данных не идут в public event stream.

## Статусы ошибок

401 недействительная/просроченная сессия; 403 отсутствуют права/ограничение; 404 недоступный объект; 409 версия/квота/конкурентное состояние; 413 превышен размер; 415 формат; 422 validation; 429 rate limit; 503 degraded external service. Не использовать 200 success при неудаче. Вся API-спецификация — проектные контракты, корректировать технически с тестами и ADR, не менять обязательное поведение.
