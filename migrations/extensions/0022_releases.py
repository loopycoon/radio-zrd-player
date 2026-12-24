"""Keep ordered release entries and cover references separate from the audio master."""

from alembic import op

revision = "releases22"
down_revision = "artist21"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.release_tracklists (
            release_id uuid PRIMARY KEY,
            owner_id uuid NOT NULL,
            entries jsonb NOT NULL CHECK (jsonb_typeof(entries)='array'),
            remix boolean NOT NULL,
            label varchar(256),
            cover uuid REFERENCES zrd_extensions.artwork(id)
        );
        CREATE INDEX release_art ON zrd_extensions.release_tracklists (cover) WHERE cover IS NOT NULL;
        GRANT SELECT, INSERT ON zrd_extensions.release_tracklists TO zrd_runtime;
        GRANT UPDATE(entries,remix,label,cover) ON zrd_extensions.release_tracklists TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.release_tracklists)
            THEN RAISE EXCEPTION 'retain release data'; END IF;
        END $$;
        DROP TABLE zrd_extensions.release_tracklists;
    """)
