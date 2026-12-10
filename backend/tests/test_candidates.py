"""Candidate sections, points 2 and 3 of step 4.

Requirements checked here, with a real PostgreSQL:
- search terms by the kind of key change:
  modified and removed: the whole key path, its last part, the old value;
  added: the parts of the parent path, the new value;
  description changed and order changed: the whole key path and its last part;
- a masked value is never searched; a value shorter than three characters only together with the last key part;
  only scalar values are searched (strings, numbers, booleans), not lists, maps or null;
- a part of a list item identified by a field counts by its value; a list position does not count;
- full-text search with the `simple` configuration, ranked by `ts_rank_cd`; at most K results per key change;
- in documents linked by the catalog to a changed key, sections are searched the same way inside the
  document, are marked `catalog`, and do not count towards K; a link limited to a file applies only to that file;
- candidates of all key changes are merged: one per section, all the ways it was found, the best rank;
- only the configured documentation targets are searched; links to other targets are ignored;
- each wording of the model finds the sections that contain all its words, in all configured targets,
  with its own limit; such sections are marked `expansion` and keep the wordings that found them;
- in a document named by a reviewer, the same wordings are searched only inside that document, with
  their own limit; such sections are marked `reviewer` and `expansion`;
- a file change of a file without key changes is searched by its changed names and the names of its
  changed functions and classes, at most K results, marked `search`; a name in snake case or camel case also
  finds its words; a file with key changes is searched by its key changes only; in a document named by a
  reviewer, the names are searched only inside that document.
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from ariadne_doc_assistant.catalog import DocumentRef, Functionality, KeyRef, Product, SourceCatalog
from ariadne_doc_assistant.storage.models import DocumentationTarget, FileChange, KeyChange, SectionIndex
from ariadne_doc_assistant.workflow.candidates import find_candidates, find_in_document, search_terms

V = "0" * 40


def change(path, type_="modified", old=None, new=None, file="config/payment.yaml") -> KeyChange:
    return KeyChange(file=file, key_path=path, type=type_, old_value_masked=old, new_value_masked=new, position=0)


# --- search terms ------------------------------------------------------------------------------


def test_terms_of_a_modified_key() -> None:
    terms = search_terms(change(["database", "host"], old='"db1.internal"', new='"db2.internal"'))
    assert terms == [("database.host",), ("host",), ("db1.internal",)]


def test_terms_of_a_removed_key() -> None:
    terms = search_terms(change(["payment", "currency"], "removed", old='"EUR"'))
    assert terms == [("payment.currency",), ("currency",), ("EUR",)]


def test_terms_of_an_added_key() -> None:
    terms = search_terms(change(["payment", "limits", "max_amount"], "added", new="5000"))
    assert terms == [("payment",), ("limits",), ("5000",)]


@pytest.mark.parametrize("type_", ["description_changed", "order_changed"])
def test_terms_without_values(type_) -> None:
    terms = search_terms(change(["payment", "timeout_seconds"], type_, old="30", new="30"))
    assert terms == [("payment.timeout_seconds",), ("timeout_seconds",)]


def test_a_masked_value_is_never_searched() -> None:
    assert search_terms(change(["database", "password"], old="***", new="***")) == [
        ("database.password",), ("password",),
    ]
    assert search_terms(change(["database", "url"], old='"postgres://u:***@db1"')) == [("database.url",), ("url",)]


def test_a_short_value_is_searched_only_with_the_last_key_part() -> None:
    assert search_terms(change(["payment", "timeout_seconds"], old="30", new="60")) == [
        ("payment.timeout_seconds",), ("timeout_seconds",), ("30", "timeout_seconds"),
    ]


@pytest.mark.parametrize(("value", "expected"), [
    ("true", ("true",)), ("12.5", ("12.5",)), ('"a b c"', ("a b c",)),
    ("null", None), ("[1, 2, 3]", None), ('{"a": 1}', None), ('""', None),
])
def test_only_scalar_values_are_searched(value, expected) -> None:
    terms = search_terms(change(["service", "setting"], old=value))
    assert terms[:2] == [("service.setting",), ("setting",)]
    assert (terms[2] if len(terms) > 2 else None) == expected


def test_list_items_count_by_their_identifier_not_their_position() -> None:
    assert search_terms(change(["env", {"name": "PAYMENT_MODE"}, "value"], old='"live"')) == [
        ('env[name=PAYMENT_MODE].value',), ("value",), ("live",),
    ]
    assert search_terms(change(["hosts", 2], "added", new='"db3.internal"')) == [("hosts",), ("db3.internal",)]
    assert search_terms(change(["hosts", 2], old='"db3.internal"')) == [("hosts[2]",), ("hosts",), ("db3.internal",)]


# --- search over the index ---------------------------------------------------------------------


@pytest.fixture
def index(session: Session):
    targets = {}

    def add(target: str, path: str, section_id: str, text: str, heading: str | None = None) -> None:
        if target not in targets:
            row = DocumentationTarget(name=target, branch="main", index_version=V)
            session.add(row)
            session.flush()
            targets[target] = row
        session.add(SectionIndex(target_id=targets[target].id, path=path, section_id=section_id,
                                 heading=heading or section_id.lstrip("#"), level=2, text=text, file_version=V))
        session.flush()

    return add


def found(result) -> dict[tuple[str, str, str], list[str]]:
    return {(c.target, c.path, c.section_id): c.found_by for c in result.candidates}


def test_search_finds_sections_by_key_and_old_value(session: Session, index) -> None:
    index("docs", "ops.md", "#Database", "Connect to `database.host` (db1.internal).")
    index("docs", "hosts.md", "#Hosts", "The primary host is db1.internal.")
    index("docs", "new.md", "#New", "From now on use db2.internal.")  # only the new value
    index("docs", "other.md", "#Other", "Nothing related.")
    result = find_candidates(session, [change(["database", "host"], old='"db1.internal"', new='"db2.internal"')],
                             SourceCatalog(), ["docs"], limit=20)
    assert found(result) == {("docs", "ops.md", "#Database"): ["search"], ("docs", "hosts.md", "#Hosts"): ["search"]}


def test_short_value_matches_only_next_to_its_key(session: Session, index) -> None:
    index("docs", "a.md", "#Limit", "Set timeout_seconds to 30.")
    index("docs", "b.md", "#Refunds", "Refunds take 30 days.")
    result = find_candidates(session, [change(["payment", "timeout_seconds"], old="30", new="60")],
                             SourceCatalog(), ["docs"], limit=20)
    assert set(found(result)) == {("docs", "a.md", "#Limit")}


def test_at_most_k_results_per_key_change_best_first(session: Session, index) -> None:
    index("docs", "a.md", "#One", "db1.internal")
    index("docs", "b.md", "#Two", "database.host database.host db1.internal host")
    index("docs", "c.md", "#Three", "database.host db1.internal")
    result = find_candidates(session, [change(["database", "host"], old='"db1.internal"')],
                             SourceCatalog(), ["docs"], limit=2)
    assert [(c.path, c.section_id) for c in result.candidates] == [("b.md", "#Two"), ("c.md", "#Three")]
    assert result.candidates[0].rank >= result.candidates[1].rank > 0


def catalog_linking(path, document="docs:guide/payments.md", file=None) -> SourceCatalog:
    target, _, doc_path = document.partition(":")
    return SourceCatalog(products=[Product(name="Payments", functionalities=[Functionality(
        name="Payment time limit",
        keys=[KeyRef(key_path=path, file=file)],
        documents=[DocumentRef(target=target, path=doc_path)],
    )])])


def test_linked_document_is_searched_inside_and_does_not_count_towards_k(session: Session, index) -> None:
    index("docs", "elsewhere.md", "#Best", "timeout_seconds timeout_seconds payment.timeout_seconds")
    index("docs", "guide/payments.md", "#Payment time limit", "Orders are cancelled after timeout_seconds.")
    index("docs", "guide/payments.md", "#Refunds", "Refunds take 30 days.")
    key = ["payment", "timeout_seconds"]
    result = find_candidates(session, [change(key, old="30", new="60")], catalog_linking(key),
                             ["docs"], limit=1)
    assert found(result) == {
        ("docs", "elsewhere.md", "#Best"): ["search"],
        ("docs", "guide/payments.md", "#Payment time limit"): ["catalog"],
    }
    assert result.linked_documents == {("docs", "guide/payments.md")}


def test_a_section_found_both_ways_has_both(session: Session, index) -> None:
    index("docs", "guide/payments.md", "#Payment time limit", "timeout_seconds is 30.")
    key = ["payment", "timeout_seconds"]
    result = find_candidates(session, [change(key, old="30", new="60")], catalog_linking(key),
                             ["docs"], limit=20)
    assert found(result) == {("docs", "guide/payments.md", "#Payment time limit"): ["catalog", "search"]}


def test_a_link_limited_to_a_file_applies_only_to_that_file(session: Session, index) -> None:
    index("docs", "guide/payments.md", "#Limit", "Unrelated words only.")
    key = ["payment", "timeout_seconds"]
    catalog = catalog_linking(key, file="config/payment.yaml")
    other_file = find_candidates(session, [change(key, old="30", file="config/other.yaml")], catalog,
                                 ["docs"], limit=20)
    assert other_file.linked_documents == set()
    same_file = find_candidates(session, [change(key, old="30", file="config/payment.yaml")], catalog,
                                ["docs"], limit=20)
    assert same_file.linked_documents == {("docs", "guide/payments.md")}


def test_candidates_of_all_changes_are_merged(session: Session, index) -> None:
    index("docs", "ops.md", "#Database", "database.host and database.port, database.port, port 5432")
    changes = [change(["database", "host"], old='"db1.internal"'), change(["database", "port"], old="5432")]
    result = find_candidates(session, changes, SourceCatalog(), ["docs"], limit=20)
    assert len(result.candidates) == 1
    ranks = [find_candidates(session, [c], SourceCatalog(), ["docs"], limit=20).candidates[0].rank for c in changes]
    assert ranks[0] != ranks[1]
    assert result.candidates[0].rank == max(ranks)
    reversed_order = find_candidates(session, changes[::-1], SourceCatalog(), ["docs"], limit=20)
    assert reversed_order.candidates[0].rank == max(ranks)


def test_only_configured_targets_are_searched(session: Session, index) -> None:
    index("docs", "a.md", "#A", "database.host")
    index("removed-target", "a.md", "#A", "database.host")
    key = ["database", "host"]
    result = find_candidates(session, [change(key, old='"x1.internal"')],
                             catalog_linking(key, document="removed-target:a.md"), ["docs"], limit=20)
    assert set(found(result)) == {("docs", "a.md", "#A")}
    assert result.linked_documents == set()


def test_a_candidate_carries_its_heading_and_text(session: Session, index) -> None:
    index("docs", "ops.md", "#Database", "Connect to database.host.", heading="Database")
    candidate = find_candidates(session, [change(["database", "host"], old='"x"')], SourceCatalog(),
                                ["docs"], limit=20).candidates[0]
    assert (candidate.heading, candidate.text) == ("Database", "Connect to database.host.")


# --- wordings of the model --------------------------------------------------------------

TIMEOUT = change(["payment", "timeout_seconds"], old="30", new="60")


def test_a_wording_finds_a_section_with_all_its_words(session: Session, index) -> None:
    index("docs", "faq.md", "#Waiting", "You can wait a little before you pay.")
    index("docs", "other.md", "#Other", "Wait here.")
    result = find_candidates(session, [TIMEOUT], SourceCatalog(), ["docs"], limit=20,
                             wordings=["wait before pay"], wording_limit=5)
    assert found(result) == {("docs", "faq.md", "#Waiting"): ["expansion"]}
    assert result.candidates[0].wordings == ["wait before pay"]
    assert result.candidates[0].rank > 0


def test_wordings_have_their_own_limit(session: Session, index) -> None:
    index("docs", "a.md", "#Limit", "timeout_seconds payment.timeout_seconds")
    index("docs", "b.md", "#Also", "timeout_seconds")
    index("docs", "faq.md", "#Waiting", "You can wait before you pay.")
    index("docs", "faq.md", "#Later", "Wait before you pay.")
    result = find_candidates(session, [TIMEOUT], SourceCatalog(), ["docs"], limit=1,
                             wordings=["wait before pay"], wording_limit=1)
    ways = found(result)
    assert [key for key, way in ways.items() if way == ["search"]] == [("docs", "a.md", "#Limit")]
    assert [key[1] for key, way in ways.items() if way == ["expansion"]] == ["faq.md"]


def test_a_section_found_by_the_terms_and_by_wordings_has_both(session: Session, index) -> None:
    index("docs", "a.md", "#Limit", "Wait before you pay: timeout_seconds.")
    result = find_candidates(session, [TIMEOUT], SourceCatalog(), ["docs"], limit=20,
                             wordings=["wait before pay", "pay timeout_seconds"], wording_limit=5)
    [candidate] = result.candidates
    assert candidate.found_by == ["search", "expansion"]
    assert candidate.wordings == ["wait before pay", "pay timeout_seconds"]


def test_wordings_search_only_the_configured_targets(session: Session, index) -> None:
    index("removed-target", "faq.md", "#Waiting", "Wait before you pay.")
    result = find_candidates(session, [TIMEOUT], SourceCatalog(), ["docs"], limit=20,
                             wordings=["wait before pay"], wording_limit=5)
    assert result.candidates == []


def test_without_wordings_the_search_is_as_before(session: Session, index) -> None:
    index("docs", "a.md", "#Limit", "timeout_seconds")
    index("docs", "faq.md", "#Waiting", "Wait before you pay.")
    result = find_candidates(session, [TIMEOUT], SourceCatalog(), ["docs"], limit=20)
    assert found(result) == {("docs", "a.md", "#Limit"): ["search"]}
    assert result.candidates[0].wordings == []


def test_wordings_search_only_inside_a_document_named_by_the_reviewer(session: Session, index) -> None:
    index("docs", "faq.md", "#Waiting", "You can wait a little before you pay.")
    index("docs", "faq.md", "#Delivery", "Parcels arrive in two days.")
    index("docs", "other.md", "#Waiting", "Wait before you pay.")
    result = find_in_document(session, [TIMEOUT], ("docs", "faq.md"), limit=20,
                              wordings=["wait before pay"], wording_limit=5)
    assert [(c.path, c.section_id, c.found_by, c.wordings) for c in result] == [
        ("faq.md", "#Waiting", ["reviewer", "expansion"], ["wait before pay"])]


def test_wordings_in_a_named_document_have_their_own_limit(session: Session, index) -> None:
    index("docs", "faq.md", "#Limit", "timeout_seconds")
    index("docs", "faq.md", "#Waiting", "You can wait before you pay.")
    index("docs", "faq.md", "#Later", "Wait before you pay.")
    result = find_in_document(session, [TIMEOUT], ("docs", "faq.md"), limit=20,
                              wordings=["wait before pay"], wording_limit=1)
    assert len([c for c in result if c.wordings]) == 1
    assert ("faq.md", "#Limit") in {(c.path, c.section_id) for c in result}


# --- file changes -----------------------------------------------------------------------


def file_change(file, removed, added, names) -> FileChange:
    diff = f"--- a/{file}\n+++ b/{file}\n@@ -1 +1 @@\n-{removed}\n+{added}"
    blocks = [{"name": "lines 1-1", "before": removed, "after": added}]
    return FileChange(file=file, diff_masked=diff, blocks_masked=blocks, snippets_masked=[], names_masked=names,
                      position=0)


CODE = file_change("src/pay/limits.py", "    base = 2", "    base = 5", names=["base", "retry_delay"])


def test_a_file_change_is_searched_by_its_stored_names_only(session: Session, index) -> None:
    index("docs", "retries.md", "#Retries", "The retry delay grows with every attempt.")
    index("docs", "network.md", "#Network", "The network timeout is fixed.")
    change_ = file_change("src/pay/limits.py", "    timeout = 2", "    timeout = 5", names=["retry_delay"])
    result = find_candidates(session, [], SourceCatalog(), ["docs"], limit=20, file_changes=[change_])
    assert set(found(result)) == {("docs", "retries.md", "#Retries")}


def test_a_changed_function_finds_the_sections_that_name_it(session: Session, index) -> None:
    index("docs", "retries.md", "#Retries", "The retry delay grows with every attempt.")
    index("docs", "other.md", "#Other", "Nothing related.")
    result = find_candidates(session, [], SourceCatalog(), ["docs"], limit=20, file_changes=[CODE])
    assert found(result) == {("docs", "retries.md", "#Retries"): ["search"]}


def test_a_changed_name_in_camel_case_finds_its_words(session: Session, index) -> None:
    index("docs", "pay.md", "#Paying", "Every checkout calls send payment request.")
    index("docs", "other.md", "#Other", "A request for payment is sent once.")
    change_ = file_change("src/pay/client.py", "    sendPaymentRequest()", "    sendPaymentRequest(3)",
                          names=["sendPaymentRequest"])
    result = find_candidates(session, [], SourceCatalog(), ["docs"], limit=20, file_changes=[change_])
    assert set(found(result)) == {("docs", "pay.md", "#Paying")}


def test_at_most_k_results_per_file_change(session: Session, index) -> None:
    for name in ("a", "b", "c"):
        index("docs", f"{name}.md", "#Retries", "retry delay")
    result = find_candidates(session, [], SourceCatalog(), ["docs"], limit=2, file_changes=[CODE])
    assert len(result.candidates) == 2


def test_a_file_with_key_changes_is_searched_by_its_key_changes_only(session: Session, index) -> None:
    index("docs", "limits.md", "#Limit", "Set timeout_seconds to 30.")
    index("docs", "payment.md", "#Payment", "The payment section of the configuration.")
    config = file_change("config/payment.yaml", "  timeout_seconds: 30", "  timeout_seconds: 60",
                         names=["timeout_seconds", "payment"])
    config.diff_masked = ("--- a/config/payment.yaml\n+++ b/config/payment.yaml\n@@ -1,2 +1,2 @@\n payment:\n"
                          "-  timeout_seconds: 30\n+  timeout_seconds: 60\n+  # payment")
    result = find_candidates(session, [TIMEOUT], SourceCatalog(), ["docs"], limit=20, file_changes=[config])
    assert set(found(result)) == {("docs", "limits.md", "#Limit")}


def test_names_of_a_file_change_are_searched_only_inside_a_named_document(session: Session, index) -> None:
    index("docs", "faq.md", "#Retries", "A failed payment is tried again after a retry delay.")
    index("docs", "faq.md", "#Delivery", "Parcels arrive in two days.")
    index("docs", "other.md", "#Retries", "retry delay")
    result = find_in_document(session, [], ("docs", "faq.md"), limit=20, file_changes=[CODE])
    assert [(c.path, c.section_id, c.found_by) for c in result] == [("faq.md", "#Retries", ["reviewer"])]
