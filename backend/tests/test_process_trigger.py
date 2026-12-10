"""The job *process trigger*: steps 1-3 and the transaction of step 3.

Requirements checked here, with a real Git repository and database:
- a change L -> X is stored as a change event with its changed watched files, the masked commit
  messages as its description, and its masked key changes; in the same transaction L becomes X, the
  trigger becomes *processed* and linked to the event, and the job *resolve change* is created;
- every changed watched file, code or configuration, is stored as a file change with its masked diff,
  its changed blocks and its snippets; a file change alone is enough for the job *resolve change*;
- a change without any file change is stored with the outcome *no key change*; L moves; no further job;
- raw secret values are stored nowhere: not in key changes, not in file changes, not in the description,
  not in job payloads;
- a configuration file that cannot be read in one of the two versions gives no file change (fail closed);
- the catalog of the source at X decides sensitive and harmless keys;
- an invalid catalog stops the trigger: *failed* with the file and the error, L does not move, nothing
  is stored (fail closed);
- a watched file that cannot be read does not stop the other files; it is noted with the place of the
  problem, never with its text; if no file could be read, the change is *unprocessed*; a repaired file is
  compared with its last readable version; a JSON file with a minor error is read leniently;
- a diverged history is stored with the event; replayed changes are marked and do not move L;
- running the same job again after it succeeded changes nothing (jobs run at least once).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.configuration import AriadneConfig, Limits, ModelConfig, SourceConfig
from ariadne_doc_assistant.connectors.git_source import GitSourceConnector
from ariadne_doc_assistant.masking import MASK
from ariadne_doc_assistant.storage.enums import ChangeOutcome, JobState, JobType, KeyChangeType, TriggerResult
from ariadne_doc_assistant.storage.models import ChangeEvent, FileChange, Job, KeyChange, SourceRepository, Trigger
from ariadne_doc_assistant.storage.sync import sync_configuration
from ariadne_doc_assistant.workflow.process_trigger import process_trigger
from tests.gitrepo import GitRepo

SECRET = "hunter2-very-secret"
AWS_KEY = "AKIAIOSFODNN7EXAMPLE"


@pytest.fixture
def repo(tmp_path: Path) -> GitRepo:
    return GitRepo(tmp_path / "origin")


@pytest.fixture
def config(tmp_path: Path, repo: GitRepo) -> AriadneConfig:
    common = dict(url=repo.url, branch="main", watched_files=["config/*.yaml", "config/*.json", "src/*.py"])
    return AriadneConfig(
        clones_dir=tmp_path / "clones",
        sources=[
            SourceConfig(name="payment-config", **common),
            SourceConfig(name="payment-config-replay", replay=True, **common),
        ],
        default_team="team-docs",
        models=[ModelConfig(name="m")],
        limits=Limits(job_max_attempts=5),
    )


@pytest.fixture
def trigger(config: AriadneConfig, db: sessionmaker[Session]):
    with db.begin() as session:
        sync_configuration(session, config)

    def run(version: str, source: str = "payment-config") -> Trigger:
        with db.begin() as session:
            row = session.scalars(select(SourceRepository).where(SourceRepository.name == source)).one()
            trig = Trigger(source_repository_id=row.id, version=version)
            session.add(trig)
            session.flush()
            trigger_id = trig.id
        with db.begin() as session:
            process_trigger(session, trigger_id, config, GitSourceConnector(config.clones_dir))
        with db() as session:
            return session.get(Trigger, trigger_id)

    return run


def state(db: sessionmaker[Session]):
    with db() as session:
        events = list(session.scalars(select(ChangeEvent).order_by(ChangeEvent.id)))
        changes = list(session.scalars(select(KeyChange).order_by(KeyChange.change_event_id, KeyChange.position)))
        jobs = list(session.scalars(select(Job).order_by(Job.id)))
        sources = {s.name: s.last_processed_version for s in session.scalars(select(SourceRepository))}
    return events, changes, jobs, sources


def file_changes(db: sessionmaker[Session]) -> list[FileChange]:
    with db() as session:
        return list(session.scalars(select(FileChange).order_by(FileChange.change_event_id, FileChange.position)))


def stored(engine) -> str:
    """Everything stored about triggers and changes, as one text."""
    with engine.connect() as connection:
        return " ".join(str(row) for table in ("change_event", "key_change", "file_change", "job", "trigger")
                        for row in connection.execute(text(f'SELECT * FROM "{table}"')))


START ={"config/payment.yaml": "payment:\n  # Seconds to pay\n  timeout_seconds: 30\n  currency: EUR\n"}


def test_a_change_is_stored_with_l_moved_and_the_next_job_created(repo: GitRepo, trigger, db) -> None:
    a = repo.commit("Start", START)
    trigger(a)  # the starting version
    repo.commit("Raise the payment limit", {"config/payment.yaml": START["config/payment.yaml"].replace("30", "60")})
    c = repo.commit("Add retries\n\nCustomers asked for it.", {
        "config/payment.yaml": "payment:\n  # Seconds to pay\n  timeout_seconds: 60\n  currency: EUR\n  max_retries: 3\n",
        "README.md": "docs\n",
    })
    result = trigger(c)

    events, changes, jobs, sources = state(db)
    (event,) = events
    assert result.result == TriggerResult.PROCESSED
    assert result.change_event_id == event.id
    assert (event.version_before, event.version_after) == (a, c)
    assert event.changed_files == ["config/payment.yaml"]  # README.md is not watched
    assert event.description_masked == "Raise the payment limit\n\nAdd retries\n\nCustomers asked for it."
    assert event.outcome is None  # decided in step 4
    assert (event.diverged, event.replay) == (False, False)
    assert sources["payment-config"] == c
    assert [(k.file, k.key_path, k.type, k.old_value_masked, k.new_value_masked, k.comment_masked, k.position)
            for k in changes] == [
        ("config/payment.yaml", ["payment", "max_retries"], KeyChangeType.ADDED, None, "3", None, 0),
        ("config/payment.yaml", ["payment", "timeout_seconds"], KeyChangeType.MODIFIED, "30", "60", "Seconds to pay", 1),
    ]
    (job,) = jobs
    assert (job.type, job.state, job.payload) == (JobType.RESOLVE_CHANGE, JobState.WAITING, {"change_event_id": str(event.id)})
    assert job.serial_key == "source:payment-config"
    assert job.max_attempts == 5
    (file_change,) = file_changes(db)
    assert (file_change.change_event_id, file_change.file) == (event.id, "config/payment.yaml")
    assert "+  max_retries: 3" in file_change.diff_masked


CODE = "def charge(amount):\n    return send_payment(amount, retries=1)\n"
CALLER = "from payment import charge\n\n\ndef checkout(cart):\n    return charge(cart.total)\n"


def test_a_code_change_is_stored_as_a_file_change_and_resolved(repo: GitRepo, trigger, db) -> None:
    trigger(repo.commit("Start", {**START, "src/payment.py": CODE, "src/checkout.py": CALLER}))
    b = repo.commit("Retry twice", {"src/payment.py": CODE.replace("retries=1", "retries=2")})
    result = trigger(b)
    events, changes, jobs, sources = state(db)
    (event,) = events
    assert result.result == TriggerResult.PROCESSED
    assert event.changed_files == ["src/payment.py"]
    assert event.outcome is None  # decided in step 4
    assert changes == []
    (file_change,) = file_changes(db)
    assert (file_change.change_event_id, file_change.position, file_change.file) == (event.id, 0, "src/payment.py")
    assert "-    return send_payment(amount, retries=1)" in file_change.diff_masked
    assert "+    return send_payment(amount, retries=2)" in file_change.diff_masked
    (block,) = file_change.blocks_masked
    assert block["after"] == CODE.replace("retries=1", "retries=2").rstrip("\n")  # the whole function
    assert [s["file"] for s in file_change.snippets_masked] == ["src/checkout.py"]
    assert {"send_payment", "retries", "charge"} <= set(file_change.names_masked)
    assert [j.type for j in jobs] == [JobType.RESOLVE_CHANGE]
    assert sources["payment-config"] == b


def test_a_change_without_key_changes_still_goes_to_step_4(repo: GitRepo, trigger, db) -> None:
    trigger(repo.commit("Start", START))
    b = repo.commit("Reformat", {"config/payment.yaml": "payment:\n    # Seconds to pay\n    timeout_seconds: 30\n    currency: 'EUR'\n"})
    trigger(b)
    events, changes, jobs, _ = state(db)
    (event,) = events
    assert event.outcome is None
    assert changes == []
    assert [f.file for f in file_changes(db)] == ["config/payment.yaml"]
    assert [j.type for j in jobs] == [JobType.RESOLVE_CHANGE]


def test_a_change_without_any_file_change(repo: GitRepo, trigger, db) -> None:
    a = repo.commit("Start", START)
    trigger(a)
    repo.commit("Raise", {"config/payment.yaml": START["config/payment.yaml"].replace("30", "60")})
    c = repo.commit("Revert", START)
    result = trigger(c)
    events, changes, jobs, sources = state(db)
    (event,) = events
    assert result.result == TriggerResult.PROCESSED
    assert event.outcome == ChangeOutcome.NO_KEY_CHANGE
    assert changes == [] and jobs == [] and file_changes(db) == []
    assert sources["payment-config"] == c


def test_raw_secrets_are_stored_nowhere(repo: GitRepo, trigger, db, migrated_engine) -> None:
    a = repo.commit("Start", {"config/payment.yaml": f"db:\n  password: {SECRET}\n  host: db1\n"})
    trigger(a)
    b = repo.commit(f"Rotate the key {AWS_KEY}", {
        "config/payment.yaml": f"db:\n  password: {SECRET}-2\n  host: db2\n  # old key {AWS_KEY}\n  region: eu\n",
    })
    trigger(b)
    _, changes, _, _ = state(db)
    password = next(k for k in changes if k.key_path == ["db", "password"])
    assert (password.old_value_masked, password.new_value_masked, password.masked) == (MASK, MASK, True)
    assert [f.file for f in file_changes(db)] == ["config/payment.yaml"]
    dump = stored(migrated_engine)
    assert SECRET not in dump
    assert AWS_KEY not in dump


def test_the_raw_value_of_a_sensitive_key_is_not_stored_where_code_uses_it(
    repo: GitRepo, trigger, db, migrated_engine
) -> None:
    catalog = "team: team-a\nsensitive_keys: [payment.merchant_id]\n"
    trigger(repo.commit("Start", {".ariadne/catalog.yaml": catalog,
                                  "config/payment.yaml": "payment:\n  merchant_id: shop-4711\n",
                                  "src/payment.py": CODE}))
    trigger(repo.commit("Pin the merchant", {
        "src/payment.py": CODE.replace("retries=1", 'retries=1, merchant="shop-4711"'),
    }))
    (file_change,) = file_changes(db)
    assert MASK in file_change.diff_masked
    assert "shop-4711" not in stored(migrated_engine)


def test_the_catalog_of_the_source_decides_sensitive_and_harmless_keys(repo: GitRepo, trigger, db) -> None:
    catalog = "team: team-a\nsensitive_keys: [payment.merchant_id]\nharmless_keys: ['**.existingSecret']\n"
    a = repo.commit("Start", {".ariadne/catalog.yaml": catalog,
                              "config/payment.yaml": "payment:\n  merchant_id: 111\n  existingSecret: s1\n"})
    trigger(a)
    b = repo.commit("Change", {"config/payment.yaml": "payment:\n  merchant_id: 222\n  existingSecret: s2\n"})
    trigger(b)
    _, changes, _, _ = state(db)
    values = {tuple(k.key_path): (k.old_value_masked, k.new_value_masked) for k in changes}
    assert values[("payment", "merchant_id")] == (MASK, MASK)
    assert values[("payment", "existingSecret")] == ('"s1"', '"s2"')


def test_an_invalid_catalog_stops_the_trigger(repo: GitRepo, trigger, db) -> None:
    a = repo.commit("Start", START)
    trigger(a)
    result = trigger(repo.commit("Broken", {".ariadne/catalog.yaml": "team: team-a\nunknown_field: 1\n"}))
    events, changes, jobs, sources = state(db)
    assert result.result == TriggerResult.FAILED
    assert ".ariadne/catalog.yaml" in result.reason
    assert events == [] and changes == [] and jobs == []
    assert sources["payment-config"] == a  # the next trigger after a fix covers the change


TWO_FILES = {**START, "config/db.yaml": "database:\n  host: db1\n"}
BROKEN_DB = f'database:\n  password: "{SECRET}\n  host: db2\n'  # an unclosed quote


def test_an_unreadable_file_does_not_stop_the_other_files(repo: GitRepo, trigger, db) -> None:
    trigger(repo.commit("Start", TWO_FILES))
    b = repo.commit("Raise and break", {
        "config/payment.yaml": START["config/payment.yaml"].replace("30", "60"),
        "config/db.yaml": BROKEN_DB,
    })
    result = trigger(b)
    events, changes, jobs, sources = state(db)
    (event,) = events
    assert result.result == TriggerResult.PROCESSED
    assert [(k.file, k.key_path) for k in changes] == [("config/payment.yaml", ["payment", "timeout_seconds"])]
    (note,) = event.file_notes
    assert (note["file"], note["kind"]) == ("config/db.yaml", "could_not_be_read")
    assert "line" in note["detail"] and SECRET not in note["detail"]
    assert event.outcome is None  # step 4 decides
    assert [j.type for j in jobs] == [JobType.RESOLVE_CHANGE]
    assert sources["payment-config"] == b


def test_if_no_file_could_be_read_the_change_is_unprocessed(repo: GitRepo, trigger, db) -> None:
    trigger(repo.commit("Start", TWO_FILES))
    b = repo.commit("Break", {"config/db.yaml": BROKEN_DB})
    result = trigger(b)
    events, changes, jobs, sources = state(db)
    (event,) = events
    assert result.result == TriggerResult.PROCESSED
    assert event.outcome == ChangeOutcome.UNPROCESSED
    assert "config/db.yaml" in event.outcome_reason and SECRET not in event.outcome_reason
    assert event.reason_kind == "failed"  # fixing the file and the next change resolves it
    assert changes == [] and jobs == [] and file_changes(db) == []
    assert sources["payment-config"] == b  # resolved by the next change of the file


def test_a_repaired_file_is_compared_with_its_last_readable_version(
    repo: GitRepo, trigger, db, migrated_engine
) -> None:
    a = repo.commit("Start", TWO_FILES)
    trigger(a)
    trigger(repo.commit("Break", {"config/db.yaml": BROKEN_DB}))
    c = repo.commit("Repair", {"config/db.yaml": "database:\n  host: db3\n"})
    trigger(c)
    events, changes, _, _ = state(db)
    repair = events[-1]
    assert [(k.key_path, k.old_value_masked, k.new_value_masked) for k in changes if k.change_event_id == repair.id] == [
        (["database", "host"], '"db1"', '"db3"')  # nothing of the broken period is lost
    ]
    (note,) = repair.file_notes
    assert (note["file"], note["kind"], note["commit"]) == ("config/db.yaml", "compared_with_earlier_version", a)
    assert SECRET not in stored(migrated_engine)  # the broken version is not shown as a diff either


def test_a_json_file_with_a_minor_error_is_read_leniently(repo: GitRepo, trigger, db) -> None:
    trigger(repo.commit("Start", {"config/payment.json": '{"payment": {"timeout_seconds": 30}}'}))
    trigger(repo.commit("Raise", {"config/payment.json": '{"payment": {"timeout_seconds": 60,}}'}))
    events, changes, _, _ = state(db)
    (event,) = events
    assert [(k.old_value_masked, k.new_value_masked) for k in changes] == [("30", "60")]
    (note,) = event.file_notes
    assert (note["file"], note["kind"]) == ("config/payment.json", "read_leniently")
    assert "line 1" in note["detail"]


@pytest.mark.parametrize(
    "broken",
    [
        f"db:\n  password: [{SECRET}\n",
        f'db:\n  password: "{SECRET}\n',
        f"db:\n  password: {SECRET}\n  password: {SECRET}-2\n",
        f'{{"password": "{SECRET}" "x"}}',
    ],
    ids=["yaml-unclosed-list", "yaml-unclosed-quote", "yaml-duplicate-key", "json"],
)
def test_no_value_of_an_unreadable_file_is_stored(repo: GitRepo, trigger, db, migrated_engine, broken: str) -> None:
    name = "config/payment.json" if broken.startswith("{") else "config/payment.yaml"
    trigger(repo.commit("Start", {name: '{"a": 1}' if name.endswith(".json") else "a: 1\n"}))
    trigger(repo.commit("Broken", {name: broken}))
    (event,) = state(db)[0]
    (note,) = event.file_notes
    assert note["kind"] == "could_not_be_read" and "line" in note["detail"]  # where, so that the team can fix it
    assert SECRET not in stored(migrated_engine)  # but never the content


def test_a_diverged_history_is_stored_with_the_event(repo: GitRepo, trigger, db) -> None:
    a = repo.commit("Start", START)
    b = repo.commit("B", {"config/payment.yaml": START["config/payment.yaml"].replace("30", "45")})
    trigger(b)
    repo.reset_hard(a)
    c = repo.commit("C", {"config/payment.yaml": START["config/payment.yaml"].replace("30", "90")})
    trigger(c)
    events, changes, _, _ = state(db)
    (event,) = events
    assert event.diverged is True
    assert (event.version_before, event.version_after) == (b, c)
    assert [(k.old_value_masked, k.new_value_masked) for k in changes] == [("45", "90")]


def test_a_replayed_change_is_marked_and_does_not_move_l(repo: GitRepo, trigger, db) -> None:
    a = repo.commit("Start", START)
    b = repo.commit("Raise", {"config/payment.yaml": START["config/payment.yaml"].replace("30", "60")})
    trigger(b, source="payment-config-replay")
    events, changes, jobs, sources = state(db)
    (event,) = events
    assert (event.version_before, event.version_after, event.replay) == (a, b, True)
    assert event.description_masked == "Raise"  # the message of the replayed commit
    assert [(k.old_value_masked, k.new_value_masked) for k in changes] == [("30", "60")]
    assert jobs[0].serial_key == "source:payment-config-replay"
    assert sources["payment-config-replay"] is None


def test_running_the_same_job_again_changes_nothing(repo: GitRepo, config, trigger, db) -> None:
    a = repo.commit("Start", START)
    trigger(a)
    b = repo.commit("Raise", {"config/payment.yaml": START["config/payment.yaml"].replace("30", "60")})
    result = trigger(b)
    before = state(db)
    with db.begin() as session:  # the worker crashed after the commit and the job runs again
        process_trigger(session, result.id, config, GitSourceConnector(config.clones_dir))
    after = state(db)
    assert [e.id for e in after[0]] == [e.id for e in before[0]]
    assert len(after[1]) == len(before[1]) and len(after[2]) == len(before[2])
