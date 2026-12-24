"""Keep original credits and any full compensation for one confirmed contribution."""

from alembic import op

revision = "correct16"
down_revision = "rotation15"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.reputation_corrections (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            source_id text NOT NULL,
            beneficiary_id uuid NOT NULL,
            kind text NOT NULL,
            points bigint NOT NULL CHECK(points <= 0),
            actor_id uuid NOT NULL,
            reason text NOT NULL CHECK (reason IN ('mistake','unconfirmed','duplicate')),
            config_revision bigint NOT NULL CHECK(config_revision>0),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE(source_id,beneficiary_id),
            FOREIGN KEY(kind,source_id,beneficiary_id)
                REFERENCES zrd_extensions.reputation_events(kind,source_id,beneficiary_id)
        );
        CREATE INDEX corrections_person ON
            zrd_extensions.reputation_corrections(beneficiary_id,created_at DESC,id);
        CREATE VIEW zrd_extensions.effective_reputation WITH (security_invoker = true) AS
            SELECT e.* FROM zrd_extensions.reputation_events e
            WHERE NOT EXISTS (
                SELECT FROM zrd_extensions.reputation_corrections c
                WHERE c.beneficiary_id=e.beneficiary_id AND c.source_id=e.source_id
            );
        GRANT SELECT, INSERT ON zrd_extensions.reputation_corrections TO zrd_runtime;
        GRANT SELECT ON zrd_extensions.effective_reputation TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.reputation_corrections)
            THEN RAISE EXCEPTION 'retain confirmed reputation corrections'; END IF;
        END $$;
        DROP VIEW zrd_extensions.effective_reputation;
        DROP TABLE zrd_extensions.reputation_corrections;
    """)
