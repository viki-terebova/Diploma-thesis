"""The tokens of the trigger API.

Requirements checked here:
- a new token is random: two tokens are never the same; it is returned once and never stored, only its hash;
- a source may have several named tokens; each is accepted only for its own source;
- a revoked token is refused; its row stays, with the time of the revocation; its name may then be used again;
- a name is unique among the tokens of a source that are not revoked, but two sources may use the same name;
- an accepted token records when it was last used; a refused one changes nothing;
- the list of tokens shows the source, the name, and the times, and can be limited to one source; it never
  contains the token;
- a token for an unknown source, a second active token with the same name, and the revocation of a token that
  does not exist are errors that name the source or the token.
"""

from __future__ import annotations

from dataclasses import astuple
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant import trigger_tokens
from ariadne_doc_assistant.configuration import AriadneConfig, load_config
from ariadne_doc_assistant.storage.sync import sync_configuration
from ariadne_doc_assistant.trigger_tokens import TokenError

CONFIG = """
clones_dir: {clones}
sources:
  - name: payment-config
    url: https://git.example.com/team-a/payment-config.git
    branch: main
    watched_files: [config/*.yaml]
  - name: shipping-config
    url: https://git.example.com/team-a/shipping-config.git
    branch: main
    watched_files: [config/*.yaml]
default_team: team-docs
models:
  - name: some-model
"""


@pytest.fixture
def config(tmp_path: Path) -> AriadneConfig:
    path = tmp_path / "ariadne.yaml"
    path.write_text(CONFIG.format(clones=(tmp_path / "clones").as_posix()), encoding="utf-8")
    return load_config(path)


@pytest.fixture
def db(db: sessionmaker[Session], config: AriadneConfig) -> sessionmaker[Session]:
    with db.begin() as session:
        sync_configuration(session, config)
    return db


def create(db: sessionmaker[Session], source: str, name: str) -> str:
    with db.begin() as session:
        return trigger_tokens.create(session, source, name)


def accepted(db: sessionmaker[Session], source: str, token: str | None) -> bool:
    with db.begin() as session:
        return trigger_tokens.accept(session, source, token)


def listed(db: sessionmaker[Session], source: str | None = None) -> dict[tuple[str, str], trigger_tokens.TokenInfo]:
    with db() as session:
        return {(t.source, t.name): t for t in trigger_tokens.list_tokens(session, source)}


def revoke(db: sessionmaker[Session], source: str, name: str) -> None:
    with db.begin() as session:
        trigger_tokens.revoke(session, source, name)


def test_a_new_token_is_accepted_for_its_source(db: sessionmaker[Session]) -> None:
    token = create(db, "payment-config", "ci")
    assert token
    assert accepted(db, "payment-config", token)


def test_tokens_are_random(db: sessionmaker[Session]) -> None:
    tokens = {create(db, "payment-config", f"ci-{n}") for n in range(20)}
    assert len(tokens) == 20


def test_the_token_itself_is_never_stored(db: sessionmaker[Session]) -> None:
    token = create(db, "payment-config", "ci")
    with db() as session:
        rows = session.execute(text("SELECT * FROM trigger_token")).all()
    assert len(rows) == 1
    assert not any(token in str(value) for value in rows[0])


def test_a_token_is_refused_for_another_source(db: sessionmaker[Session]) -> None:
    token = create(db, "payment-config", "ci")
    assert not accepted(db, "shipping-config", token)


@pytest.mark.parametrize("token", [None, "", "wrong"], ids=["none", "empty", "wrong"])
def test_a_missing_or_wrong_token_is_refused(db: sessionmaker[Session], token: str | None) -> None:
    create(db, "payment-config", "ci")
    assert not accepted(db, "payment-config", token)


def test_a_source_has_several_tokens(db: sessionmaker[Session]) -> None:
    first = create(db, "payment-config", "ci")
    second = create(db, "payment-config", "laptop")
    assert first != second
    assert accepted(db, "payment-config", first)
    assert accepted(db, "payment-config", second)


def test_a_revoked_token_is_refused_and_the_others_still_work(db: sessionmaker[Session]) -> None:
    old = create(db, "payment-config", "ci")
    other = create(db, "payment-config", "laptop")
    revoke(db, "payment-config", "ci")
    assert not accepted(db, "payment-config", old)
    assert accepted(db, "payment-config", other)
    assert listed(db)[("payment-config", "ci")].revoked_at is not None
    assert listed(db)[("payment-config", "laptop")].revoked_at is None


def test_the_name_of_a_revoked_token_can_be_used_again(db: sessionmaker[Session]) -> None:
    old = create(db, "payment-config", "ci")
    revoke(db, "payment-config", "ci")
    new = create(db, "payment-config", "ci")
    assert accepted(db, "payment-config", new)
    assert not accepted(db, "payment-config", old)


def test_a_second_active_token_with_the_same_name_is_an_error(db: sessionmaker[Session]) -> None:
    first = create(db, "payment-config", "ci")
    with pytest.raises(TokenError, match="ci"):
        create(db, "payment-config", "ci")
    assert accepted(db, "payment-config", first)
    assert len(listed(db)) == 1


def test_two_sources_may_use_the_same_name(db: sessionmaker[Session]) -> None:
    payment = create(db, "payment-config", "ci")
    shipping = create(db, "shipping-config", "ci")
    assert accepted(db, "payment-config", payment)
    assert accepted(db, "shipping-config", shipping)


def test_a_token_for_an_unknown_source_is_an_error(db: sessionmaker[Session]) -> None:
    with pytest.raises(TokenError, match="unknown-source"):
        create(db, "unknown-source", "ci")


@pytest.mark.parametrize(("source", "name"), [("payment-config", "missing"), ("unknown-source", "ci")])
def test_revoking_a_token_that_does_not_exist_is_an_error(db: sessionmaker[Session], source: str, name: str) -> None:
    create(db, "payment-config", "ci")
    with pytest.raises(TokenError, match=name):
        revoke(db, source, name)


def test_revoking_twice_is_an_error(db: sessionmaker[Session]) -> None:
    create(db, "payment-config", "ci")
    revoke(db, "payment-config", "ci")
    with pytest.raises(TokenError, match="ci"):
        revoke(db, "payment-config", "ci")


def test_an_accepted_token_records_its_last_use(db: sessionmaker[Session]) -> None:
    token = create(db, "payment-config", "ci")
    assert listed(db)[("payment-config", "ci")].last_used_at is None
    accepted(db, "payment-config", token)
    first_use = listed(db)[("payment-config", "ci")].last_used_at
    assert first_use is not None
    accepted(db, "payment-config", token)
    assert listed(db)[("payment-config", "ci")].last_used_at >= first_use


def test_a_refused_token_changes_nothing(db: sessionmaker[Session]) -> None:
    token = create(db, "payment-config", "ci")
    before = listed(db)
    accepted(db, "shipping-config", token)
    assert listed(db) == before
    revoke(db, "payment-config", "ci")
    after_revoke = listed(db)
    accepted(db, "payment-config", token)
    assert listed(db) == after_revoke


def test_the_list_shows_names_and_times_but_never_the_token(db: sessionmaker[Session]) -> None:
    tokens = [create(db, "payment-config", "ci"), create(db, "shipping-config", "ci")]
    everything = listed(db)
    assert set(everything) == {("payment-config", "ci"), ("shipping-config", "ci")}
    assert all(t.created_at is not None for t in everything.values())
    printed = " ".join(f"{t!r} {astuple(t)}" for t in everything.values())
    assert not any(token in printed for token in tokens)
    assert set(listed(db, "shipping-config")) == {("shipping-config", "ci")}
