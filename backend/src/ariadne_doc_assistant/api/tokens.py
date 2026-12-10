"""The trigger tokens for the screens: list, create, revoke.

With sign-in only the administrator may use them. A new token is returned once; the list never shows a token.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from ariadne_doc_assistant import trigger_tokens
from ariadne_doc_assistant.api.auth import signed_in
from ariadne_doc_assistant.api.errors import ApiError

router = APIRouter(prefix="/api")


class TokenName(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1)
    name: str = Field(min_length=1, max_length=100)


class TokenOut(BaseModel):
    source: str
    name: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    created_by: str | None


class NewToken(BaseModel):
    source: str
    name: str
    token: str


def _administrator_only(request: Request) -> None:
    if request.app.state.config.sign_in is None:
        return
    user = signed_in(request)
    if user is None or not user.is_admin:
        raise ApiError(403, "forbidden", "only an administrator manages the trigger tokens")


@router.get("/tokens", response_model=list[TokenOut])
def list_tokens(request: Request) -> list[TokenOut]:
    _administrator_only(request)
    with request.app.state.session_factory() as session:
        return [TokenOut(source=t.source, name=t.name, created_at=t.created_at, last_used_at=t.last_used_at,
                         revoked_at=t.revoked_at, created_by=t.created_by)
                for t in trigger_tokens.list_tokens(session)]


@router.post("/tokens", status_code=201, response_model=NewToken)
def create_token(body: TokenName, request: Request) -> NewToken:
    _administrator_only(request)
    if request.app.state.config.source(body.source) is None:
        raise ApiError(404, "unknown_repository", f"{body.source} is not a configured source repository")
    user = signed_in(request)
    try:
        with request.app.state.session_factory.begin() as session:
            token = trigger_tokens.create(session, body.source, body.name, user.user_id if user else None)
    except trigger_tokens.TokenError as error:
        raise ApiError(409, "token_exists", str(error)) from None
    return NewToken(source=body.source, name=body.name, token=token)


@router.post("/tokens/revoke", response_model=TokenName)
def revoke_token(body: TokenName, request: Request) -> TokenName:
    _administrator_only(request)
    try:
        with request.app.state.session_factory.begin() as session:
            trigger_tokens.revoke(session, body.source, body.name)
    except trigger_tokens.TokenError as error:
        raise ApiError(404, "unknown_token", str(error)) from None
    return body
