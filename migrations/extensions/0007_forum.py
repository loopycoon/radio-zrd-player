"""Versioned forum bindings and a local-only publication queue."""

from alembic import op

revision = "forum07"
down_revision = "label06"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.forum_settings (
            revision bigint PRIMARY KEY CHECK(revision>=0),
            id uuid UNIQUE NOT NULL DEFAULT gen_random_uuid(),
            queue_enabled boolean NOT NULL,
            bindings jsonb NOT NULL CHECK(jsonb_typeof(bindings)='object'),
            actor_id uuid,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        INSERT INTO zrd_extensions.forum_settings(revision,queue_enabled,bindings) VALUES (0,false,'{}');
        CREATE TABLE zrd_extensions.forum_queue (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            kind text NOT NULL CHECK(kind IN ('airing','chart','release','community_release','event',
                                              'experience','boost','collaboration')),
            source_key text NOT NULL CHECK(char_length(source_key) BETWEEN 1 AND 100),
            revision bigint NOT NULL REFERENCES zrd_extensions.forum_settings(revision),
            forum_id bigint NOT NULL CHECK(forum_id=-1000000008102),
            thread_id integer NOT NULL CHECK(thread_id>0),
            digest text UNIQUE NOT NULL CHECK(digest ~ '^[0-9a-f]{64}$'),
            card jsonb NOT NULL CHECK(jsonb_typeof(card)='object'),
            state text NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','cancelled')),
            queued_by uuid NOT NULL,
            queued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            cancelled_at timestamptz, cancelled_by uuid,
            UNIQUE(kind,source_key),
            CHECK((state='cancelled') = (cancelled_at IS NOT NULL AND cancelled_by IS NOT NULL))
        );
        CREATE INDEX forum_queue_time ON zrd_extensions.forum_queue(queued_at DESC,id);
        GRANT SELECT,INSERT ON zrd_extensions.forum_settings,zrd_extensions.forum_queue TO zrd_runtime;
        GRANT UPDATE(state,cancelled_at,cancelled_by) ON zrd_extensions.forum_queue TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.forum_settings WHERE revision>0)
                OR EXISTS (SELECT FROM zrd_extensions.forum_queue)
            THEN RAISE EXCEPTION 'retain forum configuration and queue'; END IF;
        END $$;
        DROP TABLE zrd_extensions.forum_queue, zrd_extensions.forum_settings;
    """)
