"""Configuration file `ariadne.yaml`.

Requirements checked here:
- the example of section 11.1 is valid; omitted limits get their defaults;
- the file never contains secrets, only names of environment variables; a secret is read from the
  environment and a missing one is a clear error; a secret never appears in the printed configuration;
- mistakes are rejected with a message that names the place: unknown fields (typos), duplicate names,
  missing required fields, empty watched files, non-positive limits, a link pattern without its
  placeholders or with an unknown one;
- trigger tokens are not in the file at all, they are in the database: `trigger_token_env` is refused;
- `.env` files cannot be watched;
- the address of the model server is not in the file but in an environment variable named by
  `model.base_url_env` (default ARIADNE_MODEL_BASE_URL); it must be an http(s) address without a
  user name or password, and an error never shows the address;
- `models` lists the allowed models with their location, steps, prices, and timeout; `default_for` marks the
  default model of each step at the model, exactly one per step, and may be left out with a single model; the
  identifier of a model is written once; a job may name another model only if it is listed and allowed for
  the step.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ariadne_doc_assistant.configuration import ConfigError, Limits, ModelConfig, load_config, model_base_url, secret

EXAMPLE = """
clones_dir: /var/lib/ariadne/clones

sources:
  - name: payment-config
    url: https://git.example.com/team-a/payment-config.git
    branch: main
    watched_files: [config/*.yaml]
    git_token_env: GIT_TOKEN_PAYMENT
    commit_url: https://git.example.com/team-a/payment-config/-/commit/{commit}
    file_url: https://git.example.com/team-a/payment-config/-/blob/{commit}/{path}
    compare_url: https://git.example.com/team-a/payment-config/-/compare/{from}...{to}

  - name: payment-config-replay
    url: https://git.example.com/team-a/payment-config.git
    branch: main
    watched_files: [config/*.yaml]
    replay: true
    git_token_env: GIT_TOKEN_PAYMENT

documentation_targets:
  - name: customer-docs
    url: https://git.example.com/team-b/customer-docs.git
    branch: main
    git_token_env: GIT_TOKEN_DOCS
    commit_url: https://git.example.com/team-b/customer-docs/-/commit/{commit}
    file_url: https://git.example.com/team-b/customer-docs/-/blob/{commit}/{path}

default_team: team-docs

models:
  - name: small-model
    base_url_env: ARIADNE_MODEL_BASE_URL
    api_key_env: ARIADNE_MODEL_API_KEY
    location: external
    steps: [select_sections]
    price_input_per_million_tokens: 0.15
    price_output_per_million_tokens: 0.6
    temperature: 0
    max_output_tokens: 4000
    max_request_tokens: 30000
    timeout_seconds: 120
    default_for: [select_sections]
  - name: large-model
    base_url_env: ARIADNE_MODEL_BASE_URL
    api_key_env: ARIADNE_MODEL_API_KEY
    steps: [select_sections, generate]
    default_for: [generate]

limits:
  search_candidates: 20
  model_answer_retries: 3
  job_max_attempts: 3
  push_retries: 3
  job_lease_seconds: 600
  job_max_returns: 3
  postpone_seconds: 30
  clone_idle_days: 14
"""


def write(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "ariadne.yaml"
    path.write_text(content, encoding="utf-8")
    return path


def test_the_example_of_section_11_is_valid(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, EXAMPLE))
    assert config.clones_dir == Path("/var/lib/ariadne/clones")
    assert [s.name for s in config.sources] == ["payment-config", "payment-config-replay"]
    live, replay = config.sources
    assert live.branch == "main"
    assert live.watched_files == ["config/*.yaml"]
    assert live.replay is False and replay.replay is True
    assert live.commit_url.format(commit="abc") == "https://git.example.com/team-a/payment-config/-/commit/abc"
    assert live.file_url == "https://git.example.com/team-a/payment-config/-/blob/{commit}/{path}"
    assert live.compare_url == "https://git.example.com/team-a/payment-config/-/compare/{from}...{to}"
    assert replay.commit_url is None and replay.file_url is None and replay.compare_url is None
    target = config.documentation_targets[0]
    assert target.name == "customer-docs"
    assert target.commit_url == "https://git.example.com/team-b/customer-docs/-/commit/{commit}"
    assert target.file_url == "https://git.example.com/team-b/customer-docs/-/blob/{commit}/{path}"
    assert config.default_team == "team-docs"
    assert config.models[0].max_request_tokens == 30000
    assert config.limits.search_candidates == 20
    assert config.source("payment-config") is live
    assert config.source("unknown") is None


def test_omitted_limits_get_their_defaults(tmp_path: Path) -> None:
    # The values are placeholders tuned on the development set, so only the rule is checked.
    content = EXAMPLE.split("limits:")[0]
    assert load_config(write(tmp_path, content)).limits == Limits()
    partial = EXAMPLE.split("limits:")[0] + "limits:\n  push_retries: 7\n"
    limits = load_config(write(tmp_path, partial)).limits
    assert limits == Limits().model_copy(update={"push_retries": 7})


def test_secrets_come_from_the_environment(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, EXAMPLE))
    environ = {"GIT_TOKEN_PAYMENT": "s3cret-token"}
    assert secret(config.sources[0].git_token_env, environ) == "s3cret-token"
    with pytest.raises(ConfigError, match="GIT_TOKEN_DOCS"):
        secret(config.documentation_targets[0].git_token_env, environ)
    with pytest.raises(ConfigError, match="GIT_TOKEN_PAYMENT"):
        secret("GIT_TOKEN_PAYMENT", {"GIT_TOKEN_PAYMENT": ""})


def test_a_secret_value_in_the_file_is_rejected(tmp_path: Path) -> None:
    content = EXAMPLE.replace("git_token_env: GIT_TOKEN_PAYMENT", "git_token: abc123")
    with pytest.raises(ConfigError, match="git_token"):
        load_config(write(tmp_path, content))


def test_trigger_tokens_are_not_in_the_file(tmp_path: Path) -> None:
    content = EXAMPLE.replace("    replay: true\n", "    replay: true\n    trigger_token_env: TRIGGER_TOKEN_REPLAY\n")
    with pytest.raises(ConfigError, match="trigger_token_env"):
        load_config(write(tmp_path, content))


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (("    branch: main\n    watched_files: [config/*.yaml]\n    git_token_env: GIT_TOKEN_PAYMENT\n    commit",
          "    branch: main\n    watched_file: [config/*.yaml]\n    git_token_env: GIT_TOKEN_PAYMENT\n    commit"),
         "watched_file"),
        (("name: payment-config-replay", "name: payment-config"), "payment-config"),
        (("default_team: team-docs\n", ""), "default_team"),
        (("watched_files: [config/*.yaml]\n    git_token_env: GIT_TOKEN_PAYMENT\n    commit",
          "watched_files: []\n    git_token_env: GIT_TOKEN_PAYMENT\n    commit"),
         "watched_files"),
        (("job_lease_seconds: 600", "job_lease_seconds: 0"), "job_lease_seconds"),
        (("payment-config/-/commit/{commit}", "payment-config/-/commit/"), "commit_url"),
        (("payment-config/-/blob/{commit}/{path}", "payment-config/-/blob/{commit}/"), "file_url"),
        (("payment-config/-/blob/{commit}/{path}", "payment-config/-/blob/main/{path}"), "file_url"),
        (("payment-config/-/compare/{from}...{to}", "payment-config/-/compare/{from}"), "compare_url"),
        (("payment-config/-/commit/{commit}", "payment-config/-/commit/{sha}"), "commit_url"),
        (("customer-docs/-/commit/{commit}", "customer-docs/-/commit/"), "commit_url"),
        (("customer-docs/-/blob/{commit}/{path}", "customer-docs/-/blob/{commit}/{path}?ref={branch}"), "file_url"),
        (("customer-docs/-/blob/{commit}/{path}", "customer-docs/-/blob/{commit/{path}"), "file_url"),
        (("watched_files: [config/*.yaml]\n    replay", "watched_files: [config/.env]\n    replay"), ".env"),
        (("watched_files: [config/*.yaml]\n    replay", "watched_files: [\"**/.env.*\"]\n    replay"), ".env"),
        (("name: payment-config\n", "name: Payment Config!\n"), "name"),
    ],
    ids=["unknown-field", "duplicate-source", "missing-default-team", "empty-watched-files",
         "zero-limit", "commit-url-without-placeholder", "file-url-without-path", "file-url-without-commit",
         "compare-url-without-to", "unknown-placeholder", "target-commit-url-without-placeholder",
         "target-file-url-unknown-placeholder", "broken-pattern", "env-file", "env-pattern", "bad-name"],
)
def test_mistakes_are_rejected_with_the_place(tmp_path: Path, change: tuple[str, str], expected: str) -> None:
    old, new = change
    assert EXAMPLE.count(old) >= 1, "the test changes text that exists"
    with pytest.raises(ConfigError, match=expected.replace(".", r"\.")):
        load_config(write(tmp_path, EXAMPLE.replace(old, new, 1)))


