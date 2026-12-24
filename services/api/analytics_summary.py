"""Calendar-safe grouped counts. Distinct people are counted over the entire period in PostgreSQL."""
from collections import defaultdict

from sqlalchemy import text

from . import charts
from .analytics import LIVE_BY_MODE, ZONE
from .publication_read import published
from .settings import current
from .votes import rating_source

LABELS = {
    "visits":"Посещения", "unique":"Уникальные пользователи", "new":"Регистрации",
    "returning":"Вернулись", "session_s":"Сеанс, сек", "view":"Просмотры страницы",
    "visitors":"Уникальные посетители", "repeats":"Повторные просмотры", "message":"Нажали «Написать»",
    "link":"Переходы по ссылкам", "follow":"Новые подписки", "unfollow":"Отписки",
    "works":"Просмотры работ", "posts_seen":"Просмотры публикаций",
    "track_views":"Просмотры треков", "playlist_views":"Просмотры плейлистов",
    "release_views":"Просмотры релизов", "ad_views":"Просмотры объявлений",
    "proposals":"Предложения сотрудничества", "sent":"Отправленные приглашения",
    "uploads":"Новые загрузки", "demos":"Демки", "releases":"Релизы", "ai":"С ИИ",
    "approved":"Одобрено", "clarify":"На доработку", "rejected":"Отклонено",
    "hours":"Принято музыки, ч", "aired":"Выходы в эфир",
    "plays":"Прослушивания", "listeners":"Уникальные слушатели", "played_h":"Прослушано, ч",
    "avg_s":"Среднее, сек", "finished":"Дослушивания", "retained":"Удержание, %",
    "radio":"Запуски радио", "radio_users":"Слушатели радио", "radio_s":"Среднее радио, сек",
    "radio_h":"Время на радио, ч", "filter":"Сохранения фильтров",
    "likes":"Лайки", "dislikes":"Дизлайки", "comments":"Комментарии к музыке", "emoji":"Эмодзи и реакции",
    "feedback":"Подробный фидбэк",
    "favorite":"Добавления в избранное", "playlist_add":"Добавления в плейлисты",
    "playlists":"Создано плейлистов", "saved":"Сохранили плейлист", "posts":"Публикации",
    "ads":"Объявления", "responses":"Отклики", "started":"Начатые проекты",
    "completed":"Завершённые проекты", "help":"Подтверждённая помощь", "discussion":"Комментарии к записям",
    "complaints":"Жалобы", "violations":"Жалобы поддержаны",
}
MUSIC = "uploads demos releases ai approved clarify rejected hours aired plays listeners played_h avg_s finished retained likes dislikes comments emoji favorite playlist_add"
RECENT = set("visits unique returning session_s view visitors repeats message link follow unfollow works posts_seen "
             "track_views release_views playlist_views ad_views "
             "plays listeners played_h avg_s finished retained radio radio_users radio_s radio_h filter favorite playlist_add".split())
UNDEFINED = set("retained session_s avg_s radio_s".split())


