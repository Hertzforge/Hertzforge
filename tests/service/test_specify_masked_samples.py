"""No Specify operation reads a sample Screen Data masked: every one that takes a time history is run
on a record whose masked stretch holds nothing, absurd values and other absurd values, and answers
alike. One added later that takes a time history has to be put here, or say why not."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.component_map import ComponentMap
from hertzforge.core.data import HARDWARE, TimeHistory
from hertzforge.core.geometry import Geometry
from hertzforge.core.screen_record import (
    finding_as_held,
    samples_of,
    screen_of,
    with_screen,
)
from hertzforge.core.shocks import Shock
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.service import projects
from hertzforge.service.ops_specify_mission import _Past, _peakedness
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

OPS = {op.id: op for op in OPERATIONS}
RATE = 2048.0
T = np.arange(int(40 * RATE)) / RATE
#: seconds masked on the first channel
GAP = (22.0, 24.0)
FILLS = (0.0, 1e6, -3e4)

#: operations that take a time history and are not held here, each with why
NOT_HELD = {
    'project.add_environment_source': 'names the record in the environment and reads no sample',
    'project.same_channels': 'names channels and reads no sample',
    'project.state_stood': 'names the record and reads no sample',
    'project.declare_region': 'names channels and reads no sample',
    'project.screen_data': 'makes the mask, from the record as it was measured',
    'project.screen_findings': 'shows what the screen found',
    'project.apply_finding_action': 'changes the screen itself',
}


def run(p, op_id, **given):
    op = OPS[f'project.{op_id}']
    return op.run(p, op.resolve(given, objects={
        name: projects.kind_of(obj) for name, obj in p.items()}))


def rows(kind):
    noise = np.random.default_rng(3).standard_normal((2, T.size))
    if kind == 'sine':
        sweep = np.where((T >= 4.0) & (T < 34.0), 20.0 * np.sin(
            2 * np.pi * 10.0 * 6.0 / np.log(2.0) * (2.0 ** (np.clip(T - 4.0, 0, 30) / 6.0) - 1.0)),
            0.0)
        return 0.01 * noise + sweep
    if kind in ('shock', 'unmarked'):
        out = 0.05 * noise
        for at in (5.0, 23.5, 30.0):
            s = np.maximum(T - at, 0.0)
            speed = (1 - np.exp(-300.0 * s)) * np.exp(-60.0 * s) * np.sin(2 * np.pi * 60.0 * s)
            pulse = np.gradient(speed, 1.0 / RATE)
            out += 200.0 * pulse / np.abs(pulse).max()
        return out
    return 3.0 * noise + 3.0 * np.sin(2 * np.pi * 100.0 * T)


def project_of(kind, fill, gap=GAP, values=None):
    """A derivation whose one record was screened, with `fill` in what was masked of it."""
    p = Project('Masked')
    run(p, 'new_environment', name='Life')
    run(p, 'add_environment_event', event='Cruise', duration_s=60.0,
        kind={'sine': 'sine', 'shock': 'shock', 'unmarked': 'shock'}.get(kind, 'random_and_tones'))
    made = TimeHistory(T, rows(kind) if values is None else values,
                       response_dof=['1Z+', '2Z+'],
                       ordinate_dim=['acceleration'] * 2, ordinate_unit=['g'] * 2)
    made.source = HARDWARE
    if kind == 'shock':
        made.shocks = tuple(Shock(at, 0.5) for at in (4.9, 23.4, 29.9))
    lost = (T >= gap[0]) & (T < gap[1])
    made.ordinate[0, lost] = np.nan
    p.add('Run', made)
    p.add('Map', ComponentMap('points', ['1Z+', '2Z+'], ['3Z+'], [
        {'low': 10.0, 'high': 500.0, 'route': 'rigid', 'matrix': [[0.5, 0.5]]}]))
    fixture = Geometry(node_id=[1, 2], node_xyz=[(0.0, 0.0, 0.0), (0.4, 0.0, 0.0)])
    fixture.length_unit = 'm'
    p.add('Fixture', fixture)
    run(p, 'declare_component', name='Box', geometry='Fixture', interface_points='1\n2')
    run(p, 'add_environment_source', event='Cruise', source='Run', source_class='field')
    run(p, 'start_derivation', event='Cruise', name='Record')
    run(p, 'screen_data', source='Run', derivation='Record',
        **({'signal': 'shock'} if kind in ('shock', 'unmarked') else {}))
    seen = p['Run Screened']
    screen = screen_of(seen)
    # the record as it was measured keeps its own samples
    p['Run'].ordinate = np.array(p['Run'].ordinate)
    seen.ordinate = np.array(seen.ordinate)
    seen.ordinate[0, lost] = fill
    # the same screen of the same record, whatever its masked samples hold
    seen.comment[:] = with_screen(seen, screen).comment
    assert screen_of(seen) is not None
    return p


MADE = {'source': 'Run Screened', 'derivation': 'Record'}
RAISED = {'specification': 'Run Screened', 'derivation': 'Record', 'basis': 'A rule', 'keep': True}
SHOCKS = {'source': 'Run Screened', 'low': 5.0, 'high': 200.0, 'per_octave': '6'}
#: {operation: [(kind of record, what it is asked)]}
ASKED = {
    'fatigue': [('random', {'source': 'Run Screened', 'record': 1}),
                ('random', {'source': 'Run Screened', 'record': 2}),
                ('random', {'source': 'Run Screened', 'record': 2, 'test': 'Run Screened',
                                'test_record': 1})],
    'suggest_reduction': [('random', {'source': 'Run Screened'})],
    'reduce_data': [('random', MADE)],
    'propose_shocks': [('shock', {'source': 'Run Screened'}),
                       ('unmarked', dict(MADE, accept='clear'))],
    'suggest_shock_settings': [('shock', {'source': 'Run Screened'})],
    'screen_shocks': [('shock', dict(MADE, low=5.0, high=200.0, per_octave='6'))],
    'condition_shocks': [('shock', dict(MADE, high_pass=0.2))],
    'reduce_shocks': [('shock', SHOCKS)],
    'limit_shocks': [('shock', dict(MADE, low=5.0, high=200.0, per_octave='6', 
                                    reject='Run Screened event 2, 1Z+'))],
    'replicate_shock': [('shock', dict(MADE, event=1)), ('shock', dict(MADE, event=2)),
                        ('shock', dict(MADE, event=3, high_pass=0.2))],
    'track_sweep': [('sine', dict(MADE, channel='1Z+', low_hz=10.0, high_hz=300.0,
                                  rate='10 oct/min'))],
    'find_tones': [('random', {'source': 'Run Screened'})],
    'lift_tones': [('random', dict(MADE, classes='100: sine', dof='1Z+'))],
    'map_to_component': [('random', dict(MADE, map='Map')), ('shock', dict(MADE, map='Map'))],
    'take_axis': [('random', dict(MADE, component='Box', axis='Z')),
                  ('shock', dict(MADE, component='Box', axis='Z', history_way='point', point='Node 1'))],
    'add_expansion_allowance': [('random', dict(RAISED, allowance='3')),
                                ('shock', dict(RAISED, allowance='20-200: 3'))],
    'replication_reference': [('random', MADE), ('random', dict(MADE, trim='1 to 20')),
                              ('random', dict(MADE, trim='20 to 30'))],
}
#: operations that read the time history behind an object they take
BEHIND = {
    'life_damage': [('random', {'derivation': 'Record', 'spectra': 'Run Screened', 'records': '1',
                                    'low': 20.0, 'b': 7.5, 'q': 10.0, 'basis': 'A rule'}),
                    ('random', {'derivation': 'Record', 'spectra': 'Run Screened', 'records': '2',
                                    'low': 20.0, 'b': 7.5, 'q': 10.0, 'basis': 'A rule'})],
    'suggest_test_track': [('random', {'environment': 'Life', 'event': 'Cruise',
                                           'test_duration': 60.0})],
}
#: cases with nothing to say of a mask: a channel with none, and sizes proposed for a reduction that
#: says it itself
WITHOUT_WORDS = {('fatigue', 2), ('life_damage', 2), ('suggest_reduction', 1)}


def plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): plain(each) for k, each in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(each) for each in value]
    if isinstance(value, np.ndarray):
        return plain(value.tolist())
    if isinstance(value, str):      # a name that ends in the hash of the record read
        # and the hash itself, by which a finding says which content it was raised of
        return re.sub(r'\([0-9a-f]{8}\)|^[0-9a-f]{64}$', '()', value)
    if isinstance(value, (float, complex, np.number)):
        return repr(complex(f'{complex(value).real:.9g}') + 1j * float(f'{complex(value).imag:.9g}'))
    return value


def answer(p, op_id, given):
    """What an operation says and adds, or how it refuses."""
    before = dict(p)
    try:
        views = run(p, op_id, **given)
    except ProtocolError as error:
        return {'refused': plain(str(error))}
    out = {'views': plain(views)}
    for name, made in p.items():
        if name not in before and hasattr(made, 'ordinate'):
            values = np.asarray(samples_of(made).history.ordinate
                                if isinstance(made, TimeHistory) else made.ordinate)
            out[name] = plain([made.abscissa, values])
    last = p['Record'].steps[-1]
    if last['operation'] == f'project.{op_id}':
        out['step'] = plain([last['note'], [
            {key: held for key, held in entry.items() if key in ('notes', 'findings')}
            for entry in last['quality']]])
    return out


def test_every_operation_that_takes_a_time_history_is_held():
    taking = {op.id for op in OPERATIONS if op.workspace == 'specify' and any(
        'time_history' in str(each.options_from) for each in op.params)}
    assert taking - {f'project.{each}' for each in ASKED} == set(NOT_HELD)
    assert all(f'project.{each}' in OPS for each in (*ASKED, *BEHIND))


@pytest.mark.parametrize(('op_id', 'k', 'kind', 'given'), [
    pytest.param(op_id, k, kind, given, id=f'{op_id} {k}')
    for op_id, asked in (ASKED | BEHIND).items() for k, (kind, given) in enumerate(asked, 1)])
def test_no_masked_sample_changes_an_answer(op_id, k, kind, given):
    first, *others = [answer(project_of(kind, fill), op_id, given) for fill in FILLS]
    for other in others:
        assert other == first
    # an answer, or a refusal that is about the gap: a request refused for its form shows nothing
    if (op_id, k) in WITHOUT_WORDS:
        assert 'refused' not in first, first
        return
    assert re.search('mask|missing|gap|left out', str(first).lower()), first
    if 'refused' in first:
        assert re.search('mask|missing|gap', first['refused'].lower()), first


def test_tones_are_read_from_the_run_that_is_not_masked():
    t = np.arange(int(60 * RATE)) / RATE
    values = (np.random.default_rng(0).standard_normal(t.size) * np.sqrt(1e-2 * RATE / 2)
              + 3.0 * np.sin(2 * np.pi * 100.0 * t))
    values[20000:81440] = 0.0
    p = Project('Tones')
    made = TimeHistory(t, values[None], response_dof=['1Z+'], ordinate_dim=['acceleration'],
                       ordinate_unit=['g'])
    made.source = HARDWARE
    p.add('R', made)
    run(p, 'new_environment', name='Life')
    run(p, 'add_environment_event', event='Cruise', kind='random_and_tones', duration_s=60.0)
    run(p, 'add_environment_source', event='Cruise', source='R', source_class='field')
    run(p, 'start_derivation', event='Cruise', name='Record')
    run(p, 'screen_data', source='R', derivation='Record')
    run(p, 'lift_tones', source='R Screened', classes='100: sine', derivation='Record')
    floor, (tone,) = p['R Screened Floor'], p['Tones of R Screened'].tones
    clear = (floor.abscissa > 120.0) & (floor.abscissa < 900.0)
    assert abs(10.0 * np.log10(np.real(floor.ordinate[0][clear]).mean() / 1e-2)) < 0.3
    assert float(np.ravel(tone.amplitude)[0]) == pytest.approx(3.0, abs=0.1)
    assert 'Screen Data masked' in str(p['Record'].steps[-1])


def test_a_replication_reference_says_where_the_gap_is_and_waits_for_the_part_kept():
    p = project_of('random', 0.0)
    with pytest.raises(ProtocolError, match=r'masked 22 to 24 s.*Part kept.*longest'):
        run(p, 'replication_reference', **MADE)
    run(p, 'replication_reference', trim='1 to 20', **MADE)
    step = p['Record'].steps[-1]
    kept = p[step['produced'][0]['name']]
    assert np.isfinite(kept.ordinate).all() and kept.ordinate.shape[1] <= 19 * RATE + 1
    assert 'masked 22 to 24 s' in str(step) and 'the part kept has none of it' in str(step)


def leave_out(p, channel=0):
    """The screen of the record with this channel left out."""
    seen = p['Run Screened']
    screen = dict(screen_of(seen))
    finding = SpecifyFinding.of('dead', channel=channel, channel_name='1Z+',
                                default_action='reject_channel')
    screen['findings'] = [*screen['findings'],
                          finding_as_held(finding) | {'action': 'reject_channel'}]
    seen.comment[:] = with_screen(seen, screen).comment


@pytest.mark.parametrize(('op_id', 'kind', 'given'), [
    ('replication_reference', 'random', dict(MADE, trim='1 to 20')),
    ('lift_tones', 'random', dict(MADE, classes='100: sine', dof='2Z+')),
    ('condition_shocks', 'shock', dict(MADE, high_pass=0.2)),
    ('take_axis', 'random', dict(MADE, component='Box', axis='Z')),
    ('replicate_shock', 'shock', MADE)])
def test_a_channel_left_out_is_not_read_and_is_named(op_id, kind, given):
    p = project_of(kind, 0.0)
    leave_out(p)
    run(p, op_id, **given)
    made = [p[each['name']] for each in p['Record'].steps[-1]['produced']]
    assert {str(dof) for each in made if hasattr(each, 'response_dof')
            for dof in each.response_dof} == {'2Z+'}
    assert 'left it out' in str(p['Record'].steps[-1])


@pytest.mark.parametrize(('op_id', 'kind', 'given'), [
    ('replication_reference', 'random', dict(MADE, records='1')),
    ('find_tones', 'random', {'source': 'Run Screened', 'records': '1'}),
    ('fatigue', 'random', {'source': 'Run Screened', 'record': 1}),
    ('replicate_shock', 'shock', dict(MADE, dofs='1Z+'))])
def test_a_channel_left_out_is_refused_when_it_is_asked_for(op_id, kind, given):
    p = project_of(kind, 0.0)
    leave_out(p)
    with pytest.raises(ProtocolError, match='left'):
        run(p, op_id, **given)


def test_a_kurtosis_does_not_count_what_was_masked():
    read = [_peakedness(project_of('random', fill), 'Run Screened', 0, [], _Past())
            for fill in FILLS]
    assert read[0] == read[1] == read[2]
    assert 2.5 < read[0][0] < 3.2
