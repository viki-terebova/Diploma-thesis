"""The job *resolve change*: step 4 as a whole.

Requirements checked here, with real Git repositories, a real PostgreSQL, and a fake model:
- the index of every configured documentation target is refreshed before the search;
- every candidate is stored with its rank, the ways it was found, the decision of the model, and the reason;
- every request to the model is stored with the model, settings, request, answer, usage, the change
  event, and the job;
- a change with file changes and no key change is resolved too: the file changes go to the expansion,
  the search, and the selection; step 4 for a named document searches them inside that document;
- affected sections: outcome *documents processed* and one job *prepare proposal* per affected document,
  in the serial order of the source;
- nothing affected and no gap: outcome *no documentation change needed* with the reason of the model;
- a gap and a document linked by the catalog: one job *prepare proposal* for a new section in that document;
- a gap without a linked document: outcome *documentation gap* with the reason;
- no valid answer within the retries, or a request that is too large: outcome *unprocessed* with the
  reason, every attempt stored;
- an unreachable model raises, so that the job is retried; after the last attempt the event becomes
  *unprocessed* with the reason;
- a secret in a candidate section never reaches the model;
- the job is safe to repeat: a resolved event is not resolved again; an unprocessed one can be;
- a replayed change is searched in the documentation versions sent with its trigger;
- an unprocessed event has the kind of its reason: *by hand* for a request that is too large,
  *failed* for no valid answer and for an unreachable model;
- step 4 again for a document named by a reviewer (*wrong place*): only that document is searched and sent,
  its sections are marked as named by the reviewer, and the change event keeps its outcome; affected sections or a
  gap give one job *prepare proposal* for that document, which names the rejected proposal; when the model finds
  nothing, the document is unprocessed *by hand* with the reason of the model; failures leave the document
  unprocessed with their kind; a document that is no longer in progress is not resolved again;
- wordings of the model: only the masked key changes are sent, without documentation and description; a
  section found only by a wording is a candidate marked *expansion* and keeps the wording; a wording with a
  masked value is not used; a failed expansion falls back to the search terms and the change event keeps the
  reason; the request is stored; the expansion can be switched off; the change event keeps all wordings, also
  those that found nothing, and step 4 for a named document searches them inside that document without a new
  request, marking the sections found so as named by the reviewer and found by *expansion*.
"""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.configuration import AriadneConfig, Limits, ModelConfig, SourceConfig, TargetConfig
from ariadne_doc_assistant.connectors.git_documentation import GitDocumentationConnector
from ariadne_doc_assistant.connectors.git_source import GitSourceConnector
from ariadne_doc_assistant.jobs import queue
from ariadne_doc_assistant.model import ModelAnswer, ModelUnavailable
from ariadne_doc_assistant.storage.enums import ChangeOutcome, JobType
from ariadne_doc_assistant.storage.models import (
    Candidate,
    ChangeEvent,
    DocumentationTarget,
    DocumentResult,
    Job,
    ModelRequest,
    SourceRepository,
    Trigger,
)
from ariadne_doc_assistant.storage.sync import sync_configuration
from ariadne_doc_assistant.workflow.process_trigger import process_trigger, serial_key_of_source
from ariadne_doc_assistant.workflow.resolve_change import fail_change_event, resolve_change, resolve_document
from tests.gitrepo import GitRepo

CATALOG = """team: team-a
products:
  - name: Payments
    functionalities:
      - name: Payment time limit
        keys: [payment.timeout_seconds]
        documents: [customer-docs:guide/payments.md]
"""
CONFIG_START = "payment:\n  timeout_seconds: 30\n  currency: EUR\n"
PAYMENTS = (
    "# Payments\n\nHow payments work.\n\n"
    "## Payment time limit\n\nUnpaid orders are cancelled after timeout_seconds, 30 seconds by default.\n\n"
    "## Reminders\n\nA reminder is sent halfway through timeout_seconds.\n\n"
    "## Currency\n\nPrices are in EUR.\n"
)
RETRY = "def retry_delay(attempt):\n    return 2 * attempt\n"
RETRIES = "# Retries\n\n## Retry delay\n\nA failed payment is tried again after a retry delay of 2 seconds.\n"
OPS = "# Operations\n\n## Database\n\nThe connection uses password: \"Sup3r-S3cret-Pa55word!\" for timeout_seconds tuning.\n"


