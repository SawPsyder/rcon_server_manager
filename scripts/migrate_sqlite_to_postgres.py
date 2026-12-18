#!/usr/bin/env python3
"""Copy data from a local SQLite app.db into Postgres (SQLAlchemy models).

Usage (from repo root, with backend venv activated):

  # Set DATABASE_URL to the empty destination in your environment.
  python scripts/migrate_sqlite_to_postgres.py --sqlite data/app.db

Stop both app instances first. Use an empty target to avoid mixing unrelated
user and server IDs. --force replaces all app tables in one transaction.
Keep the source encryption key with the new installation.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import create_engine, inspect, select, text  # noqa: E402
from sqlalchemy.engine import Connection  # noqa: E402

from app.models import Base  # noqa: E402


def copy_tables(src: Connection, dst: Connection, *, force: bool = False) -> None:
    """Copy the current model in FK order inside the caller's transaction."""
    tables = Base.metadata.sorted_tables
    source = inspect(src)
    if not source.has_table("servers"):
        raise ValueError("Source is not a manager database (missing servers table)")
    for table in tables:
        if not source.has_table(table.name):
            continue  # Table added after this SQLite installation.
        columns = {c["name"] for c in source.get_columns(table.name)}
        missing = set(table.c.keys()) - columns
        if missing:
            raise ValueError(
                f"Upgrade SQLite with the current app before copying. "
                f"Missing columns in {table.name}: {sorted(missing)}"
            )

    Base.metadata.create_all(dst)
    if force:
        # Truncate together, without CASCADE into unrelated tables.
        names = ", ".join(dst.dialect.identifier_preparer.format_table(t) for t in tables)
        dst.execute(text(f"TRUNCATE TABLE {names} RESTART IDENTITY"))
    else:
        for table in tables:
            if dst.execute(select(table).limit(1)).first() is not None:
                raise ValueError(
                    f"Target table {table.name} already has data. Use an empty database "
                    "or --force to replace all app data."
                )

    for table in tables:
        if not source.has_table(table.name):
            continue
        count = 0
        # A long-running server can have millions of history samples.
        for batch in src.execute(select(table)).mappings().partitions(1000):
            dst.execute(table.insert(), [dict(row) for row in batch])
            count += len(batch)
        print(f"copied {table.name}: {count} row(s)")


def reset_sequences(dst: Connection) -> None:
    for table in Base.metadata.sorted_tables:
        if list(table.primary_key.columns.keys()) != ["id"]:
            continue
        name = dst.dialect.identifier_preparer.format_table(table)
        dst.execute(
            text(
                f"SELECT setval(pg_get_serial_sequence(:table, 'id'), "
                f"COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM {name}"
            ),
            {"table": name},
        )


def _normalize_pg(url: str) -> str:
    url = url.strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://") and "+psycopg" not in url.split("://", 1)[0]:
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate SQLite app.db → Postgres")
    parser.add_argument(
        "--sqlite",
        type=Path,
        default=ROOT / "data" / "app.db",
        help="Source SQLite path",
    )
    parser.add_argument(
        "--postgres-url",
        default=os.environ.get("DATABASE_URL", ""),
        help="Target DATABASE_URL (or set env DATABASE_URL)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="TRUNCATE all app tables on Postgres before copy (destructive)",
    )
    args = parser.parse_args()

    if not args.sqlite.is_file():
        print(f"SQLite file not found: {args.sqlite}", file=sys.stderr)
        return 1
    if not args.postgres_url:
        print("Provide --postgres-url or DATABASE_URL", file=sys.stderr)
        return 1

    src_url = f"sqlite:///{args.sqlite.resolve().as_posix()}"
    dst_url = _normalize_pg(args.postgres_url)

    src_engine = create_engine(src_url, connect_args={"check_same_thread": False})
    dst_engine = create_engine(dst_url, pool_pre_ping=True, hide_parameters=True)

    if dst_engine.dialect.name != "postgresql":
        print("Target must be a PostgreSQL database", file=sys.stderr)
        return 1
    try:
        with src_engine.connect() as src, dst_engine.begin() as dst:
            # SQLite returns naive UTC datetimes. Do not reinterpret them in
            # the PostgreSQL server's local timezone on insert.
            dst.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            copy_tables(src, dst, force=args.force)
            reset_sequences(dst)
        print("Done. Keep the original DATA_DIR/.encryption_key or ENCRYPTION_KEY.")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"Migration failed: {exc}", file=sys.stderr)
        return 1
    finally:
        src_engine.dispose()
        dst_engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
