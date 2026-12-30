"""A revision issued with what the one before it issued: each has an object of its own, frozen when
it was issued, and each view says the revision its issue record says."""

import copy

import numpy as np

import hertzforge as hz
from hertzforge.core.environment import issued_object
from hertzforge.core.wording import day_said
from hertzforge.report.derivation import specification_blocks
from hertzforge.service import projects
from hertzforge.service.server import OPERATIONS
from hertzforge.service.specify_status import status

from .specify_requests import done, request
from .test_specify_issue_form import accepted, begun, shaped

FIRST, SECOND = 'Bracket Vibration Revision A', 'Bracket Vibration Revision B'


def issued_twice(between=None):
    project = accepted(shaped())
    done(project, 'issue_derivation', derivation='R', by='A. Person', with_open=True,
         name='Bracket Vibration')
    second = begun(project)
    if between is not None:
        between(project, second)
    accepted(project, second)
    given = {'derivation': second, 'by': 'A. Person', 'with_open': True}
    if between is None:
        asked = request(project, 'issue_derivation', **given)
        assert asked.kind == 'refused' and 'nothing was changed since Bracket Vibration, ' \
            'revision A' in asked.said
    done(project, 'issue_derivation', unchanged=between is None, **given)
    return project, second


def rows_of(project):
    held = projects.summary(projects.OpenProject(project))
    return {each['name']: each for each in held['objects']}


def test_an_unchanged_revision_has_an_object_of_its_own():
    project, second = issued_twice()
    (entry,) = project[project['R'].environment].specifications
    assert entry['name'] == 'Bracket Vibration'
    assert [(each['revision'], each['specification'], each['record'])
            for each in entry['revisions']] == [('A', FIRST, 'R'), ('B', SECOND, second)]
    assert project['R'].specification['name'] == FIRST
    assert project[second].specification['name'] == SECOND
    assert project[FIRST] is not project[SECOND]
    np.testing.assert_array_equal(project[FIRST].ordinate, project[SECOND].ordinate)
    assert project['R'].intact and project[second].intact
    assert not any(project[project['R'].environment].issued_state(each, project)
                   for each in entry['revisions'])


def test_the_summary_says_the_revision_of_each_issue(validate):
    project, second = issued_twice()
    validate(projects.summary(projects.OpenProject(project)), 'project')
    rows = rows_of(project)
    assert [rows[name]['derives']['revision'] for name in ('R', second)] == ['A', 'B']
    assert [rows[name]['derives']['superseded_by'] for name in ('R', second)] == ['B', None]
    assert [(each['revision'], each['derivation'], each['superseded_by'])
            for name in (FIRST, SECOND) for each in rows[name]['issued']] == [
        ('A', 'R', 'B'), ('B', second, None)]
    day = day_said(project['R'].issued['at'])
    assert [rows[name]['issued'][0]['label'] for name in (FIRST, SECOND)] == [
        f'Bracket Vibration, revision A, {day}, superseded by B',
        f'Bracket Vibration, revision B, {day}, in force']
    assert 'issued' not in rows['S1']
    said = [status(project, name)['issued'] for name in ('R', second)]
    assert [(each['revision'], each['superseded_by']) for each in said] == [('A', 'B'), ('B', None)]


def test_the_issued_name_leads_to_the_revision_in_force_and_a_letter_to_its_own():
    project, _second = issued_twice()
    assert [issued_object(project, said) for said in (
        'Bracket Vibration', 'Bracket Vibration, revision A', 'Bracket Vibration, revision B',
        FIRST, 'S1', 'nothing')] == [SECOND, FIRST, SECOND, FIRST, 'S1', 'nothing']
    views = done(project, 'issue_to_random', specification='Bracket Vibration').views
    assert views[0]['title'].startswith(SECOND)
    for said, letter in (('Bracket Vibration', 'B'), ('Bracket Vibration, revision A', 'A')):
        (of,) = {tuple(block['of']) for block in specification_blocks(project, said)
                 if block.get('of')}
        assert of[1:] == ('Bracket Vibration', letter)


def test_a_report_of_either_revision_says_its_own():
    project, _second = issued_twice()
    for name, letter in ((FIRST, 'A'), (SECOND, 'B')):
        blocks = specification_blocks(project, name, letter)
        (of,) = {tuple(block['of']) for block in blocks if block.get('of')}
        assert of[1:] == ('Bracket Vibration', letter)


