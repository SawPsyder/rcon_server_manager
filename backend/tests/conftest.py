"""Exercise database-sensitive queries on SQLite and optionally PostgreSQL."""

import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema

from app.models import Base

_POSTGRES = os.environ.get("SSM_TEST_POSTGRES_URL")


@pytest.fixture(params=["sqlite", "postgresql"] if _POSTGRES else ["sqlite"])
def db_connection(request):
    """Never use the application DATABASE_URL or an existing PostgreSQL schema."""
    postgres = request.param == "postgresql"
    engine = create_engine(_POSTGRES if postgres else "sqlite://")
    try:
        with engine.connect() as conn:
            if postgres:
                # The outer transaction rolls back the entire schema on close.
                schema = f"ssm_test_{uuid4().hex}"
                conn.execute(CreateSchema(schema))
                conn.exec_driver_sql(f"SET LOCAL search_path TO {schema}")
                conn.exec_driver_sql("SET LOCAL TIME ZONE 'UTC'")
            else:
                conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            yield conn
    finally:
        engine.dispose()


@pytest.fixture
def db(db_connection):
    Base.metadata.create_all(db_connection)
    with Session(bind=db_connection, join_transaction_mode="create_savepoint") as session:
        yield session
