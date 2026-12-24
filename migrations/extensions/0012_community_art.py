"""Images for publications keep their media private on application rollback."""

from alembic import op

revision = "art12"
down_revision = "player11"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.project_artwork (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(), owner_id uuid NOT NULL,
            kind text NOT NULL CHECK(kind='project'),
            state text NOT NULL DEFAULT 'sending' CHECK(state IN ('sending','ready','uncertain')),
            bot_id bigint, chat_id bigint, message_id bigint UNIQUE, file_id text, file_unique_id text,
            sha256 text NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
            mime_type text NOT NULL DEFAULT 'image/webp' CHECK(mime_type='image/webp'),
            size_bytes integer NOT NULL CHECK(size_bytes BETWEEN 1 AND 200000),
            width integer NOT NULL CHECK(width BETWEEN 1 AND 1280),
            height integer NOT NULL CHECK(height BETWEEN 1 AND 1280),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(owner_id,kind,sha256),
            CHECK(state<>'ready' OR (bot_id IS NOT NULL AND chat_id IS NOT NULL
                AND message_id>0 AND file_id IS NOT NULL AND file_unique_id IS NOT NULL))
        );
        CREATE INDEX project_art_owner ON zrd_extensions.project_artwork(owner_id,created_at);
        GRANT SELECT, INSERT, UPDATE(state,bot_id,chat_id,message_id,file_id,file_unique_id)
            ON zrd_extensions.project_artwork TO zrd_runtime;
        ALTER TABLE zrd_extensions.community_posts
            ADD COLUMN project_art_id uuid REFERENCES zrd_extensions.project_artwork(id),
            ADD COLUMN image_rights_at timestamptz,
            ADD CHECK(project_art_id IS NULL OR (image_id IS NULL AND image_rights_at IS NOT NULL));
        GRANT UPDATE(image_id,project_art_id,image_rights_at) ON zrd_extensions.community_posts TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.project_artwork)
               OR EXISTS (SELECT FROM zrd_extensions.community_posts WHERE image_rights_at IS NOT NULL)
            THEN RAISE EXCEPTION 'retain publication image data'; END IF;
        END $$;
        REVOKE UPDATE(image_id) ON zrd_extensions.community_posts FROM zrd_runtime;
        ALTER TABLE zrd_extensions.community_posts DROP COLUMN project_art_id, DROP COLUMN image_rights_at;
        DROP TABLE zrd_extensions.project_artwork;
    """)