class FakeModel:
    """Marks as affected the candidates whose heading is in `affected`; answers about a gap as told.

    The request for wordings gets `wordings` for every key change, or `expansion` as it is
    (a raw answer or an exception); these requests are kept apart from the selection requests."""

    def __init__(self, affected=(), gap=False, gap_reason="No gap.", replies=None, wordings=(), expansion=None) -> None:
        self.affected = set(affected)
        self.gap, self.gap_reason = gap, gap_reason
        self.replies = list(replies or [])
        self.wordings, self.expansion = list(wordings), expansion
        self.requests: list[list[str]] = []
        self.expansions: list[list[str]] = []

    def complete(self, parts, response_schema) -> ModelAnswer:
        if "candidates" not in response_schema["properties"]:
            return self._expand(parts)
        self.requests.append(list(parts))
        if self.replies:
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return ModelAnswer(text=reply, model="fake-model", settings={"temperature": 0}, input_tokens=100,
                               cached_input_tokens=40, output_tokens=20)
        refs = re.findall(r"### (c\d+)\n.*?\nSection: (.*?)\n", parts[1], flags=re.S)
        answer = {
            "candidates": [{"ref": ref, "affected": heading in self.affected, "reason": f"about {heading}"}
                           for ref, heading in refs],
            "gap": {"is_gap": self.gap, "reason": self.gap_reason},
        }
        return ModelAnswer(text=json.dumps(answer), model="fake-model", settings={"temperature": 0},
                           input_tokens=100, cached_input_tokens=40, output_tokens=20)

    def _expand(self, parts) -> ModelAnswer:
        self.expansions.append(list(parts))
        if isinstance(self.expansion, Exception):
            raise self.expansion
        if self.expansion is not None:
            text = self.expansion
        else:
            refs = re.findall(r"^- (k\d+):", parts[-1], flags=re.M)
            text = json.dumps({"keys": [{"ref": ref, "wordings": self.wordings} for ref in refs]})
        return ModelAnswer(text=text, model="fake-model", settings={"temperature": 0},
                           input_tokens=50, cached_input_tokens=None, output_tokens=10)


@pytest.fixture
def source_repo(tmp_path: Path) -> GitRepo:
    return GitRepo(tmp_path / "config-origin")


@pytest.fixture
def docs_repo(tmp_path: Path) -> GitRepo:
    repo = GitRepo(tmp_path / "docs-origin")
    repo.commit("Docs", {"guide/payments.md": PAYMENTS, "guide/refunds.md": "# Refunds\n\nRefunds take 5 days.\n"})
    return repo


@pytest.fixture
def config(tmp_path: Path, source_repo: GitRepo, docs_repo: GitRepo) -> AriadneConfig:
    common = dict(url=source_repo.url, branch="main", watched_files=["config/*.yaml", "src/**/*.py"])
    return AriadneConfig(
        clones_dir=tmp_path / "clones",
        sources=[
            SourceConfig(name="payment-config", **common),
            SourceConfig(name="payment-config-replay", replay=True, **common),
        ],
        documentation_targets=[TargetConfig(name="customer-docs", url=docs_repo.url, branch="main")],
        default_team="team-docs",
        models=[ModelConfig(name="fake-model")],
        limits=Limits(model_answer_retries=2, search_candidates=20),
    )


@pytest.fixture
def connectors(config: AriadneConfig):
    return GitSourceConnector(config.clones_dir), GitDocumentationConnector(config.clones_dir)


@pytest.fixture
def make_event(config, connectors, source_repo: GitRepo, db: sessionmaker[Session]):
    """Commit the start and a change of the configuration, run steps 1-3, return the change event id."""
    with db.begin() as session:
        sync_configuration(session, config)

    def trigger(version: str, source: str, documentation_versions=None) -> int:
        with db.begin() as session:
            row = session.scalars(select(SourceRepository).where(SourceRepository.name == source)).one()
            trig = Trigger(source_repository_id=row.id, version=version, documentation_versions=documentation_versions)
            session.add(trig)
            session.flush()
            trigger_id = trig.id
        with db.begin() as session:
            process_trigger(session, trigger_id, config, connectors[0])
        with db() as session:
            return session.get(Trigger, trigger_id).change_event_id

    def make(new_config: str = CONFIG_START.replace("30", "60"), source="payment-config", documentation_versions=None,
             files=None):
        start = source_repo.commit("Start", {"config/payment.yaml": CONFIG_START, ".ariadne/catalog.yaml": CATALOG,
                                             "src/payment/retry.py": RETRY})
        if source == "payment-config":
            trigger(start, source)
        change = source_repo.commit("Give customers more time to pay",
                                    files if files is not None else {"config/payment.yaml": new_config})
        return trigger(change, source, documentation_versions)

    return make


