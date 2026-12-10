"""Configuration component: the file `ariadne.yaml`.

The file never contains secrets, only the names of the environment variables that hold them;
`secret()` reads a value from the environment when it is needed.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from string import Formatter
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from ariadne_doc_assistant.connectors.paths import is_env_file, matches

NAME_PATTERN = r"^[a-z0-9][a-z0-9._-]*$"
ENV_NAME_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]*$"


class ConfigError(Exception):
    """The configuration is missing or invalid; the message names the place."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _link_pattern(value: str | None, placeholders: set[str]) -> str | None:
    """A link pattern must contain exactly its placeholders."""
    if value is None:
        return value
    try:
        names = {name for _, name, _, _ in Formatter().parse(value) if name is not None}
    except ValueError as error:
        raise ValueError(f"is not a valid pattern: {error}") from None
    wanted = ", ".join("{" + p + "}" for p in sorted(placeholders))
    if names != placeholders:
        raise ValueError(f"must contain exactly the placeholders {wanted}")
    return value


class SourceConfig(_Strict):
    """A source repository with configuration."""

    name: str = Field(pattern=NAME_PATTERN)
    url: str = Field(min_length=1)
    branch: str = Field(min_length=1)  # the one tracked branch
    watched_files: list[str] = Field(min_length=1)
    git_token_env: str | None = Field(default=None, pattern=ENV_NAME_PATTERN)
    commit_url: str | None = None
    file_url: str | None = None
    compare_url: str | None = None
    replay: bool = False

    @field_validator("watched_files")
    @classmethod
    def _no_env_files(cls, patterns: list[str]) -> list[str]:
        for pattern in patterns:
            if not pattern.strip():
                raise ValueError("a watched file pattern is empty")
            if is_env_file(pattern.rsplit("/", 1)[-1]):
                raise ValueError(f"{pattern!r}: .env files are never watched")
        return patterns

    @field_validator("commit_url")
    @classmethod
    def _commit_pattern(cls, value: str | None) -> str | None:
        return _link_pattern(value, {"commit"})

    @field_validator("file_url")
    @classmethod
    def _file_pattern(cls, value: str | None) -> str | None:
        return _link_pattern(value, {"commit", "path"})

    @field_validator("compare_url")
    @classmethod
    def _compare_pattern(cls, value: str | None) -> str | None:
        return _link_pattern(value, {"from", "to"})


class TargetConfig(_Strict):
    """A documentation target: a Git repository with Markdown."""

    name: str = Field(pattern=NAME_PATTERN)
    url: str = Field(min_length=1)
    branch: str = Field(min_length=1)
    git_token_env: str | None = Field(default=None, pattern=ENV_NAME_PATTERN)
    commit_url: str | None = None
    file_url: str | None = None
    exclude: list[str] = Field(default_factory=list)  # documents that are never indexed or edited

    @field_validator("exclude")
    @classmethod
    def _no_empty_patterns(cls, patterns: list[str]) -> list[str]:
        if any(not pattern.strip() for pattern in patterns):
            raise ValueError("an exclude pattern is empty")
        return patterns

    def excludes(self, path: str) -> bool:
        return matches(path, self.exclude)

    @field_validator("commit_url")
    @classmethod
    def _commit_pattern(cls, value: str | None) -> str | None:
        return _link_pattern(value, {"commit"})

    @field_validator("file_url")
    @classmethod
    def _file_pattern(cls, value: str | None) -> str | None:
        return _link_pattern(value, {"commit", "path"})


Step = Literal["select_sections", "generate"]
STEPS: tuple[Step, ...] = ("select_sections", "generate")


