"""A source added to an event whose derivation has run: the steps that read sources are stale, a
finding names it and holds the issue, and Bring Up to Date gives what a fresh derivation of all the
sources gives."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.derivation import void_acceptances
from hertzforge.service.sources_left import with_these

from .specify_requests import done, lived, recording, request, words
from .test_specify_bring_up import stands
from .test_specify_source_removed import (
    ORDER,
    derive,
    figures,
    last,
    noise,
    ran,
    without,
)


def add(project, name, obj, source_class='field'):
    project.add(name, obj)
    done(project, 'add_environment_source', environment='Life', event='E', source=name,
         source_class=source_class)


def states(project):
    rows = next(view for view in done(project, 'derivation_stages', derivation='R').views
                if view.get('title') == 'Stages')['rows']
    return {row[0]: row[1] for row in rows}


def of_kind(project, *kinds):
    return [each for each in stands(project) if each.kind in kinds]


def issue(project, **params):
    return request(project, 'issue_derivation', derivation='R', by='A Person', with_open=True,
                   **params)


def settle(project):
    """Accept all that a person can."""
    for each in stands(project):
        if each.accepts:
            done(project, 'accept_derivation_finding', derivation='R', finding=each.finding, by='A Person',
                 text='Looked at')


def test_a_source_added_makes_every_step_that_reads_sources_stale_and_holds_the_issue():
    project = derive(lived(noise(1), noise(2)), ['S1', 'S2'])
    settle(project)
    add(project, 'S3', noise(3))
    (found,) = of_kind(project, 'source_added')
    assert found.words == 'S3 was added after step 3 ran and is not in this specification'
    assert found.severity == 'blocks' and not found.accepts and found.why_not
    assert found.steps == (0, 1, 2, 3, 4)
    refusal = issue(project)
    assert refusal.kind == 'refused' and found.words in refusal.said
    assert 'Done' not in {states(project)[stage] for stage in (
        'Screen', 'Reduce', 'Combine', 'Shape', 'Margin and duration')}


def test_bringing_up_to_date_reads_it_and_gives_what_a_fresh_derivation_gives():
    project = derive(lived(noise(1), noise(2)), ['S1', 'S2'])
    before = figures(project)
    add(project, 'S3', noise(3))
    said = words(done(project, 'bring_up_to_date', derivation='R'))
    assert 'S3 was added to the event: steps 1, 2, 3, 4, 5 ran again with it' in said
    assert ran(project) == ORDER
    assert not of_kind(project, 'source_added', 'source_unread', 'steps_stale')
    fresh = derive(lived(noise(1), noise(2), noise(3)), ['S1', 'S2', 'S3'])
    assert figures(project) == figures(fresh) != before
    done(project, 'undo_last_step', derivation='R', by='A Person')
    assert figures(project) == before and of_kind(project, 'source_added')


def test_one_removed_and_another_added_is_one_press():
    project = derive(lived(noise(1), noise(2)), ['S1', 'S2'])
    without(project, 'S1')
    add(project, 'S3', noise(3))
    said = words(done(project, 'bring_up_to_date', derivation='R'))
    assert 'S1 left the event' in said and 'S3 was added to the event' in said
    fresh = lived(noise(1), noise(2), noise(3))
    without(fresh, 'S1')
    assert figures(project) == figures(derive(fresh, ['S2', 'S3']))


def test_taking_it_out_again_leaves_the_derivation_as_it_was():
    project = derive(lived(noise(1), noise(2)), ['S1', 'S2'])
    add(project, 'S3', noise(3))
    without(project, 'S3')
    assert not of_kind(project, 'source_added', 'source_unread')
    assert request(project, 'bring_up_to_date', derivation='R').kind == 'refused'


def test_a_step_done_again_without_it_still_holds_the_issue():
    project = derive(lived(noise(1), noise(2)), ['S1', 'S2'])
    add(project, 'S3', noise(3))
    done(project, 'screen_data', source='S1', more='S2', derivation='R')
    done(project, 'reduce_data', source='S1 Screened', more='S2 Screened', derivation='R')
    done(project, 'combine_sources', source='S1 Screened PSDs', more='S2 Screened PSDs',
         statistic='envelope', keep=True, derivation='R')
    assert not of_kind(project, 'source_added')
    (found,) = of_kind(project, 'source_unread')
    assert 'S3 was added after the derivation ran and is not in this specification' in found.words
    settle(project)
    assert found.words in issue(project).said


def test_a_spectrum_added_beside_records_is_read_where_spectra_are():
    project = derive(lived(noise(1), noise(2)), ['S1', 'S2'])
    other = lived(noise(3))
    done(other, 'reduce_data', source='S1', derivation='R')
    add(project, 'Spectrum', other[last(other)[0]])
    (found,) = of_kind(project, 'source_added')
    assert found.steps == (2, 3, 4)
    done(project, 'bring_up_to_date', derivation='R')
    assert 'Spectrum' in [entry['name'] for entry in project['R'].steps[2]['reads']]
    assert not of_kind(project, 'source_added', 'source_unread')


def test_what_no_step_can_read_says_so_and_a_table_is_a_look():
    project = derive(lived(noise(1), noise(2)), ['S1', 'S2'])
    other = lived(noise(3))
    done(other, 'reduce_data', source='S1', derivation='R')
    add(project, 'Prior', other[last(other)[0]], source_class='table')
    assert not of_kind(project, 'source_added', 'source_unread')
    (found,) = of_kind(project, 'source_beside')
    assert found.severity == 'look' and found.accepts


@pytest.mark.parametrize(('typed', 'gives'), [
    ({'weights': '1, 2'}, {'weights': '1, 2, 0.5'}),
    ({'adders': '1 2'}, {'adders': '1, 2, 3'}),
    ({'weights': 'A: 2'}, {'weights': 'A: 2'}),
    ({'weights': ''}, {'weights': ''}),
    ({'records': '1', 'more_records': '2'}, {'records': '1', 'more_records': '2\n'})])
def test_what_was_typed_of_the_others_stands_beside_it(typed, gives):
    out = with_these({'source': 'A', 'more': 'B', **typed},
                     {'C': {'weight': 0.5, 'uncertainty_db': 3.0}})
    assert (out['source'], out['more']) == ('A', 'B\nC')
    assert {key: out[key] for key in gives} == gives


def test_a_record_from_before_steps_said_what_was_listed_says_nothing_of_it():
    project = derive(lived(noise(1), noise(2)), ['S1', 'S2'])
    for step in project['R']._steps:
        step['environment'].pop('listed')
    assert not of_kind(project, 'source_added', 'source_unread')
    add(project, 'S3', recording(np.random.default_rng(3).standard_normal((1, 12000)), 4096.0))
    assert not of_kind(project, 'source_added', 'source_unread')


def test_one_the_event_had_and_nobody_read_holds_nothing_and_the_plan_counts_what_was_read():
    project = derive(lived(noise(1), noise(2), noise(3)), ['S1', 'S2'])
    assert not of_kind(project, 'source_added', 'source_unread', 'source_beside')
    settle(project)
    assert issue(project).kind == 'ok'
    row = done(project, 'plan_specifications', environment='Life').views[0]['rows'][0]
    assert row[3] == '3, 2 read by revision A'


def lapsed(project):
    record, life = project['R'], project['Life']
    return {str(each['finding']): each['why'] for each in void_acceptances(
        record, project, life, life.event('E'))}


def test_what_was_accepted_of_a_source_lapses_when_it_is_removed():
    project = derive(lived(noise(1), noise(2)), ['S1', 'S2'])
    settle(project)
    assert not lapsed(project)
    without(project, 'S1')
    said = lapsed(project)
    assert {why for name, why in said.items() if 'S1 Screened)' in name} == {
        'S1 was removed from the event'}
    assert not [name for name in said if 'S2 Screened)' in name and 'S1' not in name]
    done(project, 'bring_up_to_date', derivation='R')
    assert 'S1 was removed from the event' in lapsed(project).values()
