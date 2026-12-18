"""Per-kind share create / get / revoke as the manage-shares popover uses them.

Chart, stats-dashboard, and Palworld map shares are independent on one server.
Map share stays Palworld-only; dashboard map ranking is a stats-share flag.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api import chart_share, map_share, shares, stats_share
from app.api.stats_share import StatsShareIn
from app.models import Server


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


def test_list_shares_empty_sandstorm(db):
    server = _server(db)
    out = shares.list_server_shares(server.id, db=db)
    assert out.chart is None
    assert out.stats is None
    assert out.map is None
    assert out.map_available is False
    assert out.map_ranking_available is True


def test_list_shares_empty_palworld(db):
    server = _server(db, name="Pal", server_type="palworld")
    out = shares.list_server_shares(server.id, db=db)
    assert out.chart is None
    assert out.stats is None
    assert out.map is None
    assert out.map_available is True
    assert out.map_ranking_available is False


def test_list_shares_missing_server(db):
    with pytest.raises(HTTPException) as ei:
        shares.list_server_shares(999999, db=db)
    assert ei.value.status_code == 404


def test_chart_create_get_revoke(db):
    server = _server(db)
    with pytest.raises(HTTPException) as ei:
        chart_share.get_chart_share(server.id, db=db)
    assert ei.value.status_code == 404

    created = chart_share.create_or_get_chart_share(server.id, db=db)
    reused = chart_share.create_or_get_chart_share(server.id, db=db)
    assert created.token == reused.token
    assert created.url_path.startswith("/share/c/")
    got = chart_share.get_chart_share(server.id, db=db)
    assert got.token == created.token
    assert got.url_path == created.url_path

    listed = shares.list_server_shares(server.id, db=db)
    assert listed.chart is not None
    assert listed.chart.token == created.token
    assert listed.stats is None

    chart_share.revoke_chart_share(server.id, db=db)
    with pytest.raises(HTTPException) as ei:
        chart_share.get_chart_share(server.id, db=db)
    assert ei.value.status_code == 404
    listed = shares.list_server_shares(server.id, db=db)
    assert listed.chart is None


def test_stats_create_get_revoke_and_map_ranking_flag(db):
    server = _server(db)
    created = stats_share.create_or_update_stats_share(
        server.id, StatsShareIn(include_map_ranking=True), db=db
    )
    assert created.url_path.startswith("/share/s/")
    assert created.include_map_ranking is True
    got = stats_share.get_stats_share(server.id, db=db)
    assert got.token == created.token
    assert got.include_map_ranking is True

    listed = shares.list_server_shares(server.id, db=db)
    assert listed.stats is not None
    assert listed.stats.token == created.token
    assert listed.stats.include_map_ranking is True
    assert listed.map_ranking_available is True

    off = stats_share.create_or_update_stats_share(
        server.id, StatsShareIn(include_map_ranking=False), db=db
    )
    assert off.token == created.token
    assert off.include_map_ranking is False
    listed = shares.list_server_shares(server.id, db=db)
    assert listed.stats is not None
    assert listed.stats.include_map_ranking is False

    stats_share.revoke_stats_share(server.id, db=db)
    with pytest.raises(HTTPException) as ei:
        stats_share.get_stats_share(server.id, db=db)
    assert ei.value.status_code == 404
    listed = shares.list_server_shares(server.id, db=db)
    assert listed.stats is None


def test_palworld_stats_share_cannot_enable_map_ranking(db):
    server = _server(db, name="Pal", server_type="palworld")
    share = stats_share.create_or_update_stats_share(
        server.id, StatsShareIn(include_map_ranking=True), db=db
    )
    assert share.include_map_ranking is False
    listed = shares.list_server_shares(server.id, db=db)
    assert listed.stats is not None
    assert listed.stats.include_map_ranking is False
    assert listed.map_ranking_available is False


def test_stale_map_toggle_cannot_recreate_or_change_a_replaced_share(db):
    server = _server(db)
    save = stats_share.create_or_update_stats_share
    on = StatsShareIn(include_map_ranking=True)
    original = save(server.id, on, db=db, expected="none")
    off = save(server.id, StatsShareIn(include_map_ranking=False), db=db, expected=original.token)
    assert off.token == original.token and not off.include_map_ranking
    stats_share.revoke_stats_share(server.id, db=db, expected=original.token)
    with pytest.raises(HTTPException) as exc:
        save(server.id, on, db=db, expected=original.token)
    assert exc.value.status_code == 409
    assert shares.list_server_shares(server.id, db=db).stats is None

    replacement = save(server.id, StatsShareIn(), db=db, expected="none")
    for stale in (original.token, "none"):
        with pytest.raises(HTTPException) as exc:
            save(server.id, on, db=db, expected=stale)
        assert exc.value.status_code == 409
    assert stats_share.get_stats_share(server.id, db=db) == replacement


@pytest.mark.parametrize("kind", ["chart", "stats", "map"])
def test_revoke_only_affects_the_link_the_operator_saw(db, kind):
    server = _server(db, server_type="palworld")
    create, revoke = {
        "chart": (chart_share.create_or_get_chart_share, chart_share.revoke_chart_share),
        "stats": (stats_share.create_or_update_stats_share, stats_share.revoke_stats_share),
        "map": (map_share.create_or_get_map_share, map_share.revoke_map_share),
    }[kind]
    kwargs = {"payload": StatsShareIn()} if kind == "stats" else {}
    first = create(server.id, db=db, expected="none", **kwargs)
    revoke(server.id, db=db, expected=first.token)
    new = create(server.id, db=db, expected="none", **kwargs)
    with pytest.raises(HTTPException) as exc:
        revoke(server.id, db=db, expected=first.token)
    assert exc.value.status_code == 409
    assert getattr(shares.list_server_shares(server.id, db=db), kind).token == new.token


def test_map_share_palworld_only(db):
    sand = _server(db, server_type="sandstorm")
    with pytest.raises(HTTPException) as ei:
        map_share.create_or_get_map_share(sand.id, db=db)
    assert ei.value.status_code == 400
    with pytest.raises(HTTPException) as ei:
        map_share.get_map_share(sand.id, db=db)
    assert ei.value.status_code == 400
    listed = shares.list_server_shares(sand.id, db=db)
    assert listed.map_available is False
    assert listed.map is None

    pal = _server(db, name="Pal", server_type="palworld")
    created = map_share.create_or_get_map_share(pal.id, db=db)
    reused = map_share.create_or_get_map_share(pal.id, db=db)
    assert created.token == reused.token
    assert created.url_path.startswith("/share/m/")
    got = map_share.get_map_share(pal.id, db=db)
    assert got.token == created.token

    listed = shares.list_server_shares(pal.id, db=db)
    assert listed.map_available is True
    assert listed.map is not None
    assert listed.map.token == created.token

    map_share.revoke_map_share(pal.id, db=db)
    with pytest.raises(HTTPException) as ei:
        map_share.get_map_share(pal.id, db=db)
    assert ei.value.status_code == 404
    listed = shares.list_server_shares(pal.id, db=db)
    assert listed.map is None


def test_kinds_independent_on_one_palworld_server(db):
    server = _server(db, name="Pal", server_type="palworld")
    chart = chart_share.create_or_get_chart_share(server.id, db=db)
    stats = stats_share.create_or_update_stats_share(
        server.id, StatsShareIn(include_map_ranking=True), db=db
    )
    mmap = map_share.create_or_get_map_share(server.id, db=db)

    assert len({chart.token, stats.token, mmap.token}) == 3
    assert chart.url_path.startswith("/share/c/")
    assert stats.url_path.startswith("/share/s/")
    assert mmap.url_path.startswith("/share/m/")
    assert stats.include_map_ranking is False

    listed = shares.list_server_shares(server.id, db=db)
    assert listed.chart is not None and listed.chart.token == chart.token
    assert listed.stats is not None and listed.stats.token == stats.token
    assert listed.map is not None and listed.map.token == mmap.token
    assert listed.map_available is True
    assert listed.map_ranking_available is False

    chart_share.revoke_chart_share(server.id, db=db)
    listed = shares.list_server_shares(server.id, db=db)
    assert listed.chart is None
    assert listed.stats is not None
    assert listed.map is not None
    got_stats = stats_share.get_stats_share(server.id, db=db)
    got_map = map_share.get_map_share(server.id, db=db)
    assert got_stats.token == stats.token
    assert got_map.token == mmap.token

    stats_share.revoke_stats_share(server.id, db=db)
    listed = shares.list_server_shares(server.id, db=db)
    assert listed.stats is None
    assert listed.map is not None
    still_map = map_share.get_map_share(server.id, db=db)
    assert still_map.token == mmap.token
    with pytest.raises(HTTPException) as ei:
        chart_share.get_chart_share(server.id, db=db)
    assert ei.value.status_code == 404

    map_share.revoke_map_share(server.id, db=db)
    listed = shares.list_server_shares(server.id, db=db)
    assert listed.chart is None
    assert listed.stats is None
    assert listed.map is None
