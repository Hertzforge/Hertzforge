"""What a file, a list and an answer say of a revision that is not in force, and of an acceptance
that no longer holds."""

import hertzforge as hz
from hertzforge.report import derivation as report
from hertzforge.service import projects

from .specify_requests import done, flat
from .test_specify_issue_form import begun, looks
from .test_specify_revisions_apart import derived, end, issue
from .test_specify_unchanged_revision import FIRST, SECOND, issued_twice

SAID = 'Revision A, superseded by revision B'


def rows_of(answer):
    return {each['label']: each for view in answer.views for each in view.get('rows', ())
            if isinstance(each, dict)}


def test_a_file_of_a_superseded_revision_says_so_and_so_does_the_answer(tmp_path):
    project, _second = issued_twice()
    for format_, suffix, told in (('hforge', 'hforge', True), ('escdf', 'h5', True),
                                  ('rattlesnake_specification', 'npz', False)):
        path = tmp_path / f'a.{suffix}'
        rows = rows_of(done(project, 'save_as', object=FIRST, format=format_, path=str(path)))
        assert rows['Standing']['value'].startswith(SAID), format_
        assert rows['Standing']['status'] == 'warn' and rows['Written']['status'] == 'info'
        assert ('in the comment' in rows['Standing']['value']) is told
    assert all(each.startswith(SAID) for each in hz.io.load(str(tmp_path / 'a.hforge')).comment)
    assert not any(SAID in each for each in project[FIRST].comment), 'the object is as it was'
    rows = rows_of(done(project, 'save_as', object=SECOND, format='hforge',
                        path=str(tmp_path / 'b.hforge')))
    assert 'Standing' not in rows


def test_a_revision_whose_inputs_changed_says_so_in_its_file(tmp_path):
    project, _second = issued_twice()
    project['S1'].ordinate = project['S1'].ordinate * 1.5
    rows = rows_of(done(project, 'save_as', object=SECOND, format='hforge',
                        path=str(tmp_path / 'b.hforge')))
    assert rows['Standing']['value'].startswith(
        'Revision B, not current: inputs changed since issue')


def test_an_acceptance_the_data_changed_under_is_said_not_to_hold(validate):
    project = derived(2.0)
    look = next(each.finding for each in looks(project) if each.of)
    done(project, 'accept_derivation_finding', finding=look, by='A. Person', text='seen',
         derivation='R')

    def listed():
        summary = projects.summary(projects.OpenProject(project))
        validate(summary, 'project')
        (row,) = [each for each in summary['objects'] if each['name'] == 'R']
        return row['derives']['accepted']

    assert [('void' in each) for each in listed()] == [False]
    project['S2'] = flat(8.0)
    done(project, 'bring_up_to_date', derivation='R')
    assert [each.get('void') for each in listed()] == ['No longer holds: the data changed']
    again = next(each.finding for each in looks(project) if each.kind == 'few_records')
    views = done(project, 'accept_derivation_finding', finding=again, by='A. Person', text='seen',
                 derivation='R').views
    assert [row[-1] for row in views[0]['rows']] == ['No longer holds: the data changed', 'Holds']


def test_an_acceptance_that_no_longer_held_is_void_in_the_revision_issued_and_in_its_report():
    project = derived(2.0)
    look = next(each.finding for each in looks(project) if each.of)
    done(project, 'accept_derivation_finding', finding=look, by='A. Person', text='seen',
         derivation='R')
    issue(project, name='Truck')                    # which accepts that no check was made too

    def void(name):
        (row,) = [each for each in projects.summary(projects.OpenProject(project))['objects']
                  if each['name'] == name]
        return {each['finding'].partition(' of ')[0].partition(' (')[0]: each.get('void')
                for each in row['derives']['accepted'] if each['text'] != 'again'}

    assert not any(void('R').values()), 'all of it was so when it was issued'
    record = begun(project)
    project['S2'] = flat(8.0)
    done(project, 'bring_up_to_date', derivation=record)
    done(project, 'check_feasibility', specification=end(project, record), acceleration=1e5,
         velocity=1e3, stroke=1e2, force=1e8, moving_mass=10.0, derivation=record)
    in_work = void(record)
    assert set(in_work.values()) == {'No longer holds: the data changed',
                                     'No longer holds: it was of what revision A issued'}
    done(project, 'issue_derivation', derivation=record, by='A. Person', with_open=True)
    assert void(record) == in_work
    blocks = [block.get('text', '') for block in report.derivation_blocks(project)]
    text = '\n'.join(blocks)
    said = [line for line in text.splitlines() if 'No longer holds' in line]
    assert [line.rpartition('**No longer holds: ')[2] for line in said] == [
        'the data changed**', 'it was of what revision A issued**'], said
    assert not any('of the same content' in line for line in said)
    assert '| Findings | 0 accepted by a person' in text


def test_every_issued_revision_that_rests_on_a_source_is_named_when_it_is_deleted():
    from hertzforge.service import rests_on

    project = derived(2.0)
    issue(project, name='Truck')
    issue(project, derivation=begun(project), unchanged=True)
    said = rests_on.of(project, ['S1'])['S1']
    assert [each.partition(', issued from ')[0] for each in said if ', issued from ' in each] == [
        'Truck Revision A', 'Truck Revision B']


def test_a_missing_check_is_listed_at_the_check_in_the_report():
    project = derived(2.0)
    issue(project, name='Truck')
    text = '\n'.join(block.get('text', '') for block in report.derivation_blocks(project))
    (said,) = [line for line in text.splitlines() if 'No check was made' in line and
               line.startswith('- ')]
    assert said.startswith('- Check, blocks issue: No check was made')
