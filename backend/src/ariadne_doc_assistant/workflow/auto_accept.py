"""Automatic acceptance of a clean proposal at step 8.

A team that turned automatic acceptance on lets Ariadne accept a proposal ready for review when nothing in it
asks for a person: no warning of the checks, no marked part, no hint other than an added one, no section left out
(a secret, or no longer in the document), and no new section of a gap. A replayed proposal is never accepted. A new version generated later is not accepted here.
"""

from __future__ import annotations

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.configuration import AriadneConfig
from ariadne_doc_assistant.storage.enums import HintOutcome, ProposalState
from ariadne_doc_assistant.storage.models import (
    CheckWarning,
    Hint,
    Marking,
    Proposal,
    ProposalVersion,
    SectionEdit,
    TeamSetting,
    TeamSettingChange,
)
from ariadne_doc_assistant.workflow.review import approve


def accept_if_clean(session: Session, config: AriadneConfig, proposal: Proposal, version: ProposalVersion) -> bool:
    """Accept the proposal automatically when its team allows it and the version is clean; True if accepted."""
    if proposal.state != ProposalState.READY_FOR_REVIEW.value or proposal.replay:
        return False
    change = _turned_on(session, proposal.owner_team)
    if change is None or not _clean(session, version):
        return False
    approve(session, config, proposal, setting_change_id=change.id)
    return True


def _turned_on(session: Session, team: str | None) -> TeamSettingChange | None:
    """The change that turned the setting of the team on last, while it is on."""
    if team is None:
        return None
    enabled = session.scalar(select(TeamSetting.auto_accept).where(TeamSetting.owner_team == team))
    if not enabled:
        return None
    return session.scalars(
        select(TeamSettingChange).where(TeamSettingChange.owner_team == team, TeamSettingChange.new_auto_accept)
        .order_by(TeamSettingChange.changed_at.desc(), TeamSettingChange.id.desc()).limit(1)
    ).first()


def _clean(session: Session, version: ProposalVersion) -> bool:
    edits = select(SectionEdit.id).where(SectionEdit.version_id == version.id)
    flagged = session.scalar(select(
        exists().where(CheckWarning.section_edit_id.in_(edits))
        | exists().where(Marking.section_edit_id.in_(edits))
        | exists().where(SectionEdit.version_id == version.id,
                         SectionEdit.old_text.is_(None) | SectionEdit.excluded_reason.is_not(None))
        | exists().where(Hint.version_id == version.id, Hint.outcome != HintOutcome.ADDED.value)
    ))
    return not flagged