def test_duplicate_documentation_target_names_are_rejected(tmp_path: Path) -> None:
    target = """  - name: customer-docs
    url: https://git.example.com/team-b/customer-docs.git
    branch: main
"""
    content = EXAMPLE.replace("default_team:", target + "\ndefault_team:")
    with pytest.raises(ConfigError, match="customer-docs"):
        load_config(write(tmp_path, content))


def test_a_missing_or_broken_file_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="ariadne.yaml"):
        load_config(tmp_path / "ariadne.yaml")
    with pytest.raises(ConfigError, match="ariadne.yaml"):
        load_config(write(tmp_path, "sources: [unclosed"))


def test_the_printed_configuration_contains_no_secret(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, EXAMPLE))
    printed = repr(config) + str(config)
    assert "s3cret" not in printed  # nothing secret was loaded at all
    assert "GIT_TOKEN_PAYMENT" in printed  # only the name of the variable


def test_model_address_comes_from_the_environment(tmp_path: Path) -> None:
    model = load_config(write(tmp_path, EXAMPLE)).models[0]
    assert model.base_url_env == "ARIADNE_MODEL_BASE_URL"
    assert model.api_key_env == "ARIADNE_MODEL_API_KEY"
    assert model_base_url(model, {"ARIADNE_MODEL_BASE_URL": "http://192.168.1.20:1234/v1"}) == "http://192.168.1.20:1234/v1"
    assert model_base_url(model, {"ARIADNE_MODEL_BASE_URL": "https://models.example.com/v1"}) == "https://models.example.com/v1"


