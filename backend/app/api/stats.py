"""Player count history and map popularity APIs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer

from app.api.servers import get_server_or_404
from app.database import get_db
from app.models import MapConfig, PlayerCountSample, Server
from app.server_types import DEFAULT_SERVER_TYPE
from app.services.map_stats import (
    DEFAULT_MIN_ACTIVE_MINUTES,
    aggregate_map_stats,
)
from app.services.roster import looks_like_identity, roster_from_json, roster_names

router = APIRouter(prefix="/api/servers", tags=["stats"])

RANGE_DELTAS: dict[str, timedelta] = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
    "180d": timedelta(days=180),
    "1y": timedelta(days=365),
}

VALID_RANGES = frozenset(RANGE_DELTAS.keys())

# Soft cap on points returned to the chart (downsample if denser)
MAX_CHART_POINTS = 480


class PlayerStatPoint(BaseModel):
    t: datetime
    players: float
    max_players: float
    online: bool
    # Names present at this sample (admin only; public omits)
    player_names: list[str] = Field(default_factory=list)
    # None where the server type reports no tick rate, or was offline/paused
    tick_rate: float | None = None


class PlayerStatsOut(BaseModel):
    server_id: int
    range: str
    from_time: datetime
    to_time: datetime
    points: list[PlayerStatPoint]
    current_players: int | None = None
    peak_players: int | None = None
    avg_players: float | None = None
    # Tick-rate summary; all None when nothing in range reported one
    current_tick_rate: float | None = None
    min_tick_rate: float | None = None
    avg_tick_rate: float | None = None


class PublicPlayerStatPoint(BaseModel):
    """Count-only point for public share links (no roster / names)."""

    t: datetime
    players: float
    max_players: float
    online: bool


class PublicPlayerStatsOut(BaseModel):
    """Public share payload: counts only - no server_id, names, or sample_count."""

    range: str
    from_time: datetime
    to_time: datetime
    points: list[PublicPlayerStatPoint]
    current_players: int | None = None
    peak_players: int | None = None
    avg_players: float | None = None


class PublicNamedPlayerStatPoint(BaseModel):
    """Public stats-dashboard point: counts plus display names, no ids."""

    t: datetime
    players: float
    max_players: float
    online: bool
    player_names: list[str] = Field(default_factory=list)


class PublicNamedPlayerStatsOut(BaseModel):
    """Public dashboard chart: names allowed, still no server_id or tick rate."""

    range: str
    from_time: datetime
    to_time: datetime
    points: list[PublicNamedPlayerStatPoint]
    current_players: int | None = None
    peak_players: int | None = None
    avg_players: float | None = None


def _point_from_row(r: PlayerCountSample, *, include_names: bool = True) -> PlayerStatPoint:
    names = (
        roster_names(roster_from_json(getattr(r, "roster_json", None)))
        if include_names
        else []
    )
    tick = getattr(r, "tick_rate", None)
    return PlayerStatPoint(
        t=r.recorded_at if r.recorded_at.tzinfo else r.recorded_at.replace(tzinfo=timezone.utc),
        players=float(r.players),
        max_players=float(r.max_players),
        online=bool(r.online),
        player_names=names,
        tick_rate=float(tick) if tick is not None else None,
    )


def _sample_positions(count: int) -> list[int]:
    """One-based midpoint of each equal-sized bucket for SQL row_number()."""
    positions = []
    for i in range(MAX_CHART_POINTS):
        start = i * count // MAX_CHART_POINTS
        end = (i + 1) * count // MAX_CHART_POINTS
        positions.append((start + end) // 2 + 1)
    return positions


def build_player_stats(
    db: Session,
    server_id: int,
    range_key: str,
    *,
    include_names: bool = True,
) -> PlayerStatsOut:
    """Shared builder for admin and public chart endpoints."""
    if range_key not in RANGE_DELTAS:
        raise HTTPException(status_code=400, detail="Invalid range")

    now = datetime.now(timezone.utc)
    from_time = now - RANGE_DELTAS[range_key]

    sample = PlayerCountSample
    history = db.query(sample).filter(
        sample.server_id == server_id,
        sample.recorded_at.between(from_time, now),
    )
    newest = history.order_by(sample.recorded_at.desc(), sample.id.desc())
    # Summaries include every sample, even peaks hidden by downsampling.
    # Do not transfer a year's worth of roster JSON just to plot 480 points.
    count, peak, avg, min_tick, avg_tick, current, tick = history.with_entities(
        func.count(),
        func.max(sample.players).filter(sample.online),
        func.avg(sample.players).filter(sample.online),
        func.min(sample.tick_rate),
        func.avg(sample.tick_rate),
        newest.with_entities(sample.players).limit(1).scalar_subquery(),
        newest.with_entities(sample.tick_rate).filter(sample.tick_rate.isnot(None)).limit(1).scalar_subquery(),
    ).one()

    order = (sample.recorded_at, sample.id)
    if count > MAX_CHART_POINTS:
        numbered = history.with_entities(
            sample.id, func.row_number().over(order_by=order).label("position")
        ).subquery()
        ids = select(numbered.c.id).where(numbered.c.position.in_(_sample_positions(count)))
        history = db.query(sample).filter(sample.id.in_(ids))
    if not include_names:
        history = history.options(defer(sample.roster_json))
    points = [
        _point_from_row(row, include_names=include_names)
        for row in history.order_by(*order)
    ]

    return PlayerStatsOut(
        server_id=server_id,
        range=range_key,
        from_time=from_time,
        to_time=now,
        points=points,
        current_players=current,
        peak_players=peak,
        avg_players=round(float(avg), 2) if avg is not None else None,
        current_tick_rate=round(tick, 1) if tick is not None else None,
        min_tick_rate=round(min_tick, 1) if min_tick is not None else None,
        avg_tick_rate=round(avg_tick, 1) if avg_tick is not None else None,
    )


def to_public_stats(full: PlayerStatsOut) -> PublicPlayerStatsOut:
    """Strip internal id, roster, and sample_count for public responses."""
    return PublicPlayerStatsOut(
        range=full.range,
        from_time=full.from_time,
        to_time=full.to_time,
        points=[
            PublicPlayerStatPoint(
                t=p.t,
                players=p.players,
                max_players=p.max_players,
                online=p.online,
            )
            for p in full.points
        ],
        current_players=full.current_players,
        peak_players=full.peak_players,
        avg_players=full.avg_players,
    )


def to_named_public_stats(full: PlayerStatsOut) -> PublicNamedPlayerStatsOut:
    """Public dashboard chart: display names only, no server_id or tick rate."""
    return PublicNamedPlayerStatsOut(
        range=full.range,
        from_time=full.from_time,
        to_time=full.to_time,
        points=[
            PublicNamedPlayerStatPoint(
                t=p.t,
                players=p.players,
                max_players=p.max_players,
                online=p.online,
                player_names=[
                    n for n in (p.player_names or []) if not looks_like_identity(n)
                ],
            )
            for p in full.points
        ],
        current_players=full.current_players,
        peak_players=full.peak_players,
        avg_players=full.avg_players,
    )


@router.get("/{server_id}/player-stats", response_model=PlayerStatsOut)
def player_stats(
    server_id: int,
    range: str = Query(default="24h", pattern="^(24h|7d|30d|180d|1y)$"),
    db: Session = Depends(get_db),
) -> PlayerStatsOut:
    get_server_or_404(db, server_id)
    return build_player_stats(db, server_id, range)


class MapStatRowOut(BaseModel):
    map_name: str
    gamemode: str = ""
    alias: str | None = None
    player_minutes: float
    active_minutes: float
    avg_players: float
    peak_players: int
    active_samples: int
    qualified: bool


class MapStatsOut(BaseModel):
    server_id: int
    range: str
    from_time: datetime
    to_time: datetime
    min_active_minutes: float
    combine_gamemodes: bool
    # Earliest sample in range that has a map tag (null if none yet)
    data_since: datetime | None = None
    rows: list[MapStatRowOut] = Field(default_factory=list)


def _alias_lookup(db: Session, server: Server) -> dict[str, str]:
    st = getattr(server, "server_type", None) or DEFAULT_SERVER_TYPE
    rows = (
        db.query(MapConfig.map_name, MapConfig.alias)
        .filter(MapConfig.server_type == st)
        .all()
    )
    out: dict[str, str] = {}
    for map_name, alias in rows:
        name = (map_name or "").strip()
        label = (alias or "").strip()
        if name and label:
            out[name] = label
    return out


def build_map_stats(
    db: Session,
    server: Server,
    range_key: str,
    *,
    combine_gamemodes: bool = False,
    min_active_minutes: float = DEFAULT_MIN_ACTIVE_MINUTES,
) -> MapStatsOut:
    """Shared builder for admin and public map-ranking endpoints."""
    if range_key not in RANGE_DELTAS:
        raise HTTPException(status_code=400, detail="Invalid range")

    now = datetime.now(timezone.utc)
    from_time = now - RANGE_DELTAS[range_key]

    sample = PlayerCountSample
    rows = (
        db.query(sample.recorded_at, sample.map_name, sample.gamemode, sample.players, sample.online)
        .filter(sample.server_id == server.id, sample.recorded_at.between(from_time, now))
        .order_by(sample.recorded_at, sample.id)
        .yield_per(1000)
    )

    result = aggregate_map_stats(
        rows,
        ordered=True,
        server_id=server.id,
        range_key=range_key,
        from_time=from_time,
        to_time=now,
        combine_gamemodes=combine_gamemodes,
        min_active_minutes=min_active_minutes,
        alias_by_map=_alias_lookup(db, server),
    )

    return MapStatsOut(
        server_id=result.server_id,
        range=result.range,
        from_time=result.from_time,
        to_time=result.to_time,
        min_active_minutes=result.min_active_minutes,
        combine_gamemodes=result.combine_gamemodes,
        data_since=result.data_since,
        rows=[
            MapStatRowOut(
                map_name=r.map_name,
                gamemode=r.gamemode,
                alias=r.alias,
                player_minutes=r.player_minutes,
                active_minutes=r.active_minutes,
                avg_players=r.avg_players,
                peak_players=r.peak_players,
                active_samples=r.active_samples,
                qualified=r.qualified,
            )
            for r in result.rows
        ],
    )


@router.get("/{server_id}/map-stats", response_model=MapStatsOut)
def map_stats(
    server_id: int,
    range: str = Query(default="7d", pattern="^(24h|7d|30d|180d|1y)$"),
    combine_gamemodes: bool = Query(default=False),
    min_active_minutes: float = Query(
        default=DEFAULT_MIN_ACTIVE_MINUTES,
        ge=0,
        le=24 * 60,
    ),
    db: Session = Depends(get_db),
) -> MapStatsOut:
    """
    Player-weighted map popularity for the selected window.

    Empty samples are excluded. Default sort prefers maps with at least
    ``min_active_minutes`` of non-empty exposure, ranked by avg concurrent
    players (not cycle frequency or admin travel).
    """
    server = get_server_or_404(db, server_id)
    return build_map_stats(
        db,
        server,
        range,
        combine_gamemodes=combine_gamemodes,
        min_active_minutes=min_active_minutes,
    )
