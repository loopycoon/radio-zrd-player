"""Personal notification settings and read receipts. Source events stay in their own tables."""

from alembic import op

revision = "notifications04"
down_revision = "profile03"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.notification_preferences (
            user_id uuid PRIMARY KEY,
            revision integer NOT NULL CHECK (revision>0),
            settings jsonb NOT NULL CHECK (jsonb_typeof(settings)='object')
        );
        CREATE TABLE zrd_extensions.notification_read (
            user_id uuid NOT NULL, event_id text NOT NULL,
            read_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(user_id,event_id),
            CHECK (char_length(event_id) BETWEEN 1 AND 100)
        );
        GRANT SELECT,INSERT,UPDATE(revision,settings)
            ON zrd_extensions.notification_preferences TO zrd_runtime;
        GRANT SELECT,INSERT ON zrd_extensions.notification_read TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.notification_preferences)
                OR EXISTS (SELECT FROM zrd_extensions.notification_read)
            THEN RAISE EXCEPTION 'retain notification preferences and receipts'; END IF;
        END $$;
        DROP TABLE zrd_extensions.notification_read, zrd_extensions.notification_preferences;
    """)
