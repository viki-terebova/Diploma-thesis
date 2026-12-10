"""Sign-in through the backend.

Requirements checked here:
- without a `sign_in` section, `GET /api/session` says that there is no sign-in, the API needs no session,
  and `/auth/login` does not exist;
- with `sign_in`, the address of Ariadne must use https unless it is on localhost; the client secret comes from
  the environment variable named in the configuration, and the backend does not start without it;
- `GET /auth/login` redirects to the identity provider with the authorization code flow, PKCE (S256), `state`,
  and `nonce`, which differ at every sign-in, and sets a `__Host-` sign-in cookie that is Secure, HttpOnly,
  SameSite=Lax, for the whole site, without a domain;
- `GET /auth/callback` exchanges the code with the client secret and the PKCE verifier and creates a session:
  a `__Host-` cookie that is Secure, HttpOnly, SameSite=Strict, for the whole site, without a domain;
  then it redirects to the start page; every sign-in creates a new session;
- the browser never gets a token of the identity provider, and the database never holds the session identifier;
- `GET /api/session` gives the name, the teams (top-level groups only), and whether the user is an
  administrator (the configured role); without a valid session it is 401;
- the callback is 401 and creates no session when the state or the sign-in cookie is wrong or missing, the
  provider reports an error, the code is refused, the sign-in is used twice, or the ID token has another
  nonce, issuer, or audience, is expired, or is not signed by the provider;
- a session ends after the idle time without requests, and after the maximum time even with requests;
- `POST /auth/logout` ends the session (the old cookie stops working) and returns the logout address of the
  provider with the ID token as `id_token_hint`;
- with sign-in, the API except the trigger API needs a session (401); a request that changes something needs
  the header `X-Ariadne: 1` (403), also the sign-out; the trigger API needs neither;
- the trigger tokens can be listed, created, and revoked through the API: by the administrator only (403 for
  a member), by anyone without sign-in; a new token is returned once, the list never shows it and names who
  created it.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant import trigger_tokens
from ariadne_doc_assistant.api.app import create_app
from ariadne_doc_assistant.configuration import AriadneConfig, ConfigError, load_config
from ariadne_doc_assistant.storage.base import Base
from tests.oidcserver import CLIENT_SECRET, FakeIdentityProvider

CONFIG = """
clones_dir: {clones}
sources:
  - name: payment-config
    url: https://git.example.com/team-a/payment-config.git
    branch: main
    watched_files: [config/*.yaml]
documentation_targets:
  - name: customer-docs
    url: https://git.example.com/team-b/customer-docs.git
    branch: main
default_team: team-docs
models:
  - name: some-model
"""
SIGN_IN = """
sign_in:
  issuer: {issuer}
  client_id: ariadne
  client_secret_env: ARIADNE_TEST_OIDC_SECRET
  redirect_uri: {redirect_uri}
  groups_claim: groups
  roles_claim: roles
  admin_role: ariadne-admin
  session_idle_minutes: 30
  session_max_hours: 8
"""
REDIRECT_URI = "http://localhost:8000/auth/callback"
SHA = "d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3"
HEADER = {"X-Ariadne": "1"}

ADMIN = {"sub": "u-1", "name": "Alice Admin", "groups": ["/team-docs"], "roles": ["ariadne-admin", "offline_access"]}
MEMBER = {"sub": "u-2", "name": "Bob Member", "groups": ["/team-b", "/team-docs/reviewers", "/other/team-c"],
          "roles": ["offline_access"]}


def write_config(tmp_path: Path, issuer: str | None, redirect_uri: str = REDIRECT_URI) -> AriadneConfig:
    text = CONFIG.format(clones=(tmp_path / "clones").as_posix())
    if issuer is not None:
        text += SIGN_IN.format(issuer=issuer, redirect_uri=redirect_uri)
    path = tmp_path / "ariadne.yaml"
    path.write_text(text, encoding="utf-8")
    return load_config(path)


class Clock:
    def __init__(self) -> None:
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def provider():
    server = FakeIdentityProvider()
    yield server
    server.close()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def config(tmp_path: Path, provider: FakeIdentityProvider, monkeypatch) -> AriadneConfig:
    monkeypatch.setenv("ARIADNE_TEST_OIDC_SECRET", CLIENT_SECRET)
    return write_config(tmp_path, provider.issuer)


@pytest.fixture
def client(config: AriadneConfig, db: sessionmaker[Session], clock: Clock) -> TestClient:
    return TestClient(create_app(config, db, clock=clock), base_url="https://testserver")


def login(client: TestClient):
    response = client.get("/auth/login", follow_redirects=False)
    assert response.is_redirect
    return response


def sign_in(client: TestClient, provider: FakeIdentityProvider, user: dict):
    back = provider.approve(login(client).headers["location"], user)
    return client.get("/auth/callback", params=back, follow_redirects=False)


def cookies_set(response) -> dict[str, dict[str, str]]:
    """The cookies of the response: name -> attributes, with the value under ''."""
    found = {}
    for header in response.headers.get_list("set-cookie"):
        first, *rest = [part.strip() for part in header.split(";")]
        name, _, value = first.partition("=")
        attributes = {"": value.strip('"')}
        for part in rest:
            key, _, val = part.partition("=")
            attributes[key.lower()] = val
        found[name] = attributes
    return found


def session_cookie(response) -> tuple[str, str]:
    cookies = cookies_set(response)
    assert len(cookies) >= 1
    name = next(n for n, a in cookies.items() if a.get("samesite", "").lower() == "strict" and a[""])
    return name, cookies[name][""]


def assert_host_cookie(name: str, attributes: dict[str, str], same_site: str) -> None:
    assert name.startswith("__Host-")
    assert "secure" in attributes
    assert "httponly" in attributes
    assert attributes.get("samesite", "").lower() == same_site
    assert attributes.get("path") == "/"
    assert "domain" not in attributes


# Without sign-in


def test_without_sign_in_nothing_needs_a_session(tmp_path, db):
    client = TestClient(create_app(write_config(tmp_path, None), db), base_url="https://testserver")

    assert client.get("/api/session").json() == {"sign_in": False}
    assert client.get("/api/proposals").status_code == 200
    assert client.get("/auth/login", follow_redirects=False).status_code == 404


def test_without_sign_in_anyone_manages_tokens(tmp_path, db):
    client = TestClient(create_app(write_config(tmp_path, None), db), base_url="https://testserver")

    created = client.post("/api/tokens", json={"source": "payment-config", "name": "ci"})

    assert created.status_code == 201
    listed = client.get("/api/tokens").json()
    assert [(t["source"], t["name"], t["created_by"]) for t in listed] == [("payment-config", "ci", None)]


# Configuration


@pytest.mark.parametrize("redirect_uri", [
    "https://ariadne.example.com/auth/callback",
    "http://localhost:8000/auth/callback",
    "http://127.0.0.1:8000/auth/callback",
])
def test_https_or_localhost_is_accepted(tmp_path, provider, redirect_uri):
    assert write_config(tmp_path, provider.issuer, redirect_uri).sign_in is not None


def test_plain_http_outside_localhost_is_refused(tmp_path, provider):
    with pytest.raises(ConfigError):
        write_config(tmp_path, provider.issuer, "http://ariadne.example.com/auth/callback")


def test_the_backend_needs_the_client_secret(tmp_path, provider, db, monkeypatch):
    monkeypatch.delenv("ARIADNE_TEST_OIDC_SECRET", raising=False)
    config = write_config(tmp_path, provider.issuer)

    with pytest.raises(ConfigError, match="ARIADNE_TEST_OIDC_SECRET"):
        create_app(config, db)


# Signing in


def test_login_redirects_to_the_provider_with_a_sign_in_cookie(client, provider):
    first, second = login(client), login(client)

    queries = [parse_qs(urlsplit(r.headers["location"]).query) for r in (first, second)]
    for query in queries:
        assert {"state", "nonce", "code_challenge"} <= set(query)
        assert query["code_challenge_method"] == ["S256"]
        assert query["redirect_uri"] == [REDIRECT_URI]
    for key in ("state", "nonce", "code_challenge"):
        assert queries[0][key] != queries[1][key]
    cookies = cookies_set(first)
    assert len(cookies) == 1
    [(name, attributes)] = cookies.items()
    assert_host_cookie(name, attributes, "lax")
    provider.approve(first.headers["location"], ADMIN)


def test_sign_in_creates_a_session(client, provider):
    response = sign_in(client, provider, ADMIN)

    assert response.is_redirect
    assert urlsplit(response.headers["location"]).path == "/"
    name, _ = session_cookie(response)
    assert_host_cookie(name, cookies_set(response)[name], "strict")
    assert client.get("/api/session").json() == {"name": "Alice Admin", "teams": ["team-docs"], "is_admin": True}


def test_teams_are_the_top_level_groups_and_the_role_decides_the_administrator(client, provider):
    sign_in(client, provider, MEMBER)

    assert client.get("/api/session").json() == {"name": "Bob Member", "teams": ["team-b"], "is_admin": False}


def test_every_sign_in_creates_a_new_session(client, provider):
    first = session_cookie(sign_in(client, provider, ADMIN))
    second = session_cookie(sign_in(client, provider, ADMIN))

    assert first[1] != second[1]


def test_the_browser_gets_no_token_of_the_provider(client, provider):
    response = sign_in(client, provider, ADMIN)
    session = client.get("/api/session")

    id_token = provider.issued[-1]
    for answer in (response, session):
        assert id_token not in answer.text
        assert all(id_token not in h for h in answer.headers.get_list("set-cookie"))


def test_the_database_never_holds_the_session_identifier(client, provider, db):
    _, value = session_cookie(sign_in(client, provider, ADMIN))
    client.get("/api/session")

    with db() as session:
        for table in Base.metadata.sorted_tables:
            assert value not in str(session.execute(select(table)).all()), table.name


def _wrong_state(provider, client, back):
    back["state"] = "not-the-state"


def _no_sign_in_cookie(provider, client, back):
    client.cookies.clear()


def _provider_error(provider, client, back):
    back.pop("code")
    back["error"] = "access_denied"


def _code_refused(provider, client, back):
    back["code"] = "not-a-code"


def _other_nonce(provider, client, back):
    provider.tamper = {"nonce": "not-the-nonce"}


def _other_issuer(provider, client, back):
    provider.tamper = {"iss": "http://127.0.0.1:1/realms/other"}


def _other_audience(provider, client, back):
    provider.tamper = {"aud": "another-client"}


def _expired(provider, client, back):
    provider.tamper = {"iat": int(time.time()) - 900, "exp": int(time.time()) - 600}


def _other_key(provider, client, back):
    provider.sign_with_other_key = True


@pytest.mark.parametrize("spoil", [_wrong_state, _no_sign_in_cookie, _provider_error, _code_refused, _other_nonce,
                                   _other_issuer, _other_audience, _expired, _other_key])
def test_a_failed_callback_creates_no_session(client, provider, spoil):
    back = provider.approve(login(client).headers["location"], ADMIN)
    spoil(provider, client, back)

    response = client.get("/auth/callback", params=back, follow_redirects=False)

    assert response.status_code == 401
    assert all(not a[""] for a in cookies_set(response).values())
    assert client.get("/api/session").status_code == 401


def test_a_sign_in_cannot_be_used_twice(client, provider):
    started = login(client)
    [(name, attributes)] = cookies_set(started).items()
    back = provider.approve(started.headers["location"], ADMIN)
    assert client.get("/auth/callback", params=back, follow_redirects=False).is_redirect
    client.cookies.clear()

    again = client.get("/auth/callback", params=back, headers={"Cookie": f"{name}={attributes['']}"},
                       follow_redirects=False)

    assert again.status_code == 401
    assert len(provider.token_requests) == 1
    assert client.get("/api/session").status_code == 401


def test_the_session_is_401_without_a_cookie(client):
    assert client.get("/api/session").status_code == 401


# Session limits


def test_the_session_ends_after_the_idle_time(client, provider, config, clock):
    idle = timedelta(minutes=config.sign_in.session_idle_minutes)
    sign_in(client, provider, ADMIN)

    for _ in range(3):
        clock.now += idle - timedelta(minutes=1)
        assert client.get("/api/session").status_code == 200
    clock.now += idle + timedelta(minutes=1)

    assert client.get("/api/session").status_code == 401


def test_the_session_ends_after_the_maximum_time_despite_activity(client, provider, config, clock):
    step = timedelta(minutes=config.sign_in.session_idle_minutes) - timedelta(minutes=1)
    longest = timedelta(hours=config.sign_in.session_max_hours)
    start = clock.now
    sign_in(client, provider, ADMIN)

    while clock.now + step - start < longest:
        clock.now += step
        assert client.get("/api/session").status_code == 200
    clock.now += step

    assert client.get("/api/session").status_code == 401


# Signing out


def test_sign_out_ends_the_session_and_names_the_logout_of_the_provider(client, provider):
    name, value = session_cookie(sign_in(client, provider, ADMIN))

    response = client.post("/auth/logout", headers=HEADER)

    assert response.status_code == 200
    url = urlsplit(response.json()["logout_url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == provider.discovery()["end_session_endpoint"]
    assert parse_qs(url.query)["id_token_hint"] == [provider.issued[-1]]
    assert cookies_set(response)[name][""] == ""
    client.cookies.clear()
    assert client.get("/api/session", headers={"Cookie": f"{name}={value}"}).status_code == 401


def test_sign_out_needs_the_header(client, provider):
    sign_in(client, provider, ADMIN)

    assert client.post("/auth/logout").status_code == 403
    assert client.get("/api/session").status_code == 200


# The API with sign-in


@pytest.mark.parametrize("path", ["/api/proposals", "/api/teams", "/api/jobs", "/api/overview", "/api/changes",
                                  "/api/models", "/api/tokens"])
def test_the_api_needs_a_session(client, path):
    assert client.get(path).status_code == 401


def test_a_change_without_a_session_is_401(client):
    assert client.post("/api/proposals/ARI-P99999/reject", json={"revision": 1, "reason": "no_documentation_needed"},
                       headers=HEADER).status_code == 401


def test_a_change_needs_the_header(client, provider):
    sign_in(client, provider, ADMIN)
    body = {"revision": 1, "reason": "no_documentation_needed"}

    assert client.post("/api/proposals/ARI-P99999/reject", json=body).status_code == 403
    assert client.post("/api/proposals/ARI-P99999/reject", json=body, headers=HEADER).status_code == 404


def test_the_trigger_api_needs_neither_a_session_nor_the_header(client, db):
    with db.begin() as session:
        token = trigger_tokens.create(session, "payment-config", "ci")

    response = client.post("/api/triggers", json={"repository": "payment-config", "version": SHA},
                           headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 202


# Trigger tokens in the API


def trigger(client: TestClient, token: str) -> int:
    return client.post("/api/triggers", json={"repository": "payment-config", "version": SHA},
                       headers={"Authorization": f"Bearer {token}"}).status_code


def test_the_administrator_creates_lists_and_revokes_tokens(client, provider):
    sign_in(client, provider, ADMIN)

    created = client.post("/api/tokens", json={"source": "payment-config", "name": "ci"}, headers=HEADER)

    assert created.status_code == 201
    token = created.json()["token"]
    assert trigger(client, token) == 202
    listed = client.get("/api/tokens")
    assert token not in listed.text
    [row] = listed.json()
    assert (row["source"], row["name"], row["created_by"], row["revoked_at"]) == ("payment-config", "ci",
                                                                               "Alice Admin", None)
    assert row["last_used_at"] is not None

    revoked = client.post("/api/tokens/revoke", json={"source": "payment-config", "name": "ci"}, headers=HEADER)

    assert revoked.status_code == 200
    assert trigger(client, token) == 401
    assert client.get("/api/tokens").json()[0]["revoked_at"] is not None


def test_token_requests_that_cannot_be_done(client, provider):
    sign_in(client, provider, ADMIN)
    client.post("/api/tokens", json={"source": "payment-config", "name": "ci"}, headers=HEADER)

    assert client.post("/api/tokens", json={"source": "payment-config", "name": "ci"},
                       headers=HEADER).status_code == 409
    assert client.post("/api/tokens", json={"source": "unknown", "name": "ci"}, headers=HEADER).status_code == 404
    assert client.post("/api/tokens/revoke", json={"source": "payment-config", "name": "laptop"},
                       headers=HEADER).status_code == 404


def test_a_member_cannot_manage_tokens(client, provider):
    sign_in(client, provider, MEMBER)

    assert client.get("/api/tokens").status_code == 403
    assert client.post("/api/tokens", json={"source": "payment-config", "name": "ci"},
                       headers=HEADER).status_code == 403
    assert client.post("/api/tokens/revoke", json={"source": "payment-config", "name": "ci"},
                       headers=HEADER).status_code == 403