def test_model_address_variable_has_a_default_name(tmp_path: Path) -> None:
    content = EXAMPLE.replace("    base_url_env: ARIADNE_MODEL_BASE_URL\n", "", 1)
    assert content != EXAMPLE
    assert load_config(write(tmp_path, content)).models[0].base_url_env == "ARIADNE_MODEL_BASE_URL"


def test_model_address_in_the_file_is_rejected(tmp_path: Path) -> None:
    content = EXAMPLE.replace("    base_url_env: ARIADNE_MODEL_BASE_URL\n", "    base_url: http://192.168.1.20:1234/v1\n", 1)
    assert content != EXAMPLE
    with pytest.raises(ConfigError, match=r"models\.0\.base_url"):
        load_config(write(tmp_path, content))


@pytest.mark.parametrize("value", [None, ""])
def test_missing_model_address_is_an_error(tmp_path: Path, value) -> None:
    model = load_config(write(tmp_path, EXAMPLE)).models[0]
    environ = {} if value is None else {"ARIADNE_MODEL_BASE_URL": value}
    with pytest.raises(ConfigError, match="ARIADNE_MODEL_BASE_URL"):
        model_base_url(model, environ)


@pytest.mark.parametrize("value", [
    "192.168.1.20:1234/v1",                       # no scheme
    "ftp://192.168.1.20/v1",                      # not http(s)
    "http:///v1",                                 # no host
    "http://user:hidden-secret@192.168.1.20/v1",  # credentials belong in api_key_env
    "http://hidden-secret@192.168.1.20/v1",
])
def test_invalid_model_address_is_an_error_without_the_address(tmp_path: Path, value) -> None:
    model = load_config(write(tmp_path, EXAMPLE)).models[0]
    with pytest.raises(ConfigError) as error:
        model_base_url(model, {"ARIADNE_MODEL_BASE_URL": value})
    message = str(error.value)
    assert "ARIADNE_MODEL_BASE_URL" in message
    assert value not in message and "hidden-secret" not in message and "192.168" not in message


def test_a_documentation_target_may_exclude_documents(tmp_path: Path) -> None:
    assert load_config(write(tmp_path, EXAMPLE)).documentation_targets[0].exclude == []
    content = EXAMPLE.replace("    git_token_env: GIT_TOKEN_DOCS\n",
                              "    git_token_env: GIT_TOKEN_DOCS\n    exclude: [CHANGELOG.md, \"generated/**\"]\n")
    assert load_config(write(tmp_path, content)).documentation_targets[0].exclude == ["CHANGELOG.md", "generated/**"]