def resolve(db, config, connectors, event_id, model, job_id=None) -> None:
    with db.begin() as session:
        if job_id is not None:
            session.info["job_id"] = job_id
        resolve_change(session, event_id, config, connectors[0], connectors[1], model)


def stored(db, event_id):
    with db() as session:
        event = session.get(ChangeEvent, event_id)
        candidates = list(session.scalars(select(Candidate).where(Candidate.change_event_id == event_id)
                                          .order_by(Candidate.document_path, Candidate.section_id)))
        requests = list(session.scalars(select(ModelRequest).where(ModelRequest.change_event_id == event_id,
                                                                   ModelRequest.purpose == "select_sections")
                                        .order_by(ModelRequest.id)))
        jobs = list(session.scalars(select(Job).where(Job.type == JobType.PREPARE_PROPOSAL).order_by(Job.id)))
        return event, candidates, requests, jobs


def expansion_requests(db, event_id) -> list[ModelRequest]:
    with db() as session:
        return list(session.scalars(select(ModelRequest).where(ModelRequest.change_event_id == event_id,
                                                               ModelRequest.purpose == "expand_query")
                                    .order_by(ModelRequest.id)))


# --- outcomes -----------------------------------------------------------------------------------


def test_affected_sections_give_one_job_per_document(db, config, connectors, make_event) -> None:
    event_id = make_event()
    model = FakeModel(affected={"Payment time limit"})
    resolve(db, config, connectors, event_id, model)
    event, candidates, requests, jobs = stored(db, event_id)

    assert event.outcome == ChangeOutcome.DOCUMENTS_PROCESSED
    by_section = {(c.document_path, c.section_id): c for c in candidates}
    limit = by_section[("guide/payments.md", "#Payment time limit")]
    assert (limit.target, limit.selected, limit.reason) == ("customer-docs", True, "about Payment time limit")
    assert limit.found_by == ["catalog", "search"]
    assert limit.rank > 0
    assert all(not c.selected for key, c in by_section.items() if key != ("guide/payments.md", "#Payment time limit"))
    assert [(j.payload, j.serial_key) for j in jobs] == [(
        {"change_event_id": str(event_id), "target": "customer-docs", "document_path": "guide/payments.md",
         "new_section": False},
        serial_key_of_source("payment-config"),
    )]


def test_two_affected_sections_of_one_document_give_one_job(db, config, connectors, make_event) -> None:
    event_id = make_event()
    resolve(db, config, connectors, event_id, FakeModel(affected={"Payment time limit", "Reminders"}))
    _, candidates, _, jobs = stored(db, event_id)
    assert {c.section_id for c in candidates if c.selected} == {"#Payment time limit", "#Reminders"}
    assert [j.payload["document_path"] for j in jobs] == ["guide/payments.md"]


def test_index_is_refreshed_before_the_search(db, config, connectors, make_event, docs_repo: GitRepo) -> None:
    event_id = make_event()
    docs_repo.commit("Limits page", {"guide/limits.md": "# Limits\n\n## Payment\n\nSet timeout_seconds to 30.\n"})
    resolve(db, config, connectors, event_id, FakeModel(affected={"Payment"}))
    _, candidates, _, jobs = stored(db, event_id)
    assert ("guide/limits.md", "#Payment") in {(c.document_path, c.section_id) for c in candidates}
    with db() as session:
        target = session.scalars(select(DocumentationTarget)).one()
        assert target.index_version == docs_repo.head()
    assert {j.payload["document_path"] for j in jobs} == {"guide/limits.md"}


def test_nothing_affected_and_no_gap(db, config, connectors, make_event) -> None:
    event_id = make_event()
    resolve(db, config, connectors, event_id, FakeModel(gap_reason="Only an internal default changed."))
    event, candidates, _, jobs = stored(db, event_id)
    assert (event.outcome, event.outcome_reason) == (ChangeOutcome.NO_DOCUMENTATION_CHANGE_NEEDED,
                                                     "Only an internal default changed.")
    assert candidates and not any(c.selected for c in candidates)
    assert jobs == []


def test_gap_with_a_linked_document_gives_a_new_section(db, config, connectors, make_event) -> None:
    event_id = make_event()
    resolve(db, config, connectors, event_id, FakeModel(gap=True, gap_reason="Customers must know the limit."))
    event, _, _, jobs = stored(db, event_id)
    assert (event.outcome, event.outcome_reason) == (ChangeOutcome.DOCUMENTS_PROCESSED, "Customers must know the limit.")
    assert [j.payload for j in jobs] == [{"change_event_id": str(event_id), "target": "customer-docs",
                                         "document_path": "guide/payments.md", "new_section": True}]


