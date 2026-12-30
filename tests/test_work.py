"""What the tests count work with counts it."""

from __future__ import annotations

import numpy as np
from work import Passed, calls, lines


def _each(count):
    total = 0
    for k in range(count):
        total += abs(k)
    return total


def test_lines_and_calls_are_counted_and_the_answer_given():
    few, many = lines(lambda: _each(10)), lines(lambda: _each(110))
    assert (few[1], many[1]) == (45, 5995) and many[0] - few[0] == 200
    few, many = calls(lambda: _each(10)), calls(lambda: _each(110))
    assert (few[1], many[1]) == (45, 5995) and many[0] - few[0] == 100


def test_each_pass_over_an_array_is_counted(monkeypatch):
    monkeypatch.setattr(Passed, 'passes', 0)
    array = np.arange(5).view(Passed)
    assert (array == 3).sum() == 1 and Passed.passes == 1
    assert np.isin(array, [3]).any() and Passed.passes == 2
    assert len(list(array)) == 5 and Passed.passes == 3
