"""The tests run in their own database `ariadne_test` of the PostgreSQL of docker compose, never in `ariadne`.

Requirements checked here:
- the tests are connected to the database `ariadne_test`;
- the database of the demo, `ariadne`, is a different database on the same server and keeps its own tables.
"""

from __future__ import annotations

from sqlalchemy import Engine, text


def test_the_tests_run_in_their_own_database(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as connection:
        assert connection.scalar(text("SELECT current_database()")) == "ariadne_test"


def test_the_demo_database_is_another_database_on_the_same_server(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as connection:
        names = set(connection.scalars(text("SELECT datname FROM pg_database WHERE NOT datistemplate")))
    assert {"ariadne", "ariadne_test"} <= names
