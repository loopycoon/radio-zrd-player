"""Capture real collaboration decisions without copying private messages."""

from alembic import op

revision = "notify17"
down_revision = "correct16"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.community_response_events (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            post_id uuid NOT NULL,
            applicant_id uuid NOT NULL,
            state text NOT NULL CHECK(state IN ('accepted','declined','withdrawn','completed')),
            happened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE(post_id,applicant_id,state),
            FOREIGN KEY (post_id,applicant_id) REFERENCES zrd_extensions.community_responses(post_id,applicant_id)
        );
        CREATE INDEX community_response_event_recipient ON
            zrd_extensions.community_response_events(applicant_id,happened_at DESC);
        GRANT SELECT ON zrd_extensions.community_response_events TO zrd_runtime;

        CREATE FUNCTION zrd_extensions.capture_community_response_event() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            INSERT INTO zrd_extensions.community_response_events(post_id,applicant_id,state)
            VALUES(NEW.post_id,NEW.applicant_id,NEW.state) ON CONFLICT(post_id,applicant_id,state) DO NOTHING;
            RETURN NULL;
        END
        $$;
        REVOKE ALL ON FUNCTION zrd_extensions.capture_community_response_event() FROM PUBLIC;
        CREATE TRIGGER capture_community_response_event
          AFTER UPDATE OF state ON zrd_extensions.community_responses FOR EACH ROW
          WHEN (OLD.state IS DISTINCT FROM NEW.state AND NEW.state IN ('accepted','declined','withdrawn','completed'))
          EXECUTE FUNCTION zrd_extensions.capture_community_response_event();
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.community_response_events) THEN
                RAISE EXCEPTION 'retain collaboration decisions';
            END IF;
        END $$;
        DROP TRIGGER capture_community_response_event ON zrd_extensions.community_responses;
        DROP FUNCTION zrd_extensions.capture_community_response_event();
        DROP TABLE zrd_extensions.community_response_events;
    """)
