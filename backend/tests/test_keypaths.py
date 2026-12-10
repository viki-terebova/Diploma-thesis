"""Key paths as lists of parts, their text form, and patterns.

Requirements checked here:
- a path is a list of parts: a map key (text), a list position (number), or a list item paired by
  its identifier (`{"name": "A"}`);
- the text form joins parts with dots; a part with a dot or another special character is written in
  brackets and quotes, e.g. `ingress.annotations["nginx.ingress.kubernetes.io/proxy-body-size"]`;
- text is parsed back to the same parts (catalog entries and markers are written as text);
- patterns: `*` one part, `**` any number of parts, `[]` any item of a list;
- malformed text is refused with an error.
"""

from __future__ import annotations

import pytest

from ariadne_doc_assistant.keypaths import KeyPathError, format_path, matches, parse_path, parse_pattern

CASES = [
    (["payment", "timeout_seconds"], "payment.timeout_seconds"),
    (["ingress", "annotations", "nginx.ingress.kubernetes.io/proxy-body-size"],
     'ingress.annotations["nginx.ingress.kubernetes.io/proxy-body-size"]'),
    (["env", {"name": "DB_HOST"}, "value"], "env[name=DB_HOST].value"),
    (["containers", {"id": 7}, "image"], "containers[id=7].image"),
    (["args", 0], "args[0]"),
    (["matrix", 1, 2], "matrix[1][2]"),
    (["a key with spaces"], '["a key with spaces"]'),
    (["quote\"inside", "x"], '["quote\\"inside"].x'),
    (["env", {"name": "a.b]c"}, "value"], 'env[name="a.b]c"].value'),
    ([0, "name"], "[0].name"),
    (["123"], '["123"]'),  # a map key that looks like a number is not a position
]


@pytest.mark.parametrize(("parts", "text"), CASES)
def test_format_and_parse_are_inverse(parts: list, text: str) -> None:
    assert format_path(parts) == text
    assert parse_path(text) == parts


@pytest.mark.parametrize("text", ["", "a..b", "a.", ".a", 'a["unclosed', "a[name=]", "a[x", "a[-1]", "a[]", "a.*", "**"])
def test_malformed_paths_are_refused(text: str) -> None:
    with pytest.raises(KeyPathError):
        parse_path(text)


@pytest.mark.parametrize(
    ("pattern", "parts", "expected"),
    [
        ("payment.timeout_seconds", ["payment", "timeout_seconds"], True),
        ("payment.timeout_seconds", ["payment", "timeout"], False),
        ("payment.*", ["payment", "timeout_seconds"], True),
        ("payment.*", ["payment", "a", "b"], False),  # * is one part
        ("**.secretKeyRef.key", ["env", {"name": "A"}, "valueFrom", "secretKeyRef", "key"], True),
        ("**.secretKeyRef.key", ["secretKeyRef", "key"], True),  # ** may be empty
        ("**.image.digest", ["image", "tag"], False),
        ("**.tolerations[].key", ["spec", "tolerations", 0, "key"], True),
        ("**.tolerations[].key", ["tolerations", {"key": "node-role"}, "key"], True),
        ("tolerations[].key", ["tolerations", "x", "key"], False),  # [] is a list item, not a map key
        ("env[name=A].value", ["env", {"name": "A"}, "value"], True),
        ("env[name=A].value", ["env", {"name": "B"}, "value"], False),
        ("**", ["anything", 0, "goes"], True),
        ('ingress.annotations["a.b"]', ["ingress", "annotations", "a.b"], True),
        ('ingress.annotations["a.b"]', ["ingress", "annotations", "a", "b"], False),
    ],
)
def test_patterns(pattern: str, parts: list, expected: bool) -> None:
    assert matches(parse_pattern(pattern), parts) is expected


@pytest.mark.parametrize("pattern", ["", "a..b", "a[", "***", "a.**b"])
def test_malformed_patterns_are_refused(pattern: str) -> None:
    with pytest.raises(KeyPathError):
        parse_pattern(pattern)
