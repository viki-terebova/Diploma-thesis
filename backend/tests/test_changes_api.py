"""API of the change history.

Requirements checked here (the part that exists after steps 1-3):
- `GET /api/changes` lists change events, newest first, with the repository, versions, outcome, and
  reason; it filters by repository and outcome;
- `GET /api/changes/{code}` returns the versions L and X, the link to the commit X when the source has a
  `commit_url` pattern (otherwise null), the changed files, the masked description, whether the history
  diverged or the change was replayed, the masked key changes with their key path in text form, and the
  masked file changes with their diff, blocks, and snippets;
- `GET /api/triggers` lists triggers with their result and reason, filtered by repository and result;
- an unknown change is 404 in the error form of section 9.1;
- only masked values are returned.

From step 4 on:
- the list gives the number of key changes and of proposals of every change;
- the detail adds the triggers of the change, the candidates with their heading, the ways they were
  found, and the decision of the model with its reason, the document results, the proposals, the jobs
  of the change (by its event, its triggers, or its proposals; not those of other changes) with state,
  attempts, and last error, the stored model requests with their parts, answer, and tokens, and the
  derived process.

Links to the source of truth:
- the detail links the commits L and X, the comparison L -> X, every changed file and the file of every
  key change and every file change at X, and every trigger's version, from the patterns of the source;
- a candidate links its document at the version that was indexed, from the patterns of its documentation
  target, and the catalog at X when the catalog linked it; `document_links` names the link of every
  indexed document of the change; a document that is not in the index has no link;
- without a pattern there is no link.

The list of the side bar:
- every change in the list has the first line of its description and the status of every document in
  the line (done, waiting, failed, by hand);
- `GET /api/changes/counts` gives the number of changes of every outcome and those still in progress,
  filtered by repository; `outcome=in_progress` lists those without an outcome.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.api.app import create_app
from ariadne_doc_assistant.configuration import AriadneConfig, ModelConfig, SourceConfig, TargetConfig
from ariadne_doc_assistant.storage.enums import (
    ChangeOutcome,
    DocumentOutcome,
    JobState,
    JobType,
    KeyChangeType,
    ProposalState,
    TriggerResult,
)
from ariadne_doc_assistant.storage.models import (
    Candidate,
    ChangeEvent,
    DocumentationTarget,
    DocumentResult,
    FileChange,
    Job,
    KeyChange,
    ModelRequest,
    Proposal,
    SectionIndex,
    SourceRepository,
    Trigger,
)

A, B, C = "a" * 40, "b" * 40, "c" * 40


@pytest.fixture
def config(tmp_path: Path) -> AriadneConfig:
    return AriadneConfig(
        clones_dir=tmp_path,
        sources=[
            SourceConfig(name="payment-config", url="u", branch="main", watched_files=["config/*.yaml"],
                         commit_url="https://git.example.com/pc/-/commit/{commit}",
                         file_url="https://git.example.com/pc/-/blob/{commit}/{path}",
                         compare_url="https://git.example.com/pc/-/compare/{from}...{to}"),
            SourceConfig(name="shipping-config", url="u", branch="main", watched_files=["*.yaml"]),
        ],
        documentation_targets=[
            TargetConfig(name="customer-docs", url="u", branch="main",
                         commit_url="https://git.example.com/docs/-/commit/{commit}",
                         file_url="https://git.example.com/docs/-/blob/{commit}/{path}"),
        ],
        default_team="team-docs",
        models=[ModelConfig(name="m")],
    )


@pytest.fixture
def client(config, db: sessionmaker[Session]) -> TestClient:
    return TestClient(create_app(config, db))


@pytest.fixture
def stored(client, db: sessionmaker[Session]) -> dict:
    with db.begin() as session:
        payment = session.query(SourceRepository).filter_by(name="payment-config").one()
        shipping = session.query(SourceRepository).filter_by(name="shipping-config").one()
        first = ChangeEvent(source_repository_id=payment.id, version_before=A, version_after=B,
                            changed_files=["config/payment.yaml"], description_masked="Raise the limit",
                            file_notes=[{"file": "config/db.yaml", "kind": "could_not_be_read",
                                         "detail": "config/db.yaml: cannot be parsed as YAML at line 2, column 13"}],
                            outcome=None)
        second = ChangeEvent(source_repository_id=shipping.id, version_before=B, version_after=C,
                             changed_files=["a.yaml"], description_masked="Reformat",
                             outcome=ChangeOutcome.NO_KEY_CHANGE.value, diverged=True)
        session.add_all([first, second])
        session.flush()
        session.add_all([
            KeyChange(change_event_id=first.id, position=0, file="config/payment.yaml",
                      key_path=["payment", "timeout_seconds"], type=KeyChangeType.MODIFIED.value,
                      old_value_masked="30", new_value_masked="60", comment_masked="Seconds to pay"),
            KeyChange(change_event_id=first.id, position=1, file="config/payment.yaml",
                      key_path=["db", "password"], type=KeyChangeType.MODIFIED.value,
                      old_value_masked="***", new_value_masked="***", masked=True),
            Trigger(source_repository_id=payment.id, version=B, result=TriggerResult.PROCESSED.value,
                    change_event_id=first.id),
            Trigger(source_repository_id=payment.id, version=A, result=TriggerResult.FAILED.value,
                    reason=".ariadne/catalog.yaml: unknown field"),
        ])
        return {"first": first.id, "second": second.id, "first_code": first.code, "second_code": second.code}


def test_the_change_history_lists_events_newest_first(client: TestClient, stored: dict) -> None:
    response = client.get("/api/changes")
    assert response.status_code == 200
    items = response.json()
    assert [uuid.UUID(i["id"]) for i in items] == [stored["second"], stored["first"]]
    assert items[0]["repository"] == "shipping-config"
    assert items[0]["outcome"] == "no_key_change"
    assert items[1]["outcome"] is None  # still being processed
    assert {"version_before", "version_after", "created_at", "outcome_reason"} <= set(items[0])


def test_the_change_history_is_filtered(client: TestClient, stored: dict) -> None:
    assert [uuid.UUID(i["id"]) for i in client.get("/api/changes?repository=payment-config").json()] == [stored["first"]]
    assert [uuid.UUID(i["id"]) for i in client.get("/api/changes?outcome=no_key_change").json()] == [stored["second"]]
    assert client.get("/api/changes?outcome=nonsense").status_code == 400


def test_the_detail_of_a_change(client: TestClient, stored: dict) -> None:
    detail = client.get(f"/api/changes/{stored['first_code']}").json()
    assert detail["repository"] == "payment-config"
    assert (detail["version_before"], detail["version_after"]) == (A, B)
    assert detail["commit_link"] == f"https://git.example.com/pc/-/commit/{B}"
    assert detail["changed_files"] == ["config/payment.yaml"]
    assert detail["file_notes"] == [{"file": "config/db.yaml", "kind": "could_not_be_read",
                                     "detail": "config/db.yaml: cannot be parsed as YAML at line 2, column 13"}]
    assert detail["description"] == "Raise the limit"
    assert (detail["diverged"], detail["replay"]) == (False, False)
    assert detail["key_changes"] == [
        {"file": "config/payment.yaml", "key": "payment.timeout_seconds", "key_path": ["payment", "timeout_seconds"],
         "type": "modified", "old_value": "30", "new_value": "60", "comment": "Seconds to pay", "masked": False,
         "file_link": f"https://git.example.com/pc/-/blob/{B}/config/payment.yaml"},
        {"file": "config/payment.yaml", "key": "db.password", "key_path": ["db", "password"],
         "type": "modified", "old_value": "***", "new_value": "***", "comment": None, "masked": True,
         "file_link": f"https://git.example.com/pc/-/blob/{B}/config/payment.yaml"},
    ]


def test_the_detail_has_the_masked_file_changes_with_their_link(client: TestClient, stored: dict, db) -> None:
    diff = "@@ -1,2 +1,2 @@\n def pay():\n-    return post(token='***')\n+    return post(token='***', retries=3)\n"
    block = {"name": "pay", "before": "def pay():\n    return post(token='***')",
             "after": "def pay():\n    return post(token='***', retries=3)"}
    snippet = {"file": "src/checkout.py", "line": 12, "text": "pay()"}
    with db.begin() as session:
        session.add(FileChange(change_event_id=stored["first"], position=0, file="src/pay.py", diff_masked=diff,
                               blocks_masked=[block], snippets_masked=[snippet]))
    detail = client.get(f"/api/changes/{stored['first_code']}").json()
    assert detail["file_changes"] == [
        {"file": "src/pay.py", "diff": diff, "blocks": [block], "snippets": [snippet],
         "file_link": f"https://git.example.com/pc/-/blob/{B}/src/pay.py"},
    ]


def test_a_file_change_without_a_file_url_has_no_link(client: TestClient, stored: dict, db) -> None:
    with db.begin() as session:
        session.add(FileChange(change_event_id=stored["second"], position=0, file="a.yaml", diff_masked="-a\n+b\n",
                               blocks_masked=[], snippets_masked=[]))
    [change] = client.get(f"/api/changes/{stored['second_code']}").json()["file_changes"]
    assert change["file_link"] is None


def test_a_source_without_a_commit_url_has_no_link(client: TestClient, stored: dict) -> None:
    detail = client.get(f"/api/changes/{stored['second_code']}").json()
    assert detail["commit_link"] is None
    assert (detail["before_link"], detail["compare_link"], detail["changed_file_links"]) == (None, None, {})
    assert detail["diverged"] is True


def test_the_detail_links_the_exact_commits_and_files(client: TestClient, stored: dict) -> None:
    detail = client.get(f"/api/changes/{stored['first_code']}").json()
    assert detail["before_link"] == f"https://git.example.com/pc/-/commit/{A}"
    assert detail["commit_link"] == f"https://git.example.com/pc/-/commit/{B}"
    assert detail["compare_link"] == f"https://git.example.com/pc/-/compare/{A}...{B}"
    assert detail["changed_file_links"] == {"config/payment.yaml": f"https://git.example.com/pc/-/blob/{B}/config/payment.yaml"}
    assert [k["file_link"] for k in detail["key_changes"]] == [f"https://git.example.com/pc/-/blob/{B}/config/payment.yaml"] * 2


def test_triggers_link_their_version(client: TestClient, stored: dict) -> None:
    detail = client.get(f"/api/changes/{stored['first_code']}").json()
    assert [t["commit_link"] for t in detail["triggers"]] == [f"https://git.example.com/pc/-/commit/{B}"]
    [failed] = client.get("/api/triggers?result=failed").json()
    assert failed["commit_link"] == f"https://git.example.com/pc/-/commit/{A}"


def test_an_unknown_change_is_404(client: TestClient, stored: dict) -> None:
    response = client.get("/api/changes/ARI-C999999")
    assert response.status_code == 404
    assert response.json()["error"] == "not_found"


def test_triggers_are_listed_with_their_result(client: TestClient, stored: dict) -> None:
    items = client.get("/api/triggers?result=failed").json()
    assert len(items) == 1
    assert items[0]["repository"] == "payment-config"
    assert items[0]["reason"] == ".ariadne/catalog.yaml: unknown field"
    assert items[0]["change_code"] is None
    assert len(client.get("/api/triggers?repository=payment-config").json()) == 2


# --- from step 4 on ----------------------------------------------------------------------------


@pytest.fixture
def processed(stored: dict, db: sessionmaker[Session]) -> dict:
    with db.begin() as session:
        first = session.get(ChangeEvent, stored["first"])
        first.outcome = ChangeOutcome.DOCUMENTS_PROCESSED.value
        trigger = session.query(Trigger).filter_by(change_event_id=first.id).one()
        target = session.query(DocumentationTarget).filter_by(name="customer-docs").one()
        target.index_version = C
        session.add(SectionIndex(target_id=target.id, path="guide/payments.md", section_id="#Payment time limit",
                                 heading="Payment time limit", level=2, text="Unpaid orders are cancelled after 30 s.",
                                 file_version=C))
        proposal = Proposal(target="customer-docs", document_path="guide/payments.md", owner_team="team-a",
                            state=ProposalState.READY_FOR_REVIEW.value)
        session.add(proposal)
        session.flush()
        jobs = [
            Job(type=JobType.PROCESS_TRIGGER.value, state=JobState.DONE.value, attempts=1,
                payload={"trigger_id": str(trigger.id)}),
            Job(type=JobType.RESOLVE_CHANGE.value, state=JobState.DONE.value, attempts=2,
                last_error="model unavailable", payload={"change_event_id": str(first.id)}),
            Job(type=JobType.PREPARE_PROPOSAL.value, state=JobState.DONE.value, attempts=1,
                payload={"change_event_id": str(first.id), "target": "customer-docs",
                         "document_path": "guide/payments.md", "new_section": False}),
            Job(type=JobType.WRITE_PROPOSAL.value, state=JobState.WAITING.value, payload={"proposal_id": str(proposal.id)}),
            Job(type=JobType.RESOLVE_CHANGE.value, state=JobState.DONE.value,
                payload={"change_event_id": str(stored["second"])}),
        ]
        session.add_all(jobs)
        session.flush()
        session.add_all([
            Candidate(change_event_id=first.id, target="customer-docs", document_path="guide/payments.md",
                      section_id="#Payment time limit", rank=0.5, found_by=["catalog", "search"], selected=True,
                      reason="States 30 seconds."),
            Candidate(change_event_id=first.id, target="customer-docs", document_path="guide/old.md",
                      section_id="#Gone", rank=0.1, found_by=["search"], selected=False, reason="Unrelated."),
            DocumentResult(change_event_id=first.id, target="customer-docs", document_path="guide/payments.md",
                           outcome=DocumentOutcome.PROPOSAL.value, proposal_id=proposal.id),
            ModelRequest(job_id=jobs[1].id, change_event_id=first.id, purpose="select_sections", model="m",
                         settings={"temperature": 0}, request={"parts": ["instructions", "candidates", "change"]},
                         response={"text": '{"candidates": []}'}, validation_error="c1 has no decision",
                         input_tokens=900, cached_input_tokens=800, output_tokens=40),
        ])
        return {**stored, "jobs": [j.id for j in jobs], "proposal": proposal.id, "proposal_code": proposal.code,
                "trigger": trigger.id}


def test_the_list_counts_key_changes_and_proposals(client: TestClient, processed: dict) -> None:
    items = {uuid.UUID(i["id"]): i for i in client.get("/api/changes").json()}
    assert (items[processed["first"]]["key_change_count"], items[processed["first"]]["proposal_count"]) == (2, 1)
    assert (items[processed["second"]]["key_change_count"], items[processed["second"]]["proposal_count"]) == (0, 0)


def test_the_detail_has_the_triggers_and_candidates(client: TestClient, processed: dict) -> None:
    detail = client.get(f"/api/changes/{processed['first_code']}").json()
    assert [(uuid.UUID(t["id"]), t["version"], t["result"], t["change_code"]) for t in detail["triggers"]] == [
        (processed["trigger"], B, "processed", processed["first_code"])]
    assert [
        (c["target"], c["document_path"], c["section_id"], c["heading"], c["found_by"], c["selected"], c["reason"])
        for c in detail["candidates"]
    ] == [
        ("customer-docs", "guide/payments.md", "#Payment time limit", "Payment time limit", ["catalog", "search"],
         True, "States 30 seconds."),
        ("customer-docs", "guide/old.md", "#Gone", None, ["search"], False, "Unrelated."),
    ]


def test_the_detail_has_the_document_results_and_proposals(client: TestClient, processed: dict) -> None:
    detail = client.get(f"/api/changes/{processed['first_code']}").json()
    assert [(r["target"], r["document_path"], r["outcome"], r["proposal_code"]) for r in detail["document_results"]] == [
        ("customer-docs", "guide/payments.md", "proposal", processed["proposal_code"]),
    ]
    assert [(p["code"], p["state"], p["owner_team"]) for p in detail["proposals"]] == [
        (processed["proposal_code"], "ready_for_review", "team-a"),
    ]


def test_the_detail_has_the_jobs_of_the_change_only(client: TestClient, processed: dict) -> None:
    detail = client.get(f"/api/changes/{processed['first_code']}").json()
    assert [uuid.UUID(j["id"]) for j in detail["jobs"]] == processed["jobs"][:4]
    resolve = detail["jobs"][1]
    assert (resolve["type"], resolve["state"], resolve["attempts"], resolve["last_error"]) == (
        "resolve_change", "done", 2, "model unavailable")
    assert {"max_attempts", "created_at", "started_at", "finished_at"} <= set(resolve)


def test_the_detail_has_the_model_requests(client: TestClient, processed: dict) -> None:
    [request] = client.get(f"/api/changes/{processed['first_code']}").json()["model_requests"]
    assert uuid.UUID(request["job_id"]) == processed["jobs"][1]
    assert (request["purpose"], request["model"], request["settings"]) == ("select_sections", "m", {"temperature": 0})
    assert request["parts"] == ["instructions", "candidates", "change"]
    assert request["answer"] == '{"candidates": []}'
    assert request["validation_error"] == "c1 has no decision"
    assert (request["input_tokens"], request["cached_input_tokens"], request["output_tokens"]) == (900, 800, 40)


def test_the_detail_has_the_process(client: TestClient, processed: dict) -> None:
    process = client.get(f"/api/changes/{processed['first_code']}").json()["process"]
    assert [s["status"] for s in process["trunk"]] == ["done"] * 4
    [branch] = process["branches"]
    assert (branch["document_path"], branch["proposal_code"]) == ("guide/payments.md", processed["proposal_code"])
    review = branch["steps"][4]
    assert (review["name"], review["status"], review["waiting_for"], review["team"]) == (
        "review", "waiting", "review", "team-a")
    assert process["active"] is False


def test_a_change_before_step_4_has_an_empty_detail_of_step_4(client: TestClient, stored: dict) -> None:
    detail = client.get(f"/api/changes/{stored['first_code']}").json()
    assert (detail["candidates"], detail["document_results"], detail["proposals"], detail["model_requests"]) == (
        [], [], [], [])
    assert detail["process"]["trunk"][3]["status"] == "not_yet"


def test_candidates_link_their_document_at_the_indexed_version_and_the_catalog(client: TestClient, processed: dict) -> None:
    detail = client.get(f"/api/changes/{processed['first_code']}").json()
    linked, unindexed = detail["candidates"]
    assert linked["document_link"] == f"https://git.example.com/docs/-/blob/{C}/guide/payments.md"
    assert linked["catalog_link"] == f"https://git.example.com/pc/-/blob/{B}/.ariadne/catalog.yaml"
    assert unindexed["document_link"] is None
    assert unindexed["catalog_link"] is None
    assert detail["document_links"] == {
        "customer-docs:guide/payments.md": f"https://git.example.com/docs/-/blob/{C}/guide/payments.md"}


# --- the list of the side bar ------------------------------------------------------


def test_the_list_shows_the_status_of_every_document(client: TestClient, processed: dict, db) -> None:
    with db.begin() as session:
        session.add(DocumentResult(change_event_id=processed["first"], target="customer-docs", document_path="faq.md",
                                   outcome=DocumentOutcome.UNPROCESSED.value, reason="looks like a secret",
                                   reason_kind="by_hand"))
    items = {uuid.UUID(i["id"]): i for i in client.get("/api/changes").json()}
    assert [(d["document_path"], d["status"]) for d in items[processed["first"]]["documents"]] == [
        ("guide/payments.md", "waiting"), ("faq.md", "by_hand")]
    assert items[processed["second"]]["documents"] == []


def test_the_list_has_the_first_line_of_the_description(client: TestClient, db, stored: dict) -> None:
    with db.begin() as session:
        session.get(ChangeEvent, stored["first"]).description_masked = "Raise the limit\n\nBecause customers asked."
    items = {uuid.UUID(i["id"]): i for i in client.get("/api/changes").json()}
    assert items[stored["first"]]["title"] == "Raise the limit"


def test_the_counts_name_every_outcome_and_in_progress(client: TestClient, stored: dict) -> None:
    response = client.get("/api/changes/counts")
    assert response.status_code == 200
    counts = response.json()
    assert set(counts) == {o.value for o in ChangeOutcome} | {"in_progress"}
    assert (counts["in_progress"], counts["no_key_change"], counts["unprocessed"]) == (1, 1, 0)
    assert client.get("/api/changes/counts?repository=payment-config").json()["no_key_change"] == 0


def test_changes_in_progress_can_be_listed(client: TestClient, stored: dict) -> None:
    assert [uuid.UUID(i["id"]) for i in client.get("/api/changes?outcome=in_progress").json()] == [stored["first"]]
