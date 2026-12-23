"""A screen kept in the comment of the record it is of."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import screen_record as kept
from hertzforge.core.data import SIM, TimeHistory
from hertzforge.core.screening import screen
from hertzforge.core.specify_findings import SpecifyFinding


@pytest.fixture
def record():
    x = np.random.default_rng(2).normal(size=(2, 4096))
    out = TimeHistory(np.arange(4096) / 256.0, x, response_dof=['1Z+', '2Z+'],
                      ordinate_dim='acceleration', comment=['Bay 1\nZone 2', 'Bay 2'])
    out.source = SIM
    return out


def held(*findings, **more):
    return {'findings': [kept.finding_as_held(f) for f in findings], 'mask': {}, 'dropped': [],
            **more}


def test_it_is_read_back_and_the_record_keeps_its_own_words(record):
    said = screen(record)
    made = kept.with_screen(record, {
        'findings': [kept.finding_as_held(f) for f in said.findings],
        'mask': said.masks[0].as_dict()})
    again = kept.screen_of(made)
    np.testing.assert_array_equal(kept.mask_of(again).codes, said.masks[0].codes)
    assert kept.own_comments(made) == ['Bay 1\nZone 2', 'Bay 2']
    assert made.source == SIM and record.comment == ['Bay 1\nZone 2', 'Bay 2']
    # written over, not beside
    twice = kept.with_screen(made, {'findings': [], 'mask': None})
    assert twice.comment[0].count(kept.MARKER) == 1
    assert kept.screen_of(kept.without_screen(made)) is None


@pytest.mark.parametrize('change', [
    lambda x: x * 1.01, lambda x: x[:, :-1], lambda x: x[::-1], lambda x: x[:1]])
def test_other_samples_under_the_same_comment_are_not_screened(record, change):
    made = kept.with_screen(record, {'findings': [], 'mask': None})
    x = change(made.ordinate)
    other = TimeHistory(made.abscissa[:x.shape[1]], x, response_dof=made.response_dof[:len(x)],
                        ordinate_dim='acceleration', comment=made.comment[:len(x)])
    assert kept.screen_of(made) is not None and kept.screen_of(other) is None


def test_what_waits_is_what_no_default_in_force_settles():
    of = SpecifyFinding.of
    screen_ = held(of('gap'), of('offset', channel=0), of('spike', channel=1),
                   of('dead', channel=2), of('offset', channel=2), of('flat_top', channel=3),
                   of('offset', channel=3))
    assert [number for number, _f, _s in kept.waiting(screen_)] == [2, 3, 6]
    assert kept.channels_out(screen_) == {2: 'Dead channel', 3: 'Flat top at the peak'}
    screen_['findings'][2]['action'] = 'keep'
    assert [number for number, _f, _s in kept.waiting(screen_)] == [2, 6]
    screen_['findings'][1]['action'] = 'reject_record'
    assert kept.left_out(screen_) == 'Offset'
    assert [number for number, _f, _s in kept.waiting(screen_)] == [6]


def test_two_findings_are_never_named_alike():
    a, b = (SpecifyFinding.of('spike', channel=1, channel_name='1Z+', measured=m)
            for m in (6.00001, 6.00002))
    assert a.describe() == b.describe() and kept.named(a, 'X') != kept.named(b, 'X')
