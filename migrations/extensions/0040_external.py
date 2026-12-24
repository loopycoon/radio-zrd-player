"""Opt-in co-authorship for portfolio credits, including externally hosted works."""
from alembic import op

revision = "external40"
down_revision = "projects39"


def upgrade():
    op.execute("""
        ALTER TABLE zrd_extensions.work_reviews
          ADD COLUMN contributor_role text CHECK (length(contributor_role) BETWEEN 1 AND 80),
          ADD COLUMN public_credit boolean NOT NULL DEFAULT false,
          ADD CONSTRAINT credit_consent CHECK (
            NOT public_credit OR (contributor_role IS NOT NULL AND decision IS NOT DISTINCT FROM 'accepted')
          ),
          ADD CONSTRAINT credit_explicit CHECK (
            contributor_role IS NULL OR decision IS DISTINCT FROM 'accepted' OR public_credit
          );
        CREATE INDEX work_review_partner ON zrd_extensions.work_reviews(partner_id,work_id);
        GRANT UPDATE(public_credit) ON zrd_extensions.work_reviews TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.work_reviews WHERE contributor_role IS NOT NULL)
            THEN RAISE EXCEPTION 'retain external work consents'; END IF;
        END $$;
        DROP INDEX zrd_extensions.work_review_partner;
        ALTER TABLE zrd_extensions.work_reviews DROP CONSTRAINT credit_consent,
            DROP CONSTRAINT credit_explicit,
           DROP COLUMN public_credit, DROP COLUMN contributor_role;
    """)
