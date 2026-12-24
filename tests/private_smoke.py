"""Exercise the actual HTTP service and SPA on an ephemeral loopback socket only."""

import os
import secrets
import socket
import threading
import time

import httpx
import uvicorn
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from services.api.main import create_app, mount_web
from services.api.settings import bootstrap
from tests.fixtures import OWNER_ID


def main():
    host = os.environ["PGHOST"]
    dsn = os.environ["ZRD_TEST_DSN"]
    if not host.startswith("/dev/shm/zrd-p0.") or dsn != (
        f"postgresql+psycopg://zrd@/zrd_lab?host={host}"
    ):
        raise RuntimeError("Ephemeral socket-only database required")
    engine = create_engine(dsn, hide_parameters=True)
    with engine.begin() as db:
        assert db.scalar(text("show listen_addresses")) == ""
        cfg = Config("alembic.ini")
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "head")
        bootstrap(db, OWNER_ID)
    app = create_app(engine, secrets.token_hex(32), "https://radio-zrd.example.invalid")
    mount_web(app)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error",
                                               proxy_headers=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            with httpx.Client(base_url=url, trust_env=False, timeout=5) as client:
                for path, code in (("/", 200), ("/api/v1/health", 200),
                                   ("/api/v1/admin/config", 401), ("/lab/launch", 404)):
                    result = client.get(path)
                    print("loopback", path, result.status_code, flush=True)
                    assert result.status_code == code
                    if path == "/":
                        assert "/assets/" in result.text
                    if path.endswith("health"):
                        assert result.json()["configuration"] == 1
        finally:
            server.should_exit = True
            thread.join(10)
            engine.dispose()
            assert not thread.is_alive()


if __name__ == "__main__":
    main()