class ModelConfig(_Strict):
    """An allowed language model behind the OpenAI-compatible adapter."""

    name: str = Field(min_length=1)
    base_url_env: str = Field(default="ARIADNE_MODEL_BASE_URL", pattern=ENV_NAME_PATTERN)
    api_key_env: str | None = Field(default=None, pattern=ENV_NAME_PATTERN)
    location: Literal["local", "external"] = "external"
    steps: list[Step] = Field(default_factory=lambda: list(STEPS), min_length=1)
    price_input_per_million_tokens: float | None = Field(default=None, ge=0)
    price_output_per_million_tokens: float | None = Field(default=None, ge=0)
    temperature: float = Field(default=0, ge=0)
    max_output_tokens: int = Field(default=16000, gt=0)
    max_request_tokens: int = Field(default=30000, gt=0)
    timeout_seconds: float = Field(default=300, gt=0)
    default_for: list[Step] = Field(default_factory=list)  # the steps this model is the default of

    @field_validator("steps", "default_for")
    @classmethod
    def _unique_steps(cls, steps: list[Step]) -> list[Step]:
        if len(set(steps)) != len(steps):
            raise ValueError("a step is named twice")
        return steps

    @model_validator(mode="after")
    def _default_only_for_allowed_steps(self) -> ModelConfig:
        outside = [step for step in self.default_for if step not in self.steps]
        if outside:
            raise ValueError(f"default_for: {self.name} is not allowed for {', '.join(outside)}")
        return self


class Limits(_Strict):
    """Limits and retries; the values are tuned on the development set and recorded with results."""

    search_candidates: int = Field(default=20, gt=0)  # K per key change
    expansion_wordings: int = Field(default=3, ge=0)  # wordings of the model per key change; 0 switches off
    expansion_candidates: int = Field(default=5, gt=0)  # candidates per wording
    model_answer_retries: int = Field(default=3, gt=0)  # invalid answer or blocking check
    job_max_attempts: int = Field(default=3, gt=0)  # technical failure
    push_retries: int = Field(default=3, gt=0)  # push rejected because the branch moved
    job_lease_seconds: int = Field(default=600, gt=0)
    job_max_returns: int = Field(default=3, gt=0)  # lease expired without renewal
    postpone_seconds: int = Field(default=30, gt=0)  # waiting for a write in a shared section
    clone_idle_days: int = Field(default=14, gt=0)  # clones unused this long are deleted


LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


