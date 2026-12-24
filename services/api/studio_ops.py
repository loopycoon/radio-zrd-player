"""Read-only, loopback release checks for the studio and initial role bindings."""

from fastapi import Depends, Request
from sqlalchemy import text

from .membership_observation import local_operator
from .settings import current
from .studio import active, versions_enabled


# The runtime has no access to the migrator's revision table. Check objects and
# grants directly, allowing older slots to keep running on additive migrations.
REQUIRED = {
    "upload_details": "studio01", "moderation_messages": "moderation02",
    "profile_artwork": "profile03", "notification_preferences": "notifications04",
    "community_posts": "community05", "label_cases": "label06",
    "forum_queue": "forum07", "reputation_events": "reputation08",
    "report_actions": "reports09", "broadcast_withdrawals": "withdraw10",
    "player_preferences": "player11", "project_artwork": "art12",
    "stream_intents": "streams13", "stream_active": "streams13",
    "upload_cancellations": "upload14", "rotation_decisions": "rotation15",
    "reputation_corrections": "correct16", "effective_reputation": "correct16",
    "community_response_events": "notify17", "track_edit_drafts": "edits18",
    "account_directory": "directory19", "directory_pending": "directory19",
    "listener_profiles": "listeners20", "artist_pages": "artist21", "release_tracklists": "releases22",
    "track_publications": "publish23", "track_publication_attempts": "publish23",
    "track_publication_events": "publish23", "publication_readers": "readers24",
    "track_ai": "ai25", "ai_reviews": "ai25", "track_favorites": "library26",
    "playlists": "library26", "playlist_tracks": "library26",
    "moment_streams": "moments27", "moments": "moments27", "moment_preferences": "moments27",
    "moment_reactions": "moments27", "moment_reviews": "moments27",
    "artist_sequences": "order28", "release_meta": "order28",
    "profession_suggestions":"pro29", "playlist_visibility":"share30", "saved_playlists":"share30",
    "playlist_art_rights":"share30", "release_albums":"share30",
    "stats_visits":"stats31", "stats_plays":"stats31", "stats_events":"stats31",
    "version_votes":"votes33","feedback_positions":"archive34","feedback_receipts":"archive34","feedback_answers":"archive34",
    "editorial":"top35","post_editions":"feed36",
    "material_rights":"rights37","portfolio_works":"works38","work_reviews":"works38",
    "collaboration_projects":"projects39","collaboration_reviews":"teams41",
    "post_reopens":"feed42","specialist_formulas":"ratings43","release_announcements":"notify44",
    "material_decisions":"materials45","feedback_details":"details46","profile_showcase":"showcase48",
}


def installed(db):
    checks = db.execute(text("""
        SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='zrd_extensions' AND has_table_privilege(c.oid, 'SELECT')
          AND ((c.relkind='r' AND has_table_privilege(c.oid, 'INSERT'))
            OR (c.relkind='v' AND c.relname='effective_reputation')
            OR (c.relkind='r' AND c.relname='community_response_events' AND EXISTS (
                SELECT FROM pg_trigger WHERE tgrelid=to_regclass('zrd_extensions.community_responses')
                  AND tgname='capture_community_response_event' AND tgenabled IN ('O','A')
            )))
    """)).scalars().all()
    if not REQUIRED.keys() <= set(checks):
        return []
    revisions = list(dict.fromkeys(REQUIRED.values()))
    if not db.scalar(text("""
        SELECT count(*)=4 FROM information_schema.columns WHERE table_schema='zrd_extensions'
           AND table_name IN ('track_ai','ai_reviews') AND column_name IN ('ai_parts','ai_origin')
    """)):
        return []
    if not db.scalar(text("""
        SELECT count(*)=2 AND bool_or(column_name='public_credit'
               AND has_column_privilege('zrd_extensions.work_reviews','public_credit','UPDATE'))
        FROM information_schema.columns WHERE table_schema='zrd_extensions'
            AND table_name='work_reviews' AND column_name IN ('contributor_role','public_credit')
    """)):
        return []
    if not db.scalar(text("""
        SELECT count(*)=2 FROM information_schema.columns
        WHERE table_schema='zrd_extensions'
        AND (table_name,column_name) IN (('preferences','library_filters'),('listener_profiles','interests'))
        AND has_column_privilege(format('%I.%I',table_schema,table_name),column_name,'UPDATE')
    """)):
        return []
    revisions.insert(revisions.index("showcase48"),"search47")
    revisions.append("taste49")
    revisions.insert(revisions.index("teams41"),"external40")
    revisions.insert(revisions.index("votes33"),"labels32")
    return revisions


