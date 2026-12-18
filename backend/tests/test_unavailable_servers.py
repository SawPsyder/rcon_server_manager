"""An install may contain server types that this version cannot operate."""

from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

from app.api import maps, schedules, servers, settings, status
from app.deps import granted_server_ids
from app.models import (
    ROLE_ADMIN,
    MapConfig,
    PlayerActionLog,
    PlayerServerStats,
    ScheduleAction,
    ScheduleRun,
    Server,
    ServerGrant,
    ServerSchedule,
    Setting,
    User,
    utcnow,
)
from app.schemas import ServerCreate, ServerUpdate
from app.services import schedule_runner, users
from app.services.player_leaderboard import build_player_leaderboard
from app.services.player_records import batch_has_records


@pytest.fixture
def mixed(db):
    admin = User(email="admin@example.org", email_ci="admin@example.org", role=ROLE_ADMIN)
    user = User(email="user@example.org", email_ci="user@example.org")
    active = Server(name="Active", host="localhost", query_port=1, rcon_port=1)
    hidden = Server(
        name="Inactive",
        host="localhost",
        query_port=2,
        rcon_port=2,
        server_type="retired",
        options_json='{"pterodactyl_uuid":"hidden-container"}',
        rcon_password_enc="retained-ciphertext",
    )
    db.add_all([admin, user, active, hidden])
    db.flush()
    for server in (active, hidden):
        db.add(ServerGrant(user_id=user.id, server_id=server.id))
    db.commit()
    return admin, user, active, hidden


def test_unavailable_servers_are_hidden_and_cannot_be_modified(db, mixed):
    admin, user, active, hidden = mixed
    db.add(MapConfig(server_type="retired", alias="Old", map_name="Old"))
    db.add(Setting(key="type.retired.preferred_gamemode", value="saved"))
    db.commit()

    for viewer in (admin, user):
        assert [s.id for s in servers.list_servers(viewer, db)] == [active.id]
    assert maps.list_maps(db=db) == []
    assert "retired" not in settings.get_settings_api(db).types
    for operation in (
        lambda: servers.get_server(hidden.id, admin, db),
        lambda: status.server_status(hidden.id, db),
        lambda: servers.update_server(hidden.id, ServerUpdate(server_type="sandstorm"), admin, db),
        lambda: servers.delete_server(hidden.id, admin, db),
    ):
        with pytest.raises(HTTPException) as exc:
            operation()
        assert exc.value.status_code == 404

    invalid = ServerCreate(
        name="Bad", host="localhost", query_port=3, rcon_port=3, server_type="retired"
    )
    with pytest.raises(HTTPException) as exc:
        servers.create_server(invalid, admin, db)
    assert exc.value.status_code == 400
    db.refresh(hidden)
    assert hidden.server_type == "retired"
    assert hidden.rcon_password_enc == "retained-ciphertext"
    assert hidden.options_json == '{"pterodactyl_uuid":"hidden-container"}'
    assert db.query(MapConfig).one().alias == "Old"
    assert db.query(Setting).one().value == "saved"


def test_untyped_servers_from_older_installs_keep_their_default(db, mixed):
    admin, _, active, _ = mixed
    active.server_type = ""
    db.commit()
    assert servers.get_server(active.id, admin, db).server_type == "sandstorm"
    assert [s.id for s in servers.list_servers(admin, db)] == [active.id]


def test_replacing_visible_grants_preserves_inactive_ones(db, mixed):
    admin, user, active, hidden = mixed
    assert users.grant_ids(db, user) == [active.id]
    assert granted_server_ids(db, user) == {active.id}
    with pytest.raises(HTTPException) as exc:
        users.replace_grants(db, user, [hidden.id], admin)
    assert exc.value.status_code == 400
    assert users.replace_grants(db, user, [], admin) == []
    db.commit()
    assert users.grant_ids(db, user) == []
    assert db.query(ServerGrant).one().server_id == hidden.id
    assert users.replace_grants(db, user, [active.id], admin) == [active.id]
    assert db.query(ServerGrant).count() == 2


def test_inactive_history_does_not_change_ranks_or_moderation_flags(db, mixed):
    _, user, active, hidden = mixed
    steam = "76561198000000001"
    for server, seconds in ((active, 10), (hidden, 500)):
        db.add(PlayerServerStats(server_id=server.id, steam_id=steam, total_seconds=seconds))
    db.add(PlayerActionLog(server_id=hidden.id, external_id=steam, action="kick"))
    db.commit()
    for allowed in (None, granted_server_ids(db, user)):
        board = build_player_leaderboard(db, allowed_server_ids=allowed)
        assert board["total"] == 1
        assert board["players"][0]["overall_seconds"] == 10
        assert [s["server_id"] for s in board["players"][0]["servers"]] == [active.id]
        assert not batch_has_records(db, [("steam", steam)], allowed)[f"steam:{steam}"]
    assert db.query(PlayerServerStats).count() == 2
    assert db.query(PlayerActionLog).one().server_id == hidden.id


def test_unavailable_jobs_are_never_claimed_or_rescheduled(db, mixed, monkeypatch):
    admin, _, _, hidden = mixed
    due = utcnow() - timedelta(minutes=5)
    job = ServerSchedule(server_id=hidden.id, enabled=True, next_run_at=due, last_status="waiting")
    job.actions.append(ScheduleAction(action_type="power", params_json='{"signal":"restart"}'))
    db.add(job)
    db.flush()
    db.add(
        ScheduleRun(schedule_id=job.id, server_id=hidden.id, scheduled_for=due, status="success")
    )
    db.commit()
    job_id, original_time = job.id, job.next_run_at
    assert schedules.list_schedules(admin, server_id=None, db=db) == []
    assert schedules.list_all_runs(admin, db=db, limit=10, schedule_id=None) == []
    with pytest.raises(HTTPException) as exc:
        schedules.run_now(job_id, admin, db)
    assert exc.value.status_code == 404

    factory = sessionmaker(bind=db.get_bind(), join_transaction_mode="create_savepoint")
    monkeypatch.setattr(schedule_runner, "SessionLocal", factory)
    runner = schedule_runner.ScheduleRunner()
    assert runner.tick() == 0
    assert not runner.run_one(job_id)
    assert schedule_runner.recompute_all_next_runs(db) == 0
    db.refresh(job)
    assert job.enabled and job.next_run_at == original_time and job.last_status == "waiting"
    assert db.query(ScheduleRun).count() == 1
