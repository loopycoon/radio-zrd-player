"""A declaration belongs to an upload before the MP3 and exactly one version after receipt."""
from alembic import op

revision = "ai25"
down_revision = "readers24"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.track_ai(
            upload_id uuid PRIMARY KEY,
            track_version_id text UNIQUE,
            used_ai boolean NOT NULL,
            ai_tools text CHECK(length(ai_tools) BETWEEN 1 AND 250),
            requested_broadcast boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            CHECK(used_ai OR ai_tools IS NULL)
        );
        CREATE TABLE zrd_extensions.ai_reviews(
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            track_version_id text NOT NULL,
            used_ai boolean NOT NULL,
            ai_tools text CHECK(length(ai_tools) BETWEEN 1 AND 250),
            status text NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','draining','approved','rejected')),
            reviewer_id uuid CHECK(reviewer_id<>owner_id),
            requested_broadcast boolean,
            available_at timestamptz,
            reason text CHECK(length(reason) BETWEEN 1 AND 500),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            reviewed_at timestamptz,
            CHECK(used_ai OR ai_tools IS NULL)
        );
        CREATE UNIQUE INDEX ai_pending_version ON zrd_extensions.ai_reviews(track_version_id)
            WHERE status IN ('pending','draining');
        CREATE INDEX ai_review_queue ON zrd_extensions.ai_reviews(created_at,id)
            WHERE status IN ('pending','draining');
        GRANT SELECT,INSERT,UPDATE(track_version_id,used_ai,ai_tools,requested_broadcast,changed_at)
            ON zrd_extensions.track_ai TO zrd_runtime;
        GRANT SELECT,INSERT,UPDATE(status,reviewer_id,requested_broadcast,available_at,reason,reviewed_at)
            ON zrd_extensions.ai_reviews TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT FROM zrd_extensions.track_ai)
            OR EXISTS(SELECT FROM zrd_extensions.ai_reviews)
            THEN RAISE EXCEPTION 'keep AI declarations'; END IF;
        END $$;
        DROP TABLE zrd_extensions.ai_reviews,zrd_extensions.track_ai;
    """)
