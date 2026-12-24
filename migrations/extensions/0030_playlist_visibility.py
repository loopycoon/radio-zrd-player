"""Opt-in playlist sharing. Existing and older writers keep private defaults."""

from alembic import op

revision = "share30"
down_revision = "pro29"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.playlist_visibility (
            playlist_id uuid PRIMARY KEY REFERENCES zrd_extensions.playlists(id) ON DELETE CASCADE,
            is_public boolean NOT NULL DEFAULT false,
            description varchar(1500) NOT NULL DEFAULT '',
            changed_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        CREATE INDEX public_playlists ON zrd_extensions.playlist_visibility(changed_at DESC)
            WHERE is_public;
        CREATE TABLE zrd_extensions.saved_playlists (
            user_id uuid NOT NULL,
            playlist_id uuid NOT NULL REFERENCES zrd_extensions.playlists(id) ON DELETE CASCADE,
            saved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(user_id,playlist_id)
        );
        CREATE INDEX saved_playlist_links ON zrd_extensions.saved_playlists(playlist_id);
        CREATE TABLE zrd_extensions.playlist_art_rights (
            playlist_id uuid NOT NULL, revision bigint NOT NULL, owner_id uuid NOT NULL,
            artwork_id uuid NOT NULL, sha256 text NOT NULL, terms text NOT NULL,
            accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(playlist_id,revision)
        );
        CREATE TABLE zrd_extensions.release_albums (
            release_id uuid PRIMARY KEY, owner_id uuid NOT NULL,
            collection boolean NOT NULL DEFAULT false,
            participants jsonb NOT NULL DEFAULT '[]' CHECK(jsonb_typeof(participants)='array')
        );
        GRANT SELECT,INSERT,UPDATE(is_public,description,changed_at)
            ON zrd_extensions.playlist_visibility TO zrd_runtime;
        GRANT SELECT,INSERT,DELETE ON zrd_extensions.saved_playlists TO zrd_runtime;
        GRANT SELECT,INSERT ON zrd_extensions.playlist_art_rights TO zrd_runtime;
        GRANT SELECT,INSERT,UPDATE(collection,participants) ON zrd_extensions.release_albums TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT FROM zrd_extensions.playlist_visibility)
                OR EXISTS(SELECT FROM zrd_extensions.saved_playlists)
                OR EXISTS(SELECT FROM zrd_extensions.playlist_art_rights)
                OR EXISTS(SELECT FROM zrd_extensions.release_albums)
            THEN RAISE EXCEPTION 'retain shared collections and declarations'; END IF;
        END $$;
        DROP TABLE zrd_extensions.playlist_visibility,zrd_extensions.saved_playlists,
                   zrd_extensions.playlist_art_rights,zrd_extensions.release_albums;
    """)
