"""P0 transport and independent P1 endpoints. Never accepts unsigned identity data."""

import re
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from uuid import UUID, uuid4

import anyio
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteError

from services.bot.membership import (
    InviteMismatch, MembershipClient, MembershipUnavailable, membership_phase,
)
from services.worker.audio import AudioError, inspect_upload

from . import ai_labels, city_ops, city_search, moments, feedback_archive, projects
from .access import allowed
from .beta_channel_policy import beta_check_args
from .beta_invite import attach as attach_beta_invite
from .beta_invite_trial import InviteTrial
from .beta_join_target import attach as attach_beta_join_target
from .auth import authenticate, digest
from .feedback import attach_feedback
from .listen import attach_listener
from .uploads import attach_uploads
from .membership_observation import EntryObservations
from .membership import FirstLogin, Recheck, require_entry, reserve, verify
from .music import attach_music
from .personnel import attach
from .preview import attach_audio
from .retag import attach as attach_retag
from .settings import EDITABLE, TIME_ZONES, InitialRoles, current, revise, snapshot
from .testers import admitted, attach_testers, group_beta, profile
from . import (charts, community, forum, insights, label, notifications, player_preferences, profession, reports,
               reputation, selection, studio, studio_ops)


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Launch(Payload):
    init_data: str = Field(max_length=16384)


class City(Payload):
    city_id: UUID


class Change(Payload):
    expected_revision: int = Field(strict=True, gt=0, lt=2**63)
    reason: str = Field(min_length=1, max_length=400)


class Patch(Change):
    patch: dict[str, object]


class Rollback(Change):
    revision: int = Field(strict=True, gt=0, lt=2**63)


class LaunchLimit:
    """Single process only. Do not retain client IPs, trust proxy headers or infer city."""

    def __init__(self):
        self.windows = defaultdict(deque)
        self.lock = threading.Lock()

    def check(self, key):
        now = time.monotonic()
        with self.lock:
            if len(self.windows) >= 4096:
                self.windows = defaultdict(deque, {k: v for k, v in self.windows.items()
                                                   if v and v[-1] > now - 60})
                if key not in self.windows and len(self.windows) >= 4096:
                    raise HTTPException(429, "slow_down")
            window = self.windows[key]
            while window and window[0] <= now - 60:
                window.popleft()
            if len(window) >= 30:
                raise HTTPException(429, "slow_down")
            window.append(now)


MESSAGES = {
    "invalid_session": "Откройте приложение заново в Telegram.",
    "invalid_launch": "Данные входа недействительны или уже использованы.",
    "membership_required": "Проверьте обязательную подписку для доступа к эфиру.",
    "membership_unavailable": "Проверка подписки временно недоступна.",
    "city_required": "Сначала выберите населённый пункт.",
    "profile_required": "Сначала сохраните карточку слушателя или специалиста.",
    "professional_profile_required": "Сначала заполните и опубликуйте профессиональную карточку.",
    "invalid_profession": "Выберите направление из каталога специалистов.",
    "forbidden": "Недостаточно прав.",
    "invalid_telegram_id": "Укажите числовой Telegram ID пользователя.",
    "tester_protected": "Основные участники не входят в список дополнительных тестировщиков.",
    "tester_exists": "Участник уже допущен к тестированию.",
    "tester_not_found": "Участника нет в списке тестировщиков.",
    "group_unavailable": "Проверьте привязку сообщества перед изменением режима.",
    "channel_lookup_failed": "Telegram не подтвердил доступ бота к каналу подписки.",
    "channel_type_mismatch": "Telegram вернул другой тип сообщества для канала подписки.",
    "channel_bot_not_admin": "У бота нет статуса администратора канала подписки.",
    "invalid_setting": "Проверьте тип и диапазон значений.",
    "check_communities": "Проверьте оба ID и статус администратора у бота. Повторите при доступности Telegram.",
    "owner_not_member": "Сначала вступите в оба сообщества с аккаунта владельца.",
    "invite_unverified": "Telegram не подтвердил соответствие ссылок и ID. Изменения не сохранены.",
    "invite_mismatch": "Telegram вернул другой ID. Остановите настройку и сообщите владельцу.",
    "invite_in_reason": "Уберите ссылку из причины изменения. Причина хранится в журнале.",
    "moderated_material": "Материал скрыт модерацией. Откройте решения в личном кабинете.",
    "stale_revision": "Настройки изменились. Обновите страницу перед повтором.",
    "rotation_sum": "Сумма долей ротации должна быть равна 100%.",
    "storage_too_large": "После обработки трек не помещается в хранилище.",
    "invalid_metadata": "Проверьте поля композиции.",
    "upload_limit": "Максимальный размер исходного MP3 — 24 МБ.",
    "duration_limit": "Максимальная продолжительность — 8 минут.",
    "rights_required": "Подтвердите права на музыку и её трансляцию.",
    "duplicate_audio": "Такая аудиозапись уже принята или проверяется.",
    "upload_quota": "Дневной лимит загрузок исчерпан.",
    "queue_full": "Дождитесь свободного места в очереди артиста.",
    "upload_uncertain": "Доставка не подтверждена. Проверьте канал перед повтором.",
    "fingerprint_unavailable": "Не удалось получить аудиоотпечаток.",
    "audio_changed": "Целостность звуковых данных не подтверждена.",
    "storage_limit": "Превышен размер файла, допустимый для хранилища.",
    "duration_size_conflict": "Файл указанной длительности не поместится в этот размер.",
    "reason_required": "Укажите причину изменения.",
    "no_changes": "Нет изменений.",
    "slow_down": "Слишком много попыток. Попробуйте через минуту.",
    "too_large": "Размер файла превышает лимит.",
    "too_long": "Превышена длительность.",
    "invalid_format": "Нужен файл MP3.",
    "corrupt_audio": "Файл повреждён или обрезан.",
    "wrong_bitrate": "Нужен MP3 с постоянным битрейтом 320 кбит/с.",
    "wrong_sample_rate": "Допустимая частота дискретизации — 44,1 или 48 кГц.",
    "wrong_channels": "Нужен стереофайл.",
    "media_unavailable": "Проверка аудио временно недоступна.",
    "cache_full": "Временное хранилище заполнено.",
}


