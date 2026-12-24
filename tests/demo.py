"""Isolated test-only entry point. Hard-wired to an ephemeral Docker lab database."""

import secrets

import httpx
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi import HTTPException, Request
from sqlalchemy import create_engine, text

from services.api.main import create_app, mount_web
from services.api.settings import bootstrap
from tests.fixtures import OWNER_ID, MemberFixture, seed_cities, signed
from services.api.feedback import register_airing


def import_events(db):
    if db.engine.url.database != "zrd_lab":
        raise RuntimeError("demo database only")
    author = db.scalar(text("SELECT id FROM users WHERE telegram_id=:id"), {"id": OWNER_ID+2})
    try:
        result = httpx.get("http://broadcast:8080/on-air", trust_env=False, timeout=2)
        result.raise_for_status()
        for station, data in result.json().items():
            if station not in ("test-a", "test-b"):
                continue
            for event in reversed(data.get("history", [])):
                register_airing(db, station, event["sequence"], event["airing_id"],
                                event["version_id"], author)
    except (httpx.HTTPError, ValueError, KeyError):
        raise HTTPException(503, "broadcast_unavailable") from None


def main():
    engine = create_engine("postgresql+psycopg://zrd:local-disposable@db/zrd_lab",
                           hide_parameters=True)
    with engine.begin() as db:
        cfg = Config("alembic.ini")
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "head")
        bootstrap(db, OWNER_ID)
        seed_cities(db)
        db.execute(text("""
            INSERT INTO users(telegram_id) VALUES (:one), (:two) ON CONFLICT DO NOTHING
        """), {"one": OWNER_ID+1, "two": OWNER_ID+2})
    token = secrets.token_hex(32)
    app = create_app(engine, token, "http://127.0.0.1:8780", feedback_snapshot=import_events,
                     membership_client=MemberFixture())

    @app.get("/lab/launch")
    def launch(request: Request):
        if request.headers.get("host") != "127.0.0.1:8780":
            raise HTTPException(403, "forbidden")
        return {"init_data": signed(token)}

    mount_web(app)
    uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
