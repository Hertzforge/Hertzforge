"""What a project says of its article, its operator and its units: kept in its file by addition,
said again by a replayed session, and its article given by a report where a run's record has none."""

from __future__ import annotations

import html
import json
import re
import shutil
import threading
from pathlib import Path

import h5py
import pytest
from conftest import fixture_path
from run_folders import random_run, unfinished_run

from hertzforge import Project
from hertzforge.core import project_details
from hertzforge.core.report import Report
from hertzforge.core.test_setup import TestSetup
from hertzforge.io import native
from hertzforge.report import identity, render_html
from hertzforge.report.run_records import NOT_RECORDED

RUN = Path(__file__).resolve().parents[1] / 'schema' / 'golden' / 'runs' / 'random'
GIVEN = {'article': 'Bracket', 'part_number': '123-4', 'serial_number': '007',
         'operator': 'A. Tester', 'notes': 'First line\nsecond line'}


def detailed(**more):
    project = Project('Bench')
    project.set_details(**GIVEN, **more)
    return project


def a_run(tmp_path, **said):
    """A Random run of the control service, whose manifest names what is `said`: the operator and
    the article, or neither."""
    folder = tmp_path / f'run {len(said)}'
    shutil.copytree(RUN, folder)
    path = folder / 'run.json'
    manifest = json.loads(path.read_text(encoding='utf-8'))
    for key in ('operator', 'article'):
        manifest.pop(key, None)
    path.write_text(json.dumps({**manifest, **said}), encoding='utf-8')
    return str(folder)


def nameless(tmp_path):
    return a_run(tmp_path)


def test_details_are_set_cleared_and_left_alone():
    project = detailed(display_units='in-slinch-lbf-s')
    assert project.details == GIVEN and project.display_units == 'in-slinch-lbf-s'
    project.set_details(serial_number='', article='  Bracket \n B ')
    assert 'serial_number' not in project.details
    assert project.details['article'] == 'Bracket B' and project.details['operator'] == 'A. Tester'
    assert project.display_units == 'in-slinch-lbf-s'


def test_a_refused_detail_changes_nothing():
    project = detailed()
    with pytest.raises(ValueError, match='no unit system'):
        project.set_details(article='Other', display_units='furlongs')
    with pytest.raises(TypeError, match='part number is text'):
        project.set_details(article='Other', part_number=5)
    assert project.details == GIVEN and project.display_units is None


def test_the_repr_and_the_article_line():
    assert project_details.article_said(GIVEN) == 'Bracket, part number 123-4, serial number 007'
    assert project_details.article_said({'serial_number': '007'}) == 'serial number 007'
    said = repr(detailed())
    assert 'Test article: Bracket, part number 123-4, serial number 007' in said
    assert 'Operator: A. Tester' in said
    assert 'Operator' not in repr(Project('Plain'))


@pytest.mark.parametrize('suffix', ['.hforge', '.mat', '.h5'])
def test_details_come_back_from_every_project_file(tmp_path, suffix):
    project = detailed()
    if suffix != '.hforge':                       # those formats hold a project with something in it
        project.add('Table', Project.open(random_run(str(tmp_path / 'r')))['Channel Table'])
    opened = Project.open(project.save(str(tmp_path / f'p{suffix}')))
    assert opened.details == GIVEN


def test_the_file_grows_by_addition_only(tmp_path):
    plain, given = str(tmp_path / 'plain.hforge'), str(tmp_path / 'given.hforge')
    Project('Bench').save(plain)
    detailed().save(given)
    with h5py.File(plain, 'r') as a, h5py.File(given, 'r') as b:
        assert 'details' not in a
        assert set(b) - set(a) == {'details'}
        assert a.attrs[native.STAMP] == b.attrs[native.STAMP]


def test_a_detail_a_later_build_wrote_is_kept(tmp_path):
    path = detailed().save(str(tmp_path / 'p.hforge'))
    with h5py.File(path, 'r+') as f:
        held = json.loads(f['details'][()])
        del f['details']
        f['details'] = json.dumps({**held, 'fixture': 'Cube'})
    project = Project.open(path)
    project.set_details(operator='B. Tester')
    again = Project.open(project.save(str(tmp_path / 'again.hforge')))
    assert again.details == {**GIVEN, 'operator': 'B. Tester', 'fixture': 'Cube'}


@pytest.mark.parametrize('suffix', ['.hforge', '.mat', '.h5'])
def test_the_id_is_kept_with_the_details_and_is_none_of_them(tmp_path, suffix):
    project = detailed()
    project.identity = 'an-id'
    project.add('Table', Project.open(random_run(str(tmp_path / 'r')))['Channel Table'])
    opened = Project.open(project.save(str(tmp_path / f'p{suffix}')))
    assert (opened.identity, opened.details) == ('an-id', GIVEN)
    taker = Project()
    taker.import_file(str(tmp_path / f'p{suffix}'))
    assert (taker.identity, taker.details) == (None, GIVEN)


def test_a_file_with_an_id_opens_in_a_reader_that_knows_the_details_only(tmp_path):
    project = Project('Bench')
    project.identity = 'an-id'
    path = project.save(str(tmp_path / 'p.hforge'))
    with h5py.File(path, 'r') as f:
        # such a reader keeps a key it does not know, and the stamp says it may open the file
        assert json.loads(f['details'][()]) == {'id': 'an-id'}
        assert f.attrs[native.STAMP] == 1


def test_an_older_file_has_none_and_is_not_changed_by_opening():
    corpus = Path(fixture_path('hforge_corpus'))
    for path in sorted(corpus.glob('*.hforge')):
        if native.glance(path)['title'] is None:
            continue                              # one object, and no project
        project = Project.open(str(path))
        assert (project.details, project.identity) == ({}, None), path.name


