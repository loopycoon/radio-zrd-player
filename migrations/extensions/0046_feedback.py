"""Private feedback stays outside all public comments, waves, vote sources and exports."""
from alembic import op

revision = "details46"
down_revision = "materials45"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.feedback_details (
            id uuid PRIMARY KEY,
            author uuid NOT NULL,
            request_id uuid NOT NULL,
            fingerprint bytea NOT NULL CHECK(octet_length(fingerprint)=32),
            track_id uuid NOT NULL,
            version text NOT NULL,
            airing uuid,
            position_ms integer CHECK(position_ms>=0 AND position_ms<480000),
            public_id uuid,
            reply_to uuid,
            fields jsonb NOT NULL CHECK(jsonb_typeof(fields)='object'
                AND fields<>'{}'::jsonb AND length(fields::text)<=8192),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE(author,request_id),
            UNIQUE(id,version),
            CHECK(public_id IS NULL OR (public_id=id AND reply_to IS NULL)),
            CHECK(reply_to IS NULL OR reply_to<>id),
            FOREIGN KEY(public_id,version) REFERENCES zrd_extensions.moments(id,version),
            FOREIGN KEY(reply_to,version) REFERENCES zrd_extensions.feedback_details(id,version)
        );
        CREATE INDEX feedback_private_version ON zrd_extensions.feedback_details(version,created_at)
            WHERE public_id IS NULL;
        CREATE INDEX feedback_detail_limit ON zrd_extensions.feedback_details(author,created_at);
        CREATE INDEX feedback_detail_answers ON zrd_extensions.feedback_details(reply_to)
            WHERE reply_to IS NOT NULL;
        GRANT SELECT,INSERT ON zrd_extensions.feedback_details TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.feedback_details)
            THEN RAISE EXCEPTION 'retain structured feedback'; END IF;
        END $$;
        DROP TABLE zrd_extensions.feedback_details;
    """)
