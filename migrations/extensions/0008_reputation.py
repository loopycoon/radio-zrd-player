"""Reputation awarded from authorized, immutable confirmations."""

from alembic import op

revision = "reputation08"
down_revision = "forum07"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.reputation_events (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            kind text NOT NULL CHECK(kind IN ('useful_review_by_author','useful_review_by_moderator',
                                             'confirmed_collaboration','confirmed_project_support')),
            source_id text NOT NULL CHECK(length(source_id) BETWEEN 1 AND 64),
            beneficiary_id uuid NOT NULL,
            actor_id uuid NOT NULL,
            points integer NOT NULL CHECK(points>=0),
            config_revision bigint NOT NULL CHECK(config_revision>0),
            evidence text CHECK(evidence IN ('completed','work','materials','consultation')),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE(kind,source_id,beneficiary_id),
            CHECK(beneficiary_id<>actor_id)
        );
        CREATE INDEX reputation_by_user ON
            zrd_extensions.reputation_events(beneficiary_id,created_at DESC,id);
        GRANT SELECT, INSERT ON zrd_extensions.reputation_events TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.reputation_events)
            THEN RAISE EXCEPTION 'retain confirmed reputation'; END IF;
        END $$;
        DROP TABLE zrd_extensions.reputation_events;
    """)
