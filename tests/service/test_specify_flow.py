# ruff: noqa: F811 (the walk is a fixture of the end-to-end tests)
"""Run All Stages: a derivation taken as far as the rules go, by the service's own answers.

What it records is held to what a person's walk of the workspace records: each stage's form with
the sources it ticks, its Suggest, and its Apply. Who chose each value and the note differ, and
nothing else may."""

from __future__ import annotations

import copy
import re

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.client import ServiceError
from hertzforge.core.data import SIM
from hertzforge.service import acting, agent_levels
from hertzforge.service.ops_environment import STAGE_OPERATIONS, run_operation
from hertzforge.service.ops_specify_flow import SEQUENCES

from . import test_specify_random as rnd
from .test_specify_end_to_end import (  # noqa: F401
    CLASSES,
    RATE,
    G,
    Walk,
    drops,
    history,
    mission,
    said,
    served,
    shaped_noise,
    tables,
    walk,
    with_tones,
)

FIELD = {'source_class': 'field'}
#: what a step holds that a person's walk and the rules' must share
SAME = ('operation', 'stage', 'params', 'reads', 'quality', 'presets')


def runs(count=2, channels=1, seconds=40.0):
    """Clean records of one level, so that nothing found in them stops a run."""
    p = Project('Runs')
    for k in range(count):
        noise = np.random.default_rng(10 * k).standard_normal((channels, int(seconds * RATE)))
        p.add(f'Run {k + 1}', history(noise * (1.0 + 0.1 * k) * G))
    return p


def steps(walk, name=None):
    """The steps of the walk's derivation as its saved project holds them."""
    path = str(walk.folder / 'steps.hforge')
    walk.client.call('project.save', {'path': path})
    return Project.open(path)[name or walk.record].steps


def kept(held):
    return [{**{key: step.get(key) for key in SAME},
             'produced': [(each['name'], each['sha256']) for each in step['produced']]}
            for step in held]


def suggested(walk, method, **form):
    return walk.client.call(method, {'derivation': walk.record, **form})['value']


def ran(views):
    return [row['Operation'] for row in tables(views)['What it ran']]


def stop(views):
    held = said(views)
    return {key: held[key]['value'] for key in ('Stopped at', 'Why', 'A person supplies')}


def both(walk, project, begin, by_hand):
    """The steps of a person's walk and of the rules' over the same start, and the rules' answer."""
    walk.open(project)
    begin()
    start = str(walk.folder / 'start.hforge')
    walk.client.call('project.save', {'path': start})
    by_hand()
    person = steps(walk)
    walk.objects = walk.names(walk.client.call('project.open', {'path': start})['project'])
    views = walk.look('run_all_stages', derivation=walk.record, keep=True)
    return person, steps(walk), views


def test_random_is_taken_to_its_margin_as_a_person_would_take_it(walk):
    p = runs(3)
    p.add('Model', history(shaped_noise(77), SIM))

    def by_hand():
        made, _views = walk.do('screen_data', source='Run 1', more='Run 2\nRun 3')
        form = {'source': made[0], 'more': '\n'.join(made[1:])}
        made, _views = walk.do('reduce_data', **form,
                               frame_s=suggested(walk, 'project.frame_length', **form))
        limit, _views = walk.do('combine_sources', source=made[0], more='\n'.join(made[1:]),
                                keep=True)
        walk.do('shape_profile', limit=limit, keep=True,
                max_breakpoints=suggested(walk, 'project.suggest_breakpoints', limit=limit))

    person, rules, views = both(walk, p, lambda: walk.begin('random', {
        **{f'Run {k}': FIELD for k in (1, 2, 3)}, 'Model': {'source_class': 'model'}}), by_hand)
    assert kept(rules) == kept(person) and len(rules) == 4
    assert ran(views) == ['project.screen_data', 'project.reduce_data', 'project.combine_sources',
                          'project.shape_profile']
    for step in rules:
        assert {each['by'] for each in step['chosen'].values()} == {'default'}
        assert 'Run All Stages' in step['note']
    assert 'frame length, 1 s: ' in rules[1]['note'] and 'lines' in rules[1]['note'], 'and the reason'
    where = stop(views)
    assert where['Stopped at'] == 'Margin and duration'
    assert 'reason' in where['A person supplies'] and 'Add Margin' in where['A person supplies']
    assert 'Model' in said(views)['Not read']['value'], 'a prediction is left to a person, said'
    sentence = said(views)['Result']['value']
    assert sentence.startswith('Ran 4 steps') and 'Margin and duration' in sentence


