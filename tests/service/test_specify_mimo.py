"""Several shakers in the Specify workspace (`service.ops_specify_mimo`): each operation against
the mathematics it wraps, the step it leaves, its replay, who may run it, and what it refuses."""

from __future__ import annotations

import asyncio
import copy
import json
import re
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core import field_to_lab as ftl
from hertzforge.core import reference_matrix as rm
from hertzforge.core import table_coordinates as tc
from hertzforge.core.data import HARDWARE, SIM, Frf, Psd, TimeHistory
from hertzforge.core.derivation import replay, rests_on_simulated
from hertzforge.core.environment import marks_of
from hertzforge.core.geometry import Geometry
from hertzforge.core.modal_response import modal_response_density
from hertzforge.core.progress import Cancelled, Ticker
from hertzforge.core.shapes import ShapeSet
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.core.transform import matrix_at
from hertzforge.io import reference_convert, seeds
from hertzforge.service import agent_levels, projects
from hertzforge.service import ops_environment as env
from hertzforge.service import ops_specify_mimo as mimo
from hertzforge.service.protocol import ProtocolError
from hertzforge.units import si_factor

from .conftest import wire_views
from .specify_requests import made_since
from .test_environment_ops import request, run

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_element_shapes import _cells

G = si_factor('g')
F = np.arange(20.0, 201.0, 5.0)
SAME = {'exponent': 7.0, 'service_seconds': 60.0, 'test_seconds': 60.0, 'margin_db': 0.0}
ANNEX, LIMIT = 'project.derive_reference_matrix', 'project.derive_limit_rebuild'
LEVELS, TABLE = 'project.reference_from_levels', 'project.derive_table_reference'
MAP, PREVIEW = 'project.expand_field', 'project.preview_lab_test'
CHOOSE, WRITE = 'project.choose_gauges_and_controls', 'project.write_reference_folder'
ACCEPT = 'project.accept_derivation_finding'


def psd_of(f, matrix, dofs, label=HARDWARE, dof=400.0, unit=G):
    """A matrix in g, lines x n x n, as the object the Reduce stage makes."""
    n = len(dofs)
    out = Psd(f, np.array([matrix[:, i, j] for i in range(n) for j in range(n)]) * unit ** 2,
              response_dof=[a for a in dofs for _b in dofs],
              reference_dof=[b for _a in dofs for b in dofs],
              ordinate_dim='acceleration**2/frequency')
    if dof is not None:
        out.statistical_dof = np.full(n * n, dof)
    out.source = label
    return out


def alike(measured):
    """Another record of the very same levels: apart in the last digits, since a copy to the bit is
    the one record twice, and is left out."""
    held = copy.deepcopy(measured)
    held.ordinate = held.ordinate * (1.0 + 1e-13)
    return held


def density(n, seed, looks=9, lines=F.size):
    """A complex matrix whose cross terms have a phase, so a conjugation error shows."""
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(lines, n, looks)) + 1j * rng.normal(size=(lines, n, looks))
    x[:, 1:] += (0.8 + 0.6j) * x[:, :1]
    return np.einsum('kia,kja->kij', np.conj(x), x) / looks


THREE = ['1X+', '2Y+', '3Z+']


def started(p, names, kind='random'):
    run(p, 'project.new_environment', name='Life', title='Carriage Life')
    run(p, 'project.add_environment_event', event='Cruise', kind=kind, duration_s=60.0,
        occurrences=10, location='Bay 1')
    for name in names:
        run(p, 'project.add_environment_source', event='Cruise', source=name,
            source_class='field')
    run(p, 'project.start_derivation', event='Cruise', name='Record')
    return p


@pytest.fixture
def project():
    p = Project('Several Shakers')
    p.add('Run 1', psd_of(F, density(3, 1), THREE))
    p.add('Run 2', psd_of(F, density(3, 2), THREE))
    p.add('Model', psd_of(F, density(3, 3), THREE, SIM))
    return started(p, ('Run 1', 'Run 2'))


def made_by(p, op, agent=None, **given):
    before = dict(p)
    views = run(p, op, agent, derivation='Record', **given)
    (added,) = made_since(p, before)
    return added, views


def last(p):
    return p['Record'].steps[-1]


def found(step):
    """The findings a step holds, each read back as the type it was."""
    return [SpecifyFinding.from_dict(each) for entry in step['quality']
            for each in entry.get('findings', ())]


def kinds(step):
    return [each.kind for each in found(step)]


def reported(p):
    """The text of the report of the derivation, issued for it."""
    from hertzforge.report.derivation import derivation_blocks

    accept_no_check(p)
    run(p, 'project.issue_derivation', with_open=True, derivation='Record', by='A. Person')
    return str(derivation_blocks({name: p[name] for name in p}))


def accept(p, name, text='The margin of the article was shown by analysis.'):
    run(p, ACCEPT, derivation='Record', finding=name, by='A. Person', text=text)


def same(spec, ref):
    want = ref.to_specification()
    assert list(spec.response_dof) == list(want.response_dof)
    assert list(spec.reference_dof) == list(want.reference_dof)
    assert np.array_equal(spec.abscissa, want.abscissa)
    assert np.allclose(spec.ordinate, want.ordinate, rtol=1e-12, atol=0)


def records_of(p, *names, weights=None):
    return [rm.RecordMatrix(F, p[name].ordinate.T.reshape(F.size, 3, 3) / G ** 2, tuple(THREE),
                            200.0, 1.0 if weights is None else weights[k], 'g', name,
                            p[name].source) for k, name in enumerate(names)]


# ---- the reference matrix -------------------------------------------------------------------

def test_the_reference_is_the_annexs_and_its_step_says_so(project, validate):
    rule = {**SAME, 'service_seconds': 6000.0, 'exponent': 8.0, 'margin_db': 1.0}
    added, views = made_by(project, ANNEX, source='Run 1', more='Run 2', weights='2, 1', **rule)
    wire_views(views, validate)
    want = rm.derive_annex(records_of(project, 'Run 1', 'Run 2', weights=(2.0, 1.0)), **rule)
    same(project[added], want)
    step = last(project)
    assert step['stage'] == 'combine' and step['operation'] == ANNEX
    assert [each['name'] for each in step['reads']] == ['Run 1', 'Run 2']
    assert [each['name'] for each in step['produced']] == [added]
    assert step['params']['service_seconds'] == 6000.0
    assert step['chosen']['service_seconds']['by'] == 'person'
    assert step['chosen']['repair']['by'] == 'default'
    preset = step['presets'][0]
    assert 'MIL-STD-810H Method 527.2 Annex E' in preset['name']
    assert 'Annex E, VSD Method I' in preset['reference'] and preset['reference'] in step['references']
    notes = ' '.join(step['quality'][0]['notes'])
    assert 'Run 1 was given the weight 2, and the event says 1' in notes
    assert replay(project, project['Record'], ran(project))['identical']
    # the verdict in words first, then levels, coherence and phase, a curve per pair
    assert views[0]['view'] == 'reading' and views[0]['title'] == added
    titles = [view['title'] for view in views[1:4]]
    assert [t.split(': ')[1] for t in titles] == ['levels', 'coherence', 'phase']


def ran(_project):
    from hertzforge.service.ops_environment import run_operation
    return run_operation


def test_a_replay_fails_when_a_source_changed(project):
    made_by(project, ANNEX, source='Run 1', more='Run 2', **SAME)
    project['Run 2'].ordinate[:] *= 2.0
    assert not replay(project, project['Record'], ran(project))['matches']


def test_held_to_the_cap_until_a_person_lifts_it_with_a_reason(project):
    over = {**SAME, 'margin_db': 6.0}
    added, _views = made_by(project, ANNEX, source='Run 1', more='Run 2', **over)
    held = found(last(project))
    assert {'cap_held'} <= set(kinds(last(project)))
    (capped,) = [each for each in held if each.kind == 'cap_held']
    assert set(capped.channel_name.split(', ')) <= set(THREE), 'one finding names every channel'
    highest = rm.derive_annex(records_of(project, 'Run 1', 'Run 2'), **over).highest
    levels = np.real(project[added].ordinate[[0, 4, 8]].T) / G ** 2
    assert (levels <= highest * 10 ** 0.3 * (1 + 1e-9)).all()
    # lifting it is not a choice a param makes
    lift = dict(source='Run 1', more='Run 2', lift_cap=True, **over)
    name = mimo.cap_acceptance(['Run 1', 'Run 2'])
    with pytest.raises(ProtocolError, match='acceptance') as error:
        made_by(project, ANNEX, **lift)
    assert name in str(error.value)
    # by the name the findings list has for it
    assert name.startswith(capped.title) and capped.title in capped.name
    with pytest.raises(ProtocolError, match='as a step of it'):
        run(project, ANNEX, **lift)
    lifted, _views = made_by_after(project, name, lift)
    assert (np.real(project[lifted].ordinate[[0, 4, 8]].T) / G ** 2
            > highest * 10 ** 0.3 * (1 + 1e-9)).any()
    step = last(project)
    said = [each for each in found(step) if each.kind == 'cap_lifted']
    assert said and 'shown by analysis' in said[0].effect and 'A. Person' in said[0].effect
    assert 'cap_held' not in kinds(step)
    assert replay(project, project['Record'], ran(project))['identical']


def made_by_after(p, name, given):
    accept(p, name)
    return made_by(p, ANNEX, **given)


@pytest.mark.parametrize('unit', [*mimo.UNITS.values(), 'g/m', 'rad/s**2'])
def test_a_level_is_drawn_in_the_square_of_its_unit_to_the_hertz(unit):
    label = {'g': 'g²/Hz', 'm': 'm²/Hz', 'N': 'N²/Hz', 'm/s': '(m/s)²/Hz', 'g/m': '(g/m)²/Hz',
             'rad/s**2': '(rad/s²)²/Hz'}[unit]
    ref = rm.from_levels(F, np.ones((F.size, 2)), THREE[:2], unit=unit, cross='none')
    (levels,) = mimo.matrix_views('Reference', ref)
    assert levels['y']['unit'] == label


@pytest.mark.parametrize('op', [ANNEX, TABLE])
def test_the_word_for_word_step_8_is_not_a_parameter(project, table, op):
    p, rule = (table, {**FIT, 'states': '6dof'}) if op == TABLE else (
        project, {**SAME, 'source': 'Run 1'})
    with pytest.raises(ProtocolError, match='1 setting it does not have') as refusal:
        made_by(p, op, **rule, level_raise='cross_terms_unchanged')
    assert refusal.value.detail['param'] == 'level_raise'
    made_by(p, op, **rule)
    assert 'level_raise' not in last(p)['params']


@pytest.mark.parametrize('op', [ANNEX, LEVELS])
def test_lines_at_the_noise_of_the_record_are_a_look_until_the_band_leaves_them_out(op):
    quiet = density(3, 1)
    quiet[:3] *= 1e-8                       # 20 to 30 Hz, 80 dB under the rest
    p = Project('Quiet')
    p.add('Run 1', psd_of(F, quiet, THREE))
    started(p, ('Run 1',))
    given = SAME if op == ANNEX else {'cross': 'none'}
    made_by(p, op, source='Run 1', **given)
    (seen,) = [each for each in found(last(p)) if each.kind == 'levels_at_noise']
    assert seen.severity == 'look' and seen.bands == ((20.0, 30.0),)
    assert '20 to 30 Hz' in seen.effect
    made_by(p, op, source='Run 1', low=35.0, **given)
    assert 'levels_at_noise' not in kinds(last(p))


@pytest.mark.parametrize('op', [ANNEX, TABLE])
def test_the_step_and_the_report_say_how_far_the_average_is_under_a_miner_sum(
        project, table, op, validate):
    p, source = (table, 'Table') if op == TABLE else (project, 'Run 1')
    rule = {**(FIT if op == TABLE else {**SAME, 'source': 'Run 1'}), 'exponent': 7.5}
    more = {'states': '6dof'} if op == TABLE else {}
    for name, factor in (('Louder', 4.0), ('Alike', 1.0)):
        held = copy.deepcopy(p[source])
        held.ordinate = held.ordinate * factor
        p.add(name, alike(held))
    _added, views = made_by(p, op, **rule, more='Alike', **more)
    held = last(p)['quality'][0]['average_under_miner_sum']
    assert all(abs(each['over_the_band_db']) < 1e-9 for each in held.values())
    assert 'average_low_in_damage' not in kinds(last(p))
    wire_views(views, validate)
    _added, views = made_by(p, op, **rule, more='Louder', **more)
    wire_views(views, validate)
    assert any(view['title'] == 'Average Against a Miner Sum' for view in views)
    held = last(p)['quality'][0]['average_under_miner_sum']
    assert len(held) == len(tc.MOTIONS if op == TABLE else THREE)
    # two records of equal time 6.02 dB apart
    assert all(each['over_the_band_db'] == pytest.approx(1.25, abs=0.01) for each in held.values())
    said = [each for each in found(last(p)) if each.kind == 'average_low_in_damage']
    assert len(said) == len(held) and {each.severity for each in said} == {'look'}
    assert said[0].measured == pytest.approx(1.25, abs=0.01)
    assert said[0].limit == rm.SHORTFALL_LOOK_DB
    # one record is its own average
    made_by(p, op, **rule, **more)
    assert 'average_under_miner_sum' not in last(p)['quality'][0]
    if op == ANNEX:
        assert 'average under miner sum' in reported(p).lower()


@pytest.mark.parametrize('op, rule', [
    (ANNEX, {**SAME, 'source': 'Run 1'}), (LIMIT, {'source': 'Run 1', 'statistic': 'envelope'}),
    (TABLE, None)])
def test_the_step_and_the_report_say_how_far_the_records_phases_agree(
        project, table, op, rule, validate):
    p = table if op == TABLE else project
    rule = rule or {**FIT, 'states': '6dof'}
    p.add('Again', alike(p[rule['source']]))
    made_by(p, op, **rule)
    assert 'phase_agreement' not in last(p)['quality'][0]
    _added, views = made_by(p, op, **rule, more='Again')
    wire_views(views, validate)
    held = last(p)['quality'][0]['phase_agreement']
    n = 6 if op == TABLE else 3
    assert len(held) == n * (n - 1) // 2
    read = [each for each in held.values() if each['lines_read']]
    assert read and all(each['least_resultant_length'] == 1.0 for each in read)
    assert any(view['title'] == 'Agreement of the Records\' Phases' for view in views)
    if op == ANNEX:
        made_by(p, op, **rule, more='Run 2')
        want = rm.derive_annex(records_of(p, 'Run 1', 'Run 2'), **SAME).phase_agreement[0]
        now = last(p)['quality'][0]['phase_agreement']['1X+ and 2Y+']
        assert now['least_resultant_length'] == round(want['least'], 3) < 1.0
        assert now['least_at_hz'] == want['at_hz'] and now['lines_read'] == want['lines']
        assert 'phase agreement' in reported(p).lower()


def louder(p, source, factor=4.0):
    """`source` again at `factor` times its density, the source of an event as long."""
    held = copy.deepcopy(p[source])
    held.ordinate = held.ordinate * factor
    p.add('Louder', held)
    run(p, 'project.add_environment_event', event='Climb', kind='random', duration_s=60.0,
        occurrences=10, location='Bay 1')
    run(p, 'project.add_environment_source', event='Climb', source='Louder',
        source_class='field')


@pytest.mark.parametrize('op', [ANNEX, TABLE])
def test_the_damage_weighted_sum_is_a_choice_the_step_and_the_report_name(
        project, table, op, validate):
    p, source = (table, 'Table') if op == TABLE else (project, 'Run 1')
    rule = {**(FIT if op == TABLE else {**SAME, 'source': 'Run 1'}), 'exponent': 7.5,
            'service_seconds': 600.0, 'test_seconds': 600.0, 'more': 'Louder'}
    more = {'states': '6dof'} if op == TABLE else {}
    louder(p, source)
    name, _views = made_by(p, op, **rule, **more, combine_by='annex')
    usual = p[name].ordinate
    assert last(p)['params']['combine_by'] == 'annex'
    between = last(p)['quality'][0]['damage_weighted_sum_over_annex']
    assert all(each['over_the_band_db'] == pytest.approx(2.21, abs=0.01)
               for each in between.values())
    added, views = made_by(p, op, **rule, **more, combine_by='damage_weighted')
    wire_views(views, validate)
    assert added == name, 'done again, it keeps the name'
    assert any(view['title'] == "Damage-Weighted Sum over the Annex's Method" for view in views)
    # half the time each: (1/2)^(2/7.5) (1 + 4) against (1 + 4) / 2
    assert np.allclose(p[added].ordinate, 0.5 ** (2 / 7.5) * 2 * usual, rtol=1e-9)
    step = last(p)
    assert step['quality'][0]['damage_weighted_sum_over_annex'] == between
    assert 'average_low_in_damage' not in kinds(step) and 'not the procedure' in step['note']
    assert step['params']['weights'] == '600.0, 600.0'
    assert step['presets'][0]['name'] == 'Damage-Weighted Sum of the Records'
    said = ' '.join(step['quality'][0]['notes'])
    assert 'Cruise 5 min, Climb 5 min' in said and 'Cruise, Climb last 20 min in all' in said
    assert step['params']['events'] == 'Cruise: 600.0; Climb: 600.0'
    over = step['quality'][0]['over_the_damage_equivalent_level']
    # 2.21 dB over the average, which is 1.24 dB under
    assert len(over) == len(between) and all(
        each['sum_over_the_band_db'] == pytest.approx(0.97, abs=0.01)
        and each['annex_over_the_band_db'] == pytest.approx(-1.24, abs=0.01)
        for each in over.values())
    assert any(view['title'].startswith('Over the Damage-Equivalent Level') for view in views)
    assert replay(p, p['Record'], ran(p))['identical']
    if op == ANNEX:
        report = reported(p)
        for words in ('not the procedure of MIL-STD-810H Method 527.2 Annex E',
                      'never gives less narrowband damage at any one linear response',
                      'number of events of similar level', 'over the damage equivalent level', 'Proner and Mucchi (2026)',
                      'not implemented here', 'damage weighted sum over annex'):
            assert words.lower() in report.lower(), words
    # made so at first, its name says it
    run(p, 'project.start_derivation', event='Cruise', name='Weighted')
    before = set(p)
    run(p, op, derivation='Weighted', **rule, **more, combine_by='damage_weighted')
    (weighted,) = set(p) - before
    assert 'Damage-Weighted' in weighted


