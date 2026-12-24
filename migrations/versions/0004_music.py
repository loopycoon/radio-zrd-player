"""Music in a user's profile. A release can point at an existing version."""

from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade():
    op.execute("""
        CREATE TABLE artist_profiles (
            user_id uuid PRIMARY KEY REFERENCES users(id), name text NOT NULL
        );
        CREATE TABLE tracks (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(), owner_id uuid NOT NULL REFERENCES users(id),
            visible boolean NOT NULL DEFAULT true, UNIQUE(id,owner_id)
        );
        CREATE INDEX tracks_by_artist ON tracks(owner_id);
        ALTER TABLE feedback_versions ADD UNIQUE(track_version_id,owner_id);
        CREATE TABLE track_versions (
            track_version_id text PRIMARY KEY,
            track_id uuid NOT NULL, owner_id uuid NOT NULL,
            title text NOT NULL, genre text NOT NULL, style text NOT NULL,
            cover_url text, bpm numeric CHECK(bpm>0), key text,
            version_no int NOT NULL CHECK(version_no>0),
            status text NOT NULL CHECK(status IN ('demo','finished','released')),
            approved_at timestamptz, withdrawn_at timestamptz,
            preview_allowed boolean NOT NULL DEFAULT false,
            telegram_file_id text, telegram_file_unique_id text, telegram_message_id bigint,
            bot_id bigint, chat_id bigint, sha256 text CHECK(sha256 ~ '^[0-9a-f]{64}$'),
            size_bytes bigint CHECK(size_bytes>0),
            UNIQUE(track_id,version_no), UNIQUE(track_version_id, owner_id),
            FOREIGN KEY(track_id,owner_id) REFERENCES tracks(id,owner_id),
            FOREIGN KEY(track_version_id,owner_id)
                REFERENCES feedback_versions(track_version_id,owner_id)
        );
        CREATE INDEX versions_by_artist ON track_versions(owner_id,approved_at DESC);
        CREATE TABLE releases (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(), owner_id uuid NOT NULL REFERENCES users(id),
            kind text NOT NULL CHECK(kind IN ('single','ep','album')),
            title text NOT NULL, release_date date NOT NULL, genre text NOT NULL, style text NOT NULL,
            cover_url text, links jsonb NOT NULL, visible boolean NOT NULL DEFAULT false,
            track_version_id text,
            FOREIGN KEY(track_version_id,owner_id)
                REFERENCES track_versions(track_version_id,owner_id)
        );
        CREATE INDEX release_order ON releases(owner_id,release_date DESC,id);
        CREATE TABLE release_favorites (
            user_id uuid REFERENCES users(id), release_id uuid REFERENCES releases(id),
            PRIMARY KEY(user_id, release_id)
        );
    """)


def downgrade():
    op.execute("""
        DROP TABLE release_favorites, releases, track_versions, tracks, artist_profiles;
        ALTER TABLE feedback_versions DROP CONSTRAINT feedback_versions_track_version_id_owner_id_key;
    """)