def test_gap_without_a_linked_document(db, config, connectors, make_event) -> None:
    event_id = make_event(new_config=CONFIG_START + "  max_retries: 3\n")  # not linked in the catalog
    resolve(db, config, connectors, event_id, FakeModel(gap=True, gap_reason="Retries are new for customers."))
    event, _, _, jobs = stored(db, event_id)
    assert (event.outcome, event.outcome_reason) == (ChangeOutcome.DOCUMENTATION_GAP, "Retries are new for customers.")
    assert jobs == []


def test_a_gap_is_ignored_when_a_section_is_affected(db, config, connectors, make_event) -> None:
    event_id = make_event()
    resolve(db, config, connectors, event_id, FakeModel(affected={"Payment time limit"}, gap=True))
    _, _, _, jobs = stored(db, event_id)
    assert [j.payload["new_section"] for j in jobs] == [False]


# --- failures -----------------------------------------------------------------------------------


def test_no_valid_answer_within_the_retries(db, config, connectors, make_event) -> None:
    event_id = make_event()
    model = FakeModel(replies=["not json", "still not json", "{}"])
    resolve(db, config, connectors, event_id, model)
    event, candidates, requests, jobs = stored(db, event_id)
    assert event.outcome == ChangeOutcome.UNPROCESSED
    assert "failed validation" in event.outcome_reason
    assert event.reason_kind == "failed"
    assert len(requests) == 3 and all(r.validation_error for r in requests)
    assert jobs == []
    assert candidates and all(c.selected is None for c in candidates)  # stored, but not decided


def test_a_request_that_is_too_large(db, config, connectors, make_event) -> None:
    small = config.model_copy(update={"models": [ModelConfig(name="fake-model", max_request_tokens=100)]})
    event_id = make_event()
    model = FakeModel(affected={"Payment time limit"})
    resolve(db, small, connectors, event_id, model)
    event, _, requests, _ = stored(db, event_id)
    assert event.outcome == ChangeOutcome.UNPROCESSED
    assert "too large" in event.outcome_reason
    assert event.reason_kind == "by_hand"
    assert model.requests == [] and requests == []


def test_an_unreachable_model_raises_and_the_last_failure_marks_the_event(db, config, connectors, make_event) -> None:
    event_id = make_event()
    with pytest.raises(ModelUnavailable):
        resolve(db, config, connectors, event_id, FakeModel(replies=[ModelUnavailable("the model server cannot be reached")]))
    event, _, _, _ = stored(db, event_id)
    assert event.outcome is None  # the job is retried
    with db.begin() as session:
        fail_change_event(session, {"change_event_id": event_id}, "ModelUnavailable: the model server cannot be reached")
    event, _, _, _ = stored(db, event_id)
    assert event.outcome == ChangeOutcome.UNPROCESSED
    assert "cannot be reached" in event.outcome_reason
    assert event.reason_kind == "failed"


# --- what is stored and sent --------------------------------------------------------------------


def test_every_request_is_stored(db, config, connectors, make_event) -> None:
    event_id = make_event()
    with db.begin() as session:
        job = queue.enqueue(session, JobType.RESOLVE_CHANGE, {"change_event_id": event_id})
        job_id = job.id
    model_answers_after = FakeModel(affected={"Payment time limit"})

    class TwoStep:
        def __init__(self):
            self.calls = 0

        def complete(self, parts, schema):
            if "candidates" not in schema["properties"]:
                return model_answers_after.complete(parts, schema)
            self.calls += 1
            if self.calls == 1:
                return ModelAnswer(text="not json", model="fake-model", settings={"temperature": 0},
                                   input_tokens=100, cached_input_tokens=None, output_tokens=3)
            return model_answers_after.complete(parts, schema)

    resolve(db, config, connectors, event_id, TwoStep(), job_id=job_id)
    _, _, requests, _ = stored(db, event_id)
    assert len(requests) == 2
    first, second = requests
    assert (first.purpose, first.model, first.settings, first.job_id) == ("select_sections", "fake-model", {"temperature": 0}, job_id)
    assert first.response == {"text": "not json"} and "JSON" in first.validation_error
    assert (first.input_tokens, first.cached_input_tokens, first.output_tokens) == (100, None, 3)
    assert len(first.request["parts"]) == 3 and len(second.request["parts"]) == 4
    assert second.validation_error is None and (second.input_tokens, second.cached_input_tokens) == (100, 40)


