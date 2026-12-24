"""A flat allowlist for Owner Panel edits, with a complete JSONB snapshot per revision."""

import copy
from hashlib import sha256
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import text

from services.worker.artwork import IMAGE_LIMITS, MAX_IMAGE, PicturePolicy

# Unimplemented providers, product invariants and safety switches are not editable settings.
# Provider ceiling is independent of the Owner's file budget.
MAX_TELEGRAM_BYTES = 20_000_000
MAX_UPLOAD_BYTES = 24_000_000
MAX_DURATION_SECONDS = 480
WEIGHTS = [f"radio.rotation_weights_percent.{bucket}" for bucket in
           ("top", "under_rated", "recent", "library")]
IMAGE_RANGES = {
    "max_input_bytes": (32_000, MAX_IMAGE),
    **{f"{kind}_{name}": (minimum, maximum)
       for kind, (main, thumb) in IMAGE_LIMITS.items()
       for name, minimum, maximum in (
           ("pixels", 32, main[0]), ("bytes", 1024, main[1]),
           ("thumb_pixels", 16, thumb[0]), ("thumb_bytes", 1024, thumb[1]),
       )},
}
# Per-member anti-flood budgets. Revisions predating the community module use
# these values until the Owner changes them through the audited settings API.
COMMUNITY_LIMITS = {
    "daily_posts": 12, "daily_comments": 60, "daily_responses": 24,
    "daily_pair_credits": 1,
    "daily_help": 24, "daily_images": 40, "max_follows": 250,
}
# Keep the time boundaries of historical revisions. Only an explicit Owner
# change selects another local calendar. Rolling 24h anti-flood limits are separate.
TIME_ZONES = {
    "Europe/Kaliningrad": "Калининград", "Europe/Moscow": "Москва", "Europe/Samara": "Самара и Ижевск",
    "Asia/Yekaterinburg": "Екатеринбург", "Asia/Omsk": "Омск", "Asia/Krasnoyarsk": "Красноярск",
    "Asia/Irkutsk": "Иркутск", "Asia/Yakutsk": "Якутск", "Asia/Vladivostok": "Владивосток",
    "Asia/Magadan": "Магадан", "Asia/Kamchatka": "Петропавловск-Камчатский",
}
UPLOAD_ZONE = "Europe/Moscow"
CHART_ZONE = "Europe/Samara"
EDITABLE = {
    "uploads.time_zone": "Начало суток для лимита загрузок",
    "ratings.time_zone": "Часовой пояс чартов и истории отзывов",
    "community.daily_posts": "Публикации за 24 часа",
    "community.daily_comments": "Комментарии к публикациям за 24 часа",
    "community.daily_responses": "Отклики на коллаборации за 24 часа",
    "community.daily_pair_credits": "Подтверждения вклада между двумя участниками за 24 часа",
    "community.daily_help": "Предложения помощи за 24 часа",
    "community.daily_images": "Новые изображения за 24 часа",
    "community.max_follows": "Всего подписок в личной ленте",
    "membership.chat_ids.0": "ID первого сообщества",
    "membership.invite_urls.0": "Ссылка в первое сообщество",
    "membership.chat_ids.1": "ID второго сообщества",
    "membership.invite_urls.1": "Ссылка во второе сообщество",
    "uploads.daily_limit_per_user": "Загрузок в сутки",
    "uploads.queue_limit_per_user": "Мест в очереди на автора",
    "uploads.max_duration_seconds": "Длительность, с",
    "uploads.max_file_bytes": "Исходный MP3 с тегами, байт",
    "uploads.max_storage_bytes": "Итоговый MP3 для хранения, байт",
    "images.max_input_bytes": "Исходное изображение, байт",
    "images.avatar_pixels": "Сторона аватарки, пикселей",
    "images.avatar_bytes": "Размер аватарки, байт",
    "images.avatar_thumb_pixels": "Сторона миниатюры аватарки, пикселей",
    "images.avatar_thumb_bytes": "Размер миниатюры аватарки, байт",
    "images.cover_pixels": "Сторона обложки, пикселей",
    "images.cover_bytes": "Размер обложки, байт",
    "images.cover_thumb_pixels": "Сторона миниатюры обложки, пикселей",
    "images.cover_thumb_bytes": "Размер миниатюры обложки, байт",
    "images.profile_pixels": "Ширина обложки профиля, пикселей",
    "images.profile_bytes": "Размер обложки профиля, байт",
    "images.profile_thumb_pixels": "Ширина миниатюры обложки профиля, пикселей",
    "images.profile_thumb_bytes": "Размер миниатюры обложки профиля, байт",
    "images.project_pixels": "Длинная сторона изображения публикации, пикселей",
    "images.project_bytes": "Размер изображения публикации, байт",
    "images.project_thumb_pixels": "Длинная сторона миниатюры публикации, пикселей",
    "images.project_thumb_bytes": "Размер миниатюры публикации, байт",
    "radio.min_repeat_interval_hours": "Интервал повтора, ч",
    "radio.allow_repeat_when_insufficient_tracks": "Повтор при нехватке треков",
    "radio.premiere_priority": "Приоритет премьер",
    WEIGHTS[0]: "Лучшие, %",
    WEIGHTS[1]: "Мало оценок, %",
    WEIGHTS[2]: "Новые, %",
    WEIGHTS[3]: "Остальные, %",
    "moderation.mode": "Режим модерации",
    "moderation.initial_manual_approved_tracks": "Первых одобрений вручную",
    "ratings.wilson_z": "Коэффициент Вильсона",
    "ratings.chart_min_votes": "Порог голосов",
    "ratings.min_dislike_comment_chars": "Минимум символов в отзыве к лайку или дизлайку",
    "ratings.allow_vote_change_and_withdrawal": "Изменение и отзыв голоса",
    "reputation.useful_review_by_author": "Полезный отзыв по оценке автора",
    "reputation.useful_review_by_moderator": "Полезный отзыв по оценке модератора",
    "reputation.confirmed_collaboration": "Подтверждённая коллаборация",
    "reputation.confirmed_project_support": "Подтверждённая помощь",
    "reputation.spam_or_abuse": "Спам или оскорбление",
    "reputation.confirmed_copyright_violation": "Нарушение авторских прав",
    "notifications.premiere_notice_minutes": "Предупреждение о премьере, мин",
    "notifications.do_not_disturb_supported": "Не беспокоить",
    "feature_flags.ai_feedback_summary": "ИИ-сводка (вызовы отключены на стенде)",
    "feature_flags.artist_music": "Музыка в профилях артистов",
    "feature_flags.single_stream": "Один поток радио на аккаунт",
    "feature_flags.weighted_rotation": "Экспериментальная ротация Q07",
    "feature_flags.reputation_corrections": "Отмена ошибочных начислений владельцем",
    "feature_flags.experimental_rankings": "Экспериментальные рейтинги Q07",
}


