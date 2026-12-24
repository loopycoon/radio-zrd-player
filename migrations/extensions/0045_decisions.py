"""Append-only administrative decisions. Native visibility remains authoritative."""
from alembic import op

revision="materials45"
down_revision="notify44"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.material_decisions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(), stamp timestamptz NOT NULL DEFAULT clock_timestamp(),
            kind text NOT NULL CHECK(kind IN ('post','comment','moment','work','playlist','artist')),
            object_id uuid NOT NULL, owner_id uuid NOT NULL, actor uuid NOT NULL,
            action text NOT NULL CHECK(action IN ('taken','approved','clarify','returned','rejected',
                'hidden','trashed','restored','appeal','upheld','resubmit')),
            note text NOT NULL CHECK(length(note)<=1200),
            revision bigint NOT NULL CHECK(revision>0), previous text NOT NULL, blocked boolean NOT NULL,
            fingerprint bytea NOT NULL CHECK(octet_length(fingerprint)=32),
            CHECK (action IN ('taken','approved') OR length(btrim(note))>=3),
            UNIQUE(kind,object_id,revision)
        );
        CREATE INDEX decisions_owner ON zrd_extensions.material_decisions(owner_id,stamp DESC);
        GRANT SELECT, INSERT ON zrd_extensions.material_decisions TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN IF EXISTS (SELECT FROM zrd_extensions.material_decisions)
            THEN RAISE EXCEPTION 'retain material decisions'; END IF; END $$;
        DROP TABLE zrd_extensions.material_decisions;
    """)