def create_app(engine, bot_token, origin, *, local_proxy=False, feedback_snapshot=None,
               membership_client=None, closed_ids=None, initial_roles=None, main_group=None):
    if not bot_token or not origin:
        raise ValueError("configuration missing")
    first_login = None
    if initial_roles is not None:
        if not isinstance(initial_roles, InitialRoles) or closed_ids is not None:
            raise ValueError("invalid closed access configuration")
        closed_ids = frozenset((initial_roles.owner, initial_roles.admin))
        first_login = FirstLogin(initial_roles, bot_token, main_group=main_group)
    elif closed_ids is not None:
        ids = tuple(closed_ids)
        if (len(ids) != 2 or any(type(uid) is not int or not 0 < uid < 2**52 for uid in ids)
                or ids[0] == ids[1]):
            raise ValueError("invalid closed access configuration")
        closed_ids = frozenset(ids)
    app = FastAPI(docs_url=None, redoc_url=None)
    api = APIRouter(prefix="/api/v1")
    limiter = LaunchLimit()
    verifier = MembershipClient(bot_token) if membership_client is None else membership_client
    workers = threading.BoundedSemaphore(2)
    observations = EntryObservations() if local_proxy and first_login and main_group else None
    invite_trial = InviteTrial(observations, verifier, bot_token) if observations is not None else None

    def error(request, status, code):
        return JSONResponse({"error": {
            "code": code, "message": MESSAGES.get(code, "Не удалось выполнить запрос."),
            "request_id": str(request.state.rid)
        }}, status_code=status)

    @app.middleware("http")
    async def protect(request, call_next):
        request.state.rid = uuid4()
        if request.headers.get("origin", origin) != origin:
            return error(request, 403, "forbidden")
        if (request.url.path.startswith("/api/") and request.method in ("PATCH", "POST", "PUT")
                and request.url.path != "/api/v1/admin/probe/audio"
                and not (request.method == "PUT" and request.url.path in
                         ("/api/v1/studio/images/avatar", "/api/v1/studio/images/cover",
                          "/api/v1/studio/images/profile", "/api/v1/studio/images/project"))
                and not (request.method == "PUT" and re.fullmatch(
                    r"/api/v1/uploads/[0-9a-fA-F-]{36}/audio", request.url.path))):
            # JSON calls must be bounded before framework parsing and validation.
            size = request.headers.get("content-length", "")
            if not size.isdecimal() or len(size) > 6 or int(size) > 32768:
                return error(request, 413, "too_large")
            if len(await request.body()) > 32768:
                return error(request, 413, "too_large")
        response = await call_next(request)
        response.headers["X-Request-ID"] = str(request.state.rid)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' https://telegram.org; "
            "base-uri 'none'; form-action 'self'; object-src 'none'; media-src 'self' blob:; "
            "img-src 'self' https: data: blob:"
        )
        return response

    @app.exception_handler(StarletteError)
    async def http_error(request, exc):
        return error(request, exc.status_code, exc.detail)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return error(request, 422, "invalid_body")

    def connection():
        with engine.begin() as db:
            yield db

    def session(request: Request, db=Depends(connection)):
        header = request.headers.get("authorization", "")
        if not header.startswith("Bearer ") or len(header) > 150:
            raise HTTPException(401, "invalid_session")
        user = db.execute(text("""
            SELECT u.id, u.city_id, u.role, u.telegram_id, s.digest
            FROM sessions s JOIN users u ON u.id=s.user_id
            WHERE s.digest=:hash AND s.expires_at>now() AND s.membership_verified FOR SHARE OF u
        """), {"hash": digest(header[7:])}).mappings().first()
        if user is None or not admitted(db, user.telegram_id, closed_ids, first_login):
            raise HTTPException(401, "invalid_session")
        if not db.scalar(text(
            "SELECT true FROM sessions WHERE digest=:d AND expires_at>clock_timestamp()"
        ), {"d": user.digest}):
            raise HTTPException(401, "invalid_session")
        return user

    def owner(user=Depends(session)):
        if user.city_id is None:
            raise HTTPException(403, "city_required")
        if not allowed(user.role, "config"):
            raise HTTPException(403, "forbidden")
        return user

    def listener(user=Depends(session), db=Depends(connection)):
        if not user.city_id and not group_beta(db, first_login):
            raise HTTPException(403, "city_required")
        return user

    @api.post("/auth/telegram")
    def launch(body: Launch, request: Request, response: Response):
        if observations is not None:
            with observations.track(request.state.rid, "launch"):
                return launch_telegram(body, request, response)
        return launch_telegram(body, request, response)

    def launch_telegram(body, request, response):
        # The staging Nginx replaces this header. No public backend port.
        client = request.client.host if request.client else "unknown"
        if local_proxy:
            client = request.headers.get("x-real-ip", client)
        limiter.check(digest(client))
        membership_phase(phase="launch_signature")
        try:
            identity = authenticate(body.init_data, bot_token)
        except (ValueError, UnicodeError):
            raise HTTPException(401, "invalid_launch") from None
        # Only the HMAC-verified identity can enter the closed test. Do not reveal invite links
        # or contact the membership provider for other signed Telegram users.
        membership_phase(phase="admission")
        with engine.begin() as db:
            require_entry(db, identity.telegram_id, closed_ids, first_login, reserve=True)
            db.execute(text("DELETE FROM replay_guard WHERE expires_at<=now()"))
            db.execute(text("DELETE FROM sessions WHERE expires_at<=now()"))
            recorded = db.scalar(text("""
                INSERT INTO replay_guard VALUES (:digest,to_timestamp(:expiry))
                ON CONFLICT DO NOTHING RETURNING true
            """), {"digest": identity.replay_id, "expiry": identity.valid_until})
            if not recorded:
                raise HTTPException(401, "invalid_launch")
            handle = reserve(db, identity, first_login)
        result = verify(engine, verifier, handle, response, closed_ids=closed_ids,
                        first_login=first_login, request_id=request.state.rid)
        observe_entry(result, recheck=False)
        return result

    def observe_entry(result, *, recheck):
        # Volatile rollout evidence only. No identities, checks, tokens or request bodies.
        report = getattr(app.state, "rollout", None)
        if report is not None:
            if result.get("membership_state") == "missing":
                report["missing_seen"] = True
            if result.get("me", {}).get("role") == "user":
                report["user_rechecked" if recheck else "user_login"] = True

    @api.post("/auth/membership")
    def membership(body: Recheck, request: Request, response: Response):
        if observations is not None:
            with observations.track(request.state.rid, "recheck"):
                return recheck_membership(body, request, response)
        return recheck_membership(body, request, response)

    def recheck_membership(body, request, response):
        limiter.check("check-" + digest(body.check_token))
        result = verify(engine, verifier, body.check_token, response, closed_ids=closed_ids,
                        first_login=first_login, request_id=request.state.rid)
        observe_entry(result, recheck=True)
        return result

    def radio_user(request: Request, db):
        cookie = request.cookies.get("__Secure-zrd-radio", "")
        if len(cookie) != 43:
            raise HTTPException(401, "invalid_session")
        user = db.execute(text("""
            SELECT u.id,u.telegram_id,u.city_id,u.role FROM sessions s JOIN users u ON u.id=s.user_id
            WHERE s.radio_digest=:digest AND s.membership_verified
              AND s.expires_at>clock_timestamp()
        """), {"digest": digest(cookie)}).first()
        if (user is None or not admitted(db, user.telegram_id, closed_ids, first_login)
                or not user.city_id and not group_beta(db, first_login)):
            raise HTTPException(401, "invalid_session")
        # Relay checks the session during playback. Share the profile read only
        # inside this request and re-read on the next membership refresh.
        identity = (user.id, user.city_id)
        if getattr(request.state,"card_checked_for",None) != identity:
            profession.require_card(db,user)
            request.state.card_checked_for = identity
        request.state.ordinary_listener = user.role == "user"
        return user.telegram_id

    def checked_listener(request: Request, refresh: bool, identify=radio_user):
        from .beta_channel_policy import beta_check_args
        from .stream_lease import enabled as single_stream_enabled

        if refresh:
            request.state.card_checked_for = None

        def audience(db):
            settings = current(db).settings
            request.state.stream_lease_enabled = single_stream_enabled(settings)
            policy = settings["membership"]
            if not first_login or first_login.main_group is None:
                if "beta_channel" in policy:
                    raise HTTPException(503, "membership_unavailable")
                return None
            try:
                return beta_check_args(policy, first_login.main_group)
            except ValueError:
                if "beta_channel" in policy:
                    raise HTTPException(503, "membership_unavailable") from None
                raise HTTPException(403, "membership_required") from None

        # A cookie is not evidence that the listener still belongs to the audience.
        # Release the DB connection before asking Telegram, then check for revocation.
        with engine.connect() as db:
            uid = identify(request, db)
            target = audience(db)
            if target is None or (not refresh and getattr(request.state, "radio_audience", None) == target):
                return uid
        try:
            member = verifier.check_first(uid, target[0])
        except MembershipUnavailable:
            member = None
        with engine.begin() as db:
            if member is False:
                # Do not revoke on a Telegram answer for a policy that was replaced in flight.
                db.execute(text("SELECT singleton FROM config_head FOR SHARE"))
            if identify(request, db) != uid or audience(db) != target:
                raise HTTPException(401, "invalid_session")
            if target[1] is not None and type(member) is bool:
                from .directory import record_membership
                record_membership(db, uid, member)
            if member is False:
                db.execute(text("""
                    DELETE FROM sessions WHERE user_id=(
                        SELECT id FROM users WHERE telegram_id=:uid
                    )
                """), {"uid": uid})
        if member is False:
            if observations is not None:
                observations.radio(uid, "radio_revoked")
            raise HTTPException(403, "membership_required")
        if member is not True:
            raise HTTPException(503, "membership_unavailable")
        request.state.radio_audience = target
        return uid

    @api.get("/radio/access")
    def radio_access(request: Request):
        checked_listener(request, True)
        return Response(status_code=204)

    @api.post("/auth/logout")
    def logout(user=Depends(session), db=Depends(connection)):
        db.execute(text("DELETE FROM sessions WHERE digest=:d"), {"d": user.digest})
        return {"revoked": True}

    @api.get("/me")
    def me(user=Depends(session), db=Depends(connection)):
        return profile(db, user, first_login)

    @api.get("/cities")
    def cities(q: str = "", cursor: UUID | None = None, user=Depends(session), db=Depends(connection)):
        return city_search.search(db,q,cursor) | {
            "manual_allowed":bool(closed_ids), "gar_release":city_search.gar_release(db)
        }

    @api.patch("/me")
    def set_city(body: City, user=Depends(session), db=Depends(connection)):
        row = city_search.select_city(db, user.id, body.city_id)
        return profile(db, row, first_login)

    @api.get("/admin/config")
    def config(user=Depends(owner), db=Depends(connection)):
        row = current(db)
        return {"revision": row.revision, "values": snapshot(row.settings), "labels": EDITABLE,
                "time_zones": TIME_ZONES}

    @api.get("/admin/config/history")
    def history(user=Depends(owner), db=Depends(connection)):
        rows = db.execute(text("""
            SELECT v.revision,v.change_reason,v.created_at,coalesce(a.diff,'{}') AS diff
            FROM config_versions v LEFT JOIN audit_log a ON a.target_id=v.id
            ORDER BY v.revision DESC
        """)).mappings()
        return {"items": [dict(row) for row in rows]}

    def confirm_chats(uid, chat_ids):
        try:
            result = verifier.check(uid, chat_ids)
        except MembershipUnavailable:
            raise HTTPException(503, "check_communities") from None
        if not (isinstance(result, tuple) and len(result) == 2 and all(v is True for v in result)):
            raise HTTPException(422, "owner_not_member")

    def confirm_links(chat_ids, urls):
        try:
            if verifier.verify_links(chat_ids, urls) is True:
                return
        except InviteMismatch:
            raise HTTPException(422, "invite_mismatch") from None
        except MembershipUnavailable:
            pass
        raise HTTPException(503, "invite_unverified")

    def change_config(db, user, request, body, **change):
        result = revise(db, user.id, request.state.rid, body.expected_revision,
                        body.reason, **change, confirm_chats=confirm_chats, confirm_links=confirm_links)
        # A settings rollback cannot transfer an existing approval to a different group.
        if (first_login and db.scalar(text("SELECT chat_id IS NOT NULL FROM beta_access"))
                and not group_beta(db, first_login)):
            raise HTTPException(409, "group_unavailable")
        return result

    @api.patch("/admin/config")
    def update(body: Patch, request: Request, user=Depends(owner), db=Depends(connection)):
        return change_config(db, user, request, body, patch=body.patch)

    @api.post("/admin/config/rollback")
    def rollback(body: Rollback, request: Request, user=Depends(owner), db=Depends(connection)):
        return change_config(db, user, request, body, rollback=body.revision)

    @api.put("/admin/probe/audio")
    def probe(request: Request, user=Depends(owner), db=Depends(connection)):
        """Synthetic owner diagnostics only. No publication, storage or moderation."""
        row = current(db)
        limits = row.settings["uploads"]
        if request.headers.get("content-type") != "audio/mpeg":
            raise HTTPException(415, "invalid_format")
        size = request.headers.get("content-length")
        if size and (not size.isdecimal() or len(size) > 10 or int(size) > limits["max_file_bytes"]):
            raise HTTPException(413, "too_large")
        if not workers.acquire(blocking=False):
            raise HTTPException(429, "slow_down")

        def chunks():
            stream = request.stream()
            while True:
                block = anyio.from_thread.run(stream.__anext__)
                if not block:
                    return
                yield block

        try:
            with inspect_upload(chunks(), limits) as audio:
                return dict(sha256=audio.sha256, size_bytes=audio.size_bytes,
                            duration_seconds=audio.duration_seconds, revision=row.revision,
                            fingerprint_available=bool(audio.fingerprint),
                            bitrate_kbps=audio.bitrate_kbps, sample_rate=audio.sample_rate,
                            channels=audio.channels, moderation="pending", storage="pending")
        except AudioError as exc:
            status = {"too_large": 413, "invalid_format": 415,
                      "cache_full": 503, "media_unavailable": 503}.get(exc.code, 422)
            raise HTTPException(status, exc.code) from None
        finally:
            workers.release()

    @api.get("/health")
    def health(request: Request, db=Depends(connection)):
        config = current(db)
        result = {"configuration": config.revision}
        rollout = getattr(app.state, "rollout", None)
        # Only the published loopback port on the VPS. Nginx always replaces Host.
        if (request.headers.get("host") in ("127.0.0.1:18781", "127.0.0.1:18782")
                and not any(key in request.headers for key in
                            ("x-forwarded-for", "x-real-ip", "x-forwarded-proto", "forwarded"))):
            if studio.active(db):
                result["studio"] = {"dictionary_revision": studio.vocabulary(db)["revision"],
                                    "versions": studio.versions_enabled(db)}
                result["studio"]["extensions"] = studio_ops.installed(db)
                if "readers24" in result["studio"]["extensions"]:
                    from .publication_read import CONTRACT
                    result["studio"]["publication_contract"] = CONTRACT
                if observations is not None and not result["studio"]["extensions"]:
                    return JSONResponse(result, status_code=503)
                # The slot manager probes this endpoint before switching live traffic.
                if observations is not None and group_beta(db, first_login):
                    try:
                        _, channel = beta_check_args(config.settings["membership"], main_group)
                    except (ValueError, KeyError, TypeError, IndexError):
                        channel = None
                    if channel is None:
                        return JSONResponse(result, status_code=503)
                    result["studio"]["subscription_channel"] = channel.chat_id
            if rollout is not None:
                result["rollout"] = rollout
        if rollout is not None and not rollout["ready"]:
            return JSONResponse(result, status_code=503)
        return result

    @app.get("/_maintenance/publication-reader", include_in_schema=False)
    async def reader_contract(request: Request):
        from .publication_read import CONTRACT, INSTANCE, SLOTS
        if (request.headers.get("host") not in SLOTS or any(h in request.headers for h in
                ("forwarded","x-forwarded-for","x-real-ip","x-forwarded-proto"))):
            raise HTTPException(404, "not_found")
        # No pool checkout. Even if both API pools are waiting for the peer, this probe can finish.
        return {"instance": INSTANCE, "contract": CONTRACT, "ai": True}

    @api.get("/radio/on-air")
    def broadcasts(user=Depends(listener), db=Depends(connection)):
        rows = db.execute(text("""
          SELECT * FROM (
            SELECT p.*, ends_at>clock_timestamp() AS live,
                   row_number() OVER (PARTITION BY station_id ORDER BY created_at DESC,
                                     playback_session_id DESC) AS rn
              FROM playback_sessions p WHERE created_at<=clock_timestamp()
          ) q WHERE rn<=60 ORDER BY station_id, rn
        """))
        rows = list(rows)
        labels = ai_labels.info(db, (row.track_version_id for row in rows))
        stations = {}
        for row in rows:
            item = {"sequence": row.sequence, "airing_id": row.playback_session_id.hex,
                    "version_id": row.track_version_id, **labels.get(row.track_version_id, {})}
            if row.rn == 1:
                stations[row.station_id] = {"state": "unavailable", "history": []}
                if row.live:
                    stations[row.station_id].update(
                        **item, state="live", server_start_at=row.created_at,
                        duration_seconds=(row.ends_at-row.created_at).total_seconds())
            stations[row.station_id]["history"].append(item)
        return stations

    attach_listener(app, api, connection, listener, checked_listener, engine, observations=observations)
    artwork = studio.Artwork(bot_token)
    app.state.studio_artwork = artwork
    attach_uploads(api, connection, session, bot_token, workers, closed_ids, artwork,
                   require_pair=observations is not None)
    studio.attach(api, connection, session, artwork)
    attach_retag(api, connection, session, bot_token, artwork)
    ai_labels.attach(api, connection, session, require_pair=observations is not None)
    moments.attach(api, connection, session, bot_token, operator_app=app if observations else None)
    feedback_archive.attach(api,connection,session)
    projects.attach(api,connection,session)
    notifications.attach(api, connection, session)
    community.attach(api, connection, session)
    charts.attach(api, connection, session)
    forum.attach(api, connection, session)
    player_preferences.attach(api, connection, listener)
    insights.attach(api, connection, session)
    reports.attach(api, connection, session)
    from . import materials
    materials.attach(api, connection, session)
    reputation.attach(api, connection, session)
    label.attach(api, connection, session)
    selection.attach(api, connection, listener, bot_token, checked_listener, engine)
    attach(api, connection, session)
    if initial_roles is not None:
        attach_testers(api, connection, owner, first_login)
    attach_feedback(api, connection, session, snapshot=feedback_snapshot)
    def check_preview(request):
        # The radio cookie is scoped to the radio endpoints. Previews have a signed-in
        # bearer session and must re-check exactly the account in that session.
        def identify(req, db):
            user = session(req, db)
            profession.require_card(db,user)
            return user.telegram_id
        return checked_listener(request, True, identify)

    attach_audio(api, connection, session, bot_token, check_preview)
    attach_music(api, connection, session)
    if observations is not None:
        observations.attach(app, connection, verifier)
        invite_trial.attach(app, connection, initial_roles)
        studio_ops.attach(app, connection, initial_roles)
        city_ops.attach(app, connection)
    if local_proxy:
        attach_beta_invite(app, connection, initial_roles, main_group)
        attach_beta_join_target(app, connection, initial_roles, main_group, bot_token)
    app.include_router(api)
    return app


def mount_web(app):
    app.mount("/", StaticFiles(directory=Path("apps/web/dist"), html=True))
