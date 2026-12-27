"""What a replication keeps of how it was made, and what a record played as it was is held to."""

import json

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge.core.derivation import open_findings
from hertzforge.core.screening import check_gaps, check_missing
from hertzforge.core.time_mask import TimeMask

from . import test_specify_screen as screened
from . import test_specify_shock as shocks
from .test_specify_screen import history, life, run

RATE = screened.RATE


def peaky():
    """40 s of noise, one second of which is far from Gaussian."""
    x = np.random.default_rng(4).normal(0.0, 1.0, 40 * RATE)
    x[5 * RATE:5 * RATE + 400:40] = 9.0
    return history(np.array([x]))


def severity(p, specification=None):
    record, environment = p['Record'], p['Life']
    event = environment.event(record.event)
    return {each.kind: each.severity
            for each in open_findings(p, record, environment, event, specification)}


@pytest.mark.parametrize('kind, expected', [('random', 'blocks'), ('replication', 'note')])
def test_high_kurtosis_does_not_block_a_record_that_is_replayed(kind, expected):
    p = life({'Flight': peaky()}, kind=kind)
    run(p, 'project.screen_data', source='Flight', derivation='Record')
    assert severity(p)['kurtosis'] == expected


def test_a_replication_of_an_event_of_another_kind_is_not_held_to_it_either():
    p = life({'Flight': peaky()})
    run(p, 'project.screen_data', source='Flight', derivation='Record')
    run(p, 'project.replication_reference', source='Flight Screened', derivation='Record')
    made = p['Record'].steps[-1]['produced'][0]['name']
    assert severity(p, made)['kurtosis'] == 'note'


def test_the_unit_of_a_limit_is_said_once():
    p = life({'Flight': peaky()})
    views = run(p, 'project.screen_data', source='Flight', derivation='Record')
    said = str(views) + str([each.said or each.finding for each in open_findings(
        p, p['Record'], p['Life'], p['Life'].event('Cruise'))])
    assert 'kurtosis' in said and 'kurtosis kurtosis' not in said


def test_a_reference_records_the_part_kept_the_filters_the_taper_and_its_time_on_test():
    p = life({'Flight': peaky()}, kind='replication')
    run(p, 'project.replication_reference', source='Flight', trim='2-12', taper_s=0.5,
        high_pass=5.0, derivation='Record')
    (entry,) = p['Record'].steps[-1]['quality']
    assert entry['test_seconds'] == pytest.approx(10.0, abs=2 / RATE)
    assert entry['part_kept_s'] == pytest.approx([2.0, 12.0], abs=2 / RATE)
    assert entry['of_seconds'] == pytest.approx(40.0, abs=2 / RATE)
    assert entry['filters']['high_pass_hz'] == 5.0 and entry['filters']['low_pass_hz'] is None
    assert (entry['taper_s'], entry['scale'], entry['sample_rate_hz']) == (0.5, 1.0, RATE)
    json.dumps(entry)


def test_a_replicated_shock_records_the_same():
    p = shocks.service()
    shocks.run(p, 'replicate_shock', source='Drop A', high_pass=5.0, highest=5000.0,
               derivation='Record')
    (entry,) = p['Record'].steps[-1]['quality']
    window = shocks.WINDOWS[0]
    assert entry['test_seconds'] == pytest.approx(window.duration, abs=2 / shocks.RATE)
    assert entry['part_kept_s'][0] == pytest.approx(window.start, abs=2 / shocks.RATE)
    assert entry['filters']['high_pass_hz'] == 5.0
    assert {each['quantity'] for each in entry['peaks']} == {'acceleration', 'velocity'}
    json.dumps(entry)


@pytest.mark.parametrize('length, offered', [(4, True), (5, False), (40, False)])
def test_a_straight_line_is_offered_only_across_a_gap_it_can_fill(length, offered):
    x = history(np.array([np.random.default_rng(1).normal(size=4 * RATE)]))
    gone = history(x.ordinate.copy())
    gone.ordinate[0, 1000:1000 + length] = np.nan
    (missing,) = [each for each in check_missing(gone).findings if each.kind == 'missing']
    mask = TimeMask.empty(x.abscissa.size, float(RATE), 1).mark_runs([(1000, 1000 + length)], 'gap')
    (gap,) = check_gaps(x, mask).findings
    for found in (missing, gap):
        assert ('interpolate' in found.actions) == offered


def test_a_gap_at_the_end_of_a_record_is_offered_no_straight_line():
    x = history(np.array([np.random.default_rng(1).normal(size=4 * RATE)]))
    mask = TimeMask.empty(x.abscissa.size, float(RATE), 1).mark_runs(
        [(x.abscissa.size - 2, x.abscissa.size)], 'gap')
    assert check_gaps(x, mask).findings[0].actions == ()


def test_feasibility_says_what_velocity_and_travel_are_against():
    from hertzforge.core.data import TransientSpecification
    from hertzforge.project import Project
    from hertzforge.service.ops_specify_issue import OPERATIONS

    op = next(op for op in OPERATIONS if op.id == 'project.check_feasibility')
    t = np.arange(4096) / 4096.0
    p = Project('Station')
    p.add('Wave', TransientSpecification(
        t, [np.sin(2 * np.pi * 40.0 * t) * np.hanning(t.size)], response_dof=['1Z+'],
        ordinate_dim=['acceleration'], ordinate_unit='m/s**2'))
    given = {'specification': 'Wave', 'moving_mass': 55.1}

    def table(**more):
        views = op.run(p, op.resolve({**given, **more}, objects={
            'Wave': 'transient_specification'}, verbs={'Wave': ()}))
        return [row[1] for row in views[1]['rows']], str(views[0])

    shown, said = table(body_mass=100.0)
    assert 'Peak velocity against the body' in shown
    assert 'Peak travel each way against the body' in shown and '1.551 times' in said
    shown, said = table()
    assert 'Peak velocity' in shown and 'body is taken as fixed' in said


