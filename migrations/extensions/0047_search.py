"""Optional account search preferences, separate from personal-radio filters."""
from alembic import op

revision = "search47"
down_revision = "details46"


def upgrade():
    op.execute("""
        ALTER TABLE zrd_extensions.preferences ADD COLUMN library_filters jsonb
            NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(library_filters)='object')
    """)


def downgrade():
    op.execute("""
        LOCK TABLE zrd_extensions.preferences IN ACCESS EXCLUSIVE MODE;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.preferences WHERE library_filters<>'{}'::jsonb)
            THEN RAISE EXCEPTION 'retain saved library search filters'; END IF;
        END $$;
        ALTER TABLE zrd_extensions.preferences DROP COLUMN library_filters;
    """)
