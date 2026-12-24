"""Dedicated extension migrations. This container never receives the core database DSN."""

import os
from pathlib import Path
import re
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy import URL, create_engine, text


def migrate():
    password = os.environ.pop("ZRD_MIGRATOR_PASSWORD", "")
    if (not re.fullmatch("[0-9a-f]{64}", password) or "DATABASE_URL" in os.environ
            or "ZRD_INITIAL_PASSWORD" in os.environ or not sys.flags.isolated
            or not sys.flags.dont_write_bytecode or os.geteuid() != 10001 or len(sys.argv) != 1):
        raise ValueError("invalid migration environment")
    url = URL.create("postgresql+psycopg", username="zrd_migrator", password=password,
                     host="db", port=5432, database="zrd")
    base = Path("/app/migrations")
    cfg = Config()
    cfg.set_main_option("script_location", str(base))
    cfg.set_main_option("version_locations", str(base / "extensions"))
    engine = create_engine(url, hide_parameters=True, connect_args={"connect_timeout": 5})
    with engine.begin() as db:
        db.execute(text("SET LOCAL ROLE zrd_ddl"))
        db.execute(text("SET LOCAL search_path = zrd_extensions"))
        db.execute(text("SET LOCAL lock_timeout = '5s'"))
        db.execute(text("SET LOCAL statement_timeout = '60s'"))
        safe = db.scalar(text("""
            SELECT session_user = 'zrd_migrator' AND current_user = 'zrd_ddl'
              AND current_schema() = 'zrd_extensions'
              AND NOT has_schema_privilege('public','CREATE')
              AND NOT has_table_privilege('public.alembic_version','UPDATE')
              AND NOT pg_has_role(current_user,'zrd_runtime','MEMBER')
              AND pg_try_advisory_xact_lock(hashtext('zrd.extensions.upgrade')::bigint)
        """))
        if not safe:
            raise RuntimeError("unexpected migration privileges or concurrent upgrade")
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "head")


if __name__ == "__main__":
    try:
        migrate()
    except (Exception, SystemExit):
        raise SystemExit("extension_migration=blocked") from None
    print("extension_migration=ready")
