"""Only record the first real publication observed by the application. No historical backfill."""
from alembic import op

revision = "notify44"
down_revision = "ratings43"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.release_announcements (
            release_id uuid PRIMARY KEY,
            owner_id uuid NOT NULL,
            published_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        CREATE INDEX release_announcements_artist ON zrd_extensions.release_announcements(owner_id,published_at);
        GRANT SELECT, INSERT ON zrd_extensions.release_announcements TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.release_announcements)
            THEN RAISE EXCEPTION 'retain observed release publication times'; END IF;
        END $$;
        DROP TABLE zrd_extensions.release_announcements;
    """)
