"""Professional work references existing audio, never copies tracks."""
from alembic import op

revision="works38"
down_revision="rights37"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.portfolio_works (
            id uuid PRIMARY KEY, owner_id uuid NOT NULL, title text NOT NULL,
            details jsonb NOT NULL, track_version_id text, second_version text,
            image_id uuid, hidden boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        CREATE INDEX portfolio_owner ON zrd_extensions.portfolio_works(owner_id,created_at DESC,id);
        CREATE INDEX portfolio_version ON zrd_extensions.portfolio_works(track_version_id);
        CREATE TABLE zrd_extensions.work_reviews (
            work_id uuid NOT NULL REFERENCES zrd_extensions.portfolio_works(id),
            partner_id uuid NOT NULL, decision text CHECK(decision IN ('accepted','declined','revoked')),
            decided_at timestamptz, PRIMARY KEY(work_id,partner_id)
        );
        GRANT SELECT,INSERT,UPDATE(hidden) ON zrd_extensions.portfolio_works TO zrd_runtime;
        GRANT SELECT,INSERT,UPDATE(decision,decided_at) ON zrd_extensions.work_reviews TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.portfolio_works) THEN
                RAISE EXCEPTION 'retain professional work and consent records';
            END IF;
        END $$;
        DROP TABLE zrd_extensions.work_reviews, zrd_extensions.portfolio_works;
    """)
