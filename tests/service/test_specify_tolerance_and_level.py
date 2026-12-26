"""What a tolerance leaves standing, and the overall level a mixed specification is issued at."""

from __future__ import annotations

import re

import numpy as np
import pytest

from hertzforge.core.derivation import open_findings, what_stands
from hertzforge.core.mixed_mode import MixedSpecification
from hertzforge.service.ops_specify_check import to_issue

from .test_environment_ops import run
from .test_specify_tones import lifted, lifted_once, mixed, project, two_runs  # noqa: F401 (fixtures)


@pytest.fixture
def checked(lifted):  # noqa: F811
    name = mixed(lifted, 3.0)
    run(lifted, 'project.set_test_duration', specification=name, test_duration=60.0, derivation='Record')
    name = lifted['Record'].steps[-1]['produced'][0]['name']
    run(lifted, 'project.check_feasibility', specification=name, derivation='Record',
        acceleration=1e4)
    return lifted, name


def test_a_tolerance_set_after_the_check_leaves_the_check_standing(checked):
    """Feasibility is of the levels, and a tolerance changes none of them."""
    p, name = checked
    k = len(p['Record'].steps) - 1
    levels = p[name].ordinate.copy()
    run(p, 'project.set_tolerance', specification=name, alarm_db=2.0, abort_db=5.0,
        derivation='Record')
    np.testing.assert_allclose(p[name].ordinate, levels, rtol=1e-12)
    assert {each.state for each in what_stands(p, p['Record'])[k]} == {'stands'}
    life = p[p['Record'].environment]
    found = open_findings(p, p['Record'], life, life.event('Cruise'), name)
    assert not [each for each in found if each.step == k and 'stale' in each.finding]
    # a level raised after it is another matter
    run(p, 'project.scale_specification', specification=name, decibels=1.0, derivation='Record')
    assert 'superseded' in {each.state for each in what_stands(p, p['Record'])[k]}


def test_what_is_issued_says_the_floor_and_the_floor_with_its_tones(checked):
    p, name = checked
    record = p['Record']
    ((*_, level, _time, _against),) = to_issue(p, record, p[record.environment])
    sines = record.sines_with(name)[0]['name']
    rms = MixedSpecification(p[name], p[sines]).reference_rms()
    floor, whole = (float(each) for each in re.findall(r'([\d.]+) m/s² rms', level))
    assert floor == pytest.approx(rms['floor'], rel=2e-3)
    assert whole == pytest.approx(rms['total'], rel=2e-3)
    assert 'floor' in level and 'with its tones' in level