def field(settings, path):
    if path.startswith("membership."):
        _, group, index = path.split(".")
        return settings["membership"][group], int(index)
    if path == "uploads.time_zone":
        settings["uploads"].setdefault("time_zone", UPLOAD_ZONE)
    if path == "ratings.time_zone":
        settings["ratings"].setdefault("time_zone", CHART_ZONE)
    if path == "feature_flags.artist_music":
        settings["feature_flags"].setdefault("artist_music", True)
    if path == "feature_flags.single_stream":
        settings["feature_flags"].setdefault("single_stream", False)
    if path == "feature_flags.reputation_corrections":
        settings["feature_flags"].setdefault("reputation_corrections", False)
    if path == "feature_flags.weighted_rotation":
        settings["feature_flags"].setdefault("weighted_rotation", False)
    if path == "feature_flags.experimental_rankings":
        settings["feature_flags"].setdefault("experimental_rankings", False)
    if path.startswith(("images.", "community.")):
        settings.setdefault(path.split(".", 1)[0], {})
    *parts, name = path.split(".")
    for part in parts:
        settings = settings[part]
    return settings, name


def community_limit(settings, key):
    return settings.get("community", {}).get(key, COMMUNITY_LIMITS[key])


def rotation_schema_ready(db):
    return db.scalar(text("""
        SELECT COALESCE(has_table_privilege(to_regclass('zrd_extensions.rotation_decisions'),
                                            'SELECT'), false)
           AND COALESCE(has_table_privilege(to_regclass('zrd_extensions.rotation_decisions'),
                                            'INSERT'), false)
    """))


def rankings_schema_ready(db):
    return db.scalar(text("""
        SELECT COALESCE(has_table_privilege(to_regclass('zrd_extensions.effective_reputation'),
                                            'SELECT'), false)
    """))


def snapshot(settings):
    values = {key: obj[name] for key in EDITABLE if not key.startswith(("images.", "community."))
              for obj, name in [field(settings, key)]}
    values.update({f"community.{key}": community_limit(settings, key) for key in COMMUNITY_LIMITS})
    values.update({f"images.{name}": value for name, value in image_values(settings).items()})
    return values


