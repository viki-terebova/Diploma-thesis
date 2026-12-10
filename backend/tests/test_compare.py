"""Step 2: structural comparison of watched files.

Requirements checked here:
- both versions are parsed and compared key by key; the result names the key path as a list of parts
  and the old and new value; added, removed, and modified keys;
- formatting gives no change: indentation, quoting style, the order of keys in a map, the notation of
  a number;
- a change of the type of a value is a change (`"30"` is not `30`);
- list items with `name`, `id`, or `key` are paired by it; other items by position; a list whose only
  difference is the order gives one change *order changed*;
- comments directly above a key or after its value on the same line are the key's comment; a change of
  only the comment gives *description changed*; a blank line separates a comment from the key; `#` in a
  quoted value is not a comment;
- JSON is read by the same parser, without comments;
- a file that cannot be parsed, has duplicate keys, or whose root is not a map or a list is an error
  that names the file;
- a new file gives its keys as added, a deleted one as removed; an empty map or list is a value.
"""

from __future__ import annotations

import pytest

from ariadne_doc_assistant.compare import (
    MISSING,
    KeyChangeData,
    ParseError,
    compare_files,
    compare_parsed,
    compare_versions,
    parse_file,
)
from ariadne_doc_assistant.storage.enums import KeyChangeType as T

F = "config/payment.yaml"


def changes(old: str | None, new: str | None, file: str = F) -> list[KeyChangeData]:
    return compare_files(file, old, new)


def summary(result: list[KeyChangeData]) -> set[tuple]:
    return {(tuple(_hashable(p) for p in c.key_path), c.type, _v(c.old), _v(c.new)) for c in result}


def _hashable(part):
    return tuple(part.items())[0] if isinstance(part, dict) else part


def _v(value):
    if value is MISSING:
        return "MISSING"
    return tuple(value) if isinstance(value, list) else value


# --- keys and values -------------------------------------------------------------------------


def test_a_modified_value() -> None:
    result = changes("payment:\n  timeout_seconds: 30\n", "payment:\n  timeout_seconds: 60\n")
    assert len(result) == 1
    change = result[0]
    assert change.file == F
    assert change.key_path == ["payment", "timeout_seconds"]
    assert change.type == T.MODIFIED
    assert (change.old, change.new) == (30, 60)


def test_added_and_removed_keys() -> None:
    old = "payment:\n  timeout_seconds: 30\n  currency: EUR\n"
    new = "payment:\n  timeout_seconds: 30\n  max_retries: 3\n"
    assert summary(changes(old, new)) == {
        (("payment", "currency"), T.REMOVED, "EUR", "MISSING"),
        (("payment", "max_retries"), T.ADDED, "MISSING", 3),
    }


def test_formatting_gives_no_change() -> None:
    old = "payment:\n  timeout_seconds: 30\n  currency: 'EUR'\n  ratio: 1.50\n"
    new = 'payment:\n    currency: "EUR"\n    ratio: 1.5\n    timeout_seconds: 0x1E\n'
    assert changes(old, new) == []


def test_a_change_of_type_is_a_change() -> None:
    assert summary(changes("a: '30'\n", "a: 30\n")) == {(("a",), T.MODIFIED, "30", 30)}


def test_booleans_and_null() -> None:
    old = "enabled: false\nendpoint: null\n"
    new = "enabled: true\nendpoint: https://pay.example.com\n"
    assert summary(changes(old, new)) == {
        (("enabled",), T.MODIFIED, False, True),
        (("endpoint",), T.MODIFIED, None, "https://pay.example.com"),
    }


def test_a_key_with_dots_is_one_part() -> None:
    old = 'ingress:\n  annotations:\n    nginx.ingress.kubernetes.io/proxy-body-size: "8m"\n'
    new = 'ingress:\n  annotations:\n    nginx.ingress.kubernetes.io/proxy-body-size: "16m"\n'
    (change,) = changes(old, new)
    assert change.key_path == ["ingress", "annotations", "nginx.ingress.kubernetes.io/proxy-body-size"]


def test_a_multi_line_string() -> None:
    old = "banner: |\n  Welcome\n  to the shop\n"
    new = "banner: |\n  Welcome\n  to our shop\n"
    assert summary(changes(old, new)) == {(("banner",), T.MODIFIED, "Welcome\nto the shop\n", "Welcome\nto our shop\n")}


def test_aliases_are_resolved() -> None:
    old = "defaults: &d\n  timeout: 30\nservice:\n  <<: *d\n"
    new = "defaults: &d\n  timeout: 60\nservice:\n  <<: *d\n"
    assert summary(changes(old, new)) == {
        (("defaults", "timeout"), T.MODIFIED, 30, 60),
        (("service", "timeout"), T.MODIFIED, 30, 60),
    }


