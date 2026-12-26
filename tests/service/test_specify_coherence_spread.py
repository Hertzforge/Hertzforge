"""Records of one event that disagree on coherence: the pairs, the lines and the spread across the
records are a finding of every reference made from them, and nothing is computed from the spread."""

from __future__ import annotations

import json

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import reference_matrix as rm
from hertzforge.core.specify_findings import SpecifyFinding

from .test_environment_ops import run
from .test_specify_mimo import ANNEX, LIMIT, SAME, THREE, F, found, last, psd_of, reported, started

KIND = 'coherence_disagrees'
#: the lines the records are apart at
APART = (F >= 80.0) & (F <= 120.0)


def coupled(first, inside=None):
    """Three channels of unit level: the coherence of 1X+ with 2Y+ is `first`, and `inside` at the
    lines of `APART`; 3Z+ stands alone."""
    out = np.tile(np.eye(3, dtype=complex), (F.size, 1, 1))
    held = np.full(F.size, float(first))
    if inside is not None:
        held[APART] = inside
    out[:, 0, 1] = out[:, 1, 0] = np.sqrt(held)
    return out


def of(*matrices, op=ANNEX, **given):
    p = Project('Coherence')
    names = [f'Run {k + 1}' for k in range(len(matrices))]
    for k, (name, matrix) in enumerate(zip(names, matrices, strict=True)):
        p.add(name, psd_of(F, matrix * (1.0 + 0.01 * k), THREE))
    started(p, names)
    terms = SAME if op == ANNEX else {'statistic': 'envelope'}
    run(p, op, derivation='Record', source=names[0], more='\n'.join(names[1:]), **{**terms, **given})
    return p


def said(p):
    return [each for each in found(last(p)) if each.kind == KIND]


@pytest.mark.parametrize('op', [ANNEX, LIMIT])
def test_records_that_disagree_name_the_pair_the_lines_and_the_spread(op):
    p = of(coupled(0.9, 0.8), coupled(0.9, 0.3), coupled(0.9, 0.5), op=op)
    (one,) = said(p)
    assert one.severity == 'look' and not one.person_only
    assert one.channel_name.startswith('1X+ and 2Y+') and '3Z+' not in one.channel_name
    assert one.bands == ((80.0, 120.0),)
    assert one.measured == pytest.approx(0.5) and one.limit == rm.COHERENCE_SPREAD
    assert '3 records' in one.effect and "this project's own" in one.effect
    (pair,) = one.details['pairs']
    assert pair['pair'] == ['1X+', '2Y+'] and pair['records'] == 3
    assert pair['spread'] == pytest.approx(0.5) and pair['lines'] == int(APART.sum())
    assert pair['smallest'] == pytest.approx(0.3) and pair['largest'] == pytest.approx(0.8)


def test_no_interval_is_offered_or_printed():
    p = of(coupled(0.9, 0.8), coupled(0.9, 0.3))
    (one,) = said(p)
    text = json.dumps(one.as_dict()).lower()
    for word in ('interval', 'confidence', 'coverage', 'sigma', 'standard dev'):
        assert word not in text
    assert 'coherence' in one.title.lower() and one.title in reported(p)


def test_records_that_agree_or_one_record_raise_nothing():
    assert not said(of(coupled(0.9, 0.5), coupled(0.85, 0.45)))
    assert not said(of(coupled(0.9, 0.5)))


def test_records_of_different_events_are_not_one_event_that_disagrees():
    p = of(coupled(0.9), coupled(0.2), events='Climb: 60; Cruise: 60', combine_by='damage_weighted')
    assert not said(p)


def test_each_disagreement_has_a_key_of_its_own():
    (wide,) = said(of(coupled(0.9, 0.8), coupled(0.9, 0.3)))
    (whole,) = said(of(coupled(0.9), coupled(0.3)))
    assert wide.key != whole.key
    assert SpecifyFinding.from_dict(wide.as_dict()).key == wide.key