def image_values(settings):
    images = settings.get("images", {})
    return {name: images.get(name, default) for name, (_, default) in IMAGE_RANGES.items()}


def image_policy(settings, kind):
    values = image_values(settings)
    return PicturePolicy(values["max_input_bytes"],
                         (values[f"{kind}_pixels"], values[f"{kind}_bytes"]),
                         (values[f"{kind}_thumb_pixels"], values[f"{kind}_thumb_bytes"]))


def valid_invite(value):
    if type(value) is not str or len(value) > 256:
        return False
    if not value:
        return True
    match = re.fullmatch(
        r"https://t\.me/(?:\+(?![0-9]+$)[A-Za-z0-9_-]+|joinchat/[A-Za-z0-9_-]+|"
        r"([A-Za-z][A-Za-z0-9_]{4,31}))", value)
    reserved = {"joinchat", "share", "proxy", "socks", "login", "invoice", "addlist",
                "confirmphone", "setlanguage", "addstickers", "addemoji", "boost",
                "giftcode", "contact", "resolve", "web", "settings"}
    return match is not None and (match[1] or "").lower() not in reserved


def validate(settings):
    group = settings.get("membership", {})
    ids, urls = group.get("chat_ids"), group.get("invite_urls")
    if (type(ids) is not list or type(urls) is not list or len(ids) != 2 or len(urls) != 2
            or ids[0] == ids[1] or (urls[0] and urls[0] == urls[1])):
        raise HTTPException(422, "invalid_setting")
    values = snapshot(settings)
    for path, v in values.items():
        valid = True
        if path.startswith("membership.chat_ids."):
            valid = type(v) is int and -1_997_852_516_352 <= v < -1_000_000_000_000
        elif path.startswith("membership.invite_urls."):
            valid = valid_invite(v)
        elif path in ("ratings.time_zone", "uploads.time_zone"):
            valid = type(v) is str and v in TIME_ZONES
        elif path == "moderation.mode":
            valid = v in ("manual", "hybrid", "auto")
        elif path == "ratings.wilson_z":
            valid = type(v) in (float, int) and 0 < v <= 1e75 and math.isfinite(v)
        elif path.startswith("images."):
            low, high = IMAGE_RANGES[path.split(".", 1)[1]]
            valid = type(v) is int and low <= v <= high
        elif path in ("radio.allow_repeat_when_insufficient_tracks", "radio.premiere_priority",
                      "ratings.allow_vote_change_and_withdrawal",
                      "notifications.do_not_disturb_supported", "feature_flags.ai_feedback_summary",
                      "feature_flags.artist_music", "feature_flags.single_stream",
                      "feature_flags.weighted_rotation", "feature_flags.experimental_rankings",
                      "feature_flags.reputation_corrections"):
            valid = type(v) is bool
        elif type(v) is not int or abs(v) > 2**31 - 1:
            valid = False
        elif path in ("reputation.spam_or_abuse", "reputation.confirmed_copyright_violation"):
            valid = v <= 0
        elif path in WEIGHTS or path.startswith("reputation.") or path in (
            "radio.min_repeat_interval_hours", "notifications.premiere_notice_minutes",
        ):
            valid = v >= 0
        else:
            valid = v > 0
        if not valid:
            raise HTTPException(422, "invalid_setting")
    if sum(values[k] for k in WEIGHTS) != 100:
        raise HTTPException(422, "rotation_sum")
    for kind in IMAGE_LIMITS:
        policy = image_policy(settings, kind)
        if any(thumb > main for thumb, main in zip(policy.thumb, policy.main, strict=True)):
            raise HTTPException(422, "invalid_setting")
    uploads = settings["uploads"]
    if uploads["max_file_bytes"] > MAX_UPLOAD_BYTES:
        raise HTTPException(422, "upload_limit")
    if uploads["max_storage_bytes"] > MAX_TELEGRAM_BYTES:
        raise HTTPException(422, "storage_limit")
    if uploads["max_duration_seconds"] > MAX_DURATION_SECONDS:
        raise HTTPException(422, "duration_limit")
    if uploads["max_duration_seconds"] * uploads["bitrate_kbps"] * 125 > min(
        uploads["max_file_bytes"], uploads["max_storage_bytes"]
    ):
        raise HTTPException(422, "duration_size_conflict")


