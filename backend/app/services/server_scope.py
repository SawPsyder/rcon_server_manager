"""Keep data for unavailable adapters intact and out of live operations.

The database may have been used by a different version of the manager.
Scope queries before loading credentials, claiming jobs or returning history.
Migrations and backups still see the complete database.
"""

from sqlalchemy import Select, func, select
from sqlalchemy.orm import InstrumentedAttribute, Query, Session
from sqlalchemy.sql import ColumnElement

from app.models import Server, ServerSchedule
from app.server_types import DEFAULT_SERVER_TYPE, list_server_types


def supported_type(column: InstrumentedAttribute[str]) -> ColumnElement[bool]:
    # Match get_adapter's handling of case and older, untyped rows.
    key = func.coalesce(func.nullif(func.lower(func.trim(column)), ""), DEFAULT_SERVER_TYPE)
    return key.in_([info.id for info in list_server_types()])


def supported_servers(db: Session) -> Query[Server]:
    return db.query(Server).filter(supported_type(Server.server_type))


def get_supported_server(db: Session, server_id: int) -> Server | None:
    return supported_servers(db).filter(Server.id == server_id).first()


def supported_server_ids() -> Select[tuple[int]]:
    return select(Server.id).where(supported_type(Server.server_type))


def supported_schedules(db: Session) -> Query[ServerSchedule]:
    return db.query(ServerSchedule).filter(ServerSchedule.server_id.in_(supported_server_ids()))
