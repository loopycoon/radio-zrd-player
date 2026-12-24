"""Private aggregate sources, independent from votes, payout, and the on-air log."""
from alembic import op

revision = "stats31"
down_revision = "share30"


def upgrade():
    op.execute("""
        CREATE TABLE zrd_extensions.stats_origin (
            singleton boolean PRIMARY KEY CHECK(singleton), started_at timestamptz NOT NULL
        );
        INSERT INTO zrd_extensions.stats_origin VALUES(true, clock_timestamp());
        CREATE TABLE zrd_extensions.stats_visits (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(), actor uuid NOT NULL,
            opened timestamptz NOT NULL, seen timestamptz NOT NULL CHECK(seen>=opened)
        );
        CREATE INDEX stats_activity ON zrd_extensions.stats_visits(actor,seen DESC);
        CREATE INDEX stats_arrival ON zrd_extensions.stats_visits(opened);
        CREATE INDEX stats_presence ON zrd_extensions.stats_visits(seen);
        CREATE TABLE zrd_extensions.stats_events (
            actor uuid NOT NULL, subject uuid NOT NULL, scope text NOT NULL,
            kind text NOT NULL, stamp timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        CREATE INDEX stats_recipient ON zrd_extensions.stats_events(scope,subject,stamp);
        CREATE INDEX stats_recent_event ON zrd_extensions.stats_events(actor,kind,subject,stamp DESC);
        CREATE INDEX stats_event_date ON zrd_extensions.stats_events(stamp);
        CREATE TABLE zrd_extensions.stats_plays (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(), actor uuid NOT NULL,
            version_id text NOT NULL, airing uuid, station text,
            opened timestamptz NOT NULL, seen timestamptz NOT NULL CHECK(seen>=opened),
            point_ms int NOT NULL CHECK(point_ms>=0),
            heard_ms int NOT NULL DEFAULT 0 CHECK(heard_ms>=0),
            finished boolean NOT NULL DEFAULT false,
            CHECK ((airing IS NULL)=(station IS NULL))
        );
        CREATE INDEX stats_recent_audio ON zrd_extensions.stats_plays(actor,seen DESC);
        CREATE INDEX stats_song ON zrd_extensions.stats_plays(version_id,opened);
        CREATE INDEX stats_plays_date ON zrd_extensions.stats_plays(opened);
        GRANT SELECT ON zrd_extensions.stats_origin TO zrd_runtime;
        GRANT SELECT,INSERT,UPDATE(seen) ON zrd_extensions.stats_visits TO zrd_runtime;
        GRANT SELECT,INSERT ON zrd_extensions.stats_events TO zrd_runtime;
        GRANT SELECT,INSERT,UPDATE(seen,point_ms,heard_ms,finished)
            ON zrd_extensions.stats_plays TO zrd_runtime;
        CREATE FUNCTION zrd_extensions.stats_capture() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
          IF TG_TABLE_NAME='community_follows' THEN
            IF TG_OP='DELETE' THEN
              IF OLD.kind='artist' THEN
                INSERT INTO zrd_extensions.stats_events(actor,subject,scope,kind)
                VALUES (OLD.user_id,OLD.subject::uuid,'account','unfollow');
              END IF;
            ELSIF NEW.kind='artist' THEN
              INSERT INTO zrd_extensions.stats_events(actor,subject,scope,kind)
              VALUES (NEW.user_id,NEW.subject::uuid,'account','follow');
            END IF;
          ELSIF TG_TABLE_NAME='playlist_tracks' THEN
            INSERT INTO zrd_extensions.stats_events(actor,subject,scope,kind)
            SELECT owner_id,NEW.track_id,'track','playlist_add' FROM zrd_extensions.playlists
            WHERE id=NEW.playlist_id;
          ELSIF TG_TABLE_NAME='track_favorites' THEN
            INSERT INTO zrd_extensions.stats_events(actor,subject,scope,kind)
            VALUES (NEW.user_id,NEW.track_id,'track','favorite');
          ELSIF TG_TABLE_NAME='preferences' THEN
            IF NEW.filters<>'{}'::jsonb AND (TG_OP='INSERT' OR OLD.filters IS DISTINCT FROM NEW.filters) THEN
              INSERT INTO zrd_extensions.stats_events(actor,subject,scope,kind)
              VALUES (NEW.user_id,NEW.user_id,'account','filter');
            END IF;
          END IF;
          RETURN NULL;
        EXCEPTION WHEN invalid_text_representation THEN
          RETURN NULL;
        END
        $$;
        REVOKE ALL ON FUNCTION zrd_extensions.stats_capture() FROM PUBLIC;
        CREATE TRIGGER stats_follows AFTER INSERT OR DELETE ON zrd_extensions.community_follows
            FOR EACH ROW EXECUTE FUNCTION zrd_extensions.stats_capture();
        CREATE TRIGGER stats_additions AFTER INSERT ON zrd_extensions.playlist_tracks
            FOR EACH ROW EXECUTE FUNCTION zrd_extensions.stats_capture();
        CREATE TRIGGER stats_hearts AFTER INSERT ON zrd_extensions.track_favorites
            FOR EACH ROW EXECUTE FUNCTION zrd_extensions.stats_capture();
        CREATE TRIGGER stats_filters AFTER INSERT OR UPDATE OF filters ON zrd_extensions.preferences
            FOR EACH ROW EXECUTE FUNCTION zrd_extensions.stats_capture();
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM zrd_extensions.stats_events) OR EXISTS (SELECT FROM zrd_extensions.stats_visits)
                OR EXISTS (SELECT FROM zrd_extensions.stats_plays)
            THEN RAISE EXCEPTION 'preserve measured activity'; END IF;
        END $$;
        DROP TRIGGER stats_filters ON zrd_extensions.preferences;
        DROP TRIGGER stats_hearts ON zrd_extensions.track_favorites;
        DROP TRIGGER stats_additions ON zrd_extensions.playlist_tracks;
        DROP TRIGGER stats_follows ON zrd_extensions.community_follows;
        DROP FUNCTION zrd_extensions.stats_capture();
        DROP TABLE zrd_extensions.stats_plays,zrd_extensions.stats_events,
                   zrd_extensions.stats_visits,zrd_extensions.stats_origin;
    """)
