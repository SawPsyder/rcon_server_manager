"""Serve the built UI against a private SQLite database and synthetic history."""

import asyncio
import os
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import uvicorn
from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))


def serve() -> None:
    # Playwright forcibly terminates its web server on Windows. Use a
    # process-local SQLite database shared across the API's worker threads
    # so even an abrupt shutdown leaves no database or password hash behind.
    os.environ.update(
        DATA_DIR=str(Path(__file__).parent),
        DATABASE_URL="sqlite:///file::memory:?cache=shared&uri=true",
        SECRET_KEY=secrets.token_urlsafe(),
        ADMIN_PASSWORD="browser-test-only",
        ENCRYPTION_KEY=Fernet.generate_key().decode(),
        SESSION_HTTPS_ONLY="false",
        TURNSTILE_SITE_KEY="",
        TURNSTILE_SECRET="",
        SMTP_HOST="",
        STEAM_WEB_API_KEY="",
        STEAM_API_KEY="",
    )
    from app.config import Settings

    Settings.model_config["env_file"] = None
    from app.database import Base, SessionLocal, engine
    from app.main import STATIC_DIR, app, collector
    from app.models import ChartShare, PlayerCountSample, Server, ServerGrant, StatsShare
    from app.services.presence import update_presence
    from app.services.users import create_user

    if not STATIC_DIR:
        raise RuntimeError("Run npm run build before starting browser tests")
    # Keep the fixture entirely offline. The browser stubs the game's live status.
    collector.start = lambda: None
    Base.metadata.create_all(engine)
    with SessionLocal.begin() as db:
        db.add(Server(id=1, name="Test server", host="127.0.0.1", query_port=1, rcon_port=1))
        db.add(Server(id=2, name="Embed fixture", host="127.0.0.1", query_port=2, rcon_port=2))
        db.add(
            Server(
                id=3,
                name="Inactive fixture",
                server_type="retired",
                host="127.0.0.1",
                query_port=3,
                rcon_port=3,
            )
        )
        db.add(
            Server(
                id=4,
                name="Island",
                server_type="palworld",
                host="127.0.0.1",
                query_port=4,
                rcon_port=4,
            )
        )
        db.flush()
        operator = create_user(db, email="operator@example.org", password="browser-operator")
        db.add(ServerGrant(user_id=operator.id, server_id=3))
        map_user = create_user(db, email="map@example.org", password="browser-map-user")
        db.add(ServerGrant(user_id=map_user.id, server_id=4))
        db.add(ServerGrant(user_id=map_user.id, server_id=3))
        db.add(StatsShare(server_id=3, token="inactive-dashboard"))
        db.add(ChartShare(server_id=3, token="inactive-chart"))
        db.add(StatsShare(server_id=2, token="embedded", include_map_ranking=True))
        db.add(ChartShare(server_id=1, token="counts"))
        now = datetime.now(timezone.utc)
        player = {"steamid": "76561198000000001", "name": "Ada", "score": 17}
        update_presence(db, 1, [player], now=now)
        for i in range(25):
            db.add(
                PlayerCountSample(
                    server_id=1,
                    recorded_at=now - timedelta(minutes=i),
                    players=i % 5 + 1,
                    max_players=16,
                    map_name="Precinct",
                    gamemode="Checkpoint",
                    roster_json='[{"name":"Ada"}]',
                )
            )
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=18763, log_level="warning"))
    if sys.platform == "win32":
        # Closing a browser context cancels outstanding asset downloads.
        # The Windows proactor tries to shut down the already-reset socket.
        asyncio.run(server.serve(), loop_factory=asyncio.SelectorEventLoop)
    else:
        server.run()


if __name__ == "__main__":
    serve()