def test_an_empty_exclude_pattern_is_rejected(tmp_path: Path) -> None:
    content = EXAMPLE.replace("    git_token_env: GIT_TOKEN_DOCS\n",
                              "    git_token_env: GIT_TOKEN_DOCS\n    exclude: [\" \"]\n")
    with pytest.raises(ConfigError, match="exclude"):
        load_config(write(tmp_path, content))


def test_a_documentation_target_has_no_comparison_pattern(tmp_path: Path) -> None:
    content = EXAMPLE.replace("    git_token_env: GIT_TOKEN_DOCS\n",
                              "    git_token_env: GIT_TOKEN_DOCS\n    compare_url: https://x/{from}...{to}\n")
    with pytest.raises(ConfigError, match="compare_url"):
        load_config(write(tmp_path, content))


# --- allowed models -------------------------------------------------------------

SINGLE = EXAMPLE.split("models:")[0] + """models:
  - name: only-model
"""


def test_each_step_has_its_default_model(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, EXAMPLE))
    small, large = config.models
    assert config.model_for("select_sections") is small
    assert config.model_for("generate") is large
    assert (small.location, small.steps, small.timeout_seconds) == ("external", ["select_sections"], 120)
    assert (small.price_input_per_million_tokens, small.price_output_per_million_tokens) == (0.15, 0.6)


def test_omitted_model_settings_get_their_defaults(tmp_path: Path) -> None:
    large = load_config(write(tmp_path, EXAMPLE)).models[1]
    # The defaults: the safer location, every step, and no price that nobody measured.
    assert large.location == "external"
    assert large.steps == ["select_sections", "generate"]
    assert (large.price_input_per_million_tokens, large.price_output_per_million_tokens) == (None, None)
    # Tunable values (section 11.1): an omitted one is the same as the default of a model without settings.
    default = ModelConfig(name="large-model", base_url_env=large.base_url_env, api_key_env=large.api_key_env,
                          steps=large.steps, default_for=large.default_for)
    assert large == default


def test_the_identifier_of_a_model_is_written_once() -> None:
    assert EXAMPLE.count("large-model") == 1 and EXAMPLE.count("small-model") == 1


def test_a_single_model_is_the_default_of_every_step_without_default_for(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, SINGLE))
    [only] = config.models
    assert config.model_for("select_sections") is only
    assert config.model_for("generate") is only


def test_a_single_model_must_be_allowed_for_every_step(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="generate"):
        load_config(write(tmp_path, SINGLE + "    steps: [select_sections]\n"))


def test_a_job_may_name_another_allowed_model(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, EXAMPLE))
    assert config.model_for("select_sections", "large-model") is config.models[1]
    with pytest.raises(ConfigError, match="unknown-model"):
        config.model_for("generate", "unknown-model")
    with pytest.raises(ConfigError, match="small-model.*generate"):
        config.model_for("generate", "small-model")


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (("    default_for: [generate]\n", ""), "generate"),
        (("    default_for: [generate]\n", "    default_for: [select_sections, generate]\n"), "select_sections"),
        (("    default_for: [select_sections]\n", "    default_for: [generate]\n"), "default_for"),
        (("  - name: large-model\n", "  - name: small-model\n"), "small-model"),
        (("default_team: team-docs\n", "default_team: team-docs\ndefault_models:\n  generate: large-model\n"), "default_models"),
        (("    steps: [select_sections]\n", "    steps: [review]\n"), "steps"),
        (("    steps: [select_sections]\n", "    steps: []\n"), "steps"),
        (("    steps: [select_sections]\n", "    steps: [select_sections, select_sections]\n"), "steps"),
        (("    location: external\n", "    location: cloud\n"), "location"),
        (("    price_input_per_million_tokens: 0.15\n", "    price_input_per_million_tokens: -1\n"), "price_input"),
        (("    timeout_seconds: 120\n", "    timeout_seconds: 0\n"), "timeout_seconds"),
        (("models:\n  - name: small-model", "model:\n  - name: small-model"), "model"),
    ],
    ids=["a-step-without-default", "two-defaults-for-a-step", "default-for-a-step-not-allowed", "duplicate-name",
         "old-default-models-block",
         "unknown-step", "no-step", "step-twice", "unknown-location", "negative-price", "zero-timeout", "old-model-block"],
)
def test_model_mistakes_are_rejected_with_the_place(tmp_path: Path, change: tuple[str, str], expected: str) -> None:
    old, new = change
    assert EXAMPLE.count(old) >= 1, "the test changes text that exists"
    with pytest.raises(ConfigError, match=expected):
        load_config(write(tmp_path, EXAMPLE.replace(old, new, 1)))
