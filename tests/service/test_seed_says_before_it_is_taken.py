"""What a seed says before a draft takes it: an alarm no narrower than the abort, a sweep's
levels in the quantity each stretch holds, the sweeps that end a test, and where an issued shock
spectrum goes."""

from __future__ import annotations

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge.core.sine import LOG, SineSweepSpecification, SineTone
from hertzforge.io import seeds
from hertzforge.io import setup_convert as sc
from hertzforge.project import Project
from hertzforge.service import ops_specify_issue, ops_specify_shock

from .test_seed_states_the_run import stated
from .test_seeds import MODULES, SOURCES
from .test_specify_issue import run as issue

G, IPS, INCH = sc.G, sc.IPS, sc.INCH


def seeded(obj, module, **asked):
    p = Project('Setups')
    p.add('Source', obj)
    part = seeds.seed(p, 'Source', module, **asked)
    seeds.discard(part)
    return p, part


def value_of(part, path):
    (found,) = [each['value'] for each in part['sets'] if each['path'] == path]
    return found


# ---- an alarm at the abort -------------------------------------------------------------------

def shock(alarm, abort):
    return sc.shock_specification_from_target(
        {'kind': 'breakpoints', 'points': [[100.0, 10.0], [1000.0, 100.0], [2000.0, 100.0]]},
        {'q': 10.0}, {'alarm_db': alarm, 'abort_db': abort}, '1Z+')


@pytest.mark.parametrize('alarm, abort, says', [
    ([3.0, 6.0], [9.0, 6.0], '6 dB above'),
    ([6.0, 6.0], [6.0, 6.0], '6 dB below and 6 dB above'),
    ([3.0, 3.0], [9.0, 6.0], None)])
def test_an_alarm_at_the_abort_is_said_and_none_is_made_up(alarm, abort, says):
    _p, part = seeded(shock(alarm, abort), 'srs')
    found = [each for each in part.get('findings', ()) if each['kind'] == 'alarm_at_abort']
    assert value_of(part, 'envelope.alarm_db') == pytest.approx(alarm), 'as specified'
    if says is None:
        assert not found
        return
    (each,) = found
    assert says in each['effect'] and 'Alarm band' in each['effect']
    assert 'cannot come before the abort' in each['effect']


def test_every_module_that_takes_bands_says_it():
    told = set()
    for module in MODULES:
        _name, make = SOURCES[module]
        obj = make()
        held = getattr(obj, 'limits', None)
        tones = getattr(obj, 'tones', ())
        for limits in ([held] if isinstance(held, dict) else []) + [t.limits for t in tones]:
            for side in ('lower', 'upper'):
                if limits.get(f'abort_{side}') is not None:
                    limits[f'warning_{side}'] = np.array(limits[f'abort_{side}'])
        _p, part = seeded(obj, module)
        if any('abort' in each['path'] for each in part['protective']):
            told.add(module)
            assert 'alarm_at_abort' in [each['kind'] for each in part['findings']], module
    assert {'random', 'sine', 'srs', 'mixed', 'mimo_random', 'mimo_sine'} <= told


# ---- a sweep's rows ----------------------------------------------------------------------------

def swept(corners, per=6):
    """A tone of constant displacement (SI peak), velocity and acceleration between corners,
    its points in m/s² as a profile is written."""
    f, a = [], []
    for (low, high), what, level in corners:
        at = np.geomspace(low, high, per)
        w = 2 * np.pi * at
        g = level * {'d': w ** 2, 'v': w, 'a': np.ones_like(w)}[what]
        skip = 1 if f else 0
        f, a = [*f, *at[skip:]], [*a, *g[skip:]]
    n = len(f)
    amplitude = np.array(a)[:, None]
    tone = SineTone('Tone 1', 0.0, f, amplitude, [LOG] * (n - 1), [1.0] * (n - 1),
                    warning_lower=amplitude / 1.2, warning_upper=amplitude * 1.2,
                    abort_lower=amplitude / 1.4, abort_upper=amplitude * 1.4)
    return SineSweepSpecification([tone], ['1Z+'], ordinate_dim='acceleration',
                                  ordinate_unit='m/s**2')


def played(rows, f):
    """The acceleration (g) the control service plays at `f`: the segment's left row's quantity,
    along the straight line on logarithms where both its rows hold it, else constant."""
    k = max(i for i in range(len(rows) - 1) if rows[i]['freq_hz'] <= f)
    left, right = rows[k], rows[k + 1]
    value = left['value']
    if left['quantity'] == right['quantity']:
        n = np.log(right['value'] / value) / np.log(right['freq_hz'] / left['freq_hz'])
        value *= (f / left['freq_hz']) ** n
    w = 2 * np.pi * f
    return value * {'accel_g': 1.0, 'velocity_ips': w * IPS / G,
                    'disp_pp_in': w ** 2 * INCH / 2 / G}[left['quantity']]


