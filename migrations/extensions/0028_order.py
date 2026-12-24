"""Owner-only display permutations and backwards-compatible release details."""

from alembic import op

revision = "order28"
down_revision = "moments27"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.artist_sequences (
            artist_id uuid NOT NULL,
            category text NOT NULL CHECK (category IN ('demos','releases')),
            items uuid[] NOT NULL,
            PRIMARY KEY(artist_id,category)
        );
        CREATE TABLE zrd_extensions.release_meta (
            release_id uuid PRIMARY KEY,
            owner_id uuid NOT NULL,
            lp boolean NOT NULL,
            description varchar(3000),
            genres jsonb NOT NULL CHECK (jsonb_typeof(genres)='array')
        );
        GRANT SELECT,INSERT ON zrd_extensions.artist_sequences,zrd_extensions.release_meta TO zrd_runtime;
        GRANT UPDATE(items) ON zrd_extensions.artist_sequences TO zrd_runtime;
        GRANT UPDATE(lp,description,genres) ON zrd_extensions.release_meta TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT FROM zrd_extensions.artist_sequences)
                OR EXISTS(SELECT FROM zrd_extensions.release_meta)
            THEN RAISE EXCEPTION 'retain artist ordering and metadata'; END IF;
        END $$;
        DROP TABLE zrd_extensions.artist_sequences,zrd_extensions.release_meta;
    """)
