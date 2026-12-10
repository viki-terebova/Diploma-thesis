"""Errors of the API in the form {"error": "<code>", "message": "<text for people>"}.

Some errors carry more fields, e.g. the current state and revision of a proposal with a 409.
"""

from __future__ import annotations

from typing import Any


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra

    def body(self) -> dict[str, Any]:
        return {"error": self.code, "message": self.message, **self.extra}


def invalid_request(message: str) -> ApiError:
    return ApiError(400, "invalid_request", message)
