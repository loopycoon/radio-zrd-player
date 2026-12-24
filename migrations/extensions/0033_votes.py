"""Comments linked to votes without inventing an airing for individual playback."""

from alembic import op

revision = "votes33"
down_revision = "labels32"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.version_votes (
            voter_id uuid NOT NULL, request_id uuid NOT NULL,
            track_version_id text NOT NULL,
            value smallint NOT NULL CHECK(value IN (-1,1)),
            active boolean NOT NULL,
            source_moment uuid, source_playback uuid, comment_hash bytea,
            origin_playback uuid, origin_selection text,
            CHECK ((origin_playback IS NULL AND origin_selection IS NULL) OR
                (origin_playback IS NOT NULL AND origin_selection IS NOT NULL
                    AND origin_selection IN ('history','cursor'))),
            revision bigint NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(voter_id,request_id),
            FOREIGN KEY(source_moment,track_version_id) REFERENCES zrd_extensions.moments(id,version),
            CHECK ((source_moment IS NOT NULL AND source_playback IS NULL AND comment_hash IS NULL)
                OR (source_moment IS NULL AND source_playback IS NOT NULL AND comment_hash IS NOT NULL
                    AND octet_length(comment_hash)=32))
        );
        CREATE UNIQUE INDEX one_version_vote ON zrd_extensions.version_votes(voter_id,track_version_id)
            WHERE active;
        CREATE INDEX version_vote_totals ON zrd_extensions.version_votes(track_version_id,value)
            WHERE active;
        CREATE INDEX active_moment_votes ON zrd_extensions.version_votes(source_moment)
            WHERE active AND source_moment IS NOT NULL;
        GRANT SELECT,INSERT,UPDATE(active) ON zrd_extensions.version_votes TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT FROM zrd_extensions.version_votes)
            THEN RAISE EXCEPTION 'retain listener reviews'; END IF;
        END $$;
        DROP TABLE zrd_extensions.version_votes;
    """)
