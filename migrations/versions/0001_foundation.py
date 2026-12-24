"""Only P0 and the independent P1 foundation. PostgreSQL 16."""

from alembic import op

revision = "0001"
down_revision = None


def upgrade():
    op.execute("""
    CREATE TABLE cities (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      canonical_name text NOT NULL, region_name text NOT NULL,
      external_ref text NOT NULL UNIQUE, active boolean NOT NULL DEFAULT true
    );
    CREATE TABLE users (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      telegram_id bigint UNIQUE NOT NULL CHECK(telegram_id > 0),
      city_id uuid REFERENCES cities(id),
      role text NOT NULL DEFAULT 'user' CHECK(role IN ('owner','admin','moderator','user')),
      created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX users_city ON users(city_id);
    CREATE UNIQUE INDEX bootstrap_owner ON users(role) WHERE role='owner';
    CREATE TABLE replay_guard (digest text PRIMARY KEY, expires_at timestamptz NOT NULL);
    CREATE TABLE sessions (
      digest text PRIMARY KEY, user_id uuid NOT NULL REFERENCES users(id),
      expires_at timestamptz NOT NULL
    );
    CREATE INDEX sessions_user ON sessions(user_id);
    CREATE TABLE config_versions (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), revision bigint NOT NULL UNIQUE,
      settings jsonb NOT NULL, created_by uuid REFERENCES users(id),
      created_at timestamptz NOT NULL DEFAULT now(), previous_id uuid REFERENCES config_versions(id),
      change_reason text NOT NULL
    );
    CREATE TABLE config_head (
      singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
      current_id uuid NOT NULL REFERENCES config_versions(id)
    );
    CREATE TABLE audit_log (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      actor_id uuid NOT NULL REFERENCES users(id), action text NOT NULL,
      target_id uuid NOT NULL, diff jsonb NOT NULL, reason text NOT NULL,
      request_id uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE FUNCTION zrd_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN RAISE EXCEPTION 'immutable record'; END $$;
    CREATE TRIGGER protect_audit BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_log
      FOR EACH STATEMENT EXECUTE FUNCTION zrd_immutable();
    CREATE TRIGGER protect_versions BEFORE UPDATE OR DELETE OR TRUNCATE ON config_versions
      FOR EACH STATEMENT EXECUTE FUNCTION zrd_immutable();
    CREATE FUNCTION zrd_protect_owner() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN
        IF OLD.role = 'owner' THEN RAISE EXCEPTION 'protected owner'; END IF;
        IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
        RETURN NEW;
      END $$;
    CREATE TRIGGER protect_owner BEFORE DELETE OR UPDATE OF telegram_id, role ON users
      FOR EACH ROW EXECUTE FUNCTION zrd_protect_owner();
    """)


def downgrade():
    op.execute("""
    DROP TABLE audit_log, config_head, config_versions, sessions, replay_guard, users, cities;
    DROP FUNCTION zrd_immutable(), zrd_protect_owner();
    """)