def test_shock_is_taken_to_the_tolerance_of_its_shape(walk):
    p, clean = Project('Shock'), drops(False)['Drop B']
    for name in ('Drop B', 'Drop C'):
        p.add(name, copy.deepcopy(clean))
    form = {'source': 'Drop B', 'more': 'Drop C', 'per_octave': '12'}

    def begin():
        walk.begin('shock', {'Drop B': FIELD, 'Drop C': FIELD}, duration_s=0.02, occurrences=3)

    def screen():
        settings = tables(walk.look('suggest_shock_settings', source='Drop B', more='Drop C'))
        grid, = (row['Suggested'] for row in settings['Suggested']
                 if row['Setting'] == 'Frequency grid')
        assert grid == '1/12 octave'
        walk.do('screen_shocks', **form)

    def screened():
        begin()
        screen()
        for row in walk.open_findings('Blocks issue'):
            walk.accept(row['Finding'])

    def by_hand():
        for op in ('reduce_shocks', 'limit_shocks'):
            walk.do(op, **form)

    person, rules, views = both(walk, p, begin, screen)
    assert kept(rules) == kept(person) and len(rules) == 1
    assert {each['by'] for each in rules[0]['chosen'].values()} == {'default'}
    assert 'finer of the two' in rules[0]['note'] and stop(views)['Stopped at'] == 'Screen'

    person, rules, views = both(walk, p, screened, by_hand)
    assert kept(rules) == kept(person) and len(rules) == 3
    # the grid is the one the events were screened at, and still a person's
    assert [step['chosen']['per_octave']['by'] for step in rules] == ['person'] * 3
    assert stop(views)['Stopped at'] == 'Shape'
    assert 'tolerance' in stop(views)['A person supplies']


def test_a_shock_record_that_is_rejected_stops_it_at_the_screen(walk):
    walk.open(drops(False)).begin('shock', {'Drop A': FIELD, 'Drop B': FIELD}, duration_s=0.02)
    views = walk.look('run_all_stages', derivation=walk.record, keep=True)
    assert ran(views) == ['project.screen_shocks']
    assert stop(views)['Stopped at'] == 'Screen'
    waiting = [row['Finding'] for row in walk.open_findings('Blocks issue')]
    assert said(views)['Finding']['value'] == waiting[0]


def tones_by_hand(walk, form, find=True):
    band = suggested(walk, 'project.suggest_tone_band', **form)
    for op in ('find_tones', 'lift_tones')[not find:]:
        floors, _views = walk.do(op, **form, band=band, classes=suggested(
            walk, 'project.suggest_tone_classes', **form, band=band))
    limit, _views = walk.do('combine_sources', source=floors[0], more=floors[1], keep=True)
    shaped, _views = walk.do(
        'shape_profile', limit=limit, keep=True,
        max_breakpoints=suggested(walk, 'project.suggest_breakpoints', limit=limit))
    return walk.do('mixed_specification', floor=shaped, tones=floors[2], narrowbands=floors[3])[0]


def test_tones_are_classed_by_the_evidence_and_taken_to_their_margin(walk):
    def by_hand():
        made, _views = walk.do('screen_data', source='Run 1', more='Run 2')
        tones_by_hand(walk, {'source': made[0], 'more': made[1]})

    person, rules, views = both(walk, with_tones(), lambda: walk.begin(
        'random_and_tones', {'Run 1': FIELD, 'Run 2': FIELD}), by_hand)
    # the classes were a person's in one, and in the other are the software's, which its steps say
    for steps, assumed in ((rules, 1), (person, 0)):
        for step in steps[1:3]:
            found = step['quality'][0]['findings']
            held = [each for each in found if each['kind'] == 'tones_assumed']
            assert len(held) == assumed
            step['quality'][0]['findings'] = [each for each in found if each not in held]
            for each in step['quality'][0]['candidates']:
                assert each.pop('assumed', False) == bool(assumed)
    assert kept(rules) == kept(person) and len(rules) == 6
    assert rules[1]['chosen']['classes']['by'] == 'default' and 'kurtosis' in rules[1]['note']
    assert 'The rules give every tone a class' in rules[1]['note']
    assert 'person decides' not in rules[1]['note']
    assert stop(views)['Stopped at'] == 'Margin and duration'
    assert 'Margin on Tones' in stop(views)['A person supplies']
    assert 'look at each' in stop(views)['A person supplies']


