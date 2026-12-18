"""Conditional writes for the three per-server public links."""

import secrets
from typing import Annotated, TypeVar

from fastapi import Header, HTTPException
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import ChartShare, MapShare, StatsShare

Share = TypeVar("Share", ChartShare, MapShare, StatsShare)
ExpectedShare = Annotated[
    str | None,
    Header(
        alias="X-Expected-Share",
        description="The link token shown to the operator, or 'none' when creating a link.",
    ),
]


def _changed() -> HTTPException:
    return HTTPException(status_code=409, detail="This share link changed. Review the current link.")


def save_share(
    db: Session, model: type[Share], server_id: int, expected: str | None, **changes: bool
) -> Share:
    """Keep legacy create-or-fetch requests idempotent and guard edits by token.

    Compare inside the write itself. Two operators can create or revoke a
    link between a SELECT and a subsequent unconditional UPDATE or INSERT.
    The route builds its response before committing so it describes this write.
    """
    rows = db.query(model).filter(model.server_id == server_id)
    if expected is None or expected == "none":
        insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
        statement = insert(model).values(
            server_id=server_id, token=secrets.token_urlsafe(32), **changes
        )
        # psycopg can report -1 for rowcount even when ON CONFLICT skipped
        # the insert. Only a returned row proves this request created a link.
        statement = statement.on_conflict_do_nothing(index_elements=["server_id"])
        created = db.scalar(statement.returning(model))
        if created is not None:
            return created
        if expected == "none":
            raise _changed()
    else:
        rows = rows.filter(model.token == expected)

    if changes:
        rows.update(changes, synchronize_session=False)
    row = rows.populate_existing().first()
    if row is None:
        raise _changed()
    return row


def revoke_share(
    db: Session, model: type[Share], server_id: int, expected: str | None
) -> None:
    rows = db.query(model).filter(model.server_id == server_id)
    if expected is not None:
        rows = rows.filter(model.token == expected)
    deleted = rows.delete(synchronize_session="fetch")
    if not deleted and expected is not None:
        raise _changed()
    db.commit()