def test_a_secret_in_a_candidate_never_reaches_the_model(db, config, connectors, make_event, docs_repo) -> None:
    docs_repo.commit("Ops", {"guide/ops.md": OPS})
    event_id = make_event()
    model = FakeModel()
    resolve(db, config, connectors, event_id, model)
    assert "Database" in model.requests[0][1]  # the section is a candidate
    assert "Sup3r-S3cret-Pa55word!" not in json.dumps(model.requests)
    _, _, requests, _ = stored(db, event_id)
    assert "Sup3r-S3cret-Pa55word!" not in json.dumps([r.request for r in requests])


# --- repeating ----------------------------------------------------------------------------------


def test_a_resolved_event_is_not_resolved_again(db, config, connectors, make_event) -> None:
    event_id = make_event()
    resolve(db, config, connectors, event_id, FakeModel(affected={"Payment time limit"}))
    again = FakeModel(affected={"Payment time limit"})
    resolve(db, config, connectors, event_id, again)
    _, _, requests, jobs = stored(db, event_id)
    assert again.requests == [] and len(requests) == 1 and len(jobs) == 1


def test_an_unprocessed_event_can_be_resolved_again(db, config, connectors, make_event) -> None:
    event_id = make_event()
    resolve(db, config, connectors, event_id, FakeModel(replies=["x", "y", "z"]))
    resolve(db, config, connectors, event_id, FakeModel(affected={"Payment time limit"}))
    event, candidates, requests, jobs = stored(db, event_id)
    assert event.outcome == ChangeOutcome.DOCUMENTS_PROCESSED and event.outcome_reason is None
    assert len(requests) == 4  # the history of both attempts is kept
    assert len({(c.document_path, c.section_id) for c in candidates}) == len(candidates)
    assert len(jobs) == 1


def test_a_replayed_change_uses_the_documentation_versions_of_its_trigger(
    db, config, connectors, make_event, docs_repo: GitRepo
) -> None:
    old_docs = docs_repo.head()
    docs_repo.commit("Rewrite", {"guide/payments.md": "# Payments\n\n## Time to pay\n\nUse timeout_seconds.\n"})
    event_id = make_event(source="payment-config-replay", documentation_versions={"customer-docs": old_docs})
    model = FakeModel(affected={"Payment time limit"})
    resolve(db, config, connectors, event_id, model)
    _, candidates, _, _ = stored(db, event_id)
    assert ("guide/payments.md", "#Payment time limit") in {(c.document_path, c.section_id) for c in candidates}
    assert "Time to pay" not in model.requests[0][1]


# --- wordings of the model ---------------------------------------------------------------

WAITING = "# Questions\n\n## Waiting\n\nYou can wait a little before you pay.\n"


def test_a_section_found_only_by_a_wording_is_marked_and_keeps_the_wording(
        db, config, connectors, make_event, docs_repo: GitRepo) -> None:
    docs_repo.commit("Questions", {"guide/questions.md": WAITING})
    event_id = make_event()
    model = FakeModel(affected={"Waiting"}, wordings=["wait before pay"])
    resolve(db, config, connectors, event_id, model)
    event, candidates, _, jobs = stored(db, event_id)

    waiting = {(c.document_path, c.section_id): c for c in candidates}[("guide/questions.md", "#Waiting")]
    assert (waiting.found_by, waiting.wordings, waiting.selected) == (["expansion"], ["wait before pay"], True)
    assert "Found by: expansion" in model.requests[0][1]
    assert all(c.wordings == [] for c in candidates if c is not waiting)
    assert "guide/questions.md" in {j.payload["document_path"] for j in jobs}
    assert event.expansion_error is None
    [request] = expansion_requests(db, event_id)
    assert (request.model, request.validation_error, request.response) == (
        "fake-model", None, {"text": json.dumps({"keys": [{"ref": "k1", "wordings": ["wait before pay"]}]})})


def test_a_wording_with_a_masked_value_is_not_used(db, config, connectors, make_event, docs_repo: GitRepo) -> None:
    docs_repo.commit("Questions", {"guide/questions.md": WAITING})
    event_id = make_event()
    resolve(db, config, connectors, event_id, FakeModel(wordings=["wait before pay ***"]))
    _, candidates, _, _ = stored(db, event_id)
    assert "guide/questions.md" not in {c.document_path for c in candidates}