def test_the_damage_weighted_sum_is_the_cores_by_the_exposures_the_event_states(project):
    louder(project, 'Run 2')
    project['Life'].remove_source('Cruise', 'Run 2')
    project['Life'].add_source('Cruise', 'Run 2', project['Run 2'], 'field', weight=3.0)
    project['Life'].edit_event('Climb', occurrences=5)
    rule = {'exponent': 6.0, 'service_seconds': 600.0, 'test_seconds': 300.0, 'margin_db': 1.0}
    added, _views = made_by(project, ANNEX, source='Run 1', more='Run 2\nLouder',
                            combine_by='damage_weighted', averages='200, 200, 200', **rule)
    records = [replace(each, event=event, event_weight=time) for each, event, time in zip(
        records_of(project, 'Run 1', 'Run 2', 'Louder', weights=(1.0, 3.0, 1.0)),
        ('Cruise', 'Cruise', 'Climb'), (600.0, 600.0, 300.0), strict=True)]
    want = rm.derive_damage_weighted(records, **rule)
    same(project[added], want)
    assert ('Cruise 6 min 40 s (the average of Run 1, Run 2), Climb 3 min 20 s'
            in ' '.join(last(project)['quality'][0]['notes']))
    assert replay(project, project['Record'], ran(project))['identical']


def test_a_source_of_another_event_keeps_the_class_that_event_gave_it(project):
    louder(project, 'Run 2')
    run(project, 'project.start_derivation', event='Climb', name='Climbing')
    loudest = copy.deepcopy(project['Louder'])
    loudest.ordinate = 1.1 * loudest.ordinate
    project.add('Loudest', loudest)
    project.append_step('Climbing', 'reduce', 'project.reduce_data', {}, {}, ['Louder'],
                        ['Loudest'])
    for other in ('Louder', 'Loudest'):
        run(project, ANNEX, derivation='Record', source='Run 1', more=other, exponent=6.0,
            combine_by='damage_weighted', averages='200, 200', service_seconds=600.0,
            test_seconds=300.0, margin_db=1.0)
        assert {each['name']: each.get('class') for each in last(project)['reads']} == {
            'Run 1': 'field', other: 'field'}


def test_records_of_one_event_give_the_annexs_average_and_both_say_it_reads_low(project):
    louder(project, 'Run 1')
    project.add('Again', copy.deepcopy(project['Louder']))
    project['Life'].add_source('Cruise', 'Again', project['Again'], 'field')
    given = {**SAME, 'exponent': 7.5, 'source': 'Run 1', 'more': 'Again'}
    usual, _views = made_by(project, ANNEX, **given)
    assert kinds(last(project)).count('average_low_in_damage') == 3
    from_step = mimo.suggest_combination(project, {'source': 'Run 1', 'derivation': 'Record'})
    summed, _views = made_by(project, ANNEX, **given, combine_by='damage_weighted')
    assert np.allclose(project[usual].ordinate, project[summed].ordinate, rtol=1e-12)
    assert last(project)['params']['events'] == 'Cruise: 600.0; Cruise: 600.0'
    low = [each for each in found(last(project)) if each.kind == 'average_low_in_damage']
    assert {each.channel_name for each in low} == {f'{dof} in Cruise' for dof in THREE}
    assert low[0].measured == pytest.approx(1.24, abs=0.01)
    said = mimo.suggest_combination(project, {**given, 'derivation': 'Record'})
    assert said['value'] == 'annex' and 'averages the records of one event too' in said['reason']
    assert from_step == said


def test_the_annex_weighs_by_the_event_times_typed(project):
    p = project
    loud = copy.deepcopy(p['Run 1'])
    loud.ordinate = loud.ordinate * 16.0
    p.add('Loud', loud)
    given = {'source': 'Run 1', 'more': 'Loud', 'exponent': 7.5, 'service_seconds': 100.0,
             'test_seconds': 100.0, 'margin_db': 0.0, 'combine_by': 'annex'}
    held = {}
    for events, share in (('', 0.5), ('Cruise: 99; Dash: 1', 0.01), ('Cruise: 1; Dash: 99', 0.99)):
        added, _views = made_by(p, ANNEX, **given, events=events)
        want = 1 - share + 16 * share
        assert np.allclose(p[added].ordinate, want * p['Run 1'].ordinate)
        low = 10 * np.log10((1 - share + 4 ** 7.5 * share) ** (2 / 7.5) / want)
        step = last(p)
        shown = step['quality'][0]['average_under_miner_sum']
        assert all(each['over_the_band_db'] == pytest.approx(low, abs=1e-3)
                   for each in shown.values())
        said = [each for each in found(step) if each.kind == 'average_low_in_damage']
        assert len(said) == (3 if low > rm.SHORTFALL_LOOK_DB else 0)
        if events:
            # one set of times: the two readings are one number
            over = step['quality'][0]['over_the_damage_equivalent_level']
            assert all(each['annex_over_the_band_db'] == pytest.approx(-low, abs=1e-3)
                       for each in over.values())
            assert 'weighted by the event times' in ' '.join(step['quality'][0]['notes'])
        held[events] = added
    assert replay(p, p['Record'], ran(p))['identical']
    # weights that say the same are taken; any that do not are refused
    both, _views = made_by(p, ANNEX, **given, events='Cruise: 99; Dash: 1', weights='0.99, 0.01')
    assert np.allclose(p[both].ordinate, p[held['Cruise: 99; Dash: 1']].ordinate)
    for by in ('annex', 'damage_weighted'):
        with pytest.raises(ProtocolError, match='contradict'):
            made_by(p, ANNEX, **{**given, 'combine_by': by}, events='Cruise: 99; Dash: 1',
                    weights='1, 1')
    with pytest.raises(ProtocolError, match='Dash has no time'):
        made_by(p, ANNEX, **given, events='Cruise: 99; Dash')


def test_the_environments_times_weigh_the_annex_unless_weights_are_typed_and_it_is_said(project):
    louder(project, 'Run 1')
    project['Life'].edit_event('Climb', occurrences=1)
    given = {**SAME, 'exponent': 7.5, 'source': 'Run 1', 'more': 'Louder', 'combine_by': 'annex'}
    added, _views = made_by(project, ANNEX, **given)
    step = last(project)
    assert step['params']['events'] == 'Cruise: 600.0; Climb: 60.0'
    assert step['chosen']['events']['by'] == 'default', 'nobody typed them'
    same(project[added], rm.derive_annex(records_of(project, 'Run 1', 'Louder',
                                                    weights=(600.0, 60.0)),
                                         **{**SAME, 'exponent': 7.5}))
    assert ('weighted by the event times the environment states: Run 1 10 min, Louder 60 s'
            in ' '.join(step['quality'][0]['notes']))
    # weights typed stand, and the note says what the times would have done
    made_by(project, ANNEX, **given, weights='1, 1')
    step = last(project)
    assert all(each['over_the_band_db'] == pytest.approx(1.24, abs=0.01)
               for each in step['quality'][0]['average_under_miner_sum'].values())
    assert ('Cruise lasts 10 min, Climb 60 s in the environment, and the average is not weighted by '
            'these times') in ' '.join(step['quality'][0]['notes'])
    assert replay(project, project['Record'], ran(project))['identical']


def test_an_event_of_several_matrices_needs_its_time(project):
    given = {**SAME, 'source': 'Run 1', 'more': 'Model', 'combine_by': 'damage_weighted'}
    p = project
    made_by(p, ANNEX, **given, events='Cruise, Dash: 1200')
    assert 'Cruise 20 s, Dash 40 s' in ' '.join(last(p)['quality'][0]['notes'])
    three = {**given, 'more': 'Run 2\nModel'}
    with pytest.raises(ProtocolError, match='Model: no exposure is known'):
        made_by(p, ANNEX, **three, weights='1, 1, 1')
    with pytest.raises(ProtocolError, match='two times'):
        made_by(p, ANNEX, **three, events='Cruise: 5; Cruise: 6; Dash: 7')
    with pytest.raises(ProtocolError, match='2 events for 3 matrices'):
        made_by(p, ANNEX, **three, events='Cruise, Dash')


def test_a_sum_far_over_the_events_damage_is_a_look(project):
    names = [f'Leg {k}' for k in range(3)]
    for k, name in enumerate(names):
        project.add(name, alike(project[names[k - 1] if k else 'Run 1']))
    given = {**SAME, 'exponent': 7.5, 'source': names[0], 'more': '\n'.join(names[1:]),
             'combine_by': 'damage_weighted', 'weights': '1, 1, 1'}
    made_by(project, ANNEX, **{**given, 'test_seconds': 600.0})
    said = [each for each in found(last(project)) if each.kind == 'sum_high_in_damage']
    assert {each.channel_name for each in said} == set(THREE)
    assert said[0].severity == 'look' and said[0].limit == rm.EXCESS_LOOK_DB == rm.CAP_DB
    assert said[0].measured == pytest.approx(10 * (1 - 2 / 7.5) * np.log10(3))
    assert "this project's own" in said[0].effect
    made_by(project, ANNEX, **{**given, 'more': names[1], 'weights': '1, 1'})
    assert 'sum_high_in_damage' not in kinds(last(project))


def test_a_record_with_no_exposure_is_refused_until_one_is_typed(project):
    given = {**SAME, 'source': 'Run 1', 'more': 'Model', 'combine_by': 'damage_weighted'}
    with pytest.raises(ProtocolError, match='Model: no exposure is known'):
        made_by(project, ANNEX, **given)
    made_by(project, ANNEX, **given, weights='100, 500')
    notes = ' '.join(last(project)['quality'][0]['notes'])
    assert 'Cruise 10 s, Model 50 s' in notes and 'Cruise lasts 10 min in all' in notes


SUM = {**SAME, 'source': 'Run 1', 'more': 'Run 2', 'combine_by': 'damage_weighted', 'margin_db': 6.0,
       'events': 'Cruise, Climb: 60'}


def level_over_highest(p, added):
    """The most any line of a sum of `SUM` stands above the highest measured, in dB."""
    highest = np.max([np.real(np.einsum('kii->ki', each.matrix))
                      for each in records_of(p, 'Run 1', 'Run 2')], axis=0)
    return 10 * np.log10((np.real(p[added].ordinate[[0, 4, 8]].T) / G ** 2 / highest).max())


def lines_of_the_sheet(p, added):
    from hertzforge.report import derivation as told

    return '\n'.join(each.get('text', '') for each in told.sheet_report(p, added).blocks)


def test_the_damage_weighted_sum_is_not_held_unless_a_hold_is_entered(project):
    """What the maintainer chose: too low a test can end in a failure in the field, so the sum
    stands as it is, and the sheet says how far over the highest measured level that is."""
    added, _views = made_by(project, ANNEX, **SUM)
    step = last(project)
    assert step['params']['hold_db'] is None and level_over_highest(project, added) > 5.0
    (said,) = [each for each in found(step) if each.kind == 'sum_not_held']
    assert not {'cap_held', 'cap_lifted', 'sum_held'} & set(kinds(step))
    assert said.severity == 'note' and said.effect == said.details['sheet']
    assert said.effect.count('dB above its highest measured level over the band') == 3
    assert 'a sum of 2 events' in said.effect and rm.OVER_TEST in said.effect
    with pytest.raises(ProtocolError, match='no more than 4'):
        made_by(project, ANNEX, **{**SUM, 'test_seconds': 0.01})
    assert replay(project, project['Record'], ran(project))['identical']
    assert said.effect in reported(project) and said.effect in lines_of_the_sheet(project, added)


@pytest.mark.parametrize('hold', [0.0, 1.5, 3.0])
def test_a_hold_is_the_figure_a_person_entered_and_the_sheet_says_so(project, hold):
    added, _views = made_by(project, ANNEX, **SUM, hold_db=hold)
    step = last(project)
    assert level_over_highest(project, added) == pytest.approx(hold, abs=1e-6)
    (held,) = [each for each in found(step) if each.kind == 'sum_held']
    assert held.severity == 'look' and 'sum_not_held' not in kinds(step)
    assert len(held.details['channels']) == held.effect.count('dB is delivered') == 3
    sheet = held.details['sheet']
    assert f'is held at {hold:g} dB above the highest measured level, entered by ' in sheet
    assert 'held at 3 dB, 5 to 17 percent' in sheet
    assert ('simulated at 3 dB only' in sheet) == (hold != 3.0)
    assert replay(project, project['Record'], ran(project))['identical']
    assert sheet in reported(project) and sheet in lines_of_the_sheet(project, added)


@pytest.mark.parametrize(('hold', 'said'), [(-1.0, 'the least it takes is 0 dB'), (np.inf, 'finite|number')])
def test_a_hold_that_is_no_figure_is_refused(project, hold, said):
    with pytest.raises(ProtocolError, match=said):
        made_by(project, ANNEX, **SUM, hold_db=hold)


def test_the_cap_of_the_annex_is_not_the_sums_to_lift(project):
    """Asked for with a sum it is said to be unused, and needs nobody's acceptance."""
    made_by(project, ANNEX, **SUM, lift_cap=True)
    assert 'sum_not_held' in kinds(last(project))


def as_recorded_before(p, lifted=False):
    """The last step made what one was when every sum was held at 3 dB, and had no figure. The
    reference it is written from, built again."""
    step = p['Record']._steps[-1]
    del step['params']['hold_db'], step['chosen']['hold_db']
    if lifted:
        step['params']['lift_cap'] = True
    assert 'hold_db' not in last(p)['params'] and last(p)['params']['lift_cap'] == lifted
    built, _read, _notes = mimo.BUILDERS[ANNEX](p, {**last(p)['params'], 'derivation': 'Record'})
    return built


def test_a_sum_recorded_before_the_hold_was_a_figure_replays_held_at_3_db(project, tmp_path):
    added, _views = made_by(project, ANNEX, **SUM, hold_db=rm.CAP_DB)
    built = as_recorded_before(project)
    assert ' was held to 3 dB above its highest measured level' in ' '.join(built.notes)
    assert replay(project, project['Record'], ran(project))['identical']
    # and is written, and opened in its form, as it was made
    run(project, WRITE, derivation='Record', specification=added, folder=str(tmp_path / 'out'))
    (row,) = [row for row in env._choices(project['Record'], projects.kind_of(project[added]))
              if 'hold_db' in row]
    assert 'DEFAULT' in row and '3.0' in row
    # a source that changed is taken again at the same hold, which nobody is said to have entered
    project['Run 2'].ordinate[:] *= 1.5
    run(project, 'project.bring_up_to_date', derivation='Record', keep=True)
    step = last(project)
    assert step['params']['hold_db'] == rm.CAP_DB and step['chosen']['hold_db']['by'] == 'default'
    (said,) = [each for each in found(step) if each.kind == 'sum_held']
    assert 'held at 3 dB' in said.effect and 'entered by nobody' in said.effect
    assert level_over_highest(project, step['produced'][0]['name']) == pytest.approx(3.0, abs=1e-6)


def test_a_sum_let_past_the_cap_before_replays_past_it_as_accepted(project):
    added, _views = made_by(project, ANNEX, **SUM)
    project['Record'].accept(mimo.cap_acceptance(['Run 1', 'Run 2']), 'A. Person',
                             'The margin of the article was shown by analysis.')
    built = as_recorded_before(project, lifted=True)
    assert 'shown by analysis' in built.settings['accept_above_cap']
    assert 'accepted' in ' '.join(built.notes) and level_over_highest(project, added) > 5.0
    assert replay(project, project['Record'], ran(project))['identical']


def test_a_limit_is_not_made_of_a_damage_weighted_sum(table):
    with pytest.raises(ProtocolError, match='choose one'):
        made_by(table, TABLE, source='Table', geometry='Fixture', reference_point=POINT,
                states='6dof', method='limit_rebuild', combine_by='damage_weighted')