@dataclass(frozen=True, repr=False)
class InitialRoles:
    owner: int
    admin: int

    def __post_init__(self):
        if (self.owner == self.admin
                or any(type(uid) is not int or not 0 < uid < 2**52 for uid in (self.owner, self.admin))):
            raise ValueError("invalid closed access configuration")

    def consistent(self, db):
        # Serialize first sign-ins with startup. The immutable audit remembers a first admin
        # even after a later demotion, so changing configuration cannot issue a second grant.
        db.execute(text("SELECT pg_advisory_xact_lock(740051)"))
        conflict = db.scalar(text("""
            SELECT EXISTS (
                SELECT FROM users WHERE (role='owner') <> (telegram_id=:owner)
                UNION ALL
                SELECT FROM audit_log a JOIN users u ON a.target_id=u.id
                WHERE a.action='role.initial' AND (
                    (a.diff->'role'->>1='owner' AND u.telegram_id<>:owner)
                    OR (a.diff->'role'->>1='admin' AND u.telegram_id<>:admin)
                )
            )
        """), {"owner": self.owner, "admin": self.admin})
        return not conflict


def bootstrap(db, owner_id: int, defaults=Path("config/defaults.json"), *,
              initial_admin_id=None, verified_invites=None):
    if type(owner_id) is not int or not 0 < owner_id < 2**52:
        raise ValueError("invalid bootstrap ID")
    if initial_admin_id is not None:
        if not InitialRoles(owner_id, initial_admin_id).consistent(db):
            raise ValueError("initial roles mismatch")
    else:
        # Isolated fixtures and demo signers provision a synthetic Owner before login.
        db.execute(text("SELECT pg_advisory_xact_lock(740051)"))
        existing = db.scalar(text("SELECT telegram_id FROM users WHERE role='owner'"))
        if existing is None:
            db.execute(text("INSERT INTO users(telegram_id,role) VALUES (:id,'owner')"), {"id": owner_id})
        elif existing != owner_id:
            raise ValueError("owner mismatch")
    if db.scalar(text("SELECT current_id FROM config_head")) is not None:
        return
    settings = json.loads(defaults.read_text(encoding="utf-8"))
    if verified_invites is not None:
        settings["membership"]["invite_urls"] = list(verified_invites)
    validate(settings)
    db.execute(text("""
        WITH seed AS (
          INSERT INTO config_versions(revision,settings,change_reason)
          VALUES (1,CAST(:settings AS jsonb),'Исходная конфигурация v1.0') RETURNING id
        ) INSERT INTO config_head(current_id) SELECT id FROM seed
    """), {"settings": json.dumps(settings)})


def current(db, lock=False):
    query = "SELECT v.* FROM config_head h JOIN config_versions v ON v.id=h.current_id"
    if lock:
        # A separate statement after waiting observes the latest committed version.
        db.execute(text("SELECT singleton FROM config_head FOR UPDATE"))
    return db.execute(text(query)).mappings().one()


