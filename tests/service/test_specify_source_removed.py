"""A source removed from an event whose derivation has run: Bring Up to Date runs the steps on the
sources the event has now, says which left, and gives what a fresh derivation of them gives."""

from __future__ import annotations

import copy
import json

import numpy as np
import pytest

from hertzforge.core.derivation import what_stands
from hertzforge.core.environment import content_hash

from .specify_requests import done, lived, recording, request, words
from .test_specify_bring_up import stands

ORDER = ('screen_data', 'reduce_data', 'combine_sources', 'shape_profile', 'add_margin')


def noise(seed, level=1.0):
    return recording(level * np.random.default_rng(seed).standard_normal((1, 12000)), rate=4096.0)


def last(project):
    return [entry['name'] for entry in project['R'].steps[-1]['produced']]


def derive(project, names, **combined):
    """The whole of it over these sources, each step on what the one before made."""
    def many(held):
        return {'source': held[0], 'more': '\n'.join(held[1:]), 'derivation': 'R'}

    done(project, 'screen_data', **many(names))
    done(project, 'reduce_data', **many(last(project)))
    done(project, 'combine_sources', keep=True, **{'statistic': 'envelope', **combined},
         **many(last(project)))
    done(project, 'shape_profile', limit=last(project)[0], max_breakpoints=6, keep=True, derivation='R')
    done(project, 'add_margin', specification=last(project)[0], margin_db=3.0, reason='ours',
         derivation='R')
    return project


def ran(project):
    return tuple(step['operation'].removeprefix('project.') for step in project['R'].steps)


def figures(project):
    """What the last step made, but for the words on it, which name the step before."""
    made = copy.deepcopy(project[last(project)[0]])
    made.comment = []
    return content_hash(made)


def without(project, *names):
    for name in names:
        done(project, 'remove_environment_source', environment='Life', event='E', name=name)


def finding(project):
    """The one finding that says steps rest on what changed, as the findings card has it."""
    shown = next(view for view in done(project, 'open_findings', derivation='R').views
                 if view.get('title') == 'Open findings')
    named = [column['label'] if isinstance(column, dict) else column for column in shown['columns']]
    rows = [dict(zip(named, row, strict=True)) for row in shown['rows']]
    return next((row for row in rows if 'on what has changed since' in row['Finding']
                 or 'is stale' in row['Finding']), None)


def foreseen(project):
    return next(view for view in done(project, 'bring_up_to_date', derivation='R', keep=False).views
                if view.get('title') == 'What bringing it up to date runs')['rows']


@pytest.fixture(scope='module')
def fresh():
    """What each choice of sources gives when nothing else was ever read."""
    held = {}

    def of(*numbers, **combined):
        key = numbers, tuple(combined.items())
        if key not in held:
            project = lived(*(noise(number) for number in range(1, 4)))
            without(project, *(f'S{k}' for k in range(1, 4) if k not in numbers))
            derive(project, [f'S{k}' for k in numbers], **combined)
            held[key] = figures(project)
        return held[key]
    return of


@pytest.mark.parametrize('deleted', [False, True], ids=['kept in the project', 'deleted'])
@pytest.mark.parametrize('gone', [1, 2, 3])
def test_bringing_up_to_date_runs_the_steps_on_the_sources_left(fresh, gone, deleted):
    project = derive(lived(noise(1), noise(2), noise(3)), ['S1', 'S2', 'S3'])
    without(project, f'S{gone}')
    if deleted:
        project.remove(f'S{gone}')
    before = {name: content_hash(obj) for name, obj in project.items()}
    assert [row[2] for row in foreseen(project)] == [''] * 5
    said = words(done(project, 'bring_up_to_date', derivation='R'))
    assert f'S{gone} left the event' in said and 'Not brought up to date' not in said
    assert ran(project) == ORDER and finding(project) is None
    assert all(each.state == 'stands' for rests in what_stands(project, project['R'])
               for each in rests)
    left = [k for k in (1, 2, 3) if k != gone]
    assert [entry['name'] for entry in project['R'].steps[0]['reads']] == [f'S{k}' for k in left]
    assert figures(project) == fresh(*left)
    assert not [each for each in stands(project) if each.kind in ('not_listed', 'steps_stale')]
    done(project, 'undo_last_step', derivation='R', by='A Person')
    assert {name: content_hash(obj) for name, obj in project.items() if name != 'R'} == {
        name: digits for name, digits in before.items() if name != 'R'}


def test_two_that_left_are_both_left_out(fresh):
    project = derive(lived(noise(1), noise(2), noise(3)), ['S1', 'S2', 'S3'])
    without(project, 'S1', 'S3')
    said = words(done(project, 'bring_up_to_date', derivation='R'))
    assert 'S1 and S3 left the event' in said
    assert figures(project) == fresh(2)


def test_what_was_typed_of_a_source_that_left_goes_with_it(fresh):
    project = derive(lived(noise(1), noise(2), noise(3)), ['S1', 'S2', 'S3'], records='1',
                     more_records='1\n1',
                     adders='S1 Screened PSDs: 2\nS2 Screened PSDs: 1')
    without(project, 'S1')
    done(project, 'bring_up_to_date', derivation='R')
    params = project['R'].steps[2]['params']
    assert (params['records'], params['more_records']) == ('1', '1')
    assert params['adders'].strip() == 'S2 Screened PSDs: 1.0'


