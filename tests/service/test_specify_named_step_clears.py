"""A finding that says to do a step again is cleared by doing it."""

from __future__ import annotations

from .specify_requests import done, lived
from .test_specify_bring_up import stands
from .test_specify_source_added import settle
from .test_specify_source_removed import derive, noise


def revised():
    """Revision B in work, its margin changed, with the check of revision A to be done again."""
    project = derive(lived(noise(1), noise(2)), ['S1', 'S2'])
    done(project, 'check_feasibility', specification='E Limit Profile with Margin',
         acceleration=5000.0, derivation='R')
    settle(project)
    done(project, 'issue_derivation', derivation='R', by='A Person', with_open=True)
    done(project, 'start_derivation', environment='Life', event='E', name='B', revises='R',
         by='A Person')
    done(project, 'add_margin', specification='E Limit Profile', margin_db=4.0, reason='ours',
         derivation='B')
    return project


def test_a_slope_is_said_again_only_of_the_levels_it_was_said_of():
    from hertzforge.core.derivation import _drew
    slope = {'kind': 'profile_slope', 'channel_name': '1Z+', 'measured': 60.7,
             'bands': [[579.0, 619.0]], 'facts': {'slopes': [60.7]}}

    def step(reads, makes, *found, operation='project.shape_profile'):
        return {'operation': operation, 'reads': [{'name': reads, 'sha256': reads}],
                'produced': [{'name': makes, 'sha256': makes}],
                'quality': [{'record': reads, 'findings': list(found)}]}
    drawn, margin = step('Limit', 'Drawn', slope), step('Drawn', 'Margin', slope)
    assert _drew([drawn, margin], 1, slope) is None
    # drawn beside it, from the same limit: its own, with or without the slopes stated
    assert _drew([drawn, step('Limit', 'Beside', slope)], 1, slope) == 1
    other = {**slope, 'measured': 62.9, 'facts': {}}
    assert _drew([step('Limit', 'Drawn', {**slope, 'facts': {}}), step('Drawn', 'M', other)],
                 1, other) == 1


def test_a_check_of_what_took_the_place_of_what_it_checked_is_that_step_again():
    project = revised()
    (stale,) = [each for each in stands(project, 'B') if each.kind == 'step_stale']
    assert stale.action.startswith('Do step 6 again from ')
    views = done(project, 'derivation_stages', derivation='B').views
    (now,) = next(view for view in views if view.get('title') == 'What a step reads now')['rows']
    assert now[0] == '6' and stale.action.endswith(now[2])
    done(project, 'check_feasibility', specification=now[2], acceleration=5000.0, derivation='B')
    assert [each['operation'] for each in project['B'].steps].count('project.check_feasibility') == 1
    assert not [each for each in stands(project, 'B') if each.kind == 'step_stale']
