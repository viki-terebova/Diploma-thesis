"""A small OpenID Connect provider for tests, shaped like a Keycloak realm; it signs ID tokens with a test key."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

CLIENT_ID = "ariadne"
CLIENT_SECRET = "test-client-secret"
KEY_ID = "test-key"


def _key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeIdentityProvider:
    """`users` are signed in by `approve`; `tamper` changes the claims or the key of the next ID tokens."""

    def __init__(self) -> None:
        self._key = _key()
        self._other_key = _key()
        self.tamper: dict[str, Any] = {}
        self.sign_with_other_key = False
        self.token_requests: list[dict[str, str]] = []
        self.issued: list[str] = []
        self._codes: dict[str, dict[str, Any]] = {}
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                path = urlsplit(self.path).path
                if path == "/realms/ariadne/.well-known/openid-configuration":
                    self._json(200, provider.discovery())
                elif path == "/realms/ariadne/protocol/openid-connect/certs":
                    jwk = RSAAlgorithm.to_jwk(provider._key.public_key(), as_dict=True)
                    self._json(200, {"keys": [{**jwk, "kid": KEY_ID, "use": "sig", "alg": "RS256"}]})
                else:
                    self._json(404, {"error": "not_found"})

            def do_POST(self) -> None:  # noqa: N802
                if urlsplit(self.path).path != "/realms/ariadne/protocol/openid-connect/token":
                    self._json(404, {"error": "not_found"})
                    return
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                form = {k: v[0] for k, v in parse_qs(body).items()}
                status, reply = provider._token(form, self.headers.get("Authorization"))
                self._json(status, reply)

            def _json(self, status: int, body: Any) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args) -> None:
                pass

        self._httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.issuer = f"http://127.0.0.1:{self._httpd.server_port}/realms/ariadne"
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    def discovery(self) -> dict[str, Any]:
        base = f"{self.issuer}/protocol/openid-connect"
        return {
            "issuer": self.issuer,
            "authorization_endpoint": f"{base}/auth",
            "token_endpoint": f"{base}/token",
            "jwks_uri": f"{base}/certs",
            "end_session_endpoint": f"{base}/logout",
            "response_types_supported": ["code"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "code_challenge_methods_supported": ["S256"],
        }

    def approve(self, authorization_url: str, user: dict[str, Any]) -> dict[str, str]:
        """The user signs in at the authorization endpoint; returns the query of the redirect back."""
        parts = urlsplit(authorization_url)
        assert f"{parts.scheme}://{parts.netloc}{parts.path}" == self.discovery()["authorization_endpoint"]
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        assert query["response_type"] == "code"
        assert query["client_id"] == CLIENT_ID
        assert "openid" in query["scope"].split()
        assert query["code_challenge_method"] == "S256"
        code = secrets.token_urlsafe(16)
        self._codes[code] = {"user": user, "nonce": query.get("nonce"), "challenge": query["code_challenge"],
                             "redirect_uri": query["redirect_uri"]}
        return {"code": code, "state": query["state"]}

    def _token(self, form: dict[str, str], authorization: str | None) -> tuple[int, dict[str, Any]]:
        self.token_requests.append(form)
        client_id, client_secret = form.get("client_id"), form.get("client_secret")
        if authorization and authorization.startswith("Basic "):
            client_id, _, client_secret = base64.b64decode(authorization[6:]).decode().partition(":")
        if client_id != CLIENT_ID or client_secret != CLIENT_SECRET:
            return 401, {"error": "invalid_client"}
        grant = self._codes.pop(form.get("code", ""), None)
        if form.get("grant_type") != "authorization_code" or grant is None:
            return 400, {"error": "invalid_grant"}
        verifier = form.get("code_verifier", "")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        if challenge != grant["challenge"] or form.get("redirect_uri") != grant["redirect_uri"]:
            return 400, {"error": "invalid_grant"}
        now = int(time.time())
        claims = {"iss": self.issuer, "aud": CLIENT_ID, "iat": now, "exp": now + 300, "nonce": grant["nonce"],
                  **grant["user"], **self.tamper}
        key = self._other_key if self.sign_with_other_key else self._key
        id_token = jwt.encode(claims, key, algorithm="RS256", headers={"kid": KEY_ID})
        self.issued.append(id_token)
        return 200, {"access_token": secrets.token_urlsafe(16), "token_type": "Bearer", "expires_in": 300,
                     "id_token": id_token}

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