V = 5.0 * IPS
D = V / (2 * np.pi * 10.0)
A = V * 2 * np.pi * 40.0


def test_a_sweep_arrives_in_the_quantity_each_stretch_holds():
    spec = swept([((5.0, 10.0), 'd', D), ((10.0, 40.0), 'v', V), ((40.0, 500.0), 'a', A)])
    _p, part = seeded(spec, 'sine')
    rows = value_of(part, 'profile.rows')
    assert [row['quantity'] for row in rows[:3]] == ['disp_pp_in', 'velocity_ips', 'accel_g']
    assert [row['freq_hz'] for row in rows[:3]] == pytest.approx([5.0, 10.0, 40.0])
    assert rows[0]['value'] == pytest.approx(2 * D / INCH) and rows[1]['value'] == pytest.approx(5)
    tone = spec.tones[0]
    for f, a in zip(tone.frequency, tone.amplitude[:, 0], strict=True):
        assert played(rows, f) == pytest.approx(a / G, rel=1e-5), f
    (shown,) = [each for each in seeds.shown(part) if each['path'] == 'profile.rows']
    assert 'in peak to peak' in shown['lines'][0] and 'in/s' in shown['lines'][1]


@pytest.mark.parametrize('order', ['avd', 'dav', 'vd', 'd'])
def test_the_rows_play_what_the_points_in_g_played(order):
    corners, edges = [], [5.0, 12.0, 37.0, 200.0]
    level = 1.0
    for k, what in enumerate(order):
        w = 2 * np.pi * edges[k]
        corners.append(((edges[k], edges[k + 1]), what, level / {'d': w ** 2, 'v': w, 'a': 1}[what]))
        level *= {'d': (edges[k + 1] / edges[k]) ** 2, 'v': edges[k + 1] / edges[k], 'a': 1}[what]
    spec = swept(corners)
    rows = value_of(seeded(spec, 'sine')[1], 'profile.rows')
    tone = spec.tones[0]
    for f in np.geomspace(5.0, tone.frequency[-1] * 0.999, 97):
        k = np.searchsorted(tone.frequency, f, side='right') - 1
        a = np.exp(np.interp(np.log(f), np.log(tone.frequency[k:k + 2]),
                             np.log(tone.amplitude[k:k + 2, 0])))
        assert played(rows, f) == pytest.approx(a / G, rel=2e-5), (order, f)


def test_a_stretch_after_a_slope_stays_in_g_and_a_varying_band_keeps_its_rows():
    # a slope of no constant quantity meets constant displacement: a row in inches there would
    # make the slope before it flat
    spec = swept([((5.0, 10.0), 'd', D), ((10.0, 40.0), 'v', V)], per=5)
    spec.tones[0].amplitude[0, 0] *= 3.0
    for held in spec.tones[0].limits.values():
        held[0, 0] *= 3.0
    rows = value_of(seeded(spec, 'sine')[1], 'profile.rows')
    assert {row['quantity'] for row in rows} == {'accel_g'} and len(rows) == 9
    spec = swept([((5.0, 10.0), 'd', D)], per=5)
    for side in ('abort_lower', 'abort_upper'):
        held = spec.tones[0].limits[side]
        held[:2, 0] *= 1.05
    part = seeded(spec, 'sine')[1]
    rows = value_of(part, 'profile.rows')
    typed = [each['path'] for each in part['protective']]
    assert typed == [f'profile.rows.{k}.abort_db' for k in range(len(typed))]
    assert len(rows) == len(typed) + 1 > 2


def test_the_sweeps_of_a_test_are_counted_out_level_by_level():
    p, name = stated('sine', quality={'sweep': {
        'rate': 1.0, 'unit': 'oct/min', 'law': 'log', 'direction': 'both', 'sweeps': 2}})
    part = seeds.seed(p, name, 'sine')
    shown = {each['path']: each['lines'] for each in seeds.shown(part)}
    assert shown['schedule.levels_db'] == ['-12, -6, 0 dB']
    assert shown['schedule.holds'] == ['1 sweep, 1 sweep, 2 sweeps']
    assert shown['test.path'] == ['Up and down']
    # the schedule alone ends the test: nothing else counts its sweeps
    assert not {'schedule.full_level', 'test.end'} & set(shown)


# ---- an issued spectrum and a test of a waveform -------------------------------------------------

