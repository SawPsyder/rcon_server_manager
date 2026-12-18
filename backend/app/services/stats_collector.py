"""Background worker: periodically query all servers and store player counts."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone

from app.config import get_settings
from app.database import SessionLocal
from app.models import PlayerCountSample, Server, Setting
from app.security import decrypt_secret
from app.server_types import DEFAULT_SERVER_TYPE, get_adapter
from app.services.players import sample_player_count
from app.services.presence import update_presence
from app.services.roster import roster_from_player_list, roster_to_json
from app.services.server_options import load_options
from app.services.status_cache import update_server_status_cache

logger = logging.getLogger(__name__)

DEFAULT_STATS_INTERVAL = 60  # seconds


class StatsCollector:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="stats-collector", daemon=True)
        self._thread.start()
        logger.info("Player stats collector started")

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        logger.info("Player stats collector stopped")

    def _interval_seconds(self) -> float:
        db = SessionLocal()
        try:
            row = db.query(Setting).filter(Setting.key == "stats_interval_seconds").first()
            if row:
                try:
                    return min(3600.0, max(15.0, float(row.value)))
                except (TypeError, ValueError):
                    pass
        finally:
            db.close()
        return float(DEFAULT_STATS_INTERVAL)

    def _run(self) -> None:
        interval = DEFAULT_STATS_INTERVAL
        while not self._stop.is_set():
            try:
                # Reading the settings also needs the database. A temporary
                # outage must not kill this thread until the next restart.
                interval = self._interval_seconds()
                self.sample_all(interval)
            except Exception:
                logger.exception("Stats collector cycle failed")
            self._stop.wait(interval)

    def sample_all(self, interval: float | None = None) -> int:
        """Query every configured server once. Returns number of samples written."""
        settings = get_settings()
        if interval is None:
            interval = self._interval_seconds()
        max_tick = max(interval * 2.5, 180.0)
        with SessionLocal() as db:
            servers = db.query(Server).all()
            timeout_row = db.query(Setting).filter(Setting.key == "query_timeout").first()
            try:
                timeout = float(timeout_row.value) if timeout_row else settings.query_timeout
            except (TypeError, ValueError):
                timeout = settings.query_timeout

        # Release the read connection before network I/O. Commit each server
        # independently so a bad response cannot discard the rest of the cycle.
        written = 0
        for server in servers:
            if self._stop.is_set():
                break
            server_id = server.id
            db = SessionLocal()
            try:
                db.add(server)
                now = datetime.now(timezone.utc)
                password = decrypt_secret(server.rcon_password_enc)
                st = getattr(server, "server_type", None) or DEFAULT_SERVER_TYPE
                try:
                    adapter = get_adapter(st)
                except KeyError:
                    logger.warning(
                        "Server %s has unknown type %r - sampling as %s",
                        server.id,
                        st,
                        DEFAULT_SERVER_TYPE,
                    )
                    st = DEFAULT_SERVER_TYPE
                    adapter = get_adapter(st)
                options = load_options(server)
                snap = sample_player_count(
                    host=server.host,
                    query_port=server.query_port,
                    rcon_port=server.rcon_port,
                    rcon_password=password,
                    timeout=timeout,
                    server_type=st,
                    options=options,
                )
                if snap.get("rcon_error"):
                    logger.warning(
                        "Server %s (%s): RCON player count failed (%s); using %s count=%s",
                        server.id,
                        server.name,
                        snap.get("rcon_error"),
                        snap.get("source"),
                        snap.get("players"),
                    )
                elif snap.get("source") == "a2s" and password == "" and server.rcon_password_enc:
                    logger.warning(
                        "Server %s: RCON password could not be decrypted - re-save it in Servers",
                        server.id,
                    )
                elif snap.get("source") == "a2s" and not password:
                    logger.info(
                        "Server %s (%s): no RCON password; A2S count may under-report",
                        server.id,
                        st,
                    )

                # Refresh identity cache (hostname / map / gamemode) and capture
                # map fields for this sample only from *this* cycle's status
                # query - never reuse last_map (would tag offline samples stale).
                map_name: str | None = None
                gamemode: str | None = None
                lighting: str | None = None
                try:
                    raw = adapter.query_status(
                        server.host,
                        server.query_port,
                        timeout=timeout,
                        rcon_port=server.rcon_port,
                        secret=password,
                        options=options,
                    )
                    if raw.get("online"):
                        map_name = (str(raw.get("map") or "")).strip() or None
                        gamemode = (str(raw.get("gamemode") or "")).strip() or None
                        lighting = (str(raw.get("lighting") or "")).strip() or None
                        update_server_status_cache(
                            server,
                            hostname=raw.get("hostname"),
                            map_name=map_name,
                            lighting=lighting,
                            gamemode=gamemode,
                            coop_or_versus=raw.get("coop_or_versus"),
                            players=int(snap.get("players") or 0),
                            max_players=int(
                                raw.get("max_players")
                                if raw.get("max_players") is not None
                                else (snap.get("max_players") or 0)
                            ),
                            online=True,
                            now=now,
                        )
                    else:
                        update_server_status_cache(
                            server,
                            online=False,
                            now=now,
                        )
                except Exception:
                    logger.debug(
                        "Status cache refresh failed for server %s", server.id, exc_info=True
                    )

                roster = roster_from_player_list(snap.get("player_list") or [])
                tick = snap.get("tick_rate")
                db.add(
                    PlayerCountSample(
                        server_id=server.id,
                        recorded_at=now,
                        players=int(snap.get("players") or 0),
                        max_players=int(snap.get("max_players") or 0),
                        online=bool(snap.get("online")),
                        roster_json=roster_to_json(roster),
                        # Stays NULL for types that report no tick rate at all
                        tick_rate=float(tick) if tick is not None else None,
                        map_name=map_name,
                        gamemode=gamemode,
                        lighting=lighting,
                    )
                )

                # Presence / session tracking. roster_known covers the case the
                # old `source == "rcon"` check was standing in for: a roster we
                # read successfully, even when it came back empty.
                if snap.get("roster_known") or snap.get("player_list"):
                    try:
                        with db.begin_nested():
                            update_presence(
                                db,
                                server_id=server_id,
                                online_players=snap.get("player_list") or [],
                                now=now,
                                max_tick_seconds=max_tick,
                            )
                    except Exception:
                        logger.exception(
                            "Presence update failed for server %s", server_id
                        )

                db.commit()
                written += 1
            except Exception:
                db.rollback()
                logger.exception("Stats collection failed for server %s", server_id)
            finally:
                db.close()
        return written


collector = StatsCollector()
