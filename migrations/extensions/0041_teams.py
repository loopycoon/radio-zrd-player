"""Extend the existing pair without changing a project's original response or ledger keys."""
from alembic import op

revision = "teams41"
down_revision = "external40"


def upgrade():
    op.execute("""
        ALTER TABLE zrd_extensions.collaboration_members
          ADD COLUMN member_key uuid NOT NULL DEFAULT gen_random_uuid() UNIQUE,
          ADD COLUMN participation text NOT NULL DEFAULT 'joined'
            CHECK (participation IN ('invited','joined','declined','withdrawn')),
          ADD COLUMN invited_at timestamptz,
          ADD COLUMN helps uuid,
          ADD CONSTRAINT collaboration_help_recipient FOREIGN KEY (project_id,helps)
            REFERENCES zrd_extensions.collaboration_members(project_id,user_id),
          ADD CONSTRAINT collaboration_no_self_help CHECK (helps<>user_id);
        CREATE INDEX collaboration_per_user ON zrd_extensions.collaboration_members(user_id,participation);
        ALTER TABLE zrd_extensions.collaboration_events ADD COLUMN subject uuid;
        CREATE TABLE zrd_extensions.collaboration_reviews (
            project_id uuid NOT NULL,
            author uuid NOT NULL, recipient uuid NOT NULL CHECK (author<>recipient),
            body text NOT NULL CHECK (length(btrim(body)) BETWEEN 1 AND 700),
            revision bigint NOT NULL CHECK (revision>0),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(project_id,author,recipient),
            FOREIGN KEY(project_id,author) REFERENCES zrd_extensions.collaboration_members(project_id,user_id),
            FOREIGN KEY(project_id,recipient) REFERENCES zrd_extensions.collaboration_members(project_id,user_id)
        );
        GRANT UPDATE(participation,helps) ON zrd_extensions.collaboration_members TO zrd_runtime;
        GRANT SELECT, INSERT, UPDATE(body,revision) ON zrd_extensions.collaboration_reviews TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT FROM zrd_extensions.collaboration_members WHERE invited_at IS NOT NULL OR helps IS NOT NULL)
              OR EXISTS(SELECT FROM zrd_extensions.collaboration_reviews)
              OR EXISTS(SELECT FROM zrd_extensions.collaboration_events WHERE subject IS NOT NULL)
            THEN RAISE EXCEPTION 'retain team history and reviews'; END IF;
        END $$;
        DROP TABLE zrd_extensions.collaboration_reviews;
        ALTER TABLE zrd_extensions.collaboration_events DROP COLUMN subject;
        DROP INDEX zrd_extensions.collaboration_per_user;
        ALTER TABLE zrd_extensions.collaboration_members
          DROP CONSTRAINT collaboration_help_recipient, DROP CONSTRAINT collaboration_no_self_help,
          DROP COLUMN member_key, DROP COLUMN participation, DROP COLUMN invited_at, DROP COLUMN helps;
    """)
