"""A short-lived compatibility lease issued only by the upgraded station process."""
from alembic import op

revision = "readers24"
down_revision = "publish23"


def upgrade():
    op.execute("""
        CREATE INDEX publication_clock ON zrd_extensions.track_publications(published_at DESC);
        CREATE TABLE zrd_extensions.publication_readers(
            station_id text PRIMARY KEY,
            generation text NOT NULL,
            contract integer NOT NULL,
            ready_at timestamptz NOT NULL
        );
        GRANT SELECT, INSERT, UPDATE(generation,contract,ready_at)
            ON zrd_extensions.publication_readers TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM zrd_extensions.track_publications)
          THEN RAISE EXCEPTION 'published heads require compatible readers'; END IF;
        END $$;
        DROP TABLE zrd_extensions.publication_readers;
        DROP INDEX zrd_extensions.publication_clock;
    """)