def _events(db,scope):
    admin = scope=="global"
    account = scope=="account"
    keys = "view visitors repeats message link"
    events = []

    def add(table,stamp,key,where="true",actor="NULL::uuid",amount="1",flag="false"):
        events.append(f"""SELECT {stamp} AS stamp,{key} AS kind,{actor} AS actor,
            ({amount})::double precision AS amount,{flag} AS flag FROM {table}
            WHERE {stamp}>=:old AND {stamp}<:until AND ({where})""")

    if admin:
        add("users","created_at","'new'")
        add("zrd_extensions.stats_visits v","v.opened","'visits'",actor="v.actor",
            amount="extract(epoch FROM least(v.seen,:until)-v.opened)",
            flag="""EXISTS(SELECT FROM zrd_extensions.stats_visits prior
                    WHERE prior.actor=v.actor AND prior.opened<v.opened)""")
        keys += " visits unique new returning session_s radio radio_users radio_s radio_h filter complaints violations"
        add("zrd_extensions.cases","created_at","'complaints'","kind='complaint'")
        add("zrd_extensions.report_actions","created_at","'violations'","phase='decision' AND outcome='supported'")
    if scope=="playlist":
        keys+=" saved"
        add("zrd_extensions.saved_playlists","saved_at","'saved'","playlist_id=:target")
    if admin or account:
        keys+=" follow unfollow posts_seen ad_views works playlists track_views release_views playlist_views"
        add("zrd_extensions.playlists","created_at","'playlists'","true" if admin else "owner_id=:target")
    if admin or account or scope=="post":
        keys+=" posts ads responses started completed help discussion"
        condition = "true" if admin else "p.author_id=:target" if account else "p.id=:target"
        posts = "zrd_extensions.community_posts p"
        add(posts,"p.created_at","'posts'",condition)
        add(posts,"p.created_at","'ads'",condition+" AND p.kind='collaboration'")
        paired = bool(db.scalar(text("SELECT to_regclass('zrd_extensions.collaboration_projects')")))
        if paired:
            own = "true" if admin else ":target IN (j.initiator,j.partner)" if account else "j.post_id=:target"
            table = "zrd_extensions.collaboration_projects j"
            started = "j.started_at"
            from . import projects
            keys+=" proposals"
            invitation="true" if admin else "j.partner=:target" if account else "j.post_id=:target"
            add(table,"j.created_at","'proposals'","NOT j.from_response AND "+invitation)
            if account:
                keys+=" sent"
                add(table,"j.created_at","'sent'","NOT j.from_response AND j.initiator=:target")
            if projects.teams(db):
                invited=f"{table} JOIN {projects.M} m ON m.project_id=j.id"
                # Until the team approves, only the sender knows about a pending invitation.
                eligible="true" if admin else "m.user_id=:target" if account else "j.post_id=:target"
                add(invited,"m.invited_at","'proposals'",f"""m.invited_at IS NOT NULL AND {eligible}
                    AND (m.participation IN ('joined','declined') OR
                         (m.participation='invited' AND {projects._consented('j','m')}))""")
                if account:
                    add(invited,"m.invited_at","'sent'","m.invited_at IS NOT NULL AND j.initiator=:target")
                if account:
                    own = f"""EXISTS(SELECT FROM {projects.M} own WHERE own.project_id=j.id
                                      AND own.user_id=:target AND own.participation='joined')"""
                    started = f"""CASE WHEN :target IN (j.initiator,j.partner) THEN j.started_at
                        ELSE (SELECT min(e.stamp) FROM {projects.E} e WHERE e.project_id=j.id
                              AND e.action='join' AND e.actor=:target) END"""
                # A project counts once per person. Only named, confirmed free contributions count as help.
                done = "j.state='completed' AND m.participation='joined' AND m.helps IS NOT NULL"
                helper = "true" if admin else "m.user_id=:target" if account else "j.post_id=:target"
                add(f"{table} JOIN {projects.M} m ON m.project_id=j.id","j.finished_at","'help'",done+" AND "+helper)
            add(table,started,"'started'",own)
            add(table,"j.finished_at","'completed'",own+" AND j.state='completed'")
        for table,stamp,name in (("community_responses","created_at","'responses'"),
                                ("community_comments","created_at","'discussion'"),
                                ("community_help","confirmed_at","'help'"),
                                ("community_response_events","happened_at",
                                 "CASE WHEN e.state='accepted' THEN 'started' ELSE 'completed' END")):
            where = condition
            if table=="community_response_events":
                where+=" AND e.state IN ('accepted','completed')"
                if paired:
                    where+=""" AND NOT EXISTS(SELECT FROM zrd_extensions.collaboration_projects j
                              WHERE j.from_response AND j.partner=e.applicant_id AND j.post_id=e.post_id)"""
            add(f"{posts} JOIN zrd_extensions.{table} e ON e.post_id=p.id","e."+stamp,name,where)
    if scope in ("account","global","track"):
        keys+=" "+MUSIC
        condition = "true" if admin else "v.owner_id=:target" if account else "v.track_id=:target"
        songs = "live_uploads u JOIN track_versions v USING(track_version_id)"
        # One receipt is one new upload. Changes to ID3, packaging and cover never produce a receipt here.
        received = condition+" AND u.status IN ('pending','approved','rejected')"
        add(songs,"coalesce(u.claimed_at,u.created_at)","'uploads'",received)
        add(songs,"coalesce(u.claimed_at,u.created_at)",
            "CASE WHEN v.status='demo' THEN 'demos' ELSE 'releases' END",received)
        add(songs+" JOIN zrd_extensions.track_ai ai USING(track_version_id)",
            "coalesce(u.claimed_at,u.created_at)","'ai'",received+" AND ai.used_ai")
        add(songs,"u.reviewed_at","u.status",condition+" AND u.status IN ('approved','rejected')")
        add(songs,"u.reviewed_at","'hours'",condition+""" AND u.status='approved' AND u.duration_seconds IS NOT NULL
            AND NOT EXISTS(SELECT FROM live_uploads h WHERE h.track_id=u.track_id AND h.status='approved'
                    AND (h.reviewed_at,h.upload_id)<(u.reviewed_at,u.upload_id))""",amount="u.duration_seconds/3600.0")
        add(songs+" JOIN zrd_extensions.moderation_messages e ON e.upload_id=u.upload_id",
            "e.created_at","'clarify'",condition+" AND e.kind='clarification'")
        add("playback_sessions e JOIN track_versions v USING(track_version_id)","e.created_at","'aired'",condition)
        add(f"{rating_source(db)} e JOIN track_versions v USING(track_version_id)","e.created_at",
            "CASE WHEN e.value=1 THEN 'likes' ELSE 'dislikes' END",condition+" AND e.active AND e.voter_id<>v.owner_id")
        add("feedback_comments e JOIN playback_sessions p USING(playback_session_id) JOIN track_versions v USING(track_version_id)",
            "e.created_at","'comments'",condition)
        moments = "zrd_extensions.moments m JOIN track_versions v ON v.track_version_id=m.version"
        structured=""
        if db.scalar(text("SELECT to_regclass('zrd_extensions.feedback_details')")):
            keys+=" feedback"
            # A public form has exactly one moment. Classify it here instead of counting it twice.
            structured="""WHEN m.edited_at IS NULL AND EXISTS (
                SELECT FROM zrd_extensions.feedback_details d WHERE d.id=m.id AND d.public_id=m.id
                    AND d.version=m.version AND d.track_id=m.track_id) THEN 'feedback' """
            # Aggregate private roots only. Never project their contents, identities, replies or positions.
            add("zrd_extensions.feedback_details d JOIN track_versions v ON v.track_version_id=d.version "
                "AND v.track_id=d.track_id","d.created_at","'feedback'",
                condition+" AND d.public_id IS NULL AND d.reply_to IS NULL")
        add(moments,"m.created_at","CASE WHEN m.body IS NULL THEN 'emoji' "+structured+"ELSE 'comments' END",
            condition+" AND m.state='visible'")
        add(moments+" JOIN zrd_extensions.moment_reactions e ON e.moment=m.id","e.created_at","'emoji'",
            condition+" AND e.active AND m.state='visible'")
        plays = songs+" JOIN zrd_extensions.stats_plays e ON e.version_id=v.track_version_id"
        audible = condition+" AND e.heard_ms>=2000"+("" if admin else " AND e.actor<>v.owner_id")
        add(plays,"e.opened","'plays'",audible,"e.actor","e.heard_ms/1000.0","e.finished")
        add(plays,"e.opened","'retained'",audible+" AND u.duration_seconds>0",
            amount="least(100.0,e.heard_ms/(u.duration_seconds*10.0))")
        if admin:
            add(plays,"e.opened","'radio'",audible+" AND e.station IS NOT NULL","e.actor","e.heard_ms/1000.0")
    source = "zrd_extensions.stats_events e"
    condition = "e.scope=:scope AND e.subject=:target"
    if admin:
        condition = "true"
    elif account:
        condition = """(e.scope='account' AND e.subject=:target)
            OR (e.scope='track' AND EXISTS(
                SELECT FROM tracks t WHERE t.id=e.subject AND t.owner_id=:target))
            OR (e.scope='release' AND EXISTS(SELECT FROM releases r
                WHERE r.id=e.subject AND r.owner_id=:target))
            OR (e.scope='playlist' AND EXISTS(SELECT FROM zrd_extensions.playlists p
                WHERE p.id=e.subject AND p.owner_id=:target))
            OR (e.scope='post' AND EXISTS(SELECT FROM zrd_extensions.community_posts p
                WHERE p.id=e.subject AND p.author_id=:target))"""
        if db.scalar(text("SELECT to_regclass('zrd_extensions.portfolio_works')")):
            condition+=""" OR (e.scope='work' AND EXISTS(SELECT FROM zrd_extensions.portfolio_works w
                WHERE w.id=e.subject AND w.owner_id=:target))"""
    kind = """CASE WHEN e.kind='view' AND e.scope='work' THEN 'works'
              WHEN e.kind='view' AND e.scope='track' THEN 'track_views'
              WHEN e.kind='view' AND e.scope='release' THEN 'release_views'
              WHEN e.kind='view' AND e.scope='playlist' THEN 'playlist_views'
              WHEN e.kind='view' AND e.scope='post' THEN 'posts_seen' ELSE e.kind END""" if account or admin else "e.kind"
    add(source,"e.stamp",kind,condition,"e.actor")
    if admin or account:
        add(source+" JOIN zrd_extensions.community_posts ad ON ad.id=e.subject",
            "e.stamp","'ad_views'","e.scope='post' AND e.kind='view' AND ad.kind='collaboration'"+
            ("" if admin else " AND ad.author_id=:target"))
    return keys.split()," UNION ALL ".join(events)


