"""Model adapter for OpenAI-compatible servers.

Covers OpenAI, Azure OpenAI with an OpenAI-compatible endpoint, Ollama, and LM Studio. The adapter only
sends the request and returns the answer and the usage; validating the answer belongs to the steps.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

import httpx

from ariadne_doc_assistant.configuration import ModelConfig, model_base_url, secret

SCHEMA_NAME = "answer"
TIMEOUT_SECONDS = 300.0


class ModelUnavailable(Exception):
    """The model server could not be reached or gave no answer; the job is retried."""


@dataclass(frozen=True)
class ModelAnswer:
    text: str
    model: str
    settings: dict[str, Any] = field(default_factory=dict)
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    output_tokens: int | None = None


@runtime_checkable
class ModelAdapter(Protocol):
    def complete(self, parts: list[str], response_schema: dict[str, Any]) -> ModelAnswer: ...


class OpenAICompatibleAdapter:
    def __init__(self, model: ModelConfig, base_url: str, api_key: str | None, timeout: float = TIMEOUT_SECONDS) -> None:
        self.model = model
        self.url = base_url.rstrip("/") + "/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.timeout = timeout

    @classmethod
    def from_environment(cls, model: ModelConfig, environ: Mapping[str, str]) -> OpenAICompatibleAdapter:
        api_key = secret(model.api_key_env, environ) if model.api_key_env else None
        return cls(model, model_base_url(model, environ), api_key, timeout=model.timeout_seconds)

    @property
    def settings(self) -> dict[str, Any]:
        return {"temperature": self.model.temperature, "max_output_tokens": self.model.max_output_tokens}

    def complete(self, parts: list[str], response_schema: dict[str, Any]) -> ModelAnswer:
        """Send the parts in order: the first is the system message, the others form the user message."""
        body = {
            "model": self.model.name,
            "messages": [
                {"role": "system", "content": parts[0]},
                {"role": "user", "content": "\n\n".join(parts[1:])},
            ],
            "temperature": self.model.temperature,
            "max_tokens": self.model.max_output_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": SCHEMA_NAME, "strict": True, "schema": response_schema},
            },
        }
        try:
            response = httpx.post(self.url, json=body, headers=self._headers, timeout=self.timeout)
        except httpx.HTTPError as error:
            raise ModelUnavailable(f"the model server cannot be reached: {type(error).__name__}") from None
        if response.status_code != 200:
            raise ModelUnavailable(f"the model server answered with HTTP {response.status_code}")
        try:
            reply = response.json()
            text = reply["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise ModelUnavailable("the model server gave a reply without an answer") from None
        if not isinstance(text, str):
            raise ModelUnavailable("the model server gave a reply without an answer")
        usage = reply.get("usage") or {}
        details = usage.get("prompt_tokens_details") or {}
        return ModelAnswer(
            text=text,
            model=self.model.name,
            settings=self.settings,
            input_tokens=usage.get("prompt_tokens"),
            cached_input_tokens=details.get("cached_tokens"),
            output_tokens=usage.get("completion_tokens"),
        )
