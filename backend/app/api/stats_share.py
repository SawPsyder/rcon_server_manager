"""Admin stats-dashboard share CRUD + public read (no auth).

Independent of ChartShare (count-only embed) and MapShare (Palworld overlay).
Public routes never query the game: they read presence rows and samples.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.servers import get_server_or_404
from app.api.stats import (
    MapStatRowOut,
    PublicNamedPlayerStatsOut,
    build_map_stats,
    build_player_stats,
    to_named_public_stats,
)
from app.database import get_db
from app.deps import client_ip
from app.models import PlayerCountSample, PlayerServerStats, Server, StatsShare, utcnow
from app.server_types import DEFAULT_SERVER_TYPE, get_adapter
from app.services import rate_limit
from app.services.map_stats import DEFAULT_MIN_ACTIVE_MINUTES
from app.services.player_leaderboard import build_player_leaderboard
from app.services.presence import build_time_ranks, format_duration
from app.services.roster import (
    looks_like_identity,
    public_extra,
    roster_by_steamid,
    roster_from_json,
)

admin_router = APIRouter(prefix="/api/servers", tags=["stats-share"])
public_router = APIRouter(prefix="/api/public/stats", tags=["public-stats"])

PUBLIC_SHARE_LIMIT = 40
PUBLIC_SHARE_WINDOW = 60
LEADERBOARD_SIZE = 25


def _limit_public(request: Request) -> None:
    ip = client_ip(request) or "unknown"
    if not rate_limit.check(f"public-share:ip:{ip}", PUBLIC_SHARE_LIMIT, PUBLIC_SHARE_WINDOW):
        raise HTTPException(status_code=429, detail="Too many requests")


class StatsShareIn(BaseModel):
    # None = "leave whatever the share already has". Sending False on every
    # re-copy of the link would silently switch map ranking back off.
    include_map_ranking: bool | None = None


class StatsShareOut(BaseModel):
    token: str
    url_path: str
    created_at: datetime
    include_map_ranking: bool = False


class PublicStatsFeatures(BaseModel):
    player_score: bool = True
    map_ranking: bool = False
    structured_player_list: bool = False


class PublicStatsMeta(BaseModel):
    token: str
    server_name: str
    server_type: str = DEFAULT_SERVER_TYPE
    include_map_ranking: bool = False
    features: PublicStatsFeatures = Field(default_factory=PublicStatsFeatures)


class PublicRosterPlayer(BaseModel):
    name: str
    score: int = 0
    extra: dict[str, Any] | None = None
    session_seconds: int = 0
    session_pretty: str = "0s"
    total_seconds: int = 0
    total_pretty: str = "0s"
    visit_count: int = 0
    rank: int | None = None
    ranked_players: int = 0


class PublicRosterOut(BaseModel):
    players: list[PublicRosterPlayer] = Field(default_factory=list)


class PublicLeaderboardRow(BaseModel):
    rank: int | None = None
    ranked_players: int = 0
    display_name: str = ""
    total_seconds: int = 0
    total_pretty: str = "0s"
    visit_count: int = 0
    last_seen_pretty: str = "-"
    online: bool = False


class PublicLeaderboardOut(BaseModel):
    ranked_players: int = 0
    players: list[PublicLeaderboardRow] = Field(default_factory=list)


class PublicMapStatsOut(BaseModel):
    range: str
    from_time: datetime
    to_time: datetime
    min_active_minutes: float
    combine_gamemodes: bool
    data_since: datetime | None = None
    rows: list[MapStatRowOut] = Field(default_factory=list)


def _url_path(token: str) -> str:
    return f"/share/s/{token}"


def _share_out(row: StatsShare, *, include_map_ranking: bool) -> StatsShareOut:
    return StatsShareOut(
        token=row.token,
        url_path=_url_path(row.token),
        created_at=row.created_at,
        include_map_ranking=include_map_ranking,
    )


def _adapter_features(server: Server):
    st = (server.server_type or DEFAULT_SERVER_TYPE).strip().lower() or DEFAULT_SERVER_TYPE
    try:
        adapter = get_adapter(st)
    except KeyError:
        adapter = get_adapter(DEFAULT_SERVER_TYPE)
    return adapter.info.features


def _type_has_map_ranking(server: Server) -> bool:
    return bool(getattr(_adapter_features(server), "map_ranking", False))


def _effective_map_ranking(row: StatsShare, server: Server) -> bool:
    return bool(row.include_map_ranking) and _type_has_map_ranking(server)


def _get_share_by_token(db: Session, token: str) -> StatsShare:
    row = (
        db.query(StatsShare)
        .filter(StatsShare.token == (token or "").strip())
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    return row


def _share_and_server(db: Session, token: str) -> tuple[StatsShare, Server]:
    row = _get_share_by_token(db, token)
    server = db.get(Server, row.server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Not found")
    return row, server


def _allocate_token(db: Session) -> str:
    for _ in range(5):
        token = secrets.token_urlsafe(32)
        if not db.query(StatsShare.id).filter(StatsShare.token == token).first():
            return token
    raise HTTPException(status_code=500, detail="Could not allocate share token")


def _public_name(name: str, *idents: str) -> str:
    """Display name for public payloads: never a platform / Steam id."""
    text = (name or "").strip()
    if looks_like_identity(text):
        return "Player"
    blocked = {str(i).strip() for i in idents if i and str(i).strip()}
    if text in blocked:
        return "Player"
    return text


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _latest_sample(db: Session, server_id: int) -> PlayerCountSample | None:
    return (
        db.query(PlayerCountSample)
        .filter(PlayerCountSample.server_id == server_id)
        .order_by(PlayerCountSample.recorded_at.desc())
        .first()
    )


def build_public_roster(db: Session, server_id: int) -> list[PublicRosterPlayer]:
    """Currently-online players from presence, extras from the latest sample."""
    now = datetime.now(timezone.utc)
    ranks = build_time_ranks(db, server_id)
    ranked_players = len(ranks)
    sample = _latest_sample(db, server_id)
    extras_by_id = (
        roster_by_steamid(roster_from_json(getattr(sample, "roster_json", None)))
        if sample is not None
        else {}
    )
    # The collector stamps the sample and update_presence with the same instant,
    # and skips update_presence entirely while a server is unreachable - so open
    # sessions older than the newest sample are ones nobody got to close, not
    # players who are still here. Without this the dashboard keeps a downed
    # server's last roster "online" forever, session timer ticking up.
    sample_at = _aware(getattr(sample, "recorded_at", None))
    cutoff = sample_at - timedelta(seconds=1) if sample_at is not None else None

    rows = (
        db.query(PlayerServerStats)
        .filter(
            PlayerServerStats.server_id == server_id,
            PlayerServerStats.session_started_at.isnot(None),
        )
        .all()
    )

    out: list[PublicRosterPlayer] = []
    for row in rows:
        if cutoff is not None:
            seen = _aware(row.last_seen_at)
            if seen is None or seen < cutoff:
                continue
        start = _aware(row.session_started_at)
        session_seconds = 0
        if start is not None:
            session_seconds = max(0, int((now - start).total_seconds()))
        snap = extras_by_id.get(row.steam_id) or {}
        extra = public_extra(snap.get("extra"))
        score = int(row.last_score or 0)
        snap_score = snap.get("score")
        if not score and snap_score not in (None, ""):
            try:
                score = int(snap_score)
            except (TypeError, ValueError):
                pass
        name = _public_name(row.last_name or "", row.steam_id)
        out.append(
            PublicRosterPlayer(
                name=name,
                score=score,
                extra=extra,
                session_seconds=session_seconds,
                session_pretty=format_duration(session_seconds),
                total_seconds=int(row.total_seconds or 0),
                total_pretty=format_duration(int(row.total_seconds or 0)),
                visit_count=int(row.visit_count or 0),
                rank=ranks.get(row.steam_id),
                ranked_players=ranked_players,
            )
        )

    out.sort(
        key=lambda p: (
            p.rank is None,
            p.rank if p.rank is not None else 0,
            p.name.lower(),
        )
    )
    return out


def build_public_leaderboard(db: Session, server_id: int) -> PublicLeaderboardOut:
    data = build_player_leaderboard(
        db,
        allowed_server_ids={server_id},
        server_id=server_id,
        sort="total_seconds",
        order="desc",
        page=1,
        page_size=LEADERBOARD_SIZE,
    )
    players = [
        PublicLeaderboardRow(
            rank=p.get("rank"),
            ranked_players=int(p.get("ranked_players") or 0),
            display_name=_public_name(
                str(p.get("display_name") or ""),
                str(p.get("net_id") or ""),
                str(p.get("external_id") or ""),
            ),
            total_seconds=int(p.get("total_seconds") or 0),
            total_pretty=str(p.get("total_pretty") or "0s"),
            visit_count=int(p.get("visit_count") or 0),
            last_seen_pretty=str(p.get("last_seen_pretty") or "-"),
            online=bool(p.get("online")),
        )
        for p in (data.get("players") or [])[:LEADERBOARD_SIZE]
    ]
    return PublicLeaderboardOut(
        ranked_players=int(data.get("ranked_players") or 0),
        players=players,
    )


@admin_router.get("/{server_id}/stats-share", response_model=StatsShareOut)
def get_stats_share(
    server_id: int,
    db: Session = Depends(get_db),
) -> StatsShareOut:
    server = get_server_or_404(db, server_id)
    row = db.query(StatsShare).filter(StatsShare.server_id == server_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="No share link")
    return _share_out(row, include_map_ranking=_effective_map_ranking(row, server))


@admin_router.post("/{server_id}/stats-share", response_model=StatsShareOut)
def create_or_update_stats_share(
    server_id: int,
    payload: StatsShareIn = Body(default_factory=StatsShareIn),
    db: Session = Depends(get_db),
) -> StatsShareOut:
    server = get_server_or_404(db, server_id)
    want_maps = payload.include_map_ranking
    include = bool(want_maps) and _type_has_map_ranking(server)

    row = db.query(StatsShare).filter(StatsShare.server_id == server_id).first()
    if row:
        if want_maps is not None and row.include_map_ranking != include:
            row.include_map_ranking = include
            db.commit()
            db.refresh(row)
        return _share_out(row, include_map_ranking=_effective_map_ranking(row, server))

    row = StatsShare(
        token=_allocate_token(db),
        server_id=server_id,
        created_at=utcnow(),
        include_map_ranking=include,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _share_out(row, include_map_ranking=_effective_map_ranking(row, server))


@admin_router.delete("/{server_id}/stats-share", status_code=204)
def revoke_stats_share(
    server_id: int,
    db: Session = Depends(get_db),
) -> Response:
    get_server_or_404(db, server_id)
    row = db.query(StatsShare).filter(StatsShare.server_id == server_id).first()
    if row:
        db.delete(row)
        db.commit()
    return Response(status_code=204)


@public_router.get("/{token}/meta", response_model=PublicStatsMeta)
def public_stats_meta(
    token: str,
    request: Request,
    db: Session = Depends(get_db),
) -> PublicStatsMeta:
    _limit_public(request)
    row, server = _share_and_server(db, token)
    features = _adapter_features(server)
    include_maps = _effective_map_ranking(row, server)
    return PublicStatsMeta(
        token=row.token,
        server_name=server.name or "Server",
        server_type=(server.server_type or DEFAULT_SERVER_TYPE),
        include_map_ranking=include_maps,
        features=PublicStatsFeatures(
            player_score=bool(features.player_score),
            map_ranking=include_maps,
            structured_player_list=bool(features.structured_player_list),
        ),
    )


@public_router.get("/{token}/chart", response_model=PublicNamedPlayerStatsOut)
def public_stats_chart(
    token: str,
    request: Request,
    range: str = Query(default="24h", pattern="^(24h|7d|30d|180d|1y)$"),
    db: Session = Depends(get_db),
) -> PublicNamedPlayerStatsOut:
    _limit_public(request)
    row, _server = _share_and_server(db, token)
    full = build_player_stats(db, row.server_id, range, include_names=True)
    return to_named_public_stats(full)


@public_router.get("/{token}/roster", response_model=PublicRosterOut)
def public_stats_roster(
    token: str,
    request: Request,
    db: Session = Depends(get_db),
) -> PublicRosterOut:
    _limit_public(request)
    row, _server = _share_and_server(db, token)
    return PublicRosterOut(players=build_public_roster(db, row.server_id))


@public_router.get("/{token}/leaderboard", response_model=PublicLeaderboardOut)
def public_stats_leaderboard(
    token: str,
    request: Request,
    db: Session = Depends(get_db),
) -> PublicLeaderboardOut:
    _limit_public(request)
    row, _server = _share_and_server(db, token)
    return build_public_leaderboard(db, row.server_id)


@public_router.get("/{token}/map-stats", response_model=PublicMapStatsOut)
def public_stats_map_stats(
    token: str,
    request: Request,
    range: str = Query(default="7d", pattern="^(24h|7d|30d|180d|1y)$"),
    combine_gamemodes: bool = Query(default=False),
    min_active_minutes: float = Query(
        default=DEFAULT_MIN_ACTIVE_MINUTES,
        ge=0,
        le=24 * 60,
    ),
    db: Session = Depends(get_db),
) -> PublicMapStatsOut:
    _limit_public(request)
    row, server = _share_and_server(db, token)
    if not _effective_map_ranking(row, server):
        raise HTTPException(status_code=404, detail="Not found")
    full = build_map_stats(
        db,
        server,
        range,
        combine_gamemodes=combine_gamemodes,
        min_active_minutes=min_active_minutes,
    )
    return PublicMapStatsOut(
        range=full.range,
        from_time=full.from_time,
        to_time=full.to_time,
        min_active_minutes=full.min_active_minutes,
        combine_gamemodes=full.combine_gamemodes,
        data_since=full.data_since,
        rows=full.rows,
    )
