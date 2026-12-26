"""Results kept by content, and copies made only where they are read: neither may show an object
as it no longer is."""

from __future__ import annotations

import copy
import json

import numpy as np

from hertzforge.core.data import HARDWARE, TimeHistory
from hertzforge.core.environment import content_hash, nothing_changes
from hertzforge.core.lazy_copy import lazy_copy
from hertzforge.core.remembered import Remembered, held_digest


def record():
    out = TimeHistory(np.arange(50) / 100.0, np.random.default_rng(0).normal(size=(1, 50)),
                      response_dof=['1Z+'], ordinate_dim=['acceleration'],
                      ordinate_unit=['m/s**2'])
    out.source = HARDWARE
    return out


def test_an_object_changed_in_place_is_hashed_again():
    obj = record()
    first = content_hash(obj)
    assert content_hash(obj) == first == content_hash(copy.deepcopy(obj))
    obj.ordinate[0, 3] += 1.0
    second = content_hash(obj)
    assert second != first
    obj.comment = ['Other']
    assert content_hash(obj) not in (first, second)


def test_while_nothing_changes_an_object_is_read_once_and_afterwards_again():
    obj = record()
    with nothing_changes():
        first = content_hash(obj)
        assert content_hash(obj) == first
    obj.ordinate[0, 3] += 1.0
    assert content_hash(obj) != first
    with nothing_changes():
        assert content_hash(obj) != first


def test_what_is_kept_is_the_latest_and_a_callers_own():
    kept, read = Remembered(2), []

    def of(key):
        return kept.of(key, lambda: read.append(key) or {'of': [key]})
    of('a')['of'].append('changed')
    assert of('a') == {'of': ['a']} and read == ['a']
    of('b'), of('a'), of('c')
    of('a')
    assert read == ['a', 'b', 'c']
    of('b')
    assert read == ['a', 'b', 'c', 'b'], 'the one longest unread went'


def test_an_object_that_cannot_be_read_so_is_read_each_time():
    kept, read = Remembered(2), []
    cannot = lambda: None
    assert held_digest(cannot) is None
    for _ in range(2):
        kept.of(cannot, lambda: read.append(1))
    assert len(read) == 2


def test_a_lazy_copy_is_a_copy():
    held = {'a': [1, {'b': [2]}], 'c': {'d': {'e': 1}}, 'f': 'text'}
    was = copy.deepcopy(held)
    taken = lazy_copy(held)
    assert taken == held and json.dumps(taken) == json.dumps(held)
    taken['a'][1]['b'].append(3)
    taken['c']['d']['e'] = 9
    taken['g'] = 1
    taken.pop('f')
    assert held == was
    assert taken == {'a': [1, {'b': [2, 3]}], 'c': {'d': {'e': 9}}, 'g': 1}
    for made in (copy.deepcopy(taken), copy.copy(taken), dict(taken)):
        made['c']['d']['e'] = 10 if made is not taken else 9
    assert held == was