def test_the_rules_take_every_tones_class_or_none(walk):
    """One tone is a sine in one record and a narrow band in the other. The other tone's class
    is plain, and still nothing is taken."""
    p = with_tones()
    t = p['Run 2'].abscissa
    floor = np.random.default_rng(2).standard_normal(t.size) * np.sqrt(1e-2 * RATE / 2)
    p['Run 2'].ordinate[0] = history(floor + sum(
        3.0 * np.sin(2 * np.pi * each * t) for each in (102.0, 406.0))).ordinate[0]
    walk.open(p).begin('random_and_tones', {'Run 1': FIELD, 'Run 2': FIELD})
    views = walk.look('run_all_stages', derivation=walk.record, keep=True)
    assert ran(views) == ['project.screen_data'], 'no step holds a class'
    told = stop(views)
    assert told['Stopped at'] == 'Reduce'
    assert re.findall(r'[\d.]+ Hz', told['Why']) == ['406 Hz']
    assert 'every tone or of none' in told['Why']
    assert '406 Hz' in told['A person supplies'] and 'Find Tones' in told['A person supplies']


def test_a_tone_left_undecided_stops_it_and_a_persons_classes_take_it_on(walk):
    form = {'source': 'Run 1 Screened', 'more': 'Run 2 Screened'}

    def begin(classes):
        walk.begin('random_and_tones', {'Run 1': FIELD, 'Run 2': FIELD})
        walk.do('screen_data', source='Run 1', more='Run 2')
        walk.do('find_tones', classes=classes, **form)

    walk.open(with_tones())
    begin('101: sine; 406: undecided')
    views = walk.look('run_all_stages', derivation=walk.record, keep=True)
    assert not tables(views)['What it ran'] and stop(views)['Stopped at'] == 'Reduce'
    assert said(views)['Finding']['value'].startswith('Tones without a class')

    person, rules, _views = both(walk, with_tones(), lambda: begin(CLASSES),
                                 lambda: tones_by_hand(walk, form, find=False))
    assert kept(rules) == kept(person) and len(rules) == 6
    assert rules[2]['params']['classes'] == CLASSES


def test_the_floors_of_lifted_tones_are_offered_to_combine(walk):
    """The form ticks what the event's sources became, and past Lift Tones that is the floors."""
    walk.open(with_tones()).begin('random_and_tones', {'Run 1': FIELD, 'Run 2': FIELD})
    walk.do('lift_tones', source='Run 1', more='Run 2', classes=CLASSES)
    became = {row['Object']: row['Of'] for row in walk.stages()['What each source became']}
    assert became['Run 1 Floor'] == 'Run 1' and became['Run 2 Floor'] == 'Run 2'


def test_replication_stops_ahead_of_the_issue(walk):
    def by_hand():
        made, _views = walk.do('screen_data', source='Run 1')
        walk.do('replication_reference', source=made,
                taper_s=suggested(walk, 'project.suggest_taper', source=made))

    person, rules, views = both(walk, runs(1), lambda: walk.begin(
        'replication', {'Run 1': FIELD}), by_hand)
    assert kept(rules) == kept(person) and len(rules) == 2
    assert stop(views)['Stopped at'] == 'Check and issue'
    assert 'taper' in rules[1]['note']


def test_replication_of_several_records_asks_which(walk):
    walk.open(runs(2)).begin('replication', {'Run 1': FIELD, 'Run 2': FIELD})
    views = walk.look('run_all_stages', derivation=walk.record, keep=True)
    assert ran(views) == ['project.screen_data']
    assert 'which' in stop(views)['A person supplies']


def test_a_mission_goes_on_from_what_was_reduced_and_names_the_tracks(walk):
    mission(walk)
    limited = walk.look('run_all_stages', derivation=walk.record, keep=True)
    assert stop(limited)['Stopped at'] == 'Screen', 'the bursts of one event, for a person'
    assert not tables(limited)['What it ran']

    p = runs(3)

    def begin():
        for k, event in enumerate(('Climb', 'Cruise')):
            walk.begin('random', {f'Run {j}': FIELD for j in (1, 2, 3)}, event=event,
                       occurrences=5, life=not k, start=bool(k))
        made, _views = walk.do('screen_data', source='Run 1', more='Run 2\nRun 3')
        walk.do('reduce_data', source=made[0], more='\n'.join(made[1:]))

    def by_hand():
        made = [f'Run {k} Screened PSDs' for k in (1, 2, 3)]
        limit, _views = walk.do('combine_sources', source=made[0], more='\n'.join(made[1:]),
                                keep=True)
        walk.do('shape_profile', limit=limit, keep=True,
                max_breakpoints=suggested(walk, 'project.suggest_breakpoints', limit=limit))

    person, rules, views = both(walk, p, begin, by_hand)
    assert kept(rules) == kept(person) and len(ran(views)) == 2
    assert rules[0]['chosen'] == person[0]['chosen'], 'left as they were'
    assert 'Suggest Test Track' in stop(views)['A person supplies']


