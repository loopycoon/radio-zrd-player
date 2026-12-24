"""Staff directory. Never alter the core identity or session schema."""

from alembic import op

revision = "directory19"
down_revision = "edits18"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.directory_pending (
            digest text PRIMARY KEY CHECK (digest ~ '^[0-9a-f]{64}$'),
            signed_at bigint NOT NULL,
            captured_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            expires_at timestamptz NOT NULL,
            first_name varchar(256), last_name varchar(256), username varchar(64)
        );
        CREATE INDEX directory_pending_expiry ON zrd_extensions.directory_pending(expires_at);

        CREATE TABLE zrd_extensions.account_directory (
            user_id uuid PRIMARY KEY,
            first_name varchar(256), last_name varchar(256), username varchar(64),
            signed_at bigint, captured_at timestamptz,
            last_login_at timestamptz,
            membership_confirmed boolean NOT NULL,
            membership_checked_at timestamptz NOT NULL,
            checked_config uuid NOT NULL,
            CHECK ((signed_at IS NULL) = (captured_at IS NULL))
        );
        GRANT SELECT, INSERT, DELETE ON zrd_extensions.directory_pending TO zrd_runtime;
        GRANT SELECT, INSERT, UPDATE(first_name,last_name,username,signed_at,captured_at,
            last_login_at,membership_confirmed,membership_checked_at,checked_config)
            ON zrd_extensions.account_directory TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.account_directory)
               OR EXISTS (SELECT FROM zrd_extensions.directory_pending)
            THEN RAISE EXCEPTION 'retain directory data'; END IF;
        END $$;
        DROP TABLE zrd_extensions.directory_pending, zrd_extensions.account_directory;
    """)
