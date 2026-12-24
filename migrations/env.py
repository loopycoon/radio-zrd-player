"""Migrations always use an explicitly supplied connection or DATABASE_URL."""

import os

from alembic import context
from sqlalchemy import create_engine


def run(connection):
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


provided = context.config.attributes.get("connection")
if provided is not None:
    run(provided)
else:
    with create_engine(os.environ["DATABASE_URL"], hide_parameters=True).connect() as connection:
        run(connection)
