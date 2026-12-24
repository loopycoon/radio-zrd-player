"""Immutable evidence of the precise material and permissions affirmed by its owner."""
from alembic import op

revision = "rights37"
down_revision = "feed36"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.material_rights(
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            actor_id uuid NOT NULL,
            material text NOT NULL CHECK(length(material) BETWEEN 1 AND 40),
            object_id text NOT NULL CHECK(length(object_id) BETWEEN 1 AND 256),
            version text NOT NULL CHECK(length(version) BETWEEN 1 AND 256),
            sha256 text NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
            terms_revision text NOT NULL CHECK(length(terms_revision) BETWEEN 1 AND 64),
            permissions text[] NOT NULL CHECK(cardinality(permissions) BETWEEN 1 AND 32),
            acknowledged_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE(actor_id,material,object_id,version)
        );
        GRANT SELECT,INSERT ON zrd_extensions.material_rights TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT FROM zrd_extensions.material_rights)
            THEN RAISE EXCEPTION 'retain material rights evidence'; END IF;
        END $$;
        DROP TABLE zrd_extensions.material_rights;
    """)
