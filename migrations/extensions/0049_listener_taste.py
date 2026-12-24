"""Optional listener bio and preferences. Older readers ignore the extra column."""
from alembic import op

revision="taste49"
down_revision="showcase48"


def upgrade():
    op.execute("""
        ALTER TABLE zrd_extensions.listener_profiles
          ADD COLUMN interests jsonb NOT NULL DEFAULT '{}'::jsonb
          CHECK(jsonb_typeof(interests)='object' AND octet_length(interests::text)<=16384);
        GRANT SELECT(interests), UPDATE(interests) ON zrd_extensions.listener_profiles TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
        IF EXISTS (SELECT FROM zrd_extensions.listener_profiles WHERE interests <> '{}'::jsonb)
            THEN RAISE EXCEPTION 'retain listener preferences'; END IF;
        END $$;
        ALTER TABLE zrd_extensions.listener_profiles DROP COLUMN interests;
    """)
