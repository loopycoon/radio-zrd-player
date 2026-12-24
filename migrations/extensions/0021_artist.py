"""Private drafts, versioned profile publication and an optional pinned track."""

from alembic import op

revision = "artist21"
down_revision = "listeners20"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.artist_pages (
            user_id uuid PRIMARY KEY,
            revision integer NOT NULL CHECK(revision>0),
            hidden boolean NOT NULL DEFAULT false,
            draft jsonb, published jsonb, pinned uuid,
            CHECK (draft IS NULL OR jsonb_typeof(draft)='object'),
            CHECK (published IS NULL OR jsonb_typeof(published)='object')
        );
        GRANT SELECT, INSERT, UPDATE(revision,hidden,draft,published,pinned)
            ON zrd_extensions.artist_pages TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.artist_pages)
                THEN RAISE EXCEPTION 'retain artist page data'; END IF;
        END $$;
        DROP TABLE zrd_extensions.artist_pages;
    """)
