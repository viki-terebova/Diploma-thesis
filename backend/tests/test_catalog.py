"""Catalog of a configuration repository, `.ariadne/catalog.yaml`.

Requirements checked here:
- the example of section 11.2 is read: team, products, functionalities, keys (optionally with `file:`),
  linked documents as `target:path`, sensitive and harmless keys as patterns;
- a repository without a catalog has an empty catalog;
- an invalid catalog is an error that names the file and the place (fail closed): YAML syntax,
  unknown fields, wrong types, malformed key paths or patterns, documents without a target.
"""

from __future__ import annotations

import pytest

from ariadne_doc_assistant.catalog import CatalogError, DocumentRef, KeyRef, parse_source_catalog
from ariadne_doc_assistant.keypaths import matches

EXAMPLE = """
team: team-a
products:
  - name: Payments
    functionalities:
      - name: Payment time limit
        keys: [payment.timeout_seconds]
        documents: [customer-docs:customer-guide/payments.md]
      - name: Payment retries
        keys:
          - key: payment.max_retries
            file: config/payment.yaml
        documents: [customer-docs:customer-guide/payments.md]
sensitive_keys: [payment.api_key]
harmless_keys: ["**.secretKeyRef.key", "**.image.digest"]
"""


def test_the_example_of_section_11_2_is_read() -> None:
    catalog = parse_source_catalog(EXAMPLE)
    assert catalog.team == "team-a"
    (product,) = catalog.products
    assert product.name == "Payments"
    limit, retries = product.functionalities
    assert limit.name == "Payment time limit"
    assert limit.keys == [KeyRef(key_path=["payment", "timeout_seconds"], file=None)]
    assert limit.documents == [DocumentRef(target="customer-docs", path="customer-guide/payments.md")]
    assert retries.keys == [KeyRef(key_path=["payment", "max_retries"], file="config/payment.yaml")]
    assert matches(catalog.sensitive_keys[0], ["payment", "api_key"])
    assert matches(catalog.harmless_keys[0], ["env", 0, "valueFrom", "secretKeyRef", "key"])
    assert matches(catalog.harmless_keys[1], ["image", "digest"])


def test_a_repository_without_a_catalog_has_an_empty_one() -> None:
    catalog = parse_source_catalog(None)
    assert catalog.team is None
    assert catalog.products == [] and catalog.sensitive_keys == [] and catalog.harmless_keys == []


def test_an_empty_file_is_an_empty_catalog() -> None:
    assert parse_source_catalog("").products == []


@pytest.mark.parametrize(
    ("text", "place"),
    [
        ("team: [unclosed\n", "catalog.yaml"),
        ("team: team-a\nproduct: []\n", "product"),
        ("team: team-a\nsensitive_keys: payment.api_key\n", "sensitive_keys"),
        ("team: team-a\nsensitive_keys: ['payment..api_key']\n", "sensitive_keys"),
        ("team: team-a\nharmless_keys: ['a[']\n", "harmless_keys"),
        ("products:\n  - name: P\n    functionalities:\n      - name: F\n        keys: ['a..b']\n", "keys"),
        ("products:\n  - name: P\n    functionalities:\n      - name: F\n        keys: [a]\n        documents: [no-target.md]\n",
         "documents"),
        ("products:\n  - name: P\n    functionalities:\n      - name: F\n        keys: [{key: a, fil: x}]\n", "fil"),
        ("- just\n- a list\n", "catalog.yaml"),
    ],
    ids=["syntax", "unknown-field", "patterns-not-a-list", "bad-sensitive", "bad-harmless", "bad-key",
         "document-without-target", "unknown-key-field", "not-a-mapping"],
)
def test_an_invalid_catalog_is_an_error_naming_the_place(text: str, place: str) -> None:
    with pytest.raises(CatalogError) as error:
        parse_source_catalog(text)
    assert ".ariadne/catalog.yaml" in str(error.value)
    assert place in str(error.value)
