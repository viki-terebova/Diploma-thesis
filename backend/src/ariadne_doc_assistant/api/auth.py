"""Sign-in through the backend: /auth/login, /auth/callback, /auth/logout, the session of the screens, and the
check of every API request."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from ariadne_doc_assistant import sign_in
from ariadne_doc_assistant.api.errors import ApiError
from ariadne_doc_assistant.sign_in import SESSION_COOKIE, SIGN_IN_COOKIE, ProviderUnavailable, SignedIn, SignInError

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api")
auth_router = APIRouter(prefix="/auth", include_in_schema=False)

OPEN_PATHS = {("POST", "/api/triggers"), ("GET", "/api/docs"), ("GET", "/api/docs/oauth2-redirect"),
              ("GET", "/api/openapi.json")}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
HEADER = "X-Ariadne"


class SessionOut(BaseModel):
    name: str
    teams: list[str]
    is_admin: bool


class NoSignIn(BaseModel):
    sign_in: bool = False


class LogoutOut(BaseModel):
    logout_url: str | None


def signed_in(request: Request) -> SignedIn | None:
    """The person of the request; None without sign-in."""
    return getattr(request.state, "user", None)


@router.get("/session", response_model=SessionOut | NoSignIn)
def current_session(request: Request) -> SessionOut | NoSignIn:
    user = signed_in(request)
    if user is None:
        return NoSignIn()
    return SessionOut(name=user.name, teams=user.teams, is_admin=user.is_admin)


def _cookie(response: Response, name: str, value: str, same_site: str, max_age: int) -> None:
    response.set_cookie(name, value, max_age=max_age, path="/", secure=True, httponly=True, samesite=same_site)


def _drop(response: Response, name: str, same_site: str) -> None:
    response.delete_cookie(name, path="/", secure=True, httponly=True, samesite=same_site)


def _failed(reason: str) -> JSONResponse:
    log.warning("sign-in failed: %s", reason)
    response = JSONResponse(status_code=401, content={"error": "sign_in_failed", "message": "the sign-in failed"})
    _drop(response, SIGN_IN_COOKIE, "lax")
    return response


@auth_router.get("/login")
def login(request: Request) -> RedirectResponse:
    app = request.app
    try:
        with app.state.session_factory.begin() as session:
            url, cookie = sign_in.start(session, app.state.provider, app.state.clock())
    except ProviderUnavailable as error:
        log.error("%s", error)
        raise ApiError(503, "provider_unavailable", "the identity provider cannot be reached") from None
    response = RedirectResponse(url, status_code=302)
    _cookie(response, SIGN_IN_COOKIE, cookie, "lax", int(sign_in.ATTEMPT_LIFETIME.total_seconds()))
    return response


@auth_router.get("/callback", response_model=None)
def callback(request: Request) -> Response:
    app = request.app
    with app.state.session_factory.begin() as session:
        attempt = sign_in.take_attempt(session, request.cookies.get(SIGN_IN_COOKIE), app.state.clock())
    if attempt is None:
        return _failed("no started sign-in for the cookie")
    try:
        claims, id_token = sign_in.check_answer(app.state.provider, attempt, request.query_params)
    except (SignInError, ProviderUnavailable) as error:
        return _failed(str(error))
    config = app.state.config.sign_in
    with app.state.session_factory.begin() as session:
        identifier = sign_in.create_session(session, config, claims, id_token, app.state.clock())
    response = RedirectResponse("/", status_code=302)
    _cookie(response, SESSION_COOKIE, identifier, "strict", config.session_max_hours * 3600)
    _drop(response, SIGN_IN_COOKIE, "lax")
    return response


@auth_router.post("/logout", response_model=LogoutOut)
def logout(request: Request, response: Response) -> LogoutOut:
    app = request.app
    with app.state.session_factory.begin() as session:
        id_token = sign_in.end(session, request.cookies.get(SESSION_COOKIE))
    _drop(response, SESSION_COOKIE, "strict")
    if id_token is None:
        return LogoutOut(logout_url=None)
    try:
        return LogoutOut(logout_url=app.state.provider.logout_url(id_token))
    except ProviderUnavailable as error:
        log.error("%s", error)
        return LogoutOut(logout_url=None)


def _refuse(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": code, "message": message})


def install(app: FastAPI) -> None:
    """With sign-in, the API needs a session, and a request that changes something needs the header."""
    app.include_router(auth_router)

    def lookup(identifier: str | None) -> SignedIn | None:
        with app.state.session_factory.begin() as session:
            return sign_in.current(session, app.state.config.sign_in, identifier, app.state.clock())

    @app.middleware("http")
    async def _check(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        path, method = request.url.path, request.method
        guarded = (path == "/api" or path.startswith("/api/")) and (method, path) not in OPEN_PATHS
        if guarded:
            user = await run_in_threadpool(lookup, request.cookies.get(SESSION_COOKIE))
            if user is None:
                return _refuse(401, "unauthorized", "sign in first")
            request.state.user = user
        if (guarded or path == "/auth/logout") and method not in SAFE_METHODS and request.headers.get(HEADER) != "1":
            return _refuse(403, "forbidden", f"the header {HEADER}: 1 is missing")
        return await call_next(request)
