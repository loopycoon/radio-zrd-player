# База данных: логическая модель PostgreSQL

Проект схемы, не выполненная миграция. Реализация через версионируемые миграции Alembic. Идентификаторы доменных сущностей UUID, Telegram IDs signed bigint (не 32-bit), временные метки timestamptz UTC, строки Unicode, размер файла bigint, duration_ms bigint/positive. Денежные расчёты отсутствуют. Все FK индексировать по реальным запросам, запретить каскадное удаление истории без политики. Публичный API не выдаёт Telegram file_id, внутренние IDs чатов или секреты.

## Сущности

| Таблица | Основные поля и ограничения |
|---|---|
| `cities` | id, canonical_name, region_name, external_ref unique, search_aliases, active; одноимённые города различимы. |
| `users` | id, telegram_id unique, telegram_username nullable, display_name, avatar_ref nullable, city_id nullable до onboarding, bio, onboarding_complete, role, status, created_at, updated_at. Role enum owner/admin/moderator/user. |
| `user_settings` | user_id PK, locale, privacy jsonb validated, notification_preferences jsonb, telegram_delivery_opt_in, write_access_state, dnd_start/end/tz, last_station_id, volume 0..100. |
| `competencies`, `user_competencies` | id/name/active, unique(user_id,competency_id). |
| `genres`, `styles` | id, name, slug unique, active, sort_order; style.genre_id FK, unique(genre_id,slug). |
| `user_genre_interests`, `user_style_interests` | user_id + referenced id unique. |
| `profile_links` | id, user_id, type, url, visibility. |
| `subscriptions` | follower_id, target_type, target_id; unique triplet; valid target and no self-follow; enforce polymorphic references via application/typed tables. |
| `role_grants` | id, grantee_id, capability, granted_by_owner, valid_from, revoked_at; unique active grant. |
| `user_restrictions` | id, user_id, kind, reason, start_at/end_at nullable, case_id, created_by, revoked_at; scopes upload/vote/comment/account etc. |
| `tracks` | id, owner_id, active_version_id nullable, title, created_at, archived_at; active version must belong to this track. |
| `track_versions` | id, track_id, version_no unique within track, artist, title, genre_id/style_id with composite validation, duration_ms, bitrate, sample_rate, channel_count, sha256, media_ref_id nullable, cover_ref_id nullable, bpm/key nullable, status_demo/finished/released, feedback_topics, author_note, moderation_state, storage_state, publication_state, created_at, approved_at, withdrawn_at. |
| `rights_consents` | version_id, user_id, terms_version, confirmed_at, replay_allowed, preview_allowed, withdrawn_at; preserve history of revocation. |
| `media_refs` | id, provider, bot_scope, storage_chat_id, message_id, file_id, file_unique_id nullable, sha256, bytes, mime, state, verified_at, last_error; unique(provider,chat,message_id) for confirmed ref. Never store file URL with token. |
| `fingerprints` | version_id, algorithm, algorithm_version, fingerprint bytes/text, source_duration, sha256, created_at; index hash, support approximate matching via dedicated service. |
| `upload_reservations` | id, user_id, idempotency_key unique per user, status, bytes, expiry, version_id nullable; use atomic quota counters. |
| `daily_usage` | user_id, quota_date, accepted_count, pending_count, unique(user_id,quota_date). |
| `moderation_checks` | id, version_id, check_type, outcome, sanitized details jsonb, attempt, created_at, duration, config_version_id; no secrets. |
| `moderation_cases` | id, target_type/id, reason, status, assigned_to, resolution, opened_at, decided_at, decided_by. |
| `moderation_actions` | case_id, actor_id, action, reason, previous_state, new_state, created_at; append-only. |
| `stations` | id, genre_id unique for active station (or explicit unique partial constraint), slug unique, name, enabled, stream_state, display_order, mount, settings_override validated, updated_at. |
| `queue_entries` | id, station_id, version_id, kind premiere/rotation/manual, queued_at, eligible_at, status, attempt, rank_override nullable, config_version_id; unique active premiere per version/station. |
| `station_library` | station_id, version_id, enabled, admitted_at, last_played_at, play_count; unique(station,version). Only active approved version eligible. |
| `station_rotation_state` | station_id PK, cycle_id, weighted cursor, sequence, last committed slot, lease_token, lease_until, config_version_id. |
| `airings` | id, station_id, version_id, queue_entry_id nullable, status, started_at, ended_at, predicted_end_at, reason, audio_offset/metadata sequence, config_version_id; one active airing per station (partial unique index). |
| `station_events` | station_id, seq unique within station, event_type, airing_id, server_ts, payload. Retain bounded replay buffer or archive as policy. |
| `telegram_bindings` | id, purpose (radio/genre/charts/collab/boost/release/event/experience), station_id or genre_id nullable, chat_id, topic_id, enabled, verified_at; Owner/Admin edits. |
| `telegram_publications` | id, source_type/id, binding_id, chat_id, topic_id, message_id nullable, state, unique(source_type,source_id,binding_id,purpose), attempts, last_error. |
| `telegram_updates` | bot_id, update_id unique pair, received_at, processed_at, processing_state; payload minimal and retention-limited. |
| `chat_messages` | chat_id + message_id unique, topic_id, telegram_sender_id nullable, sender_display_name snapshot, sent_at, edited_at, reply_to_id nullable, content sanitized, link, deleted/hidden flag, source; avoid saving unrelated topics. |
| `airing_chat_links` | airing_id, chat_message_id, link_type exact_reply/time_window, unique triplet. |
| `feedback` | id, version_id, airing_id nullable, author_user_id nullable, chat_message_id nullable unique when present, body, kind comment/dislike_reason, visibility, created_at, edited_at, deleted_at; ensure session belongs to version. |
| `votes` | version_id + voter_id PK, value CHECK in(-1,1), reason_feedback_id nullable, last_airing_id nullable, created_at, updated_at, invalidated_at; dislike requires valid reason; self vote prohibited via transactional check. Withdraw via delete/archive and event. |
| `vote_events` | id, version_id, voter_id, previous/new value nullable, reason_feedback_id, airing_id, happened_at, invalidation_reason, event_id unique. |
| `useful_marks` | feedback_id, marked_by, mark_type author/moderator, state, unique(feedback_id,mark_type) for active mark, event_id; validate role and ownership. |
| `reputation_ledger` | id, user_id, source_event_id, category, delta, config_version_id, actor_id nullable, reverses_id nullable, created_at; unique(user_id,source_event_id,category); sum or cached projection. |
| `chart_snapshots` | id, type, period_start/end, filter key, config_version_id, generated_at; `chart_rows` snapshot_id/entity_id, rank, score, votes, likes, dislikes; immutable snapshots, explicit recompute. |
| `favorites` | user_id, track_id (or version_id, choose before P3), created_at, unique pair. |
| `listening_sessions` | id, user_id, station_id, client_session_id, heartbeat_at, started_at, ended_at, state; one active client session per user for audio access where enforced. |
| `listening_history` | user_id, airing_id, version_id, heard_ms estimate, first_seen, last_seen; unique(user_id,airing_id), no claim of confirmed listening if no valid heartbeat. |
| `collaboration_posts` | id, owner_id, title, body, city_id nullable, scope, remote_mode, terms, genre/style nullable, needed_competencies, links, status, created_at. |
| `collaboration_responses` | id, post_id, user_id, body, status, unique active response per user/post, timestamps. |
| `collaboration_confirmations` | id, response_id, confirmation flags per participant, resolved_by, confirmed_at, unique response_id; reputation based on confirmed event only. |
| `project_posts` | id, owner_id, body, title optional, media refs, links, status, created_at, edited_at; no mandatory complex form. |
| `project_support_actions` | id, project_id, user_id, action_type subscribe/like/repost, normalized target key, state self_reported/pending/confirmed/rejected/revoked, evidence_ref restricted, confirmed_by/at; unique(user,project,action_type,target); self-support invalid. |
| `community_posts` | id, type event/release/experience, owner_id, body, title, links, media refs, optional city/genre, status, timestamps. |
| `reports` | id, reporter_id, target_type/id, category, body, evidence_ref, state, case_id, created_at; restricted access. |
| `appeals` | id, case_id, user_id, body, state, resolved_by, result, timestamps. |
| `notifications` | id, user_id, kind, source_type/id, dedup_key, body/payload, read_at, created_at, schedule_at; unique user+dedup. |
| `notification_deliveries` | notification_id, transport, state, retry_at, attempts, remote_message_id; unique(notification_id,transport). |
| `config_versions` | id, revision unique, validated settings JSONB, created_by, created_at, previous_id, change_reason; active pointer update transactionally. |
| `audit_log` | id, actor_id, action, target_type/id, before/after redacted, reason, request_id, created_at; append-only protected; no tokens/raw initData. |
| `outbox` | id/event_id unique, event_type, payload, created_at, available_at, status, attempts, lock expiry; dead-letter queue. |

