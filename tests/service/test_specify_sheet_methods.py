"""How a level was found, in the words of the issued sheet and of the derivation report, for every
way the operations offer. The ways are walked from the served table, so one that is added has to
be given its words here and in `report.derivation`."""

from __future__ import annotations

import itertools

import numpy as np
import pytest
from issue_checks import accept_no_check
from test_derivation_report import STATED, rows_of, several

from hertzforge import Project
from hertzforge.core.mission import MARGINS, ORDER_WORDS
from hertzforge.report import derivation as told
from hertzforge.service.ops_environment import STAGE_OPERATIONS
from hertzforge.service.server import OPERATIONS

from . import test_specify_random as random_ops
from .test_specify_mimo import ANNEX, SAME, issued_sheet, made_by, project  # noqa: F401 (a fixture)

AVERAGE = "The records' weighted average, no statistic"
SUMMED = ('A damage-weighted sum over the events, each scaled by its share of the life at a fatigue '
          'exponent of 7.5; no statistical limit')
#: what the sheet says first of each way a step may record, by the param that says it
WORDS = {
    'statistic': {
        'tolerance': 'Tolerance limit 95 / 50', 'envelope': 'Envelope',
        'distribution_free': 'Distribution-free limit 95 / 50', 'mean_k': 'Mean plus k sigma, k 2',
        'mean_db': 'Mean plus a margin of 3 dB', 'mean': 'Mean',
        'P95/50': 'P95/50, maximum expected environment', 'P99/90': 'P99/90, qualification level',
        'P99/50': 'P99/50, program convention'},
    'combine_by': {'annex': AVERAGE, 'damage_weighted': SUMMED},
    'project.life_damage': {
        'series': 'The sum of the damage of the events, no statistic',
        'alternatives': ('The envelope of the damage of the events, of which any one happens, no '
                         'statistic')},
    'project.damage_test': {
        'series': ('The spectrum that does the summed damage of the events in the time on test, no '
                   'statistic'),
        'alternatives': ('The spectrum that does the enveloped damage of the events, of which any '
                         'one happens, in the time on test, no statistic')}}
#: which param of its form says how, where `method` chooses between two
BY_METHOD = {'annex': 'combine_by', 'limit_rebuild': 'statistic'}
HOW = ('statistic', 'combine_by', 'together', 'method')
#: the other choices of the operations that combine records, none of which is how they become a level
NOT_HOW = {
    'rms': 'what the breakpoints keep of the limit',
    'band_rule': 'how the breakpoints are held to a limit of bands', 'quantity': 'which records are read',
    'repair': 'the cross terms', 'cross': 'the cross terms', 'unmet': 'the cross terms',
    'limits': 'which records one limit is over', 'amplitude': 'a unit',
    'per_octave': 'the lines', 'floor': 'a floor under the limit',
    'low_level_origin': 'where a run read for its cross terms came from',
    'level_at': 'which control has which level', 'tracked': 'how one record is read', 'rotations': 'a unit', 'states': 'which motions',
    'form': 'how the damage is inverted', 'span': 'which lines',
    # Derive Single-Axis Specifications takes each record alone; its levels are combined after it
    'way': 'how an axis is taken from one matrix', 'history_way': 'how it is taken from one history',
    'cross_axis': 'how the motion along the other axes is held in the test',
    **{f'state_{each}': 'which motions' for each in ('x', 'y', 'z', 'rx', 'ry', 'rz')}}
COMBINING = {each.op for stage, offers in STAGE_OPERATIONS.items() if stage == 'combine'
             for each in offers} | {'project.derive_table_reference', 'project.damage_test'}


def choices(op):
    return {param.name: [each.value for each in param.options] for param in op.params
            if param.type == 'enum' and not param.options_from}


def ways():
    """Every way each states, but for a choice not made, which is no way."""
    for op in OPERATIONS:
        if op.id in COMBINING and op.id != 'project.add_derivation_step':
            held = {name: options for name, options in choices(op).items() if name in HOW}
            for values in itertools.product(*held.values()):
                if held and dict(zip(held, values, strict=True)).get('combine_by') != '':
                    yield op.id, dict(zip(held, values, strict=True))


def expected(op, way):
    if 'together' in way:
        return WORDS[op][way['together']]
    by = BY_METHOD[way['method']] if 'method' in way else next(iter(way))
    return WORDS[by][way[by]]


