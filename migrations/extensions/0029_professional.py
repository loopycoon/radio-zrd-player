"""Reviewed additions to the professional directory. Keep artist_pages as the profile source."""
from alembic import op

revision = "pro29"
down_revision = "order28"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.profession_suggestions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            author_id uuid NOT NULL, title text NOT NULL CHECK (length(title) BETWEEN 2 AND 80),
            aliases text[] NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
            reviewed_at timestamptz, reviewer_id uuid, reason text,
            CHECK ((status='pending') = (reviewed_at IS NULL AND reviewer_id IS NULL))
        );
        CREATE UNIQUE INDEX profession_current ON zrd_extensions.profession_suggestions(lower(title))
            WHERE status <> 'rejected';
        GRANT SELECT, INSERT, UPDATE(status,reviewed_at,reviewer_id,reason,aliases)
            ON zrd_extensions.profession_suggestions TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM zrd_extensions.profession_suggestions)
          THEN RAISE EXCEPTION 'profession decisions retained'; END IF;
        END $$;
        DROP TABLE zrd_extensions.profession_suggestions;
    """)
