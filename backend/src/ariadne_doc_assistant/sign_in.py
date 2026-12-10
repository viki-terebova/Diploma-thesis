"""Sign-in through an OpenID Connect provider: the backend is a confidential client.

The authorization code flow with PKCE (S256), `state`, and `nonce`. The ID token is checked (signature by the keys
of the provider, issuer, audience, expiry, nonce) and never reaches the browser. A session lives in the database
under the SHA-256 hash of its identifier; the browser holds the identifier in a cookie.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.configuration import SignInConfig, secret
from ariadne_doc_assistant.storage.models import AppUser, SignInAttempt, UserSession

SESSION_COOKIE = "__Host-Http-ariadne-session"
SIGN_IN_COOKIE = "__Host-Http-ariadne-signin"
ATTEMPT_LIFETIME = timedelta(minutes=10)
ALGORITHMS = ["RS256", "PS256", "ES256"]
TIMEOUT_SECONDS = 10

Clock = Callable[[], datetime]


class SignInError(Exception):
    """A sign-in that cannot be finished; the message is for the log, never for the browser."""


class ProviderUnavailable(Exception):
    """The identity provider cannot be reached or describes another issuer."""


@dataclass(frozen=True)
class SignedIn:
    """The person of a valid session."""

    user_id: uuid.UUID
    name: str
    teams: list[str]
    is_admin: bool


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def teams_of(groups: Any) -> list[str]:
    """The top-level groups; nested groups ("/team/sub") are not teams."""
    if not isinstance(groups, list):
        return []
    teams = set()
    for group in groups:
        if isinstance(group, str):
            name = group.removeprefix("/")
            if name and "/" not in name:
                teams.add(name)
    return sorted(teams)


def _claim(claims: Mapping[str, Any], path: str) -> Any:
    value: Any = claims
    for part in path.split("."):
        if not isinstance(value, Mapping):
            return None
        value = value.get(part)
    return value


class Provider:
    """The identity provider as its discovery document describes it; read at the first sign-in."""

    def __init__(self, config: SignInConfig, environ: Mapping[str, str]) -> None:
        self.config = config
        self._client_secret = secret(config.client_secret_env, environ)
        self._metadata: dict[str, Any] | None = None
        self._keys: jwt.PyJWKClient | None = None
        self._lock = threading.Lock()

    def metadata(self) -> dict[str, Any]:
        with self._lock:
            if self._metadata is None:
                url = self.config.issuer.rstrip("/") + "/.well-known/openid-configuration"
                try:
                    response = httpx.get(url, timeout=TIMEOUT_SECONDS)
                    response.raise_for_status()
                    metadata = response.json()
                except (httpx.HTTPError, ValueError) as error:
                    raise ProviderUnavailable(f"the discovery document of {self.config.issuer} cannot be read") from error
                if not isinstance(metadata, dict) or metadata.get("issuer") != self.config.issuer:
                    raise ProviderUnavailable(f"the discovery document does not describe {self.config.issuer}")
                self._keys = jwt.PyJWKClient(metadata["jwks_uri"], timeout=TIMEOUT_SECONDS)
                self._metadata = metadata
            return self._metadata

    def authorization_url(self, state: str, nonce: str, verifier: str) -> str:
        query = urlencode({
            "response_type": "code",
            "client_id": self.config.client_id,
            "redirect_uri": self.config.redirect_uri,
            "scope": "openid profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": _challenge(verifier),
            "code_challenge_method": "S256",
        })
        return f"{self.metadata()['authorization_endpoint']}?{query}"

    def id_token(self, code: str, verifier: str) -> str:
        try:
            response = httpx.post(self.metadata()["token_endpoint"], timeout=TIMEOUT_SECONDS, data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.config.redirect_uri,
                "code_verifier": verifier,
                "client_id": self.config.client_id,
                "client_secret": self._client_secret,
            })
        except httpx.HTTPError as error:
            raise SignInError("the token endpoint cannot be reached") from error
        if response.status_code != 200:
            raise SignInError(f"the token endpoint refused the code ({response.status_code})")
        try:
            token = response.json()["id_token"]
        except (ValueError, KeyError, TypeError) as error:
            raise SignInError("the token endpoint returned no ID token") from error
        if not isinstance(token, str):
            raise SignInError("the token endpoint returned no ID token")
        return token

    def claims(self, id_token: str, nonce: str) -> dict[str, Any]:
        self.metadata()
        assert self._keys is not None
        try:
            key = self._keys.get_signing_key_from_jwt(id_token)
            claims = jwt.decode(id_token, key, algorithms=ALGORITHMS, audience=self.config.client_id,
                                issuer=self.config.issuer, options={"require": ["iss", "aud", "exp", "iat", "sub"]})
        except jwt.PyJWTError as error:
            raise SignInError(f"the ID token is not valid: {error}") from error
        if not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
            raise SignInError("the ID token has another nonce")
        if "azp" in claims and claims["azp"] != self.config.client_id:
            raise SignInError("the ID token was issued to another client")
        return claims

    def logout_url(self, id_token: str) -> str | None:
        endpoint = self.metadata().get("end_session_endpoint")
        if not endpoint:
            return None
        parts = urlsplit(self.config.redirect_uri)
        query = urlencode({"id_token_hint": id_token, "client_id": self.config.client_id,
                           "post_logout_redirect_uri": f"{parts.scheme}://{parts.netloc}/"})
        return f"{endpoint}?{query}"


def start(session: Session, provider: Provider, now: datetime) -> tuple[str, str]:
    """A new sign-in: the address at the provider and the value of the sign-in cookie."""
    session.execute(delete(SignInAttempt).where(SignInAttempt.created_at < now - ATTEMPT_LIFETIME))
    cookie, state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    url = provider.authorization_url(state, nonce, verifier)
    session.add(SignInAttempt(attempt_hash=_hash(cookie), state=state, nonce=nonce, code_verifier=verifier,
                              created_at=now))
    return url, cookie


@dataclass(frozen=True)
class Attempt:
    state: str
    nonce: str
    code_verifier: str


def take_attempt(session: Session, cookie: str | None, now: datetime) -> Attempt | None:
    """The started sign-in of the cookie; it is removed, so it cannot be used again."""
    if not cookie:
        return None
    row = session.scalar(select(SignInAttempt).where(SignInAttempt.attempt_hash == _hash(cookie)))
    if row is None:
        return None
    session.delete(row)
    if row.created_at < now - ATTEMPT_LIFETIME:
        return None
    return Attempt(state=row.state, nonce=row.nonce, code_verifier=row.code_verifier)


def check_answer(provider: Provider, attempt: Attempt, query: Mapping[str, str]) -> tuple[dict[str, Any], str]:
    """The checked claims and the ID token from the answer of the provider."""
    if "error" in query:
        raise SignInError(f"the provider reported {query['error']}")
    if not secrets.compare_digest(query.get("state", ""), attempt.state):
        raise SignInError("another state")
    code = query.get("code")
    if not code:
        raise SignInError("no code")
    id_token = provider.id_token(code, attempt.code_verifier)
    return provider.claims(id_token, attempt.nonce), id_token


def create_session(session: Session, config: SignInConfig, claims: Mapping[str, Any], id_token: str,
                   now: datetime) -> str:
    """Record the person and a new session; returns the session identifier for the cookie."""
    name = next((str(claims[c]) for c in ("name", "preferred_username", "sub") if claims.get(c)), "")
    user = session.scalar(select(AppUser).where(AppUser.issuer == claims["iss"], AppUser.subject == claims["sub"]))
    if user is None:
        user = AppUser(issuer=claims["iss"], subject=claims["sub"], display_name=name, last_sign_in_at=now)
        session.add(user)
        session.flush()
    else:
        user.display_name, user.last_sign_in_at = name, now
    roles = _claim(claims, config.roles_claim)
    identifier = secrets.token_urlsafe(32)
    session.add(UserSession(user_id=user.id, session_hash=_hash(identifier), teams=teams_of(claims.get(config.groups_claim)),
                            is_admin=isinstance(roles, list) and config.admin_role in roles, id_token=id_token,
                            created_at=now, last_seen_at=now))
    return identifier


def current(session: Session, config: SignInConfig, identifier: str | None, now: datetime) -> SignedIn | None:
    """The person of a valid session, which is renewed; an expired session is removed."""
    if not identifier:
        return None
    row = session.scalar(select(UserSession).where(UserSession.session_hash == _hash(identifier)))
    if row is None:
        return None
    if (now - row.last_seen_at > timedelta(minutes=config.session_idle_minutes)
            or now - row.created_at > timedelta(hours=config.session_max_hours)):
        session.delete(row)
        return None
    row.last_seen_at = now
    name = session.scalar(select(AppUser.display_name).where(AppUser.id == row.user_id)) or ""
    return SignedIn(user_id=row.user_id, name=name, teams=list(row.teams), is_admin=row.is_admin)


def end(session: Session, identifier: str | None) -> str | None:
    """Remove the session; returns its ID token for the logout at the provider."""
    if not identifier:
        return None
    row = session.scalar(select(UserSession).where(UserSession.session_hash == _hash(identifier)))
    if row is None:
        return None
    session.delete(row)
    return row.id_token
