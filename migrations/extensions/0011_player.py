"""Per-account radio preferences. Compatible with all older application slots."""

from alembic import op

revision = "player11"
down_revision = "withdraw10"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.player_preferences (
            user_id uuid PRIMARY KEY,
            station_id text CHECK(station_id ~ '^[A-Za-z0-9_-]{1,128}$'),
            volume integer NOT NULL DEFAULT 15 CHECK(volume BETWEEN 0 AND 100),
            visualization text NOT NULL DEFAULT 'off' CHECK(visualization IN ('off','spectrum')),
            autoplay boolean NOT NULL DEFAULT true
        );
        GRANT SELECT, INSERT, UPDATE(station_id,volume,visualization,autoplay)
            ON zrd_extensions.player_preferences TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.player_preferences)
            THEN RAISE EXCEPTION 'retain player preferences'; END IF;
        END $$;
        DROP TABLE zrd_extensions.player_preferences;
    """)