def _metrics(db,args):
    keys,sources = _events(db,args["scope"])
    rows = db.execute(text(f"""
        WITH activity AS ({sources}), calendar AS (
            SELECT *,stamp>=:since AS recent,date_trunc(:grain,stamp AT TIME ZONE 'Europe/Samara') AS at_local
            FROM activity WHERE stamp>=:since OR stamp<:prev_end
        )
        SELECT kind,recent,at_local,count(*) AS n,count(DISTINCT actor) AS people,
            count(DISTINCT actor) FILTER(WHERE flag) AS returning_people,
            count(*) FILTER(WHERE flag) AS finished,sum(amount) AS total,avg(amount) AS average
        FROM calendar GROUP BY GROUPING SETS((recent,kind),(recent,kind,at_local))
        HAVING recent OR grouping(at_local)=1
    """),args).all()
    data=defaultdict(dict)
    for row in rows:
        values=data[(row.recent,row.at_local)]
        values[row.kind]=row.n
        if row.kind=="visits":
            values.update(unique=row.people,returning=row.returning_people,session_s=round(row.average,1))
        elif row.kind=="view":
            values.update(visitors=row.people,repeats=row.n-row.people)
        elif row.kind=="plays":
            values.update(listeners=row.people,played_h=round(row.total/3600,4),avg_s=round(row.average,1),
                          finished=row.finished)
        elif row.kind=="radio":
            values.update(radio_users=row.people,radio_h=round(row.total/3600,4),radio_s=round(row.average,1))
        elif row.kind=="retained":
            values["retained"]=round(row.average,1)
        elif row.kind=="hours":
            values["hours"]=round(row.total,4)
    return keys,data


