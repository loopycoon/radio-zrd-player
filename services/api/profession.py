"""Published professional profiles and a moderated vocabulary shared with the directory."""
from uuid import UUID
from typing import Literal
import re

from fastapi import Depends, HTTPException, Request
from pydantic import Field
from sqlalchemy import text

from .studio import Fields, audit
from .access import allowed

TABLE = "zrd_extensions.profession_suggestions"
# Shared with PostgreSQL (a C locale cannot case-fold Cyrillic). Only check
# professional labels, never account names, artist names or music titles.
RETIRED = re.compile(
    r"(^|[^a-zа-яё0-9])((d[ .-]?j|deejay)(s|[ -]?ing)?|turntablis(ts?|m)|"
    r"ди[ ‑–-]?дже[йияею][а-яё]*|т[её]рнтейбли[ст][а-яё]*)($|[^a-zа-яё0-9])", re.I
)


def active_labels(values):
    return [label for label in values if not RETIRED.search(label)]


def role_label(value):
    if RETIRED.search(value):
        raise ValueError("invalid_profession")
    return value


TITLES = """
Артист|artist performer
Музыкант|musician
Вокалист|vocalist|вокалистка|singer
Бэк-вокалист|backing vocalist
Рэп-исполнитель|rapper|рэпер
Исполнитель|performer
MC|эмси
Диктор|narrator
Актёр озвучивания|voice actor
Сессионный музыкант|session musician
Гитарист|guitarist
Басист|bassist
Барабанщик|drummer
Перкуссионист|percussionist
Пианист|pianist
Клавишник|keyboardist
Скрипач|violinist
Виолончелист|cellist
Саксофонист|saxophonist
Духовые инструменты|wind instruments
Народные инструменты|folk instruments
Мультиинструменталист|multi-instrumentalist
Композитор|composer|автор музыки
Автор текста|lyricist|автор слов
Сонграйтер|songwriter
Гострайтер|ghostwriter
Автор вокальных мелодий|topliner
Аранжировщик|arranger
Битмейкер|beatmaker
Музыкальный продюсер|producer|продюсер
Саунд-продюсер|sound producer
Гост-продюсер|ghost producer
Ремиксер|remixer
Саунд-дизайнер|sound designer
Создатель семплов и пресетов|sample maker|presets
Оркестровщик|orchestrator
Композитор для кино и игр|game composer|film composer
Звукорежиссёр|sound engineer|звукоинженер|аудиоинженер|audio engineer
Студийный звукорежиссёр|studio engineer
Концертный звукорежиссёр|live sound engineer
Инженер записи|recording engineer
Инженер сведения|mix engineer|mixing|сведение
Инженер мастеринга|mastering engineer|мастеринг
Аналоговый мастеринг|analog mastering
Подготовка к винилу|vinyl mastering
Тюнинг вокала|vocal tuning
Реставрация аудио|audio restoration
Очистка записи|audio cleanup
Обработка подкастов|podcast editor
Акустика|acoustics
Студия звукозаписи|recording studio
Дизайнер обложек|cover designer
Графический дизайнер|graphic designer
Иллюстратор|illustrator
Художник|artist
Фотограф|photographer
Видеограф|videographer
Клипмейкер|music video director
Монтажёр|video editor
Моушн-дизайнер|motion designer
3D-художник|3D artist
Аниматор|animator
Музыкальная визуализация|visualizer
Менеджер артиста|artist manager
Продюсер проекта|project producer
Маркетолог|marketing
PR-менеджер|public relations
SMM-специалист|social media
Таргетолог|targeting
Контент-менеджер|content manager
Копирайтер|copywriter
Музыкальный журналист|music journalist
Обозреватель|reviewer
Плейлист-куратор|playlist curator
Радиоведущий|radio host
Музыкальный редактор|music editor
A&R-менеджер|artists and repertoire
Представитель лейбла|label representative
Дистрибьютор|distributor
Музыкальный издатель|music publisher
Специалист по авторским правам|copyright
Организатор мероприятий|event manager
Промоутер|promoter
Концертный директор|tour manager
Преподаватель вокала|vocal coach
Преподаватель музыкальных инструментов|music teacher
Преподаватель теории|music theory
Наставник по продакшену|production mentor
Наставник по сведению|mixing mentor
Наставник по мастерингу|mastering mentor
Специалист по FL Studio|fruity loops
Специалист по Ableton Live|ableton
Специалист по Logic Pro|logic
Специалист по Cubase|steinberg
Специалист по DAW|digital audio workstation
Студийное оборудование|studio equipment
Специалист MIDI|midi
Разработчик аудиоплагинов|audio plugin developer
Другое|other
"""
BASE = [s.split("|") for s in TITLES.strip().splitlines()]


def installed(db):
    return db.scalar(text("SELECT to_regclass('zrd_extensions.profession_suggestions') IS NOT NULL"))


def normalized(v):
    return " ".join(v.casefold().replace("ё","е").split())


def is_specialty(value):
    return normalized(value) not in {"слушатель", "слушательница", "listener"} and not RETIRED.search(value)


