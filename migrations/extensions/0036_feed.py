"""Post extensions and immutable snapshots, no change to historical content."""
from alembic import op

revision="feed36"
down_revision="top35"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.post_editions (
            post_id uuid NOT NULL REFERENCES zrd_extensions.community_posts(id),
            edition integer NOT NULL CHECK(edition>=1), editor_id uuid NOT NULL,
            snapshot jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(post_id,edition)
        );
        GRANT SELECT,INSERT ON zrd_extensions.post_editions TO zrd_runtime;
        GRANT UPDATE(title,body,links,place,work_mode,compensation)
            ON zrd_extensions.community_posts TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.post_editions) THEN
                RAISE EXCEPTION 'retain publication history';
            END IF;
        END $$;
        REVOKE UPDATE(title,body,links,place,work_mode,compensation)
            ON zrd_extensions.community_posts FROM zrd_runtime;
        DROP TABLE zrd_extensions.post_editions;
    """)
