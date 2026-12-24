"""Delegated capabilities, only while a staff assignment remains active."""

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
    op.execute("""
        ALTER TABLE users ADD COLUMN access_revision bigint NOT NULL DEFAULT 1;
        CREATE TABLE role_grants (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            grantee_id uuid NOT NULL REFERENCES users(id),
            granted_by_owner uuid NOT NULL REFERENCES users(id),
            capability text NOT NULL,
            granted_at timestamptz NOT NULL DEFAULT now(),
            revoked_at timestamptz,
            CHECK(grantee_id <> granted_by_owner)
        );
        CREATE UNIQUE INDEX active_grants ON role_grants(grantee_id, capability)
          WHERE revoked_at IS NULL;
        CREATE INDEX audit_target ON audit_log(target_id);
    """)


def downgrade():
    op.execute("""
        DROP INDEX audit_target;
        DROP TABLE role_grants;
        ALTER TABLE users DROP COLUMN access_revision;
    """)
