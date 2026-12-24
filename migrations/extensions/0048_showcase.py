"""Ordered references to the public portfolio. Media and consent stay on their source work."""
from alembic import op

revision = "showcase48"
down_revision = "search47"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.profile_showcase (
            owner_id uuid PRIMARY KEY,
            revision integer NOT NULL CHECK(revision>0),
            selection jsonb NOT NULL CHECK (
                jsonb_typeof(selection)='object'
                AND selection ?& ARRAY['music','photos']
                AND selection - 'music' - 'photos' = '{}'::jsonb
                AND jsonb_typeof(selection->'music')='array'
                AND jsonb_typeof(selection->'photos')='array'
                AND jsonb_array_length(selection->'music')<=10
                AND jsonb_array_length(selection->'photos')<=10
                AND octet_length(selection::text)<=2048
            )
        );
        GRANT SELECT, INSERT, UPDATE(selection,revision) ON zrd_extensions.profile_showcase TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.profile_showcase) THEN
                RAISE EXCEPTION 'retain profile showcases';
            END IF;
        END $$;
        DROP TABLE zrd_extensions.profile_showcase;
    """)
