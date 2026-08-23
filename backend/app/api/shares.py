"""Combined share status for the server-detail manage-shares popover."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.chart_share import ChartShareOut
from app.api.chart_share import _share_out as _chart_out
from app.api.map_share import SERVER_TYPE as PALWORLD_TYPE
from app.api.map_share import MapShareOut
from app.api.map_share import _share_out as _map_out
from app.api.servers import get_server_or_404
from app.api.stats_share import StatsShareOut
from app.api.stats_share import (
    _effective_map_ranking,
    _share_out as _stats_out,
    _type_has_map_ranking,
)
from app.database import get_db
from app.models import ChartShare, MapShare, StatsShare

router = APIRouter(prefix="/api/servers", tags=["shares"])


class ServerSharesOut(BaseModel):
    chart: ChartShareOut | None = None
    stats: StatsShareOut | None = None
    map: MapShareOut | None = None
    map_available: bool = False
    map_ranking_available: bool = False


@router.get("/{server_id}/shares", response_model=ServerSharesOut)
def list_server_shares(
    server_id: int,
    db: Session = Depends(get_db),
) -> ServerSharesOut:
    """Current chart / stats-dashboard / Palworld-map share state for one server.

    Missing kinds are null rather than 404 so the popover can load in one shot.
    Create / copy / revoke stay on the per-kind routes.
    """
    server = get_server_or_404(db, server_id)
    st = (server.server_type or "").strip().lower()
    map_available = st == PALWORLD_TYPE
    map_ranking_available = _type_has_map_ranking(server)

    chart_row = db.query(ChartShare).filter(ChartShare.server_id == server_id).first()
    stats_row = db.query(StatsShare).filter(StatsShare.server_id == server_id).first()
    map_row = (
        db.query(MapShare).filter(MapShare.server_id == server_id).first()
        if map_available
        else None
    )

    return ServerSharesOut(
        chart=_chart_out(chart_row) if chart_row else None,
        stats=(
            _stats_out(
                stats_row,
                include_map_ranking=_effective_map_ranking(stats_row, server),
            )
            if stats_row
            else None
        ),
        map=_map_out(map_row) if map_row else None,
        map_available=map_available,
        map_ranking_available=map_ranking_available,
    )