def test_suggest_says_the_average_of_four_events_of_one_level_can_still_be_low(project):
    names = ['Run 1']
    for k in range(3):
        event = f'Climb {k}'
        project.add(f'Alike {k}', copy.deepcopy(project['Run 1']))
        run(project, 'project.add_environment_event', event=event, kind='random', duration_s=60.0,
            occurrences=10)
        run(project, 'project.add_environment_source', event=event, source=f'Alike {k}',
            source_class='field')
        names.append(f'Alike {k}')

    def said(several):
        return mimo.suggest_combination(project, {
            'source': several[0], 'more': '\n'.join(several[1:]), 'exponent': 7.5,
            'derivation': 'Record'})

    four, three = said(names), said(names[:3])
    assert four['value'] == three['value'] == 'annex'
    assert rm.AVERAGE_ALIKE in four['reason'] and 'coherence' not in three['reason']


def test_the_sum_is_suggested_where_the_average_is_found_low_in_damage(project):
    from hertzforge.service import specify_status
    from hertzforge.service.server import Connection, Service

    louder(project, 'Run 1')
    form = {'source': 'Run 1', 'more': 'Louder', 'exponent': 7.5, 'derivation': 'Record'}
    before, steps = list(project), len(project['Record'].steps)
    said = mimo.suggest_combination(project, form)
    assert said['value'] == 'damage_weighted'
    for words in ('1.24 dB low', '2.21 dB over', 'not the procedure', 'not held'):
        assert words in said['reason'], words
    assert 'the caps' not in said['reason']
    alike = mimo.suggest_combination(project, {**form, 'more': ''})
    assert alike['value'] == 'annex' and 'not low in damage' in alike['reason']
    assert 'at each control taken alone' in alike['reason'] and 'coherence' not in alike['reason']
    assert list(project) == before and len(project['Record'].steps) == steps
    # with no exponent yet, nothing is known until a step has found it
    bare = {'source': 'Run 1', 'derivation': 'Record'}
    missing = mimo.suggest_combination(project, bare)
    assert missing['value'] == '' and missing['suggested'] is None
    assert 'exponent first' in missing['reason']
    with pytest.raises(ProtocolError, match='exponent first'):
        specify_status._suggest(project, 'project.suggest_combination', bare)
    made_by(project, ANNEX, **{**SAME, 'exponent': 7.5}, source='Run 1', more='Louder',
            combine_by='annex')
    from_step = mimo.suggest_combination(project, bare)
    assert from_step['value'] == 'damage_weighted' and '1.24 dB low' in from_step['reason']
    assert specify_status._suggest(project, 'project.suggest_combination', bare) == from_step
    for op in (ANNEX, TABLE):
        (param,) = [q for each in mimo.OPERATIONS if each.id == op for q in each.params
                    if q.name == 'combine_by']
        assert param.suggest == 'project.suggest_combination' and param.default == ''
    assert agent_levels.METHODS[param.suggest] == agent_levels.OBSERVE
    connection = Connection(Service(workers=1), None)
    connection.project = projects.OpenProject(project)
    try:
        assert asyncio.run(connection.project_request(param.suggest, form)) == said
    finally:
        connection.service.close()


def test_the_average_is_still_suggested_where_the_cap_alone_makes_the_two_alike(project):
    """Compressed so far that the cap holds the average and would hold the sum: the pick is what it
    was when both were held, and the reason says how much higher the sum is now that it is not."""
    louder(project, 'Run 1')
    form = {'source': 'Run 1', 'more': 'Louder', 'exponent': 7.5, 'derivation': 'Record',
            'service_seconds': 2400.0, 'test_seconds': 20.0}
    said = mimo.suggest_combination(project, form)
    assert said['value'] == 'annex', said
    assert 'dB cap the damage-weighted sum would be no higher there' in said['reason']
    assert 'Not held, as it is made unless you enter a hold, it is ' in said['reason']
    # and from a step, with nothing given
    made_by(project, ANNEX, **{**SAME, 'exponent': 7.5, 'service_seconds': 2400.0, 'test_seconds': 20.0},
            source='Run 1', more='Louder', combine_by='annex')
    again = mimo.suggest_combination(project, {'source': 'Run 1', 'derivation': 'Record'})
    assert again['value'] == 'annex' and 'Not held, as it is made' in again['reason']


def test_a_cap_accepted_without_a_reason_stays(project):
    with pytest.raises(ProtocolError, match='needs a person\'s acceptance'):
        made_by(project, ANNEX, source='Run 1', lift_cap=True, **{**SAME, 'margin_db': 6.0})
    accept(project, mimo.cap_acceptance(['Run 1']), text='')
    with pytest.raises(ProtocolError, match='with no reason'):
        made_by(project, ANNEX, source='Run 1', lift_cap=True, **{**SAME, 'margin_db': 6.0})


def test_compression_past_a_factor_of_4_is_refused(project):
    with pytest.raises(ProtocolError, match='no more than 4 is taken; test for at least 46.88 s'):
        made_by(project, ANNEX, source='Run 1',
                **{**SAME, 'service_seconds': 6000.0, 'test_seconds': 30.0})
    made_by(project, ANNEX, source='Run 1',
            **{**SAME, 'service_seconds': 6000.0, 'test_seconds': 46.9})
    with pytest.raises(ProtocolError, match='needs a time on test above zero'):
        made_by(project, ANNEX, source='Run 1', **{**SAME, 'test_seconds': 0.0})


def test_a_pair_set_to_zero_and_a_repair_are_findings(project):
    weak = density(3, 5, looks=400)
    weak[:, 0, 1:] = weak[:, 1:, 0] = 0.0
    weak[:, 0, 1] = weak[:, 1, 0] = 0.001
    project.add('Weak', psd_of(F, weak, THREE))
    made_by(project, ANNEX, source='Weak', **SAME)

    def zeroed():
        (one,) = [each for each in found(last(project)) if each.kind == 'pair_zeroed']
        return [each['pair'] for each in one.details['pairs']]

    assert '1X+ and 2Y+' in zeroed()
    made_by(project, ANNEX, source='Run 1', cross_bands='20-100', **SAME)
    assert len(zeroed()) == 3
    # three channels close to coherent, one pair's coherence dropped: not a matrix that can be
    near = np.broadcast_to(np.array([[1, .95, .95], [.95, 1, .3], [.95, .3, 1]], complex),
                           (F.size, 3, 3)).copy()
    project.add('Near', psd_of(F, near, THREE))
    made_by(project, ANNEX, source='Near', **SAME)
    repaired = [each for each in found(last(project)) if each.kind == 'cross_terms_repaired']
    assert repaired and repaired[0].details['worst_eigenvalue'] < 0


def test_the_limit_rebuild_is_labeled_as_this_projects_own(project, validate):
    project.add('Run 3', psd_of(F, density(3, 7), THREE))
    added, views = made_by(project, LIMIT, source='Run 1', more='Run 2\nRun 3')
    wire_views(views, validate)
    want = rm.derive_limit_rebuild(records_of(project, 'Run 1', 'Run 2', 'Run 3'),
                                   coverage=0.95, confidence=0.5)
    same(project[added], want)
    op = next(op for op in mimo.OPERATIONS if op.id == LIMIT)
    step = last(project)
    own = 'project\'s own proposal'
    assert own in op.title.lower() and own in op.summary
    assert 'proposed by this project' in step['note'] and own in step['presets'][0]['name']
    assert 'Proposed' in added and own in views[1]['title']
    assert replay(project, project['Record'], ran(project))['identical']


def by_unit(units):
    """A project of a run for each unit given, each a source that names its unit, or none."""
    p = Project('Units')
    started(p, ())
    for k, unit in enumerate(units):
        p.add(f'Run {k + 1}', psd_of(F, density(3, k + 1), THREE))
        run(p, 'project.add_environment_source', event='Cruise', source=f'Run {k + 1}',
            source_class='field', unit=unit)
    return p, {'source': 'Run 1', 'more': '\n'.join(f'Run {k + 2}' for k in range(len(units) - 1))}


@pytest.mark.parametrize(('op', 'rule'), [(LIMIT, {}), (ANNEX, SAME)])
def test_records_of_fewer_units_than_records_need_a_look(op, rule):
    p, named = by_unit(['V1', 'V2', 'V1'])
    made_by(p, op, **named, **rule)
    (few,) = [each for each in found(last(p)) if each.kind == 'fewer_units']
    assert (few.measured, few.limit, few.severity) == (2.0, 3.0, 'look')
    assert few.details['units'] == {'Run 1': ['V1'], 'Run 2': ['V2'], 'Run 3': ['V1']}
    assert 'they came from 2 units: V1, V2' in ' '.join(last(p)['quality'][0]['notes'])
    assert replay(p, p['Record'], ran(p))['identical']
    text = reported(p)
    assert 'Fewer units than records' in text and 'measured on the unit `V2`' in text


@pytest.mark.parametrize(('units', 'said'), [
    (['V1', 'V2', 'V3'], 'they came from 3 units: V1, V2, V3'),
    (['V1', '', 'V1'], 'which unit each came from is not known')])
def test_units_are_not_found_wanting_where_they_differ_or_one_is_not_named(units, said):
    p, named = by_unit(units)
    made_by(p, LIMIT, **named)
    assert 'fewer_units' not in kinds(last(p))
    assert said in ' '.join(last(p)['quality'][0]['notes'])


def test_the_unit_follows_a_record_through_the_steps_that_made_it():
    from hertzforge.core.derivation import carried_sources, units_of

    p, _named = by_unit(['V1', 'V2', ''])
    for made, of in (('One', ['Run 1']), ('Both', ['Run 1', 'Run 2']), ('Some', ['Run 1', 'Run 3'])):
        p.add(made, psd_of(F, density(3, 9), THREE))
        p.append_step('Record', 'combine', 'any', {}, {}, of, [made])
    carried = carried_sources(p, p['Record'], p['Life'].event('Cruise'))
    assert [units_of(carried[made]) for made in ('One', 'Both', 'Some')] == [
        {'V1'}, {'V1', 'V2'}, set()]


def test_a_limits_coverage_and_its_count_are_said_for_what_they_are(project, table):
    project.add('Run 3', psd_of(F, density(3, 7), THREE))
    run(project, 'project.add_environment_source', event='Cruise', source='Run 3',
        source_class='field')
    _added, views = made_by(project, LIMIT, source='Run 1', more='Run 2\nRun 3')
    each = 'at each control and each linear combination of them, one at a time'
    count = 'The count is of records (3), and which unit each came from is not known'
    notes = ' '.join(last(project)['quality'][0]['notes'])
    assert each in notes and count in notes
    assert each in str(views) and each in next(
        op for op in mimo.OPERATIONS if op.id == LIMIT).summary
    text = reported(project)
    assert each in text and count in text and 'not a statement about whole flights' in text
    # in table coordinates too, and by a method that states no coverage only the count
    table.add('Again', alike(table['Table']))
    given = {'source': 'Table', 'more': 'Again', 'geometry': 'Fixture',
             'reference_point': POINT, 'states': '6dof'}
    made_by(table, TABLE, **given, method='limit_rebuild')
    assert each in ' '.join(last(table)['quality'][0]['notes'])
    made_by(table, TABLE, **{**FIT, **given})
    notes = ' '.join(last(table)['quality'][0]['notes'])
    assert each not in notes and 'The count is of records (2)' in notes
    # one record is no count of anything
    made_by(table, TABLE, **{**FIT, **given, 'more': ''})
    assert 'The count is of' not in ' '.join(last(table)['quality'][0].get('notes', ()))


def test_the_simulated_mark_carries(project):
    added, views = made_by(project, ANNEX, source='Run 1', more='Model', **SAME)
    assert project[added].source == SIM
    assert any('SIMULATED' in str(row) for view in views for row in view.get('rows', ()))
    plain, _views = made_by(project, ANNEX, source='Run 1', **SAME)
    assert project[plain].source == HARDWARE


def test_what_is_not_a_matrix_of_several_channels_is_refused(project):
    project.add('One', psd_of(F, density(3, 1)[:, :1, :1], ['1X+']))
    project.add('Unknown', psd_of(F, density(3, 1), THREE, dof=None))
    for given, words in (({'source': 'One'}, 'holds one channel'),
                         ({'source': 'Run 1', 'more': 'Run 1'}, 'named twice'),
                         ({'source': 'Run 1', 'more': 'Gone'}, 'no object'),
                         ({'source': 'Unknown'}, 'how many averages'),
                         ({'source': 'Run 1', 'weights': '1, 2'}, '2 weights for 1')):
        with pytest.raises(ProtocolError, match=words):
            run(project, ANNEX, **SAME, **given)
    run(project, ANNEX, source='Unknown', averages='50', **SAME)


# ---- levels alone ---------------------------------------------------------------------------

def frfs_of(f, h, rows, drives, label=HARDWARE):
    n = len(drives)
    out = Frf(f, np.array([h[:, i, j] for i in range(len(rows)) for j in range(n)]) * G,
              response_dof=[a for a in rows for _b in drives],
              reference_dof=[b for _a in rows for b in drives],
              ordinate_dim='acceleration/force')
    out.source = label
    return out


def some_frfs(rows, drives, seed=4):
    rng = np.random.default_rng(seed)
    return rng.normal(size=(F.size, rows, drives)) + 1j * rng.normal(size=(F.size, rows, drives))


def test_levels_alone_take_no_cross_terms_or_independent_drives(project, validate):
    h = some_frfs(3, 3)
    drive = np.array([1.0, 2.0, 0.5])
    levels = np.einsum('kij,j->ki', np.abs(h) ** 2, drive)
    full = np.einsum('ki,ij->kij', levels, np.eye(3)).astype(complex)
    project.add('Levels', psd_of(F, full, THREE))
    project.add('Lab FRFs', frfs_of(F, h, THREE, ['101Z+', '102Z+', '103Z+'], SIM))
    alone, views = made_by(project, LEVELS, source='Levels', cross='none')
    wire_views(views, validate)
    same(project[alone], rm.from_levels(F, levels, THREE, unit='g', cross='none'))
    assert len(views[1]['traces'] if 'traces' in views[1] else views[1]['series']) == 3
    added, _views = made_by(project, LEVELS, source='Levels', cross='independent_drives',
                            frfs='Lab FRFs')
    want = np.einsum('kia,a,kja->kij', np.conj(h), drive, h)
    held = project[added].ordinate.T.reshape(F.size, 3, 3) / G ** 2
    assert np.allclose(held, want, rtol=1e-8)
    step = last(project)
    assert 'independent drives' in step['note'].lower() and '4.5.5.1' in step['references'][0]
    assert project[added].source == SIM
    assert replay(project, project['Record'], ran(project))['identical']


def test_levels_independent_drives_cannot_give_are_reported(project):
    h = np.ones((F.size, 3, 1), complex)
    levels = np.broadcast_to(np.eye(3) * [1.0, 10.0, 100.0], (F.size, 3, 3)).astype(complex)
    project.add('Levels', psd_of(F, levels, THREE))
    project.add('Lab FRFs', frfs_of(F, h, THREE, ['101Z+']))
    given = {'source': 'Levels', 'cross': 'independent_drives', 'frfs': 'Lab FRFs'}

    def crossed(name):
        spec = project[name]
        return sum(a != b and bool(np.all(np.abs(row) > 0)) for a, b, row in zip(
            spec.response_dof, spec.reference_dof, spec.ordinate, strict=True))

    kept, _views = made_by(project, LEVELS, **given)
    step = last(project)
    # the step holds what was in force, so a later default does not change its replay
    assert step['params']['unmet'] == 'approximate'
    assert step['chosen']['unmet']['by'] == 'default'
    (finding,) = [e for e in found(step) if e.kind == 'levels_out_of_reach']
    assert finding.person_only and finding.default_action == 'accept_approximate'
    assert "the nearest independent drives' cross terms were kept there" in finding.effect
    assert any('in rms over those lines' in note for note in step['quality'][0]['notes'])
    assert crossed(kept) == 6
    # by name, the cross terms are none there
    none, _views = made_by(project, LEVELS, unmet='none', **given)
    assert last(project)['params']['unmet'] == 'none'
    assert crossed(none) == 0
    (finding,) = [e for e in found(last(project)) if e.kind == 'levels_out_of_reach']
    assert finding.person_only and finding.default_action == 'none_there'
    # one a person accepted is settled, as before
    accept(project, mimo.approximate_acceptance('Levels'))
    made_by(project, LEVELS, unmet='approximate', **given)
    (finding,) = [e for e in found(last(project)) if e.kind == 'levels_out_of_reach']
    assert not finding.person_only and finding.default_action == 'accept_approximate'
    assert replay(project, project['Record'], ran(project))['identical']


