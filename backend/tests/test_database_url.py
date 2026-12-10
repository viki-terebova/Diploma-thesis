"""The database connection from separate parameters.

Requirements checked here:
- the connection is built from ARIADNE_DATABASE_HOST, _PORT, _NAME, _USER and _PASSWORD by the
  library (SQLAlchemy `URL.create`), never by joining text, so any character in a value is passed unchanged;
- the port is optional (5432) and must be a number from 1 to 65535;
- every missing or empty parameter is named in one error;
- the old ARIADNE_DATABASE_URL is refused, so that a forgotten URL with a password is not silently used;
- no error message contains the password or the value of a parameter;
- the parameters really connect and migrate (`ariadne migrate`, the sessions of the CLI); a wrong password does not.
"""

from __future__ import annotations

import pytest
from sqlalchemy import make_url, text
from sqlalchemy.exc import OperationalError

from ariadne_doc_assistant.storage.session import database_url as read_url

PASSWORD = "p@ss:w/rd?#%41 '\""

PARTS = {
    "ARIADNE_DATABASE_HOST": "db",
    "ARIADNE_DATABASE_PORT": "6543",
    "ARIADNE_DATABASE_NAME": "ariadne",
    "ARIADNE_DATABASE_USER": "ariadne@team",
    "ARIADNE_DATABASE_PASSWORD": PASSWORD,
}


def test_url_is_built_from_the_parts() -> None:
    url = read_url(PARTS)
    assert url.drivername == "postgresql+psycopg"
    assert (url.host, url.port, url.database, url.username, url.password) == (
        "db", 6543, "ariadne", "ariadne@team", PASSWORD,
    )


def test_port_defaults_to_5432() -> None:
    parts = {k: v for k, v in PARTS.items() if k != "ARIADNE_DATABASE_PORT"}
    assert read_url(parts).port == 5432
    assert read_url({**parts, "ARIADNE_DATABASE_PORT": ""}).port == 5432


@pytest.mark.parametrize("port", ["abc", "0", "65536", "-1", "54 32"])
def test_invalid_port_is_an_error(port) -> None:
    with pytest.raises(RuntimeError) as error:
        read_url({**PARTS, "ARIADNE_DATABASE_PORT": port})
    message = str(error.value)
    assert "ARIADNE_DATABASE_PORT" in message
    assert PASSWORD not in message


def test_all_missing_parts_are_named_in_one_error() -> None:
    with pytest.raises(RuntimeError) as error:
        read_url({"ARIADNE_DATABASE_NAME": "ariadne", "ARIADNE_DATABASE_USER": ""})
    message = str(error.value)
    for name in ("ARIADNE_DATABASE_HOST", "ARIADNE_DATABASE_USER", "ARIADNE_DATABASE_PASSWORD"):
        assert name in message
    assert "ARIADNE_DATABASE_NAME" not in message
    assert "ARIADNE_DATABASE_PORT" not in message  # optional


@pytest.mark.parametrize("missing", [k for k in PARTS if k != "ARIADNE_DATABASE_PORT"])
def test_each_required_part_is_required(missing) -> None:
    with pytest.raises(RuntimeError, match=missing):
        read_url({k: v for k, v in PARTS.items() if k != missing})


def test_old_database_url_is_refused_without_showing_it() -> None:
    with pytest.raises(RuntimeError) as error:
        read_url({**PARTS, "ARIADNE_DATABASE_URL": "postgresql+psycopg://u:old-secret@db/ariadne"})
    message = str(error.value)
    assert "ARIADNE_DATABASE_URL" in message
    assert "old-secret" not in message and PASSWORD not in message


def test_parts_connect_and_migrate(database_environment, database_url, migrated_engine) -> None:
    from sqlalchemy import create_engine

    from ariadne_doc_assistant.cli import main

    assert main(["migrate"]) == 0
    engine = create_engine(read_url())
    try:
        with engine.connect() as connection:
            assert connection.execute(text("select current_user")).scalar() == make_url(database_url).username
    finally:
        engine.dispose()


def test_wrong_password_does_not_connect(database_environment, migrated_engine, monkeypatch) -> None:
    """Shows that the previous test really used the password from ARIADNE_DATABASE_PASSWORD."""
    from ariadne_doc_assistant.cli import main

    monkeypatch.setenv("ARIADNE_DATABASE_PASSWORD", "wrong-password")
    with pytest.raises(OperationalError, match="password authentication failed") as error:
        main(["migrate"])
    assert "wrong-password" not in str(error.value)
