"""Per-artist receipts only; original comments, audio and vote history remain authoritative."""
from alembic import op

revision = "archive34"
down_revision = "votes33"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.feedback_positions (
            voter_id uuid NOT NULL, playback_session_id uuid NOT NULL, comment_hash bytea NOT NULL,
            position_ms integer NOT NULL CHECK(position_ms BETWEEN 0 AND 480000),
            PRIMARY KEY(voter_id,playback_session_id,comment_hash)
        );
        GRANT SELECT,INSERT ON zrd_extensions.feedback_positions TO zrd_runtime;
        CREATE TABLE zrd_extensions.feedback_receipts (
            artist_id uuid NOT NULL, review text NOT NULL CHECK(length(review) BETWEEN 32 AND 64),
            read_at timestamptz NOT NULL DEFAULT clock_timestamp(), useful boolean NOT NULL DEFAULT false,
            PRIMARY KEY(artist_id,review)
        );
        CREATE TABLE zrd_extensions.feedback_answers (
            moment_id uuid PRIMARY KEY REFERENCES zrd_extensions.moments(id),
            review text NOT NULL CHECK(length(review)=64),
            recipient uuid NOT NULL
        );
        CREATE INDEX feedback_answer_review ON zrd_extensions.feedback_answers(review);
        GRANT SELECT,INSERT,UPDATE(useful) ON zrd_extensions.feedback_receipts TO zrd_runtime;
        GRANT SELECT,INSERT ON zrd_extensions.feedback_answers TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.feedback_positions)
             OR EXISTS (SELECT FROM zrd_extensions.feedback_receipts) OR EXISTS (SELECT FROM zrd_extensions.feedback_answers)
            THEN RAISE EXCEPTION 'retain artist feedback actions'; END IF;
        END $$;
        DROP TABLE zrd_extensions.feedback_answers,zrd_extensions.feedback_receipts,zrd_extensions.feedback_positions;
    """)
