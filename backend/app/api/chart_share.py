"""Admin chart share CRUD + public chart read (no auth)."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.servers import get_server_or_404
from app.api.share_write import ExpectedShare, revoke_share, save_share
from app.api.stats import PublicPlayerStatsOut, build_player_stats, to_public_stats
from app.database import get_db
from app.deps import client_ip
from app.models import ChartShare
from app.services import rate_limit
from app.services.server_scope import get_supported_server

admin_router = APIRouter(prefix="/api/servers", tags=["chart-share"])
public_router = APIRouter(prefix="/api/public/charts", tags=["public-charts"])

PUBLIC_SHARE_LIMIT = 40
PUBLIC_SHARE_WINDOW = 60


def _limit_public(request: Request) -> None:
    ip = client_ip(request) or "unknown"
    if not rate_limit.check(f"public-share:ip:{ip}", PUBLIC_SHARE_LIMIT, PUBLIC_SHARE_WINDOW):
        raise HTTPException(status_code=429, detail="Too many requests")


class ChartShareOut(BaseModel):
    token: str
    url_path: str
    created_at: datetime


class PublicChartMeta(BaseModel):
    token: str
    server_name: str


def _url_path(token: str) -> str:
    return f"/share/c/{token}"


def _share_out(row: ChartShare) -> ChartShareOut:
    return ChartShareOut(
        token=row.token,
        url_path=_url_path(row.token),
        created_at=row.created_at,
    )


def _get_share_by_token(db: Session, token: str) -> ChartShare:
    row = (
        db.query(ChartShare)
        .filter(ChartShare.token == (token or "").strip())
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Not found")
    return row


@admin_router.get("/{server_id}/chart-share", response_model=ChartShareOut)
def get_chart_share(
    server_id: int,
    db: Session = Depends(get_db),
) -> ChartShareOut:
    get_server_or_404(db, server_id)
    row = db.query(ChartShare).filter(ChartShare.server_id == server_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="No share link")
    return _share_out(row)


@admin_router.post("/{server_id}/chart-share", response_model=ChartShareOut)
def create_or_get_chart_share(
    server_id: int,
    db: Session = Depends(get_db),
    expected: ExpectedShare = None,
) -> ChartShareOut:
    get_server_or_404(db, server_id)
    row = save_share(db, ChartShare, server_id, expected)
    result = _share_out(row)
    db.commit()
    return result


@admin_router.delete("/{server_id}/chart-share", status_code=204)
def revoke_chart_share(
    server_id: int,
    db: Session = Depends(get_db),
    expected: ExpectedShare = None,
) -> Response:
    get_server_or_404(db, server_id)
    revoke_share(db, ChartShare, server_id, expected)
    return Response(status_code=204)


@public_router.get("/{token}/meta", response_model=PublicChartMeta)
def public_chart_meta(
    token: str,
    request: Request,
    db: Session = Depends(get_db),
) -> PublicChartMeta:
    _limit_public(request)
    row = _get_share_by_token(db, token)
    server = get_supported_server(db, row.server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Not found")
    return PublicChartMeta(token=row.token, server_name=server.name or "Server")


@public_router.get("/{token}/stats", response_model=PublicPlayerStatsOut)
def public_chart_stats(
    token: str,
    request: Request,
    range: str = Query(default="24h", pattern="^(24h|7d|30d|180d|1y)$"),
    db: Session = Depends(get_db),
) -> PublicPlayerStatsOut:
    _limit_public(request)
    row = _get_share_by_token(db, token)
    if not get_supported_server(db, row.server_id):
        raise HTTPException(status_code=404, detail="Not found")
    # Count-only: no server_id, no player names / roster
    full = build_player_stats(db, row.server_id, range, include_names=False)
    return to_public_stats(full)