def _timeline(db,args):
    live = ""
    if db.scalar(text("SELECT to_regclass('zrd_extensions.feedback_positions')")):
        live = """UNION ALL
            SELECT v.version_no, pos.position_ms, true, false
            FROM feedback_comments c JOIN playback_sessions p USING(playback_session_id)
            JOIN zrd_extensions.feedback_positions pos USING(playback_session_id,voter_id,comment_hash)
            JOIN track_versions v ON v.track_version_id=p.track_version_id
            WHERE v.track_id=:target AND c.created_at>=:since AND c.created_at<:until"""
    return [dict(r) for r in db.execute(text(f"""
        WITH activity AS (
            SELECT v.version_no,m.position_ms,m.body IS NOT NULL AS comment,m.emoji IS NOT NULL AS emoji
            FROM zrd_extensions.moments m JOIN track_versions v ON v.track_version_id=m.version
            WHERE v.track_id=:target AND m.created_at>=:since AND m.created_at<:until
              AND m.position_ms IS NOT NULL AND m.state='visible'
              AND (m.root_id IS NULL OR EXISTS(SELECT FROM zrd_extensions.moments root
                                             WHERE root.id=m.root_id AND root.state='visible'))
            {live}
        )
        SELECT version_no AS version,position_ms/1000 AS second,
            count(*) FILTER(WHERE comment) AS comments,count(*) FILTER(WHERE emoji) AS emoji
        FROM activity
        GROUP BY 1,2 ORDER BY 1 DESC,2 LIMIT 2000
    """),args).mappings()]