def revise(db, actor, request_id, expected, reason, *, patch=None, rollback=None,
           confirm_chats=None, confirm_links=None, beta_channel_binding=None):
    before = current(db)
    if expected != before.revision:
        raise HTTPException(409, "stale_revision")
    if not reason.strip() or "\x00" in reason:
        raise HTTPException(422, "reason_required")
    if "t.me/" in reason.lower():
        raise HTTPException(422, "invite_in_reason")
    if beta_channel_binding is not None:
        from .beta_channel_policy import beta_channel
        if patch is not None or rollback is not None:
            raise HTTPException(422, "invalid_setting")
        after = copy.deepcopy(before.settings)
        after["membership"]["beta_channel"] = beta_channel_binding
        try:
            if beta_channel(after["membership"]) is None:
                raise ValueError
        except ValueError:
            raise HTTPException(422, "invalid_setting") from None
        action = "config.beta_channel"
    elif rollback is not None:
        after = db.scalar(text("SELECT settings FROM config_versions WHERE revision=:r"),
                          {"r": rollback})
        if after is None:
            raise HTTPException(404, "revision_missing")
        after.setdefault("membership", copy.deepcopy(before.settings["membership"]))
        # A rollback to a single-limit revision restores its actual intake limit.
        # Never infer the larger new default from a historical 20 MB snapshot.
        uploads = after["uploads"]
        if "max_storage_bytes" not in uploads:
            uploads["max_storage_bytes"] = min(uploads["max_file_bytes"], MAX_TELEGRAM_BYTES)
            uploads["max_duration_seconds"] = min(uploads["max_duration_seconds"], MAX_DURATION_SECONDS)
        action = f"config.rollback.{rollback}"
    else:
        if not patch or patch.keys() - EDITABLE.keys():
            raise HTTPException(422, "unknown_setting")
        after = copy.deepcopy(before.settings)
        for key, v in patch.items():
            obj, name = field(after, key)
            obj[name] = v
        for i, old_id in enumerate(before.settings["membership"]["chat_ids"]):
            if old_id != after["membership"]["chat_ids"][i] and (
                f"membership.invite_urls.{i}" not in patch
            ):
                after["membership"]["invite_urls"][i] = ""
        action = "config.changed"
    validate(after)
    if after["feature_flags"].get("reputation_corrections", False) and not rankings_schema_ready(db):
        raise HTTPException(409, "corrections_disabled")
    if after["feature_flags"].get("weighted_rotation", False) and not rotation_schema_ready(db):
        raise HTTPException(503, "rotation_unavailable")
    if after["feature_flags"].get("experimental_rankings", False) and not rankings_schema_ready(db):
        raise HTTPException(503, "rankings_unavailable")
    if after["feature_flags"].get("single_stream", False):
        available = db.scalar(text("""
            SELECT COALESCE(bool_and(COALESCE(has_table_privilege(table_id, privilege),false)),false)
               AND COALESCE(has_column_privilege(to_regclass('zrd_extensions.stream_active'),
                                                 'until_at','UPDATE'), false)
            FROM (VALUES (to_regclass('zrd_extensions.stream_intents'),'SELECT'),
                         (to_regclass('zrd_extensions.stream_intents'),'INSERT'),
                         (to_regclass('zrd_extensions.stream_intents'),'DELETE'),
                         (to_regclass('zrd_extensions.stream_active'),'SELECT'),
                         (to_regclass('zrd_extensions.stream_active'),'INSERT'))
                  grants(table_id,privilege)
        """))
        if not available:
            raise HTTPException(503, "stream_lease_unavailable")
    old = snapshot(before.settings)
    diff = {k: [old[k], v] for k, v in snapshot(after).items() if old[k] != v}
    old_channel = before.settings["membership"].get("beta_channel")
    new_channel = after["membership"].get("beta_channel")
    if old_channel != new_channel:
        if beta_channel_binding is None:
            # General configuration rollback preserves the separately verified admission channel.
            if old_channel is None:
                after["membership"].pop("beta_channel", None)
            else:
                after["membership"]["beta_channel"] = old_channel
        else:
            diff["membership.beta_channel.chat_id"] = [
                old_channel.get("chat_id") if old_channel else None, new_channel["chat_id"]]
            diff["membership.beta_channel.sha256"] = [
                old_channel.get("sha256") if old_channel else None, new_channel["sha256"]]
    if not diff:
        raise HTTPException(422, "no_changes")
    chat_ids = after["membership"]["chat_ids"]
    if before.settings["membership"]["chat_ids"] != chat_ids:
        owner = db.scalar(text("SELECT telegram_id FROM users WHERE id=:id AND role='owner'"),
                          {"id": actor})
        if not owner or not confirm_chats:
            raise HTTPException(403, "forbidden")
        # A typo can lock the Owner out of all future launches. Verify even on rollback.
        confirm_chats(owner, tuple(chat_ids))
    urls = after["membership"]["invite_urls"]
    previous_membership = before.settings["membership"]
    if (previous_membership["chat_ids"] != chat_ids or previous_membership["invite_urls"] != urls):
        if any(urls):
            if not confirm_links:
                raise HTTPException(503, "invite_unverified")
            confirm_links(tuple(chat_ids), tuple(urls))
        if urls[0]:
            after["membership"]["primary_invite_sha256"] = sha256(urls[0].encode()).hexdigest()
        else:
            after["membership"].pop("primary_invite_sha256", None)
    if current(db, lock=True).revision != expected:
        raise HTTPException(409, "stale_revision")
    audit_diff = {
        k: [("ссылка задана" if v else "нет ссылки") for v in pair]
        if k.startswith("membership.invite_urls.") else pair for k, pair in diff.items()
    }
    args = dict(actor=actor, previous=before.id, rev=expected + 1, data=json.dumps(after),
                reason=reason.strip(), action=action, diff=json.dumps(audit_diff), request=request_id)
    args["target"] = db.scalar(text("""
        INSERT INTO config_versions(revision,settings,created_by,previous_id,change_reason)
        VALUES (:rev,CAST(:data AS jsonb),:actor,:previous,:reason) RETURNING id
    """), args)
    db.execute(text("UPDATE config_head SET current_id=:target"), args)
    db.execute(text("""
        INSERT INTO audit_log(actor_id,action,target_id,diff,reason,request_id)
        VALUES (:actor,:action,:target,CAST(:diff AS jsonb),:reason,:request)
    """), args)
    return {"revision": expected + 1, "diff": diff}