def test_every_choice_of_an_operation_that_combines_is_known():
    unknown = {(op.id, name) for op in OPERATIONS if op.id in COMBINING for name in choices(op)
               if op.id != 'project.add_derivation_step' and name not in (*HOW, *NOT_HOW)}
    assert not unknown, 'say whether it is how the records become a level'
    assert len(list(ways())) > 30


@pytest.mark.parametrize(('op', 'way'), ways(), ids=lambda each: (
    each if isinstance(each, str) else '-'.join(each.values())))
def test_the_sheet_and_the_report_say_the_way_used(op, way, monkeypatch):
    held = []
    content = told.content
    monkeypatch.setattr(told, 'content', lambda *args: held.append(content(*args)) or held[-1])
    first = expected(op, way)
    said = rows_of(op, {**STATED, 'exponent': 7.5, **way}, several())['Statistic']
    assert said.startswith(first), said
    assert ('average' in said) == (first == AVERAGE)
    report = '\n'.join(block['text'] for block in told.blocks_from(held[0], 'Record'))
    (section,) = [part for part in report.split('### ') if part.startswith('Settings')]
    by = ('together' if 'together' in way
          else BY_METHOD[way['method']] if 'method' in way else next(iter(way)))
    # by the words of the form
    form = {param.name: param for each in OPERATIONS if each.id == op for param in each.params}
    chosen = next(each.label for each in form[by].options if each.value == way[by])
    assert f'| {form[by].label} | {chosen} |' in section
    assert (f'| {form["statistic"].label} |' in section if 'statistic' in form else False) == (
        by == 'statistic')
    # the settings read, one of which may be an average by its own name in the form
    assert 'average' not in section.replace(chosen, '')


@pytest.mark.parametrize('given', [{}, {'combine_by': 'a_new_way'}])
def test_a_way_with_no_words_is_not_called_an_average(given):
    said = rows_of(ANNEX, given, several())['Statistic']
    assert 'average' not in said
    assert ('`a_new_way`' in said) if given else ('not recorded' in said)


def test_the_sheet_of_a_damage_weighted_sum_says_so(project):  # noqa: F811
    """Its level is over the average of the records, which the sheet once called it."""
    given = {'source': 'Run 1', 'more': 'Run 2', 'events': 'Cruise: 60; Dash: 60', **SAME}
    average, _views = made_by(project, ANNEX, **given, combine_by='annex')
    level = [np.real(project[average].ordinate[0]).copy()]
    # the same work another way takes the place of the first
    added, _views = made_by(project, ANNEX, **given, combine_by='damage_weighted')
    level.append(np.real(project[added].ordinate[0]))
    assert np.all(level[1] > level[0])
    said = issued_sheet(project, added)['Statistic']
    exponent = f'{SAME["exponent"]:g}'
    assert said.startswith(SUMMED.replace('7.5', exponent)), said
    assert 'average' not in said and 'Damage-Weighted Sum of the Records' in said


# ---- the order of a margin and a workmanship floor, and what became of the table's own floor ----

APPLIED = "the table's minimum workmanship floor was applied"
NOT_APPLIED = "the table's minimum workmanship floor was not applied"
OWN = {'floor': 'free', 'levels': '0.02 kHz: 0.01 g^2/Hz\n2000: 0.01', 'unit': 'g2',
       'reason': 'House rule'}
#: the steps after Shape Profile, a margin's preset or a floor each; what is said of the table's
#: floor ('' where the margin is from no table); the order, and whether a person stated it
ORDERS = {
    'protoflight, its floor': (['nasa_protoflight', 'nasa_heavy'], APPLIED, 'margin_first', False),
    'qualification, its floor': (
        ['nasa_qualification', 'nasa_heavy'], APPLIED, 'floor_first', False),
    'its floor, qualification': (
        ['nasa_component', 'nasa_qualification'], APPLIED, 'floor_first', False),
    "protoflight, another document's floor": (
        ['nasa_protoflight', ('gsfc_heavy', 'margin_first')],
        f'{NOT_APPLIED}, and the floor applied was `gsfc_heavy`', 'margin_first', True),
    'qualification of a table whose floor is not offered': (
        ['smc_qualification', ('nasa_heavy', 'floor_first')],
        f'{NOT_APPLIED}, and the floor applied was `nasa_heavy`', 'floor_first', True),
    'protoflight, an own floor': (
        ['nasa_protoflight', 'free'], f'{NOT_APPLIED}, and the floor applied was an own floor',
        'margin_first', False),
    "SMC's qualification, its floor": (
        ['smc_qualification', 'smc_unit'], APPLIED, 'floor_first', False),
    "SMC's protoqualification, its floor": (
        ['smc_protoqualification', 'smc_unit'], APPLIED, 'floor_first', False),
    "GSFC's qualification, its floor": (
        ['gsfc_qualification', 'gsfc_heavy'], APPLIED, 'margin_first', False),
    "GSFC's protoflight, its floor": (
        ['gsfc_protoflight', 'gsfc_heavy'], APPLIED, 'margin_first', False),
    'an own margin, a floor': (
        ['free', ('nasa_heavy', 'floor_first')], '', 'floor_first', True),
    'acceptance, its floor': (['nasa_acceptance', 'nasa_heavy'], APPLIED, '', False),
    'protoflight alone': (['nasa_protoflight'], NOT_APPLIED, '', False),
    'a floor alone': (['nasa_heavy'], '', '', False)}


