"""Who asked for the running operation: a person at the shell, or an agent client.

The server sets the agent's name for each operation it runs for one, on the worker thread that
runs it, as it does the operation's progress (`op_progress`). An operation that keeps a record of
who chose something asks here, so what an agent asked for is never written down as a person's."""

from __future__ import annotations

import contextvars
from collections.abc import Callable
from typing import Any

_AGENT: contextvars.ContextVar[str | None] = contextvars.ContextVar('acting_agent', default=None)


def running_as(agent: str | None, call: Callable[..., Any], *args: Any) -> Any:
    """`call(*args)` as the agent named, or as a person for None. Called on the thread `call`
    runs on, so nothing depends on a context being carried to a worker."""
    token = _AGENT.set(agent)
    try:
        return call(*args)
    finally:
        _AGENT.reset(token)


def agent() -> str | None:
    """The agent the running operation is for; None when a person asked for it."""
    return _AGENT.get()
