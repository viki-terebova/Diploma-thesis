"""Allowed values of the text columns of the core tables.

Values are stored as text with CHECK constraints, not as PostgreSQL enum types,
so that adding a value is a simple migration.
"""

from __future__ import annotations

from enum import StrEnum


class TriggerResult(StrEnum):
    """Result of one call of the trigger API."""

    WAITING = "waiting"
    PROCESSED = "processed"
    STARTING_VERSION_RECORDED = "starting_version_recorded"  # the first trigger of a source
    ALREADY_PROCESSED = "already_processed"
    NOT_ON_TRACKED_BRANCH = "not_on_tracked_branch"
    FAILED = "failed"


class ChangeOutcome(StrEnum):
    """Outcome of a change event."""

    NO_KEY_CHANGE = "no_key_change"
    NO_DOCUMENTATION_CHANGE_NEEDED = "no_documentation_change_needed"
    DOCUMENTATION_GAP = "documentation_gap"
    DOCUMENTS_PROCESSED = "documents_processed"
    UNPROCESSED = "unprocessed"


class DocumentOutcome(StrEnum):
    """Result of one affected document of a change event."""

    PROPOSAL = "proposal"
    NO_EDIT_NEEDED = "no_edit_needed"
    UNPROCESSED = "unprocessed"


class ReasonKind(StrEnum):
    """Whether an unprocessed change event or document is a failure or left to a person by rule."""

    FAILED = "failed"
    BY_HAND = "by_hand"


class KeyChangeType(StrEnum):
    """Type of a key change."""

    ADDED = "added"
    REMOVED = "removed"
    MODIFIED = "modified"
    DESCRIPTION_CHANGED = "description_changed"
    ORDER_CHANGED = "order_changed"


class FoundBy(StrEnum):
    """How a candidate section was found; `reviewer`: in the document a reviewer named;
    `expansion`: by a wording of the model."""

    CATALOG = "catalog"
    MARKER = "marker"
    SEARCH = "search"
    REVIEWER = "reviewer"
    EXPANSION = "expansion"


class LinkSource(StrEnum):
    """How a section of a proposal was found; `learned` is not used by the core yet; `reviewer` and
    `expansion` as in FoundBy; `hint` added by the round of hints."""

    CATALOG = "catalog"
    MARKER = "marker"
    LEARNED = "learned"
    SEARCH = "search"
    REVIEWER = "reviewer"
    EXPANSION = "expansion"
    HINT = "hint"


class HintOutcome(StrEnum):
    """What the round of hints did with a hinted section."""

    ADDED = "added"
    IN_ANOTHER_PROPOSAL = "in_another_proposal"
    COULD_NOT_BE_PREPARED = "could_not_be_prepared"
    ONLY_SHOWN = "only_shown"


class ProposalState(StrEnum):
    """States of a proposal (section 5.4)."""

    DRAFT = "draft"
    READY_FOR_REVIEW = "ready_for_review"
    NEEDS_CONTEXT = "needs_context"
    WAITING_FOR_DEPLOYMENT = "waiting_for_deployment"  # not used by the core yet
    APPLYING = "applying"
    APPLY_FAILED = "apply_failed"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    OUTDATED = "outdated"
    SUPERSEDED = "superseded"
    NOT_NEEDED = "not_needed"


OPEN_PROPOSAL_STATES: frozenset[ProposalState] = frozenset(
    {
        ProposalState.DRAFT,
        ProposalState.READY_FOR_REVIEW,
        ProposalState.NEEDS_CONTEXT,
        ProposalState.WAITING_FOR_DEPLOYMENT,
        ProposalState.APPLY_FAILED,
    }
)
"""States whose sections are reserved."""

FINAL_PROPOSAL_STATES: frozenset[ProposalState] = frozenset(
    {
        ProposalState.ACCEPTED,
        ProposalState.REJECTED,
        ProposalState.OUTDATED,
        ProposalState.SUPERSEDED,
        ProposalState.NOT_NEEDED,
    }
)


class VersionReason(StrEnum):
    """Why a proposal version was prepared; `changed_context` is not used by the core yet."""

    FIRST = "first"
    ANSWER = "answer"
    WRONG_TEXT = "wrong_text"
    CHANGED_CONTEXT = "changed_context"


class QualityProblem(StrEnum):
    """Quality dimensions of section 1 of the documentation guidelines that an edit fixes (rule 9)."""

    CORRECTNESS = "correctness"
    COMPLETENESS = "completeness"
    UP_TO_DATENESS = "up_to_dateness"
    FINDABILITY = "findability"
    ORGANIZATION = "organization"
    READABILITY = "readability"
    MAINTAINABILITY = "maintainability"
    USEFULNESS = "usefulness"


class MarkingKind(StrEnum):
    """Kinds of marked parts of a new text."""

    OBSERVATION = "observation"
    SUGGESTION_TO_VERIFY = "suggestion_to_verify"
    ADDED_BY_CHECK = "added_by_check"


class DecisionAction(StrEnum):
    ACCEPT = "accept"
    REJECT = "reject"


class RejectReason(StrEnum):
    """Reasons of a final rejection. Wrong text is a version, not a decision."""

    WRONG_PLACE = "wrong_place"
    NO_DOCUMENTATION_NEEDED = "no_documentation_needed"
    COULD_NOT_BE_WRITTEN = "could_not_be_written"
    COULD_NOT_BE_PREPARED = "could_not_be_prepared"


class JobType(StrEnum):
    """Kinds of background jobs (section 4.5)."""

    PROCESS_TRIGGER = "process_trigger"
    RESOLVE_CHANGE = "resolve_change"
    PREPARE_PROPOSAL = "prepare_proposal"
    REGENERATE = "regenerate"
    PROCESS_AGAIN = "process_again"
    WRITE_PROPOSAL = "write_proposal"


class JobState(StrEnum):
    WAITING = "waiting"
    TAKEN = "taken"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ModelRequestPurpose(StrEnum):
    SELECT_SECTIONS = "select_sections"
    GENERATE = "generate"
    EXPAND_QUERY = "expand_query"


class AccessRight(StrEnum):
    """The right a team grants another group on all its documents."""

    VIEW = "view"
    REVIEW = "review"


WARNING_CHECKS: tuple[int, ...] = (3, 5, 7, 9)
"""Checks of step 7 whose results are warnings shown to the reviewer."""