## Invariants и конкурентность

1. `track_versions.style_id` принадлежит genre_id, версия принадлежит track, active_version принадлежит track. Проверки FK/constraints + сервисная транзакция.
2. Одобрение новой версии: lock track, storage verified + rights active + checks/manual approval, update active pointer, disable old library/queue, create new premiere once, audit/outbox в одной транзакции.
3. Reservation/квота и постановка в очередь: lock user quota row; контроль общих лимитов между станциями; конфликт возвращает 409/429 без гонки. Просроченные reservations освобождаются.
4. Один активный эфир на станцию; lease/fencing и partial unique. Рестарт сверяет DB и engine; не создаёт дубликат airtime.
5. Голос и дизлайк-комментарий транзакционны, голос уникален, изменение идемпотентно; feedback не переносится между версиями. Рейтинг пересчитывается из действующих голосов, ledger из событий.
6. Бизнес-события и исходящие публикации используют уникальный dedup_key. Внешний timeout с неопределённым исходом не считается безопасным для слепого повторения.
7. Отзыв прав и санкции проверяются снова перед воспроизведением; caches invalidated. История остаётся в рамках политики хранения, не выдаёт удалённый контент.
8. Owner bootstrap через безопасный config/one-time migration; минимум один защищённый Owner. Другие роли не могут менять его роль, блокировать или удалять.

## Индексы и запросы

Индексы: users(city_id, display_name search); styles(genre_id); tracks(owner_id); versions(track_id,version_no), (genre_id,style_id,approved_at), sha256; queues(station_id,status,queued_at), (owner via indexed FK); airings(station_id,started_at desc), (version_id,started_at); votes(version_id,value), voter; feedback(version_id,created_at), airing; chat_messages(chat_id,topic_id,sent_at); reports(status,created_at); notifications(user_id,read_at,created_at); project_posts(status,created_at desc); ledger(user_id,created_at); outbox(status,available_at). Для полнотекстового поиска — PostgreSQL trigram/FTS, выбрать после теста русского текста и псевдонимов. Cursor pagination для лент и истории, не загружать весь архив одним запросом.

Политика retention/удаления и бэкапов (Q08) согласуется до production. Не складывать аудио в БД/backup. Проверить миграции upgrade/downgrade на тестовой копии и восстановление с внешнего бэкапа.