def test_the_journal_says_them_again():
    project = detailed(display_units='in-slinch-lbf-s')
    line = project.journal[-1]
    assert line.startswith('project.set_details(')
    replayed = Project('Bench')
    exec(line, {'project': replayed})  # noqa: S102 - the line a script is made of
    assert replayed.details == project.details and replayed.display_units == 'in-slinch-lbf-s'


def test_an_empty_project_takes_a_files_details_and_another_keeps_its_own(tmp_path):
    path = detailed().save(str(tmp_path / 'p.hforge'))
    empty = Project()
    empty.import_file(path)
    assert empty.details == GIVEN
    mine = Project('Mine')
    mine.set_details(article='Panel')
    mine.import_file(path)
    assert mine.details == {'article': 'Panel'}


def summary_of(project):
    (name,) = [project.generate_report('random')]
    return re.sub('<[^>]+>', '', render_html(project[name], project, object_groups=project.object_groups))


def test_a_report_gives_the_projects_article_only_where_the_run_has_none(tmp_path):
    project = Project.open(nameless(tmp_path))
    assert NOT_RECORDED in summary_of(project)
    project.set_details(**GIVEN)
    page = summary_of(project)
    assert f'Bracket, part number 123-4, serial number 007 {project_details.BY_PROJECT}' in \
        html.unescape(page)
    # who ran it is for the run's own record to say
    assert 'A. Tester' not in page and 'Operator: not given when the run was set up' in page

    recorded = Project.open(a_run(tmp_path, operator='C. Tester', article='Housing'))
    recorded.set_details(**GIVEN)
    page = summary_of(recorded)
    assert 'C. Tester' in page and 'Housing' in page
    assert 'A. Tester' not in page and '123-4' not in page


def test_the_chronology_gives_the_article_and_names_no_operator(tmp_path):
    from hertzforge.report.runs import chronology

    project = Project.open(nameless(tmp_path))
    project.set_details(**GIVEN)
    (row,) = chronology(project).rows
    assert 'A. Tester' not in row.record.summary_line('Run')
    assert row.record.operator == NOT_RECORDED
    assert row.record.article.startswith('Bracket, part number')


def test_an_issued_report_keeps_the_details_it_was_issued_with(tmp_path):
    project = Project.open(nameless(tmp_path))
    project.set_details(article='Bracket A')
    report = project[project.generate_report('random')]
    report.features = [identity.FEATURE]
    project_was = render_html(report, project)
    assert 'Bracket A' in project_was
    identity.mark_issued(report, 'issued', project)
    issued = render_html(report, project)
    identity.record_issue(report, issued, b'%PDF-1')
    project.set_details(article='Bracket B')
    after = render_html(report, project)
    assert identity.content_hash(after) == identity.content_hash(issued)
    assert 'Bracket B' not in after
    # and one that is a draft still follows the project
    draft = Report('Draft', list(report.blocks))
    assert 'Bracket B' in render_html(draft, project)


def test_what_a_run_lacked_is_still_said_of_the_run(tmp_path):
    from hertzforge.report.run_records import field_value

    project = Project.open(nameless(tmp_path))
    project.set_details(**GIVEN)
    with project_details.reading(project.details):
        assert field_value(project.run_record, 'article').startswith('Bracket, part number')
        assert field_value(project.run_record, 'run_operator').startswith(
            'not given when the run was set up')
        assert 'operator, article' in field_value(project.run_record, 'missing')


def test_a_glance_reads_the_name_and_counts_the_runs(tmp_path):
    project = Project.open(random_run(str(tmp_path / 'one')))
    project.import_file(unfinished_run(str(tmp_path / 'two')))
    project.name = 'Two Runs'
    path = project.save(str(tmp_path / 'p.hforge'))
    assert native.glance(path) == {'title': 'Two Runs', 'id': None, 'runs': 2, 'tests': None}
    other = tmp_path / 'notes.txt'
    other.write_text('no project')
    assert native.glance(other) == {'title': None, 'id': None, 'runs': None, 'tests': None}


def test_the_run_of_a_project_is_shown_with_them(tmp_path):
    from hertzforge.service.show import show

    project = Project.open(nameless(tmp_path))
    project.set_details(**GIVEN)
    said = str(show(project, ['Run Record'], {}, None))
    assert 'Bracket, part number' in said and 'A. Tester' not in said


def test_a_report_names_only_members_an_earlier_build_reads(tmp_path):
    """One this build does not know stays on the page as written, so a report of a run that says who
    ran it and on what would say neither where an earlier build opens it."""
    project = Project.open(a_run(tmp_path, operator='C. Tester', article='Housing'))
    name = project.generate_report('random')
    text = ' '.join(block.get('text', '') for block in project[name].blocks)
    assert 'Record.run_operator}}' in text and 'Record.article}}' in text


def test_a_damaged_file_that_cannot_be_glanced_at_keeps_no_other_from_being_read(tmp_path):
    path = str(tmp_path / 'damaged.hforge')
    project = Project('Bench')
    project.add('Setup', TestSetup('random', {}))
    project.save(path)
    with h5py.File(path, 'r+') as f:
        del f['objects'][min(f['objects'])].attrs['kind']
    with pytest.raises(KeyError) as kept:          # the error is held, and what it stopped with it
        native.glance(path)
    read = threading.Event()

    def another():
        with h5py.File(path, 'r'):
            read.set()

    threading.Thread(target=another, daemon=True).start()
    try:
        assert read.wait(10)
    finally:
        del kept
