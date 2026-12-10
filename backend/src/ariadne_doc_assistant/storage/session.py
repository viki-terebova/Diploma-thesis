"""Database engine and sessions.

The connection is given by separate environment variables: ARIADNE_DATABASE_HOST,
ARIADNE_DATABASE_PORT (optional, 5432), ARIADNE_DATABASE_NAME, ARIADNE_DATABASE_USER and
ARIADNE_DATABASE_PASSWORD; they are never read from a file. SQLAlchemy builds the URL from them, so no
value has to be escaped. No error message contains a value.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import URL, Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

DRIVER = "postgresql+psycopg"
DEFAULT_PORT = 5432
HOST_ENV = "ARIADNE_DATABASE_HOST"
PORT_ENV = "ARIADNE_DATABASE_PORT"
NAME_ENV = "ARIADNE_DATABASE_NAME"
USER_ENV = "ARIADNE_DATABASE_USER"
PASSWORD_ENV = "ARIADNE_DATABASE_PASSWORD"
OLD_URL_ENV = "ARIADNE_DATABASE_URL"


def database_url(environ: Mapping[str, str] | None = None) -> URL:
    """The connection as a URL object. Its text form hides the password, so it is never turned into text."""
    environ = os.environ if environ is None else environ
    if environ.get(OLD_URL_ENV):
        raise RuntimeError(
            f"{OLD_URL_ENV} is no longer used; set {HOST_ENV}, {PORT_ENV}, {NAME_ENV}, {USER_ENV} "
            f"and {PASSWORD_ENV} instead and remove {OLD_URL_ENV}"
        )
    required = (HOST_ENV, NAME_ENV, USER_ENV, PASSWORD_ENV)
    missing = [name for name in required if not environ.get(name)]
    if missing:
        raise RuntimeError(f"Environment variables not set: {', '.join(missing)}")
    return URL.create(
        DRIVER,
        username=environ[USER_ENV],
        password=environ[PASSWORD_ENV],
        host=environ[HOST_ENV],
        port=_port(environ.get(PORT_ENV)),
        database=environ[NAME_ENV],
    )


def _port(value: str | None) -> int:
    if not value:
        return DEFAULT_PORT
    if not value.isascii() or not value.isdigit() or not 1 <= int(value) <= 65535:
        raise RuntimeError(f"{PORT_ENV} must be a number from 1 to 65535")
    return int(value)


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    return create_engine(database_url(), pool_pre_ping=True)


@lru_cache(maxsize=1)
def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)


@contextmanager
def session_scope(factory: sessionmaker[Session] | None = None) -> Iterator[Session]:
    """One transaction: commit on success, roll back on error."""
    session = (factory or get_session_factory())()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()
