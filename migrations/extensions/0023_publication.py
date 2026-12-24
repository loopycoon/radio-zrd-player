"""A single verified head per musical version plus a durable review and delivery journal."""

from alembic import op

revision = "publish23"
down_revision = "releases22"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.track_publication_attempts (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            request_id uuid NOT NULL,
            track_version_id text NOT NULL,
            revision bigint NOT NULL CHECK (revision>0),
            base_revision bigint NOT NULL CHECK (base_revision>=0 AND base_revision<revision),
            status text NOT NULL CHECK (status IN
                ('pending','sending','verifying','uncertain','failed','rejected','published','obsolete')),
            reviewer_id uuid CHECK (reviewer_id<>owner_id),
            reason text CHECK (length(reason) BETWEEN 3 AND 1000),
            receipt jsonb CHECK (jsonb_typeof(receipt)='object'),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE(owner_id,request_id),
            UNIQUE(track_version_id,revision),
            FOREIGN KEY(track_version_id,revision)
              REFERENCES zrd_extensions.track_edit_drafts(track_version_id,revision),
            CHECK (status NOT IN ('verifying','published') OR receipt IS NOT NULL),
            CHECK (status<>'rejected' OR reason IS NOT NULL)
        );
        CREATE INDEX pending_track_publications
            ON zrd_extensions.track_publication_attempts(created_at,id)
            WHERE status IN ('pending','sending','uncertain','failed','verifying');
        CREATE TABLE zrd_extensions.track_publication_events (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            attempt_id uuid NOT NULL REFERENCES zrd_extensions.track_publication_attempts(id),
            actor_id uuid NOT NULL,
            status text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        CREATE INDEX track_publication_history
            ON zrd_extensions.track_publication_events(attempt_id,created_at);
        CREATE TABLE zrd_extensions.track_publications (
            track_version_id text PRIMARY KEY,
            track_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            revision bigint NOT NULL,
            source_sha256 text NOT NULL CHECK(length(source_sha256)=64),
            document jsonb NOT NULL CHECK(jsonb_typeof(document)='object'),
            receipt jsonb NOT NULL CHECK(jsonb_typeof(receipt)='object'),
            published_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            FOREIGN KEY(track_version_id,revision)
              REFERENCES zrd_extensions.track_publication_attempts(track_version_id,revision)
        );
        GRANT SELECT,INSERT ON zrd_extensions.track_publication_attempts,
            zrd_extensions.track_publication_events,zrd_extensions.track_publications TO zrd_runtime;
        GRANT UPDATE(status,reviewer_id,reason,receipt,changed_at)
            ON zrd_extensions.track_publication_attempts TO zrd_runtime;
        GRANT UPDATE(revision,document,receipt,published_at)
            ON zrd_extensions.track_publications TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.track_publication_attempts)
            THEN RAISE EXCEPTION 'retain publication history'; END IF;
        END $$;
        DROP TABLE zrd_extensions.track_publications,
            zrd_extensions.track_publication_events,zrd_extensions.track_publication_attempts;
    """)
