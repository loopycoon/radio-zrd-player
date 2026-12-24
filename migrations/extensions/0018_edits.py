"""Private, append-only metadata revisions. The on-air catalogue is never mutated."""

from alembic import op

revision = "edits18"
down_revision = "notify17"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.track_edit_drafts (
            track_version_id text NOT NULL,
            track_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            revision bigint NOT NULL CHECK (revision > 0),
            request_id uuid NOT NULL,
            body_hash bytea NOT NULL CHECK (octet_length(body_hash)=32),
            source_sha256 text NOT NULL CHECK (length(source_sha256)=64),
            document jsonb NOT NULL CHECK (jsonb_typeof(document)='object'),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(track_version_id, revision),
            UNIQUE(owner_id, request_id)
        );
        GRANT SELECT, INSERT ON zrd_extensions.track_edit_drafts TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.track_edit_drafts)
            THEN RAISE EXCEPTION 'retain author drafts'; END IF;
        END $$;
        DROP TABLE zrd_extensions.track_edit_drafts;
    """)
