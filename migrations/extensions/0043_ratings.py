"""Only the specialist ranking uses these approved weights. No retroactive awards."""
from alembic import op

revision = "ratings43"
down_revision = "feed42"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.specialist_formulas (
            revision bigint PRIMARY KEY CHECK(revision>0),
            actor uuid NOT NULL,
            work_weight integer NOT NULL CHECK(work_weight BETWEEN 0 AND 1000),
            partner_weight integer NOT NULL CHECK(partner_weight BETWEEN 0 AND 1000),
            preview char(64) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        GRANT SELECT, INSERT ON zrd_extensions.specialist_formulas TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
          IF EXISTS(SELECT FROM zrd_extensions.specialist_formulas)
            THEN RAISE EXCEPTION 'retain approved coefficient history'; END IF;
        END $$;
        DROP TABLE zrd_extensions.specialist_formulas;
    """)