def author_check(db, account):
    """Compare the last main airing with the original receipt and fixed account binding.

    Only predicates and counts leave the slot. No impersonation, catalogue mutation,
    title-based ownership inference or caller-selected account/version.
    """
    from .music import DEMO, Filters, page

    row = db.execute(text("""
        WITH recent AS (
            SELECT track_version_id FROM playback_sessions
            WHERE station_id='main' AND created_at<=now() ORDER BY sequence DESC LIMIT 1
        )
        SELECT a.id AS subject, t.id AS track, v.track_version_id AS version, v.version_no,
            v.owner_id=a.id AS version_matches,t.owner_id=a.id AS track_matches,
            f.owner_id=a.id AS feedback_matches, u.owner_id=a.id AS upload_matches,
            u.track_id=t.id AS same_track, u.status='approved' AS moderated,
            u.rights_music AND u.rights_radio AS rights,
            v.approved_at IS NOT NULL AS approved,v.withdrawn_at IS NOT NULL AS withdrawn,
            t.visible, v.preview_allowed, v.broadcast_allowed, v.status,
            v.telegram_file_id IS NOT NULL AS has_file,
            EXISTS(SELECT FROM artist_profiles WHERE user_id=a.id) AS has_profile,
            EXISTS(SELECT FROM zrd_extensions.artist_pages WHERE user_id=a.id AND published IS NOT NULL)
                AS published_profile,
            EXISTS(SELECT FROM sessions WHERE user_id=a.id AND membership_verified
                   AND expires_at>now()) AS verified_session,
            (SELECT count(*) FROM playback_sessions WHERE track_version_id=v.track_version_id
                AND created_at<=now()) AS airings,
            (SELECT count(*) FROM zrd_extensions.track_edit_drafts d WHERE d.track_id=t.id
                AND d.track_version_id=v.track_version_id AND d.owner_id=a.id
                AND d.source_sha256=v.sha256) AS matching_drafts,
            EXISTS(SELECT FROM zrd_extensions.track_edit_drafts d WHERE d.track_id=t.id
                AND d.track_version_id=v.track_version_id AND d.owner_id=a.id
                AND d.document->'details'->>'cover' NOT IN ('','standard')) AS draft_cover,
            EXISTS(SELECT FROM zrd_extensions.moment_streams s WHERE s.version=v.track_version_id
                   AND s.peaks IS NOT NULL) AS peaks_cached,
            u.upload_id AS upload
        FROM recent JOIN track_versions v USING(track_version_id)
        JOIN tracks t ON t.id=v.track_id JOIN feedback_versions f ON f.track_version_id=v.track_version_id
        LEFT JOIN live_uploads u ON u.track_version_id=v.track_version_id
        JOIN users a ON a.telegram_id=:account
    """), {"account":account}).mappings().all()
    if len(row)!=1:
        return {"matched_rows":len(row)}
    result = dict(row[0])
    uid, upload = result.pop("subject"), result.pop("upload")
    track, version = result.pop("track"),result.pop("version")
    if db.scalar(text("SELECT has_table_privilege('audit_log','SELECT')")):
        result["review_audit"] = db.scalar(text("""
            SELECT count(*) FROM audit_log WHERE action='tracks.review' AND target_id=:upload
        """), {"upload":upload})
    query = ("SELECT DISTINCT ON (t.id) " + DEMO.split("SELECT",1)[1] +
             " AND t.owner_id=:artist ORDER BY t.id,v.version_no DESC")
    for key,viewer in (("mine",uid),("preview",None)):
        rows,_ = page(db, query, {"uid":viewer,"artist":uid,"starred":False}, Filters(category="demos"))
        result[key] = sum(item.track_id==track and item.track_version_id==version for item in rows)
    from . import own_tracks, profession
    info = profession.cabinet(db,uid)
    result["professional"] = info["active"]
    result["music_shortcut"] = bool(info.get("has_music"))
    result["same_alias_other_card"] = bool(db.scalar(text("""
        SELECT true FROM artist_profiles a JOIN artist_profiles b
            ON a.user_id<>b.user_id AND lower(btrim(a.name))=lower(btrim(b.name))
        JOIN zrd_extensions.artist_pages p ON p.user_id=b.user_id
        WHERE a.user_id=:id AND p.published IS NOT NULL AND NOT p.hidden AND btrim(a.name)<>''
        LIMIT 1
    """),{"id":uid}))
    if db.scalar(text("SELECT to_regclass('zrd_extensions.track_ai') IS NOT NULL")):
        items = own_tracks.inventory(db,uid,"all","all",None)["items"]
        matching = [v for item in items if item["id"]==track
                    for v in item["versions"] if v["track_version_id"]==version]
        result["inventory"] = len(matching)
        result["editable"] = any(v["editable"] for v in matching)
        result["draft_available"] = any(v["has_draft"] for v in matching)
    return result


