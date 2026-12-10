"""The diff extractor: every changed watched file as a file change with its context.

Requirements checked here, with a real Git repository:
- every changed watched file, code or configuration, gives one file change with the removed and added lines;
  an unchanged file gives none;
- a small changed file is given whole, before and after, in any language;
- in a large file, the block of a changed line is found from the indentation and the brackets, the same way
  for every language: a Python function, a Go function up to its closing bracket, a C function with the
  opening bracket on its own line; a changed line outside any block gives the lines around it;
- an added file or function has no old side, a deleted file has no new side;
- the names of a file change come from the changed lines and the lines that open their blocks; a name that
  occurs in a large share of the watched files is removed;
- each name is looked up in the other watched files: each use there is a snippet with the file and the line;
  files that are not watched are never read; the number of snippets is limited;
- the configuration extractor reads only configuration files: a changed Python file is not unreadable.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ariadne_doc_assistant.configuration import SourceConfig
from ariadne_doc_assistant.connectors.git_source import GitSourceConnector
from ariadne_doc_assistant.extractors.configuration import ConfigurationExtractor
from ariadne_doc_assistant.extractors.diff import DiffExtractor
from tests.gitrepo import GitRepo

LIMITS_V1 = '''MAX_RETRIES = 3


def retry_delay(attempt):
    base = 2
    step = 1
    first = base
    second = first + step
    third = second + step
    fourth = third + step
    return fourth * attempt


class Client:
    def charge(self, amount):
        if amount <= 0:
            raise ValueError("amount")
        return amount
'''

CLIENT = '''from pay.limits import MAX_RETRIES


def send(request):
    for attempt in range(MAX_RETRIES):
        request.send()
'''

OTHER = '''def unrelated():
    return 1
'''

CONFIG_V1 = '''payment:
  timeout: 30
  currency: EUR
'''

GO_V1 = '''package pay

func RetryDelay(attempt int) int {
\tbase := 2
\treturn base * attempt
}

func Charge(amount int) error {
\tif amount <= 0 {
\t\treturn errors.New("amount")
\t}
\treturn nil
}
'''

C_V1 = '''int retry_delay(int attempt)
{
    int base = 2;
    return base * attempt;
}

int other(void)
{
    return 1;
}
'''

LARGE = {"small_file_lines": 0}


@pytest.fixture
def repo(tmp_path: Path) -> GitRepo:
    return GitRepo(tmp_path / "origin")


@pytest.fixture
def source(repo: GitRepo) -> SourceConfig:
    return SourceConfig(name="payment", url=repo.url, branch="main",
                        watched_files=["config/*.yaml", "src/**/*.py", "src/**/*.go", "src/**/*.c"])


@pytest.fixture
def sources(tmp_path: Path) -> GitSourceConnector:
    return GitSourceConnector(tmp_path / "clones")


@pytest.fixture
def first(repo: GitRepo) -> str:
    return repo.commit("first", {
        "src/pay/limits.py": LIMITS_V1,
        "src/pay/client.py": CLIENT,
        "src/pay/other.py": OTHER,
        "src/pay/retry.go": GO_V1,
        "src/pay/retry.c": C_V1,
        "config/payment.yaml": CONFIG_V1,
        "notes/retries.txt": "MAX_RETRIES is documented here\n",
    })


def extract(sources, source, before, after, **options):
    sources.fetch(source)
    return {change.file: change for change in DiffExtractor(**options).extract(sources, source, before, after).items}


def removed(diff: str) -> list[str]:
    return [line[1:] for line in diff.splitlines() if line.startswith("-") and not line.startswith("---")]


def added(diff: str) -> list[str]:
    return [line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++")]


def test_every_changed_watched_file_gives_its_removed_and_added_lines(repo, source, sources, first):
    after = repo.commit("change", {
        "src/pay/limits.py": LIMITS_V1.replace("base = 2", "base = 5"),
        "config/payment.yaml": CONFIG_V1.replace("timeout: 30", "timeout: 60"),
    })
    changes = extract(sources, source, first, after)
    assert set(changes) == {"src/pay/limits.py", "config/payment.yaml"}
    assert removed(changes["src/pay/limits.py"].diff) == ["    base = 2"]
    assert added(changes["src/pay/limits.py"].diff) == ["    base = 5"]
    assert removed(changes["config/payment.yaml"].diff) == ["  timeout: 30"]
    assert added(changes["config/payment.yaml"].diff) == ["  timeout: 60"]


@pytest.mark.parametrize("file, text, old, new", [
    ("config/payment.yaml", CONFIG_V1, "timeout: 30", "timeout: 60"),
    ("src/pay/retry.go", GO_V1, "base := 2", "base := 5"),
    ("src/pay/limits.py", LIMITS_V1, "base = 2", "base = 5"),
])
def test_a_small_changed_file_is_given_whole(repo, source, sources, first, file, text, old, new):
    after = repo.commit("change", {file: text.replace(old, new)})
    (block,) = extract(sources, source, first, after, small_file_lines=1000)[file].blocks
    assert block["before"].splitlines() == text.splitlines()
    assert block["after"].splitlines() == text.replace(old, new).splitlines()


def test_a_changed_python_function_is_given_whole_from_its_indentation(repo, source, sources, first):
    after = repo.commit("change", {"src/pay/limits.py": LIMITS_V1.replace("base = 2", "base = 5")})
    (block,) = extract(sources, source, first, after, **LARGE)["src/pay/limits.py"].blocks
    assert "retry_delay" in block["name"]
    for text, base in ((block["before"], "base = 2"), (block["after"], "base = 5")):
        assert text.startswith("def retry_delay(attempt):")
        assert base in text
        assert "return fourth * attempt" in text
        assert "class Client" not in text
        assert "MAX_RETRIES" not in text


def test_a_changed_go_function_ends_with_its_closing_bracket(repo, source, sources, first):
    after = repo.commit("change", {"src/pay/retry.go": GO_V1.replace("base := 2", "base := 5")})
    (block,) = extract(sources, source, first, after, **LARGE)["src/pay/retry.go"].blocks
    for text in (block["before"], block["after"]):
        lines = text.splitlines()
        assert lines[0] == "func RetryDelay(attempt int) int {"
        assert lines[-1] == "}"
        assert "func Charge" not in text


def test_a_block_with_the_opening_bracket_on_its_own_line_includes_its_header(repo, source, sources, first):
    after = repo.commit("change", {"src/pay/retry.c": C_V1.replace("int base = 2;", "int base = 5;")})
    (block,) = extract(sources, source, first, after, **LARGE)["src/pay/retry.c"].blocks
    lines = block["after"].splitlines()
    assert lines[0] == "int retry_delay(int attempt)"
    assert "    int base = 5;" in lines
    assert lines[-1] == "}"
    assert "int other" not in block["after"]


def test_a_changed_method_is_given_with_the_whole_method(repo, source, sources, first):
    after = repo.commit("change", {"src/pay/limits.py": LIMITS_V1.replace("amount <= 0", "amount < 1")})
    (block,) = extract(sources, source, first, after, **LARGE)["src/pay/limits.py"].blocks
    assert "amount <= 0" in block["before"] and "amount < 1" in block["after"]
    for text in (block["before"], block["after"]):
        assert "def charge(self, amount):" in text
        assert "return amount" in text
        assert "def retry_delay" not in text


def test_an_added_function_in_a_large_file_has_no_old_side(repo, source, sources, first):
    after = repo.commit("change", {"src/pay/limits.py": LIMITS_V1 + "\n\ndef refund(amount):\n    return -amount\n"})
    (block,) = extract(sources, source, first, after, **LARGE)["src/pay/limits.py"].blocks
    assert block["before"] is None
    assert block["after"].splitlines() == ["def refund(amount):", "    return -amount"]


def test_a_changed_line_outside_any_block_gives_the_lines_around_it(repo, source, sources, first):
    after = repo.commit("change", {"src/pay/limits.py": LIMITS_V1.replace("MAX_RETRIES = 3", "MAX_RETRIES = 5")})
    blocks = extract(sources, source, first, after, **LARGE)["src/pay/limits.py"].blocks
    assert any("MAX_RETRIES = 3" in b["before"] and "def retry_delay(attempt):" in b["before"] for b in blocks)
    assert any("MAX_RETRIES = 5" in b["after"] and "def retry_delay(attempt):" in b["after"] for b in blocks)


def test_a_file_with_unbalanced_brackets_still_gives_its_changed_lines(repo, source, sources, first):
    broken = LIMITS_V1.replace("base = 2", "base = (2")
    after = repo.commit("change", {"src/pay/limits.py": broken})
    change = extract(sources, source, first, after, **LARGE)["src/pay/limits.py"]
    assert added(change.diff) == ["    base = (2"]
    assert any(b["after"] is not None and "base = (2" in b["after"] for b in change.blocks)


@pytest.mark.parametrize("options", [{}, LARGE])
def test_an_added_file_has_no_old_side_and_a_deleted_file_no_new_side(repo, source, sources, first, options):
    after = repo.commit("change", {"src/pay/refunds.py": "def refund():\n    return 0\n", "src/pay/other.py": None})
    changes = extract(sources, source, first, after, **options)
    new, gone = changes["src/pay/refunds.py"], changes["src/pay/other.py"]
    assert removed(new.diff) == [] and added(new.diff) == ["def refund():", "    return 0"]
    assert added(gone.diff) == [] and removed(gone.diff) == ["def unrelated():", "    return 1"]
    assert new.blocks and all(b["before"] is None for b in new.blocks)
    assert gone.blocks and all(b["after"] is None for b in gone.blocks)


def test_the_names_come_from_the_changed_lines_and_the_lines_that_open_their_blocks(repo, source, sources, first):
    after = repo.commit("change", {"src/pay/limits.py": LIMITS_V1.replace("amount <= 0", "amount < minimum")})
    names = extract(sources, source, first, after)["src/pay/limits.py"].names
    assert {"amount", "minimum", "charge", "Client"} <= set(names)
    assert "retry_delay" not in names


def test_a_name_used_in_a_large_share_of_the_watched_files_is_removed(repo, source, sources, first):
    users = {f"src/pay/user{n}.py": f"import logging\n\nLOG = logging.getLogger({n})\n" for n in range(6)}
    base = repo.commit("users", users)
    after = repo.commit("change", {"src/pay/limits.py": LIMITS_V1.replace("MAX_RETRIES = 3", "MAX_RETRIES = logging.cap(3)")})
    change = extract(sources, source, base, after, common_share=0.5, common_min_files=3)["src/pay/limits.py"]
    assert "logging" not in change.names
    assert "MAX_RETRIES" in change.names
    assert all(not s["file"].startswith("src/pay/user") for s in change.snippets)
    assert any(s["file"] == "src/pay/client.py" for s in change.snippets)


def test_a_changed_name_used_in_another_watched_file_gives_a_snippet(repo, source, sources, first):
    after = repo.commit("change", {"src/pay/limits.py": LIMITS_V1.replace("MAX_RETRIES = 3", "MAX_RETRIES = 5")})
    snippets = extract(sources, source, first, after)["src/pay/limits.py"].snippets
    files = {s["file"] for s in snippets}
    assert "src/pay/client.py" in files
    assert files <= {"src/pay/client.py"}
    (use,) = [s for s in snippets if "range(MAX_RETRIES)" in s["text"]]
    shown = use["text"].splitlines()
    assert CLIENT.splitlines()[use["line"] - 1:use["line"] - 1 + len(shown)] == shown


def test_a_changed_function_used_in_another_watched_file_gives_a_snippet(repo, source, sources, first):
    base = repo.commit("caller", {"src/pay/scheduler.py": "from pay.limits import retry_delay\n\nWAIT = retry_delay(2)\n"})
    after = repo.commit("change", {"src/pay/limits.py": LIMITS_V1.replace("base = 2", "base = 5")})
    snippets = extract(sources, source, base, after)["src/pay/limits.py"].snippets
    assert any(s["file"] == "src/pay/scheduler.py" and "retry_delay(2)" in s["text"] for s in snippets)


def test_files_that_are_not_watched_are_never_read_for_snippets(repo, source, sources, first):
    after = repo.commit("change", {"src/pay/limits.py": LIMITS_V1.replace("MAX_RETRIES = 3", "MAX_RETRIES = 5")})
    snippets = extract(sources, source, first, after)["src/pay/limits.py"].snippets
    assert all(not s["file"].startswith("notes/") for s in snippets)
    assert all("documented here" not in s["text"] for s in snippets)


def test_the_number_of_snippets_is_limited(repo, source, sources, first):
    users = {f"src/pay/user{n}.py": "from pay.limits import MAX_RETRIES\n\nLIMIT = MAX_RETRIES\n" for n in range(4)}
    base = repo.commit("users", users)
    after = repo.commit("change", {"src/pay/limits.py": LIMITS_V1.replace("MAX_RETRIES = 3", "MAX_RETRIES = 5")})
    no_common = {"common_share": 1.1}
    unlimited = extract(sources, source, base, after, snippet_limit=100, **no_common)["src/pay/limits.py"].snippets
    limited = extract(sources, source, base, after, snippet_limit=2, **no_common)["src/pay/limits.py"].snippets
    assert len(unlimited) > 2
    assert len(limited) == 2


def test_the_configuration_extractor_skips_files_that_are_not_configuration(repo, source, sources, first):
    after = repo.commit("change", {
        "src/pay/limits.py": LIMITS_V1.replace("base = 2", "base = 5"),
        "config/payment.yaml": CONFIG_V1.replace("timeout: 30", "timeout: 60"),
    })
    sources.fetch(source)
    extraction = ConfigurationExtractor().extract(sources, source, first, after)
    assert extraction.unreadable == []
    assert all(note["file"] != "src/pay/limits.py" for note in extraction.notes)
    assert {item.file for item in extraction.items} == {"config/payment.yaml"}
