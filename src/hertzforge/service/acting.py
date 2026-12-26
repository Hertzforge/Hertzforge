"""Who asked for the running operation: a person at the shell, or an agent client.

The server sets the agent's name for each operation it runs for one, on the worker thread that
runs it, as it does the operation's progress (`op_progress`). An operation that keeps a record of
who chose something asks here, so what an agent asked for is never written down as a person's."""

from __future__ import annotations

import contextvars
from collections.abc import Callable, Collection
from typing import Any, NamedTuple

from hertzforge.core import acts
from hertzforge.core.canonical import choice


class Agent(NamedTuple):
    """An agent a request is run for: its installed client's name, and the level it works at
    for the request (`agent_levels.NAMES`), None where nothing said."""

    name: str
    level: int | None = None


class Person(NamedTuple):
    """The person at the station, by the name they gave."""

    name: str


_AGENT: contextvars.ContextVar[Agent | Person | None] = contextvars.ContextVar('acting_agent', default=None)


def running_as(agent: str | Agent | Person | None, call: Callable[..., Any], *args: Any) -> Any:
    """`call(*args)` as the agent given, or as a person, by name or not named for None. Called on the thread `call`
    runs on, so nothing depends on a context being carried to a worker."""
    token = _AGENT.set(Agent(agent) if isinstance(agent, str) else agent)
    try:
        return call(*args)
    finally:
        _AGENT.reset(token)


_VOIDING: contextvars.ContextVar[bool] = contextvars.ContextVar('acting_voiding', default=False)


def voiding(confirmed: bool, call: Callable[..., Any], *args: Any) -> Any:
    """`call(*args)` for a request that says, or does not, that a signature it leaves not standing
    may go (`signatures`)."""
    token = _VOIDING.set(confirmed)
    try:
        return call(*args)
    finally:
        _VOIDING.reset(token)


def may_void() -> bool:
    """Whether whoever asked confirmed that signatures may stop standing."""
    return _VOIDING.get()


_PRESELECTED: contextvars.ContextVar[frozenset[str]] = contextvars.ContextVar(
    'acting_preselected', default=frozenset())


def with_preselected(names: Collection[str], call: Callable[..., Any], *args: Any) -> Any:
    """`call(*args)` for a form that filled in the params `names` itself: nobody touched them."""
    token = _PRESELECTED.set(frozenset(names))
    try:
        return call(*args)
    finally:
        _PRESELECTED.reset(token)


def preselected() -> frozenset[str]:
    """The params sent that the program filled in and the person did not touch. None of an agent's:
    what an agent sends is its own choice, whatever it says of it."""
    return frozenset() if agent() is not None else _PRESELECTED.get()


def agent() -> str | None:
    """The agent the running operation is for; None when a person asked for it."""
    held = _AGENT.get()
    return held.name if isinstance(held, Agent) else None


def person() -> dict[str, Any]:
    """The person the running operation is for, as a choice holds one, by the name they gave.
    Asked only where `agent` is None."""
    held = _AGENT.get()
    return choice('person', held.name) if isinstance(held, Person) else choice('person')


def at_station() -> str:
    """The name the person at the station gave; '' where they gave none, and for an agent."""
    held = _AGENT.get()
    return held.name if isinstance(held, Person) else ''


def who() -> dict[str, Any]:
    """Who asked for the running operation, as a report keeps it with what they accept, discard
    or write (`core.acts.who`): a person, or the agent by name and level, and the time."""
    from .agent_levels import NAMES

    held = _AGENT.get()
    if not isinstance(held, Agent):
        return acts.who(person())
    level = {} if held.level is None else {'level': NAMES[held.level]}
    return acts.who({**choice('agent', held.name.strip()), **level})
