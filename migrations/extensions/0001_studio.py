"""API extensions only. The installer provisions this isolated schema and its owner."""
import json

from alembic import op
from sqlalchemy import text

revision = "studio01"
down_revision = None

GENRES = ["Trip-hop", "Downtempo", "Hip-hop", "Electronic", "Techno", "House", "Deep House",
          "Minimal", "Ambient", "Breakbeat", "Drum & Bass", "Progressive", "Psytechno",
          "Dub Techno", "Experimental"]
STYLES = ["Dark Trip-hop", "Hypnotic Techno", "Deep Minimal", "Organic House", "Illbient",
          "Lo-fi", "Dubby", "Atmospheric", "Industrial", "Melodic"]


def upgrade():
    # The extension account cannot mutate or create objects in the core schema.
    op.execute("""
        CREATE TABLE zrd_extensions.artwork (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(), owner_id uuid NOT NULL,
          kind text NOT NULL CHECK(kind IN ('cover','avatar')),
          state text NOT NULL DEFAULT 'sending' CHECK(state IN ('sending','ready','uncertain')),
          bot_id bigint, chat_id bigint, message_id bigint UNIQUE, file_id text, file_unique_id text,
          sha256 text NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
          mime_type text NOT NULL DEFAULT 'image/webp' CHECK(mime_type='image/webp'),
          size_bytes integer NOT NULL CHECK(size_bytes BETWEEN 1 AND
            CASE kind WHEN 'avatar' THEN 80000 ELSE 150000 END),
          width integer NOT NULL CHECK(width BETWEEN 1 AND
            CASE kind WHEN 'avatar' THEN 512 ELSE 800 END),
          height integer NOT NULL CHECK(height=width),
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE(owner_id,kind,sha256),
          CHECK(state<>'ready' OR (bot_id IS NOT NULL AND chat_id IS NOT NULL
            AND message_id>0 AND file_id IS NOT NULL AND file_unique_id IS NOT NULL))
        );
        CREATE INDEX art_owner ON zrd_extensions.artwork(owner_id,created_at);
        CREATE TABLE zrd_extensions.upload_details (
          upload_id uuid PRIMARY KEY, details jsonb NOT NULL,
          cover uuid REFERENCES zrd_extensions.artwork(id)
        );
        CREATE INDEX art_cover ON zrd_extensions.upload_details(cover);
        CREATE TABLE zrd_extensions.artist_details (
          user_id uuid PRIMARY KEY, info jsonb NOT NULL,
          avatar uuid REFERENCES zrd_extensions.artwork(id)
        );
        CREATE TABLE zrd_extensions.vocabulary (
          revision integer PRIMARY KEY, genres jsonb NOT NULL, styles jsonb NOT NULL,
          editor uuid, changed_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE TABLE zrd_extensions.preferences (
          user_id uuid PRIMARY KEY, filters jsonb NOT NULL DEFAULT '{}',
          recent jsonb NOT NULL DEFAULT '[]', favorites jsonb NOT NULL DEFAULT '{}'
        );
        CREATE TABLE zrd_extensions.listens (
          event_id uuid PRIMARY KEY, user_id uuid NOT NULL, version_id text NOT NULL,
          heard_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX listens_user ON zrd_extensions.listens(user_id,heard_at DESC);
        CREATE INDEX listens_track ON zrd_extensions.listens(version_id);
        CREATE TABLE zrd_extensions.cases (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(), version_id text NOT NULL,
          creator uuid NOT NULL, artist uuid NOT NULL,
          kind text NOT NULL CHECK(kind IN ('complaint','originals')),
          reason text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE(version_id,creator,kind)
        );
        GRANT SELECT,INSERT,UPDATE(state,bot_id,chat_id,message_id,file_id,file_unique_id)
             ON zrd_extensions.artwork TO zrd_runtime;
        GRANT SELECT,INSERT ON zrd_extensions.upload_details, zrd_extensions.vocabulary,
             zrd_extensions.cases,zrd_extensions.listens TO zrd_runtime;
        GRANT SELECT,INSERT,UPDATE ON zrd_extensions.artist_details,
             zrd_extensions.preferences TO zrd_runtime;
    """)
    op.get_bind().execute(text("""
        INSERT INTO zrd_extensions.vocabulary(revision,genres,styles)
        VALUES(1,CAST(:genres AS jsonb),CAST(:styles AS jsonb))
    """), {"genres": json.dumps(GENRES), "styles": json.dumps(STYLES)})


def downgrade():
    # Application rollback leaves data intact. Refuse destructive DDL after the first write.
    op.execute("""
        DO $$ BEGIN
          IF EXISTS(SELECT FROM zrd_extensions.artwork)
             OR EXISTS(SELECT FROM zrd_extensions.vocabulary WHERE revision>1)
             OR EXISTS(SELECT FROM zrd_extensions.upload_details)
             OR EXISTS(SELECT FROM zrd_extensions.artist_details)
             OR EXISTS(SELECT FROM zrd_extensions.preferences)
             OR EXISTS(SELECT FROM zrd_extensions.listens)
             OR EXISTS(SELECT FROM zrd_extensions.cases)
          THEN RAISE EXCEPTION 'retain studio data'; END IF;
        END $$;
        DROP TABLE zrd_extensions.cases, zrd_extensions.listens, zrd_extensions.preferences,
            zrd_extensions.vocabulary, zrd_extensions.artist_details,
            zrd_extensions.upload_details, zrd_extensions.artwork;
    """)
