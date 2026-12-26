"""What Shape Profile, its finding and Suggest say holds a profile off its limit: the count of
breakpoints, the slopes, or the ends of the limit's band. Each limit is written so that one of
the three is in the way, and following the advice is what clears it."""

from __future__ import annotations

import json

import numpy as np
import pytest

from hertzforge.core.data import Psd
from hertzforge.core.ranges import digits
from hertzforge.service import ops_specify_random as rnd_ops
from hertzforge.service import shape_advice
from hertzforge.service.protocol import ProtocolError

from . import test_specify_random as rnd

LINES = np.geomspace(10.0, 2000.0, 240)


def held(project, db):
    """A limit of these levels in dB on `LINES`, in the project."""
    data = Psd(LINES, 10.0 ** (np.asarray(db, dtype=float) / 10.0)[None, :], response_dof=['1Z+'],
               ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')
    return project.add('Limit', data)


def corners(*points):
    """A limit through (Hz, dB) points, straight against the logarithm of frequency."""
    f, db = zip(*points, strict=True)
    return np.interp(np.log2(LINES), np.log2(f), db)


#: eight flat steps joined by 5 dB per octave, which slopes of 6 follow with enough breakpoints
STEPS = corners((10, 0), (20, 0), (40, 6), (80, 0), (160, 6), (320, 0), (640, 6), (2000, -3))
#: a resonance in the middle of the band, 30 dB per octave on each side
PEAK = corners((10, 0), (150, 0), (300, 30), (600, 0), (2000, 0))
#: level from 20 to 800 Hz, and 60 dB per octave away at both ends
ENDS = corners((10, -60), (20, 0), (800, 0), (2000, -79))


@pytest.fixture
def project():
    return rnd.project.__wrapped__()


def finding(project):
    (found,) = rnd.last(project)['quality'][-1]['findings']
    return found


def shape(project, name, **given):
    return rnd.make(project, rnd.SHAPE, limit=name, derivation='Record',
                    **{'max_breakpoints': 12, **given})


def test_where_the_count_is_the_limit_it_says_how_many(project):
    name = held(project, STEPS)
    said = rnd_ops.suggest_breakpoints(project, {'limit': name})
    assert 'the fewest' in said['reason'] and said['value'] > 3
    shape(project, name, max_breakpoints=3)
    found = finding(project)
    assert found['details']['held_by'] == 'breakpoints'
    assert found['actions'] == ['add_breakpoints']
    assert f'Allow {said["value"]} breakpoints' in found['effect']
    shape(project, name, max_breakpoints=said['value'])
    assert rnd.kinds(rnd.last(project)) == []


def test_where_the_slopes_are_the_limit_it_does_not_ask_for_breakpoints(project):
    name = held(project, PEAK)
    said = rnd_ops.suggest_breakpoints(project, {'limit': name, 'max_breakpoints': 12})
    # not lowered below what the form has: the count is not what is in the way
    assert said['value'] == 12 and 'steeper slopes' in said['reason']
    assert 'The slopes are what hold it' in said['reason'] and 'Allow 1' not in said['reason']
    shape(project, name)
    found = finding(project)
    assert found['details']['held_by'] == 'slopes' and found['actions'] == ['steepen_slopes']
    assert 'steeper slopes' in found['effect'] and 'breakpoints does' in found['effect']
    steeper = found['effect'].split('(')[1].split(' holds it')[0]
    shape(project, name, slopes=steeper, max_breakpoints=60)
    assert rnd.kinds(rnd.last(project)) == []
    # a slope typed for the ramps is wanted; one stated as the steepest wanted still holds
    wanted = max(float(each) for each in steeper.split(','))
    assert rnd.last(project)['params']['max_slope'] == max(12.0, wanted) > 12.0
    assert rnd.last(project)['chosen']['max_slope']['by'] == 'default'
    shape(project, name, slopes=steeper, max_breakpoints=60, max_slope=12.0)
    assert rnd.kinds(rnd.last(project)) == ['profile_slope']


def test_where_the_ends_of_the_band_are_the_limit_it_names_the_band(project):
    name = held(project, ENDS)
    said = shape_advice.binding(rnd_ops._limit_of(project, name)[0], 'plateau', 12, 3.0,
                                (-6.0, -3.0, 0.0, 3.0, 6.0), 60)
    assert said.what == 'band' and 'From ' in said.do and 'breakpoints' not in said.do
    low, high = (float(said.do.split(word)[1].split()[0]) for word in ('From ', ' To '))
    assert 15.0 < low < 21.0 and 790.0 < high < 1000.0
    assert all(each == digits(float(each)) for each in said.do.split('From ')[1].split(' Hz')[0]
               .split(' To '))
    # Suggest gives the same reason, and what it names is what works
    try:
        reason = rnd_ops.suggest_breakpoints(project, {'limit': name})['reason']
    except ProtocolError as refusal:
        reason = str(refusal)
    assert said.do in reason
    shape(project, name, low=low, high=high)
    assert rnd.kinds(rnd.last(project)) == []


def test_a_profile_refused_for_its_ends_names_the_band_too(project):
    name = held(project, 2.0 * ENDS)
    with pytest.raises(ProtocolError, match='State the band, From ') as refusal:
        shape(project, name, max_breakpoints=60)
    assert 'Allow 6' not in str(refusal.value) and 'more breakpoints' not in str(refusal.value)


def test_a_sharp_resonance_is_not_taken_for_the_whole_band(project):
    """Nearly all the level is in it, and the limit comes back within reach on either side."""
    name = held(project, corners((10, 0), (250, 0), (300, 60), (360, 0), (2000, 0)))
    said = shape_advice.binding(rnd_ops._limit_of(project, name)[0], 'plateau', 12, 3.0,
                                (-6.0, -3.0, 0.0, 3.0, 6.0), 60)
    assert said.what == 'slopes'


def test_straight_lines_are_held_by_their_count_alone(project):
    name = held(project, PEAK)
    shape(project, name, shape='lines', max_breakpoints=2)
    assert finding(project)['details']['held_by'] == 'breakpoints'


def test_a_limit_too_uneven_for_a_profile_links_to_octave_bands_at_reduce():
    """The advice names an operation, so the finding says which form to open and on what: the
    spectrum the limit was taken over."""
    from hertzforge.service import ops_environment as env
    from hertzforge.service.ops_specify_issue import list_findings
    from hertzforge.service.specify_status import status

    project = rnd.project.__wrapped__()
    rough = held(project, np.where(np.arange(LINES.size) % 2, 12.0, 0.0))
    project.rename(rough, 'Rough')
    limit, _views = rnd.make(project, rnd.COMBINE, source='Rough', statistic='envelope', derivation='Record',
                     keep=True)
    shape(project, limit, shape='lines', max_breakpoints=4, max_overshoot_db=0.5, keep=True)
    assert 'smooth_limit' in finding(project)['actions']
    table = list_findings(project, {'derivation': 'Record'})[1]
    row, = (dict(zip(table['columns'], each, strict=True)) for each in table['rows']
            if each[2].startswith('Profile higher over'))
    opens, = json.loads(row['Opens'])
    assert opens == {'label': 'Octave Bands', 'operation': 'project.octave_bands',
                     'stage': 'reduce', 'params': {'derivation': 'Record', 'spectrum': 'Rough'}}
    assert opens['operation'] in env.offered_at(opens['stage'], 'random')
    said = status(project, 'Record', suggestions=False)['findings']
    assert [each['opens'] for each in said if each['finding'] == row['Finding']] == [[opens]]
    made, _views = rnd.make(project, opens['operation'], **opens['params'], keep=True)
    assert project['Record'].steps[-1]['operation'] == opens['operation']
    assert project[made].bandwidth is not None