def test_several_channels_stop_where_one_limit_or_a_matrix_is_chosen(walk):
    def by_hand():
        made, _views = walk.do('screen_data', source='Run 1', more='Run 2')
        form = {'source': made[0], 'more': made[1]}
        walk.do('reduce_data', **form, frame_s=suggested(walk, 'project.frame_length', **form))

    person, rules, views = both(walk, runs(2, channels=3), lambda: walk.begin(
        'random', {'Run 1': FIELD, 'Run 2': FIELD}), by_hand)
    assert kept(rules) == kept(person) and len(rules) == 2
    where = stop(views)
    assert where['Stopped at'] == 'Combine'
    assert 'Derive Reference Matrix' in where['A person supplies']
    assert 'Combine Sources' in where['A person supplies']


def test_a_finding_that_blocks_stops_it_and_is_not_accepted(walk):
    p = runs(2)
    # so often that no part is long enough for the frame-by-frame checks
    p['Run 1'].ordinate[0, ::int(RATE / 2)] = np.nan
    walk.open(p).begin('random', {'Run 1': FIELD, 'Run 2': FIELD})
    views = walk.look('run_all_stages', derivation=walk.record, keep=True)
    assert ran(views) == ['project.screen_data']
    blocks = walk.open_findings('Blocks issue')
    assert said(views)['Finding']['value'] == blocks[0]['Shown']
    assert blocks[0]['What clears it'].rstrip('.') in stop(views)['A person supplies']
    # asked again, it stops where it was and records nothing
    again = walk.look('run_all_stages', derivation=walk.record, keep=True)
    assert not tables(again)['What it ran'] and len(steps(walk)) == 1
    assert walk.open_findings('Blocks issue') == blocks
    # settled, it goes on
    walk.do('apply_finding_action', data='Run 1 Screened',
            findings=','.join(row['Number'] for row in blocks), action='keep')
    views = walk.look('run_all_stages', derivation=walk.record, keep=True)
    assert ran(views)[0] == 'project.reduce_data'


def test_a_preview_lists_and_changes_nothing(walk):
    walk.open(runs(3)).begin('random', {f'Run {k}': FIELD for k in (1, 2, 3)})
    before = list(walk.objects)
    for given in ({}, {'keep': False}):
        views = walk.look('run_all_stages', derivation=walk.record, **given)
        listed = tables(views)['What it would run']
        assert [row['Operation'] for row in listed] == [op for _stage, op in SEQUENCES['random']]
        assert listed[0]['Stage'] == 'Screen'
        assert said(views)['Result']['value'].startswith('Nothing was run')
        assert stop(views)['Stopped at'] == 'Margin and duration'
    assert walk.objects == before and not steps(walk)


def test_it_ends_at_an_issue_and_makes_none(walk):
    walk.open(runs(3)).begin('random', {f'Run {k}': FIELD for k in (1, 2, 3)})
    walk.look('run_all_stages', derivation=walk.record, keep=True)
    profile = steps(walk)[-1]['produced'][0]['name']
    made, _views = walk.do('add_margin', specification=profile, preset='nasa_acceptance')
    views = walk.look('run_all_stages', derivation=walk.record, keep=True)
    assert not tables(views)['What it ran']
    assert stop(views)['Stopped at'] in ('Combine', 'Shape', 'Check and issue')
    for row in walk.open_findings():
        walk.accept(row['Finding'])
    views = walk.look('run_all_stages', derivation=walk.record, keep=True)
    assert stop(views)['Stopped at'] == 'Check and issue'
    held = Project.open(str(walk.folder / 'steps.hforge'))[walk.record]
    assert not held.frozen and not held.acceptances
    walk.issue(made)
    with pytest.raises(ServiceError, match='revision A'):
        walk.look('run_all_stages', derivation=walk.record, keep=True)


