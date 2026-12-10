"""Step 3: masking with detect-secrets.

A value is masked when:
- the key name suggests a secret (the keyword detector, a *guess*),
- the value looks random (the high-entropy detectors, a *guess*),
- the value has the shape of a known secret format (every other detector),
- or the catalog marks the key as sensitive.

Harmless keys of the catalog cancel only the guesses; a known format or a sensitive mark always masks
. An image digest `sha256:<64 hex>` is never a random value. If one value of a key
change is masked, both are, so that `*** -> ***` reveals nothing. In free text (comments,
the change description) every detected secret is replaced together with the whole word around it,
because some detectors report only a part of the secret.

In a file change the raw values of the masked keys of the configuration files are replaced too,
wherever they appear: in the diff, in the blocks, and in the snippets.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Any

from detect_secrets.core.scan import _is_filtered_out, _scan_line
from detect_secrets.settings import default_settings, get_plugins
from detect_secrets.util.code_snippet import get_code_snippet

from ariadne_doc_assistant.compare import MISSING, KeyChangeData, compare_parsed
from ariadne_doc_assistant.keypaths import Part, matches
from ariadne_doc_assistant.storage.enums import KeyChangeType

MASK = "***"
_KEYWORD = "KeywordDetector"
_ENTROPY = {"Base64HighEntropyString", "HexHighEntropyString"}
_NOT_A_FORMAT = {"IPPublicDetector"}  # a public address is not a secret format; treated as a guess
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_SCAN_FILE = "values.yaml"  # the keyword detector uses the rules of YAML files


@dataclass(frozen=True)
class Finding:
    detector: str
    value: str

    @property
    def is_guess(self) -> bool:
        return self.detector == _KEYWORD or self.detector in _ENTROPY or self.detector in _NOT_A_FORMAT


@dataclass
class MaskedKeyChange:
    file: str
    key_path: list[Part]
    type: KeyChangeType
    old_value: str | None
    new_value: str | None
    comment: str | None
    masked: bool


def _scan(line: str) -> Iterator[Finding]:
    context = get_code_snippet(lines=[line], line_number=1)
    for plugin in get_plugins():
        for secret in _scan_line(
            plugin=plugin, filename=_SCAN_FILE, line=line, line_number=0, enable_eager_search=False, context=context
        ):
            if not _is_filtered_out(
                required_filter_parameters=["context"],
                filename=secret.filename,
                secret=secret.secret_value,
                plugin=plugin,
                line=line,
                context=context,
            ):
                yield Finding(type(plugin).__name__, secret.secret_value or "")


def detectors_in_line(line: str) -> list[str]:
    """The detectors that find a secret in one line of free text, each once; the values are not returned."""
    with default_settings():
        return list(dict.fromkeys(f.detector for f in _scan(line)))


def _render(change: KeyChangeData, value: Any) -> str | None:
    """A value as JSON text, so that `"30"` and `30` stay different; None when there is no value."""
    if value is MISSING:
        return None
    if value is None and change.type == KeyChangeType.ORDER_CHANGED:
        return None  # a reorder of items that are not scalars has no values to show
    return json.dumps(value, ensure_ascii=False, default=str)


def _texts(value: Any) -> list[str]:
    """The text forms of a value to scan; null and booleans are never secrets by themselves."""
    if value is MISSING or value is None or isinstance(value, bool):
        return []
    if isinstance(value, (list, dict)):
        items = value.values() if isinstance(value, dict) else value
        return [t for item in items for t in _texts(item)]
    return [str(value)]


def _key_name(parts: list[Part]) -> str:
    for part in reversed(parts):
        if isinstance(part, str):
            return part
    return "value"


class Masker:
    def __init__(self, sensitive: list[list[Any]], harmless: list[list[Any]]) -> None:
        self.sensitive = sensitive
        self.harmless = harmless

    # --- values --------------------------------------------------------------------------------

    def _value_is_secret(self, parts: list[Part], value: Any) -> tuple[bool, bool]:
        """(is masked by a known format, is masked by a guess) for one value."""
        texts = _texts(value)
        if not texts:
            return False, False
        name = _key_name(parts)
        known = guess = False
        for text in texts:
            for line in text.splitlines() or [text]:
                findings = list(_scan(f"{name}: {line}"))
                quoted = line.replace("\\", "\\\\").replace('"', '\\"')
                findings += list(_scan(f'value: "{quoted}"'))
                for finding in findings:
                    if finding.detector in _ENTROPY and _DIGEST.match(text.strip()):
                        continue
                    if finding.is_guess:
                        guess = True
                    else:
                        known = True
        return known, guess

    def _key_is_masked(self, change: KeyChangeData) -> bool:
        parts = change.key_path
        if any(matches(p, parts) for p in self.sensitive):
            return True
        harmless = any(matches(p, parts) for p in self.harmless)
        for value in (change.old, change.new):
            known, guess = self._value_is_secret(parts, value)
            if known or (guess and not harmless):
                return True
        return False

    # --- text ------------------------------------------------------------------------------------

    def _mask_line(self, line: str) -> str:
        secrets = {f.value for f in _scan(line) if f.value}
        for secret in sorted(secrets, key=len, reverse=True):
            start = line.find(secret)
            while start >= 0:
                begin = start
                while begin > 0 and not line[begin - 1].isspace():
                    begin -= 1
                end = start + len(secret)
                while end < len(line) and not line[end].isspace():
                    end += 1
                line = line[:begin] + MASK + line[end:]
                start = line.find(secret, begin + len(MASK))
        return line

    def mask_text(self, text: str | None) -> str | None:
        """Free text with every detected secret replaced, together with the word around it."""
        if text is None:
            return None
        with default_settings():
            return "\n".join(self._mask_line(line) for line in text.split("\n"))

    # --- file changes ------------------------------------------------------------------------

    def secret_values(self, configurations: list[Any]) -> list[str]:
        """The raw values of the masked keys of parsed configuration files, longest first."""
        values: set[str] = set()
        with default_settings():
            for parsed in configurations:
                for change in compare_parsed(parsed.file, None, parsed):
                    if self._key_is_masked(change):
                        for text in _texts(change.new):
                            values.update(line.strip() for line in text.splitlines() if line.strip())
        return sorted(values, key=len, reverse=True)

    def mask_file_changes(self, changes: list[Any], configurations: list[Any]) -> list[Any]:
        """File changes with every detected secret and every raw value of a masked key replaced (fail closed)."""
        values = self.secret_values(configurations)
        pattern = None if not values else re.compile(
            "|".join(rf"(?<![\w-]){re.escape(v)}(?![\w-])" for v in values))

        def mask(text: str | None) -> str | None:
            if text is None:
                return None
            if pattern is not None:
                text = pattern.sub(MASK, text)
            return self.mask_text(text)

        return [
            replace(change,
                    diff=mask(change.diff),
                    blocks=[{**b, "name": mask(b["name"]), "before": mask(b["before"]), "after": mask(b["after"])}
                            for b in change.blocks],
                    snippets=[{**s, "text": mask(s["text"])} for s in change.snippets],
                    names=[name for name in change.names if mask(name) == name])
            for change in changes
        ]

    # --- key changes -------------------------------------------------------------------------------

    def mask_changes(self, changes: list[KeyChangeData]) -> list[MaskedKeyChange]:
        result = []
        with default_settings():
            for change in changes:
                masked_values = self._key_is_masked(change)
                comment = None
                if change.comment is not None:
                    comment = "\n".join(self._mask_line(line) for line in change.comment.split("\n"))
                result.append(
                    MaskedKeyChange(
                        file=change.file,
                        key_path=list(change.key_path),
                        type=change.type,
                        old_value=None if change.old is MISSING else (MASK if masked_values else _render(change, change.old)),
                        new_value=None if change.new is MISSING else (MASK if masked_values else _render(change, change.new)),
                        comment=comment,
                        masked=masked_values or comment != change.comment,
                    )
                )
        return result
