"""Append-only editorial selections. Revisions reference compositions, never their media."""
from alembic import op

revision="top35"
down_revision="archive34"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.editorial (
            revision bigint PRIMARY KEY CHECK(revision>0),
            tracks uuid[] NOT NULL CHECK(cardinality(tracks)<=10 AND array_position(tracks,NULL) IS NULL),
            actor uuid NOT NULL,
            action text NOT NULL CHECK(action IN ('add','remove','replace','move')),
            target uuid NOT NULL,
            changed_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        GRANT SELECT,INSERT ON zrd_extensions.editorial TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.editorial) THEN
                RAISE EXCEPTION 'retain editorial history';
            END IF;
        END $$;
        DROP TABLE zrd_extensions.editorial;
    """)
