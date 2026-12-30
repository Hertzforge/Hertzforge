"""How the tests hold code to the work it does. A time on a clock is the machine's as much as
the code's, so it fails by chance on a busy one; what ran is the same on every machine."""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any

import numpy as np


def lines(call: Callable[[], Any]) -> tuple[int, Any]:
    """How many lines of Python `call` ran on this thread, and its answer."""
    ran = 0

    def trace(_frame, event, _arg):
        nonlocal ran
        ran += event == 'line'
        return trace

    before = sys.gettrace()
    sys.settrace(trace)
    try:
        answer = call()
    finally:
        sys.settrace(before)
    return ran, answer


def calls(call: Callable[[], Any]) -> tuple[int, Any]:
    """How many functions `call` called on this thread, compiled ones too, and its answer."""
    made = 0

    def profile(_frame, event, _arg):
        nonlocal made
        made += event in ('call', 'c_call')

    before = sys.getprofile()
    sys.setprofile(profile)
    try:
        answer = call()
    finally:
        sys.setprofile(before)
    return made, answer


class Passed(np.ndarray):
    """An array that counts the passes made over it: each loop, and each NumPy call it is in."""

    passes = 0

    def __iter__(self):
        Passed.passes += 1
        return super().__iter__()

    def __array_ufunc__(self, ufunc, method, *inputs, **kwargs):
        Passed.passes += 1
        return getattr(ufunc, method)(*(np.asarray(each) for each in inputs), **kwargs)

    def __array_function__(self, func, types, args, kwargs):
        Passed.passes += 1
        return super().__array_function__(func, types, args, kwargs)
