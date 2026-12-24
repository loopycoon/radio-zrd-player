"""Keep unconfirmed launches outside application sessions. Require a fresh login on upgrade."""

from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade():
    op.execute("""
        CREATE TABLE membership_checks (
            digest text PRIMARY KEY, telegram_id bigint NOT NULL CHECK(telegram_id>0),
            expires_at timestamptz NOT NULL, retry_at timestamptz
        );
        CREATE INDEX check_expiry ON membership_checks(expires_at);
        ALTER TABLE sessions ADD COLUMN membership_verified boolean NOT NULL DEFAULT false;
        ALTER TABLE sessions ADD COLUMN radio_digest text UNIQUE;
        WITH inherited AS (
            SELECT v.*, u.id AS owner FROM config_head h JOIN config_versions v ON v.id=h.current_id
            JOIN users u ON u.role='owner' WHERE NOT (v.settings ? 'membership')
        ), seeded AS (
            INSERT INTO config_versions(revision,settings,created_by,previous_id,change_reason)
            SELECT revision+1, settings || jsonb_build_object('membership', jsonb_build_object(
                'chat_ids', jsonb_build_array(-1000000008102,-1000000008104),
                'invite_urls',jsonb_build_array(''::text,''::text))),
                owner, id, 'D33. Обязательное членство в двух сообществах'
            FROM inherited RETURNING id, created_by, change_reason
        ), audit AS (
            INSERT INTO audit_log(actor_id,action,target_id,diff,reason,request_id)
            SELECT created_by,'config.migration.0005',id,'{}',change_reason,gen_random_uuid()
            FROM seeded
        )
        UPDATE config_head SET current_id=seeded.id FROM seeded;
    """)


def downgrade():
    # Keep immutable policy revisions. No pending launch can become an authenticated user.
    op.execute("""
        DROP TABLE membership_checks;
        ALTER TABLE sessions DROP COLUMN membership_verified;
        ALTER TABLE sessions DROP COLUMN radio_digest;
    """)
