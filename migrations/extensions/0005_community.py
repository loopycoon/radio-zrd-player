"""People, classified posts, responses and follows in the isolated API schema."""

from alembic import op

revision = "community05"
down_revision = "notifications04"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.community_profiles (
            user_id uuid PRIMARY KEY,
            discoverable boolean NOT NULL,
            skills jsonb NOT NULL CHECK(jsonb_typeof(skills)='array'),
            formats jsonb NOT NULL CHECK(jsonb_typeof(formats)='array')
        );
        CREATE TABLE zrd_extensions.community_posts (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            author_id uuid NOT NULL,
            request_id uuid NOT NULL,
            kind text NOT NULL CHECK(kind IN ('boost','collaboration','release','event','experience')),
            title text NOT NULL CHECK(length(title) BETWEEN 1 AND 160),
            body text NOT NULL CHECK(length(body) BETWEEN 1 AND 2000),
            links jsonb NOT NULL CHECK(jsonb_typeof(links)='array'),
            image_id uuid REFERENCES zrd_extensions.artwork(id),
            place text,
            work_mode text CHECK(work_mode IN ('local','remote','either')),
            compensation text CHECK(compensation IN ('creative','barter','paid','arranged')),
            visibility text NOT NULL CHECK(visibility IN ('members','private')),
            state text NOT NULL DEFAULT 'open' CHECK(state IN ('open','closed','hidden')),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE(author_id,request_id),
            CHECK((kind='collaboration') = (work_mode IS NOT NULL AND compensation IS NOT NULL)),
            CHECK(work_mode IS DISTINCT FROM 'local' OR place IS NOT NULL)
        );
        CREATE INDEX community_posts_feed ON zrd_extensions.community_posts (kind,created_at DESC,id DESC);
        CREATE INDEX community_posts_author ON zrd_extensions.community_posts (author_id,created_at DESC);
        CREATE TABLE zrd_extensions.community_comments (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            post_id uuid NOT NULL REFERENCES zrd_extensions.community_posts(id),
            author_id uuid NOT NULL,
            request_id uuid NOT NULL,
            body text NOT NULL CHECK(length(body) BETWEEN 1 AND 1000),
            hidden boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE(post_id,author_id,request_id)
        );
        CREATE INDEX community_comments_post ON zrd_extensions.community_comments (post_id,created_at DESC,id DESC);
        CREATE INDEX community_comments_author ON zrd_extensions.community_comments (author_id,created_at DESC);
        CREATE TABLE zrd_extensions.community_responses (
            post_id uuid NOT NULL REFERENCES zrd_extensions.community_posts(id),
            applicant_id uuid NOT NULL,
            body text NOT NULL CHECK(length(body) BETWEEN 1 AND 1000),
            state text NOT NULL DEFAULT 'pending'
              CHECK(state IN ('pending','accepted','declined','withdrawn','completed')),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(post_id,applicant_id)
        );
        CREATE INDEX community_responses_author ON zrd_extensions.community_responses (applicant_id,created_at DESC);
        CREATE TABLE zrd_extensions.community_help (
            post_id uuid REFERENCES zrd_extensions.community_posts(id),
            helper_id uuid NOT NULL,
            body text NOT NULL CHECK(length(body) BETWEEN 1 AND 1000),
            confirmed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(post_id,helper_id)
        );
        CREATE INDEX community_help_author ON zrd_extensions.community_help (helper_id,created_at DESC);
        CREATE TABLE zrd_extensions.community_follows (
            user_id uuid NOT NULL,
            kind text NOT NULL CHECK(kind IN ('artist','genre','style','city','project')),
            subject text NOT NULL CHECK(length(subject) BETWEEN 1 AND 80),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(user_id,kind,subject)
        );
        CREATE TABLE zrd_extensions.community_saved (
            user_id uuid NOT NULL,
            post_id uuid NOT NULL REFERENCES zrd_extensions.community_posts(id),
            PRIMARY KEY(user_id,post_id)
        );
        GRANT SELECT,INSERT,UPDATE(discoverable,skills,formats) ON zrd_extensions.community_profiles TO zrd_runtime;
        GRANT SELECT,INSERT,UPDATE(state,visibility) ON zrd_extensions.community_posts TO zrd_runtime;
        GRANT SELECT,INSERT,UPDATE(hidden) ON zrd_extensions.community_comments TO zrd_runtime;
        GRANT SELECT,INSERT,UPDATE(state) ON zrd_extensions.community_responses TO zrd_runtime;
        GRANT SELECT,INSERT,UPDATE(confirmed_at) ON zrd_extensions.community_help TO zrd_runtime;
        GRANT SELECT,INSERT,DELETE ON zrd_extensions.community_follows,zrd_extensions.community_saved TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM zrd_extensions.community_profiles)
            OR EXISTS (SELECT FROM zrd_extensions.community_posts)
            OR EXISTS (SELECT FROM zrd_extensions.community_follows)
          THEN RAISE EXCEPTION 'retain community data'; END IF;
        END $$;
        DROP TABLE zrd_extensions.community_saved,zrd_extensions.community_follows,
          zrd_extensions.community_help,zrd_extensions.community_responses,
          zrd_extensions.community_comments,zrd_extensions.community_posts,
          zrd_extensions.community_profiles;
    """)
