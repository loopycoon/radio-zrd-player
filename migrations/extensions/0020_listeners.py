"""Listener preferences stay separate from Telegram identity and artist pages."""

from alembic import op

revision = "listeners20"
down_revision = "directory19"


def upgrade():
    op.execute("""
        ALTER TABLE zrd_extensions.directory_pending ADD COLUMN photo_url varchar(1024);
        ALTER TABLE zrd_extensions.account_directory
            ADD COLUMN photo_url varchar(1024), ADD COLUMN photo_captured_at timestamptz;
        GRANT UPDATE(photo_url,photo_captured_at) ON zrd_extensions.account_directory TO zrd_runtime;

        CREATE TABLE zrd_extensions.listener_profiles (
            user_id uuid PRIMARY KEY,
            display_name varchar(160) NOT NULL DEFAULT '',
            avatar uuid REFERENCES zrd_extensions.artwork(id),
            public_name boolean NOT NULL DEFAULT false,
            public_username boolean NOT NULL DEFAULT false,
            public_photo boolean NOT NULL DEFAULT false,
            public_city boolean NOT NULL DEFAULT false,
            public_links boolean NOT NULL DEFAULT false,
            links jsonb NOT NULL DEFAULT '[]' CHECK(jsonb_typeof(links)='array')
        );
        GRANT SELECT,INSERT,UPDATE(display_name,avatar,public_name,public_username,public_photo,public_city,
            public_links,links) ON zrd_extensions.listener_profiles TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.listener_profiles)
               OR EXISTS (SELECT FROM zrd_extensions.directory_pending WHERE photo_url IS NOT NULL)
               OR EXISTS (SELECT FROM zrd_extensions.account_directory WHERE photo_url IS NOT NULL)
            THEN RAISE EXCEPTION 'retain listener data'; END IF;
        END $$;
        DROP TABLE zrd_extensions.listener_profiles;
        ALTER TABLE zrd_extensions.account_directory DROP COLUMN photo_url, DROP COLUMN photo_captured_at;
        ALTER TABLE zrd_extensions.directory_pending DROP COLUMN photo_url;
    """)
