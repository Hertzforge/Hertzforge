"""What the cross terms of a fill rest on, the FRFs or the low-level run by name and the drive levels
taken with them: on the step, on the one-page sheet and in the report, beside the cross terms."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.report import derivation as told
from hertzforge.service import ops_specify_tailor as tailor

from .test_environment_ops import run
from .test_specify_mimo import (  # noqa: F401
    LEVELS,
    buzzed,
    issued_sheet,
    last,
    levels_and_frfs,
    made_by,
    project,
    some_frfs,
)
from .test_specify_tailor import on_two_drives, step_of

OPEN = {'bands': [{'low': 10.0, 'high': 2000.0, 'coherence': [0.0, 1.0],
                   'phase_deg': [-180.0, 180.0]}]}


def estimate(step):
    return next((each['drive_estimate'] for each in step.get('quality') or ()
                 if 'drive_estimate' in each),
                None)


@pytest.mark.parametrize(('given', 'levels', 'words'), [
    ({'cross': 'buzz_test', 'low_level': 'Low Level'}, 'as_measured',
     'the low-level run Low Level as measured, with the drives as they were in it'),
    ({'cross': 'buzz_test', 'frfs': 'Lab FRFs'}, 'equal',
     'the FRFs Lab FRFs, with uncorrelated drives taken as equal'),
    ({'cross': 'buzz_test', 'frfs': 'Lab FRFs', 'drive_levels': '1, 5'}, [1.0, 5.0],
     'the FRFs Lab FRFs, with uncorrelated drives taken at densities of 1, 5'),
    ({'cross': 'minimum_drive', 'frfs': 'Lab FRFs'}, 'solved',
     'the FRFs Lab FRFs, with the drives solved from the levels for the least total power'),
    ({'cross': 'independent_drives', 'frfs': 'Lab FRFs'}, 'solved',
     'the FRFs Lab FRFs, with uncorrelated drives solved from the levels')])
def test_the_estimate_is_on_the_step_the_sheet_and_the_report(project, given, levels, words):  # noqa: F811
    if levels == 'solved':
        # levels these drives can give, so that nothing is left for a person
        h = some_frfs(3, 3)
        levels_and_frfs(project, h, np.einsum('kij,j->ki', np.abs(h) ** 2, [1.0, 2.0, 0.5]),
                        ['101Z+', '102Z+', '103Z+'])
    else:
        buzzed(project)
    run(project, 'project.add_environment_source', event='Cruise', source='Levels',
        source_class='field')
    added, views = made_by(project, LEVELS, source='Levels', **given)
    held = estimate(last(project))
    assert held['drive_levels'] == levels and held['words'] == words
    assert held['read'] == [given.get('low_level') or given['frfs']]
    assert words in str(views)
    # beside the cross terms, on the page and in the report
    facts = issued_sheet(project, added)
    names = list(facts)
    assert facts['Drive estimate'] == words[0].upper() + words[1:]
    assert names.index('Drive estimate') == names.index('Between channels') + 1
    text = str(told.derivation_blocks({name: project[name] for name in project}))
    assert f'cross terms from {words}' in text


@pytest.mark.parametrize('cross', ['none', 'constant'])
def test_a_fill_that_reads_no_drives_states_no_estimate(project, cross):  # noqa: F811
    buzzed(project)
    run(project, 'project.add_environment_source', event='Cruise', source='Levels',
        source_class='field')
    added, _views = made_by(project, LEVELS, source='Levels', cross=cross)
    assert estimate(last(project)) is None
    assert 'Drive estimate' not in issued_sheet(project, added)


@pytest.mark.parametrize(('cross', 'words'), [
    ('buzz_test', 'at level 0, with uncorrelated drives taken as equal'),
    ('minimum_drive', 'at level 1, with the drives solved from the levels for the least total power'),
    ('none', None), ('measured', None)])
def test_a_fill_from_the_article_model_says_the_model_and_its_level(cross, words):
    p = on_two_drives(reference=OPEN)
    run(p, tailor.REFERENCE, derivation='Record', article_model='Bracket', specification='Spec',
        cross=cross)
    held = estimate(step_of(p, 'Record', tailor.REFERENCE))
    assert (held and held['words']) == (
        words and f'the FRFs of the article model Bracket {words}')
