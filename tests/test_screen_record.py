"""A screen kept in the comment of the record it is of."""

from __future__ import annotations

import copy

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


def test_the_samples_of_a_screened_record_hold_no_number_where_it_was_masked(record):
    record.ordinate[0, 1024:1536] = np.nan
    said = screen(record)
    changed = copy.deepcopy(record)
    changed.ordinate[0, 1024:1536] = 1e9
    made = kept.with_screen(changed, {
        'findings': [kept.finding_as_held(f) for f in said.findings]
        + [kept.finding_as_held(SpecifyFinding.of('dead', channel=1))],
        'mask': said.masks[0].as_dict()})
    got = kept.samples_of(made, [1, 0])
    assert got.history.response_dof == ['2Z+', '1Z+']
    assert np.isnan(got.history.ordinate[1, 1024:1536]).all()
    assert np.isfinite(got.history.ordinate[1, :1024]).all()
    assert got.masked == ((), ((4.0, 6.0),)) and got.seconds == (0, 2.0)
    assert got.out == {0: 'Dead channel'} and got.used == [1] and got.whole == ''
    assert got.said('X', [1]) == 'Screen Data masked 4 to 6 s of X, 2 s in all'
    # what rounding leaves of a start at zero is zero
    assert ' 0 to 6 s ' in kept.Samples(record, (((1.4e-14, 6.0),),), {}).said('X')
    # the project's record is not written to, and one never screened is handed over as it is
    assert made.ordinate[0, 1100] == 1e9 and kept.samples_of(record).history is record


def test_a_record_left_out_says_so_in_its_samples(record):
    screen_ = held(SpecifyFinding.of('gap'))
    screen_['findings'][0]['action'] = 'reject_record'
    got = kept.samples_of(kept.with_screen(record, screen_ | {'mask': None}))
    assert got.whole and got.used == []
