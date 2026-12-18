"""Failures in one probe or one cycle must not stop other history collection."""

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models import Base, PlayerCountSample, PlayerServerStats, Server
from app.services import stats_collector as stats


@pytest.fixture
def sessions(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    with factory.begin() as db:
        for i in range(1, 4):
            db.add(Server(id=i, name=f"S{i}", host="localhost", query_port=i, rcon_port=i))
    monkeypatch.setattr(stats, "SessionLocal", factory)
    adapter = SimpleNamespace(query_status=lambda *args, **kwargs: {"online": True, "map": "Port"})
    monkeypatch.setattr(stats, "get_adapter", lambda _: adapter)
    monkeypatch.setattr(
        stats,
        "sample_player_count",
        lambda **kwargs: {
            "online": True,
            "players": 1,
            "player_list": [{"name": "Ada", "steamid": "76561198000000001"}],
        },
    )
    yield factory
    engine.dispose()


def test_unavailable_servers_are_skipped_before_decrypting_or_polling(sessions, monkeypatch):
    with sessions.begin() as db:
        hidden = db.get(Server, 2)
        hidden.server_type = "retired"
        hidden.rcon_password_enc = "inactive"
    secrets = []
    monkeypatch.setattr(stats, "decrypt_secret", lambda value: secrets.append(value) or "")
    assert stats.StatsCollector().sample_all() == 2
    assert secrets == ["", ""]
    with sessions() as db:
        assert set(db.scalars(select(PlayerCountSample.server_id))) == {1, 3}
        assert db.get(Server, 2).last_status_at is None


def test_failed_probe_does_not_discard_or_block_other_servers(sessions, monkeypatch):
    sample = stats.sample_player_count

    def probe(**kwargs):
        if kwargs["query_port"] == 2:
            raise TimeoutError("probe failed")
        return sample(**kwargs)

    monkeypatch.setattr(stats, "sample_player_count", probe)
    collector = stats.StatsCollector()
    assert collector.sample_all() == 2
    with sessions() as db:
        assert set(db.scalars(select(PlayerCountSample.server_id))) == {1, 3}
        assert set(db.scalars(select(PlayerServerStats.server_id))) == {1, 3}
        assert db.get(Server, 1).last_map == "Port"
    monkeypatch.setattr(stats, "sample_player_count", sample)
    assert collector.sample_all() == 3
    with sessions() as db:
        assert db.query(PlayerCountSample).count() == 5
        assert db.query(PlayerServerStats).count() == 3


def test_failed_presence_rolls_back_only_the_partial_roster(sessions, monkeypatch):
    update = stats.update_presence

    def broken(db, **kwargs):
        update(db, **kwargs)
        db.flush()
        raise ValueError("invalid roster")

    monkeypatch.setattr(stats, "update_presence", broken)
    assert stats.StatsCollector().sample_all() == 3
    with sessions() as db:
        assert db.query(PlayerCountSample).count() == 3
        assert db.query(PlayerServerStats).count() == 0


def test_database_outage_while_reading_interval_retries_next_cycle(monkeypatch):
    collector = stats.StatsCollector()
    waits, cycles = [], []

    def interval():
        if not waits:
            raise ConnectionError("database unavailable")
        return 30

    def wait(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            collector._stop.set()

    monkeypatch.setattr(collector, "_interval_seconds", interval)
    monkeypatch.setattr(collector, "sample_all", cycles.append)
    monkeypatch.setattr(collector._stop, "wait", wait)
    collector._run()
    assert waits == [stats.DEFAULT_STATS_INTERVAL, 30]
    assert cycles == [30]
