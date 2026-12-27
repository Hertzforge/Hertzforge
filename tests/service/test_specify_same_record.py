"""One record counts once: what a form opens with, and what is refused."""

from __future__ import annotations

from copy import deepcopy

import numpy as np
import pytest

from hertzforge.service.same_record import COUNTS, records_behind
from hertzforge.service.server import OPERATIONS

from .specify_requests import done, lived, made, recording, request, words

TABLE = 'Sources each operation opens with'


def flights(channels=2, count=2):
    rng = np.random.default_rng(3)
    dofs = ['1X+', '1Z+'][:channels]
    project = lived(*(recording(rng.standard_normal((channels, 20000)), dofs=dofs)
                      for _ in range(count)))
    names = [f'S{k + 1}' for k in range(count)]
    done(project, 'reduce_data', source=names[0], more='\n'.join(names[1:]), derivation='R')
    return project


def opens_with(project, op):
    view = next(each for each in done(project, 'derivation_stages', derivation='R').views
                if each.get('title') == TABLE)
    return dict(view['rows'])[f'project.{op}'].split('\n')


def test_a_limit_opens_on_the_spectra_and_a_matrix_on_the_cross_spectra():
    project = flights()
    assert len(project['R'].steps[-1]['produced']) == 4, 'spectra and cross spectra of each'
    assert opens_with(project, 'combine_sources') == ['S1 PSDs', 'S2 PSDs']
    assert opens_with(project, 'derive_reference_matrix') == ['S1 CPSDs', 'S2 CPSDs']


@pytest.mark.parametrize('more', ['S1 CPSDs', 'S2 PSDs\nS1 CPSDs'])
def test_two_inputs_of_one_record_are_refused_by_its_name(more):
    project = flights()
    sent = {'source': 'S1 PSDs', 'more': more, 'records': '1', 'more_records': '1\n' * (
        more.count('\n')) + '1', 'keep': True, 'derivation': 'R'}
    before = len(project['R'].steps)
    answer = request(project, 'combine_sources', **sent)
    assert answer.kind == 'refused' and 'S1 PSDs and S1 CPSDs come from the one record S1' \
        in answer.said, answer.said
    assert 'counted 2 times' in answer.said and 'repeats' in answer.said
    assert len(project['R'].steps) == before
    said = done(project, 'combine_sources', **sent, count_repeats=True)
    step = project['R'].steps[-1]
    assert 'Counted as repeats, as asked' in step['note'] and 'as repeats' in words(said)
    assert step['chosen']['count_repeats']['by'] == 'person'


def test_a_record_and_its_screened_copy_are_one():
    project = flights(channels=1)
    done(project, 'screen_data', source='S1', derivation='R')
    copy = made(project)
    done(project, 'reduce_data', source=copy, derivation='R')
    assert records_behind(project, made(project)) == ['S1']
    given = {'source': 'S1 PSDs', 'more': made(project), 'derivation': 'R'}
    answer = request(project, 'derive_specification', statistic='tolerance', **given)
    assert answer.kind == 'refused' and 'record S1' in answer.said, answer.said
    # with no statistic chosen the one record gives its own levels, and the copy is said
    done(project, 'derive_specification', **given)
    step = project['R'].steps[-1]
    assert 'One record has no scatter' in step['note']
    assert 'copy_left_out' in [f['kind'] for q in step['quality'] for f in q.get('findings', ())]


def test_a_limit_on_a_response_counts_a_record_once():
    project = flights()
    assert opens_with(project, 'response_limits') == ['S1 CPSDs', 'S2 CPSDs']
    given = {'source': 'S1 CPSDs', 'limited': '1Z+', 'statistic': 'envelope', 'derivation': 'R'}
    # a copy is left out, and said
    project.add('Copy', deepcopy(project['S1 CPSDs']))
    done(project, 'response_limits', **given, more='S2 CPSDs\nCopy')
    step = project['R'].steps[-1]
    assert step['params']['more'] == 'S2 CPSDs'
    assert 'copy_left_out' in [f['kind'] for q in step['quality'] for f in q.get('findings', ())]
    # the record read again by other frames is no copy, and is still one record
    f = project['S1 CPSDs'].abscissa
    done(project, 'reduce_data', source='S1', frame_s=1.0 / (f[1] - f[0]), overlap=0.0, derivation='R')
    again = next(each['name'] for each in project['R'].steps[-1]['produced']
                 if 'CPSDs' in each['name'])
    given['more'] = f'S2 CPSDs\n{again}'
    before = len(project['R'].steps)
    answer = request(project, 'response_limits', **given)
    assert answer.kind == 'refused' and 'come from the one record S1' in answer.said, answer.said
    assert len(project['R'].steps) == before
    said = done(project, 'response_limits', **given, count_repeats=True)
    assert 'as repeats' in words(said)
    assert 'Counted as repeats, as asked' in project['R'].steps[-1]['note']


def test_one_record_read_in_two_channels_is_no_record_twice():
    project = flights()
    answer = request(project, 'combine_sources', source='S1 PSDs', more='S1 CPSDs', records='1',
                     more_records='4', pool_channels=True)
    assert 'counted' not in answer.said, answer.said


def test_said_to_be_repeats_where_none_are_is_said_to_be_unused():
    project = flights()
    said = done(project, 'combine_sources', source='S1 PSDs', more='S2 PSDs', records='1',
                count_repeats=True)
    assert 'was not used' in words(said)


def test_every_operation_that_counts_the_records_of_several_sources_takes_the_choice():
    several = {op.id for op in OPERATIONS if op.workspace == 'specify'
               and {'source', 'more'} <= {each.name for each in op.params}
               and {'statistic', 'averages'} & {each.name for each in op.params}}
    assert several <= COUNTS
    for op in OPERATIONS:
        assert (op.id in COUNTS) == any(each.name == 'count_repeats' for each in op.params), op.id
