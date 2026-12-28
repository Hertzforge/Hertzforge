"""How many threads the BLAS libraries work with, held for a while.

A BLAS library (OpenBLAS, which numpy and scipy each carry a copy of on
Linux and Windows) keeps one pool of threads for the whole process, so a
limit set by one calculation is the limit of every other that runs at
the same time. The service runs calculations in several threads. A limit
that remembered the count it found and put it back would then go wrong
where two overlap: the first to end would lift the limit off the second,
and the second would put back the first one's limit, for good.

So every limit in force is kept here. While there are several, each
pool has the fewest threads any of them asks for: a large product with
one thread takes at most as many times longer as there are cores, where
small matrices shared among threads that wait for a busy core have no
such bound. So a mode solve beside a fit works with one thread until the
fit ends, and then has its own number again. When the last limit ends
each pool is given back the count it had.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterator
from typing import Any

_LOCK = threading.Lock()
#: the limits in force, in the order they began: (the thread that asked, the most threads)
_HELD: dict[object, tuple[int, int]] = {}
#: each pool that was limited, by its library's file, and the threads it had before
_BEFORE: dict[str, tuple[Any, int]] = {}


def _pools() -> list[Any]:
    """The BLAS libraries that are loaded, but for oneMKL: its pool is
    PARDISO's, and a factorization is large work that every core
    shortens. Accelerate has no pool that can be limited."""
    from threadpoolctl import ThreadpoolController

    return [pool for pool in ThreadpoolController().lib_controllers
            if pool.user_api == 'blas' and pool.internal_api != 'mkl']


def _set() -> None:
    """Give each pool what the limits in force come to. A limit inside
    another of the same thread takes its place, so a step can ask for more
    than the calculation it is part of."""
    if not _HELD:
        for pool, threads in _BEFORE.values():
            pool.set_num_threads(threads)
        _BEFORE.clear()
        return
    fewest = min(dict(_HELD.values()).values())
    for pool in _pools():
        _BEFORE.setdefault(pool.filepath, (pool, pool.num_threads))
        pool.set_num_threads(fewest)


@contextlib.contextmanager
def held(threads: int) -> Iterator[None]:
    """Hold every BLAS pool to `threads` threads for the duration, or to
    fewer while another thread's limit asks for fewer."""
    limit = object()
    with _LOCK:
        _HELD[limit] = (threading.get_ident(), int(threads))
        _set()
    try:
        yield
    finally:
        with _LOCK:
            del _HELD[limit]
            _set()
