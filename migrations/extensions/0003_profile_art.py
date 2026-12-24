"""Preserve private profile covers even when an older application is restored."""

from alembic import op

revision = "profile03"
down_revision = "moderation02"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.profile_artwork (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(), owner_id uuid NOT NULL,
            kind text NOT NULL CHECK(kind='profile'),
            state text NOT NULL DEFAULT 'sending' CHECK(state IN ('sending','ready','uncertain')),
            bot_id bigint, chat_id bigint, message_id bigint UNIQUE, file_id text, file_unique_id text,
            sha256 text NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
            mime_type text NOT NULL DEFAULT 'image/webp' CHECK(mime_type='image/webp'),
            size_bytes integer NOT NULL CHECK(size_bytes BETWEEN 1 AND 180000),
            width integer NOT NULL CHECK(width BETWEEN 2 AND 1200),
            height integer NOT NULL CHECK(height BETWEEN 1 AND 600 AND width=height*2),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(owner_id,kind,sha256),
            CHECK(state<>'ready' OR (bot_id IS NOT NULL AND chat_id IS NOT NULL
                AND message_id>0 AND file_id IS NOT NULL AND file_unique_id IS NOT NULL))
        );
        CREATE INDEX profile_art_owner ON zrd_extensions.profile_artwork(owner_id,created_at);
        GRANT SELECT, INSERT, UPDATE(state,bot_id,chat_id,message_id,file_id,file_unique_id)
            ON zrd_extensions.profile_artwork TO zrd_runtime;
        ALTER TABLE zrd_extensions.artist_details
            ADD COLUMN profile_cover uuid REFERENCES zrd_extensions.profile_artwork(id),
            ADD COLUMN public_cover boolean NOT NULL DEFAULT false,
            ADD CHECK(profile_cover IS NOT NULL OR NOT public_cover);
        CREATE INDEX artist_profile_cover ON zrd_extensions.artist_details(profile_cover)
            WHERE profile_cover IS NOT NULL;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.profile_artwork)
            THEN RAISE EXCEPTION 'retain profile cover data'; END IF;
        END $$;
        ALTER TABLE zrd_extensions.artist_details DROP COLUMN public_cover, DROP COLUMN profile_cover;
        DROP TABLE zrd_extensions.profile_artwork;
    """)
