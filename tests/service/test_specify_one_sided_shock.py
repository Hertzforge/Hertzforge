"""A drop's pulse, a record cut to its shock, and marks made by hand: what a person meets when a
shock is not a pyroshock in a long record."""

import re

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import shock_environment as se
from hertzforge.core.data import ShockSpecification, TimeHistory
from hertzforge.service.ops_environment import STAGE_OPERATIONS, _open_now
from hertzforge.service.protocol import ProtocolError

from .test_specify_shock import G, kinds, run

RATE = 20480.0
GIVEN = {'source': 'Drop', 'derivation': 'Record'}
READ = {**GIVEN, 'per_octave': '12'}
#: the change of a 100 g half sine of 1 ms
CHANGE = 2 / np.pi * 100 * G * 1e-3


def history(row, label='hardware'):
    made = TimeHistory(np.arange(row.size) / RATE, np.atleast_2d(row), response_dof=['1Z+'],
                       ordinate_dim=['acceleration'], ordinate_unit=['m/s**2'])
    made.source = label
    return made


def half_sine(seconds=0.5, at=0.1):
    t = np.arange(round(seconds * RATE)) / RATE - at
    return np.where((t >= 0) & (t <= 1e-3), 100 * G * np.sin(np.pi * t / 1e-3), 0.0)


def ringing(seconds, at, noise=0.02):
    t = np.arange(round(seconds * RATE)) / RATE
    s, w = np.maximum(t - at, 0.0), 2 * np.pi * 900.0
    speed = (1 - np.exp(-w * s)) * np.exp(-300.0 * s) * np.sin(w * s)
    a = np.gradient(speed, 1 / RATE)
    return a * 500 / np.abs(a).max() + np.random.default_rng(3).normal(0.0, noise, t.size)


def held(row, *more):
    p = Project('Drops')
    p.add('Drop', history(row))
    for k, each in enumerate(more, 1):
        p.add(f'Drop {k}', history(each))
    run(p, 'new_environment', name='Life')
    run(p, 'add_environment_event', event='Release', kind='shock', duration_s=0.02)
    for name in [each for each in p if each.startswith('Drop')]:
        run(p, 'add_environment_source', event='Release', source=name, source_class='field')
    run(p, 'start_derivation', event='Release', name='Record')
    return p


def open_kinds(project):
    return [each.kind for each in _open_now(project, project['Record'])]


def text(views):
    return ' '.join(str(view.get('rows')) for view in views)


def test_a_calculated_pulse_is_found_in_its_zeros():
    p = held(half_sine())
    with pytest.raises(ProtocolError, match='for 0.9.* ms.*Lower "Least duration"'):
        run(p, 'propose_shocks', **GIVEN, accept='clear')
    views = run(p, 'propose_shocks', **GIVEN, accept='clear', shortest=0.0005)
    (window,) = p['Drop with shocks'].shocks
    assert window.start < 0.1 < window.stop
    assert '1Z+ is exactly zero over' in text(views) and 'taken as quiet' in text(views)


def test_a_record_with_too_little_data_says_its_own_length_too():
    x = np.full(round(0.5 * RATE), 3.0)
    x[1000:1020] = 50.0
    with pytest.raises(ValueError, match=r'the record is 0\.5 s long and .* of it is data'):
        se.propose_events(history(x), _flat_mask(x))


def _flat_mask(x):
    from hertzforge.core.screening import check_missing

    return check_missing(history(x), None).mask


@pytest.mark.parametrize('operation', ('set_shock', 'detect_shocks'))
def test_a_mark_made_by_hand_does_not_hold_up_its_own_derivation(operation):
    p = held(ringing(1.0, 0.4))
    run(p, operation, **({'history': 'Drop', 'shock': 1, 'start': 0.38, 'stop': 0.5}
                         if operation == 'set_shock' else {'source': 'Drop'}))
    assert p['Drop'].shocks and 'source_changed' not in open_kinds(p)
    # a step that read the marks as they were is still to be done again
    run(p, 'reduce_shocks', **READ)
    run(p, 'remove_shock', history='Drop', shock=1)
    assert 'source_changed' not in open_kinds(p) and 'input_changed' in open_kinds(p)


def test_what_was_measured_changing_still_does():
    p = held(ringing(1.0, 0.4))
    p['Drop'] = history(ringing(1.0, 0.5))
    run(p, 'set_shock', history='Drop', shock=1, start=0.48, stop=0.6)
    assert 'source_changed' in open_kinds(p)


