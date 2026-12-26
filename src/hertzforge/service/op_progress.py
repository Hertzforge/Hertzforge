"""Progress through an operation, and its cancel (Brandon, 2026-11-11: a long solve
showed no progress and could not be stopped, which the earlier toolset could).

The core's long verbs report to a `(done, total)` callable and stop when it raises
(`core.progress`). The server sets one for each operation it runs, on the worker thread
that runs it; an operation hands it to its verb with `hook()`. The callable sends
`op.progress` events and raises `Cancelled` once `op.cancel` has been asked for."""

from __future__ import annotations

import contextvars
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from hertzforge.core.progress import BUSY, Ticker

_HOOK: contextvars.ContextVar[Callable[[int, int], None] | None] = contextvars.ContextVar(
    'op_progress', default=None)


#: what the piece of work running now is, in words, where whoever runs several says
_NAMED: contextvars.ContextVar[str] = contextvars.ContextVar('op_progress_named', default='')


@contextmanager
def naming(words: str) -> Iterator[None]:
    """Say what the work inside is, for the bar to name while it runs."""
    token = _NAMED.set(words)
    try:
        yield
    finally:
        _NAMED.reset(token)


def named() -> str:
    """What the work running now is, in words; '' where nobody said."""
    return _NAMED.get()


def running_with(report: Callable[[int, int], None] | None, call: Callable[..., Any],
                 *args: Any) -> Any:
    """`call(*args)` with `report` as the progress of the operation it runs. Called on the
    thread `call` runs on, so nothing depends on a context being carried to a worker."""
    token = _HOOK.set(report)
    try:
        return call(*args)
    finally:
        _HOOK.reset(token)


def ticker(count: int) -> Ticker:
    """The running operation's progress over `count` pieces of work."""
    out = Ticker(hook())
    out.add(count)
    return out


class Passed:
    """The bar of an operation that runs others one after another: `at` says which is next, and
    `within`, which is the progress of each of those, moves the bar inside its share. So one run
    by another neither starts the bar again nor fills it before its time, and whoever cancels the
    whole cancels the one that runs."""

    SHARE = 100

    def __init__(self, count: int) -> None:
        self._over, self._now = ticker(self.SHARE * count), 0

    def at(self, number: int, _count: int = 0) -> None:
        """The one numbered `number`, from 0, is next; those before it are passed, run or not."""
        self._now = number
        self._to(self.SHARE * number)
        if named():
            self._over.say()

    def within(self, done: int, total: int) -> None:
        """What the one that runs says of itself."""
        if total == BUSY:
            self._over.busy()
        else:
            share = self.SHARE * done // total if total > 0 else 0
            self._to(self.SHARE * self._now + min(share, self.SHARE))

    def _to(self, reached: int) -> None:
        if reached >= self._over.done:
            self._over.tick(reached - self._over.done)


def hook() -> Callable[[int, int], None] | None:
    """The running operation's progress, for its verb's `progress`; None outside one."""
    return _HOOK.get()
