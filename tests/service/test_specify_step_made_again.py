"""A step taken out and made again, or put back: what it makes is the record's own, Undo takes back
the removal, and what is advised is what works."""

from __future__ import annotations

from copy import deepcopy

import pytest

from hertzforge.core.derivation import ends_of_chain, open_findings
from hertzforge.core.environment import content_hash
from hertzforge.project import _ISSUED_KINDS
from hertzforge.service.ops_specify_redo import undoes
from hertzforge.service.stale_together import together

from .specify_requests import done, lived, recording, request, words
from .test_specify_follower_replaced import KINDS, last, read, record_of
from .test_specify_redo import shaped

SOURCES = ('not_listed', 'not_screened', 'cannot_be_screened')


def followed(kind):
    """A limit shaped, and the step after it: with what makes the shape again."""
    project, (shape, of, first, other), (after, on, given, _then) = KINDS[kind]()
    name, limit = record_of(project), last(project)
    done(project, shape, **{of: limit}, **first, derivation=name)
    done(project, after, **{on: last(project)}, **given, derivation=name)
    return project, name, lambda alike: done(
        project, shape, **{of: limit}, **(first if alike else other), derivation=name)


def asked(project):
    return sorted((each.kind, each.words) for each in read(project) if each.kind in SOURCES)


@pytest.mark.parametrize('alike', [True, False], ids=['the same', 'another'])
@pytest.mark.parametrize('kind', KINDS)
def test_what_a_step_made_again_made_is_no_source_nobody_listed(kind, alike):
    project, name, shape_again = followed(kind)
    before = asked(project)
    done(project, 'remove_derivation_step', derivation=name, step=2)
    shape_again(alike)
    now = asked(project)
    assert not [each for each in now if each not in before], now
    if alike:
        assert now == before, 'what is behind it is asked about still'


@pytest.mark.parametrize('kind', KINDS)
def test_undo_after_a_removal_names_it_and_puts_the_step_back(kind):
    project, name, _again = followed(kind)
    steps, held = project[name].steps, set(project)
    label = undoes(project, name)
    done(project, 'remove_derivation_step', derivation=name, step=2)
    title = undoes(project, name)['label']
    assert title.startswith('Remove Step, Shape '), title
    assert title in words(done(project, 'undo_last_step', derivation=name))
    assert project[name].steps == steps and set(project) == held
    assert not [each for each in read(project) if each.kind == 'input_taken_out']
    # and the next one goes on to the last step
    assert undoes(project, name) == label
    done(project, 'undo_last_step', derivation=name)
    assert project[name].steps == steps[:-1]


def test_the_only_step_removed_is_put_back():
    project = shaped()
    for _ in range(2):
        done(project, 'undo_last_step', derivation='R')
    steps = project['R'].steps
    done(project, 'remove_derivation_step', derivation='R', step=1)
    assert not project['R'].steps
    done(project, 'undo_last_step', derivation='R')
    assert project['R'].steps == steps


def test_marks_made_by_hand_come_back_with_their_step():
    project = lived(recording([[0.0, 5.0, 0.0, 0.0] * 50]), kind='shock')
    done(project, 'set_shock', history='S1', shock=1, start=0.0, stop=0.05)
    marks, steps = project['S1'].shocks, project['R'].steps
    assert marks and steps
    done(project, 'remove_derivation_step', derivation='R', step=len(steps))
    assert not project['S1'].shocks
    done(project, 'undo_last_step', derivation='R')
    assert project['S1'].shocks == marks and project['R'].steps == steps


def stands(project):
    held = project['R']
    life = project[held.environment]
    return open_findings(project, held, life, life.event(held.event))


def test_bringing_up_to_date_is_advised_only_where_it_runs():
    project = shaped()
    project.remove(*(step['produced'][0]['name'] for step in project['R'].steps[:2]))
    (one,) = [each for each in together(stands(project))[0] if each.kind == 'steps_stale']
    assert one.action.startswith('Run steps 1 and 2 again'), one.action
    stage = done(project, 'derivation_stages', derivation='R')
    would = next(view for view in stage.views
                 if view.get('title') == 'What bringing it up to date runs')
    assert 'do step 1 again' in would['rows'][0][2]
    assert request(project, 'bring_up_to_date', derivation='R').kind == 'refused'
    # what it says works
    done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
         keep=True, derivation='R')
    done(project, 'shape_profile', max_breakpoints=12, keep=True,
         limit=project['R'].steps[0]['produced'][0]['name'], derivation='R')
    assert not [each for each in stands(project) if each.kind == 'product_missing']


@pytest.mark.parametrize('kind', KINDS)
def test_a_profile_made_again_the_same_is_no_end_beside_what_was_made_of_it(kind):
    project, name, shape_again = followed(kind)

    def stands():
        return ([each.name for each in ends_of_chain(project, project[name], _ISSUED_KINDS)],
                sorted((each.kind, each.words) for each in read(project)))
    before = stands()
    done(project, 'remove_derivation_step', derivation=name, step=2)
    shape_again(True)
    assert stands() == before


def test_a_specification_nobody_listed_is_asked_about_though_an_edit_was_taken_back():
    def edited(project, outside, *values):
        project.add('Outside', deepcopy(outside))
        for value in values:
            done(project, 'set_breakpoint', specification='Outside', row=1, column='frequency',
                 value=value, derivation='R')
        return project['Outside']
    project, other = shaped(), shaped()
    outside = edited(other, other['E Limit Profile'], '30', '20')
    assert content_hash(edited(project, outside, '30', '20')) == content_hash(outside)
    assert any(each.kind == 'not_listed' and 'Outside' in each.words for each in stands(project))