def test_a_spectrum_is_sent_to_the_operation_whose_pulse_is_issued():
    """Issue Revision takes what Replicate Shock makes, and not a synthesized pulse."""
    p = Project('Shock')
    p.add('Spectrum', shock([3.0, 3.0], [9.0, 6.0]))
    (entry,) = seeds.offers(p, 'classical_shock')
    title = next(op.title for op in ops_specify_shock.OPERATIONS
                 if op.id == 'project.replicate_shock')
    assert title in entry['refused'] and 'Synthesize' not in entry['refused'] and 'SRS' in entry['refused']


def test_what_is_issued_is_told_of_first(monkeypatch):
    p = Project('Shock')
    pulse = SOURCES['twr'][1]
    for k in range(3):
        p.add(f'Flight {k}', pulse())
    p.add('Spectrum', shock([3.0, 3.0], [9.0, 6.0]))
    monkeypatch.setattr(seeds, 'issued_names', lambda project: {'Spectrum'}, raising=False)
    assert seeds.offers(p, 'classical_shock')[0]['name'] == 'Spectrum'


@pytest.mark.parametrize('module', MODULES)
def test_an_issue_form_with_nothing_to_take_says_where_what_is_issued_goes(module):
    op = next(op for op in ops_specify_issue.OPERATIONS if op.id == f'project.issue_to_{module}')
    param = next(param.to_json() for param in op.params if param.name == 'specification')
    told = {each['options_from']: each['says'] for each in param['issued_elsewhere']}
    assert param['options_from'] not in told and len(told) == 3
    if module == 'classical_shock':
        says = told['verb:issued_shock_specification']
        assert 'Issue to SRS' in says and 'Replicate Shock' in says and 'Synthesize' not in says


# ---- what is issued, by its name and revision ---------------------------------------------------

def two_revisions(module='random', quality=None):
    """Revision A of a specification, and B, which further steps of the next derivation made."""
    p, name = stated(module, {'test_duration': 300.0}, quality)
    accept_no_check(p)
    issue(p, 'project.issue_derivation', specification=name, by='A. Person', with_open=True,
          name='Shelf Life Ascent')
    issue(p, 'project.start_derivation', event='Event', revises='Record', name='Next',
          steps_kept='all')
    p.add('Ascent Limit (2) Profile', SOURCES[module][1]())
    p.append_step('Next', 'combine', 'any.combine', {'test_duration': 300.0},
                  {'test_duration': {'by': 'person'}}, ['Flight'], ['Ascent Limit (2) Profile'])
    accept_no_check(p)
    issue(p, 'project.issue_derivation', derivation='Next', by='A. Person', with_open=True,
          specification='Ascent Limit (2) Profile')
    return p


def test_what_is_issued_is_named_for_its_specification_and_revision():
    p = two_revisions()
    a, b = 'Shelf Life Ascent Revision A', 'Shelf Life Ascent Revision B'
    assert a in p and b in p and 'Ascent Limit (2) Profile' not in p
    (entry,) = p['Life'].specifications
    assert entry['name'] == 'Shelf Life Ascent', 'what both are revisions of'
    for name, revision in ((a, 'A'), (b, 'B')):
        issue_ = seeds.issue_of(p, name)
        assert (issue_['revision'], issue_['state'], issue_['inputs_changed']) == (
            revision, [], [])


@pytest.mark.parametrize('module', ['random', 'srs', 'sine', 'mixed', 'mimo_random'])
def test_a_setup_is_titled_by_the_specification_and_its_revision(module):
    name, revision = 'Shelf Life Ascent', 'B'
    part = seeds.seed(two_revisions(module), f'{name} Revision {revision}', module)
    seeds.discard(part)
    assert value_of(part, 'title') == f'{name}, revision {revision}'
    assert value_of(part, 'specification.document') == f'{name}, revision {revision}'
    shown = {each['label']: each['lines'] for each in seeds.shown(part)}
    assert shown['Specification document'] == [f'{name}, revision {revision}']
    if module in ('random', 'mimo_random'):
        assert shown['Time at full level'] == ['300 s']


def test_what_is_not_issued_is_named_so_as_the_document():
    _p, part = seeded(SOURCES['random'][1](), 'random')
    assert value_of(part, 'specification.document') == f'{part["origin"]["object"]}, not issued'


def test_where_a_setup_came_from_says_its_revision_once():
    p = two_revisions()
    said = {name: seeds.standing_of(p, name, seeds.issue_of(p, name))['words']
            for name in ('Shelf Life Ascent Revision A', 'Shelf Life Ascent Revision B')}
    assert list(said.values()) == [
        'Setup seeded from "Shelf Life Ascent", revision A, which is superseded by revision B.',
        'Setup seeded from "Shelf Life Ascent", revision B, as issued.']
