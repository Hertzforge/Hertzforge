"""SciPy's `linprog`, always run on one thread that never ends.

HiGHS, which SciPy solves with, keeps threads of its own for each thread that calls it and ends
them with it. SciPy 1's Windows wheels are built with a GCC whose thread-local storage is freed
before what is in it is destroyed, so those threads read freed memory as they end, and now and then
that ends the process (https://github.com/ERGO-Code/HiGHS/issues/3904). A lock around the solve
does not help: it is the ending that does the harm. So no thread that has solved ends before the
process does.

This can go once the package needs SciPy 2.0 or later: its Windows wheels are built with Clang,
which does not have the fault (seen in 2.0.0rc1).
"""

from __future__ import annotations

import contextvars
import queue
import threading
from concurrent.futures import Future
from typing import Any

__all__ = ['linprog']


class _Solver(threading.Thread):
    """Solves what it is asked, in turn. A daemon, so the process does not wait for it to end."""

    def __init__(self) -> None:
        super().__init__(name='hertzforge-solver', daemon=True)
        self.asked: queue.SimpleQueue[tuple[Any, ...]] = queue.SimpleQueue()
        self.start()

    def run(self) -> None:
        while True:
            _answer(*self.asked.get())


def _answer(done: Future[Any], context: contextvars.Context, args: Any, options: Any) -> None:
    try:
        from scipy.optimize import linprog as solve
        done.set_result(context.run(solve, *args, **options))
    except BaseException as error:                     # noqa: BLE001 - raised where it was asked
        done.set_exception(error)


_solver: _Solver | None = None


def linprog(*args: Any, **options: Any) -> Any:
    """`scipy.optimize.linprog`, with its arguments, its result and what it raises. Solves asked
    for at once, by several threads, are done one after another."""
    global _solver
    solver = _solver
    # not alive in a forked child, which has the parent's memory and none of its other threads.
    # Two threads here at once may each start one: neither ends, so no lock is held over a fork
    if solver is None or not solver.is_alive():
        _solver = solver = _Solver()
    done: Future[Any] = Future()
    asked = done, contextvars.copy_context(), args, options
    if threading.current_thread() is solver:
        _answer(*asked)                                 # asked of itself, it would wait for itself
    else:
        solver.asked.put(asked)
    return done.result()
