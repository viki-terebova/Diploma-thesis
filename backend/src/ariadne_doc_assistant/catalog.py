"""Catalog of a configuration repository, `.ariadne/catalog.yaml`.

An invalid catalog is an error, never ignored: masking and the links depend on it (fail closed).
A repository without a catalog has an empty one.
"""

from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from ruamel.yaml import YAML

from ariadne_doc_assistant.keypaths import KeyPathError, Part, parse_path, parse_pattern

CATALOG_FILE = ".ariadne/catalog.yaml"


class CatalogError(Exception):
    """The catalog cannot be used; the message names the file and the place."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class KeyRef(_Strict):
    """A configuration key; without `file`, the key in every watched file of the repository."""

    key_path: list[Part]
    file: str | None = None


class DocumentRef(_Strict):
    """A document as `target:path`."""

    target: str
    path: str


class Functionality(_Strict):
    name: str
    keys: list[KeyRef] = Field(default_factory=list)
    documents: list[DocumentRef] = Field(default_factory=list)


class Product(_Strict):
    name: str
    functionalities: list[Functionality] = Field(default_factory=list)


class SourceCatalog(_Strict):
    team: str | None = None
    products: list[Product] = Field(default_factory=list)
    sensitive_keys: list[list[Any]] = Field(default_factory=list)  # patterns
    harmless_keys: list[list[Any]] = Field(default_factory=list)  # patterns


# --- the file format --------------------------------------------------------------------------------


class _KeyEntry(_Strict):
    key: str
    file: str | None = None


class _FunctionalityFile(_Strict):
    name: str = Field(min_length=1)
    keys: list[str | _KeyEntry] = Field(default_factory=list)
    documents: list[str] = Field(default_factory=list)

    @field_validator("keys")
    @classmethod
    def _keys(cls, keys: list[str | _KeyEntry]) -> list[str | _KeyEntry]:
        for entry in keys:
            _path(entry if isinstance(entry, str) else entry.key)
        return keys

    @field_validator("documents")
    @classmethod
    def _documents(cls, documents: list[str]) -> list[str]:
        for document in documents:
            target, sep, path = document.partition(":")
            if not sep or not target or not path:
                raise ValueError(f"{document!r} must be written as target:path")
        return documents


class _ProductFile(_Strict):
    name: str = Field(min_length=1)
    functionalities: list[_FunctionalityFile] = Field(default_factory=list)


class _CatalogFile(_Strict):
    team: str | None = None
    products: list[_ProductFile] = Field(default_factory=list)
    sensitive_keys: list[str] = Field(default_factory=list)
    harmless_keys: list[str] = Field(default_factory=list)

    @field_validator("sensitive_keys", "harmless_keys")
    @classmethod
    def _patterns(cls, patterns: list[str]) -> list[str]:
        for pattern in patterns:
            try:
                parse_pattern(pattern)
            except KeyPathError as error:
                raise ValueError(str(error)) from None
        return patterns


def _path(text: str) -> list[Part]:
    try:
        return parse_path(text)
    except KeyPathError as error:
        raise ValueError(str(error)) from None


def parse_source_catalog(text: str | None, file: str = CATALOG_FILE) -> SourceCatalog:
    if text is None:
        return SourceCatalog()
    try:
        data = YAML(typ="safe", pure=True).load(text)
    except Exception as error:  # ruamel raises several error types
        raise CatalogError(f"{file}: not valid YAML: {' '.join(str(error).split())}") from None
    if data is None:
        return SourceCatalog()
    if not isinstance(data, dict):
        raise CatalogError(f"{file}: must be a mapping")
    try:
        parsed = _CatalogFile.model_validate(data)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {'unknown field' if e['type'] == 'extra_forbidden' else e['msg']}"
            for e in error.errors()
        )
        raise CatalogError(f"{file}: {problems}") from None
    return SourceCatalog(
        team=parsed.team,
        products=[
            Product(
                name=p.name,
                functionalities=[
                    Functionality(
                        name=f.name,
                        keys=[
                            KeyRef(key_path=parse_path(k), file=None)
                            if isinstance(k, str)
                            else KeyRef(key_path=parse_path(k.key), file=k.file)
                            for k in f.keys
                        ],
                        documents=[DocumentRef(target=d.partition(":")[0], path=d.partition(":")[2]) for d in f.documents],
                    )
                    for f in p.functionalities
                ],
            )
            for p in parsed.products
        ],
        sensitive_keys=[parse_pattern(p) for p in parsed.sensitive_keys],
        harmless_keys=[parse_pattern(p) for p in parsed.harmless_keys],
    )


# --- the catalog of a documentation repository ---------------------

CHANGELOG_PREFIXES = ("CHANGELOG", "RELEASE_NOTES")


class OwnerEntry(_Strict):
    path: str = Field(min_length=1)
    team: str = Field(min_length=1)
    type: Literal["changelog"] | None = None


class DocumentationCatalog(_Strict):
    owners: list[OwnerEntry] = Field(default_factory=list)

    def _entry(self, path: str) -> OwnerEntry | None:
        found = None
        for entry in self.owners:
            if _glob(entry.path, path):
                found = entry  # the last matching entry wins
        return found

    def owner_of(self, path: str) -> str | None:
        entry = self._entry(path)
        return entry.team if entry is not None else None

    def is_changelog(self, path: str) -> bool:
        entry = self._entry(path)
        return (entry is not None and entry.type == "changelog") or path.rsplit("/", 1)[-1].startswith(CHANGELOG_PREFIXES)


def _glob(pattern: str, path: str) -> bool:
    return _glob_parts(pattern.split("/"), path.split("/"))


def _glob_parts(pattern: list[str], parts: list[str]) -> bool:
    if not pattern:
        return not parts
    head, rest = pattern[0], pattern[1:]
    if head == "**":
        return any(_glob_parts(rest, parts[i:]) for i in range(len(parts) + 1))
    return bool(parts) and fnmatchcase(parts[0], head) and _glob_parts(rest, parts[1:])


def parse_documentation_catalog(text: str | None, file: str = CATALOG_FILE) -> DocumentationCatalog:
    if text is None:
        return DocumentationCatalog()
    try:
        data = YAML(typ="safe", pure=True).load(text)
    except Exception as error:  # ruamel raises several error types
        raise CatalogError(f"{file}: not valid YAML: {' '.join(str(error).split())}") from None
    if data is None:
        return DocumentationCatalog()
    if not isinstance(data, dict):
        raise CatalogError(f"{file}: must be a mapping")
    try:
        return DocumentationCatalog.model_validate(data)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {'unknown field' if e['type'] == 'extra_forbidden' else e['msg']}"
            for e in error.errors()
        )
        raise CatalogError(f"{file}: {problems}") from None