def _current(db,args):
    scope=args["scope"]
    info={}
    if scope=="account":
        info["Подписчики"]=db.scalar(text("""SELECT count(*) FROM zrd_extensions.community_follows
            WHERE kind='artist' AND subject=CAST(:target AS text)"""),args)
    if scope=="track":
        info["В избранном"]=db.scalar(text("""SELECT count(*) FROM zrd_extensions.track_favorites
            WHERE track_id=:target"""),args)
        info["В плейлистах"]=db.scalar(text("""SELECT count(*) FROM zrd_extensions.playlist_tracks
            WHERE track_id=:target"""),args)
    if scope=="global":
        summary=db.execute(text("""
            SELECT (SELECT count(*) FROM users) AS members,
                count(DISTINCT actor) FILTER(WHERE seen>=:now-interval '90 seconds') AS online,
                count(DISTINCT actor) FILTER(WHERE seen>=:now-interval '1 day') AS day,
                count(DISTINCT actor) FILTER(WHERE seen>=:now-interval '7 days') AS week,
                count(DISTINCT actor) FILTER(WHERE seen>=:now-interval '30 days') AS month,
                (SELECT count(*) FROM artist_profiles WHERE name<>'') AS artists,
                (SELECT count(*) FROM zrd_extensions.artist_pages WHERE NOT hidden AND published IS NOT NULL
                 AND jsonb_array_length(coalesce(published->'specialties','[]'))>0) AS specialists,
                (SELECT count(*) FROM live_uploads WHERE status='pending') AS pending,
                (SELECT count(*) FROM releases WHERE visible AND kind='ep') AS ep,
                (SELECT count(*) FROM releases WHERE visible AND kind='album') AS albums
            FROM zrd_extensions.stats_visits
        """),args).one()
        info.update({"Пользователи":summary.members,"Онлайн · 90 с":summary.online,
                     "Активны · 24 ч":summary.day,"Активны · 7 дней":summary.week,"Активны · 30 дней":summary.month,
                     "Карточки артистов":summary.artists,"Специалисты":summary.specialists,
                     "На модерации":summary.pending,"EP":summary.ep,"Альбомы":summary.albums})
    if scope in ("global","account"):
        from .station_catalog import released
        condition="true" if scope=="global" else "v.owner_id=:target"
        rows=db.execute(published(db,f"""
            WITH eligible AS (
                SELECT DISTINCT ON(v.track_id) v.track_id,v.genre,v.style,{released(db)} AS released,v.version_no,
                    u.duration_seconds,u.audio_sha256,v.broadcast_allowed,ai.used_ai
                FROM track_versions v JOIN tracks t ON v.track_id=t.id
                LEFT JOIN live_uploads u ON u.track_version_id=v.track_version_id
                LEFT JOIN zrd_extensions.track_ai ai ON ai.track_version_id=v.track_version_id
                WHERE {condition} AND t.visible AND v.withdrawn_at IS NULL AND v.approved_at IS NOT NULL
                ORDER BY v.track_id,v.version_no DESC
            ), catalog AS (
                SELECT DISTINCT ON(coalesce(audio_sha256,track_id::text)) * FROM eligible
                ORDER BY coalesce(audio_sha256,track_id::text),version_no DESC,track_id
            )
            SELECT CASE WHEN used_ai THEN 'ai' WHEN used_ai IS NULL THEN 'unknown'
                        WHEN released THEN 'release' ELSE 'demo' END AS category,
                count(*) AS n,count(*) FILTER(WHERE NOT released) AS demos,
                count(*) FILTER(WHERE used_ai) AS ai,sum(duration_seconds) AS duration,
                count(*) FILTER(WHERE duration_seconds IS NULL) AS missing
            FROM catalog GROUP BY 1
        """),args).all()
        # A missing declaration must never be reported as an explicit "no AI".
        count=sum(r.n for r in rows)
        demos=sum(r.demos for r in rows)
        info.update({"Композиции":count,"Демки":demos,"Релизы":count-demos,"С ИИ":sum(r.ai for r in rows),
                     "Музыка, сек":None if any(r.missing for r in rows) else round(sum(r.duration for r in rows),1)})
        durations={r.category:None if r.missing else round(r.duration,1) for r in rows}
        for category,label in (("demo","Демки без ИИ"),("release","Релизы без ИИ"),
                               ("ai","С ИИ"),("unknown","Без декларации ИИ")):
            info[label+", сек"]=durations.get(category,0)
        if scope=="global":
            info["LP"]=db.scalar(text("""
                SELECT count(*) FROM releases r JOIN zrd_extensions.release_meta m ON m.release_id=r.id
                WHERE r.visible AND m.lp
            """))
            info["Альбомы"]-=info["LP"]
    return info

