"""Private moderation messages in the isolated schema."""

from alembic import op

revision = "moderation02"
down_revision = "studio01"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.moderation_messages (
            sequence bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            id uuid UNIQUE NOT NULL, upload_id uuid NOT NULL, actor_id uuid NOT NULL,
            kind text NOT NULL CHECK (kind IN ('clarification', 'answer', 'rejected')),
            message text NOT NULL CHECK (char_length(btrim(message)) BETWEEN 3 AND 1000),
            reply_to uuid REFERENCES zrd_extensions.moderation_messages(id),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            CHECK ((kind='answer') = (reply_to IS NOT NULL)),
            UNIQUE(reply_to)
        );
        CREATE INDEX moderation_messages_upload ON
            zrd_extensions.moderation_messages(upload_id, sequence DESC);
        GRANT SELECT, INSERT ON zrd_extensions.moderation_messages TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM zrd_extensions.moderation_messages)
          THEN RAISE EXCEPTION 'retain moderation messages'; END IF;
        END $$;
        DROP TABLE zrd_extensions.moderation_messages;
    """)
