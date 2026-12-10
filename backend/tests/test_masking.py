"""Step 3: masking.

Requirements checked here:
- a value is masked if the key name suggests a secret, if the value has the shape of a known secret
  format, if it looks random (high entropy), or if the catalog marks the key as sensitive;
- a masked change stays visible as a change: `*** -> ***`, and both values are masked;
- harmless keys of the catalog cancel only the guesses (key name, entropy), never a known secret format,
  and never a key marked sensitive;
- an image digest `sha256:<64 hex>` is not masked as a random value;
- comments and the change description are masked too; a detected secret is replaced together with the
  whole word around it, so that no part of it is left;
- ordinary values are stored unchanged, as JSON text, so that `"30"` and `30` stay different;
- `masked` records whether the change was masked.
"""

from __future__ import annotations

from ariadne_doc_assistant.compare import MISSING, KeyChangeData
from ariadne_doc_assistant.keypaths import parse_path, parse_pattern
from ariadne_doc_assistant.masking import MASK, Masker
from ariadne_doc_assistant.storage.enums import KeyChangeType as T

AWS_KEY = "AKIAIOSFODNN7EXAMPLE"
RANDOM = "3kJx9QzL2mN8pR4tV7wY1bC5dF0gH6jK"
DIGEST = "sha256:9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
GITHUB_TOKEN = "ghp_1234567890abcdefghijklmnopqrstuvwxyzAB"


def change(path: str, old, new, type: T = T.MODIFIED, comment: str | None = None) -> KeyChangeData:
    return KeyChangeData(file="values.yaml", key_path=parse_path(path), type=type, old=old, new=new, comment=comment)


def masker(sensitive: list[str] = (), harmless: list[str] = ()) -> Masker:
    return Masker(sensitive=[parse_pattern(p) for p in sensitive], harmless=[parse_pattern(p) for p in harmless])


def one(m: Masker, c: KeyChangeData):
    (result,) = m.mask_changes([c])
    return result


# --- values ------------------------------------------------------------------------------------------


def test_ordinary_values_are_kept_as_json_text() -> None:
    m = masker()
    result = one(m, change("payment.timeout_seconds", 30, 60))
    assert (result.old_value, result.new_value, result.masked) == ("30", "60", False)
    assert result.key_path == ["payment", "timeout_seconds"]
    assert result.type == T.MODIFIED
    result = one(m, change("payment.currency", "EUR", "30"))
    assert (result.old_value, result.new_value) == ('"EUR"', '"30"')
    result = one(m, change("payment.enabled", MISSING, None, T.ADDED))
    assert (result.old_value, result.new_value) == (None, "null")
    result = one(m, change("payment.extra", {}, MISSING, T.REMOVED))
    assert (result.old_value, result.new_value) == ("{}", None)


def test_a_secret_key_name_masks_both_values_and_keeps_the_change() -> None:
    result = one(masker(), change("db.password", "hunter2", "correct-horse"))
    assert (result.old_value, result.new_value) == (MASK, MASK)
    assert result.type == T.MODIFIED
    assert result.masked is True


def test_one_secret_value_masks_the_other_value_too() -> None:
    result = one(masker(), change("storage.access", "none", AWS_KEY))
    assert (result.old_value, result.new_value, result.masked) == (MASK, MASK, True)


def test_a_known_secret_format_under_a_neutral_name() -> None:
    assert one(masker(), change("storage.access", AWS_KEY, MISSING, T.REMOVED)).old_value == MASK


def test_a_random_looking_value_under_a_neutral_name() -> None:
    assert one(masker(), change("service.ref", MISSING, RANDOM, T.ADDED)).new_value == MASK


def test_a_secret_in_a_multi_line_value() -> None:
    value = "line one\n-----BEGIN RSA PRIVATE KEY-----\nMIIBOgIBAAJBAK\n"
    assert one(masker(), change("tls.material", MISSING, value, T.ADDED)).new_value == MASK


def test_the_catalog_marks_a_key_as_sensitive() -> None:
    result = one(masker(sensitive=["payment.merchant_id"]), change("payment.merchant_id", "12345", "67890"))
    assert (result.old_value, result.new_value, result.masked) == (MASK, MASK, True)


def test_a_harmless_key_cancels_the_guess_by_key_name() -> None:
    plain = change("postgresql.auth.existingSecret", "db-secret", "db-secret-v2")
    assert one(masker(), plain).masked is True  # guessed from the key name
    result = one(masker(harmless=["**.existingSecret"]), plain)
    assert (result.old_value, result.new_value, result.masked) == ('"db-secret"', '"db-secret-v2"', False)


def test_a_harmless_key_cancels_the_guess_by_entropy() -> None:
    plain = change("build.ref", MISSING, RANDOM, T.ADDED)
    assert one(masker(), plain).masked is True
    assert one(masker(harmless=["build.ref"]), plain).masked is False


