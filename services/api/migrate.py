"""One-off maintenance job for the dedicated private staging database."""

import os
import re

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text


def migrate(engine, password: str):
    if not re.fullmatch("[0-9a-f]{64}", password):
        raise ValueError("Invalid generated credential")
    with engine.begin() as db:
        cfg = Config("alembic.ini")
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "head")
        # No password in SQL, logs or argv. Generate the SCRAM verifier client-side.
        if not db.scalar(text("SELECT true FROM pg_roles WHERE rolname='zrd_runtime'")):
            pg = db.connection.driver_connection.pgconn
            verifier = pg.encrypt_password(password.encode(), b"zrd_runtime", b"scram-sha-256")
            from psycopg import sql
            db.connection.driver_connection.execute(
                sql.SQL("CREATE ROLE zrd_runtime LOGIN PASSWORD {}").format(
                    sql.Literal(verifier.decode("ascii"))
                )
            )
        db.execute(text("""
            REVOKE CREATE ON SCHEMA public FROM PUBLIC;
            GRANT USAGE ON SCHEMA public TO zrd_runtime;
            GRANT SELECT ON users, cities, config_versions, config_head, audit_log,
                sessions, replay_guard, role_grants TO zrd_runtime;
            GRANT INSERT ON users, config_versions, config_head, audit_log,
                sessions, replay_guard, role_grants TO zrd_runtime;
            GRANT UPDATE(city_id,role,access_revision) ON users TO zrd_runtime;
            GRANT UPDATE(current_id) ON config_head TO zrd_runtime;
            GRANT UPDATE(revoked_at) ON role_grants TO zrd_runtime;
            GRANT DELETE ON sessions,replay_guard TO zrd_runtime;
            GRANT SELECT, INSERT, DELETE ON membership_checks TO zrd_runtime;
            GRANT UPDATE(retry_at) ON membership_checks TO zrd_runtime;
            GRANT SELECT, INSERT, UPDATE(revoked_at) ON closed_testers TO zrd_runtime;
            GRANT SELECT, UPDATE(chat_id,revision) ON beta_access TO zrd_runtime;
            GRANT SELECT ON feedback_versions, playback_sessions, feedback_comments,
                feedback_events, feedback_requests TO zrd_runtime;
            GRANT INSERT ON feedback_events, feedback_comments, feedback_requests TO zrd_runtime;
            GRANT UPDATE(active) ON feedback_events TO zrd_runtime;
            GRANT SELECT ON artist_profiles, tracks, track_versions, releases,
                release_favorites TO zrd_runtime;
            GRANT INSERT ON artist_profiles, releases, release_favorites TO zrd_runtime;
            GRANT UPDATE(name) ON artist_profiles TO zrd_runtime;
            GRANT UPDATE(visible) ON tracks TO zrd_runtime;
            GRANT UPDATE(kind,title,release_date,genre,style,cover_url,links,visible,
                track_version_id) ON releases TO zrd_runtime;
            GRANT INSERT ON cities, feedback_versions, tracks, track_versions, playback_sessions
                TO zrd_runtime;
            GRANT UPDATE(ends_at) ON playback_sessions TO zrd_runtime;
            GRANT UPDATE(approved_at,broadcast_allowed) ON track_versions TO zrd_runtime;
            GRANT INSERT,SELECT ON live_uploads TO zrd_runtime;
            GRANT UPDATE(claimed_at,status,source_sha256,audio_sha256,fingerprint,
                source_size_bytes,duration_seconds,track_id,track_version_id,reviewed_at,reviewer_id)
                ON live_uploads TO zrd_runtime;
            GRANT DELETE ON release_favorites TO zrd_runtime;
        """))


if __name__ == "__main__":
    migrate(create_engine(os.environ["DATABASE_URL"], hide_parameters=True),
            os.environ["ZRD_INITIAL_PASSWORD"])