def test_the_only_source_gone_says_what_to_do_and_offers_it(fresh):
    project = derive(lived(noise(1), noise(2), noise(3)), ['S1'])
    without(project, 'S1', 'S2', 'S3')
    each = finding(project)
    assert 'Bring Up to Date runs' not in each['Why it cannot be accepted']
    assert 'Add a source' in each['What clears it'] and 'S1' in each['What clears it']
    assert [one['operation'] for one in json.loads(each['Opens'])] == [
        'project.add_environment_source']
    answer = request(project, 'bring_up_to_date', derivation='R')
    assert answer.kind == 'refused' and 'S1' in answer.said and 'left the event' in answer.said
    # and doing what it says settles it
    done(project, 'add_environment_source', environment='Life', event='E', source='S2',
         source_class='field')
    done(project, 'screen_data', source='S2', derivation='R')
    done(project, 'bring_up_to_date', derivation='R')
    assert ran(project) == ORDER and finding(project) is None
    assert figures(project) == fresh(2)


@pytest.mark.parametrize('deleted', [False, True], ids=['kept in the project', 'deleted'])
def test_a_step_of_the_one_that_left_alone_is_offered_to_be_removed(fresh, deleted):
    project = lived(noise(1), noise(2), noise(3))
    copies, spectra = [], []
    for k in (1, 2, 3):
        done(project, 'screen_data', source=f'S{k}', derivation='R')
        copies += last(project)
    for name in copies:
        done(project, 'reduce_data', source=name, derivation='R')
        spectra += last(project)
    done(project, 'combine_sources', source=spectra[0], more='\n'.join(spectra[1:]),
         statistic='envelope', keep=True, derivation='R')
    done(project, 'shape_profile', limit=last(project)[0], max_breakpoints=6, keep=True, derivation='R')
    done(project, 'add_margin', specification=last(project)[0], margin_db=3.0, reason='ours',
         derivation='R')
    without(project, 'S2')
    if deleted:
        project.remove('S2')
    pressed = 0
    while offers := json.loads((finding(project) or {}).get('Offers') or '[]'):
        each = finding(project)
        assert 'emove step' in each['What clears it'] and 'S2' in each['What clears it']
        assert request(project, 'bring_up_to_date', derivation='R').kind == 'refused'
        done(project, offers[0]['operation'].removeprefix('project.'), **offers[0]['params'],
             by='A Person')
        pressed += 1
        assert pressed < 5
    # of one deleted nothing can be said but that nothing rests on its steps any more
    assert pressed == (0 if deleted else 2)
    assert 'Not brought up to date' not in words(done(project, 'bring_up_to_date', derivation='R'))
    assert finding(project) is None
    assert figures(project) == fresh(1, 3)


def test_a_step_by_hand_that_read_it_is_offered_to_be_removed():
    project = derive(lived(noise(1), noise(2), noise(3)), ['S1', 'S2', 'S3'])
    done(project, 'add_derivation_step', stage='check_issue', operation='Looked at it',
         reads='S2', produced='', derivation='R')
    without(project, 'S2')
    each = finding(project)
    assert 'step 6' in each['What clears it'].lower() and 'S2' in each['What clears it']
    (offer,) = json.loads(each['Offers'])
    done(project, offer['operation'].removeprefix('project.'), **offer['params'], by='A Person')
    done(project, 'bring_up_to_date', derivation='R')
    assert ran(project) == ORDER and finding(project) is None


def test_screening_again_does_not_bring_back_one_that_left(fresh):
    project = derive(lived(noise(1), noise(2), noise(3)), ['S1', 'S2', 'S3'])
    without(project, 'S2')
    done(project, 'screen_data', source='S1', more='S3', derivation='R')
    assert [entry['name'] for entry in project['R'].steps[0]['reads']] == ['S1', 'S3']
    assert not [each for each in stands(project) if each.kind == 'not_listed']
    done(project, 'bring_up_to_date', derivation='R')
    assert figures(project) == fresh(1, 3) and finding(project) is None


def test_a_limit_chosen_over_a_scatter_that_one_record_has_not_says_so():
    project = derive(lived(noise(1), noise(2), noise(3)), ['S1', 'S2', 'S3'],
                     statistic='tolerance', coverage=0.9)
    without(project, 'S2', 'S3')
    rows = foreseen(project)
    answer = request(project, 'bring_up_to_date', derivation='R')
    assert (answer.kind == 'ok') == (not any(row[2] for row in rows)), (rows, answer.said)


def test_what_would_run_says_what_the_findings_say():
    """One answer in both places, of what clears it and whether it can be accepted."""
    project = derive(lived(noise(1), noise(2), noise(3)), ['S1', 'S2', 'S3'])
    without(project, 'S2')
    view = next(each for each in done(project, 'run_all_stages', derivation='R').views
                if each.get('title') == 'Findings that stop it')
    named = [column['label'] if isinstance(column, dict) else column for column in view['columns']]
    stops = {row['Id']: row for row in (dict(zip(named, each, strict=True)) for each in view['rows'])}
    each = finding(project)
    assert each['Can be accepted'] == 'No' and each['What clears it'] == 'Bring everything up to date'
    for key in ('Finding', 'What clears it', 'Can be accepted', 'Why it cannot be accepted'):
        assert stops[each['Id']][key] == each[key]