def test_an_empty_map_is_a_value() -> None:
    result = changes("shipping: {}\n", "shipping:\n  carrier: post\n")
    assert len(result) == 2
    removed = next(c for c in result if c.type == T.REMOVED)
    added = next(c for c in result if c.type == T.ADDED)
    assert removed.key_path == ["shipping"] and removed.old == {} and removed.new is MISSING
    assert added.key_path == ["shipping", "carrier"] and added.old is MISSING and added.new == "post"


# --- lists ---------------------------------------------------------------------------------


def test_list_items_with_a_name_are_paired_by_it() -> None:
    old = "env:\n  - name: A\n    value: 1\n  - name: B\n    value: 2\n"
    new = "env:\n  - name: B\n    value: 3\n  - name: A\n    value: 1\n"
    assert summary(changes(old, new)) == {
        (("env",), T.ORDER_CHANGED, ("A", "B"), ("B", "A")),
        (("env", ("name", "B"), "value"), T.MODIFIED, 2, 3),
    }


def test_a_reorder_alone_is_one_change() -> None:
    old = "middlewares:\n  - name: auth\n    order: x\n  - name: cors\n    order: y\n"
    new = "middlewares:\n  - name: cors\n    order: y\n  - name: auth\n    order: x\n"
    assert summary(changes(old, new)) == {(("middlewares",), T.ORDER_CHANGED, ("auth", "cors"), ("cors", "auth"))}


def test_the_identifier_may_be_id_or_key() -> None:
    old = "rules:\n  - id: 1\n    allow: false\n  - id: 2\n    allow: true\n"
    new = "rules:\n  - id: 1\n    allow: true\n  - id: 2\n    allow: true\n"
    assert summary(changes(old, new)) == {(("rules", ("id", 1), "allow"), T.MODIFIED, False, True)}
    old = "tolerations:\n  - key: a\n    effect: X\n"
    new = "tolerations:\n  - key: a\n    effect: Y\n"
    assert summary(changes(old, new)) == {(("tolerations", ("key", "a"), "effect"), T.MODIFIED, "X", "Y")}


def test_an_added_and_a_removed_keyed_item() -> None:
    old = "env:\n  - name: A\n    value: 1\n"
    new = "env:\n  - name: A\n    value: 1\n  - name: C\n    value: 3\n"
    assert summary(changes(old, new)) == {
        (("env", ("name", "C"), "name"), T.ADDED, "MISSING", "C"),
        (("env", ("name", "C"), "value"), T.ADDED, "MISSING", 3),
    }
    assert summary(changes(new, old)) == {
        (("env", ("name", "C"), "name"), T.REMOVED, "C", "MISSING"),
        (("env", ("name", "C"), "value"), T.REMOVED, 3, "MISSING"),
    }


def test_items_with_duplicate_identifiers_are_paired_by_position() -> None:
    old = "env:\n  - name: A\n    value: 1\n  - name: A\n    value: 2\n"
    new = "env:\n  - name: A\n    value: 1\n  - name: A\n    value: 5\n"
    assert summary(changes(old, new)) == {(("env", 1, "value"), T.MODIFIED, 2, 5)}


def test_items_without_identifiers_are_paired_by_position() -> None:
    assert summary(changes("args: [a, b, c]\n", "args: [a, x, c]\n")) == {(("args", 1), T.MODIFIED, "b", "x")}
    assert summary(changes("args: [a]\n", "args: [a, b]\n")) == {(("args", 1), T.ADDED, "MISSING", "b")}
    assert summary(changes("args: [a, b]\n", "args: [b, a]\n")) == {(("args",), T.ORDER_CHANGED, ("a", "b"), ("b", "a"))}


# --- comments ---------------------------------------------------------------------------------


def test_the_comment_above_and_after_a_key() -> None:
    text = (
        "payment:\n"
        "  # Seconds before an unpaid order is cancelled.\n"
        "  # Applies to card payments.\n"
        "  timeout_seconds: 30\n"
        "  currency: EUR  # ISO 4217 code\n"
        "  # A comment separated by a blank line\n"
        "\n"
        "  ratio: 2\n"
        '  url: "https://pay.example.com/#start"\n'
    )
    new = text.replace("30", "60").replace("EUR", "CZK").replace(": 2", ": 3").replace("#start", "#begin")
    result = {tuple(c.key_path): c.comment for c in changes(text, new)}
    assert result[("payment", "timeout_seconds")] == "Seconds before an unpaid order is cancelled.\nApplies to card payments."
    assert result[("payment", "currency")] == "ISO 4217 code"
    assert result[("payment", "ratio")] is None
    assert result[("payment", "url")] is None  # '#' inside a quoted value is not a comment


def test_a_changed_comment_alone_is_a_description_change() -> None:
    old = "# Seconds to pay\ntimeout_seconds: 30\n"
    new = "# Seconds to pay, card payments only\ntimeout_seconds: 30\n"
    (change,) = changes(old, new)
    assert change.type == T.DESCRIPTION_CHANGED
    assert change.key_path == ["timeout_seconds"]
    assert change.old == 30 and change.new == 30
    assert change.comment == "Seconds to pay, card payments only"