# ---- both ends at rest ---------------------------------------------------------------------------

def ends(waveform):
    """The larger end sample of each channel over its peak: what the control service judges."""
    rows = np.abs(np.real(waveform.ordinate))
    return np.max(rows[:, [0, -1]], axis=1) / np.max(rows, axis=1)


@pytest.mark.parametrize('form', [{}, {'high_pass': 5.0}, {'sample_rate': RATE / 2}])
def test_a_replication_reference_ends_at_rest_without_being_asked(form):
    p = life({'Flight': peaky()}, kind='replication')
    assert ends(p['Flight']).max() > 1e-3
    run(p, 'project.replication_reference', source='Flight', derivation='Record', **form)
    step = p['Record'].steps[-1]
    (entry,) = step['quality']
    assert ends(p[step['produced'][0]['name']]).max() <= 1e-3
    assert entry['at_rest'] and entry['taper_s'] > 0.0 and entry['findings'] == []
    assert any('taper' in note and 'none was stated' in note for note in entry['notes'])


def test_ends_a_person_leaves_as_measured_block_issue():
    p = life({'Flight': peaky()}, kind='replication')
    run(p, 'project.replication_reference', source='Flight', derivation='Record', at_rest=False)
    (entry,) = p['Record'].steps[-1]['quality']
    (found,) = [each for each in entry['findings'] if each['kind'] == 'ends_not_at_rest']
    assert found['severity'] == 'blocks' and found['person_only']
    assert found['measured'] > found['limit'] == 1e-3
    kinds = [each.kind for each in open_findings(p, p['Record'], p['Life'],
                                                 p['Life'].event('Cruise'))]
    assert 'ends_not_at_rest' in kinds


def test_a_replicated_shock_without_a_taper_says_its_ends_are_not_at_rest():
    p = shocks.service()
    shocks.run(p, 'replicate_shock', source='Drop A', taper=0.0, derivation='Record')
    (entry,) = p['Record'].steps[-1]['quality']
    made = p[p['Record'].steps[-1]['produced'][0]['name']]
    assert ('ends_not_at_rest' in [each['kind'] for each in entry['findings']]) \
        == bool(ends(made).max() > 1e-3)


@pytest.mark.parametrize('dofs, said', [(['1Z+', '7Z+'], True), (['1Z+', '1X+'], False)])
def test_one_point_of_a_structure_measured_at_several_is_said_to_leave_motion_out(dofs, said):
    from hertzforge.core.data import TimeHistory
    from hertzforge.report import derivation as told

    one = peaky()
    flight = TimeHistory(one.abscissa, np.random.default_rng(4).normal(0.0, 1.0, (2, 40 * RATE)), dofs,
                         ordinate_dim='acceleration')
    flight.source = 'hardware'
    p = life({'Flight': flight}, kind='replication')
    run(p, 'project.screen_data', source='Flight', derivation='Record')
    run(p, 'project.replication_reference', source='Flight Screened', records='1', derivation='Record')
    accept_no_check(p)
    run(p, 'project.issue_derivation', with_open=True, derivation='Record', by='A. Person')
    held = told.content(p['Record'], environment=p['Life'], objects=p)
    row = dict(told.sheet_facts(held)).get('Known differences', '')
    limits = ' '.join(held['limits'])
    # the event says neither shock nor vibration, so the numbers cover both
    assert ("one axis at a time, which in a simulated study read a component's stress low on average, "
            'by about 6 to 7 dB on a box and about 4 to 6 dB on frames.' in row) is said
    assert 'varied widely' not in row, 'the sheet has the one sentence'
    assert ('measured at 2 locations, one axis at a time. In a simulated study that read' in limits
            and 'part from running the axes in turn; single cases varied widely.' in limits) is said


@pytest.mark.parametrize('kind, operation, numbers', [
    ('shock', 'replicate_shock', "peak stress low on average, by about 7 dB on a box and about 6 dB on"),
    ('replication', 'replicate_shock', "peak stress low on average, by about 7 dB on a box and about 6"),
    ('random', 'replication_reference', "'s stress low on average, by about 6 dB on a box and about 4 dB"),
    ('sine', 'replication_reference', "'s stress low on average, by about 6 to 7 dB on a box and about 4 to"),
    ('replication', 'replication_reference', "by about 6 to 7 dB on a box and about 4 to 6 dB on frames")])
def test_the_numbers_are_those_of_what_the_record_says_was_replicated(kind, operation, numbers):
    from types import SimpleNamespace

    from hertzforge.report import derivation_kinds as kinds

    record = SimpleNamespace(specification={'name': 'Made'}, steps=[
        {'operation': f'project.{operation}', 'produced': [{'name': 'Made'}]}])
    (said,) = kinds._one_point(record, [{'role': '', 'locations': 3}], kind,
                               SimpleNamespace(response_dof=['1Z+']))
    assert numbers in said and 'measured at 3 locations' in said