def with_margin_and_floor(steps):
    """An issued profile that these steps led to, beside one that did not lead to it."""
    p = Project('Service')
    random_ops.run(p, 'project.new_environment', name='Life')
    random_ops.run(p, 'project.add_environment_event', event='Cruise', kind='random',
                   duration_s=60.0)
    for name, rms in (('Flight 1', 1e-3), ('Flight 2', 2e-3)):
        p.add(name, random_ops.spectra(rms, seed=1))
        random_ops.run(p, 'project.add_environment_source', event='Cruise', source=name,
                       source_class='field')
    random_ops.run(p, 'project.start_derivation', event='Cruise', name='Record')
    name, _views = random_ops.shaped(p)
    aside, _views = random_ops.make(p, random_ops.FLOOR, specification=name, derivation='Record',
                                    **OWN)
    random_ops.make(p, random_ops.MARGIN, specification=aside, preset='nasa_qualification',
                    derivation='Record')
    for each in steps:
        each, order = each if isinstance(each, tuple) else (each, '')
        margin = each in MARGINS or (each == 'free' and steps[0] == 'free')
        given = {'preset': each, **({'margin_db': 2.0, 'reason': 'House rule'}
                                    if each == 'free' else {})} if margin else (
            OWN if each == 'free' else {'floor': each})
        made, _views = random_ops.make(
            p, random_ops.MARGIN if margin else random_ops.FLOOR, specification=name,
            derivation='Record', order=order, **given)
        name = made or name
    # a floor done again takes the place of the first, and stands before the margin added to it
    accept_no_check(p)
    p.issue_derivation('Record', 'A. Person', specification=name,
                       earlier=p['Record'].steps[-1]['produced'][0]['name'] != name)
    return dict(told.sheet(p['Record'], p['Life'], p)['facts'])['Margin']


def test_every_margin_a_table_gives_an_order_for_is_in_the_table():
    from hertzforge.core.mission import MARGIN_ORDERS

    asked = {(steps[0], order) for steps, _said, order, stated in ORDERS.values() if not stated}
    assert {(name, each.order) for name, each in MARGIN_ORDERS.items()} <= asked


@pytest.mark.parametrize('case', ORDERS)
def test_the_sheet_says_the_order_and_the_floor_the_steps_recorded(case):
    steps, floor, order, stated = ORDERS[case]
    said = with_margin_and_floor(steps)
    if floor:
        assert f'; {floor}' in said, said
    assert ('minimum workmanship' in said) == bool(floor)
    assert (NOT_APPLIED in said) == floor.startswith(NOT_APPLIED)
    assert said.count('Order: ') == bool(order), said
    if order:
        ends = f'Order: {ORDER_WORDS[order]}' + ', stated by a person' * stated
        assert said.endswith(ends), said


def test_the_sheet_of_a_synthesis_over_limits_names_the_limit_beneath_it():
    """The levels that went into it were P95/50 limits, each its own statistic."""
    steps = [
        {'step': 1, 'operation': 'project.combine_sources', 'made': ['Limit'], 'read': ['Run'],
         'params': {'statistic': 'P95/50'}},
        {'step': 2, 'operation': 'project.damage_test', 'made': ['Spec'], 'read': ['Limit'],
         'params': {'together': 'series', 'test_duration': 60.0}}]
    held = {'stages': {'combine': steps[:1], 'margin_duration': steps[1:]}, 'presets': [],
            'choices': [], 'defaults': [], 'quality': [], 'matrix': False,
            'title': {'specification': 'Spec'}}
    said = told._statistic(held)
    assert said.startswith(WORDS['project.damage_test']['series']), said
    assert '; over levels found as P95/50, maximum expected environment' in said
    alone = told._statistic({**held, 'stages': {'margin_duration': steps[1:]}})
    assert 'over levels found as' not in alone
