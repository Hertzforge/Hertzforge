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


def test_a_tolerance_set_on_a_floor_with_its_tones_is_on_the_tones_too(checked):
    """By hand: a tone's amplitude runs from 10^(-6/20) = 0.5012 to 10^(6/20) = 1.9953 of itself
    at an abort of 6 dB, and from 0.7079 to 1.4125 at an alarm of 3 dB."""
    from hertzforge.core.derivation import replay
    from hertzforge.io import seeds

    p, name = checked
    sines = p['Record'].sines_with(name)[0]['name']
    levels = [tone.amplitude.copy() for tone in p[sines].tones]
    run(p, 'project.set_tolerance', specification=name, alarm_db=3.0, abort_db=6.0,
        derivation='Record')
    for tone, level in zip(p[sines].tones, levels, strict=True):
        np.testing.assert_allclose(tone.amplitude, level)
        for band, share in {'abort_lower': 0.5012, 'abort_upper': 1.9953,
                            'warning_lower': 0.7079, 'warning_upper': 1.4125}.items():
            np.testing.assert_allclose(tone.limits[band] / level, share, rtol=1e-4)
    # the floor's own are of a density, 10^0.6 and 10^0.3 over the level
    floor = p[name]
    np.testing.assert_allclose(floor.limits['abort_upper'] / floor.ordinate, 3.9811, rtol=1e-4)
    # the sines go with the floor still, and a test seeded from them has both bands of each
    assert [each['name'] for each in p['Record'].sines_with(name)] == [sines]
    seed = seeds.seed(p, name, 'mixed', tones=sines)
    stated = str(seed if isinstance(seed, dict) else vars(seed))
    assert stated.count("'alarm_db': [3.0, 3.0]") >= 2 and '[6.0, 6.0]' in stated
    replayed = replay(p, p['Record'])['steps']
    assert replayed[-1]['status'] == 'identical', replayed[-1]['why']
