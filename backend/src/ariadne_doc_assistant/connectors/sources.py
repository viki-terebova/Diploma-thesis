from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class SourceConnector(ABC):
    type: str

    @abstractmethod
    def normalize_event(self, connection_config: dict[str, Any], raw_payload: dict[str, Any] | str) -> dict[str, Any]:
        raise NotImplementedError


class ManualSourceConnector(SourceConnector):
    type = "manual"

    def normalize_event(self, connection_config: dict[str, Any], raw_payload: dict[str, Any] | str) -> dict[str, Any]:
        payload: dict[str, Any]
        if isinstance(raw_payload, str):
            payload = {"summary": raw_payload}
        else:
            payload = raw_payload

        title = str(payload.get("title") or connection_config.get("default_title") or "Manual documentation event")
        summary = str(payload.get("summary") or payload.get("normalized_summary") or title)
        event_type = str(payload.get("event_type") or "manual_event")

        return {
            "event_type": event_type,
            "title": title,
            "raw_payload": payload,
            "normalized_summary": summary,
        }
