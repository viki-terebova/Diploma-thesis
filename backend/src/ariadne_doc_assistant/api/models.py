"""The allowed models for the screens. Never addresses or keys."""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from ariadne_doc_assistant.configuration import AriadneConfig

router = APIRouter(prefix="/api")


class ModelOut(BaseModel):
    name: str
    location: str
    steps: list[str]
    price_input_per_million_tokens: float | None
    price_output_per_million_tokens: float | None
    default_for: list[str]


@router.get("/models", response_model=list[ModelOut])
def list_models(request: Request) -> list[ModelOut]:
    config: AriadneConfig = request.app.state.config
    return [
        ModelOut(name=m.name, location=m.location, steps=list(m.steps),
                 price_input_per_million_tokens=m.price_input_per_million_tokens,
                 price_output_per_million_tokens=m.price_output_per_million_tokens,
                 default_for=config.default_steps(m))
        for m in config.models
    ]
