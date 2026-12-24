"""Private collections use stable track IDs, independent of ratings and releases."""

from alembic import op

revision = "library26"
down_revision = "ai25"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.track_favorites (
            user_id uuid NOT NULL,
            track_id uuid NOT NULL,
            added_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(user_id,track_id)
        );
        CREATE INDEX favorite_order ON zrd_extensions.track_favorites(user_id,added_at DESC,track_id);
        CREATE TABLE zrd_extensions.playlists (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            name varchar(160) NOT NULL CHECK (length(btrim(name)) > 0),
            cover uuid REFERENCES zrd_extensions.artwork(id),
            revision bigint NOT NULL DEFAULT 1 CHECK (revision>0),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        CREATE INDEX playlist_owner ON zrd_extensions.playlists(owner_id,created_at DESC);
        CREATE INDEX playlist_art ON zrd_extensions.playlists(cover) WHERE cover IS NOT NULL;
        CREATE TABLE zrd_extensions.playlist_tracks (
            playlist_id uuid NOT NULL REFERENCES zrd_extensions.playlists(id) ON DELETE CASCADE,
            track_id uuid NOT NULL,
            position bigint NOT NULL CHECK (position>0),
            PRIMARY KEY (playlist_id,track_id),
            UNIQUE (playlist_id,position) DEFERRABLE INITIALLY DEFERRED
        );
        GRANT SELECT, INSERT, DELETE ON zrd_extensions.track_favorites, zrd_extensions.playlists,
            zrd_extensions.playlist_tracks TO zrd_runtime;
        GRANT UPDATE(name,cover,revision) ON zrd_extensions.playlists TO zrd_runtime;
        GRANT UPDATE(position) ON zrd_extensions.playlist_tracks TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.track_favorites)
                OR EXISTS (SELECT FROM zrd_extensions.playlists)
            THEN RAISE EXCEPTION 'retain private music collections'; END IF;
        END $$;
        DROP TABLE zrd_extensions.playlist_tracks, zrd_extensions.playlists,
                   zrd_extensions.track_favorites;
    """)
