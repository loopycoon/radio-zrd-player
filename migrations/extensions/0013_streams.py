"""Shared audio playback election. It is inactive until the Owner enables it."""

from alembic import op

revision = "streams13"
down_revision = "art12"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.stream_intents (
            id uuid PRIMARY KEY,
            ordinal bigint GENERATED ALWAYS AS IDENTITY UNIQUE NOT NULL,
            user_id uuid NOT NULL, session_digest text NOT NULL,
            source text NOT NULL CHECK(char_length(source) BETWEEN 1 AND 140),
            previous_id uuid,
            expires_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        CREATE INDEX stream_intents_expiry ON zrd_extensions.stream_intents(expires_at);
        CREATE INDEX stream_intents_by_user ON zrd_extensions.stream_intents(user_id,created_at DESC);
        CREATE TABLE zrd_extensions.stream_active (
            user_id uuid PRIMARY KEY,
            intent_id uuid NOT NULL, ordinal bigint NOT NULL,
            wire_id uuid,
            until_at timestamptz NOT NULL, release_at timestamptz NOT NULL
        );
        GRANT SELECT, INSERT, DELETE ON zrd_extensions.stream_intents TO zrd_runtime;
        GRANT SELECT, INSERT, UPDATE(intent_id,ordinal,wire_id,until_at,release_at)
            ON zrd_extensions.stream_active TO zrd_runtime;
    """)


def downgrade():
    # These are temporary playback records. Do not remove the tables while the
    # published application may still use the enforcement policy.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.stream_intents WHERE expires_at>clock_timestamp())
                OR EXISTS (SELECT FROM zrd_extensions.stream_active WHERE until_at>clock_timestamp())
            THEN RAISE EXCEPTION 'drain audio leases first'; END IF;
        END $$;
        DROP TABLE zrd_extensions.stream_active, zrd_extensions.stream_intents;
    """)
