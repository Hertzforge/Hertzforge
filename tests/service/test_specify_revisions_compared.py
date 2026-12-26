"""What a revision changed against the one before it, beside the answer of its issue, on its event and
asked for of any two."""

from __future__ import annotations

import copy
import math

import pytest

from hertzforge.service import ops_specify_revisions as compare
from hertzforge.service import projects

from . import specify_states as st
from .specify_requests import done, flat, request
from .test_specify_issue_form import accepted, begun
from .test_specify_revisions_apart import derived, issue


@pytest.fixture(scope='module')
def revised():
    """Revision A, and B of a source four times as strong; and the answer of issuing B."""
    project = derived(2.0)
    issue(project, name='Truck')
    record = begun(project)
    project['S2'] = flat(8.0)
    done(project, 'bring_up_to_date', derivation=record)
    accepted(project, record)
    answer = done(project, 'issue_derivation', derivation=record, by='A. Person', with_open=True)
    return project, answer


def _parts(views):
    return ({view['view']: view for view in views}['spectrum'],
            next(view for view in views if view['title'] == 'Difference by band'),
            next(view for view in views if view['title'] == 'Revision B against A'))


def test_the_answer_of_an_issue_has_the_revision_before_and_the_difference_by_band(revised):
    project, answer = revised
    plot, table, said = _parts(answer.views)
    assert [each['name'].split(',')[0] for each in plot['series']] == ['Revision A', 'Revision B']
    assert [each['name'] for each in plot['series']] == ['Revision A, 1Z+', 'Revision B, 1Z+']
    assert table['columns'] == ['Channel', 'Band', 'Revision A, rms', 'Revision B, rms',
                                'Difference [dB]']
    assert len(table['rows']) > 4 and {row[0] for row in table['rows']} == {'1Z+'}
    old, new = (next(each for each in project['Life'].issues() if each['revision'] == letter)
                for letter in 'AB')
    wanted = 10.0 * math.log10(
        project[new['object']].ordinate[0, 0].real / project[old['object']].ordinate[0, 0].real)
    assert [float(row[4]) for row in table['rows']] == pytest.approx(
        [wanted] * len(table['rows']), abs=0.01)
    assert f'overall level {wanted:+.2f} dB' in said['rows'][0]['value']


def test_the_event_says_it_and_any_two_can_be_asked_for(revised, validate):
    project, answer = revised
    listed = projects.summary(projects.OpenProject(project))
    (life,) = [each for each in listed['objects'] if each['name'] == 'Life']
    change = life['events'][0]['change']
    assert change['before'] == 'A' and 'overall level' in change['words']
    validate(listed, 'project')
    asked = done(project, 'compare_revisions', revision='Truck')
    assert [view['title'] for view in asked.views] == [view['title'] for view in answer.views[:3]]
    back = done(project, 'compare_revisions', revision='Truck, revision A', before='Truck')
    assert float(_table(back)['rows'][0][4]) == -float(_table(asked)['rows'][0][4])
    first = request(project, 'compare_revisions', revision='Truck, revision A')
    assert first.kind == 'refused' and 'is a first revision' in first.said
    assert request(project, 'compare_revisions', revision='E Limit',
                   before='Truck').kind == 'refused'


def _table(answer):
    return next(view for view in answer.views if view['title'] == 'Difference by band')


@pytest.mark.parametrize('kind', ['random', 'reference', 'shock', 'pulse', 'tones', 'replicated', 'sines issued',
                                  'pulse issued'])
def test_every_kind_of_specification_is_drawn_beside_the_one_before(kind):
    project, names = st.state(kind)
    before = project[names['spec']]
    now = copy.deepcopy(before)
    for held in ([now.ordinate] if hasattr(now, 'ordinate') else
                 [tone.amplitude for tone in now.tones]):
        held *= 2.0
    for letter, spec in zip('AB', (before, now), strict=True):
        _axes, lines = compare._drawn(f'Revision {letter}', spec, 'other',
                                      list(compare._autos(spec).values()))
        assert lines and all(len(line['x']) for line in lines)
    tables = compare._by_band(before, now, ('A', 'B')) if hasattr(now, 'ordinate') else []
    assert all(float(row[4]) in (pytest.approx(3.01, abs=0.01), pytest.approx(6.02, abs=0.01))
               for table in tables for row in table['rows'] if row[4])


def test_what_will_be_issued_is_held_against_the_revision_in_force(revised):
    project = copy.deepcopy(revised[0])

    def against(record):
        table = next(view for view in done(project, 'derivation_stages', derivation=record).views
                     if view['title'] == 'What will be issued')
        (row,) = [dict(zip(table['columns'], row, strict=True)) for row in table['rows']]
        return row['Against']

    (last,) = [each['derivation'] for each in project['Life'].issues() if each['revision'] == 'B']
    before = set(project)
    done(project, 'start_derivation', environment='Life', event='E', revises=last)
    (record,) = set(project) - before
    assert against(record).startswith('Against revision B: overall level unchanged')
    project['S2'] = flat(2.0)
    done(project, 'bring_up_to_date', derivation=record)
    said = against(record)
    accepted(project, record)
    done(project, 'issue_derivation', derivation=record, by='A. Person', with_open=True)
    (life,) = [each for each in projects.summary(projects.OpenProject(project))['objects']
               if each['name'] == 'Life']
    change = life['events'][0]['change']
    assert said == f'Against revision {change["before"]}: {change["words"]}'
    assert 'overall level -' in said


def test_a_revision_picked_alone_waits_for_the_one_before_it(revised):
    from hertzforge.service.action_table import action_table

    project, _answer = revised
    old, new = (next(each['object'] for each in project['Life'].issues()
                     if each['revision'] == letter) for letter in 'AB')

    def offered(*names):
        return next(row for row in action_table(project, list(names), {})['rows']
                    if row['id'] == compare.COMPARE)

    assert offered(new)['reason'] == f'It needs {old} picked too'
    assert 'first revision' in offered(old)['reason']
    assert offered(new, old)['ready']