def test_a_failed_expansion_falls_back_to_the_search_terms(db, config, connectors, make_event, docs_repo: GitRepo) -> None:
    docs_repo.commit("Questions", {"guide/questions.md": WAITING})
    without = make_event()
    resolve(db, config, connectors, without, FakeModel(affected={"Payment time limit"}))
    _, expected, _, _ = stored(db, without)

    for expansion, reason in (("not json", "JSON"), (ModelUnavailable("the model server cannot be reached"),
                                                     "cannot be reached")):
        event_id = make_event()
        model = FakeModel(affected={"Payment time limit"}, wordings=["wait before pay"], expansion=expansion)
        resolve(db, config, connectors, event_id, model)
        event, candidates, _, jobs = stored(db, event_id)
        assert event.outcome == ChangeOutcome.DOCUMENTS_PROCESSED
        assert [(c.document_path, c.section_id, c.found_by) for c in candidates] == [
            (c.document_path, c.section_id, c.found_by) for c in expected]
        assert reason in event.expansion_error
        assert jobs


def test_a_failed_answer_of_the_expansion_is_stored(db, config, connectors, make_event) -> None:
    event_id = make_event()
    resolve(db, config, connectors, event_id, FakeModel(expansion="not json"))
    [request] = expansion_requests(db, event_id)
    assert request.response == {"text": "not json"} and "JSON" in request.validation_error


def test_only_the_masked_key_changes_go_to_the_expansion(db, config, connectors, make_event) -> None:
    event_id = make_event(new_config=CONFIG_START.replace("30", "60") + "  password: Sup3r-S3cret-Pa55word!\n")
    model = FakeModel()
    resolve(db, config, connectors, event_id, model)
    [request] = model.expansions
    sent = json.dumps(request)
    assert "payment.timeout_seconds" in sent and "payment.password" in sent
    assert "Sup3r-S3cret-Pa55word!" not in sent
    assert "Give customers more time to pay" not in sent  # no description
    assert "Unpaid orders are cancelled" not in sent and "Prices are in EUR" not in sent  # no documentation
    assert expansion_requests(db, event_id)[0].request["parts"] == request


def test_the_change_event_keeps_all_wordings_also_those_that_found_nothing(
        db, config, connectors, make_event, docs_repo: GitRepo) -> None:
    docs_repo.commit("Questions", {"guide/questions.md": WAITING})
    event_id = make_event()
    resolve(db, config, connectors, event_id, FakeModel(wordings=["wait before pay", "nothing like this anywhere"]))
    event, _, _, _ = stored(db, event_id)
    assert event.wordings == ["wait before pay", "nothing like this anywhere"]


def test_the_expansion_can_be_switched_off(db, config, connectors, make_event) -> None:
    off = config.model_copy(update={"limits": config.limits.model_copy(update={"expansion_wordings": 0})})
    event_id = make_event()
    model = FakeModel(affected={"Payment time limit"}, wordings=["wait before pay"])
    resolve(db, off, connectors, event_id, model)
    event, _, _, _ = stored(db, event_id)
    assert model.expansions == [] and expansion_requests(db, event_id) == []
    assert event.expansion_error is None


# --- step 4 again for a document named by the reviewer -----------------------------------

FAQ = "# FAQ\n\n## How long can I wait?\n\nYou can pay within timeout_seconds.\n\n## Delivery\n\nParcels arrive in two days.\n"


def named(db, event_id, path: str) -> dict:
    """The document as a rejection for the wrong place leaves it: in progress for the change event."""
    with db.begin() as session:
        session.add(DocumentResult(change_event_id=event_id, target="customer-docs", document_path=path))
    return {"change_event_id": str(event_id), "target": "customer-docs", "document_path": path,
            "named_in": str(uuid.uuid7())}


def resolve_named(db, config, connectors, payload, model) -> None:
    with db.begin() as session:
        resolve_document(session, payload, config, connectors[1], model)


def named_result(db, event_id, path: str) -> DocumentResult:
    with db() as session:
        return session.scalars(select(DocumentResult).where(DocumentResult.change_event_id == event_id,
                                                            DocumentResult.document_path == path)).one()


@pytest.fixture
def resolved(db, config, connectors, make_event, docs_repo: GitRepo):
    docs_repo.commit("FAQ", {"guide/faq.md": FAQ})
    event_id = make_event()
    resolve(db, config, connectors, event_id, FakeModel(affected={"Payment time limit"}))
    return event_id