def test_an_agent_runs_it_at_the_level_of_its_stages_and_is_named():
    level = agent_levels.OPERATIONS['project.run_all_stages']
    for sequence in SEQUENCES.values():
        for stage, op in sequence:
            assert agent_levels.OPERATIONS[op] == level
            assert op in [each.op for each in STAGE_OPERATIONS[stage]]
    project = rnd.project.__wrapped__()
    acting.running_as('helper', run_operation, project, 'project.run_all_stages',
                      {'derivation': 'Record', 'keep': True})
    made = project['Record'].steps
    assert made and all(step['recorded_by']['name'] == 'helper' for step in made)
    assert {each['by'] for step in made for each in step['chosen'].values()} == {'default'}


def test_the_status_suggests_on_what_the_derivation_made(walk):
    """An agent reads the same suggestion the form of the next stage gives a person."""
    walk.open(runs(3)).begin('random', {f'Run {k}': FIELD for k in (1, 2, 3)})
    made, _views = walk.do('screen_data', source='Run 1', more='Run 2\nRun 3')
    made, _views = walk.do('reduce_data', source=made[0], more='\n'.join(made[1:]))
    limit, _views = walk.do('combine_sources', source=made[0], more='\n'.join(made[1:]),
                            keep=True)
    status = walk.client.call('project.derivation_status', {'derivation': walk.record})
    given = next(each for each in status['suggestions']
                 if each['operation'] == 'project.shape_profile')
    assert given['form']['limit'] == limit
    assert given['value'] == suggested(walk, 'project.suggest_breakpoints', limit=limit)


#: what each stage opens on before a step is made, by the kind of event; None is its first operation
OPENS = {
    'random': (None, 'screen_data', 'reduce_data', 'combine_sources', 'shape_profile', 'add_margin',
               'check_feasibility'),
    'random_and_tones': (None, 'screen_data', 'find_tones', 'lift_tones', 'shape_profile',
                         'margin_on_tones', 'check_feasibility'),
    'shock': (None, 'screen_shocks', 'reduce_shocks', 'limit_shocks', 'shape_shock',
              'margin_shock', 'check_feasibility'),
    'replication': (None, 'screen_data', None, None, None, None, 'replication_reference'),
    'sine': (None, 'screen_data', 'track_sweep', 'limit_sines', 'shape_sine', 'margin_sine', 'check_feasibility'),
}


@pytest.mark.parametrize('kind', list(SEQUENCES))
@pytest.mark.parametrize('started', [False, True])
def test_each_stage_opens_on_what_the_rules_run_there(walk, kind, started):
    walk.open(runs(1)).begin(kind, {'Run 1': FIELD}, start=started)
    given = {'derivation': walk.record} if started else {'environment': walk.life, 'event': 'Event'}
    rows = tables(walk.look('derivation_stages', **given))['Stages']
    assert [row['Opens on'].removeprefix('project.') or None for row in rows] == list(OPENS[kind])
    assert all(row['Opens on'] in ['', *row['Operations'].split(', ')] for row in rows)


def test_a_stage_opens_on_the_operation_still_to_run(walk):
    walk.open(runs(2)).begin('random', {f'Run {k}': FIELD for k in (1, 2)})
    made, _views = walk.do('screen_data', source='Run 1', more='Run 2')
    made, _views = walk.do('reduce_data', source=made[0], more=made[1])
    walk.do('combine_sources', source=made[0], more=made[1], keep=True)
    status = walk.client.call('project.derivation_status', {'derivation': walk.record})
    at = {each['stage']: each['opens_on'] for each in status['stages']}
    assert at['reduce'] == 'project.reduce_data', 'the step done there is the one done again'
    assert at['shape'] == 'project.shape_profile'
    assert at['sources'] is None


def test_of_two_operations_at_a_stage_it_opens_on_the_one_not_done(walk):
    walk.open(with_tones()).begin('random_and_tones', {'Run 1': FIELD, 'Run 2': FIELD})
    made, _views = walk.do('screen_data', source='Run 1', more='Run 2')
    mixed = tones_by_hand(walk, {'source': made[0], 'more': made[1]})
    at = {row['Stage']: row['Opens on'] for row in walk.stages()['Stages']}
    assert at['Margin and duration'] == 'project.margin_on_tones'
    walk.do('margin_on_tones', floor=mixed if isinstance(mixed, str) else mixed[0])
    at = {row['Stage']: row['Opens on'] for row in walk.stages()['Stages']}
    assert at['Margin and duration'] == 'project.scale_specification'