class SignInConfig(_Strict):
    """Sign-in through an OpenID Connect provider, e.g. Keycloak."""

    issuer: str = Field(min_length=1)
    client_id: str = Field(min_length=1)
    client_secret_env: str = Field(pattern=ENV_NAME_PATTERN)
    redirect_uri: str = Field(min_length=1)  # the address of /auth/callback as the browser sees it
    groups_claim: str = "groups"  # a team is a top-level group
    roles_claim: str = "roles"  # a dotted path is allowed, e.g. realm_access.roles
    admin_role: str = "ariadne-admin"
    session_idle_minutes: int = Field(default=30, gt=0)
    session_max_hours: int = Field(default=8, gt=0)

    @field_validator("issuer")
    @classmethod
    def _issuer_address(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("must be an http:// or https:// address with a host")
        return value

    @field_validator("redirect_uri")
    @classmethod
    def _https_outside_localhost(cls, value: str) -> str:
        parts = urlsplit(value)
        if not parts.hostname or parts.scheme not in ("http", "https"):
            raise ValueError("must be an http:// or https:// address with a host")
        if parts.scheme == "http" and parts.hostname not in LOCAL_HOSTS:
            raise ValueError("must use https unless the host is localhost")
        return value


class AriadneConfig(_Strict):
    clones_dir: Path
    sources: list[SourceConfig] = Field(min_length=1)
    documentation_targets: list[TargetConfig] = Field(default_factory=list)
    default_team: str = Field(min_length=1)  # owner of documents without a known owner
    models: list[ModelConfig] = Field(min_length=1)
    limits: Limits = Field(default_factory=Limits)
    sign_in: SignInConfig | None = None  # without it, anyone who reaches the API may use it

    @model_validator(mode="after")
    def _unique_names(self) -> AriadneConfig:
        for kind, names in (
            ("source", [s.name for s in self.sources]),
            ("documentation target", [t.name for t in self.documentation_targets]),
            ("model", [m.name for m in self.models]),
        ):
            duplicates = sorted({n for n in names if names.count(n) > 1})
            if duplicates:
                raise ValueError(f"duplicate {kind} name: {', '.join(duplicates)}")
        return self

    @model_validator(mode="after")
    def _one_default_for_each_step(self) -> AriadneConfig:
        single = len(self.models) == 1 and not self.models[0].default_for
        for step in STEPS:
            if single:
                if step not in self.models[0].steps:
                    raise ValueError(f"models.0.steps: the only model must be allowed for {step}")
                continue
            defaults = [m.name for m in self.models if step in m.default_for]
            if not defaults:
                raise ValueError(f"default_for: no model is the default of {step}")
            if len(defaults) > 1:
                raise ValueError(f"default_for: {', '.join(defaults)} are all the default of {step}; one is allowed")
        return self

    def _model(self, name: str) -> ModelConfig | None:
        return next((m for m in self.models if m.name == name), None)

    def model_for(self, step: Step, requested: str | None = None) -> ModelConfig:
        """The model of a step: the requested one if it is allowed for the step, otherwise the default."""
        if requested is None:
            return next((m for m in self.models if step in m.default_for), self.models[0])
        model = self._model(requested)
        if model is None:
            raise ConfigError(f"the model {requested} is not in the configuration")
        if step not in model.steps:
            raise ConfigError(f"the model {requested} is not allowed for {step}")
        return model

    def default_steps(self, model: ModelConfig) -> list[Step]:
        return [step for step in STEPS if step in model.steps and self.model_for(step).name == model.name]

    def source(self, name: str) -> SourceConfig | None:
        return next((s for s in self.sources if s.name == name), None)

    def target(self, name: str) -> TargetConfig | None:
        return next((t for t in self.documentation_targets if t.name == name), None)


def load_config(path: Path) -> AriadneConfig:
    """Read and validate the configuration file."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise ConfigError(f"{path}: cannot be read ({error.strerror or error})") from error
    try:
        data = YAML(typ="safe", pure=True).load(text)
    except YAMLError as error:
        raise ConfigError(f"{path}: not valid YAML: {error}") from error
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: must be a mapping of settings")
    try:
        return AriadneConfig.model_validate(data)
    except ValidationError as error:
        problems = "; ".join(_describe(e) for e in error.errors())
        raise ConfigError(f"{path}: {problems}") from None


def _describe(error: dict) -> str:
    place = ".".join(str(part) for part in error["loc"]) or "(top level)"
    message = error["msg"]
    if error["type"] == "extra_forbidden":
        message = "unknown field"
    return f"{place}: {message}"


def secret(env_name: str, environ: Mapping[str, str]) -> str:
    """The value of a secret from the environment; a missing or empty one is an error."""
    value = environ.get(env_name)
    if not value:
        raise ConfigError(f"environment variable {env_name} is not set")
    return value


def model_base_url(model: ModelConfig, environ: Mapping[str, str]) -> str:
    """The address of the model server from the environment.

    It must be an http(s) address with a host and without a user name or password (a key belongs in
    `api_key_env`). An error names the variable, never the address.
    """
    value = secret(model.base_url_env, environ)
    try:
        parts = urlsplit(value)
        parts.port  # noqa: B018  (raises ValueError for a port that is not a number)
    except ValueError:
        parts = None
    if parts is None or parts.scheme not in ("http", "https") or not parts.hostname:
        raise ConfigError(f"environment variable {model.base_url_env} must be an http:// or https:// address with a host")
    if parts.username is not None or parts.password is not None:
        raise ConfigError(
            f"environment variable {model.base_url_env} must not contain a user name or password; "
            "put the key in the variable named by model.api_key_env"
        )
    return value