def test_marks_by_hand_are_offered_where_shocks_are_marked():
    offered = {each.op: each.kinds for each in STAGE_OPERATIONS['screen']}
    assert offered['project.set_shock'] == offered['project.detect_shocks'] == ('shock',)


def test_a_refused_drop_names_the_field_that_answers_it_and_is_then_clean():
    p = held(half_sine())
    run(p, 'set_shock', history='Drop', shock=1, start=0.05, stop=0.3)
    with pytest.raises(ProtocolError, match='state it under "Velocity change the event had"'):
        run(p, 'reduce_shocks', **READ)
    run(p, 'reduce_shocks', **READ, known_change=str(CHANGE))
    assert not {'polarity', 'net_velocity', 'zero_shift'} & kinds(p['Record'].steps[-1])
    assert not [each for each in _open_now(p, p['Record'])
                if each.severity == 'blocks' and each.stage == 'reduce']


def test_an_event_listed_after_the_rule_left_it_is_not_open_any_more():
    cut = ringing(0.6, 0.02)
    cut[500:510] = np.nan
    p = held(ringing(1.0, 0.4), cut)
    run(p, 'propose_shocks_of_several', records='Drop\nDrop 1', derivation='Record')
    assert open_kinds(p).count('event_not_marked') == 1
    run(p, 'propose_shocks', source='Drop 1', accept='listed', events='1', derivation='Record')
    assert 'event_not_marked' not in open_kinds(p)


def test_an_event_over_most_of_its_record_is_not_called_longer_than_a_shock():
    row = ringing(0.03, 0.004, noise=0.002)
    (event,) = se.propose_events(history(row), window=0.0015).events
    said = {each.kind for each in event.against}
    assert 'event_long' not in said and 'event_fills' in said


def test_records_cut_to_their_shock_are_marked_by_the_rule():
    p = held(ringing(0.03, 0.004), ringing(0.03, 0.005))
    run(p, 'propose_shocks_of_several', records='Drop\nDrop 1', derivation='Record', window=0.0015)
    assert len(p['Record'].steps[-1]['produced']) == 2


def test_what_the_rule_leaves_is_said_with_why_and_where_to_list_it():
    cut = ringing(0.6, 0.3)
    cut[6200:6210] = np.nan
    p = held(cut)
    with pytest.raises(ProtocolError, match=(
            r'event 1 \(event touches samples that are not data\).*in Propose Shocks')):
        run(p, 'propose_shocks_of_several', records='Drop', derivation='Record')


def test_a_line_with_less_than_a_period_in_the_event_is_a_finding():
    p = held(ringing(0.03, 0.004))
    run(p, 'set_shock', history='Drop', shock=1, start=0.0, stop=0.03)
    run(p, 'reduce_shocks', **READ, low=20.0)
    assert 'event_short' in kinds(p['Record'].steps[-1])
    run(p, 'reduce_shocks', **READ, low=0.0, afresh=True)
    assert 'event_short' not in kinds(p['Record'].steps[-1])


def test_a_zero_shift_holds_the_issue_until_its_record_is_left_out():
    p = held(ringing(1.0, 0.4) + np.where(np.arange(RATE) > 0.45 * RATE, 30.0, 0.0),
             ringing(1.0, 0.4))
    for name in ('Drop', 'Drop 1'):
        run(p, 'set_shock', history=name, shock=1, start=0.38, stop=0.6)
    read = {**READ, 'more': 'Drop 1'}

    def blocks():
        return [each for each in _open_now(p, p['Record'])
                if each.kind == 'zero_shift' and each.severity == 'blocks']
    run(p, 'limit_shocks', **read, statistic='envelope')
    assert blocks()
    run(p, 'limit_shocks', **read, statistic='envelope', reject='Drop event 1, 1Z+')
    assert not blocks()


@pytest.mark.parametrize(('low', 'cut'), ((20.0, True), (0.0, False)))
def test_a_limit_a_table_cuts_short_says_so(low, cut):
    p = held(ringing(1.0, 0.4))
    run(p, 'set_shock', history='Drop', shock=1, start=0.38, stop=0.6)
    p.add('Table', ShockSpecification.from_breakpoints(
        [100.0, 1500.0], [90.0, 90.0], '1Z+', ordinate_unit='g', per_octave=12,
        warning=(-1.5, 3.0), abort=(-3.0, 6.0)))
    run(p, 'add_environment_source', event='Release', source='Table', source_class='table')
    run(p, 'limit_shocks', **READ, table='Table', statistic='envelope', low=low, high=1500.0)
    found = [each for each in _open_now(p, p['Record']) if each.kind == 'limit_band_cut']
    assert bool(found) is cut
    if cut:
        assert 'Table has levels from' in found[0].finding