STATIONS = {"main":"Общий эфир","main-split":"Демки","release":"Релизы","ai":"ИИ"}


def _overview(db,args):
    from .station_catalog import ready, released
    from .ai_labels import route
    result={}
    rows=db.execute(text("""
        SELECT to_char(opened AT TIME ZONE 'Europe/Samara','HH24:00') AS hour,
            extract(isodow FROM opened AT TIME ZONE 'Europe/Samara')::int AS weekday, count(*) AS n
        FROM zrd_extensions.stats_visits WHERE opened>=:since AND opened<:until
        GROUP BY GROUPING SETS((1),(2)) ORDER BY 3 DESC
    """),args).all()
    result["Посещения по часам"]={r.hour:r.n for r in rows if r.hour}
    days="Пн Вт Ср Чт Пт Сб Вс".split()
    result["Посещения по дням недели"]={days[r.weekday-1]:r.n for r in rows if r.weekday}
    result["Открытые города · от трёх посетителей"]=dict(db.execute(text("""
        SELECT c.canonical_name,count(DISTINCT u.id) AS n
        FROM zrd_extensions.stats_visits s JOIN users u ON u.id=s.actor
        JOIN zrd_extensions.listener_profiles p ON p.user_id=u.id AND p.public_city
        JOIN cities c ON c.id=u.city_id AND c.active
        WHERE s.opened>=:since AND s.opened<:until GROUP BY 1 HAVING count(DISTINCT u.id)>=3
        ORDER BY 2 DESC,1 LIMIT 20
    """),args).tuples().all())
    rows=db.execute(published(db,"""
        WITH eligible AS (
            SELECT DISTINCT ON(v.track_id) v.track_id,v.genre,v.style,v.version_no
            FROM track_versions v JOIN tracks t ON v.track_id=t.id
            WHERE t.visible AND v.withdrawn_at IS NULL AND v.approved_at IS NOT NULL
            ORDER BY v.track_id,v.version_no DESC
        )
        SELECT genre,style,count(*) AS n FROM eligible GROUP BY GROUPING SETS((genre),(style))
        ORDER BY 3 DESC LIMIT 100
    """),args).all()
    result["Жанры в фонотеке"]={r.genre:r.n for r in rows if r.genre}
    result["Стили в фонотеке"]={r.style:r.n for r in rows if r.style}
    rows=db.execute(published(db,"""
        SELECT CASE grouping(u.artist,v.title,v.genre,v.style)
            WHEN 7 THEN 'Исполнители' WHEN 11 THEN 'Композиции'
            WHEN 13 THEN 'Жанры' ELSE 'Стили' END AS category,
            coalesce(u.artist,v.title,v.genre,v.style) AS label,count(*) AS n
        FROM zrd_extensions.stats_plays p JOIN track_versions v ON v.track_version_id=p.version_id
        JOIN live_uploads u ON u.track_version_id=v.track_version_id
        WHERE p.heard_ms>=2000 AND p.opened>=:since AND p.opened<:until AND p.station IS NOT NULL
        GROUP BY GROUPING SETS((u.artist),(v.title),(v.genre),(v.style)) ORDER BY 3 DESC LIMIT 80
    """),args).all()
    for row in rows:
        result.setdefault(row.category+" · прослушивания на радио",{})[row.label]=row.n
    radio=db.execute(text("""
        SELECT station,count(DISTINCT actor) AS listeners,count(*) AS starts,
            round(avg(heard_ms)/1000.0,1) AS average_s, round(sum(heard_ms)/3600000.0,4) AS hours
        FROM zrd_extensions.stats_plays WHERE heard_ms>=2000 AND station IS NOT NULL
          AND opened>=:since AND opened<:until GROUP BY station
    """),args).all()
    # The reader lease describes the current station only. Historical totals
    # and peaks use the mode captured at the time of the listen.
    split = ready(db, "main")
    current = "main-split" if split else "main"
    historical = {r.station for r in radio}
    historical.update((current, "release", "ai"))
    observed=args["until"]>args["origin"]
    for label,column in (("Слушатели по станциям","listeners"),("Запуски по станциям","starts"),
                         ("Среднее прослушивание по станциям, с","average_s"),
                         ("Прослушано по станциям, ч","hours")):
        counts={r.station:float(getattr(r,column)) for r in radio}
        result[label]={name:counts.get(key,None if column=="average_s" else 0) if observed else None
                       for key,name in STATIONS.items() if key in historical}
    peaks=db.execute(text("""
        SELECT station,max(n) FROM (
            SELECT station,count(DISTINCT actor) AS n,minute
            FROM zrd_extensions.stats_plays
            CROSS JOIN LATERAL generate_series(date_trunc('minute',greatest(opened,:since)),
                    date_trunc('minute',least(seen,:until)),interval '1 minute') minute
            WHERE station IS NOT NULL AND heard_ms>=2000 AND seen>=:since AND opened<:until
            GROUP BY station,minute
        ) x GROUP BY station
    """),args).all()
    peaks = dict(peaks)
    result["Пик за минуту"]={name:peaks.get(key,0) if observed else None for key,name in STATIONS.items()
                             if key in historical or key in peaks}
    lengths=db.execute(published(db,route(db,f"""
        WITH songs AS (
            SELECT DISTINCT ON(coalesce(u.audio_sha256,v.track_id::text)) u.duration_seconds,
                CASE WHEN ai.used_ai THEN 'ai' WHEN NOT :split THEN 'main'
                     WHEN {released(db)} THEN 'release' ELSE 'main-split' END AS station
            FROM track_versions v JOIN tracks t ON v.track_id=t.id
            JOIN live_uploads u USING(track_version_id)
            LEFT JOIN zrd_extensions.track_ai ai USING(track_version_id)
            WHERE t.visible AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL AND v.broadcast_allowed
              AND u.rights_music AND u.rights_radio AND u.status='approved'
              AND u.duration_seconds>0 AND u.duration_seconds<=480
              AND v.telegram_message_id>0 AND v.telegram_file_id IS NOT NULL AND v.sha256 IS NOT NULL
              AND v.size_bytes BETWEEN 1 AND 20000000 AND NOT EXISTS(
                  SELECT FROM track_versions x WHERE x.track_id=v.track_id AND x.approved_at IS NOT NULL
                    AND x.version_no>v.version_no)
            ORDER BY coalesce(u.audio_sha256,v.track_id::text),v.version_no DESC,v.track_id
        )
        SELECT station,sum(duration_seconds) FROM songs GROUP BY station
    ""","manual")), {"split":split}).all()
    seconds=dict(lengths)
    present = {current, "release", "ai"}
    result["Музыка станций сейчас, сек"]={name:round(seconds.get(s,0)) for s,name in STATIONS.items()
                                          if s in present}
    live=dict(db.execute(text(LIVE_BY_MODE)).all())
    result["Слушают сейчас"]={name:live.get(s,0) for s,name in STATIONS.items()
                              if s in present or s in live}
    return result


