"""The step of steps 5-8 a job is in.

A handler reports its step through the session it works in. The runner listens on that session and writes
the step to the job in its own short transaction, since the handler's transaction is committed only at the
end. A session without a listener ignores the report.
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.orm import Session

Listener = Callable[[str, str | None, int | None, int | None], None]


def listen(session: Session, listener: Listener) -> None:
    session.info["progress"] = listener


def report(session: Session, step: str, note: str | None = None, attempt: int | None = None,
           attempts: int | None = None) -> None:
    listener = session.info.get("progress")
    if listener is not None:
        listener(step, note, attempt, attempts)
