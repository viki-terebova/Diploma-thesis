"""Tokens of the trigger API.

A token is random and is shown once, when it is created; only its SHA-256 hash is stored. A source may have
several named tokens, and each is accepted only for its own source.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ariadne_doc_assistant.storage.models import AppUser, SourceRepository, TriggerToken


class TokenError(Exception):
    """A token command that cannot be done; the message names the source or the token."""


@dataclass(frozen=True)
class TokenInfo:
    source: str
    name: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    created_by: str | None = None  # the name of the person; None when created without sign-in


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _active(session: Session, source: str, name: str) -> TriggerToken | None:
    return session.scalar(
        select(TriggerToken)
        .join(SourceRepository, SourceRepository.id == TriggerToken.source_repository_id)
        .where(SourceRepository.name == source, TriggerToken.name == name, TriggerToken.revoked_at.is_(None)))


def create(session: Session, source: str, name: str, created_by: uuid.UUID | None = None) -> str:
    """A new token of the source; the only time it is returned."""
    source_id = session.scalar(select(SourceRepository.id).where(SourceRepository.name == source))
    if source_id is None:
        raise TokenError(f"{source} is not a source repository")
    token = secrets.token_urlsafe(32)
    try:
        with session.begin_nested():
            session.add(TriggerToken(source_repository_id=source_id, name=name, token_hash=_hash(token),
                                     created_by=created_by))
    except IntegrityError:
        raise TokenError(f"{source} has an active token named {name} already; revoke it first") from None
    return token


def list_tokens(session: Session, source: str | None = None) -> list[TokenInfo]:
    query = (select(SourceRepository.name, TriggerToken.name, TriggerToken.created_at, TriggerToken.last_used_at,
                    TriggerToken.revoked_at, AppUser.display_name)
             .join(SourceRepository, SourceRepository.id == TriggerToken.source_repository_id)
             .outerjoin(AppUser, AppUser.id == TriggerToken.created_by)
             .order_by(SourceRepository.name, TriggerToken.name, TriggerToken.created_at))
    if source is not None:
        query = query.where(SourceRepository.name == source)
    return [TokenInfo(*row) for row in session.execute(query)]


def revoke(session: Session, source: str, name: str) -> None:
    row = _active(session, source, name)
    if row is None:
        raise TokenError(f"{source} has no active token named {name}")
    row.revoked_at = func.now()


def accept(session: Session, source: str, token: str | None) -> bool:
    """Whether the token is an active token of the source; an accepted one records its use."""
    if not token:
        return False
    row = session.scalar(
        select(TriggerToken)
        .join(SourceRepository, SourceRepository.id == TriggerToken.source_repository_id)
        .where(SourceRepository.name == source, TriggerToken.token_hash == _hash(token),
               TriggerToken.revoked_at.is_(None)))
    if row is None:
        return False
    row.last_used_at = func.now()
    return True