def result(db,args,title,earliest):
    keys,metrics=_metrics(db,args)
    points=args["points"]
    now=args["now"]
    def project(point,until,recent=True,total=False):
        cells=metrics[(recent,None if total else point.replace(tzinfo=None))]
        return {k:cells.get(k,None if k in UNDEFINED else 0)
                if (point<=now and until>=(args["origin"] if k in RECENT else earliest)) else None
                for k in keys}

    series=[{"at":point.isoformat(),**project(point,min(args["until"],points[i+1] if i+1<len(points) else now))}
            for i,point in enumerate(points)]
    overview=_current(db,args)
    if args["scope"]=="track":
        params={**args,"as_of":args["until"],"genre":"","style":"","city":""}
        ranked=charts.ranked(charts.votes(db,charts.candidates(db),params),current(db).settings)
        overview["Место за период"]=next((r["rank"] for r in ranked if r["track_id"]==args["target"]),None)
    return {"title":title,"scope":args["scope"],"origin":args["origin"].astimezone(ZONE),
            "as_of":now.astimezone(ZONE),"start":args["start"],"end":args["end"],"group":args["grain"],
            "labels":{key:LABELS[key] for key in keys},"total":project(args["since"],args["until"],total=True),
            "previous":project(args["old"],args["prev_end"],False,True) if args["old"]<args["since"] else None,
            "points":series,"now":overview,"details":_overview(db,args) if args["scope"]=="global" else {},
            "timeline":_timeline(db,args) if args["scope"]=="track" else []}
