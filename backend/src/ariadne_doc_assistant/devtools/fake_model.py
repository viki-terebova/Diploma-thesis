"""A fake model for the demo without a model server. Not a language model and never for the evaluation.

It serves the OpenAI-compatible `POST /v1/chat/completions` inside the compose network and answers by fixed
rules, reading the requests that steps 4 and 6 build:

- step 4: a candidate is affected when its text contains an old value or the last part of a changed key;
  without an affected candidate, there is a gap;
- wordings for the search of step 4: the last part of each changed key, in words;
- step 6: old values are replaced by the new ones, each marked as a suggestion to verify, with the key
  change as its source; a gap gets one new section that names each key and its new value.

Masked key changes are ignored. Every reason starts with "Demo fake model:", and only the model name
`demo-fake` is answered, so its output is always recognizable.

    python -m ariadne_doc_assistant.devtools.fake_model [--port 8080]
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse

MODEL = "demo-fake"
PREFIX = "Demo fake model:"
MASK = "***"

_KEY_LINE = re.compile(
    r"^- (k\d+): file (.+?), key (.+?), .+?, old value (.*?), new value (.*?)(?:, comment: .*)?$", re.MULTILINE)
_BLOCK = re.compile(r"^### ([cs]\d+)\n.*?^Text:\n<<<\n(.*?)\n>>>", re.MULTILINE | re.DOTALL)


class Refused(Exception):
    pass


@dataclass(frozen=True)
class _Key:
    ref: str
    name: str
    old: str | None
    new: str | None

    @property
    def short_name(self) -> str:
        return re.sub(r"\[\d+\]$", "", self.name.rsplit(".", 1)[-1])


def _plain(value: str) -> str | None:
    """A value as it may appear in prose: JSON strings without quotes; none, masked, or structured values are None."""
    if value in ("(none)", MASK) or MASK in value:
        return None
    try:
        parsed = json.loads(value)
    except ValueError:
        return value
    if isinstance(parsed, str):
        return parsed
    if isinstance(parsed, (int, float)) and not isinstance(parsed, bool):
        return value
    return None


def _keys(text: str) -> list[_Key]:
    keys = []
    for ref, _, name, old, new in _KEY_LINE.findall(text):
        if MASK in old or MASK in new:
            continue
        keys.append(_Key(ref, name, _plain(old), _plain(new)))
    return keys


def _occurs(value: str, text: str) -> bool:
    return re.search(rf"(?<![\w.]){re.escape(value)}(?!\w)", text, re.IGNORECASE) is not None


def _replace(value: str, new: str, text: str) -> str:
    return re.sub(rf"(?<![\w.]){re.escape(value)}(?!\w)", lambda _: new, text)


def _select(text: str) -> dict[str, Any]:
    keys = _keys(text)
    candidates = []
    for ref, block in _BLOCK.findall(text):
        if not ref.startswith("c"):
            continue
        found = [k for k in keys if (k.old is not None and _occurs(k.old, block)) or _occurs(k.short_name, block)]
        reason = (f"{PREFIX} the text contains an old value or the name of {', '.join(k.ref for k in found)}."
                  if found else f"{PREFIX} the text contains no old value and no name of a changed key.")
        candidates.append({"ref": ref, "affected": bool(found), "reason": reason})
    gap = not any(c["affected"] for c in candidates)
    gap_reason = (f"{PREFIX} no candidate mentions the changed keys." if gap
                  else f"{PREFIX} a candidate mentions the changed keys.")
    return {"candidates": candidates, "gap": {"is_gap": gap, "reason": gap_reason}}


def _edit(ref: str, section: str, keys: list[_Key]) -> dict[str, Any]:
    text, used = section, []
    for k in keys:
        if k.old is not None and k.new is not None and _occurs(k.old, text):
            text = _replace(k.old, k.new, text)
            used.append(k)
    if not used:
        return {"ref": ref, "no_edit_needed": True, "no_edit_reason": f"{PREFIX} the text contains no old value.",
                "new_text": None, "new_heading": None, "changes": [], "problems": [], "markings": [], "value_sources": []}
    return {
        "ref": ref, "no_edit_needed": False, "no_edit_reason": None, "new_text": text + "\n", "new_heading": None,
        "changes": [k.ref for k in used], "problems": ["correctness", "up_to_dateness"],
        "markings": [{"kind": "suggestion_to_verify", "text": k.new,
                      "justification": f"{PREFIX} replaced the old value {k.old} of {k.ref}; check the sentence around it."}
                     for k in used],
        "value_sources": [{"value": k.new, "input": k.ref} for k in used],
    }


def _new_section(keys: list[_Key]) -> dict[str, Any]:
    named = [k for k in keys if k.new is not None]
    lines = [f"- `{k.name}`: {k.new}" for k in named]
    return {
        "ref": "new", "no_edit_needed": False, "no_edit_reason": None, "new_text": "\n".join(lines) + "\n",
        "new_heading": "Changed settings", "changes": [k.ref for k in named], "problems": ["completeness"],
        "markings": [{"kind": "suggestion_to_verify", "text": k.new,
                      "justification": f"{PREFIX} the new value of {k.ref}; describe what it means."} for k in named],
        "value_sources": [s for k in named for s in ({"value": k.name, "input": k.ref}, {"value": k.new, "input": k.ref})],
    }


def _wordings(text: str) -> dict[str, Any]:
    return {"keys": [{"ref": k.ref, "wordings": [k.short_name.replace("_", " ")]} for k in _keys(text)]}


def _generate(text: str) -> dict[str, Any]:
    keys = _keys(text)
    if "## New section" in text:
        sections = [_new_section(keys)]
    else:
        sections = [_edit(ref, block, keys) for ref, block in _BLOCK.findall(text) if ref.startswith("s")]
    return {"sections": sections, "questions": [], "hints": []}


def answer(body: dict[str, Any]) -> dict[str, Any]:
    """The reply to one request of the chat completions API; raises Refused for anything else."""
    if body.get("model") != MODEL:
        raise Refused(f"this fake server answers only to the model {MODEL!r}")
    try:
        schema = body["response_format"]["json_schema"]["schema"]
        text = "\n\n".join(m["content"] for m in body["messages"] if m.get("role") == "user")
    except (KeyError, TypeError):
        raise Refused("the request has no answer schema or no user message") from None
    required = set(schema.get("required", []))
    if {"candidates", "gap"} <= required:
        result = _select(text)
    elif {"sections", "questions", "hints"} <= required:
        result = _generate(text)
    elif {"keys"} <= required:
        result = _wordings(text)
    else:
        raise Refused("the request is not one of steps 4 and 6")
    content = json.dumps(result, ensure_ascii=False)
    return {
        "id": "demo-fake", "object": "chat.completion", "model": MODEL,
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
        "usage": {"prompt_tokens": len(text) // 4, "completion_tokens": len(content) // 4},
    }


def create_app() -> FastAPI:
    app = FastAPI(title="Ariadne demo fake model")

    @app.post("/v1/chat/completions")
    def completions(body: dict[str, Any]) -> JSONResponse:
        try:
            return JSONResponse(answer(body))
        except Refused as error:
            return JSONResponse({"error": {"message": str(error)}}, status_code=400)

    return app


def main() -> None:  # pragma: no cover - the process of the compose service
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    uvicorn.run(create_app(), host=args.host, port=args.port)


if __name__ == "__main__":  # pragma: no cover
    main()
