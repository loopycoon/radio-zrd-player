"""Append-only re-publication dates for existing classifieds, preserving their IDs."""
from alembic import op

revision = "feed42"
down_revision = "teams41"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.post_reopens (
            post_id uuid NOT NULL REFERENCES zrd_extensions.community_posts(id),
            author_id uuid NOT NULL, published_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(post_id,published_at)
        );
        CREATE INDEX post_reopens_by_author ON zrd_extensions.post_reopens(author_id,published_at DESC);
        GRANT SELECT, INSERT ON zrd_extensions.post_reopens TO zrd_runtime;
        GRANT UPDATE(kind) ON zrd_extensions.community_posts TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.post_reopens) THEN
                RAISE EXCEPTION 'retain classified history';
            END IF;
        END $$;
        REVOKE UPDATE(kind) ON zrd_extensions.community_posts FROM zrd_runtime;
        DROP TABLE zrd_extensions.post_reopens;
    """)
