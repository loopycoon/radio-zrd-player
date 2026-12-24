"""Preserve an author's permanent withdrawal from future broadcast selection."""

from alembic import op

revision = "withdraw10"
down_revision = "reports09"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.broadcast_withdrawals (
            track_version_id text PRIMARY KEY CHECK(length(track_version_id) BETWEEN 1 AND 128),
            track_id uuid NOT NULL,
            upload_id uuid NOT NULL UNIQUE,
            owner_id uuid NOT NULL,
            was_allowed boolean NOT NULL,
            withdrawn_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        CREATE FUNCTION zrd_extensions.preserve_broadcast_withdrawals() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            RAISE EXCEPTION 'retain author broadcast withdrawals';
        END;
        $$;
        CREATE TRIGGER preserve_broadcast_withdrawals BEFORE UPDATE OR DELETE OR TRUNCATE
            ON zrd_extensions.broadcast_withdrawals
            FOR EACH STATEMENT EXECUTE FUNCTION zrd_extensions.preserve_broadcast_withdrawals();
        GRANT SELECT, INSERT ON zrd_extensions.broadcast_withdrawals TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.broadcast_withdrawals) THEN
                RAISE EXCEPTION 'retain author broadcast withdrawals';
            END IF;
        END $$;
        DROP TABLE zrd_extensions.broadcast_withdrawals;
        DROP FUNCTION zrd_extensions.preserve_broadcast_withdrawals();
    """)
