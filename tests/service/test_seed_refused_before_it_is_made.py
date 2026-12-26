"""What no module could run is refused in words before anything is made of it, and a listing of
seeds says so of the same objects for the same reason. SIMULATED: made-up specifications."""

from __future__ import annotations

import math

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import Specification
from hertzforge.io import module_lines, seeds
from hertzforge.io import setup_convert as sc

from .specify_clients import Client
from .test_seed_places_by_dof import made
from .test_seeds import MODULES, SOURCES, TONES_OF

WAVEFORMS = ('twr', 'mimo_twr', 'playback')
#: a module whose object has a level at each of its lines or points
LEVELS = tuple(each for each in MODULES if each not in (*WAVEFORMS, 'classical_shock'))


def held(module):
    """A project with the object the module is seeded from, and what a seed of it is asked with."""
    name, make = SOURCES[module]
    project, more = Project('Seeds'), {}
    project.add(name, make())
    if module in TONES_OF:
        project.add('Tones', TONES_OF[module]())
        project.link(name, 'Tones')
        more = {'tones': 'Tones'}
    return project, name, more


def both(project, name, module, **more):
    """(what a seed answers, the reason the listing gives, None where it offers the object)."""
    client = Client(project)
    taken = client.ask('project.seed', name=name, module=module, **more)
    listed = [each for each in client.ask('project.seeds', module=module).result['seeds']
              if each['name'] == name]
    return taken, listed[0].get('refused') if listed else 'not listed'


def in_words(answer):
    return not answer.ok and 'inside the service' not in answer.said


# ---- a frame -----------------------------------------------------------------------------------


@pytest.mark.parametrize('points', [2**21, 2**24, 2**40, math.inf, math.nan, -64, 4096.5])
def test_a_frame_no_module_runs_is_refused(points):
    assert module_lines.why_not(2048.0, points)          # the check alone: no line is made


def test_the_longest_frame_is_taken_by_the_check():
    assert module_lines.why_not(2048.0, module_lines.LONGEST_FRAME) is None


@pytest.mark.parametrize('module', ['mimo_random', 'mimo_mixed'])
@pytest.mark.parametrize('lines', [
    {'fs_hz': 2048.0, 'n_pts': math.inf}, {'fs_hz': 2048.0, 'n_pts': math.nan},
    {'fs_hz': 2048.0, 'n_pts': -4096}, {'fs_hz': 2048.0, 'n_pts': 10**400},
    {'fs_hz': math.inf, 'n_pts': 4096}, {'fs_hz': math.nan, 'n_pts': 4096},
    {'fs_hz': 10**400, 'n_pts': 4096}, {'fs_hz': 2048.0, 'n_pts': 2**40}])
def test_a_size_no_module_runs_is_refused_before_a_line_is_made(module, lines, monkeypatch):
    project, name, more = held(module)

    def no_array(*_args, **_named):
        raise AssertionError('an array was made')

    monkeypatch.setattr(module_lines, 'np', type('Numpy', (), {
        '__getattr__': lambda _self, _name: no_array})())
    answer = Client(project).ask('project.seed', name=name, module=module, lines=lines, **more)
    assert in_words(answer), answer.said
    assert 'an array was made' not in answer.said


def test_a_frame_to_run_the_lines_in_is_offered_only_where_one_is_run():
    runs, said = module_lines.run_at(204_800.0, 3 * 2**20)
    assert not runs and 'in frames of' not in said


# ---- a band with no level -----------------------------------------------------------------------


@pytest.mark.parametrize('module', ['random', 'mixed'])
@pytest.mark.parametrize('level', [np.nan, 0.0])
def test_a_band_with_no_level_is_named_and_not_played(module, level):
    f = np.arange(20.0, 2001.0, 5.0)
    values = np.ones(f.size)
    values[(f > 100) & (f < 500)] = level
    project = Project('Holed')
    project.add('Spec', Specification(
        abscissa=f, ordinate=values[None], response_dof=['1Z+'], reference_dof=['1Z+'],
        ordinate_dim=['acceleration**2/frequency']))
    taken, listed = both(project, 'Spec', module)
    assert in_words(taken) and 'no level from 105 to 495 Hz' in taken.said, taken.said
    assert listed and 'no level from 105 to 495 Hz' in listed


