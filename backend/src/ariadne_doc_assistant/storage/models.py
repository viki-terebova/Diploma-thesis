"""Tables of the core.

Raw configuration values are never stored here; only masked values.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Sequence,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from ariadne_doc_assistant.storage.base import Base, one_of
from ariadne_doc_assistant.storage.enums import (
    WARNING_CHECKS,
    AccessRight,
    ChangeOutcome,
    DecisionAction,
    DocumentOutcome,
    FoundBy,
    HintOutcome,
    JobState,
    JobType,
    KeyChangeType,
    LinkSource,
    MarkingKind,
    ModelRequestPurpose,
    ProposalState,
    ReasonKind,
    QualityProblem,
    RejectReason,
    TriggerResult,
    VersionReason,
)


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid7)


# Readable codes of the items a person refers to: a prefix and the next number of the type,
# padded with zeros to a fixed width by the function next_padded_code of the migration.
CODES = {"trigger": "ARI-T", "change_event": "ARI-C", "proposal": "ARI-P", "job": "ARI-J"}
for _table in CODES:
    Sequence(f"{_table}_code_seq", metadata=Base.metadata)


def _code(table: str) -> Mapped[str]:
    default = text(f"next_padded_code('{CODES[table]}', '{table}_code_seq')")
    return mapped_column(Text, unique=True, nullable=False, server_default=default)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _fk(target: str, ondelete: str = "CASCADE", nullable: bool = False) -> Mapped[Any]:
    return mapped_column(Uuid, ForeignKey(target, ondelete=ondelete), nullable=nullable, index=True)


def _subset_of(column: str, values: type[StrEnum], *, may_be_empty: bool = False) -> CheckConstraint:
    allowed = ", ".join(f"'{v.value}'" for v in values)
    subset = f"{column} <@ ARRAY[{allowed}]::text[]"
    return CheckConstraint(subset if may_be_empty else f"cardinality({column}) > 0 AND {subset}", name=column)


# --- 8.2 Sources, targets, and the search index ---------------------------------


class SourceRepository(Base):
    """One source repository of the configuration file; holds its tracked branch and last processed version."""

    __tablename__ = "source_repository"

    id: Mapped[uuid.UUID] = _id()
    name: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    tracked_branch: Mapped[str] = mapped_column(Text, nullable=False)
    last_processed_version: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class TriggerToken(Base):
    """A named token of the trigger API for one source; only the hash of the token is stored."""

    __tablename__ = "trigger_token"
    __table_args__ = (
        Index("ix_trigger_token_active_name", "source_repository_id", "name", unique=True,
              postgresql_where=text("revoked_at IS NULL")),
    )

    id: Mapped[uuid.UUID] = _id()
    source_repository_id: Mapped[uuid.UUID] = _fk("source_repository.id")
    name: Mapped[str] = mapped_column(Text, nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    created_at: Mapped[datetime] = _created_at()
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = _fk("app_user.id", ondelete="SET NULL", nullable=True)


# --- Sign-in ------------------------------------------------------


class AppUser(Base):
    """A person who signed in; the identity is the issuer and the subject of the identity provider."""

    __tablename__ = "app_user"
    __table_args__ = (UniqueConstraint("issuer", "subject"),)

    id: Mapped[uuid.UUID] = _id()
    issuer: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = _created_at()
    last_sign_in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class UserSession(Base):
    """A session of the screens; only the SHA-256 hash of the session identifier is stored."""

    __tablename__ = "user_session"

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = _fk("app_user.id")
    session_hash: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    teams: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False)
    id_token: Mapped[str] = mapped_column(Text, nullable=False)  # the hint of the logout at the provider
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SignInAttempt(Base):
    """A started sign-in, found by the hash of the sign-in cookie; it is used once."""

    __tablename__ = "sign_in_attempt"

    id: Mapped[uuid.UUID] = _id()
    attempt_hash: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    nonce: Mapped[str] = mapped_column(Text, nullable=False)
    code_verifier: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AccessGrant(Base):
    """A right of another top-level group on all documents of the owner team."""

    __tablename__ = "access_grant"
    __table_args__ = (
        UniqueConstraint("owner_team", "group_name"),
        one_of("access", AccessRight),
        CheckConstraint("owner_team <> group_name", name="not_own_team"),
    )

    id: Mapped[uuid.UUID] = _id()
    owner_team: Mapped[str] = mapped_column(Text, nullable=False)
    group_name: Mapped[str] = mapped_column(Text, nullable=False)
    access: Mapped[str] = mapped_column(Text, nullable=False)
    granted_by: Mapped[uuid.UUID | None] = _fk("app_user.id", ondelete="SET NULL", nullable=True)
    granted_at: Mapped[datetime] = _created_at()


class AccessChange(Base):
    """One grant, change, or removal of a right; no old right means a new grant, no new right a removal."""

    __tablename__ = "access_change"
    __table_args__ = (
        one_of("old_access", AccessRight, nullable=True),
        one_of("new_access", AccessRight, nullable=True),
    )

    id: Mapped[uuid.UUID] = _id()
    owner_team: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    group_name: Mapped[str] = mapped_column(Text, nullable=False)
    old_access: Mapped[str | None] = mapped_column(Text)
    new_access: Mapped[str | None] = mapped_column(Text)
    changed_by: Mapped[uuid.UUID | None] = _fk("app_user.id", ondelete="SET NULL", nullable=True)
    changed_at: Mapped[datetime] = _created_at()


class TeamSetting(Base):
    """The settings of an owner team; a team without a row has every setting off."""

    __tablename__ = "team_setting"

    id: Mapped[uuid.UUID] = _id()
    owner_team: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    auto_accept: Mapped[bool] = mapped_column(Boolean, nullable=False)
    changed_by: Mapped[uuid.UUID | None] = _fk("app_user.id", ondelete="SET NULL", nullable=True)
    changed_at: Mapped[datetime] = _created_at()


class TeamSettingChange(Base):
    """One change of the automatic acceptance of a team; an automatic decision names the one that allowed it."""

    __tablename__ = "team_setting_change"

    id: Mapped[uuid.UUID] = _id()
    owner_team: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    old_auto_accept: Mapped[bool] = mapped_column(Boolean, nullable=False)
    new_auto_accept: Mapped[bool] = mapped_column(Boolean, nullable=False)
    changed_by: Mapped[uuid.UUID | None] = _fk("app_user.id", ondelete="SET NULL", nullable=True)
    changed_at: Mapped[datetime] = _created_at()


class DocumentationTarget(Base):
    """One documentation target; `index_version` is the commit of the search index."""

    __tablename__ = "documentation_target"

    id: Mapped[uuid.UUID] = _id()
    name: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    branch: Mapped[str] = mapped_column(Text, nullable=False)
    index_version: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class SectionIndex(Base):
    """One section of an indexed document, for full-text search."""

    __tablename__ = "section_index"
    __table_args__ = (
        UniqueConstraint("target_id", "path", "section_id"),
        Index("ix_section_index_search_vector", "search_vector", postgresql_using="gin"),
    )

    id: Mapped[uuid.UUID] = _id()
    target_id: Mapped[uuid.UUID] = _fk("documentation_target.id")
    path: Mapped[str] = mapped_column(Text, nullable=False)
    section_id: Mapped[str] = mapped_column(Text, nullable=False)
    heading: Mapped[str | None] = mapped_column(Text)
    level: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    file_version: Mapped[str] = mapped_column(Text, nullable=False)
    # The `simple` configuration: no stemming, because the terms are key names and values.
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('simple'::regconfig, coalesce(heading, '') || ' ' || text)", persisted=True),
    )


# --- 8.3 Changes ---------------------------------------------------------------


class ChangeEvent(Base):
    """A processed change L -> X, created by the worker together with the new L."""

    __tablename__ = "change_event"
    __table_args__ = (one_of("outcome", ChangeOutcome, nullable=True), one_of("reason_kind", ReasonKind, nullable=True))

    __mapper_args__ = {"eager_defaults": True}

    id: Mapped[uuid.UUID] = _id()
    code: Mapped[str] = _code("change_event")
    source_repository_id: Mapped[uuid.UUID] = _fk("source_repository.id")
    version_before: Mapped[str] = mapped_column(Text, nullable=False)
    version_after: Mapped[str] = mapped_column(Text, nullable=False)
    changed_files: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    description_masked: Mapped[str | None] = mapped_column(Text)
    # Notes about watched files: could not be read, read leniently, compared with an earlier version.
    # Each note names the file and the place of a problem, never the text of the file.
    file_notes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    # Null while step 4 has not finished.
    outcome: Mapped[str | None] = mapped_column(Text)
    outcome_reason: Mapped[str | None] = mapped_column(Text)
    reason_kind: Mapped[str | None] = mapped_column(Text)  # set with an unprocessed outcome
    # Why the wordings of the model could not be used; the search terms were used alone.
    expansion_error: Mapped[str | None] = mapped_column(Text)
    # All wordings of the model, searched again in a document named by a reviewer.
    wordings: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    diverged: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    replay: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = _created_at()


class Trigger(Base):
    """Every call of the trigger API."""

    __tablename__ = "trigger"
    __table_args__ = (
        one_of("result", TriggerResult),
        # Only a processed trigger has a change event.
        CheckConstraint("(result = 'processed') = (change_event_id IS NOT NULL)", name="event_only_if_processed"),
    )

    __mapper_args__ = {"eager_defaults": True}

    id: Mapped[uuid.UUID] = _id()
    code: Mapped[str] = _code("trigger")
    source_repository_id: Mapped[uuid.UUID] = _fk("source_repository.id")
    version: Mapped[str] = mapped_column(Text, nullable=False)
    documentation_versions: Mapped[dict[str, str] | None] = mapped_column(JSONB)  # replay only
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    result: Mapped[str] = mapped_column(Text, nullable=False, server_default=TriggerResult.WAITING.value)
    reason: Mapped[str | None] = mapped_column(Text)
    change_event_id: Mapped[uuid.UUID | None] = _fk("change_event.id", ondelete="RESTRICT", nullable=True)


class KeyChange(Base):
    """One changed key of a change event, after masking."""

    __tablename__ = "key_change"
    __table_args__ = (
        one_of("type", KeyChangeType),
        CheckConstraint("jsonb_typeof(key_path) = 'array'", name="key_path_is_list"),
    )

    id: Mapped[uuid.UUID] = _id()
    change_event_id: Mapped[uuid.UUID] = _fk("change_event.id")
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    file: Mapped[str] = mapped_column(Text, nullable=False)
    key_path: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    old_value_masked: Mapped[str | None] = mapped_column(Text)
    new_value_masked: Mapped[str | None] = mapped_column(Text)
    comment_masked: Mapped[str | None] = mapped_column(Text)
    masked: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class FileChange(Base):
    """One changed watched file of a change event: its diff, blocks, and snippets, after masking."""

    __tablename__ = "file_change"
    __table_args__ = (
        CheckConstraint("jsonb_typeof(blocks_masked) = 'array'", name="blocks_is_list"),
        CheckConstraint("jsonb_typeof(snippets_masked) = 'array'", name="snippets_is_list"),
        CheckConstraint("jsonb_typeof(names_masked) = 'array'", name="names_is_list"),
    )

    id: Mapped[uuid.UUID] = _id()
    change_event_id: Mapped[uuid.UUID] = _fk("change_event.id")
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    file: Mapped[str] = mapped_column(Text, nullable=False)
    diff_masked: Mapped[str] = mapped_column(Text, nullable=False)
    blocks_masked: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    snippets_masked: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    names_masked: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list,
                                                    server_default=text("'[]'::jsonb"))


class Candidate(Base):
    """A candidate section of step 4 and the decision of the model about it."""

    __tablename__ = "candidate"
    __table_args__ = (
        UniqueConstraint("change_event_id", "target", "document_path", "section_id"),
        _subset_of("found_by", FoundBy),
    )

    id: Mapped[uuid.UUID] = _id()
    change_event_id: Mapped[uuid.UUID] = _fk("change_event.id")
    target: Mapped[str] = mapped_column(Text, nullable=False)
    document_path: Mapped[str] = mapped_column(Text, nullable=False)
    section_id: Mapped[str] = mapped_column(Text, nullable=False)
    rank: Mapped[float | None] = mapped_column(Float)  # null for a section found only by a link
    found_by: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    # The wordings of the model that found the section.
    wordings: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    selected: Mapped[bool | None] = mapped_column(Boolean)  # null until the model decided
    reason: Mapped[str | None] = mapped_column(Text)


class DocumentResult(Base):
    """The result of one affected document of a change event."""

    __tablename__ = "document_result"
    __table_args__ = (
        UniqueConstraint("change_event_id", "target", "document_path"),
        one_of("outcome", DocumentOutcome, nullable=True),
        one_of("reason_kind", ReasonKind, nullable=True),
    )

    id: Mapped[uuid.UUID] = _id()
    change_event_id: Mapped[uuid.UUID] = _fk("change_event.id")
    target: Mapped[str] = mapped_column(Text, nullable=False)
    document_path: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str | None] = mapped_column(Text)  # null while the document is being prepared
    reason: Mapped[str | None] = mapped_column(Text)
    reason_kind: Mapped[str | None] = mapped_column(Text)  # set with an unprocessed outcome
    proposal_id: Mapped[uuid.UUID | None] = _fk("proposal.id", ondelete="SET NULL", nullable=True)


# --- 8.4 Proposals ---------------------------------------------------------------


class Proposal(Base):
    """The proposed update of one document. States in section 5.4."""

    __tablename__ = "proposal"
    __table_args__ = (
        one_of("state", ProposalState),
        CheckConstraint("revision >= 1", name="revision_positive"),
        Index("ix_proposal_document", "target", "document_path"),
    )

    __mapper_args__ = {"eager_defaults": True}

    id: Mapped[uuid.UUID] = _id()
    code: Mapped[str] = _code("proposal")
    target: Mapped[str] = mapped_column(Text, nullable=False)
    document_path: Mapped[str] = mapped_column(Text, nullable=False)
    owner_team: Mapped[str | None] = mapped_column(Text)  # known after step 8
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=ProposalState.DRAFT.value)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    replay: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    superseded_by_id: Mapped[uuid.UUID | None] = _fk("proposal.id", ondelete="SET NULL", nullable=True)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ProposalSection(Base):
    """A section reserved by a proposal."""

    __tablename__ = "proposal_section"
    __table_args__ = (UniqueConstraint("proposal_id", "section_id"),)

    id: Mapped[uuid.UUID] = _id()
    proposal_id: Mapped[uuid.UUID] = _fk("proposal.id")
    section_id: Mapped[str] = mapped_column(Text, nullable=False)


class ProposalChange(Base):
    """A change event a proposal is based on."""

    __tablename__ = "proposal_change"

    proposal_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("proposal.id", ondelete="CASCADE"), primary_key=True
    )
    change_event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("change_event.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class ProposalVersion(Base):
    """One prepared text of a proposal."""

    __tablename__ = "proposal_version"
    __table_args__ = (
        UniqueConstraint("proposal_id", "number"),
        one_of("reason", VersionReason),
        CheckConstraint("number >= 1", name="number_positive"),
        CheckConstraint("reason <> 'wrong_text' OR reason_comment IS NOT NULL", name="wrong_text_has_comment"),
    )

    id: Mapped[uuid.UUID] = _id()
    proposal_id: Mapped[uuid.UUID] = _fk("proposal.id")
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    reason_comment: Mapped[str | None] = mapped_column(Text)
    document_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = _created_at()


class SectionEdit(Base):
    """The edit of one section in a version."""

    __tablename__ = "section_edit"
    __table_args__ = (
        UniqueConstraint("version_id", "section_id"),
        _subset_of("link_sources", LinkSource),
        _subset_of("problems", QualityProblem, may_be_empty=True),
        CheckConstraint(
            "NOT no_edit_needed OR (no_edit_reason IS NOT NULL AND proposed_text IS NULL)",
            name="no_edit_has_reason",
        ),
        CheckConstraint("excluded_reason IS NULL OR proposed_text IS NULL", name="excluded_has_no_text"),
    )

    id: Mapped[uuid.UUID] = _id()
    version_id: Mapped[uuid.UUID] = _fk("proposal_version.id")
    section_id: Mapped[str] = mapped_column(Text, nullable=False)
    heading: Mapped[str | None] = mapped_column(Text)
    link_sources: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    old_text: Mapped[str | None] = mapped_column(Text)  # null for a new section
    proposed_text: Mapped[str | None] = mapped_column(Text)
    final_text: Mapped[str | None] = mapped_column(Text)  # set by an edit, or at acceptance
    new_heading: Mapped[str | None] = mapped_column(Text)
    section_fingerprint: Mapped[str | None] = mapped_column(Text)  # SHA-256; null for a new section
    no_edit_needed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    no_edit_reason: Mapped[str | None] = mapped_column(Text)
    excluded_reason: Mapped[str | None] = mapped_column(Text)  # left out because of a secret
    key_change_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid), nullable=False, server_default=text("'{}'"), default=list
    )  # the key changes that make the edit necessary
    problems: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'"), default=list
    )  # quality dimensions the edit fixes


class Marking(Base):
    __tablename__ = "marking"
    __table_args__ = (one_of("kind", MarkingKind),)

    id: Mapped[uuid.UUID] = _id()
    section_edit_id: Mapped[uuid.UUID] = _fk("section_edit.id")
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    justification: Mapped[str] = mapped_column(Text, nullable=False)


class ValueSource(Base):
    __tablename__ = "value_source"

    id: Mapped[uuid.UUID] = _id()
    section_edit_id: Mapped[uuid.UUID] = _fk("section_edit.id")
    value: Mapped[str] = mapped_column(Text, nullable=False)
    input: Mapped[str] = mapped_column(Text, nullable=False)


class CheckWarning(Base):
    """A warning of a check of step 7; table `warning`."""

    __tablename__ = "warning"
    __table_args__ = (
        CheckConstraint(f"\"check\" IN ({', '.join(str(c) for c in WARNING_CHECKS)})", name="check_number"),
    )

    id: Mapped[uuid.UUID] = _id()
    section_edit_id: Mapped[uuid.UUID] = _fk("section_edit.id")
    check: Mapped[int] = mapped_column(Integer, nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False)


class Hint(Base):
    """A further section from the outline that the change may affect, with what the round of hints did with it
    ."""

    __tablename__ = "hint"
    __table_args__ = (one_of("outcome", HintOutcome),)

    id: Mapped[uuid.UUID] = _id()
    version_id: Mapped[uuid.UUID] = _fk("proposal_version.id")
    section_id: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    other_proposal_id: Mapped[uuid.UUID | None] = _fk("proposal.id", ondelete="SET NULL", nullable=True)


class Question(Base):
    __tablename__ = "question"

    id: Mapped[uuid.UUID] = _id()
    version_id: Mapped[uuid.UUID] = _fk("proposal_version.id")
    text: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str | None] = mapped_column(Text)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Decision(Base):
    """An accept or reject; the last decision of a proposal is the final one."""

    __tablename__ = "decision"
    __table_args__ = (
        one_of("action", DecisionAction),
        one_of("reason", RejectReason, nullable=True),
        CheckConstraint(
            "(action = 'accept' AND reason IS NULL) OR (action = 'reject' AND reason IS NOT NULL)",
            name="reason_only_for_reject",
        ),
        CheckConstraint("place IS NULL OR reason = 'wrong_place'", name="place_only_for_wrong_place"),
        CheckConstraint(
            "(automatic AND action = 'accept' AND decided_by IS NULL AND setting_change_id IS NOT NULL)"
            " OR (NOT automatic AND setting_change_id IS NULL)",
            name="automatic_by_setting",
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("proposal.id", ondelete="CASCADE"), index=True, nullable=False
    )
    action: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    comment: Mapped[str | None] = mapped_column(Text)
    place: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    decided_by: Mapped[uuid.UUID | None] = _fk("app_user.id", ondelete="SET NULL", nullable=True)
    automatic: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    setting_change_id: Mapped[uuid.UUID | None] = _fk("team_setting_change.id", ondelete="RESTRICT", nullable=True)


class Revision(Base):
    """A successful write; the commit carries the trailer `Ariadne-Proposal: <code> v<n>`."""

    __tablename__ = "revision"

    id: Mapped[uuid.UUID] = _id()
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("proposal.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    commit: Mapped[str] = mapped_column(Text, nullable=False)
    written_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


# --- 8.5 Processing -----------------------------------------------------------------


class Job(Base):
    """A unit of background work."""

    __tablename__ = "job"
    __table_args__ = (
        one_of("type", JobType),
        one_of("state", JobState),
        CheckConstraint("attempts >= 0 AND returns >= 0 AND max_attempts >= 1", name="counters"),
        CheckConstraint("step IN ('load', 'generate', 'check', 'route')", name="step"),
        CheckConstraint("step_note IN ('answer_rejected', 'round_of_hints')", name="step_note"),
        # The queue looks only at waiting jobs that may run.
        Index("ix_job_waiting", "run_after", "id", postgresql_where=text("state = 'waiting'")),
        Index("ix_job_serial_active", "serial_key", postgresql_where=text("state IN ('waiting', 'taken')")),
    )

    __mapper_args__ = {"eager_defaults": True}

    id: Mapped[uuid.UUID] = _id()
    code: Mapped[str] = _code("job")
    type: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=JobState.WAITING.value)
    serial_key: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("3"))
    returns: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    # The step of steps 5-8 the last attempt reached.
    step: Mapped[str | None] = mapped_column(Text)
    step_note: Mapped[str | None] = mapped_column(Text)
    answer_attempt: Mapped[int | None] = mapped_column(Integer)
    answer_attempts: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = _created_at()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ModelRequest(Base):
    """Every request to the model and its answer."""

    __tablename__ = "model_request"
    __table_args__ = (one_of("purpose", ModelRequestPurpose),)

    id: Mapped[uuid.UUID] = _id()
    job_id: Mapped[uuid.UUID | None] = _fk("job.id", ondelete="SET NULL", nullable=True)
    change_event_id: Mapped[uuid.UUID | None] = _fk("change_event.id", ondelete="SET NULL", nullable=True)
    proposal_version_id: Mapped[uuid.UUID | None] = _fk("proposal_version.id", ondelete="SET NULL", nullable=True)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    request: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    validation_error: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    cached_input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = _created_at()