@pytest.mark.parametrize('second, severity', [(1.02, 'note'), (2.2, 'note'), (2.24, 'blocks')])
def test_the_nearest_drives_cross_terms_block_an_issue_only_past_3_db(project, second, severity):
    levels_and_frfs(project, np.ones((F.size, 3, 1), complex),
                    np.tile([1.0, 1.0, second], (F.size, 1)), ['101Z+'])
    given = {'source': 'Levels', 'cross': 'independent_drives', 'frfs': 'Lab FRFs'}

    def finding():
        return next(e for e in found(last(project)) if e.kind == 'levels_out_of_reach')

    made_by(project, LEVELS, **given)
    kept = finding()
    assert kept.severity == severity and kept.person_only == (severity == 'blocks')
    assert ('A person has to accept them' in kept.effect) == (severity == 'blocks')
    assert any('in rms over those lines' in note for note in last(project)['quality'][0]['notes'])
    made_by(project, LEVELS, unmet='none', **given)
    assert finding().severity == 'blocks' and finding().person_only
    accept(project, mimo.approximate_acceptance('Levels'))
    made_by(project, LEVELS, **given)
    assert finding().severity == ('look' if severity == 'blocks' else 'note')
    assert replay(project, project['Record'], ran(project))['identical']


@pytest.mark.parametrize('held', [True, False])
def test_a_step_of_the_old_default_replays_and_is_written_as_it_was(project, tmp_path, held):
    levels_and_frfs(project, np.ones((F.size, 3, 1), complex),
                    np.tile([1.0, 10.0, 100.0], (F.size, 1)), ['101Z+'])
    added, _views = made_by(project, LEVELS, source='Levels', cross='independent_drives',
                            frfs='Lab FRFs', unmet='none')
    step = project['Record']._steps[-1] if hasattr(project['Record'], '_steps') else last(project)
    if not held:
        del step['params']['unmet']
        assert 'unmet' not in last(project)['params']
    assert replay(project, project['Record'], ran(project))['identical']
    run(project, WRITE, derivation='Record', specification=added, folder=str(tmp_path / 'out'))


def levels_and_frfs(p, h, levels, drives, name=''):
    p.add(f'Levels{name}', psd_of(F, np.einsum('ki,ij->kij', levels, np.eye(3)).astype(complex),
                                  THREE))
    p.add(f'Lab FRFs{name}', frfs_of(F, h, THREE, drives))


def test_the_least_drive_fills_the_cross_terms_and_the_step_names_it(project, validate):
    h = some_frfs(3, 3)
    levels = np.einsum('kij,j->ki', np.abs(h) ** 2, [1.0, 2.0, 0.5])
    levels_and_frfs(project, h, levels, ['101Z+', '102Z+', '103Z+'])
    given = {'source': 'Levels', 'cross': 'minimum_drive', 'frfs': 'Lab FRFs'}
    added, views = made_by(project, LEVELS, **given)
    wire_views(views, validate)
    assert added == 'Levels Reference (Minimum Drive)'
    want = rm.from_levels(F, levels, THREE, unit='g', cross='minimum_drive', frf=h)
    assert np.allclose(project[added].ordinate, want.to_specification().ordinate, rtol=1e-6)
    step = last(project)
    assert [each['name'] for each in step['reads']] == ['Levels', 'Lab FRFs']
    assert 'minimum drive' in step['note'] and step['params']['cross'] == 'minimum_drive'
    assert step['presets'][0]['name'] == 'This project\'s own'
    assert any('this frequency response alone' in note for note in step['quality'][0]['notes'])
    assert 'levels_out_of_reach' not in kinds(step)
    assert replay(project, project['Record'], ran(project))['identical']
    with pytest.raises(ProtocolError, match='need the FRFs'):
        made_by(project, LEVELS, source='Levels', cross='minimum_drive')
    # the report prints what the step's quality says of the cross terms
    assert step['quality'][0]['cross_terms'] == want.cross_terms


def test_levels_no_drives_can_give_need_their_own_acceptance(project):
    levels_and_frfs(project, np.ones((F.size, 3, 1), complex),
                    np.tile([1.0, 10.0, 100.0], (F.size, 1)), ['101Z+'])
    given = {'source': 'Levels', 'cross': 'minimum_drive', 'frfs': 'Lab FRFs'}
    made_by(project, LEVELS, **given)
    (finding,) = [e for e in found(last(project)) if e.kind == 'levels_out_of_reach']
    assert finding.person_only and finding.default_action == 'none_there'
    assert finding.title == 'Levels no drives can give, by the minimum drive'
    assert 'ndependent' not in finding.describe()
    # one accepted for independent drives is not one for these
    with pytest.raises(ProtocolError, match='nothing in this derivation raised the finding'):
        accept(project, mimo.approximate_acceptance('Levels'))
    with pytest.raises(ProtocolError, match='acceptance'):
        made_by(project, LEVELS, unmet='approximate', **given)
    accept(project, mimo.approximate_acceptance('Levels', 'minimum_drive'))
    made_by(project, LEVELS, unmet='approximate', **given)
    (finding,) = [e for e in found(last(project)) if e.kind == 'levels_out_of_reach']
    assert not finding.person_only and finding.default_action == 'accept_by_name'
    assert replay(project, project['Record'], ran(project))['identical']


def buzzed(p):
    """Levels, the setup's FRFs, and a low-level run of it on more lines and one more gauge."""
    h = some_frfs(4, 2)
    levels = np.tile([1.0, 4.0, 9.0], (F.size, 1))
    levels_and_frfs(p, h[:, :3], levels, ['101Z+', '102Z+'])
    f = np.concatenate([[F[0] / 2], F])
    run_of = np.einsum('kia,kja->kij', np.conj(h), h)
    p.add('Low Level', psd_of(f, 1e-4 * np.concatenate([run_of[:1], run_of]),
                              ['4X+', *THREE][1:] + ['4X+']))
    return h[:, :3], levels


def test_the_buzz_test_fills_the_cross_terms_from_either_input(project, validate):
    h, levels = buzzed(project)
    given = {'source': 'Levels', 'cross': 'buzz_test'}
    want = rm.from_levels(F, levels, THREE, unit='g', cross='buzz_test', frf=h)
    for more, how in (({'low_level': 'Low Level'}, 'measured matrix'),
                      ({'frfs': 'Lab FRFs'}, 'frequency response')):
        added, views = made_by(project, LEVELS, **given, **more)
        wire_views(views, validate)
        assert added.startswith('Levels Reference (Buzz Test)')
        assert np.allclose(project[added].ordinate, want.to_specification().ordinate, rtol=1e-9)
        step = last(project)
        assert [each['name'] for each in step['reads']] == ['Levels', *more.values()]
        assert 'buzz test' in step['note']
        run_of = step['quality'][0]['low_level_run']
        assert run_of['low_level_input'] == how
        assert run_of['drive_levels'] == ([1.0, 1.0] if 'frfs' in more else None)
        said = ' '.join(step['quality'][0]['notes'])
        assert 'mounting like the field' in said and 'shrinks as the mounting departs' in said
    assert replay(project, project['Record'], ran(project))['identical']
    run(project, 'project.add_environment_source', event='Cruise', source='Levels',
        source_class='field')
    text = reported(project)
    assert 'low level run' in text and 'shrinks as the mounting departs' in text


def of_the_report(p):
    """The content of the report and the one page of the derivation, issued for them."""
    from hertzforge.report import derivation as told

    accept_no_check(p)
    run(p, 'project.issue_derivation', with_open=True, derivation='Record', by='A. Person')
    return (told.content(p['Record'], p['Life'], p), told.sheet(p['Record'], p['Life'], p),
            str(told.derivation_blocks({name: p[name] for name in p})))


ROLE = 'laboratory low-level run, used for cross terms only'


@pytest.mark.parametrize('reduced_here', [False, True])
def test_a_low_level_run_is_an_input_in_its_own_role(project, reduced_here):
    """Recorded and reported with its hash, not a source of the event, and not asked to be one,
    whether it came reduced or a step here made it."""
    buzzed(project)
    run(project, 'project.add_environment_source', event='Cruise', source='Levels',
        source_class='field')
    if reduced_here:
        t = np.arange(4096) / 1024.0
        project.add('Low Level History', TimeHistory(
            t, np.random.default_rng(1).normal(size=(1, t.size)), response_dof=['1X+'],
            ordinate_dim=['acceleration'], ordinate_unit=['g']))
        project.append_step('Record', 'reduce', 'any', {}, {}, ['Low Level History'],
                            ['Low Level'])
    made_by(project, LEVELS, source='Levels', cross='buzz_test', low_level='Low Level')
    levels, low = last(project)['reads']
    assert 'role' not in levels and low['role'] == ROLE
    assert (low['class'], low['inherited'], low['predicted']) == ('lab', False, False)
    assert 'Low Level' not in str(run(project, 'project.open_findings', derivation='Record'))
    held, page, text = of_the_report(project)
    (shown,) = [each for each in held['inputs'] if each['name'] == (
        'Low Level History' if reduced_here else 'Low Level')]
    assert shown['role'] == ROLE and shown['weight'] is None
    assert f'| `{shown["name"]}` | {ROLE}' in text
    facts = dict(page['facts'])
    assert facts['Sources'] == f'1 field record; beside it, 1 {ROLE}'
    assert not any('not listed as a source' in each for each in held['limits'])
    if not reduced_here:  # the step that made it here is not an operation to run again
        assert replay(project, project['Record'], ran(project))['identical']


def test_the_levels_are_still_asked_to_be_listed_where_the_run_is_read_as_them_too(project):
    buzzed(project)
    project.add('Both', psd_of(F, density(3, 1), THREE))
    made_by(project, LEVELS, source='Both', cross='buzz_test', low_level='Both')
    said = str(run(project, 'project.open_findings', derivation='Record'))
    assert 'Not a source of the event' in said and 'Both' in said


@pytest.mark.parametrize(('origin', 'label', 'said'), [
    ('', None, 'not ruled out, origin not stated for `Low Level`'),
    ('measured', HARDWARE, 'Simulated data: none'),
    ('simulated', SIM, 'Simulated data: **in it**')])
def test_the_origin_of_a_low_level_run_is_stated_where_it_is_read(project, origin, label, said):
    """As a source's is where it is listed: for a run that does not say itself, and by whom."""
    buzzed(project)
    project['Levels'].source, project['Low Level'].source = HARDWARE, None
    run(project, 'project.add_environment_source', event='Cruise', source='Levels',
        source_class='field')
    added, _views = made_by(project, LEVELS, source='Levels', cross='buzz_test',
                            low_level='Low Level', low_level_origin=origin)
    assert last(project)['reads'][1].get('label') == label == project[added].source
    assert last(project)['chosen']['low_level_origin']['by'] == 'person'
    assert rests_on_simulated(project, added) == (origin == 'simulated')
    assert replay(project, project['Record'], ran(project))['identical']
    _held, page, _text = of_the_report(project)
    assert said in dict(page['facts'])['Data in it']
    # what the run says itself is not said otherwise, and an origin of nothing read is refused
    project['Low Level'].source = HARDWARE
    given = {'source': 'Levels', 'low_level': 'Low Level', 'low_level_origin': 'simulated'}
    with pytest.raises(ProtocolError, match='says itself that it is not simulated'):
        run(project, LEVELS, cross='buzz_test', **given)
    for unread in ({**given, 'cross': 'none'}, {**given, 'cross': 'buzz_test', 'low_level': ''}):
        with pytest.raises(ProtocolError, match='no low-level run is read'):
            run(project, LEVELS, **unread)


@pytest.mark.parametrize(('mark', 'said'), [
    ('simulated', 'Simulated data: **in it**'), ('predicted', 'Model predictions: **in it**')])
def test_a_low_level_run_that_was_not_measured_marks_the_result(project, mark, said):
    buzzed(project)
    low = project['Low Level']
    if mark == 'simulated':
        low.source = SIM
    else:
        low.comment = [f'model prediction: mapped {k}' for k in range(low.num_records)]
    run(project, 'project.add_environment_source', event='Cruise', source='Levels',
        source_class='field')
    added, views = made_by(project, LEVELS, source='Levels', cross='buzz_test',
                           low_level='Low Level')
    if mark == 'simulated':
        assert project[added].source == SIM and 'SIMULATED' in str(views)
    else:
        assert marks_of(project[added])['predicted'] and 'not a measurement' in str(views)
    _held, page, _text = of_the_report(project)
    facts = dict(page['facts'])
    assert said in facts['Data in it']
    assert facts['Sources'].startswith('1 field record; beside it, 1 ')


def test_a_low_level_run_says_nothing_of_the_levels_an_event_states(project):
    """One listed as a source all the same gives the result no weight, adder or unit."""
    from hertzforge.core.derivation import carried_sources

    buzzed(project)
    for name, unit, adder in (('Levels', 'V1', 0.0), ('Low Level', 'V2', 3.0)):
        run(project, 'project.add_environment_source', event='Cruise', source=name,
            source_class='field', unit=unit, uncertainty_db=adder)
    added, _views = made_by(project, LEVELS, source='Levels', cross='buzz_test',
                            low_level='Low Level')
    said = carried_sources(project, project['Record'], project['Life'].event('Cruise'))[added]
    assert (said['unit'], said['uncertainty_db'], said['class']) == ('V1', 0.0, 'field')


def test_the_buzz_tests_drive_levels_and_refusals(project):
    h, levels = buzzed(project)
    given = {'source': 'Levels', 'cross': 'buzz_test'}
    added, _views = made_by(project, LEVELS, **given, frfs='Lab FRFs', drive_levels='1, 5')
    want = rm.from_levels(F, levels, THREE, unit='g', cross='buzz_test', frf=h,
                          drive_levels=[1.0, 5.0])
    assert np.allclose(project[added].ordinate, want.to_specification().ordinate, rtol=1e-9)
    run_of = np.asarray(project['Low Level'].ordinate).T.reshape(-1, 4, 4) / G ** 2
    project.add('Short', psd_of(F[5:], run_of[6:], [*THREE, '4X+']))
    project.add('Two', psd_of(F, run_of[1:, :2, :2], THREE[:2]))
    for more, words in (({}, 'needs'), ({'frfs': 'Lab FRFs', 'low_level': 'Low Level'}, 'one of'),
                        ({'low_level': 'Short'}, 'has no line at'),
                        ({'low_level': 'Two'}, f'no response at {THREE[2]}'.replace('+', r'\+')),
                        ({'low_level': 'Low Level', 'drive_levels': '1, 5'}, 'measured')):
        with pytest.raises(ProtocolError, match=words):
            made_by(project, LEVELS, **given, **more)


def test_the_buzz_test_is_suggested_and_never_over_a_stated_choice(project):
    buzzed(project)
    form = {'source': 'Levels', 'low_level': 'Low Level'}
    said = mimo.suggest_cross_terms(project, form)
    assert said['value'] == 'buzz_test'
    for words in ('low-level run', 'mounting like the field', 'shrinks as the mounting departs'):
        assert words in said['reason'], words
    for stated in ('none', 'independent_drives', 'minimum_drive'):
        kept = mimo.suggest_cross_terms(project, {**form, 'cross': stated})
        assert kept['value'] == stated and 'buzz test' in kept['reason']
    # with FRFs alone it is the fallback, and the reason offers the buzz test beside it
    with_frfs = mimo.suggest_cross_terms(project, {'source': 'Levels', 'frfs': 'Lab FRFs'})
    assert with_frfs['value'] != 'buzz_test' and 'buzz test' in with_frfs['reason']
    # the fills are named in one order whatever the case: the answer and the help say it ranks none
    assert 'The order they are named in is no ranking' in with_frfs['reason']
    for reason in (said['reason'], with_frfs['reason']):
        assert 'which does best depends on the case' in reason.replace('Which', 'which')
        # published work gives the two names to one method or to two: each says what it computes
        assert rm.FILLS_ARE in reason
    (offered,) = [each for each in mimo.OPERATIONS if each.id == 'project.reference_from_levels']
    assert rm.FILLS_ARE in offered.summary
    guide = (Path(__file__).parents[2] / 'docs/specify.md').read_text(encoding='utf-8')
    for text in (guide, rm.FILLS_ARE):
        assert 'in more than one way' in text and 'not by the names' in ' '.join(text.split())
    protocol = (Path(__file__).parents[2] / 'schema/PROTOCOL.md').read_text(encoding='utf-8')
    (help_,) = [line for line in protocol.splitlines()
                if line.startswith('| `project.suggest_cross_terms` |')]
    assert 'no ranking' in help_ and 'depends on the case' in help_