def test_lines_with_no_level_outside_the_band_are_left_out_as_before():
    f = np.arange(0.0, 1001.0, 5.0)
    values = np.where((f >= 20.0) & (f <= 800.0), 1.0, 0.0)
    spec = Specification(abscissa=f, ordinate=values[None], response_dof=['1Z+'],
                         reference_dof=['1Z+'], ordinate_dim=['acceleration**2/frequency'])
    rows = sc.random_profile(spec)['breakpoints']
    assert (rows[0]['freq_hz'], rows[-1]['freq_hz']) == (20.0, 800.0)


def _spoil(obj, value):
    """Put `value` at a point inside the band of every channel of an object with levels."""
    if hasattr(obj, 'tones'):
        for tone in obj.tones:
            tone.amplitude[len(tone.amplitude) // 2] = value
        return
    rows = np.array(obj.ordinate)
    level = np.flatnonzero(np.any(np.real(rows) > 0.0, axis=0))
    rows[:, level[len(level) // 2]] = value
    obj.ordinate = rows


@pytest.mark.parametrize('module', LEVELS)
@pytest.mark.parametrize('value', [np.nan, 0.0, np.inf])
def test_no_module_is_seeded_over_a_point_with_no_level(module, value):
    project, name, more = held(module)
    _spoil(project[name], value)
    taken, listed = both(project, name, module, **more)
    assert in_words(taken), taken.said
    assert listed


@pytest.mark.parametrize('module', ['mimo_random', 'mimo_mixed'])
def test_a_matrix_put_on_other_lines_does_not_bridge_a_band_with_no_level(module):
    project, name, more = held(module)
    _spoil(project[name], 0.0)
    answer = Client(project).ask('project.seed', name=name, module=module,
                                 lines={'fs_hz': 2048.0, 'n_pts': 256}, **more)
    assert in_words(answer) and 'no level' in answer.said, answer.said


# ---- a waveform --------------------------------------------------------------------------------


@pytest.mark.parametrize('module', WAVEFORMS)
@pytest.mark.parametrize('value, said', [(np.nan, 'missing'), (np.inf, 'infinite')])
def test_a_waveform_that_is_not_all_numbers_is_refused_where_it_first_is_not(module, value, said):
    project, name, more = held(module)
    history = project[name]
    rows = np.array(history.ordinate)
    rows[0, [30, 40]] = value
    history.ordinate = rows
    taken, listed = both(project, name, module, **more)
    assert in_words(taken), taken.said
    assert 'sample 31' in taken.said and said in taken.said, taken.said
    assert listed and 'sample 31' in listed


# ---- what is offered is what is taken ----------------------------------------------------------


@pytest.mark.parametrize('module', MODULES)
def test_what_is_offered_is_taken(module):
    project, name, more = held(module)
    taken, listed = both(project, name, module, **more)
    assert taken.ok and listed is None, (taken.said, listed)


@pytest.mark.parametrize('module', [each for each in MODULES if each.startswith('mimo')])
@pytest.mark.parametrize('dofs', [['1Z+', '1Z+'], ['1Z', '1Z+']])
def test_one_control_named_twice_is_listed_with_the_reason_it_is_refused(module, dofs):
    project = made(module, dofs)
    taken, listed = both(project, 'Spec', module)
    assert in_words(taken)
    assert listed is not None and listed in taken.said


def test_a_listing_reads_each_object_once(monkeypatch):
    """A recording of minutes is hundreds of megabytes: it is not read again for each channel."""
    from hertzforge.core import remembered

    project, _name, _more = held('twr')
    for k in range(3):
        project.add(f'Record {k}', SOURCES['twr'][1]())
    read, own = [], remembered.held_digest
    monkeypatch.setattr(remembered, 'held_digest', lambda obj: read.append(id(obj)) or own(obj))
    seeds.offers(project, 'classical_shock')
    assert len(read) == len(set(read))
