"""Owner's beta audience and individual tester grants, distinct from staff roles."""

from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade():
    op.execute("""
        CREATE TABLE closed_testers (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            telegram_id bigint NOT NULL CHECK(telegram_id>0 AND telegram_id<4503599627370496),
            granted_by uuid NOT NULL REFERENCES users(id),
            granted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            revoked_at timestamptz
        );
        CREATE UNIQUE INDEX active_closed_tester ON closed_testers(telegram_id)
            WHERE revoked_at IS NULL;
        CREATE TABLE beta_access (
            singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
            id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
            revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
            chat_id bigint CHECK(chat_id BETWEEN -1997852516352 AND -1000000000001),
            operator_approved_at timestamptz,
            operator_group_id bigint CHECK(operator_group_id BETWEEN -1997852516352 AND -1000000000001),
            CHECK((operator_approved_at IS NULL) = (operator_group_id IS NULL))
        );
        INSERT INTO beta_access DEFAULT VALUES;
    """)


def downgrade():
    # Earlier releases only support the original pair. Never leave tester
    # credentials live across a downgrade or drop a populated grant history.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM closed_testers) OR EXISTS (
                SELECT FROM beta_access WHERE revision > 1 OR operator_approved_at IS NOT NULL
            ) THEN
                RAISE EXCEPTION 'Keep revision 0008 while closed admission history exists';
            END IF;
        END $$;
        DROP TABLE closed_testers, beta_access;
    """)
