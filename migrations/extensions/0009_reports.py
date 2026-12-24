"""Extend existing complaint receipts and preserve their decision history."""

from alembic import op

revision = "reports09"
down_revision = "reputation08"


def upgrade():
    op.execute("""
        ALTER TABLE zrd_extensions.cases
            ALTER COLUMN version_id DROP NOT NULL,
            ADD COLUMN report_kind text NOT NULL DEFAULT 'track'
                CHECK(report_kind IN ('track','comment','profile','project')),
            ADD COLUMN report_target text CHECK(length(report_target) BETWEEN 1 AND 128),
            ADD COLUMN report_category text
                CHECK(report_category IN ('rights','genre','spam','abuse','manipulation','fraud','other')),
            ADD CHECK((report_kind='track' AND version_id IS NOT NULL AND report_target IS NULL) OR
                      (kind='complaint' AND report_kind<>'track' AND version_id IS NULL AND report_target IS NOT NULL)),
            ADD CHECK(kind='complaint' OR report_category IS NULL);
        CREATE UNIQUE INDEX cases_report_receipt ON zrd_extensions.cases(report_kind,report_target,creator)
            WHERE kind='complaint' AND report_kind<>'track';
        CREATE INDEX reports_owner ON zrd_extensions.cases(creator,created_at DESC,id)
            WHERE kind='complaint';
        CREATE INDEX reports_subject ON zrd_extensions.cases(artist,created_at DESC,id)
            WHERE kind='complaint';
        CREATE TABLE zrd_extensions.report_actions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            case_id uuid NOT NULL REFERENCES zrd_extensions.cases(id),
            actor_id uuid NOT NULL,
            phase text NOT NULL CHECK(phase IN ('decision','appeal','review')),
            outcome text,
            reason text NOT NULL CHECK(length(btrim(reason)) BETWEEN 3 AND 1500),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE(case_id,phase),
            CHECK((phase='appeal' AND outcome IS NULL) OR (outcome IS NOT NULL AND (
                (phase='decision' AND outcome IN ('supported','dismissed')) OR
                (phase='review' AND outcome IN ('uphold','overturn')))))
        );
        GRANT SELECT, INSERT ON zrd_extensions.report_actions TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.report_actions) OR
               EXISTS (SELECT FROM zrd_extensions.cases WHERE report_kind<>'track' OR report_category IS NOT NULL)
            THEN RAISE EXCEPTION 'retain complaint and appeal history'; END IF;
        END $$;
        DROP TABLE zrd_extensions.report_actions;
        DROP INDEX zrd_extensions.reports_subject,zrd_extensions.reports_owner;
        ALTER TABLE zrd_extensions.cases DROP COLUMN report_kind,
            DROP COLUMN report_target,DROP COLUMN report_category,
            ALTER COLUMN version_id SET NOT NULL;
    """)
