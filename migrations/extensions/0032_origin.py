"""Separate author declarations, leaving unclassified recordings untouched."""
from alembic import op

revision = "labels32"
down_revision = "stats31"


def upgrade():
    for name in ("track_ai", "ai_reviews"):
        op.execute(f"""
            ALTER TABLE zrd_extensions.{name}
              ADD COLUMN ai_origin text CHECK(ai_origin IS NULL OR
                 (used_ai AND ai_origin IN ('partial','full')) OR (NOT used_ai AND ai_origin='none')),
              ADD COLUMN ai_parts text[] NOT NULL DEFAULT '{{}}'
                 CHECK(cardinality(ai_parts)<=7 AND (used_ai OR cardinality(ai_parts)=0));
        """)
    op.execute("GRANT UPDATE(ai_origin,ai_parts) ON zrd_extensions.track_ai TO zrd_runtime")


def downgrade():
    for name in ("track_ai","ai_reviews"):
        op.execute(f"ALTER TABLE zrd_extensions.{name} DROP COLUMN ai_origin, DROP COLUMN ai_parts")
