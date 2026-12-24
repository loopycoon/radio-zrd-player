"""Closed station. Keep rights, transfer state and moderation separate from the public profile."""

from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade():
    op.execute("""
        ALTER TABLE track_versions ADD COLUMN broadcast_allowed boolean NOT NULL DEFAULT false;
        CREATE TABLE live_uploads (
            upload_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            request_id uuid NOT NULL, owner_id uuid NOT NULL REFERENCES users(id),
            artist text NOT NULL, title text NOT NULL, genre text NOT NULL, style text NOT NULL,
            rights_music boolean NOT NULL CHECK(rights_music),
            rights_radio boolean NOT NULL CHECK(rights_radio),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            claimed_at timestamptz, reviewed_at timestamptz, reviewer_id uuid REFERENCES users(id),
            status text NOT NULL DEFAULT 'draft'
                CHECK(status IN ('draft','processing','uncertain','pending','approved','rejected')),
            source_sha256 text, audio_sha256 text, fingerprint text,
            source_size_bytes integer CHECK(source_size_bytes BETWEEN 1 AND 24000000),
            duration_seconds double precision CHECK(duration_seconds>0 AND duration_seconds<=480),
            track_id uuid UNIQUE REFERENCES tracks(id),
            track_version_id text UNIQUE REFERENCES track_versions(track_version_id),
            UNIQUE(owner_id,request_id),
            CHECK(status NOT IN ('approved','rejected','pending')
                  OR (track_id IS NOT NULL AND track_version_id IS NOT NULL)),
            CHECK(status NOT IN ('approved','rejected')
                  OR (reviewer_id IS NOT NULL AND reviewed_at IS NOT NULL))
        );
        CREATE UNIQUE INDEX upload_audio_claim ON live_uploads(audio_sha256)
            WHERE status IN ('processing','uncertain','pending','approved');
        CREATE INDEX uploads_by_author ON live_uploads(owner_id,claimed_at);
    """)


def downgrade():
    op.execute("""
        DROP TABLE live_uploads;
        ALTER TABLE track_versions DROP COLUMN broadcast_allowed;
    """)
