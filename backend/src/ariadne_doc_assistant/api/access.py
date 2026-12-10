"""What a person may see and do on the proposals of a team, the rights other groups get from a team, and the
automatic acceptance of a team."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ariadne_doc_assistant.api.auth import signed_in
from ariadne_doc_assistant.api.errors import ApiError, invalid_request
from ariadne_doc_assistant.storage.enums import AccessRight
from ariadne_doc_assistant.storage.models import (
    AccessChange,
    AccessGrant,
    AppUser,
    Proposal,
    TeamSetting,
    TeamSettingChange,
)

router = APIRouter(prefix="/api")


@dataclass(frozen=True)
class Access:
    """The teams whose proposals a person sees and reviews; None means all of them."""

    default_team: str
    seen: frozenset[str] | None = None
    reviewed: frozenset[str] | None = None

    def sees(self, owner_team: str | None) -> bool:
        return self.seen is None or (owner_team or self.default_team) in self.seen

    def reviews(self, owner_team: str | None) -> bool:
        return self.reviewed is None or (owner_team or self.default_team) in self.reviewed

    def condition(self) -> ColumnElement[bool] | None:
        """The condition on the visible proposals; None when all are visible."""
        if self.seen is None:
            return None
        return func.coalesce(Proposal.owner_team, self.default_team).in_(self.seen)


def access_of(request: Request, session: Session) -> Access:
    default_team = request.app.state.config.default_team
    user = signed_in(request)
    if user is None or user.is_admin:
        return Access(default_team)
    grants = session.execute(
        select(AccessGrant.owner_team, AccessGrant.access).where(AccessGrant.group_name.in_(user.teams))).all()
    own = frozenset(user.teams)
    return Access(default_team, own | {team for team, _ in grants},
                  own | {team for team, right in grants if right == AccessRight.REVIEW})


class GrantIn(BaseModel):
    right: AccessRight


class GrantOut(BaseModel):
    group: str
    right: str
    granted_by: str | None
    granted_at: datetime


class AccessChangeOut(BaseModel):
    group: str
    old_right: str | None
    new_right: str | None
    changed_by: str | None
    changed_at: datetime


def _manager(request: Request, team: str) -> uuid.UUID | None:
    """The person who changes the rights and the settings of the team; a member of the team or an administrator."""
    user = signed_in(request)
    if user is None:
        return None
    if not user.is_admin and team not in user.teams:
        raise ApiError(403, "forbidden",
                       "only a member of the team or an administrator manages its rights and settings")
    return user.user_id


def _grants(session: Session, team: str, group: str | None = None) -> list[dict]:
    query = (select(AccessGrant, AppUser.display_name).outerjoin(AppUser, AppUser.id == AccessGrant.granted_by)
             .where(AccessGrant.owner_team == team).order_by(AccessGrant.group_name))
    if group is not None:
        query = query.where(AccessGrant.group_name == group)
    return [dict(group=g.group_name, right=g.access, granted_by=name, granted_at=g.granted_at)
            for g, name in session.execute(query)]


def _grant(session: Session, team: str, group: str) -> AccessGrant | None:
    return session.scalars(select(AccessGrant).where(
        AccessGrant.owner_team == team, AccessGrant.group_name == group).with_for_update()).one_or_none()


@router.get("/teams/{team}/access", response_model=list[GrantOut])
def list_grants(request: Request, team: str) -> list[dict]:
    _manager(request, team)
    with request.app.state.session_factory() as session:
        return _grants(session, team)


@router.put("/teams/{team}/access/{group}", response_model=GrantOut)
def set_grant(request: Request, team: str, group: str, body: GrantIn) -> dict:
    by = _manager(request, team)
    if group == team:
        raise invalid_request("a team always has every right on its own documents")
    with request.app.state.session_factory.begin() as session:
        grant = _grant(session, team, group)
        old = grant.access if grant else None
        if old != body.right:
            if grant is None:
                session.add(AccessGrant(owner_team=team, group_name=group, access=body.right, granted_by=by))
            else:
                grant.access, grant.granted_by, grant.granted_at = body.right, by, func.now()
            session.add(AccessChange(owner_team=team, group_name=group, old_access=old, new_access=body.right,
                                     changed_by=by))
            session.flush()
        [found] = _grants(session, team, group)
        return found


@router.delete("/teams/{team}/access/{group}", status_code=204)
def remove_grant(request: Request, team: str, group: str) -> Response:
    by = _manager(request, team)
    with request.app.state.session_factory.begin() as session:
        grant = _grant(session, team, group)
        if grant is None:
            raise ApiError(404, "not_found", f"the team {team} grants no right to {group}")
        session.add(AccessChange(owner_team=team, group_name=group, old_access=grant.access, new_access=None,
                                 changed_by=by))
        session.delete(grant)
    return Response(status_code=204)


@router.get("/teams/{team}/access/history", response_model=list[AccessChangeOut])
def grant_history(request: Request, team: str) -> list[dict]:
    _manager(request, team)
    with request.app.state.session_factory() as session:
        rows = session.execute(
            select(AccessChange, AppUser.display_name).outerjoin(AppUser, AppUser.id == AccessChange.changed_by)
            .where(AccessChange.owner_team == team).order_by(AccessChange.changed_at.desc(), AccessChange.id.desc()))
        return [dict(group=c.group_name, old_right=c.old_access, new_right=c.new_access, changed_by=name,
                     changed_at=c.changed_at) for c, name in rows]


class AutoAcceptIn(BaseModel):
    enabled: bool


class AutoAcceptOut(BaseModel):
    enabled: bool
    changed_by: str | None
    changed_at: datetime | None


class AutoAcceptChangeOut(BaseModel):
    old_enabled: bool
    new_enabled: bool
    changed_by: str | None
    changed_at: datetime


def _auto_accept(session: Session, team: str) -> dict:
    row = session.execute(
        select(TeamSetting, AppUser.display_name).outerjoin(AppUser, AppUser.id == TeamSetting.changed_by)
        .where(TeamSetting.owner_team == team)).first()
    if row is None:
        return dict(enabled=False, changed_by=None, changed_at=None)
    setting, name = row
    return dict(enabled=setting.auto_accept, changed_by=name, changed_at=setting.changed_at)


@router.get("/teams/{team}/auto-accept", response_model=AutoAcceptOut)
def get_auto_accept(request: Request, team: str) -> dict:
    _manager(request, team)
    with request.app.state.session_factory() as session:
        return _auto_accept(session, team)


@router.put("/teams/{team}/auto-accept", response_model=AutoAcceptOut)
def set_auto_accept(request: Request, team: str, body: AutoAcceptIn) -> dict:
    by = _manager(request, team)
    with request.app.state.session_factory.begin() as session:
        if body.enabled:
            session.execute(insert(TeamSetting).values(id=uuid.uuid4(), owner_team=team, auto_accept=False)
                            .on_conflict_do_nothing(index_elements=[TeamSetting.owner_team]))
        setting = session.scalars(
            select(TeamSetting).where(TeamSetting.owner_team == team).with_for_update()).one_or_none()
        if setting is not None and setting.auto_accept != body.enabled:
            session.add(TeamSettingChange(owner_team=team, old_auto_accept=setting.auto_accept,
                                          new_auto_accept=body.enabled, changed_by=by))
            setting.auto_accept, setting.changed_by, setting.changed_at = body.enabled, by, func.now()
            session.flush()
        return _auto_accept(session, team)


@router.get("/teams/{team}/auto-accept/history", response_model=list[AutoAcceptChangeOut])
def auto_accept_history(request: Request, team: str) -> list[dict]:
    _manager(request, team)
    with request.app.state.session_factory() as session:
        rows = session.execute(
            select(TeamSettingChange, AppUser.display_name)
            .outerjoin(AppUser, AppUser.id == TeamSettingChange.changed_by)
            .where(TeamSettingChange.owner_team == team)
            .order_by(TeamSettingChange.changed_at.desc(), TeamSettingChange.id.desc()))
        return [dict(old_enabled=c.old_auto_accept, new_enabled=c.new_auto_accept, changed_by=name,
                     changed_at=c.changed_at) for c, name in rows]