def test_an_edit_in_place_of_what_a_next_revision_kept_is_of_that_revision_alone():
    held = {}

    def edited(project, second):
        held.update(before=copy.deepcopy(project[FIRST]))
        done(project, 'set_tolerance', specification=FIRST, alarm_db=1.5, abort_db=2.5,
             derivation=second)
        made = project[second].steps[-1]['produced'][0]['name']
        assert made == 'Bracket Vibration, revision B in work'
        done(project, 'scale_specification', specification=made, decibels=2.0, derivation=second)
        assert project[second].steps[-1]['produced'][0]['name'] == made
        assert not project[second].intact or not project[second].frozen

    project, second = issued_twice(edited)
    np.testing.assert_array_equal(project[FIRST].ordinate, held['before'].ordinate)
    np.testing.assert_allclose(project[SECOND].ordinate.real,
                               10 ** 0.2 * project[FIRST].ordinate.real, rtol=1e-6)
    assert project['R'].intact and project[second].intact
    # with no derivation named, an issued one still takes no edit
    assert request(project, 'set_tolerance', specification=FIRST).kind == 'refused'


def test_a_file_whose_revisions_shared_an_object_opens_with_one_each(tmp_path):
    project, second = issued_twice()
    life = project[project['R'].environment]
    # as a build before this one wrote it: the second revision names the object of the first
    life.specifications[0]['revisions'][1]['specification'] = FIRST
    project[second].aliases.clear()
    project[second].aliases[SECOND] = FIRST
    del project[SECOND]
    path = tmp_path / 'shared.hforge'
    project.save(path)
    opened = hz.Project.open(path)
    held = opened[opened['R'].environment]
    revisions = held.specifications[0]['revisions']
    assert [each['specification'] for each in revisions] == [FIRST, SECOND]
    assert SECOND in opened and opened[second].intact
    assert not any(held.issued_state(each, opened) for each in revisions)
    assert [len(specification_blocks(opened, name)) > 3 for name in (FIRST, SECOND)] == [True, True]


def test_a_column_of_a_typed_table_is_a_label_a_unit_and_whether_it_may_be_left_out():
    held = [column for op in OPERATIONS for param in op.to_json()['params']
            for column in param.get('columns', ())]
    assert held
    for column in held:
        assert set(column) <= {'label', 'unit', 'optional'} and column['label']
        assert column.get('optional', True) is True and column.get('unit', 'Hz')


def test_a_revision_with_another_time_on_test_is_no_repeat():
    project = accepted(shaped())
    done(project, 'issue_derivation', derivation='R', by='A. Person', with_open=True)
    second = begun(project)
    made = project['R'].specification['name']
    done(project, 'set_test_duration', specification=made, preset='free', test_duration=77.0,
         reason='ours', derivation=second)
    accepted(project, second)
    done(project, 'issue_derivation', derivation=second, by='A. Person', with_open=True)


def test_a_time_on_test_no_derivation_keeps_is_refused():
    """It changes no level, so without a derivation it did nothing and said nothing."""
    project = accepted(shaped())
    made = project['R'].steps[-1]['produced'][0]['name']
    given = {'specification': made, 'preset': 'free', 'test_duration': 60.0, 'reason': 'ours'}
    answer = request(project, 'set_test_duration', **given)
    assert answer.kind == 'refused' and 'none is named' in answer.said
    done(project, 'issue_derivation', derivation='R', by='A. Person', with_open=True,
         name='Bracket Vibration')
    given['specification'] = project['R'].specification['name']
    answer = request(project, 'set_test_duration', **given)
    assert answer.kind == 'refused'
    assert '"Bracket Vibration", revision A, is issued' in answer.said
    assert 'start its next revision' in answer.said


def test_what_changed_since_an_issue_is_one_line_with_no_digits():
    from hertzforge.core.derivation import since_issue, since_said

    project = accepted(shaped())
    done(project, 'issue_derivation', derivation='R', by='A. Person', with_open=True)
    record = project['R']
    read = [name for name in record.inputs() if name in project]
    made = [each['name'] for step in record.steps[:-1] for each in step['produced']
            if each['name'] != record.specification['name']]
    for name in (*read, *made):
        project[name].ordinate = project[name].ordinate * 1.5
    said = since_said(since_issue(record, project))
    assert len(said) == 1 and said[0].count('changed since issue') == 1
    assert said[0].count('changed') <= 3 and ' and ' in said[0]