def test_a_buzz_test_with_lines_it_cannot_use_is_a_look(project):
    buzzed(project)
    run_of = copy.deepcopy(project['Low Level'])
    dead = [i for i in range(run_of.num_records)
            if THREE[0] in (run_of.response_dof[i], run_of.reference_dof[i])]
    run_of.ordinate[np.ix_(dead, range(1, 1 + F.size // 2))] = 0.0
    project.add('Half', run_of)
    made_by(project, LEVELS, source='Levels', cross='buzz_test', low_level='Half')
    (finding,) = [e for e in found(last(project)) if e.kind == 'low_level_unusable']
    assert finding.severity == 'look' and finding.measured > finding.limit


def test_a_fill_is_suggested_with_a_reason_and_nothing_is_applied(project):
    drives = ['101Z+', '102Z+', '103Z+']
    h = some_frfs(3, 3)
    levels_and_frfs(project, h, np.einsum('kij,j->ki', np.abs(h) ** 2, [1.0, 2.0, 0.5]), drives)
    # one level far over what independent drives leave it beside the others, but at ten lines
    uneven_levels = np.tile([1.0, 1.0, 1e4], (F.size, 1))
    uneven_levels[:10] = np.einsum('kij,j->ki', np.abs(h) ** 2, [1.0, 2.0, 0.5])[:10]
    levels_and_frfs(project, h, uneven_levels, drives, ' Uneven')
    levels_and_frfs(project, np.ones((F.size, 3, 1), complex),
                    np.tile([1.0, 10.0, 100.0], (F.size, 1)), drives[:1], ' Apart')
    before, steps = list(project), len(project['Record'].steps)

    def said(name, **more):
        form = {'source': f'Levels{name}', 'frfs': f'Lab FRFs{name}', **more}
        out = mimo.suggest_cross_terms(project, form)
        assert set(out) == {'value', 'suggested', 'reason'} and out['value'] == out['suggested']
        return out

    alike = said('')
    assert alike['value'] == 'minimum_drive' and 'every line' in alike['reason']
    assert 'dB less' in alike['reason']
    uneven = said(' Uneven')
    assert uneven['value'] == 'minimum_drive'
    assert f'10 of {F.size} lines' in uneven['reason']
    assert 'gives the levels at every line' in uneven['reason']
    assert "nearest independent drives' cross terms are kept" in uneven['reason']
    # nothing is suggested in place of a fill, and never zero
    for form, words in (({'source': 'Levels Apart', 'frfs': 'Lab FRFs Apart'},
                         'Independent drives chosen by name keep'),
                        ({'source': 'Levels'}, 'FRFs')):
        out = mimo.suggest_cross_terms(project, form)
        assert out['value'] == '' and out['suggested'] is None and words in out['reason']
    assert list(project) == before and len(project['Record'].steps) == steps
    with pytest.raises(ProtocolError, match='Name the levels first'):
        mimo.suggest_cross_terms(project, {'source': ''})
    # each is what the form takes
    made_by(project, LEVELS, source='Levels Uneven', frfs='Lab FRFs Uneven',
            cross=uneven['value'])
    param = next(p for op in mimo.OPERATIONS if op.id == LEVELS for p in op.params
                 if p.name == 'cross')
    assert param.suggest == 'project.suggest_cross_terms'
    assert agent_levels.METHODS[param.suggest] == agent_levels.OBSERVE


def test_the_suggested_fill_reaches_a_client(project):
    from hertzforge.service import specify_status
    from hertzforge.service.server import Connection, Service

    project.add('Levels', psd_of(F, density(3, 1), THREE))
    form = {'source': 'Levels'}
    # what is missing is said to a client that asks for the next step as a refusal
    assert mimo.suggest_cross_terms(project, form)['suggested'] is None
    with pytest.raises(ProtocolError, match='low-level run'):
        specify_status._suggest(project, 'project.suggest_cross_terms', form)
    connection = Connection(Service(workers=1), None)
    connection.project = projects.OpenProject(project)
    try:
        said = asyncio.run(connection.project_request('project.suggest_cross_terms', form))
    finally:
        connection.service.close()
    assert said == mimo.suggest_cross_terms(project, form)


# ---- table coordinates ----------------------------------------------------------------------

CORNERS = np.array([(0.0, 0.0, 0.0), (0.4, 0.0, 0.0), (0.4, 0.3, 0.02), (0.0, 0.3, 0.0)])
TWELVE = [f'{k + 1}{a}+' for k in range(4) for a in 'XYZ']
POINT = '0.2, 0.15, 0'
#: what a table takes with no time compression, and the band its records are rigid in
FIT = dict(source='Table', geometry='Fixture', reference_point=POINT, **SAME)


def rigid(dofs=TWELVE, label=HARDWARE, bent=None):
    sensors = tuple(tc.Sensor(d, tuple(CORNERS[int(d[0]) - 1]), tuple(np.eye(3)['XYZ'.index(d[1])]))
                    for d in dofs)
    geometry = tc.RigidGeometry(sensors, (0.2, 0.15, 0.0), 'g', 'm')
    a = geometry.kinematic_matrix()
    motions = density(6, 11) * 4.0
    out = a @ motions @ a.T
    if bent is not None:
        k = list(dofs).index(bent)
        out[F > 100, k, k] += 400.0
    return psd_of(F, out, list(dofs), label, dof=2e6), geometry


def test_a_finding_needs_a_person_only_where_it_holds_the_issue():
    found = SpecifyFinding.of('rigid_fit', record_name='Run', default_action='review', person_only=True,
                              effect='Said.')
    (shown,) = mimo._said([replace(found, severity=each) for each in ('look', 'blocks')], ())
    assert [row[-1] for row in shown['rows']] == ['No', 'Yes']


@pytest.fixture
def table():
    p = Project('Table')
    held, _geometry = rigid()
    p.add('Table', held)
    fixture = Geometry(node_id=np.arange(1, 5), node_xyz=CORNERS.copy())       # a test moves a node of it
    fixture.length_unit = 'm'
    p.add('Fixture', fixture)
    return started(p, ('Table',))


def straight(p, name='Table', dofs=TWELVE, states=None, **more):
    """The table reference the mathematics gives, called with no service between."""
    n = len(dofs)
    record = rm.RecordMatrix(F, p[name].ordinate.T.reshape(F.size, n, n) / G ** 2, tuple(dofs),
                             1e6, 1.0, 'g', name, p[name].source)
    return tc.derive_table_reference([record], rigid(dofs)[1], states or tc.motion_states('6dof'),
                                     rigid_share=0.9, **SAME, **more)


def test_the_table_reference_is_the_fits(table, validate):
    added, views = made_by(table, TABLE, states='6dof', **FIT)
    wire_views(views, validate)
    same(table[added], straight(table).reference)
    step = last(table)
    assert step['stage'] == 'shape'
    assert [each['name'] for each in step['reads']] == ['Table', 'Fixture']
    assert [each['name'] for each in step['produced']] == [added]
    assert 'transformation_reader' in kinds(step)
    assert replay(table, table['Record'], ran(table))['identical']
    # the geometry it was fitted with is one of its inputs
    table['Fixture'].node_xyz[2, 0] += 0.05
    assert not replay(table, table['Record'], ran(table))['matches']


def test_each_motion_is_what_the_person_marked(table):
    added, views = made_by(table, TABLE, states='3dof', state_rx='limited', state_y='free',
                            ceilings='RX: 0.5', **FIT)
    assert list(dict.fromkeys(table[added].response_dof)) == ['X+', 'Z+']
    (ceiling,) = [each for each in views if 'ceiling' in str(each.get('title'))]
    assert ceiling['y']['unit'] == '(g/m)²/Hz'
    # the sheet's own ceilings, in SI: the limited motion alone, not the free ones
    (held,) = [e['ceilings'] for e in last(table)['quality'] if 'ceilings' in e]
    assert held == {'RX': {'rms': pytest.approx(np.sqrt(0.5 * 5.0 * F.size) * G, rel=1e-6)}}
    limited = [e for e in found(last(table)) if e.kind == 'limit_in_side_file']
    assert [e.channel_name for e in limited] == ['RX'] and limited[0].person_only
    assert 'side file' in limited[0].effect and 'only when the setup asks' in limited[0].effect
    reader = next(e for e in found(last(table)) if e.kind == 'transformation_reader')
    assert 'Only the random module' in reader.effect
    op = next(op for op in mimo.OPERATIONS if op.id == TABLE)
    assert mimo.SIDE_FILE in op.summary and mimo.ONE_READER in op.summary


def test_a_part_that_bends_is_a_finding(table):
    table.add('Bent', rigid(bent='3Z+')[0])
    made_by(table, TABLE, states='6dof', **{**FIT, 'source': 'Bent'})
    (finding,) = [e for e in found(last(table)) if e.kind == 'rigid_fit']
    assert finding.record_name == 'Bent' and '3Z+' in finding.channel_name
    assert finding.person_only and finding.bands[0][0] == 105.0


def test_a_part_that_bends_holds_no_reference_and_no_issue_and_the_sheet_says_how_much(table):
    from hertzforge.report import derivation as told

    table.add('Bent', rigid(bent='3Z+')[0])
    table['Life'].add_source('Cruise', 'Bent', table['Bent'], 'field')
    made_by(table, TABLE, states='6dof', **{**FIT, 'source': 'Bent'})
    # nobody accepts the misfit: with the box ticked it is issued, and nobody is asked for it again
    accept_no_check(table)
    run(table, 'project.issue_derivation', with_open=True, derivation='Record', by='A. Person')
    sheet = '\n'.join(block.get('text', '') for block in told.sheet_report(table).blocks)
    assert ('treats the points of Bent as one rigid part from 20 to 200 Hz. They do not all move as '
            'one: the rigid misfit at the gauges is over its limit at 20 of 37 lines') in sheet
    assert re.search(r'at worst is [\d.]+ percent of their mean autospectrum against 10 percent, at '
                     r'\d+ Hz on 3Z\+\.', sheet)
    assert 'Over the limit' in sheet and 'since it takes them as one rigid part' in sheet


def test_six_sensors_cannot_check_themselves(table):
    six = ['1X+', '1Y+', '1Z+', '2Y+', '2Z+', '4Z+']
    table.add('Six', rigid(six)[0])
    made_by(table, TABLE, states='6dof', **{**FIT, 'source': 'Six'})
    (finding,) = [e for e in found(last(table)) if e.kind == 'rigid_fit_unchecked']
    assert finding.person_only and finding.default_action == 'accept_unchecked'


def test_a_gauge_nothing_checks_and_motions_not_resolved_are_findings(table):
    # 3X is the only one in X, so the fit always gives it back
    few = ['1Y+', '2Y+', '3Y+', '1Z+', '2Z+', '3Z+', '4Z+', '3X+']
    table.add('Few', rigid(few)[0])
    made_by(table, TABLE, states='6dof', **{**FIT, 'source': 'Few'})
    assert any(e.kind == 'gauge_unchecked' and '3X+' in e.channel_name
               for e in found(last(table)))
    flat = ['1Z+', '2Z+', '3Z+', '4Z+']
    table.add('Flat', rigid(flat)[0])
    made_by(table, TABLE, states='3dof', state_x='free', state_y='free',
            **{**FIT, 'source': 'Flat'})
    assert 'motions_unresolved' in kinds(last(table))


def test_a_poorly_resolved_motion_is_specified_only_as_accepted(table):
    given = dict(states='6dof', condition_limit=1.01, **FIT)
    with pytest.raises(ProtocolError):
        made_by(table, TABLE, **given)
    names = ', '.join(tc.MOTIONS)
    with pytest.raises(ProtocolError, match='acceptance'):
        made_by(table, TABLE, accept_motions=names, **given)
    for motion in tc.MOTIONS:
        accept(table, mimo.motion_acceptance(motion, ['Table']))
    made_by(table, TABLE, accept_motions=names, **given)
    said = [e for e in found(last(table)) if e.kind == 'motions_poorly_resolved']
    assert said and not any(e.person_only for e in said)
    assert replay(table, table['Record'], ran(table))['identical']


def test_the_folder_reads_back_with_its_matrix_and_transformation(table, tmp_path, validate):
    added, _views = made_by(table, TABLE, states='3dof', state_rx='limited', **FIT)
    folder = tmp_path / 'reference'
    views = run(table, WRITE, derivation='Record', specification=added, folder=str(folder))
    wire_views(views, validate)
    want = straight(table, states=tc.motion_states('3dof', RX='limited'))
    back = reference_convert.read(folder)
    lines = np.round(want.reference.frequencies / back.df_hz).astype(int)
    # the controller's matrix is the conjugate of the project's
    assert np.allclose(np.conj(back.sdm[lines]), want.reference.matrix, rtol=1e-12)
    assert np.abs(want.reference.matrix.imag).max() > 0.01
    held = back.response_transformation
    assert np.allclose(held.matrix, want.reference.transform.matrix, rtol=1e-12)
    assert tuple(held.row_labels) == ('X', 'Y', 'Z') and tuple(held.col_labels) == tuple(TWELVE)
    assert any('only when the setup asks' in str(row) for row in views[0]['rows'])
    # and only once, and only while everything is as it was recorded
    with pytest.raises(ProtocolError, match='not empty'):
        run(table, WRITE, derivation='Record', specification=added, folder=str(folder))
    with pytest.raises(ProtocolError, match='full path'):
        run(table, WRITE, derivation='Record', specification=added, folder='here')
    table['Table'].ordinate[:] *= 2.0
    with pytest.raises(ProtocolError, match='not what'):
        run(table, WRITE, derivation='Record', specification=added,
            folder=str(tmp_path / 'again'))


def test_a_table_reference_from_a_mapped_matrix_says_so_down_to_its_folder(table, tmp_path):
    """The working order on several shakers, mapped, derived in table coordinates and written: the
    marks, the transformation and the limits file are all there, and the folder says it rests on
    a model."""
    lab = Geometry(node_id=np.arange(5, 9), node_xyz=CORNERS * 0.5 + 0.05)
    lab.length_unit = 'm'
    table.add('Lab', lab)
    points = {**dict(enumerate(CORNERS, 1)), **dict(zip(range(5, 9), lab.node_xyz, strict=True))}
    dofs = [f'{k}{a}+' for k in points for a in 'XYZ']
    sensors = tuple(tc.Sensor(d, tuple(points[int(d[0])]), tuple(np.eye(3)['XYZ'.index(d[1])]))
                    for d in dofs)
    moves = tc.RigidGeometry(sensors, (0.0, 0.0, 0.0), 'g', 'm').kinematic_matrix()
    table.add('Rigid Modes', ShapeSet(np.zeros(6), np.zeros(6), dofs, moves.T))
    simulated = table['Table']
    simulated.source = SIM
    mapped, _views = made_by(table, MAP, source='Table', shapes='Rigid Modes',
                             controls='5, 6, 7, 8', bands='20-200', rule='nearest', nearest=1,
                             allowed_db=1.0)
    added, views = made_by(table, TABLE, states='3dof', state_rx='limited',
                           **{**FIT, 'source': mapped, 'geometry': 'Lab'})
    assert {'rests_on_mapping', 'averages_inherited'} <= set(kinds(last(table)))
    assert 'a model\'s prediction, not a measurement' in str(views)
    assert table[added].source == SIM
    assert str(table[added].comment[0]).startswith('model prediction')
    folder = tmp_path / 'reference'
    views = run(table, WRITE, derivation='Record', specification=added, folder=str(folder))
    assert 'a model\'s prediction, not a measurement' in str(views)
    back = reference_convert.read(folder)
    held = ' '.join(back.provenance['assumptions'])
    assert 'model prediction' in held and 'leave-one-out check: ' in held
    assert back.provenance['source'].startswith('SIMULATED')
    controls = [f'{k}{a}+' for k in range(5, 9) for a in 'XYZ']
    assert tuple(back.response_transformation.col_labels) == tuple(controls)
    side = json.loads((folder / tc.GEOMETRY_FILE).read_text(encoding='utf-8'))
    assert set(side['ceilings_psd']) == set(side['limited_motions']) == {'RX'}
    # the motions are the ones the gauges themselves give
    want = straight(table, states=tc.motion_states('3dof', RX='limited'))
    lines = np.round(want.reference.frequencies / back.df_hz).astype(int)
    assert np.allclose(np.conj(back.sdm[lines]), want.reference.matrix, rtol=1e-6)
    assert np.allclose(side['ceilings_psd']['RX'], want.ceilings['RX'], rtol=1e-6)


def test_a_folder_from_measured_matrices_says_nothing_of_a_model(project, tmp_path):
    added, _views = made_by(project, ANNEX, source='Run 1', **SAME)
    folder = tmp_path / 'reference'
    views = run(project, WRITE, derivation='Record', specification=added, folder=str(folder))
    held = ' '.join(reference_convert.read(folder).provenance['assumptions'])
    assert 'model prediction' not in held and 'prediction' not in str(views)


def test_the_side_file_has_the_keys_the_controller_reads(table, tmp_path):
    """The members the controller takes a limited motion from, by name and form, and the weights
    and unit of each beside them."""
    added, _views = made_by(table, TABLE, states='3dof', state_rx='limited', state_rz='limited',
                            rotations='rad/s**2', ceilings='RX: 0.5', **FIT)
    folder = tmp_path / 'reference'
    run(table, WRITE, derivation='Record', specification=added, folder=str(folder))
    side = json.loads((folder / 'table_coordinates.json').read_text(encoding='utf-8'))
    reference = json.loads((folder / reference_convert.SIDECAR_FILE).read_text(encoding='utf-8'))
    assert side['content_hash'] == reference['payload']['content_hash']
    assert [set(each) for each in side['sensors']] == [{'label', 'position', 'direction'}] * 12
    assert [each['label'] for each in side['sensors']] == TWELVE
    assert side['reference_point'] == [0.2, 0.15, 0.0]
    assert (side['sensor_unit'], side['length_unit']) == ('g', 'm')
    assert side['units'] == {'X': 'g', 'Y': 'g', 'Z': 'g', **dict.fromkeys(('RX', 'RY', 'RZ'),
                                                                           'rad/s**2')}
    assert side['states'] == {'X': 'specified', 'Y': 'specified', 'Z': 'specified',
                              'RX': 'limited', 'RY': 'free', 'RZ': 'limited'}
    lines = side['frequencies_hz']
    assert lines == F.tolist() and set(side['ceilings_psd']) == {'RX', 'RZ'}
    assert side['ceilings_psd']['RX'] == [0.5] * len(lines)
    assert len(side['ceilings_psd']['RZ']) == len(lines) and min(side['ceilings_psd']['RZ']) > 0
    # the weights, worked out here from the sensors in the file alone, as the controller does
    rows = [[*each['direction'], *np.cross(np.subtract(each['position'], side['reference_point']),
                                           each['direction'])] for each in side['sensors']]
    inverse = np.linalg.pinv(np.array(rows))
    assert set(side['limited_motions']) == {'RX', 'RZ'}
    for motion, held in side['limited_motions'].items():
        assert set(held) == {'weights', 'unit'} and held['unit'] == side['units'][motion]
        assert np.allclose(held['weights'], inverse[tc.MOTIONS.index(motion)] * 9.80665,
                           rtol=1e-9, atol=1e-9)


def test_limits_on_sensors_that_do_not_resolve_six_motions_will_be_refused(table):
    flat = ['1Z+', '2Z+', '3Z+', '4Z+']
    table.add('Flat', rigid(flat)[0])
    given = {**FIT, 'source': 'Flat'}
    made_by(table, TABLE, states='3dof', state_x='free', state_y='free', state_rx='limited',
            **given)
    (finding,) = [e for e in found(last(table)) if e.kind == 'limits_refused_by_controller']
    assert finding.person_only and finding.measured < 6 and finding.limit == 6
    assert 'controller refuses' in finding.effect
    made_by(table, TABLE, states='3dof', state_x='free', state_y='free', **given)
    assert 'limits_refused_by_controller' not in kinds(last(table))


def test_an_issued_reference_seeds_the_random_module(project, tmp_path):
    added, _views = made_by(project, ANNEX, source='Run 1', more='Run 2', **SAME)
    want = rm.derive_annex(records_of(project, 'Run 1', 'Run 2'), **SAME)
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, derivation='Record', by='A. Person')
    issued = project['Record'].aliases.get(added, added)
    seeded = seeds.seed(project, issued, 'mimo_random')
    held = next(each['value'] for each in seeded['sets'] if each['path'] == 'reference')
    upper = np.triu_indices(3)
    assert np.allclose(held['freqs_hz'], F)
    # the module's matrix is the conjugate of the project's
    values = np.ravel(held['re']) + 1j * np.ravel(held['im'])
    assert np.allclose(values, np.conj(want.matrix[:, upper[0], upper[1]]).ravel(), rtol=1e-10)
    folder = tmp_path / 'issued'
    views = run(project, WRITE, derivation='Record', specification=issued, folder=str(folder))
    assert any('issued' in str(row) for row in views[0]['rows'])
    back = reference_convert.read(folder)
    lines = np.round(F / back.df_hz).astype(int)
    assert np.allclose(np.conj(back.sdm[lines]), want.matrix, rtol=1e-12)
    # an issued record takes no more steps
    with pytest.raises(ProtocolError):
        made_by(project, ANNEX, source='Run 1', **SAME)


def test_a_reference_changed_since_its_step_is_not_written(project, tmp_path):
    added, _views = made_by(project, ANNEX, source='Run 1', **SAME)
    project[added].ordinate[:] *= 2.0
    with pytest.raises(ProtocolError, match='not what its step made'):
        run(project, WRITE, derivation='Record', specification=added, folder=str(tmp_path / 'r'))


# ---- field to lab ---------------------------------------------------------------------------

FIELD_F = np.arange(300.0, 3001.0, 20.0)
BANDS = '300-900, 900-1800, 1800-3000'
NODES = [1, 4, 10, 15, 20, 25, 31, 36]
GAUGES = [f'{n}{a}+' for n in NODES for a in 'XYZ']
CONTROLS = [f'{n}{a}+' for n in (6, 23) for a in 'XYZ']
FORCES = ['2Y+', '9Z+', '27Y+', '34Z+', '17Y+', '22Z+']
SHAPED = {'shapes': 'Bar Modes', 'bands': BANDS, 'rule': 'nearest', 'nearest': 10}
MAPPED = dict(source='Field', controls='6, 23', allowed_db=3.0, **SHAPED)


def response(shapes, dofs, forces=None):
    """The response at `dofs` of the bar under independent forces, in g."""
    n = len(FORCES)
    psd = Psd(FIELD_F, np.array([np.full(FIELD_F.size, 1.0 if i == j else 0.0)
                                 for i in range(n) for j in range(n)]),
              response_dof=[a for a in FORCES for _b in FORCES],
              reference_dof=[b for _a in FORCES for b in FORCES],
              ordinate_dim='force**2/frequency')
    modal = np.asarray(modal_response_density(psd, shapes).ordinate).T
    modal = modal.reshape(FIELD_F.size, shapes.num_shapes, shapes.num_shapes)
    phi = matrix_at(shapes, dofs).values
    return phi @ modal @ phi.T / G ** 2


@pytest.fixture(scope='module')
def bar():
    p = Project('Bar')
    p.add('Bar', _cells())
    p.solve_modes('Bar', num_modes=12)
    p['Bar Modes'].damping[:] = 0.02
    p.element_shapes('Bar Modes', name='Bar Stress')
    return p


@pytest.fixture
def field(bar):
    p = Project('Field')
    for name in ('Bar', 'Bar Modes', 'Bar Stress'):
        p.add(name, bar[name])
    shapes = p['Bar Modes']
    p.add('Field', psd_of(FIELD_F, response(shapes, GAUGES), GAUGES))
    return started(p, ('Field',))


def direct(p, matrix, bands=((300., 900.), (900., 1800.), (1800., 3000.)), **more):
    shapes = p['Bar Modes']
    modes = np.where(shapes.frequency < 1.0, 0.0, shapes.frequency)
    return ftl.expand(FIELD_F, matrix, matrix_at(shapes, GAUGES).values,
                      matrix_at(shapes, CONTROLS).values, modes, list(bands),
                      ftl.ModeRule(nearest=10), allowed_db=3.0, gauges=GAUGES, targets=CONTROLS,
                      **more)


def matrix_of(obj, n):
    return obj.ordinate.T.reshape(len(obj.abscissa), n, n) / G ** 2


def test_the_field_is_mapped_through_the_shapes_and_said_to_be_a_prediction(field, validate):
    added, views = made_by(field, MAP, **MAPPED)
    wire_views(views, validate)
    want = direct(field, matrix_of(field['Field'], 24))
    assert np.allclose(matrix_of(field[added], 6), want.density, rtol=1e-9)
    # and the truth there, which no gauge read
    assert np.allclose(matrix_of(field[added], 6), response(field['Bar Modes'], CONTROLS),
                       rtol=1e-3, atol=1e-6 * np.abs(want.density).max())
    step = last(field)
    assert step['stage'] == 'reduce'
    by_name = {each['name']: each for each in step['reads']}
    assert by_name['Bar Modes']['class'] == 'model' and by_name['Bar Modes']['predicted']
    assert by_name['Field'].get('class') != 'model'
    assert 'prediction' in step['note']
    assert any(str(c).startswith('model prediction') for c in field[added].comment)
    # the gauges were measured and the shapes are a solved model's, so the result is simulated
    assert field['Field'].source == HARDWARE and field[added].source == SIM
    # where the shapes say nothing, it is not called measured
    silent = copy.deepcopy(field['Bar Modes'])
    silent.source = None
    field.add('Silent Modes', silent)
    unsaid, _views = made_by(field, MAP, **{**MAPPED, 'shapes': 'Silent Modes'})
    assert field[unsaid].source is None
    field.add('Simulated', psd_of(FIELD_F, matrix_of(field['Field'], 24), GAUGES, SIM))
    simulated, _views = made_by(field, MAP, **{**MAPPED, 'source': 'Simulated'})
    assert field[simulated].source == SIM
    assert replay(field, field['Record'], ran(field))['identical']
    assert 'model_band_failed' not in kinds(step)


def local(p, dof, low, level):
    """The field with a motion of one gauge that is not the model's, from `low` up."""
    matrix = matrix_of(p['Field'], 24).copy()
    k = GAUGES.index(dof)
    matrix[FIELD_F >= low, k, k] *= level
    return matrix


def test_the_model_stops_where_a_gauge_left_out_is_not_predicted(field):
    field.add('Local', psd_of(FIELD_F, local(field, '15Z+', 900.0, 1e3), GAUGES))
    added, views = made_by(field, MAP, **{**MAPPED, 'source': 'Local'})
    assert field[added].abscissa.max() < 900.0
    # one finding to a band that failed, which says that the model stops there
    failed = [each for each in found(last(field)) if each.kind.startswith('model_')]
    assert {each.kind for each in failed} == {'model_band_failed'}
    assert len({each.bands for each in failed}) == len(failed)
    assert all('not used there or above' in each.effect for each in failed)
    for each in failed:
        assert f': {each.measured:.2f} dB at the worst gauge' in each.describe()
    check = next(view for view in views if view['title'] == 'Leave-one-out check')
    assert 'Fail' in str(check['rows'])
    # above it, the zone's level, with no coherence
    level = np.full((2, FIELD_F.size), 0.5) * G ** 2
    zone = Psd(FIELD_F, level, response_dof=['1Z+', '2Z+'],
               ordinate_dim='acceleration**2/frequency')
    zone.source = HARDWARE
    field.add('Zone', zone)
    spliced, _views = made_by(field, MAP, zone='Zone', **{**MAPPED, 'source': 'Local'})
    out = matrix_of(field[spliced], 6)
    above = field[spliced].abscissa >= 900.0
    assert np.allclose(out[above], 0.5 * np.eye(6))
    # nothing is left where the model fails from the first band
    field.add('Bad', psd_of(FIELD_F, local(field, '15Z+', 0.0, 1e3), GAUGES))
    with pytest.raises(ProtocolError, match='not supported in any band'):
        made_by(field, MAP, **{**MAPPED, 'source': 'Bad'})


def test_a_set_from_a_test_is_told_how_to_get_its_rigid_body_modes(field):
    """The free bar through its elastic modes alone is refused in every band, and what the refusal
    says to do is done here as it says it."""
    whole, at = field['Bar Modes'], [*GAUGES, *CONTROLS]
    field.add('Test Modes', ShapeSet(whole.frequency[6:], whole.damping[6:], at,
                                     matrix_at(whole, at).values.T[6:],
                                     mass_unit=whole.mass_unit))
    field.link('Bar', 'Test Modes')
    asked = {**MAPPED, 'shapes': 'Test Modes'}
    with pytest.raises(ProtocolError, match=(
            r'Test Modes has no rigid-body modes \(none under 1 Hz\).*Generate Rigid Body Modes '
            r'from its geometry, mass-normalized because Test Modes has units, Project onto Basis '
            r'DOFs to put them at the DOFs of Test Modes, Merge into One with Test Modes')):
        made_by(field, MAP, **asked)
    rigid_ones = field.generate_rigid_body_modes('Bar', point=(0.0, 0.0, 0.0), mass=1.0,
                                                 inertia=(1.0, 1.0, 1.0, 0.0, 0.0, 0.0))
    field.merge('Test Modes', field.project_onto_basis(rigid_ones, onto='Test Modes'))
    made_by(field, MAP, **asked)
    assert last(field)['quality'][0]['limit'] == 3000.0
    # a set that has them is not told to add them
    field.add('Bad', psd_of(FIELD_F, local(field, '15Z+', 0.0, 1e3), GAUGES))
    with pytest.raises(ProtocolError) as refusal:
        made_by(field, MAP, **{**MAPPED, 'source': 'Bad'})
    assert 'rigid-body' not in str(refusal.value)


def test_the_report_has_a_section_for_several_shakers(field):
    mapped, _views = made_by(field, MAP, **MAPPED)
    made_by(field, 'project.derive_reference_matrix', source=mapped, **SAME)
    text = reported(field)
    section = text.split('### Several Shakers')[1].split('### ')[0]
    for said in ('- Coherence and phase: ', '- Whether it is realizable: ', '- Mapping: ',
                 'prediction, not a measurement', 'used to 3000 Hz (step 1)',
                 '- Each gauge left out in turn: used to 3000 Hz; 300 to 900 Hz pass',
                 '(step 2)'):
        assert said in section, said
    assert text.count('### Several Shakers') == 1


def test_the_condition_of_the_fit_is_always_recorded_and_found_where_it_is_large(field, validate):
    mapped, _views = made_by(field, MAP, **MAPPED)
    step = last(field)
    fits = step['quality'][0]['condition_of_the_fit']
    assert list(fits) == ['300 to 900 Hz', '900 to 1800 Hz', '1800 to 3000 Hz']
    assert all(1.0 <= each < 72.0 for each in fits.values())
    gains = step['quality'][0]['gain_to_the_targets']
    assert list(gains) == list(fits)
    assert all(0 < each['at_the_worst_target'] < each['limit'] == 8.251 and each['overall'] > 0
               for each in gains.values())
    assert 'fit_poorly_conditioned' not in kinds(step)
    # two modes alike at the gauges to a part in a million, and not at the target
    rng = np.random.default_rng(0)
    phi = rng.standard_normal((31, 4))
    phi[:30, 3] = phi[:30, 2] + 1e-6 * rng.standard_normal(30)
    dofs = [f'{n}{a}+' for n in range(1, 11) for a in 'XYZ']
    field.add('Alike', ShapeSet(np.array([10.0, 20.0, 30.0, 40.0]), np.full(4, 0.02),
                                [*dofs, '11X+'], phi.T))
    read = phi[:30] * (1 + 0.03 * rng.standard_normal(30))[:, None]
    f = np.arange(5.0, 105.0, 5.0)
    field.add('Ten', psd_of(f, read @ density(4, 13, lines=20) @ read.T, dofs))
    added, views = made_by(field, MAP, source='Ten', shapes='Alike', controls='11X+',
                           bands='5-100', rule='nearest', nearest=4, allowed_db=3.0)
    wire_views(views, validate)
    (finding,) = [e for e in found(last(field)) if e.kind == 'fit_poorly_conditioned']
    assert finding.severity == 'look' and finding.measured > 1e4 and finding.channel_name == '11X+'
    assert finding.limit == pytest.approx(8.25, abs=0.01) and finding.bands == ((5.0, 100.0),)
    assert added in field and 'model_band_failed' not in kinds(last(field))
    check = next(view for view in views if view['title'] == 'Leave-one-out check')
    assert 'Condition of the Fit (Depends on Mode Scaling)' in str(check['columns'])
    assert 'Largest Gain to a Target' in str(check['columns'])
    # the gauge error is the person's to state
    made_by(field, MAP, **MAPPED, gauge_error_percent=100.0)
    assert 'fit_poorly_conditioned' in kinds(last(field))
    made_by(field, ANNEX, source=mapped, **SAME)
    assert 'gain to the targets' in reported(field).lower()


def _turning(unit: float):
    """Ten gauges of three translations and a control with a rotation, its shapes in a unit of
    length `unit` times the meter: the rotations of a mode are in radians whatever it is."""
    rng = np.random.default_rng(4)
    phi = rng.standard_normal((32, 4))
    dofs = [f'{n}{a}+' for n in range(1, 11) for a in 'XYZ']
    at = np.vstack([phi[:30], 0.8 * phi[:1], 40.0 * phi[31:]])      # a rotation that is large
    shown = at.copy()
    shown[:31] *= unit
    project = Project()
    project.add('Modes', ShapeSet(np.array([10.0, 20.0, 30.0, 40.0]), np.full(4, 0.02),
                                  [*dofs, '11X+', '11RZ+'], shown.T))
    f = np.arange(5.0, 105.0, 5.0)
    project.add('Ten', psd_of(f, at[:30] @ density(4, 13, lines=20) @ at[:30].T, dofs))
    project.new_environment('Life')
    project['Life'].add_event('Cruise', 'random', 60.0)
    project.start_derivation('Life', 'Cruise', name='Record')
    return project


TURNED = {'source': 'Ten', 'shapes': 'Modes', 'controls': '11X+, 11RZ+', 'bands': '5-100',
          'rule': 'nearest', 'nearest': 4, 'allowed_db': 3.0}


def test_a_rotation_among_translations_is_not_judged_whatever_the_unit_of_length():
    said = []
    for unit in (1.0, 1000.0 / 25.4):
        project = _turning(unit)
        added, _views = made_by(project, MAP, **TURNED)
        step = last(project)
        held = found(step)
        assert [e.channel_name for e in held if e.kind == 'gain_not_judged'] == ['11RZ+']
        assert not [e for e in held if e.kind == 'fit_poorly_conditioned']
        gains = step['quality'][0]['gain_to_the_targets']
        assert all(each['worst_target'] == '11X+' for each in gains.values())
        said.append((sorted((e.kind, e.channel_name, e.bands) for e in held), gains))
        # what it made there is an angular acceleration, and not a level in g
        dims = dict(zip(zip(project[added].response_dof, project[added].reference_dof, strict=True),
                        project[added].ordinate_dim, strict=True))
        assert dims[('11RZ+', '11RZ+')] == 'angular_acceleration**2/frequency'
        assert dims[('11X+', '11X+')] == 'acceleration**2/frequency'
        assert dims[('11X+', '11RZ+')] == 'acceleration*angular_acceleration/frequency'
    assert said[0] == said[1]


def test_a_rotation_alone_has_no_gain_and_takes_no_zone_level():
    project = _turning(1.0)
    _added_one, views = made_by(project, MAP, **{**TURNED, 'controls': '11RZ+'})
    check = next(view for view in views if view['title'] == 'Leave-one-out check')
    assert 'not judged' in str(check['rows'])
    project.add('Zone', psd_of(np.array([5.0, 100.0]), np.ones((2, 1, 1)), ['1X+']))
    before = set(project)
    with pytest.raises(ProtocolError, match='11RZ\\+ is a rotation'):
        made_by(project, MAP, **TURNED, zone='Zone')
    assert set(project) == before


def test_a_failed_band_names_its_gauge_and_how_far_it_missed(field):
    field.add('Local', psd_of(FIELD_F, local(field, '15Z+', 900.0, 1e3), GAUGES))
    made_by(field, MAP, **{**MAPPED, 'source': 'Local'})
    failed = [e for e in found(last(field)) if e.kind == 'model_band_failed']
    check = direct(field, local(field, '15Z+', 900.0, 1e3)).check
    worst = [each for each, status in zip(check.worst, check.status, strict=True)
             if status == ftl.FAIL]
    assert worst and len(worst) == len(failed)
    for (gauge, error, over), each in zip(worst, failed, strict=True):
        assert f'{gauge} is {over:.2f} dB over' in each.effect
        assert each.measured == pytest.approx(error)


def test_the_checks_limits_are_in_the_help_and_the_result(field):
    op = next(op for op in mimo.OPERATIONS if op.id == MAP)
    for words in ('does not rank layouts within a band', '-0.34 to 0.35',
                  'not a bound', '23 percent of 120 random layout-bands',
                  '5 of 60 by point', '16 of 82 by channel', 'every-gauge rule 0 of 35'):
        assert words in op.summary
    _added, views = made_by(field, MAP, **MAPPED)
    said = json.dumps([view.get('rows') for view in views], default=str)
    assert all(each in said for each in mimo.CHECK_LIMITS)


def test_a_band_checked_in_part_is_used_only_as_accepted(field):
    """Four gauges for three modes, the first two alike: nothing predicts the other two."""
    phi = np.array([[1.0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [0.1, 1, 1]])
    dofs = [f'{k}X+' for k in range(1, 6)]
    field.add('Three Modes', ShapeSet(np.array([10.0, 20.0, 30.0]), np.full(3, 0.02), dofs, phi.T))
    modal = density(3, 13, lines=20)
    f = np.arange(5.0, 105.0, 5.0)
    field.add('Four', psd_of(f, phi[:4] @ modal @ phi[:4].T, dofs[:4]))
    given = {'source': 'Four', 'shapes': 'Three Modes', 'controls': '5X+', 'bands': '5-100',
                 'rule': 'nearest', 'nearest': 3, 'allowed_db': 1.0}
    with pytest.raises(ProtocolError, match='checked in part.*accept by name'):
        made_by(field, MAP, **given)
    with pytest.raises(ProtocolError, match='acceptance'):
        made_by(field, MAP, accept_bands='5-100', **given)
    with pytest.raises(ProtocolError, match='not one of the bands'):
        made_by(field, MAP, accept_bands='5-50', **given)
    accept(field, mimo.band_acceptance(5.0, 100.0, 'Four'))
    added, _views = made_by(field, MAP, accept_bands='5-100', **given)
    assert np.allclose(field[added].ordinate[0] / G ** 2, (phi[4:] @ modal @ phi[4:].T)[:, 0, 0],
                       rtol=1e-6)
    (finding,) = [e for e in found(last(field)) if e.kind == 'model_band_in_part']
    assert '3X+, 4X+' in finding.effect and 'accepted by name' in finding.effect
    assert finding.default_action == 'accept_by_name'
    assert replay(field, field['Record'], ran(field))['identical']
    # with only the two that are not alike and one more, nothing can be checked
    field.add('Three', psd_of(f, phi[1:4] @ modal @ phi[1:4].T, dofs[1:4]))
    with pytest.raises(ProtocolError, match='not checked'):
        made_by(field, MAP, **{**given, 'source': 'Three'})
    # nor above a band that could be: the model stops, and says it was not checked there
    checked = ftl.expand(f, phi[1:4] @ modal @ phi[1:4].T, phi[1:4], phi[4:], [10, 20, 30],
                         [(5, 100)], ftl.ModeRule(nearest=3), allowed_db=1.0,
                         gauges=dofs[1:4])
    assert [e.kind for e in mimo._of_check(checked, 'Three')] \
        == ['model_band_unchecked']


def test_a_reference_derived_before_its_mapping_is_told_the_order_that_works(field):
    """The derivation changes levels channel by channel and sets pairs to zero, so what it gives
    is no motion of the modes."""
    kept, _views = made_by(field, ANNEX, source='Field', coherence_confidence=0.0, **SAME)
    made_by(field, MAP, **{**MAPPED, 'source': kept})
    (finding,) = [each for each in found(last(field)) if each.kind == 'derived_before_mapping']
    assert finding.record_name == kept and finding.default_action == 'map_first'
    assert finding.severity == 'look'
    order = 'map each measured matrix to the control points first'
    assert order in finding.effect and 'Derive Reference Matrix' in finding.effect
    # where no band passes, the refusal names it too
    zeroed, _views = made_by(field, ANNEX, source='Field', coherence_floor=0.5, **SAME)
    with pytest.raises(ProtocolError, match='not supported in any band.*' + order):
        made_by(field, MAP, **{**MAPPED, 'source': zeroed})
    # a measured matrix is told nothing of it
    made_by(field, MAP, **MAPPED)
    assert 'derived_before_mapping' not in kinds(last(field))
    # Suggest says it before anything is run, and so does the help at both stages
    assert order in mimo.suggest_controls(field, {**MAPPED, 'source': kept})['reason']
    assert order not in mimo.suggest_controls(field, MAPPED)['reason']
    helps = {op.id: op.summary for op in mimo.OPERATIONS}
    assert all('map each' in helps[op].lower() for op in (ANNEX, LIMIT, TABLE, MAP))


@pytest.mark.parametrize('op, given', [(ANNEX, SAME), (LIMIT, {'statistic': 'envelope'})])
def test_a_reference_from_mapped_matrices_carries_their_check(field, op, given):
    field.add('Local', psd_of(FIELD_F, local(field, '15Z+', 900.0, 1e3), GAUGES))
    mapped, _views = made_by(field, MAP, **{**MAPPED, 'source': 'Local'})
    added, views = made_by(field, op, source=mapped, averages='200', **given)
    (finding,) = [each for each in found(last(field)) if each.kind == 'rests_on_mapping']
    assert finding.record_name == mapped and finding.severity == 'note'
    said = str(field[added].comment[0])
    for text in (finding.effect, said):
        assert 'used to 900 Hz' in text and '300 to 900 Hz pass' in text
        assert '900 to 1800 Hz fail' in text and 'dB at 20Z+' in text
    assert said.startswith('model prediction') and mapped in said
    assert 'a model\'s prediction' in str(views)
    assert replay(field, field['Record'], ran(field))['identical']
    # one made from what was measured there says nothing of a model
    made_by(field, op, source='Field', **given)
    assert 'rests_on_mapping' not in kinds(last(field))


@pytest.mark.parametrize('source_class', ['field', 'lab'])
def test_no_event_takes_what_was_mapped_as_a_measurement(field, source_class):
    """Nor a reference, nor the levels, made from it."""
    mapped, _views = made_by(field, MAP, **MAPPED)
    kept, _views = made_by(field, ANNEX, source=mapped, **SAME)
    levels, _views = made_by(field, LEVELS, source=mapped, cross='none')
    run(field, 'project.add_environment_event', environment='Life', event='Other', kind='random',
        duration_s=60.0)
    for name in (mapped, kept, levels):
        with pytest.raises(ProtocolError, match='expanded through mode shapes'):
            run(field, 'project.add_environment_source', environment='Life', event='Other',
                source=name, source_class=source_class)
    # and a step that reads a thing made from it finds it, once
    made_by(field, 'project.add_margin', specification=kept, margin_db=3.0, reason='ours')
    assert kinds(last(field)).count('rests_on_mapping') == 1


def test_levels_taken_from_a_mapped_matrix_carry_its_check(field):
    mapped, _views = made_by(field, MAP, **MAPPED)
    added, _views = made_by(field, LEVELS, source=mapped, cross='none')
    assert 'rests_on_mapping' in kinds(last(field))
    assert 'used to 3000 Hz' in str(field[added].comment[0])


def test_a_mapped_matrix_carries_the_fields_averages_and_a_reference_says_so(field):
    """The count is the least of the gauges' own, and stands for the field's scatter alone."""
    field['Field'].statistical_dof[30] = 90.0
    mapped, views = made_by(field, MAP, **MAPPED)
    assert np.array_equal(field[mapped].statistical_dof, np.full(36, 90.0))
    assert '45 averages, inherited from Field' in str(views)
    added, _views = made_by(field, ANNEX, source=mapped, **SAME)
    want = rm.derive_annex([rm.RecordMatrix(
        FIELD_F, matrix_of(field[mapped], 6), tuple(CONTROLS), 45.0, 1.0, 'g', mapped)], **SAME)
    same(field[added], want)
    step = last(field)
    (finding,) = [each for each in found(step) if each.kind == 'averages_inherited']
    assert finding.measured == 45.0 and finding.unit == 'averages'
    assert finding.record_name == mapped and 'through a mapping' in finding.effect
    assert 'not the mapping\'s error' in finding.effect
    assert step['quality'][0]['equivalent_averages'] == 45.0
    assert replay(field, field['Record'], ran(field))['identical']
    # a count a person gives is theirs, and a measured matrix's is its own
    made_by(field, ANNEX, source=mapped, averages='20', **SAME)
    assert 'averages_inherited' not in kinds(last(field))
    made_by(field, ANNEX, source='Field', **SAME)
    assert 'averages_inherited' not in kinds(last(field))


def test_no_count_is_made_up_for_a_field_that_states_none(field):
    field.add('Uncounted', psd_of(FIELD_F, matrix_of(field['Field'], 24), GAUGES, dof=None))
    mapped, views = made_by(field, MAP, **{**MAPPED, 'source': 'Uncounted'})
    assert getattr(field[mapped], 'statistical_dof', None) is None
    assert 'Uncounted does not say how many averages' in str(views)
    with pytest.raises(ProtocolError, match='does not say how many averages'):
        made_by(field, ANNEX, source=mapped, **SAME)


def test_both_marks_survive_both_orders(field):
    field['Field'].source = SIM
    mapped, _views = made_by(field, MAP, **MAPPED)
    mapped_first, _views = made_by(field, ANNEX, source=mapped, **SAME)
    derived, _views = made_by(field, ANNEX, source='Field', coherence_confidence=0.0, **SAME)
    derived_first, _views = made_by(field, MAP, **{**MAPPED, 'source': derived})
    for name in (mapped, mapped_first, derived_first):
        assert field[name].source == SIM
        assert str(field[name].comment[0]).startswith('model prediction')
    assert not str(field[derived].comment[0]).startswith('model prediction')


# ---- choosing points, and the lab test ----------------------------------------------------------

def test_points_are_suggested_with_a_reason_and_nothing_is_applied(field, validate, monkeypatch):
    before, steps = list(field), len(field['Record'].steps)
    views = run(field, CHOOSE, gauges=6, controls=3, **SHAPED)
    wire_views(views, validate)
    rows = {row[0] if isinstance(row, (list, tuple)) else row['label']:
            row[1] if isinstance(row, (list, tuple)) else row['value'] for row in views[0]['rows']}
    gauges, controls = (set(rows[key].split(', ')) for key in ('Field gauges', 'Control points'))
    assert len(gauges) == 6 and len(controls) == 3 and not gauges & controls
    shapes = field['Bar Modes']
    nodes = list(range(1, 37))
    phi = matrix_at(shapes, [f'{n}{a}+' for n in nodes for a in 'XYZ']).values.reshape(36, 3, -1)
    modes = np.where(shapes.frequency < 1.0, 0.0, shapes.frequency)
    want = ftl.choose_gauges_and_controls(phi, 6, 3, modes, mimo._bands(BANDS, 'b'),
                                          ftl.ModeRule(nearest=10))
    assert [gauges, controls] == [{str(nodes[k]) for k in each.points} for each in want]
    assert 'Condition number' in rows['Field gauges, why']
    form = {**MAPPED, 'controls': '', 'count': 3}
    said = mimo.suggest_controls(field, form)
    assert set(said) == {'value', 'reason', 'places', 'see'} and said['see'] == CHOOSE
    assert 'Effective Independence' in said['reason']
    placed = field['Bar']
    row = {int(node): k for k, node in enumerate(placed.node_id)}
    for each in said['places']:
        assert np.allclose(each['xyz'], placed.node_xyz[row[int(each['node'])]])
    assert len(said['value'].split(', ')) == 3
    assert not set(said['value'].split(', ')) & {str(n) for n in NODES}
    assert projects.suggest_controls(projects.OpenProject(field), form) == said
    # what it gives is what the form takes
    made_by(field, MAP, **{**MAPPED, 'controls': said['value']})
    assert set(before) < set(field) and len(field['Record'].steps) == steps + 1
    param = next(p for op in mimo.OPERATIONS if op.id == MAP for p in op.params
                 if p.name == 'controls')
    assert param.suggest == 'project.suggest_controls'
    with pytest.raises(ProtocolError, match='Name the frequency bands first'):
        mimo.suggest_controls(field, {**form, 'bands': ''})


def test_the_points_suggest_may_choose_from_are_named_in_the_form(field, monkeypatch):
    form = {**MAPPED, 'controls': '', 'count': 4}
    free = mimo.suggest_controls(field, form)['value'].split(', ')
    # without the first it would choose, it chooses among the others
    rest = ', '.join(str(n) for n in range(1, 37) if str(n) != free[0])
    said = mimo.suggest_controls(field, {**form, 'candidates': rest})
    assert free[0] not in said['value'].split(', ')
    monkeypatch.setattr(mimo, 'MOST_CANDIDATES', 10)
    with pytest.raises(ProtocolError, match='Nodes Suggest may choose from') as error:
        mimo.suggest_controls(field, form)
    assert 'Suggest Gauges and Controls' in str(error.value)
    few = ', '.join(free + [n for n in map(str, range(1, 37)) if n not in free][:4])
    assert mimo.suggest_controls(field, {**form, 'candidates': few})['value']


def test_the_points_chosen_are_placed_on_the_article_and_the_terms_explained(field, validate):
    views = run(field, CHOOSE, gauges=6, controls=3, **SHAPED)
    wire_views(views, validate)
    rows = next(view for view in views if view['title'] == 'Points suggested')['rows']
    placed = field['Bar']
    at = {int(node): k for k, node in enumerate(placed.node_id)}
    assert [row[0] for row in rows] == ['Gauge'] * 6 + ['Control'] * 3
    for row in rows:
        assert np.allclose([float(each) for each in row[2:5]], placed.node_xyz[at[int(row[1])]],
                           rtol=1e-3, atol=1e-6)
    (picture,) = [view for view in views if view['view'] == 'shape3d']
    assert [len(each['xyz']) for each in picture['points'][-2:]] == [6, 3]
    words = str(views[0]['rows'])
    assert 'drops, one at a time' in words and '1 is best' in words


def test_every_matrix_of_the_event_is_mapped_at_once_with_the_verdict_first(field, validate):
    field.add('Second', copy.deepcopy(field['Field']))
    field['Second'].ordinate = field['Second'].ordinate * 4.0
    before = set(field)
    views = run(field, MAP, derivation='Record', more='Second', **MAPPED)
    wire_views(views, validate)
    step = last(field)
    made = [each['name'] for each in step['produced']]
    assert set(made) == set(field) - before and len(made) == 2
    first, second = (matrix_of(field[name], 6) for name in made)
    assert np.allclose(second, 4.0 * first), 'each by itself'
    assert [each['name'] for each in step['reads']][:2] == ['Field', 'Second']
    from hertzforge.core.derivation import made_from
    assert [made_from(step, k)[0] for k in range(2)] == ['Field', 'Second']
    assert [entry['record'] for entry in step['quality'] if 'limit' in entry] == ['Field', 'Second']
    assert views[0]['view'] == 'reading'
    assert [row['label'] for row in views[0]['rows'][:2]] == ['Field', 'Second']
    assert views[0]['rows'][0]['value'].startswith('Used to 3000 Hz')
    drawn = [view['view'] for view in views]
    assert drawn.index('spectrum') > drawn.index('table')
    assert replay(field, field['Record'], ran(field))['identical']
    # as one alone gives
    alone, _views = made_by(field, MAP, **MAPPED)
    assert np.allclose(matrix_of(field[alone], 6), first)


def test_one_matrix_that_cannot_be_mapped_maps_none(field):
    rng = np.random.default_rng(1)
    bad = copy.deepcopy(field['Field'])
    bad.ordinate = bad.ordinate * np.repeat(rng.uniform(0.01, 100.0, len(GAUGES) ** 2), 1)[:, None]
    field.add('Bad One', bad)
    before, steps = list(field), len(field['Record'].steps)
    with pytest.raises(ProtocolError, match='Bad One: .*No matrix was mapped'):
        run(field, MAP, derivation='Record', more='Bad One', **MAPPED)
    assert list(field) == before and len(field['Record'].steps) == steps


@pytest.fixture
def lab(field):
    """The same bar in the lab under the forces the field had, one drive each."""
    shapes, rows = field['Bar Modes'], [*GAUGES, *CONTROLS]
    n = len(FORCES)
    h = shapes.synthesize_frf(FIELD_F, [a for a in rows for _b in FORCES],
                              [b for _a in rows for b in FORCES], power=2)
    h = np.asarray(h)
    h = h.T if h.shape[0] != FIELD_F.size else h
    field.add('Bar FRFs', frfs_of(FIELD_F, h.reshape(FIELD_F.size, len(rows), n) / G, rows,
                                  FORCES))
    field.add('Target', psd_of(FIELD_F, response(shapes, CONTROLS), CONTROLS))
    return field


GIVEN = {'target': 'Target', 'frfs': 'Bar FRFs', 'field': 'Field'}


def table_of(views, title):
    return next(view for view in views if view['title'].startswith(title))


def test_the_lab_test_is_previewed_by_all_four_methods(lab, validate):
    before = list(lab)
    views = run(lab, PREVIEW, **GIVEN)
    wire_views(views, validate)
    assert list(lab) == before and not lab['Record'].steps
    assert len(table_of(views, 'Methods')['rows']) == 4
    assert len(table_of(views, 'Drives')['rows']) == 4 * len(FORCES), 'a drive a line, with units'
    rows = table_of(views, 'Error by gauge')['rows']
    assert len(rows) == 4 * (len(CONTROLS) + len(GAUGES))
    h = lab['Bar FRFs'].ordinate.reshape(30, 6, FIELD_F.size).transpose(2, 0, 1) / G
    asd = np.full((FIELD_F.size, 30), np.nan)
    asd[:, :24] = np.real(np.einsum('kii->ki', matrix_of(lab['Field'], 24)))
    for method in ftl.METHODS:
        want = ftl.preview_lab_test(FIELD_F, h, matrix_of(lab['Target'], 6), list(range(24, 30)),
                                    method, field=asd, gauges=[*GAUGES, *CONTROLS],
                                    drives=FORCES)
        name = mimo.METHOD_NAMES[method]
        own = [row for row in rows if row[0] == name and row[2] == 'Not controlled']
        assert [row[3] for row in own] == [mimo._db(e['rms_db']) for e in want.gauge_error.rows()]
        drives = [row for row in table_of(views, 'Drives')['rows'] if row[0] == name]
        assert [row[1:3] for row in drives] == [
            [d, f'{r:.3g} N'] for d, r in zip(FORCES, want.drive_rms, strict=True)]
    # the field's own forces give the field's own motion, cross terms the right way round
    exact = [row for row in rows if row[0] == 'Pseudo-inverse']
    assert max(float(row[3]) for row in exact) < 0.05


def test_the_lab_test_in_stress_is_the_fields_under_the_fields_forces(lab, validate):
    given = dict(method='pseudo_inverse', shapes='Bar Modes', stress='Bar Stress', **GIVEN)
    views = run(lab, PREVIEW, **given)
    wire_views(views, validate)
    rows = table_of(views, 'Stress by Pseudo-inverse')['rows']
    assert len(rows) == mimo.MOST_STRESSED and float(rows[0][1]) > 0
    assert max(abs(float(row[3])) for row in rows) < 0.05
    with pytest.raises(ProtocolError, match='needs the mode shapes and the stress shapes both'):
        run(lab, PREVIEW, stress='Bar Stress', **GIVEN)
    few = GAUGES[:6]
    lab.add('Few', psd_of(FIELD_F, response(lab['Bar Modes'], few), few))
    with pytest.raises(ProtocolError, match='do not tell the 12 modes'):
        run(lab, PREVIEW, **{**given, 'field': 'Few'})


def test_a_preview_says_when_a_source_is_simulated(lab):
    said = json.dumps([view.get('rows') for view in run(lab, PREVIEW, **GIVEN)], default=str)
    assert 'SIMULATED' not in said
    lab['Bar FRFs'].source = SIM
    views = run(lab, PREVIEW, **GIVEN)
    assert any('SIMULATED' in str(view.get('rows')) for view in views)


# ---- who may, and where -----------------------------------------------------------------------

def test_an_agent_may_draft_and_look_and_no_more():
    levels = {op.id: agent_levels.OPERATIONS[op.id] for op in mimo.OPERATIONS}
    drafts = {ANNEX, LIMIT, LEVELS, TABLE, MAP}
    assert {op for op, level in levels.items() if level == agent_levels.PLAN} == drafts
    assert {op for op, level in levels.items() if level == agent_levels.OBSERVE} \
        == {CHOOSE, PREVIEW}
    assert levels[WRITE] == agent_levels.PREPARE
    assert agent_levels.METHODS['project.suggest_controls'] == agent_levels.OBSERVE
    for op in drafts:
        with pytest.raises(ProtocolError):
            agent_levels.admit(agent_levels.OBSERVE, 'helper', 'op.run', {'op': op}, True)
        agent_levels.admit(agent_levels.PLAN, 'helper', 'op.run', {'op': op}, True)
    with pytest.raises(ProtocolError):
        agent_levels.admit(agent_levels.PLAN, 'helper', 'op.run', {'op': WRITE}, True)


def test_an_agents_values_are_the_agents_and_it_cannot_lift_the_cap(project):
    made_by(project, ANNEX, 'helper', source='Run 1', **SAME)
    assert last(project)['chosen']['exponent']['by'] == 'agent'
    with pytest.raises(ProtocolError, match='person\'s acceptance'):
        made_by(project, ANNEX, 'helper', source='Run 1', lift_cap=True, **SAME)
    with pytest.raises(ProtocolError, match='person\'s alone'):
        run(project, ACCEPT, 'helper', derivation='Record', by='A. Person', text='Fine.',
            finding=mimo.cap_acceptance(['Run 1']))


def test_each_is_offered_at_its_stage():
    # a field matrix is mapped, then a reference is derived from what it became
    assert env.STAGES.index('reduce') + 1 == env.STAGES.index('combine')
    for stage, ops in (('reduce', (MAP,)), ('combine', (ANNEX, LIMIT, LEVELS)),
                       ('shape', (TABLE,)), ('check_issue', (CHOOSE, PREVIEW, WRITE))):
        for op in ops:
            assert op in env.offered_at(stage, 'random')
            assert op in env.offered_at(stage, 'random_and_tones')
            assert op not in env.offered_at(stage, 'shock')


def test_a_preview_shows_every_source_and_adds_nothing(project, monkeypatch):
    call = request(project, monkeypatch)
    before, steps = list(project), len(project['Record'].steps)
    out = call({'op': ANNEX, 'preview': True, 'params': {
        'source': 'Run 1', 'more': 'Run 2', 'derivation': 'Record', **SAME}})
    assert any('levels' in view['title'] for view in out['views'])
    assert list(project) == before and len(project['Record'].steps) == steps


def test_a_preview_of_the_damage_weighted_sum_reads_the_events_exposures(project, monkeypatch):
    call = request(project, monkeypatch)
    out = call({'op': ANNEX, 'preview': True, 'params': {
        'source': 'Run 1', 'more': 'Run 2', 'derivation': 'Record',
        'combine_by': 'damage_weighted', **SAME}})
    assert 'Cruise 60 s (the average of Run 1, Run 2)' in json.dumps(out, default=str)


def test_two_matrices_picked_fill_the_form(project):
    state = projects.OpenProject(project)
    out = projects.actions(state, {'objects': ['Run 1', 'Run 2'], 'records': {}, 'part': None})
    row = next(r for r in out['table']['rows'] if r['id'] == ANNEX)
    assert row['fill'] == {'source': 'Run 1', 'more': 'Run 2', 'derivation': ''}


# ---- tailoring to an article on several shakers ---------------------------------------------


def tailored_to_shakers(p):
    """The mapped matrix tailored to an article whose six controls each follow one drive."""
    from hertzforge.core import article_model as am

    if 'Article' not in p:
        f = FIELD_F
        eye = np.broadcast_to(np.eye(6, dtype=complex), (f.size, 6, 6)).copy()
        gauges = [{'node': c[:-2], 'direction': c[-2:], 'role': 'control'} for c in CONTROLS]
        p.add('Article', am.simulated(f, eye, gauges, [
            {'node': str(900 + k), 'direction': 'Z+'} for k in range(6)],
            resonances=[(500.0, 0.02)], name='Bar',
            station={'voltage_peak_v': 1e9, 'voltage_rms_v': 1e9}))
    views = run(p, 'project.tailor_specification', derivation='Record', article_model='Article')
    return next(view for view in views if view['title'].startswith(('Tailored', 'Not tailored')))


def test_a_tailoring_says_whether_its_control_points_are_mapped_from_what_is_there(field):
    made_by(field, MAP, **MAPPED)
    view = tailored_to_shakers(field)
    assert 'are now' in str(view) and 'not mapped again' not in str(view)
    assert [s['operation'] for s in field['Record'].steps].count(MAP) == 1


def test_a_tailoring_maps_the_field_again_where_the_shapes_changed(field):
    first, _ = made_by(field, MAP, **MAPPED)
    mapped = field[first].ordinate.copy()
    field.rename('Field', 'Flight Field')
    changed = field['Flight Field']
    changed.ordinate = changed.ordinate * 2.0
    view = tailored_to_shakers(field)
    steps = field['Record'].steps
    again = [s for s in steps if s['operation'] == MAP]
    # done again in the place of the first, which the record keeps
    assert len(again) == 1 and len(field['Record'].history) == 1
    made = again[0]['produced'][0]['name']
    assert np.allclose(field[made].ordinate, 2.0 * mapped)
    assert made in str(view) and 'was not made from it' in str(view)


# ---- the sheet of what each of them made --------------------------------------------------------


def issued_sheet(p, added):
    """The entries of the sheet of a reference made here, once it is issued."""
    from hertzforge.report import derivation as told

    accept_no_check(p)
    p.issue_derivation('Record', 'A. Person', specification=added)
    return dict(told.sheet(p['Record'], p['Life'], p)['facts'])


@pytest.mark.parametrize(('op', 'given', 'first'), [
    (ANNEX, SAME, "The records' weighted average, no statistic"),
    (LIMIT, {'statistic': 'envelope'}, 'Envelope'),
    (LIMIT, {'statistic': 'tolerance', 'coverage': 0.9, 'confidence': 0.5},
     'Tolerance limit 90 / 50')])
def test_the_sheet_names_the_method_that_combined_the_records(project, op, given, first):
    added, _views = made_by(project, op, source='Run 1', more='Run 2', **given)
    said = issued_sheet(project, added)
    assert said['Statistic'].startswith(first), said['Statistic']
    assert said['Between channels'].startswith('3 of the 3 pairs of 3 channels')


def test_the_sheet_of_a_field_mapped_to_six_controls_is_one_page(field, tmp_path):
    from test_derivation_report import pages

    from hertzforge.core.report import Report
    from hertzforge.record import RecordError, find_chrome
    from hertzforge.report import derivation as told

    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    mapped, _views = made_by(field, MAP, **MAPPED)
    added, _views = made_by(field, ANNEX, source=mapped, averages='400', **SAME)
    said = issued_sheet(field, added)
    assert said['Between channels'].startswith('15 of the 15 pairs of 6 channels')
    blocks = told.derivation_blocks(field)
    after = next(k for k, block in enumerate(blocks)
                 if block.get('text', '').startswith('## Derivation of'))
    field.add('Printed', Report('Before', [
        {'kind': 'text', 'text': 'Before.'}, *blocks[:after],
        {'kind': 'text', 'text': 'After.', 'new_page': True}], marking='MARKED'))
    with open(field.export_report_pdf('Printed', str(tmp_path / 'sheet.pdf')), 'rb') as file:
        assert pages(file.read()) == 3


def test_the_time_in_service_is_the_events_where_none_is_typed():
    from .specify_states import ask, request

    project, params = request('derive_reference_matrix')
    del params['service_seconds']
    assert ask(project, 'derive_reference_matrix', **params).kind == 'ok'
    step = project['Record'].steps[-1]
    assert step['params']['service_seconds'] == 600.0            # Cruise, 60 s ten times
    assert step['chosen']['service_seconds']['by'] == 'default'
    said = ' '.join(note for entry in step['quality'] for note in entry.get('notes', ()))
    assert 'Time in service: 10 min, that of Cruise in the environment' in said
    project, params = request('derive_reference_matrix')
    answer = ask(project, 'derive_reference_matrix',
                 **{**params, 'service_seconds': 0.0, 'derivation': ''})
    assert answer.kind == 'refused' and 'the environment records none' in answer.said


def test_a_reference_is_hermitian_to_the_last_digit(table):
    added, _views = made_by(table, TABLE, states='6dof', **FIT)
    held = table[added].ordinate.reshape(6, 6, -1)
    np.testing.assert_array_equal(held, held.swapaxes(0, 1).conj())


def test_a_reference_in_the_motions_of_a_table_is_pointed_to_its_folder(table):
    added, _views = made_by(table, TABLE, states='6dof', **FIT)
    with pytest.raises(seeds.SeedRefused, match='Write Reference Folder'):
        seeds.seed(table, added, 'mimo_random')


def test_a_level_of_zero_is_refused_before_a_person_is_asked_to_accept_anything(project):
    """It asked for an acceptance that no drives can give the levels, and then refused them."""
    h = some_frfs(3, 3)
    levels = np.einsum('kij,j->ki', np.abs(h) ** 2, [1.0, 2.0, 0.5])
    levels[3, 1] = 0.0
    levels_and_frfs(project, h, levels, ['101Z+', '102Z+', '103Z+'])
    for unmet in ('approximate', 'none'):
        with pytest.raises(ProtocolError, match='a level above zero at every line'):
            made_by(project, LEVELS, source='Levels', frfs='Lab FRFs', cross='minimum_drive',
                    unmet=unmet)


@pytest.mark.parametrize('op, given', [
    (ANNEX, SAME), (ANNEX, {**SAME, 'combine_by': 'damage_weighted'}), (LIMIT, {})])
def test_a_reference_says_how_far_it_is_and_a_cancel_leaves_nothing(project, monkeypatch, op,
                                                                    given):
    def asked(report):
        monkeypatch.setattr(mimo, 'ticker', lambda count: _counting(report, count))
        return made_by(project, op, source='Run 1', more='Run 2', **given)

    def _counting(report, count):
        bar = Ticker(report, interval=0.0)
        bar.add(count)
        return bar

    told = []
    asked(lambda done, total: told.append((done, total)))
    # a record at a time, the coherence, the cross terms, the levels, and each hash of the step
    assert len({done for done, _total in told}) >= 12
    assert told[-1][0] == told[-1][1] and told == sorted(told)
    kept, steps = set(project), len(project['Record'].steps)

    for at in (1, 5, 9, told[-1][0]):
        def stop(done, _total, at=at):
            if done >= at:
                raise Cancelled
        with pytest.raises(Cancelled):
            asked(stop)
        assert (set(project), len(project['Record'].steps)) == (kept, steps)


def test_a_picture_of_a_six_motion_reference_has_every_pair(table, validate):
    """The rotations share no unit with the accelerations, and a plot leaves the smaller group
    out: a grid asks for every pair, each curve with its own unit, in the units shown."""
    from hertzforge.service import display_units
    from hertzforge.service.show import show

    added, _views = made_by(table, TABLE, states='6dof', **FIT)
    asked = {'flat': True, 'every_pair': True, 'limits': False}
    for component in ('magnitude', 'phase'):
        (view,) = show(table, [added], {}, None, {**asked, 'component': component})['views']
        assert len(view['series']) == 36
    (view,) = show(table, [added], {}, None, asked)['views']
    held = {each['name']: np.array(each['y']) for each in view['series']}
    display_units.convert([view], 'm-kg-N-s (g)')
    wire_views([view], validate)
    assert view['y']['unit'] is None
    unit = {each['name']: each['unit'] for each in view['series']}
    assert unit['X+/X+'] == 'g²/Hz' and unit['RZ+/RZ+'] == '(rad/s²)²/Hz'
    shown = {each['name']: each['y'] for each in view['series']}
    np.testing.assert_allclose(shown['X+/X+'], held['X+/X+'] / G ** 2)
    np.testing.assert_allclose(shown['RZ+/RZ+'], held['RZ+/RZ+'])
