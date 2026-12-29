"""`clock.within`, which holds code to a time in the tests."""

from __future__ import annotations

import clock
import pytest


def taking(monkeypatch, *seconds):
    """A call that takes these times, one after another, on a clock of its own."""
    now, left = [0.0], list(seconds)
    monkeypatch.setattr(clock.time, 'perf_counter', lambda: now[0])

    def call():
        now[0] += left.pop(0)
        return len(left)
    return call


def test_a_call_in_time_is_made_once_and_answers(monkeypatch):
    assert clock.within(1.0, taking(monkeypatch, 0.5, 0.1, 0.1)) == 2


def test_one_slow_call_does_not_fail(monkeypatch):
    assert clock.within(1.0, taking(monkeypatch, 18.0, 18.0, 0.5)) == 0


def test_code_slow_in_every_call_fails_with_its_times(monkeypatch):
    with pytest.raises(AssertionError, match=r'longer than 1.0 s every time: 1.100 s, 1.200 s, 1.0'):
        clock.within(1.0, taking(monkeypatch, 1.1, 1.2, 1.0))
