"""Public stats dashboard share: redaction, caps, flags, token reuse."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api import stats_share as routes
from app.api.stats import build_player_stats, to_named_public_stats, to_public_stats as stats_to_public
from app.api.stats_share import (
    StatsShareIn,
    build_public_leaderboard,
    build_public_roster,
)
from app.models import (
    PlayerCountSample,
    PlayerServerStats,
    Server,
    StatsShare,
)
from app.services.roster import (
    PUBLIC_PLAYER_EXTRA_KEYS,
    roster_from_json,
    roster_from_player_list,
)
from app.services.identity_links import link_identities

STEAM_A = "76561198000000001"
STEAM_B = "76561198000000002"
T0 = datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc)


def fake_request() -> Request:
    return Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/",
            "raw_path": b"/",
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 123),
            "server": ("test", 80),
        }
    )


def _server(db, *, name="Alpha", server_type="sandstorm") -> Server:
    row = Server(
        name=name,
        host="127.0.0.1",
        query_port=27131,
        rcon_port=27015,
        server_type=server_type,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _presence(
    db,
    *,
    server_id: int,
    steam_id: str,
    name: str,
    total: int,
    visits: int = 3,
    online: bool = True,
    score: int = 0,
    ip: str = "10.0.0.9",
) -> PlayerServerStats:
    now = datetime.now(timezone.utc)
    row = PlayerServerStats(
        server_id=server_id,
        steam_id=steam_id,
        last_name=name,
        first_seen_at=now - timedelta(hours=2),
        last_seen_at=now,
        total_seconds=total,
        visit_count=visits,
        session_started_at=now - timedelta(minutes=12) if online else None,
        last_ip=ip,
        last_score=score,
    )
    db.add(row)
    db.flush()
    return row


def _keys(obj) -> set[str]:
    found: set[str] = set()

    def walk(value):
        if isinstance(value, dict):
            for k, v in value.items():
                found.add(str(k))
                walk(v)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif hasattr(value, "model_dump"):
            walk(value.model_dump())

    walk(obj)
    return found


FORBIDDEN_KEYS = {
    "steamid",
    "steam_id",
    "net_id",
    "external_id",
    "server_id",
    "ip",
    "last_ip",
    "fls_id",
    "account_name",
    "platform",
    "linked_identities",
    "servers",
    "online_server_ids",
}


def test_roster_snapshot_keeps_score_and_allowlisted_extras_only():
    stored = roster_from_player_list(
        [
            {
                "name": "Jay",
                "steamid": STEAM_A,
                "score": 12,
                "extra": {
                    "level": 21,
                    "ping_ms": 40,
                    "account_name": "jay_steam",
                    "fls_id": "DEADBEEFDEADBEEF",
                    "life": "Arrakeen",
                },
            }
        ]
    )
    assert stored[0]["name"] == "Jay"
    assert stored[0]["steamid"] == STEAM_A
    assert stored[0]["score"] == 12
    extra = stored[0]["extra"]
    assert extra == {"level": 21, "ping_ms": 40, "life": "Arrakeen"}
    assert "account_name" not in extra
    assert "fls_id" not in extra
    assert extra.keys() <= PUBLIC_PLAYER_EXTRA_KEYS

    roundtrip = roster_from_json(
        '[{"name":"Jay","steamid":"%s","score":12,'
        '"extra":{"level":21,"account_name":"nope","fls_id":"x"}}]' % STEAM_A
    )
    assert roundtrip[0]["extra"] == {"level": 21}


def test_public_roster_omits_ids_and_overlays_extras(db):
    server = _server(db)
    _presence(db, server_id=server.id, steam_id=STEAM_A, name="Alice", total=500, score=7)
    db.add(
        PlayerCountSample(
            server_id=server.id,
            recorded_at=datetime.now(timezone.utc),
            players=1,
            max_players=10,
            online=True,
            roster_json=(
                '[{"name":"Alice","steamid":"%s","score":7,'
                '"extra":{"level":18,"account_name":"alice_acc","fls_id":"FF"}}]' % STEAM_A
            ),
        )
    )
    db.commit()

    players = build_public_roster(db, server.id)
    assert len(players) == 1
    dumped = players[0].model_dump()
    assert dumped["name"] == "Alice"
    assert dumped["score"] == 7
    assert dumped["extra"] == {"level": 18}
    assert dumped["rank"] == 1
    keys = _keys(dumped)
    assert not (keys & FORBIDDEN_KEYS)
    blob = str(dumped)
    assert STEAM_A not in blob
    assert "10.0.0.9" not in blob
    assert "alice_acc" not in blob


def test_public_leaderboard_caps_at_25_and_redacts(db):
    server = _server(db)
    for i in range(30):
        _presence(
            db,
            server_id=server.id,
            steam_id=f"76561198000000{i:03d}",
            name=f"P{i:02d}",
            total=1000 - i,
            online=False,
            ip=f"10.0.0.{i}",
        )
    db.commit()

    out = build_public_leaderboard(db, server.id)
    assert len(out.players) == 25
    assert out.ranked_players == 30
    assert [p.display_name for p in out.players[:3]] == ["P00", "P01", "P02"]
    assert out.players[0].rank == 1
    keys = _keys(out.model_dump())
    assert not (keys & FORBIDDEN_KEYS)
    blob = str(out.model_dump())
    assert "76561198000000" not in blob
    assert "10.0.0." not in blob


def test_public_roster_hides_steamid_used_as_name(db):
    server = _server(db)
    _presence(
        db,
        server_id=server.id,
        steam_id=STEAM_A,
        name=STEAM_A,
        total=10,
        score=0,
    )
    db.commit()
    players = build_public_roster(db, server.id)
    assert players[0].name == "Player"
    assert STEAM_A not in str(players[0].model_dump())


def test_public_leaderboard_does_not_leak_other_server_online(db):
    a = _server(db, name="Alpha")
    b = _server(db, name="Beta")
    _presence(
        db,
        server_id=a.id,
        steam_id=STEAM_A,
        name="Alice",
        total=100,
        online=False,
    )
    _presence(
        db,
        server_id=b.id,
        steam_id=STEAM_A,
        name="AliceOnB",
        total=50,
        online=True,
    )
    db.commit()
    out = build_public_leaderboard(db, a.id)
    assert len(out.players) == 1
    assert out.players[0].display_name == "Alice"
    assert out.players[0].online is False
    assert "AliceOnB" not in str(out.model_dump())
    assert STEAM_A not in str(out.model_dump())


def test_named_chart_omits_identity_looking_names(db):
    server = _server(db)
    now = datetime.now(timezone.utc)
    db.add(
        PlayerCountSample(
            server_id=server.id,
            recorded_at=now - timedelta(minutes=5),
            players=1,
            max_players=10,
            online=True,
            roster_json='[{"name":"%s","steamid":"%s"}]' % (STEAM_A, STEAM_A),
        )
    )
    db.commit()
    full = build_player_stats(db, server.id, "24h", include_names=True)
    named = to_named_public_stats(full)
    assert STEAM_A not in named.points[0].player_names
    assert STEAM_A not in str(named.model_dump())


def test_create_reuses_token_and_updates_flag(db):
    server = _server(db)
    first = routes.create_or_update_stats_share(
        server.id, StatsShareIn(include_map_ranking=False), db=db
    )
    second = routes.create_or_update_stats_share(
        server.id, StatsShareIn(include_map_ranking=True), db=db
    )
    assert first.token == second.token
    assert first.url_path.startswith("/share/s/")
    assert second.include_map_ranking is True
    row = db.query(StatsShare).filter(StatsShare.server_id == server.id).one()
    assert row.include_map_ranking is True


def test_palworld_cannot_enable_map_ranking(db):
    server = _server(db, name="Pal", server_type="palworld")
    share = routes.create_or_update_stats_share(
        server.id, StatsShareIn(include_map_ranking=True), db=db
    )
    assert share.include_map_ranking is False
    with pytest.raises(HTTPException) as ei:
        routes.public_stats_map_stats(share.token, fake_request(), db=db)
    assert ei.value.status_code == 404


def test_map_stats_404_when_flag_off(db):
    server = _server(db)
    share = routes.create_or_update_stats_share(
        server.id, StatsShareIn(include_map_ranking=False), db=db
    )
    with pytest.raises(HTTPException) as ei:
        routes.public_stats_map_stats(share.token, fake_request(), db=db)
    assert ei.value.status_code == 404


def test_map_stats_ok_when_flag_on_for_sandstorm(db):
    server = _server(db)
    share = routes.create_or_update_stats_share(
        server.id, StatsShareIn(include_map_ranking=True), db=db
    )
    out = routes.public_stats_map_stats(
        share.token,
        fake_request(),
        range="7d",
        combine_gamemodes=False,
        min_active_minutes=30.0,
        db=db,
    )
    dumped = out.model_dump()
    assert "server_id" not in dumped
    assert dumped["rows"] == []


def test_named_chart_has_names_count_only_does_not(db):
    server = _server(db)
    now = datetime.now(timezone.utc)
    db.add(
        PlayerCountSample(
            server_id=server.id,
            recorded_at=now - timedelta(minutes=5),
            players=2,
            max_players=10,
            online=True,
            roster_json='[{"name":"Alice","steamid":"%s"},{"name":"Bob"}]' % STEAM_A,
        )
    )
    db.commit()

    full = build_player_stats(db, server.id, "24h", include_names=True)
    named = to_named_public_stats(full)
    count_only = stats_to_public(full)
    assert named.points[0].player_names == ["Alice", "Bob"]
    assert not hasattr(count_only.points[0], "player_names") or not getattr(
        count_only.points[0], "player_names", None
    )
    count_dump = count_only.points[0].model_dump()
    assert "player_names" not in count_dump
    named_dump = named.model_dump()
    assert "server_id" not in named_dump
    assert STEAM_A not in str(named_dump)


def test_revoke_makes_public_404(db):
    server = _server(db)
    share = routes.create_or_update_stats_share(
        server.id, StatsShareIn(), db=db
    )
    routes.revoke_stats_share(server.id, db=db)
    with pytest.raises(HTTPException) as ei:
        routes.public_stats_meta(share.token, fake_request(), db=db)
    assert ei.value.status_code == 404


def test_public_meta_reports_effective_flags(db):
    server = _server(db)
    share = routes.create_or_update_stats_share(
        server.id, StatsShareIn(include_map_ranking=True), db=db
    )
    meta = routes.public_stats_meta(share.token, fake_request(), db=db)
    assert meta.server_name == "Alpha"
    assert meta.include_map_ranking is True
    assert meta.features.map_ranking is True
    assert meta.features.player_score is True
    assert meta.features.structured_player_list is True
    assert "server_id" not in meta.model_dump()


def test_public_roster_drops_sessions_older_than_newest_sample(db):
    """A downed server keeps open sessions; they must not read as "online"."""
    server = _server(db)
    row = _presence(
        db, server_id=server.id, steam_id=STEAM_A, name="Alice", total=500
    )
    row.last_seen_at = datetime.now(timezone.utc) - timedelta(minutes=30)
    db.add(
        PlayerCountSample(
            server_id=server.id,
            recorded_at=datetime.now(timezone.utc),
            players=0,
            max_players=10,
            online=False,
            roster_json="[]",
        )
    )
    db.commit()
    assert build_public_roster(db, server.id) == []
    player = build_public_leaderboard(db, server.id).players[0]
    assert player.online is False
    assert player.last_seen_pretty != "Online"


def test_roster_and_leaderboard_use_the_same_linked_playtime(db):
    server = _server(db)
    _presence(db, server_id=server.id, steam_id=STEAM_A, name="Ada", total=200, online=False)
    _presence(db, server_id=server.id, steam_id=STEAM_B, name="Bob", total=250, online=False)
    _presence(db, server_id=server.id, steam_id="gdk_12345", name="Ada", total=100)
    link_identities(db, a=("steam", STEAM_A), b=("xbox", "12345"))
    db.commit()
    roster = build_public_roster(db, server.id)
    board = build_public_leaderboard(db, server.id)
    assert len(roster) == 1
    assert roster[0].rank == board.players[0].rank == 1
    assert roster[0].ranked_players == board.ranked_players == 2
    assert roster[0].total_seconds == board.players[0].total_seconds == 300
    assert roster[0].visit_count == board.players[0].visit_count == 6


def test_dense_history_uses_bucket_midpoints_and_full_range_summaries(db):
    server = _server(db)
    start = datetime.now(timezone.utc) - timedelta(hours=20)
    db.add_all(
        PlayerCountSample(
            server_id=server.id,
            recorded_at=start + timedelta(minutes=i),
            players=40 if i == 0 else 99 if i == 2 else 1,
            max_players=50,
            online=i != 2,
            tick_rate={0: 10, 958: 30}.get(i),
            roster_json='[{"name":"Player %d"}]' % i,
        )
        for i in range(960)
    )
    db.commit()
    full = build_player_stats(db, server.id, "24h")
    assert len(full.points) == 480
    assert full.points[0].player_names == ["Player 1"]
    assert full.points[-1].player_names == ["Player 959"]
    assert full.points[0].t == start + timedelta(minutes=1)
    assert full.peak_players == 40
    assert full.avg_players == round((40 + 958) / 959, 2)
    assert full.current_players == 1
    assert full.current_tick_rate == 30
    assert full.min_tick_rate == 10
    assert full.avg_tick_rate == 20
    counts = build_player_stats(db, server.id, "24h", include_names=False)
    assert all(not point.player_names for point in counts.points)


def test_public_payloads_redact_dune_fls_ids(db):
    """Dune uses the 16-hex FLS id as the name when no character decoded."""
    fls = "DEADBEEFCAFE1234"
    server = _server(db, name="Arrakis", server_type="dune")
    _presence(db, server_id=server.id, steam_id=STEAM_A, name=fls, total=90)
    now = datetime.now(timezone.utc)
    db.add(
        PlayerCountSample(
            server_id=server.id,
            recorded_at=now,
            players=1,
            max_players=10,
            online=True,
            roster_json='[{"name":"%s","steamid":"%s"}]' % (fls, STEAM_A),
        )
    )
    db.commit()

    assert build_public_roster(db, server.id)[0].name == "Player"
    assert build_public_leaderboard(db, server.id).players[0].display_name == "Player"
    named = to_named_public_stats(
        build_player_stats(db, server.id, "24h", include_names=True)
    )
    assert fls not in str(named.model_dump())
