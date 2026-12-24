"""Immutable pre-claim upload cancellations."""

from alembic import op

revision = "upload14"
down_revision = "streams13"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.upload_cancellations (
            upload_id uuid PRIMARY KEY,
            owner_id uuid NOT NULL,
            cancelled_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        GRANT SELECT, INSERT ON zrd_extensions.upload_cancellations TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.upload_cancellations)
            THEN RAISE EXCEPTION 'retain upload cancellations'; END IF;
        END $$;
        DROP TABLE zrd_extensions.upload_cancellations;
    """)