def test_a_changed_value_and_comment_is_a_modification_with_the_new_comment() -> None:
    (change,) = changes("timeout: 30  # seconds\n", "timeout: 60  # seconds, was 30\n")
    assert change.type == T.MODIFIED
    assert change.comment == "seconds, was 30"


def test_a_comment_of_a_map_key() -> None:
    old = "# Payment settings\npayment:\n  timeout: 30\n"
    new = "# Payment settings of the shop\npayment:\n  timeout: 30\n"
    assert summary(changes(old, new)) == {(("payment",), T.DESCRIPTION_CHANGED, "MISSING", "MISSING")}


def test_a_removed_key_keeps_its_old_comment() -> None:
    (change,) = changes("# Old setting\nlegacy: 1\nkeep: 2\n", "keep: 2\n")
    assert change.type == T.REMOVED and change.comment == "Old setting"


# --- JSON, files, errors --------------------------------------------------------------------------------


def test_json_is_compared_the_same_way() -> None:
    old = '{"payment": {"timeout_seconds": 30, "note": "a # b"}}'
    new = '{\n  "payment": {"note": "a # b", "timeout_seconds": 60}\n}'
    (change,) = changes(old, new, "config/payment.json")
    assert change.key_path == ["payment", "timeout_seconds"]
    assert (change.old, change.new, change.comment) == (30, 60, None)


def test_a_new_file_gives_added_keys_and_a_deleted_one_removed_keys() -> None:
    assert summary(changes(None, "a: 1\nb:\n  c: 2\n")) == {
        (("a",), T.ADDED, "MISSING", 1),
        (("b", "c"), T.ADDED, "MISSING", 2),
    }
    assert summary(changes("a: 1\n", None)) == {(("a",), T.REMOVED, 1, "MISSING")}
    assert changes("", "") == []


@pytest.mark.parametrize(
    ("text", "file"),
    [
        ("a: [unclosed\n", F),
        ("a: 1\na: 2\n", F),  # duplicate key
        ("just a scalar\n", F),  # the root is neither a map nor a list
        ("a: 1\n---\nb: 2\n", F),  # several documents
        ('{"a": ', "config/payment.json"),  # not readable even as YAML
    ],
    ids=["syntax", "duplicate-key", "scalar-root", "several-documents", "json-syntax"],
)
def test_a_file_that_cannot_be_parsed_is_an_error_naming_the_file(text: str, file: str) -> None:
    with pytest.raises(ParseError, match=file.replace(".", r"\.")):
        compare_files(file, "a: 0\n" if file.endswith(".yaml") else '{"a": 0}', text)


SECRET = "hunter2-very-secret"


@pytest.mark.parametrize(
    ("text", "file"),
    [
        (f"db:\n  password: [{SECRET}\n", F),
        (f'db:\n  password: "{SECRET}\n', F),
        (f"db:\n  password: {SECRET}\n  password: {SECRET}-2\n", F),  # ruamel names both values
        (f"db:\n  password: !vault {SECRET}\n  x: [\n", F),
        (f'{{"password": "{SECRET}" "x"}}', "config/payment.json"),
    ],
    ids=["unclosed-list", "unclosed-quote", "duplicate-key", "tag", "json"],
)
def test_an_error_message_names_the_line_but_never_a_value(text: str, file: str) -> None:
    with pytest.raises(ParseError) as error:
        parse_file(file, text)
    message = str(error.value)
    assert file in message and "line" in message
    assert SECRET not in message


def test_a_json_file_with_a_minor_error_is_read_leniently() -> None:
    parsed = parse_file("config/payment.json", '{"payment": {"timeout_seconds": 60,}}')
    assert parsed.warning is not None
    assert "JSON" in parsed.warning and "line 1" in parsed.warning
    (change,) = compare_parsed("config/payment.json", parse_file("config/payment.json", '{"payment": {"timeout_seconds": 30}}'), parsed)
    assert (change.key_path, change.old, change.new) == (["payment", "timeout_seconds"], 30, 60)


def test_a_valid_file_has_no_warning() -> None:
    assert parse_file(F, "a: 1\n").warning is None
    assert parse_file("config/payment.json", '{"a": 1}').warning is None


def test_compare_versions_covers_all_files_in_a_stable_order() -> None:
    old = {"config/b.yaml": "x: 1\n", "config/a.yaml": "y: 1\nz: 1\n", "config/gone.yaml": "g: 1\n"}
    new = {"config/b.yaml": "x: 2\n", "config/a.yaml": "y: 2\nz: 2\n", "config/new.yaml": "n: 1\n"}
    result = compare_versions(old, new)
    assert [(c.file, c.key_path, c.type) for c in result] == [
        ("config/a.yaml", ["y"], T.MODIFIED),
        ("config/a.yaml", ["z"], T.MODIFIED),
        ("config/b.yaml", ["x"], T.MODIFIED),
        ("config/gone.yaml", ["g"], T.REMOVED),
        ("config/new.yaml", ["n"], T.ADDED),
    ]
