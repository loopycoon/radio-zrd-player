"""Public version-only conversations. Do not project or mutate feedback votes."""

from alembic import op

revision = "moments27"
down_revision = "library26"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.moment_streams (
            version text PRIMARY KEY,
            revision bigint NOT NULL DEFAULT 0,
            via_preview boolean NOT NULL DEFAULT false,
            peaks bytea CHECK (octet_length(peaks) BETWEEN 1 AND 1024)
        );
        CREATE TABLE zrd_extensions.moment_preferences (
            user_id uuid PRIMARY KEY, autoplay_comments boolean NOT NULL DEFAULT false
        );
        CREATE TABLE zrd_extensions.moments (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            author uuid NOT NULL, request_id uuid NOT NULL, fingerprint bytea NOT NULL,
            track_id uuid NOT NULL, version text NOT NULL, position_ms integer CHECK(position_ms>=0),
            playback_id uuid, parent_id uuid, root_id uuid,
            body text, emoji text, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            edited_at timestamptz, state text NOT NULL DEFAULT 'visible'
                CHECK(state IN ('visible','hidden','deleted')),
            CHECK ((body IS NULL)<>(emoji IS NULL)),
            CHECK (emoji IS NULL OR position_ms IS NOT NULL),
            CHECK ((parent_id IS NULL)=(root_id IS NULL)),
            UNIQUE (id,version), UNIQUE(author,request_id),
            FOREIGN KEY(parent_id,version) REFERENCES zrd_extensions.moments(id,version),
            FOREIGN KEY(root_id,version) REFERENCES zrd_extensions.moments(id,version)
        );
        CREATE INDEX moment_markers ON zrd_extensions.moments(version,position_ms,id)
            WHERE state='visible' AND root_id IS NULL;
        CREATE INDEX moment_comments ON zrd_extensions.moments(version,created_at DESC,id)
            WHERE state='visible';
        CREATE INDEX moment_writes ON zrd_extensions.moments(author,created_at);
        CREATE INDEX moment_replies ON zrd_extensions.moments(parent_id,created_at);
        CREATE INDEX moment_threads ON zrd_extensions.moments(root_id,created_at);
        CREATE UNIQUE INDEX moment_emoji_once
            ON zrd_extensions.moments(author,version,emoji,(position_ms/1000))
            WHERE emoji IS NOT NULL AND state<>'deleted';
        CREATE TABLE zrd_extensions.moment_reactions (
            moment uuid NOT NULL REFERENCES zrd_extensions.moments(id),
            author uuid NOT NULL, emoji text NOT NULL,
            active boolean NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(moment,author)
        );
        CREATE INDEX moment_reaction_writes ON zrd_extensions.moment_reactions(author,created_at);
        CREATE TABLE zrd_extensions.moment_reviews (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            report uuid NOT NULL, actor uuid NOT NULL, moment uuid NOT NULL REFERENCES zrd_extensions.moments(id),
            hidden boolean NOT NULL, reason text NOT NULL CHECK(length(reason) BETWEEN 3 AND 1000),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        GRANT SELECT,INSERT ON zrd_extensions.moment_streams,zrd_extensions.moments,
            zrd_extensions.moment_preferences,zrd_extensions.moment_reactions,
            zrd_extensions.moment_reviews TO zrd_runtime;
        GRANT UPDATE(revision,peaks,via_preview) ON zrd_extensions.moment_streams TO zrd_runtime;
        GRANT UPDATE(autoplay_comments) ON zrd_extensions.moment_preferences TO zrd_runtime;
        GRANT UPDATE(body,state,edited_at) ON zrd_extensions.moments TO zrd_runtime;
        GRANT UPDATE(active,emoji,created_at) ON zrd_extensions.moment_reactions TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM zrd_extensions.moments)
             OR EXISTS (SELECT FROM zrd_extensions.moment_preferences)
          THEN RAISE EXCEPTION 'keep timed comments and listener choices'; END IF;
        END $$;
        DROP TABLE zrd_extensions.moment_reviews,zrd_extensions.moment_reactions,
                   zrd_extensions.moments,zrd_extensions.moment_streams,zrd_extensions.moment_preferences;
    """)
