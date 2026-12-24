"""Register the shared PostgreSQL fixtures regardless of pytest collection order."""

from tests.test_api import api, engine  # noqa: F401