def vocabulary(db):
    extra = db.execute(text(f"""
        SELECT title,aliases FROM {TABLE} WHERE status='approved' ORDER BY title
    """)) if installed(db) else []
    return [*BASE,*[[r.title,*active_labels(r.aliases)] for r in extra if is_specialty(r.title)]]


def expand(db, terms):
    matches = set()
    choices = vocabulary(db) if terms else []
    for term in terms:
        key = normalized(term)
        if key and not RETIRED.search(key):
            matches.add(key)
            for record in choices:
                if any(key in normalized(alias) for alias in record):
                    matches.update(normalized(alias) for alias in record)
    return sorted(matches)


def status(db, uid):
    if not installed(db):
        return {"active":True,"name":None,"specialties":[]}
    info = db.execute(text("""
        SELECT a.name,p.published,d.info FROM artist_profiles a
        LEFT JOIN zrd_extensions.artist_pages p ON p.user_id=a.user_id
        LEFT JOIN zrd_extensions.artist_details d ON d.user_id=a.user_id
        WHERE a.user_id=:uid
    """),{"uid":uid}).first()
    name = (info.name or "").strip() if info else ""
    data = (info.published or info.info or {}) if info else {}
    roles = [role for role in data.get("specialties",[]) if is_specialty(role)]
    complete = bool(name and (roles or data.get("genres")) and (roles or not data.get("specialties")))
    return {"active":complete,"name":name or None,"specialties":roles}


def require_profile(db, uid):
    if not status(db,uid)["active"]:
        raise HTTPException(403, "professional_profile_required")


def card_ready(db, user):
    """None preserves the contract of releases predating the professional catalogue."""
    if not installed(db):
        return None
    if not user.city_id:
        return False
    # Reading Telegram identity and opening either editor do not create a card.
    if db.scalar(text("SELECT true FROM zrd_extensions.listener_profiles WHERE user_id=:id"),
                 {"id": user.id}):
        return True
    return status(db, user.id)["active"]


def require_card(db, user):
    if card_ready(db,user) is False:
        raise HTTPException(403, "profile_required" if user.city_id else "city_required")


class Suggestion(Fields):
    title: str = Field(min_length=2, max_length=80)


class Decision(Fields):
    status: Literal["approved","rejected"]
    reason: str = Field(min_length=2,max_length=500)


def cabinet(db, uid):
    info = status(db,uid)
    # Existing music can predate the professional questionnaire. This shortcut
    # grants no upload, publication, playback or role privileges.
    if db.scalar(text("""
        SELECT EXISTS(SELECT FROM tracks WHERE owner_id=:id)
            OR EXISTS(SELECT FROM live_uploads WHERE owner_id=:id)
    """),{"id":uid}):
        info["has_music"] = True
    return info


def attach(api, connection, participant):
    @api.get("/professional/me")
    def mine(user=Depends(participant), db=Depends(connection)):
        return cabinet(db,user.id)

    @api.get("/professional/catalog")
    def directory(user=Depends(participant),db=Depends(connection)):
        return {"items":vocabulary(db)}

    @api.post("/professional/suggestions")
    def suggest(body:Suggestion,user=Depends(participant),db=Depends(connection)):
        from .community import acquire_writer, quota
        acquire_writer(db,user.id)
        if not body.title.isprintable() or not is_specialty(body.title):
            raise HTTPException(422,"invalid_profession")
        if any(normalized(body.title)==normalized(s) for row in BASE for s in row):
            raise HTTPException(409,"already_exists")
        quota(db,TABLE,"author_id",user.id,"daily_posts")
        key = db.scalar(text(f"""
          INSERT INTO {TABLE}(author_id,title) VALUES(:uid,:title)
          ON CONFLICT DO NOTHING RETURNING id
        """),{"uid":user.id,"title":body.title})
        if not key:
            raise HTTPException(409,"already_exists")
        return {"id":key}

    def manage(user=Depends(participant)):
        if not allowed(user.role,"projects") or user.role not in ("owner","admin"):
            raise HTTPException(403,"forbidden")
        return user

    @api.get("/professional/suggestions")
    def pending(user=Depends(manage),db=Depends(connection)):
        return {"items":db.execute(text(f"""
            SELECT id,title FROM {TABLE} WHERE status='pending' ORDER BY created_at LIMIT 100
        """)).mappings().all()}

    @api.post("/professional/suggestions/{key}")
    def review(key:UUID, body:Decision, request:Request, user=Depends(manage),db=Depends(connection)):
        if body.status == "approved":
            title = db.scalar(text(f"SELECT title FROM {TABLE} WHERE id=:id AND status='pending'"),
                              {"id": key})
            if title and RETIRED.search(title):
                raise HTTPException(422,"invalid_profession")
        updated=db.scalar(text(f"""
            UPDATE {TABLE} SET status=:state,reason=:reason,reviewer_id=:uid,reviewed_at=clock_timestamp()
             WHERE id=:id AND author_id<>:uid AND status='pending' RETURNING id
        """),{"state":body.status,"reason":body.reason,"uid":user.id,"id":key})
        if not updated:
            raise HTTPException(409,"not_pending")
        audit(db,request,user,"profession."+body.status,key,{"reason":body.reason})
        return {"status":body.status}
