"""How the tests hold code to a time without failing when the machine, not the
code, was slow."""

from __future__ import annotations

import time
from collections.abc import Callable


def within[Answer](seconds: float, call: Callable[[], Answer], tries: int = 3) -> Answer:
    """What `call` answers, once it has answered within `seconds`.

    A hosted runner stands still for seconds at a time, which lengthens the
    call it happens in. Code that is too slow is too slow in every call, so
    only that fails, and a call in time at once costs no second one."""
    took = []
    for _ in range(tries):
        began = time.perf_counter()
        answer = call()
        took.append(time.perf_counter() - began)
        if took[-1] < seconds:
            return answer
    raise AssertionError(f'longer than {seconds} s every time: '
                         + ', '.join(f'{t:.3f} s' for t in took))