def marked(*more, **window):
    p = held(ringing(1.0, 0.4), *more)
    for name in [each for each in p if each.startswith('Drop')]:
        run(p, 'set_shock', history=name, shock=1, start=0.38, stop=0.6)
    return p


def test_positive_and_negative_spectra_are_kept_beside_the_maximax():
    p = marked()
    views = run(p, 'reduce_shocks', **READ, signed=True)
    names = [each['name'] for each in p['Record'].steps[-1]['produced']]
    assert [p[each].kind for each in names] == ['positive', 'negative', 'maximax']
    up, down, most = (np.real(p[each].ordinate) for each in names)
    np.testing.assert_allclose(np.maximum(up, down), most)
    assert [view['title'] for view in views if view['view'] == 'spectrum'][1:] == [
        'Positive SRS of every record', 'Negative SRS of every record']


def test_the_records_to_leave_out_and_the_dofs_are_listed():
    from hertzforge.service.ops_specify_shock import OPERATIONS
    from hertzforge.service.param_lists import lists_of

    p = marked()
    assert lists_of('Drop', p['Drop']) == {'dofs': ['1Z+'], 'shock_records': ['Drop event 1, 1Z+']}
    fields = {param.name: param.to_json() for op in OPERATIONS if op.id == 'project.limit_shocks'
              for param in op.params}
    assert fields['reject']['offers'] == fields['restore']['offers'] == 'source.shock_records'
    assert fields['dofs']['offers'] == 'source.dofs'


def test_straight_lines_without_a_count_say_what_each_buys():
    p = marked()
    run(p, 'limit_shocks', **READ, statistic='envelope')
    limit = p['Record'].steps[-1]['produced'][0]['name']
    with pytest.raises(ProtocolError, match=r'at most: 2 points .* dB; 3 points .* dB'):
        run(p, 'shape_shock', limit=limit, slope='straight', tolerance='MIL-STD-810H',
            derivation='Record')


def test_a_limit_under_the_least_a_standard_accepts_is_a_finding():
    p = marked()
    run(p, 'limit_shocks', **READ, statistic='envelope')
    assert 'under_shock_floor' in kinds(p['Record'].steps[-1])
    run(p, 'limit_shocks', **READ, statistic='envelope', floor='SMC-S-016')
    assert 'under_shock_floor' not in kinds(p['Record'].steps[-1])


def test_findings_alike_are_one_row_and_the_limit_is_listed_first():
    from hertzforge.core.specify_findings import SpecifyFinding
    from hertzforge.service.ops_specify_shock import _findings

    alike = [SpecifyFinding.of('flat_top', record_name=f'Drop event {k}', channel_name=f'{k}Z+',
                               times=((0.1 * k, 0.1 * k + 0.01),), measured=float(k), unit='samples',
                               effect=f'The peak is cut at {k} g.') for k in range(1, 17)]
    (row,) = _findings('Findings', alike)['rows']
    assert row[3] == '(1 to 16) samples' and row[-1] == '16' and '(1 to 16) g' in row[6]
    p = marked(ringing(1.0, 0.41))
    view = run(p, 'limit_shocks', **READ, more='Drop 1', statistic='envelope')[0]
    assert view['series'][0]['name'] == 'Limit'


def with_nameless_table():
    """The marked drop beside a table of a shock spectrum that names no channel."""
    p = marked()
    p.add('Table', ShockSpecification.from_breakpoints(
        [25.0, 2000.0], [100.0, 900.0], '', per_octave=12, q=10.0))
    run(p, 'add_environment_source', event='Release', source='Table', source_class='table')
    return p


def test_a_table_that_names_no_channel_goes_by_its_own_name():
    p = with_nameless_table()
    views = run(p, 'limit_shocks', **READ, low=25.0, high=2000.0, table='Table',
                statistic='envelope')
    step = p['Record'].steps[-1]
    said = text(views) + step['note'] + str([entry.get('used') for entry in step['quality']])
    assert not re.search(r"Table, *['\"(:;]", said)
    assert ['Table'] in [entry.get('used') for entry in step['quality']]
    assert '1Z+, with a table that names no channel' in text(views)
    assert 'spans 2 DOFs' not in said


def test_a_table_that_names_no_channel_is_left_out_by_its_name():
    p = with_nameless_table()
    run(p, 'limit_shocks', **READ, low=25.0, high=2000.0, table='Table', statistic='envelope',
        reject='Table')
    (entry,) = [each for each in p['Record'].steps[-1]['quality'] if each.get('left_out')]
    assert entry['left_out'] == ['Table']
