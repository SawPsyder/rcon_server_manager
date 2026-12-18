"""Verify the SQLite export covers the multi-user and sharing schema."""

from pathlib import Path

import pytest
from sqlalchemy import create_engine, select

from app.models import (
    Base,
    ScheduleAction,
    Server,
    ServerGrant,
    ServerSchedule,
    StatsShare,
    User,
    utcnow,
)


@pytest.fixture
def copy_tables(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    from migrate_sqlite_to_postgres import copy_tables

    return copy_tables


def test_copy_preserves_grants_schedules_and_public_links(copy_tables, db_connection):
    source = create_engine("sqlite://")
    dst = db_connection
    Base.metadata.create_all(source)
    with source.begin() as src:
        src.execute(
            Server.__table__.insert(),
            {
                "id": 13,
                "name": "Alpha",
                "host": "localhost",
                "query_port": 1,
                "rcon_port": 2,
            },
        )
        src.execute(
            User.__table__.insert(),
            {
                "id": 42,
                "email": "op@example.org",
                "email_ci": "op@example.org",
            },
        )
        src.execute(ServerGrant.__table__.insert(), {"server_id": 13, "user_id": 42})
        src.execute(
            StatsShare.__table__.insert(),
            {
                "server_id": 13,
                "token": "test-token",
                "include_map_ranking": True,
            },
        )
        src.execute(
            ServerSchedule.__table__.insert(),
            {
                "id": 22,
                "server_id": 13,
                "next_run_at": utcnow(),
            },
        )
        src.execute(ScheduleAction.__table__.insert(), {"schedule_id": 22, "action_type": "wait"})
        copy_tables(src, dst)
        assert dst.execute(select(ServerGrant.user_id, ServerGrant.server_id)).one() == (42, 13)
        assert dst.execute(select(StatsShare.token, StatsShare.include_map_ranking)).one() == (
            "test-token",
            True,
        )
        assert dst.scalar(select(ScheduleAction.schedule_id)) == 22
        with pytest.raises(ValueError, match="already has data"):
            copy_tables(src, dst)
        if dst.dialect.name == "postgresql":
            from migrate_sqlite_to_postgres import reset_sequences

            copy_tables(src, dst, force=True)
            reset_sequences(dst)
            result = dst.execute(
                Server.__table__.insert(),
                {"name": "Beta", "host": "localhost", "query_port": 3, "rcon_port": 4},
            )
            assert result.inserted_primary_key == (14,)


def test_reject_incomplete_source_before_changing_target(copy_tables):
    with create_engine("sqlite://").begin() as src, create_engine("sqlite://").begin() as dst:
        src.exec_driver_sql("CREATE TABLE servers (id INTEGER PRIMARY KEY)")
        with pytest.raises(ValueError, match="Upgrade SQLite"):
            copy_tables(src, dst, force=True)
