"""Test fixtures: the database `ariadne_test` in the PostgreSQL of docker compose, migrated to the latest schema.

The tests need a real PostgreSQL, because the core uses FOR UPDATE SKIP LOCKED,
advisory locks, and full-text search. They create their own database
`ariadne_test` on the server of the service `db` and drop it at the end; the database of the
demo, `ariadne`, is never touched. Start the server first with `docker compose up -d db`.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, Engine, create_engine, make_url, text
from sqlalchemy.orm import Session, sessionmaker

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE = "ariadne_test"


def alembic_config(url: str) -> Config:
    from ariadne_doc_assistant.migrate import alembic_config as package_config

    return package_config(url)


def _server_url(database: str) -> URL:
    """The PostgreSQL of docker compose, as published on this computer (docker-compose.yml)."""
    return URL.create(
        "postgresql+psycopg",
        username="ariadne",
        password=os.environ.get("ARIADNE_DATABASE_PASSWORD", ""),
        host="127.0.0.1",
        port=int(os.environ.get("ARIADNE_DATABASE_HOST_PORT", "55432")),
        database=database,
    )


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    if not os.environ.get("ARIADNE_DATABASE_PASSWORD"):
        pytest.fail("The tests need ARIADNE_DATABASE_PASSWORD in this shell, with the value from `.env`.",
                    pytrace=False)
    server = create_engine(_server_url("ariadne"), isolation_level="AUTOCOMMIT", connect_args={"connect_timeout": 3})
    try:
        with server.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{TEST_DATABASE}" WITH (FORCE)'))
            connection.execute(text(f'CREATE DATABASE "{TEST_DATABASE}"'))
    except Exception as error:
        server.dispose()
        pytest.fail(
            "The tests need the PostgreSQL of docker compose on 127.0.0.1:"
            f"{_server_url('ariadne').port}. Start it with `docker compose up -d db`, and check that "
            "ARIADNE_DATABASE_PASSWORD in this shell has the value from `.env`. "
            f"({type(error).__name__}, without details, which could contain the password)",
            pytrace=False,
        )
    try:
        yield _server_url(TEST_DATABASE).render_as_string(hide_password=False)
    finally:
        with server.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{TEST_DATABASE}" WITH (FORCE)'))
        server.dispose()


@pytest.fixture
def database_environment(database_url: str, monkeypatch) -> dict[str, str]:
    """The test database in Ariadne's own environment variables; nothing comes from libpq's PG* variables."""
    url = make_url(database_url)
    parts = {
        "ARIADNE_DATABASE_HOST": url.host,
        "ARIADNE_DATABASE_PORT": str(url.port),
        "ARIADNE_DATABASE_NAME": url.database,
        "ARIADNE_DATABASE_USER": url.username,
        "ARIADNE_DATABASE_PASSWORD": url.password,
    }
    for name, value in parts.items():
        monkeypatch.setenv(name, value)
    for name in ("ARIADNE_DATABASE_URL", "PGPASSWORD", "PGHOST", "PGPORT", "PGUSER", "PGDATABASE"):
        monkeypatch.delenv(name, raising=False)
    return parts


@pytest.fixture(scope="session")
def migrated_engine(database_url: str) -> Iterator[Engine]:
    command.upgrade(alembic_config(database_url), "head")
    engine = create_engine(database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def db(migrated_engine: Engine) -> Iterator[sessionmaker[Session]]:
    """Sessions that really commit (for code that manages its own transactions); emptied after the test."""
    from ariadne_doc_assistant.storage import models  # noqa: F401  (registers the tables)
    from ariadne_doc_assistant.storage.base import Base

    yield sessionmaker(bind=migrated_engine, expire_on_commit=False)
    tables = ", ".join(f'"{name}"' for name in Base.metadata.tables)
    with migrated_engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture
def session(migrated_engine: Engine) -> Iterator[Session]:
    """A session whose changes are rolled back after the test."""
    connection = migrated_engine.connect()
    transaction = connection.begin()
    db = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")()
    try:
        yield db
    finally:
        db.close()
        transaction.rollback()
        connection.close()
