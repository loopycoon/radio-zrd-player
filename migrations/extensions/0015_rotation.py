"""Confirmed experimental rotation decisions and durable scheduling credit."""

from alembic import op

revision = "rotation15"
down_revision = "upload14"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.rotation_decisions (
            playback_id uuid PRIMARY KEY,
            station_id text NOT NULL CHECK(length(station_id) BETWEEN 1 AND 63),
            sequence bigint NOT NULL CHECK(sequence>0),
            track_version_id text NOT NULL CHECK(length(track_version_id) BETWEEN 1 AND 128),
            settings_revision bigint NOT NULL CHECK(settings_revision>0),
            reason text NOT NULL CHECK(reason IN ('premiere','rotation','zero_weight_fallback','repeat_exception')),
            bucket text CHECK(bucket IN ('top','under_rated','recent','library')),
            weights jsonb NOT NULL CHECK(jsonb_typeof(weights)='object'),
            credit jsonb NOT NULL CHECK(jsonb_typeof(credit)='object'),
            handed_off_at timestamptz NOT NULL,
            recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            eligible_at_confirmation boolean NOT NULL,
            UNIQUE(station_id,sequence),
            CHECK((reason='premiere')=(bucket IS NULL))
        );
        GRANT SELECT, INSERT ON zrd_extensions.rotation_decisions TO zrd_runtime;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.rotation_decisions) THEN
                RAISE EXCEPTION 'retain confirmed rotation decisions';
            END IF;
        END $$;
        DROP TABLE zrd_extensions.rotation_decisions;
    """)