def attach(app, connection, roles):
    @app.get("/_maintenance/airing-check", include_in_schema=False)
    def attribution(request: Request, db=Depends(connection)):
        local_operator(request)
        return author_check(db,roles.admin)

    @app.get("/_maintenance/studio", include_in_schema=False)
    def readiness(request: Request, db=Depends(connection)):
        local_operator(request)
        revision = db.scalar(text("""
            SELECT CASE WHEN to_regclass('public.alembic_version') IS NOT NULL
              THEN has_table_privilege('public.alembic_version', 'SELECT') ELSE false END
        """))
        core = db.scalar(text("SELECT version_num FROM public.alembic_version")) if revision else None
        who = db.execute(text("""
            SELECT (SELECT role FROM users WHERE telegram_id=:owner) AS owner,
                   (SELECT role FROM users WHERE telegram_id=:admin) AS admin
        """), {"owner": roles.owner, "admin": roles.admin}).one()
        # Observe the existing scheduler's confirmed ICY markers. Never open
        # a listener session or reveal a recording name, user ID or media URL.
        marker = db.execute(text("""
            SELECT sequence, created_at AS heard_at, COALESCE(ends_at>now(),false) AS in_window
            FROM playback_sessions WHERE station_id='main' AND created_at<=now()
            ORDER BY sequence DESC LIMIT 1
        """)).mappings().first()
        # Permissions only. Do not select any Telegram receipt, user ID or media bytes.
        authority = db.execute(text("""
            SELECT has_column_privilege('track_versions','telegram_file_id','UPDATE') AS file_pointer,
                   has_column_privilege('track_versions','title','UPDATE') AS track_title,
                   has_column_privilege('live_uploads','artist','UPDATE') AS upload_artist,
                   has_table_privilege('track_versions','TRIGGER') AS core_trigger
        """)).mappings().one()
        from .publication_read import scheduler_ready, slot_contracts
        readers = {}
        extensions = installed(db)
        if "readers24" in extensions:
            readers = {"scheduler":scheduler_ready(db), "api_pair":slot_contracts(),
                       "published":db.scalar(text("SELECT count(*) FROM zrd_extensions.track_publications"))}
            # A private draft is not a publication attempt. Check both before a
            # reader upgrade, without returning an artist, a track or a receipt.
            readers["unfinished"] = dict(db.execute(text("""
                SELECT status,count(*) FROM zrd_extensions.track_publication_attempts
                WHERE status IN ('pending','sending','verifying','uncertain','failed')
                GROUP BY status
            """)).tuples().all())
            readers["draft_versions"] = db.scalar(text("""
                SELECT count(DISTINCT d.track_version_id)
                FROM zrd_extensions.track_edit_drafts d
                LEFT JOIN zrd_extensions.track_publications p USING(track_version_id)
                WHERE d.revision > COALESCE(p.revision, 0)
            """))
            readers["main_heartbeat"] = db.scalar(text("""
                SELECT max(ready_at) FROM zrd_extensions.publication_readers
                WHERE station_id='main' AND contract=1
            """))
        station_ai = {}
        stations = {}
        if "ai25" in extensions:
            from . import station_catalog
            from .ai_labels import population, station_ready
            station_ai = {"versions":population(db), "api_pair":slot_contracts(require_ai=True),
                          "scheduler":station_ready(db)}
            # Count by the same eligibility query used by the player. A live
            # marker on the unsplit mount does not establish a demo station.
            for name in ("main", "release", "ai"):
                stations[name] = {"ready": station_catalog.ready(db, name),
                                  "eligible": station_catalog.count(db, name)}
        expected = {"owner", "admin", "moderator", "user", None}
        return {
            "studio": bool(active(db)), "new_track_versions": versions_enabled(db), "last_marker": marker,
            "edit_authority": authority, "publication_readers": readers, "ai_station": station_ai,
            "core_schema": core, "configuration": current(db).revision, "stations": stations,
            "owner_role": who.owner if who.owner in expected else "unexpected",
            "admin_role": who.admin if who.admin in expected else "unexpected",
        }