def test_a_harmless_key_never_cancels_a_known_secret_format() -> None:
    assert one(masker(harmless=["storage.access"]), change("storage.access", MISSING, AWS_KEY, T.ADDED)).masked is True


def test_sensitive_wins_over_harmless() -> None:
    m = masker(sensitive=["payment.merchant_id"], harmless=["payment.*"])
    assert one(m, change("payment.merchant_id", "1", "2")).masked is True


def test_an_image_digest_is_not_masked() -> None:
    result = one(masker(), change("image.digest", MISSING, DIGEST, T.ADDED))
    assert (result.new_value, result.masked) == (f'"{DIGEST}"', False)


def test_null_and_booleans_are_never_secrets_by_themselves() -> None:
    result = one(masker(), change("feature.enabled", False, True))
    assert (result.old_value, result.new_value, result.masked) == ("false", "true", False)


def test_an_order_change_keeps_the_order_unless_it_contains_a_secret() -> None:
    result = one(masker(), change("middlewares", ["auth", "cors"], ["cors", "auth"], T.ORDER_CHANGED))
    assert (result.old_value, result.new_value) == ('["auth", "cors"]', '["cors", "auth"]')
    result = one(masker(), change("keys", ["a", AWS_KEY], [AWS_KEY, "a"], T.ORDER_CHANGED))
    assert (result.old_value, result.new_value) == (MASK, MASK)


def test_a_description_change_of_a_map_has_no_values() -> None:
    result = one(masker(), change("payment", MISSING, MISSING, T.DESCRIPTION_CHANGED, "Payment settings"))
    assert (result.old_value, result.new_value, result.comment) == (None, None, "Payment settings")


# --- comments and the change description ---------------------------------------------------------------


def test_secrets_in_comments_are_masked() -> None:
    comment = f"Old key was {AWS_KEY}, see the wiki"
    result = one(masker(), change("storage.region", "eu", "us", comment=comment))
    assert result.comment == f"Old key was {MASK} see the wiki"
    assert AWS_KEY not in result.comment
    assert result.masked is True  # something of this change was hidden


def test_an_ordinary_comment_is_kept() -> None:
    result = one(masker(), change("payment.timeout_seconds", 30, 60, comment="Seconds before cancelling"))
    assert (result.comment, result.masked) == ("Seconds before cancelling", False)


def test_mask_text_replaces_the_whole_word_of_a_secret() -> None:
    m = masker()
    assert m.mask_text(f"Rotate key {AWS_KEY} now") == f"Rotate key {MASK} now"
    masked = m.mask_text(f"Token {GITHUB_TOKEN} replaced")
    assert "1234567890" not in masked and masked == f"Token {MASK} replaced"  # the detector reports only "ghp"
    assert m.mask_text("Raise the payment limit to 60 seconds") == "Raise the payment limit to 60 seconds"
    multi = m.mask_text(f"First line\nkey {AWS_KEY}\nlast")
    assert multi == f"First line\nkey {MASK}\nlast"
    assert m.mask_text(None) is None


# --- file changes ---------------------------------------------------------------------------


def file_change(diff: str, block: str = "", snippet: str = "", names: list[str] = ()):
    from ariadne_doc_assistant.extractors.diff import FileChangeData

    return FileChangeData(
        file="config/db.yaml",
        diff=diff,
        blocks=[{"name": block, "before": None, "after": block}],
        snippets=[{"file": "src/db.py", "line": 1, "text": snippet}],
        names=list(names),
    )


def texts(change) -> str:
    parts = [change.diff]
    parts += [b[side] or "" for b in change.blocks for side in ("name", "before", "after")]
    parts += [s["text"] for s in change.snippets]
    parts += change.names
    return "\n".join(parts)


def test_a_detected_secret_never_appears_in_a_masked_file_change():
    line = f'+KEY = "{AWS_KEY}"'
    change = file_change(line, block=line[1:], snippet=line[1:], names=["KEY", AWS_KEY])
    (result,) = masker().mask_file_changes([change], [])
    assert AWS_KEY not in texts(result)
    assert MASK in result.diff
    assert "KEY" in result.names


def test_the_raw_value_of_a_sensitive_key_never_appears_in_a_masked_file_change():
    from ariadne_doc_assistant.compare import parse_file

    old = parse_file("config/db.yaml", "db:\n  password: oldword\n  timeout: 60\n")
    config = parse_file("config/db.yaml", "db:\n  password: plainword\n  timeout: 60\n")
    change = file_change(
        "-  password: oldword\n+  password: plainword\n   timeout: 60",
        block="db:\n  password: plainword\n  timeout: 60",
        snippet='connect(secret="plainword")',
        names=["password", "plainword", "oldword", "timeout"],
    )
    (result,) = masker(sensitive=["db.password"]).mask_file_changes([change], [old, config])
    assert "plainword" not in texts(result)
    assert "oldword" not in texts(result)
    assert "timeout: 60" in result.diff
    assert "timeout" in result.names