def test_only_the_named_document_is_searched_and_its_sections_are_named_by_the_reviewer(
        db, config, connectors, resolved) -> None:
    payload = named(db, resolved, "guide/faq.md")
    model = FakeModel(affected={"How long can I wait?"})
    resolve_named(db, config, connectors, payload, model)
    event, candidates, requests, jobs = stored(db, resolved)

    [request] = model.requests
    assert "customer-docs:guide/faq.md" in request[1] and "guide/payments.md" not in request[1]
    faq = [c for c in candidates if c.document_path == "guide/faq.md"]
    assert [c.section_id for c in faq] == ["#How long can I wait?"]
    assert set(faq[0].found_by) == {"search", "reviewer"}  # found by the first search too, and kept
    assert (faq[0].selected, faq[0].reason) == (True, "about How long can I wait?")
    assert [c.section_id for c in candidates if c.document_path == "guide/payments.md" and c.selected] == [
        "#Payment time limit"]
    assert (event.outcome, event.outcome_reason) == (ChangeOutcome.DOCUMENTS_PROCESSED, None)
    assert (requests[-1].purpose, requests[-1].change_event_id) == ("select_sections", resolved)
    assert jobs[-1].payload == {"change_event_id": str(resolved), "target": "customer-docs",
                                "document_path": "guide/faq.md", "new_section": False, "named_in": payload["named_in"]}
    assert jobs[-1].serial_key == serial_key_of_source("payment-config")
    assert named_result(db, resolved, "guide/faq.md").outcome is None


def test_the_named_document_is_searched_with_the_kept_wordings_without_a_new_request(
        db, config, connectors, make_event, docs_repo: GitRepo) -> None:
    event_id = make_event()
    resolve(db, config, connectors, event_id, FakeModel(affected={"Payment time limit"}, wordings=["wait before pay"]))
    docs_repo.commit("Questions", {"guide/questions.md": WAITING})
    payload = named(db, event_id, "guide/questions.md")
    model = FakeModel(affected={"Waiting"}, wordings=["something else"])
    resolve_named(db, config, connectors, payload, model)
    _, candidates, _, jobs = stored(db, event_id)

    waiting = {(c.document_path, c.section_id): c for c in candidates}[("guide/questions.md", "#Waiting")]
    assert (waiting.found_by, waiting.wordings, waiting.selected) == (
        ["reviewer", "expansion"], ["wait before pay"], True)
    assert model.expansions == [] and len(expansion_requests(db, event_id)) == 1
    assert jobs[-1].payload["document_path"] == "guide/questions.md"


def test_a_section_found_before_by_a_wording_is_also_named_by_the_reviewer(
        db, config, connectors, make_event, docs_repo: GitRepo) -> None:
    docs_repo.commit("Questions", {"guide/questions.md": WAITING})
    event_id = make_event()
    resolve(db, config, connectors, event_id, FakeModel(affected={"Payment time limit"}, wordings=["wait before pay"]))
    payload = named(db, event_id, "guide/questions.md")
    resolve_named(db, config, connectors, payload, FakeModel(affected={"Waiting"}))
    _, candidates, _, _ = stored(db, event_id)
    [waiting] = [c for c in candidates if c.document_path == "guide/questions.md"]
    assert (waiting.found_by, waiting.wordings, waiting.selected) == (
        ["reviewer", "expansion"], ["wait before pay"], True)


def test_a_gap_in_the_named_document_gives_a_new_section_there(db, config, connectors, resolved) -> None:
    payload = named(db, resolved, "guide/refunds.md")
    model = FakeModel(gap=True, gap_reason="Refunds wait for the payment.")
    resolve_named(db, config, connectors, payload, model)
    _, _, _, jobs = stored(db, resolved)
    assert "customer-docs:guide/refunds.md" in model.requests[0][1]
    assert jobs[-1].payload == {"change_event_id": str(resolved), "target": "customer-docs",
                                "document_path": "guide/refunds.md", "new_section": True, "named_in": payload["named_in"]}


def test_nothing_found_in_the_named_document_leaves_it_to_a_person(db, config, connectors, resolved) -> None:
    payload = named(db, resolved, "guide/refunds.md")
    resolve_named(db, config, connectors, payload, FakeModel(gap_reason="Refunds do not depend on the time to pay."))
    event, _, _, jobs = stored(db, resolved)
    result = named_result(db, resolved, "guide/refunds.md")
    assert (result.outcome, result.reason, result.reason_kind) == (
        "unprocessed", "Refunds do not depend on the time to pay.", "by_hand")
    assert [j.payload["document_path"] for j in jobs] == ["guide/payments.md"]
    assert event.outcome == ChangeOutcome.DOCUMENTS_PROCESSED


def test_no_valid_answer_or_a_request_that_is_too_large_leaves_the_named_document_unprocessed(
        db, config, connectors, resolved) -> None:
    payload = named(db, resolved, "guide/faq.md")
    resolve_named(db, config, connectors, payload, FakeModel(replies=["x", "y", "z"]))
    result = named_result(db, resolved, "guide/faq.md")
    assert (result.outcome, result.reason_kind) == ("unprocessed", "failed")
    assert result.reason

    small = config.model_copy(update={"models": [ModelConfig(name="fake-model", max_request_tokens=100)]})
    payload = named(db, resolved, "guide/refunds.md")
    model = FakeModel(gap=True)
    resolve_named(db, small, connectors, payload, model)
    result = named_result(db, resolved, "guide/refunds.md")
    assert (result.outcome, result.reason_kind) == ("unprocessed", "by_hand")
    assert model.requests == []
    event, _, _, jobs = stored(db, resolved)
    assert event.outcome == ChangeOutcome.DOCUMENTS_PROCESSED
    assert [j.payload["document_path"] for j in jobs] == ["guide/payments.md"]


