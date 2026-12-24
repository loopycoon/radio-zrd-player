"""Staff-only label pipeline and artist-specific requests."""

from alembic import op

revision = "label06"
down_revision = "community05"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.label_cases (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            artist_id uuid NOT NULL,
            version_id text CHECK(length(version_id) BETWEEN 1 AND 128),
            status text NOT NULL DEFAULT 'interested'
                CHECK(status IN ('interested','review','originals_requested','received',
                                 'negotiation','agreed','postponed','rejected')),
            revision bigint NOT NULL DEFAULT 1 CHECK(revision>0),
            created_by uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE NULLS NOT DISTINCT (artist_id,version_id)
        );
        CREATE INDEX label_case_order ON zrd_extensions.label_cases(updated_at DESC,id);
        CREATE TABLE zrd_extensions.label_notes (
            id uuid PRIMARY KEY,
            case_id uuid NOT NULL REFERENCES zrd_extensions.label_cases(id),
            actor_id uuid NOT NULL,
            message text NOT NULL CHECK(length(btrim(message)) BETWEEN 1 AND 1000),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        CREATE INDEX label_notes_by_case ON zrd_extensions.label_notes(case_id,created_at DESC,id);
        CREATE TABLE zrd_extensions.label_requests (
            id uuid PRIMARY KEY,
            case_id uuid NOT NULL REFERENCES zrd_extensions.label_cases(id),
            actor_id uuid NOT NULL,
            kind text NOT NULL CHECK(kind IN ('wav','cover','credits','contact')),
            message text NOT NULL CHECK(length(message)<=1000),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            received_at timestamptz,
            received_by uuid,
            CHECK((received_at IS NULL)=(received_by IS NULL))
        );
        CREATE INDEX label_requests_by_case ON zrd_extensions.label_requests(case_id,created_at DESC,id);
        CREATE UNIQUE INDEX label_one_pending_kind ON zrd_extensions.label_requests(case_id,kind)
            WHERE received_at IS NULL;
        GRANT SELECT, INSERT, UPDATE(status,revision,updated_at)
            ON zrd_extensions.label_cases TO zrd_runtime;
        GRANT SELECT, INSERT ON zrd_extensions.label_notes TO zrd_runtime;
        GRANT SELECT, INSERT, UPDATE(received_at,received_by)
            ON zrd_extensions.label_requests TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.label_cases)
            THEN RAISE EXCEPTION 'retain label records'; END IF;
        END $$;
        DROP TABLE zrd_extensions.label_requests,zrd_extensions.label_notes,zrd_extensions.label_cases;
    """)
