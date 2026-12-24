"""Version-specific feedback on registered playbacks. No synthetic data."""

from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade():
    op.execute("""
        CREATE TABLE feedback_versions (
            track_version_id text PRIMARY KEY CHECK(length(track_version_id) BETWEEN 1 AND 128),
            owner_id uuid NOT NULL REFERENCES users(id)
        );
        CREATE TRIGGER protect_feedback_versions BEFORE UPDATE OR DELETE OR TRUNCATE
            ON feedback_versions FOR EACH STATEMENT EXECUTE FUNCTION zrd_immutable();

        CREATE TABLE playback_sessions (
            playback_session_id uuid PRIMARY KEY,
            track_version_id text NOT NULL REFERENCES feedback_versions(track_version_id),
            station_id text NOT NULL CHECK(length(station_id) BETWEEN 1 AND 128),
            sequence bigint NOT NULL CHECK(sequence > 0),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            ends_at timestamptz CHECK(ends_at IS NULL OR ends_at >= created_at),
            UNIQUE(playback_session_id, track_version_id)
        );
        CREATE INDEX station_history ON playback_sessions(station_id, created_at DESC);
        CREATE TRIGGER protect_playbacks
            BEFORE UPDATE OF playback_session_id, track_version_id, station_id, sequence, created_at
            OR DELETE OR TRUNCATE ON playback_sessions
            FOR EACH STATEMENT EXECUTE FUNCTION zrd_immutable();

        CREATE TABLE feedback_requests (
            voter_id uuid NOT NULL REFERENCES users(id),
            request_id uuid NOT NULL,
            body_hash bytea NOT NULL CHECK(octet_length(body_hash) = 32),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(voter_id, request_id)
        );
        CREATE TRIGGER protect_feedback_requests BEFORE UPDATE OR DELETE OR TRUNCATE
            ON feedback_requests FOR EACH STATEMENT EXECUTE FUNCTION zrd_immutable();

        CREATE TABLE feedback_comments (
            voter_id uuid NOT NULL REFERENCES users(id),
            playback_session_id uuid NOT NULL REFERENCES playback_sessions(playback_session_id),
            comment_hash bytea NOT NULL CHECK(octet_length(comment_hash) = 32),
            comment text NOT NULL CHECK(length(btrim(comment)) > 0),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(voter_id, playback_session_id, comment_hash)
        );

        CREATE TABLE feedback_events (
            voter_id uuid NOT NULL,
            request_id uuid NOT NULL,
            playback_session_id uuid NOT NULL,
            track_version_id text NOT NULL,
            selection text NOT NULL CHECK(selection IN ('cursor', 'history')),
            value smallint CHECK(value IN (-1, 1)),
            active boolean NOT NULL CHECK(NOT active OR value IS NOT NULL),
            comment_hash bytea,
            revision bigint NOT NULL REFERENCES config_versions(revision),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(voter_id, request_id),
            FOREIGN KEY(voter_id, request_id) REFERENCES feedback_requests(voter_id, request_id),
            FOREIGN KEY(playback_session_id, track_version_id)
                REFERENCES playback_sessions(playback_session_id, track_version_id),
            FOREIGN KEY(voter_id, playback_session_id, comment_hash)
                REFERENCES feedback_comments(voter_id, playback_session_id, comment_hash),
            CHECK(COALESCE(value, 0) = 1 OR comment_hash IS NOT NULL)
        );
        CREATE UNIQUE INDEX unique_feedback_vote ON feedback_events(voter_id, track_version_id)
            WHERE active;
        CREATE INDEX version_votes ON feedback_events(track_version_id, value) WHERE active;
        CREATE INDEX version_playbacks ON playback_sessions(track_version_id);
        CREATE INDEX playback_comments ON feedback_comments(playback_session_id, created_at);
    """)


def downgrade():
    op.execute("""
        DROP TABLE feedback_events, feedback_comments, feedback_requests,
                   playback_sessions, feedback_versions;
    """)