def test_an_unreachable_model_raises_and_the_last_failure_marks_the_named_document(db, config, connectors, resolved) -> None:
    payload = named(db, resolved, "guide/faq.md")
    with pytest.raises(ModelUnavailable):
        resolve_named(db, config, connectors, payload, FakeModel(replies=[ModelUnavailable("cannot be reached")]))
    assert named_result(db, resolved, "guide/faq.md").outcome is None
    with db.begin() as session:
        fail_change_event(session, payload, "ModelUnavailable: cannot be reached")
    result = named_result(db, resolved, "guide/faq.md")
    assert (result.outcome, result.reason, result.reason_kind) == ("unprocessed", "ModelUnavailable: cannot be reached",
                                                                   "failed")
    event, _, _, _ = stored(db, resolved)
    assert (event.outcome, event.outcome_reason) == (ChangeOutcome.DOCUMENTS_PROCESSED, None)


def test_a_named_document_of_a_target_that_is_no_longer_configured_is_unprocessed(db, config, connectors, resolved) -> None:
    payload = named(db, resolved, "guide/faq.md")
    model = FakeModel(affected={"How long can I wait?"})
    resolve_named(db, config.model_copy(update={"documentation_targets": []}), connectors, payload, model)
    result = named_result(db, resolved, "guide/faq.md")
    assert (result.outcome, result.reason_kind) == ("unprocessed", "failed")
    assert "customer-docs" in result.reason
    assert model.requests == []


def test_a_named_document_that_is_no_longer_in_progress_is_not_resolved_again(db, config, connectors, resolved) -> None:
    payload = named(db, resolved, "guide/faq.md")
    with db.begin() as session:
        session.scalars(select(DocumentResult).where(DocumentResult.document_path == "guide/faq.md")).one().outcome = "proposal"
    model = FakeModel(affected={"How long can I wait?"})
    resolve_named(db, config, connectors, payload, model)
    _, _, _, jobs = stored(db, resolved)
    assert model.requests == []
    assert len(jobs) == 1


# --- file changes without key changes -----------------------------------------------------

CODE_CHANGE = {"src/payment/retry.py": RETRY.replace("2 *", "5 *")}


def test_a_change_in_code_only_is_searched_by_its_changed_names_and_sent_as_a_file_change(
        db, config, connectors, make_event, docs_repo: GitRepo) -> None:
    docs_repo.commit("Retries", {"guide/retries.md": RETRIES})
    event_id = make_event(files=CODE_CHANGE)
    model = FakeModel(affected={"Retry delay"})
    resolve(db, config, connectors, event_id, model)
    event, candidates, _, jobs = stored(db, event_id)

    assert event.outcome == ChangeOutcome.DOCUMENTS_PROCESSED
    [request] = model.requests
    assert "f1" in request[-1] and "src/payment/retry.py" in request[-1] and "retry_delay" in request[-1]
    assert "k1" not in request[-1]
    found = {(c.document_path, c.section_id): c for c in candidates}
    assert found[("guide/retries.md", "#Retry delay")].selected
    assert [j.payload["document_path"] for j in jobs] == ["guide/retries.md"]
    [expansion] = model.expansions
    assert "f1" in expansion[-1]


def test_a_named_document_is_searched_by_the_file_changes(db, config, connectors, make_event, docs_repo: GitRepo) -> None:
    event_id = make_event(files=CODE_CHANGE)
    resolve(db, config, connectors, event_id, FakeModel())
    docs_repo.commit("Retries", {"guide/retries.md": RETRIES})
    payload = named(db, event_id, "guide/retries.md")
    model = FakeModel(affected={"Retry delay"})
    resolve_named(db, config, connectors, payload, model)
    _, candidates, _, jobs = stored(db, event_id)

    [request] = model.requests
    assert "f1" in request[-1]
    [retries] = [c for c in candidates if c.document_path == "guide/retries.md"]
    assert (retries.section_id, retries.found_by, retries.selected) == ("#Retry delay", ["reviewer"], True)
    assert jobs[-1].payload["document_path"] == "guide/retries.md"
