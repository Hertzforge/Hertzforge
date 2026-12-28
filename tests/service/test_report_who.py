"""Who accepted, discarded or wrote something in a report: a person, or an agent by name and
level, kept in the report and in the journal's line, and said in words wherever it is shown."""

from __future__ import annotations

import asyncio
import html
import json
import re

import pytest

from hertzforge import Project
from hertzforge.core import acts
from hertzforge.core.report import Report
from hertzforge.report import findings, first_form, identity, render_html, runs, skeleton
from hertzforge.report.viewer import read_viewer, viewer_html
from hertzforge.service import acting, agent_levels, projects
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import Connection, Service

from .test_hand_edits import run
from .test_specify_report_acceptance import derived, draws  # noqa: F401  (a fixture)
from .test_specify_report_acceptance import report as derived_report

FINDING, CHRONOLOGY = 'project.accept_finding', 'project.accept_chronology'
HELPER = acting.Agent('helper', agent_levels.PLAN)
STATION = 'at the station, not named, '
BY_HELPER = 'by an agent, helper, at Plan level, '
FEATURES = ('skeleton_sections', 'findings', 'run_sections')


def offer(project, number='D-1', text='It rang at 180 Hz'):
    findings.offer(project['Report'], number, findings.FactDraft(text, 'a reading'))


@pytest.fixture
def project():
    p = Project('Test')
    p.add('Report', Report('Report', [], features=list(FEATURES)))
    findings.add(p['Report'], 'deviation')
    offer(p)
    runs.offer(p['Report'], 'Two runs.')
    return p


def page(project):
    """The text of the page as it is printed: no color, no icon, no tag."""
    held = render_html(project['Report'], project)
    data = json.loads(held.split('<script id="data" type="application/json">')[1]
                      .split('</script>')[0].replace('<\\/', '</'))
    return html.unescape(re.sub('<[^>]+>', ' ',
                                ' '.join(b.get('html', '') for b in data['blocks'])))


def who_column(table):
    return {row[0]: dict(zip(table['columns'], row, strict=True))['Who Did It']
            for row in table['rows']}


def saved(project, tmp_path):
    path = tmp_path / 'saved.hforge'
    project.save(path)
    return Project.open(path)


def as_before(project):
    """The report as a file saved before anybody was recorded holds it."""
    for block in project['Report'].blocks:
        block.pop('acts', None)
        block.pop('log_discards', None)
        for entry in block.get('findings', ()):
            entry.pop('acts', None)


# ---- the two acts ----------------------------------------------------------------------

@pytest.mark.parametrize('asker, said, held', [
    (None, STATION, {'by': 'person'}),
    (HELPER, BY_HELPER, {'by': 'agent', 'name': 'helper', 'level': 'plan'}),
    (acting.Agent('helper', agent_levels.RUN), 'by an agent, helper, at Run level, ',
     {'by': 'agent', 'name': 'helper', 'level': 'run'}),
    (acting.Agent(' ', agent_levels.PLAN), 'by an agent, its name not known, at Plan level, ',
     {'by': 'agent', 'level': 'plan'}),
    ('helper', 'by an agent, helper, its level not known, ', {'by': 'agent', 'name': 'helper'})])
@pytest.mark.parametrize('decision, words', [('accept', 'Drafted fact accepted '),
                                             ('discard', 'Drafted fact discarded ')])
def test_a_finding_says_who_accepted_or_discarded_its_draft(
        project, tmp_path, asker, said, held, decision, words):
    (table,) = run(project, FINDING, asker, report='Report', number='D-1', decision=decision)
    (act,) = findings.find(project['Report'], 'D-1')['acts']
    assert {key: act[key] for key in held} == held and act['at']
    assert set(act) == {'act', 'at', 'of', *held}
    line = words + said + act['at']
    assert who_column(table)['D-1'] == line
    assert line in page(project)
    # in the journal's line, which replays it, and with the project's file
    assert f"'by': {held['by']!r}" in project.journal[-1] and act['at'] in project.journal[-1]
    assert line in page(saved(project, tmp_path))
    status = run(project, 'project.report_check', report='Report')[1]
    assert ['D-1', line] in [[row['label'], row['value']] for row in status['rows']]


@pytest.mark.parametrize('asker, said, logged', [
    (None, STATION, "by={'by': 'person', 'at': "),
    (HELPER, BY_HELPER, "by={'by': 'agent', 'name': 'helper', 'level': 'plan', 'at': ")])
def test_a_chronology_says_who_accepted_it(project, tmp_path, asker, said, logged):
    views = run(project, CHRONOLOGY, asker, report='Report')
    assert views[-1]['rows'][0]['value'].startswith('Accepted ' + said)
    assert logged in project.journal[-1]
    line = runs.who_accepted(project['Report'])
    assert line in page(project) and line in page(saved(project, tmp_path))
    status = run(project, 'project.report_check', report='Report')[1]
    assert ['Chronology', line] in [[row['label'], row['value']] for row in status['rows']]


def test_the_journals_line_does_the_act_again_as_who_did_it(project):
    report = project['Report']
    before = [dict(block) for block in report.blocks]
    run(project, FINDING, HELPER, report='Report', number='D-1')
    run(project, CHRONOLOGY, HELPER, report='Report')
    after = [dict(block) for block in report.blocks]
    lines, report.blocks = project.journal[-2:], before
    for line in lines:
        exec(line, {'project': project})  # noqa: S102
    assert report.blocks == after


@pytest.mark.parametrize('decision', ['accept', 'discard'])
def test_a_finding_of_the_run_log_says_who_decided(project, decision):
    report = project['Report']
    findings._keep_drafts(report, [{'number': 'A-1', 'kind': 'anomaly', 'fact': 'A rattle',
                                    'source': 'the log, entry #4', 'run': '2'}])
    tables = run(project, FINDING, HELPER, report='Report', number='A-1', offered='run_log',
                 decision=decision)
    if decision == 'accept':
        assert who_column(tables[0])['A-1'].startswith('Drafted fact accepted ' + BY_HELPER)
        assert findings.log_discards(report) == []
    else:
        assert who_column(tables[-1])['A-1'].startswith('Discarded ' + BY_HELPER)
        assert ('Anomaly A-1, offered from the run log (the log, entry #4), discarded '
                + BY_HELPER) in page(project)
    assert "'name': 'helper'" in project.journal[-1]


def test_words_changed_after_an_acceptance_are_not_read_as_accepted(project):
    run(project, FINDING, report='Report', number='D-1')
    run(project, CHRONOLOGY, report='Report')
    assert 'changed since' not in page(project)
    run(project, 'project.report_finding', HELPER, report='Report', number='D-1', fact='No.')
    skeleton.write(project['Report'], 'chronology', 'Three runs.')
    said = findings.find(project['Report'], 'D-1')
    accepted, written = findings.core.who_did(said)
    assert accepted.endswith('; the words have changed since')
    assert written.startswith('Fact written ' + BY_HELPER) and 'changed' not in written
    assert runs.who_accepted(project['Report']).endswith('; the words have changed since')


# ---- the approval of a finding ---------------------------------------------------------

def test_an_approval_or_a_status_says_who_wrote_it(project):
    run(project, 'project.report_finding', HELPER, report='Report', number='D-1',
        approval='Agreed', status='closed')
    said = page(project)
    assert 'Approval written ' + BY_HELPER in said and 'Status set ' + BY_HELPER in said
    # the same words sent again are still whoever wrote them
    run(project, 'project.report_finding', report='Report', number='D-1', approval='Agreed')
    assert STATION not in page(project)


# ---- a report from before ---------------------------------------------------------------

def test_a_file_from_before_says_not_recorded_and_never_a_person(project, tmp_path):
    run(project, FINDING, report='Report', number='D-1')
    run(project, 'project.report_finding', report='Report', number='D-1', approval='Agreed')
    run(project, CHRONOLOGY, report='Report')
    as_before(project)
    old = saved(project, tmp_path)
    said = page(old)
    assert ('Not recorded: who entered or accepted the fact of D-1; who wrote the approval of '
            'D-1.') in said
    assert 'Not recorded: who wrote or accepted the chronology.' in said
    assert 'a person' not in said and STATION not in said
    status = run(old, 'project.report_check', report='Report')[-1]
    assert all(row['value'].startswith('Not recorded: ') for row in status['rows'])
    # nothing is filled in by reading it
    assert 'acts' not in findings.find(old['Report'], 'D-1')


def test_a_report_issued_before_is_still_what_was_issued(project, monkeypatch):
    run(project, FINDING, report='Report', number='D-1')
    run(project, CHRONOLOGY, report='Report')
    as_before(project)
    report = project['Report']
    for features in (FEATURES, (*FEATURES, 'test_requirement', 'report_identity',
                                'flash_report')):
        report.features = list(features)
        now = [draw(report, project) for draw in (render_html, viewer_html)]
        held = [identity._first_form_hash(now[0]), first_form.digest(first_form.drawn(report, project))]
        assert 'Not recorded: ' in now[0]
        assert 'Not recorded: ' in str(read_viewer(now[1])['blocks'])
        with monkeypatch.context() as before:
            before.setattr(findings, 'not_recorded', lambda entries: '')
            before.setattr(runs, 'who_accepted', lambda report: '')
            then = [draw(report, project) for draw in (render_html, viewer_html)]
            was = [identity._first_form_hash(then[0]), first_form.digest(first_form.drawn(report, project))]
        assert 'Not recorded: ' not in then[0]
        assert held == was


def test_who_did_it_is_part_of_what_is_issued(project):
    before = identity.content_hash(render_html(project['Report'], project))
    findings.discard(project['Report'], 'D-1')
    plain = identity.content_hash(render_html(project['Report'], project))
    offer(project)
    findings.discard(project['Report'], 'D-1', 'person')
    assert len({before, plain, identity.content_hash(render_html(project['Report'],
                                                                 project))}) == 3


# ---- what the service knows ------------------------------------------------------------

class Client:
    """An installed client as the listener gives it, holding the seat at `level`."""

    def __init__(self, name, level):
        self.name, self.level = name, level

    async def standing(self, method, params):
        return self.level, True

    def guard(self, params):
        return None


@pytest.mark.parametrize('level, said', [(agent_levels.PLAN, 'plan'),
                                         (agent_levels.PREPARE, 'prepare')])
def test_a_request_records_the_level_it_was_admitted_at(project, level, said):
    connection = Connection(Service(workers=1), None)
    connection.project, connection.agent = projects.OpenProject(project), Client('helper', level)
    sent = []

    async def send(frame, *_args, **_kwargs):
        sent.append(frame)

    async def still(_op):
        return None

    connection.send, connection.heartbeat = send, still
    try:
        asyncio.run(connection.answer({'id': 1, 'method': 'op.run', 'params': {
            'op': FINDING, 'params': {'report': 'Report', 'number': 'D-1'}}}))
    finally:
        connection.service.close()
    (act,) = findings.find(project['Report'], 'D-1')['acts']
    assert (act['by'], act['name'], act['level']) == ('agent', 'helper', said)


def test_no_request_can_say_who_did_it(project):
    for op in (FINDING, CHRONOLOGY, 'project.report_finding'):
        with pytest.raises(ProtocolError):
            run(project, op, HELPER, report='Report', by='person')


# ---- inside a derivation nothing changes -----------------------------------------------

@pytest.mark.parametrize('level', sorted(agent_levels.NAMES))
def test_in_a_derivation_accepting_stays_a_persons_at_every_level(derived, level):  # noqa: F811
    derived_report(derived, draws('Drop A'))
    offer(derived)
    runs.offer(derived['Report'], 'Two drops.')
    asker, before = acting.Agent('helper', level), json.dumps(derived['Report'].blocks)
    for op, given in ((FINDING, {'number': 'D-1'}), (CHRONOLOGY, {}),
                      (FINDING, {'number': 'D-1', 'decision': 'discard'})):
        with pytest.raises(ProtocolError, match="a person's act") as refusal:
            run(derived, op, asker, report='Report', **given)
        assert refusal.value.reason == 'person_only'
    assert json.dumps(derived['Report'].blocks) == before
    assert agent_levels.OPERATIONS['project.accept_derivation_finding'] is None


# ---- the record itself -----------------------------------------------------------------

@pytest.mark.parametrize('by', ['default', 'robot', {}, {'name': 'helper'}, 3,
                                {'by': 'person', 'level': 'plan'},
                                {'by': 'agent', 'at': 'yesterday'}, {'by': 'agent', 'at': 5},
                                {'by': 'agent', 'approved_by': 'EF'}])
def test_who_did_it_is_refused_before_anything_changes(project, by):
    before = json.dumps(project['Report'].blocks)
    for call in (lambda: project.report_finding('Report', 'D-1', accept=True, by=by),
                 lambda: project.report_finding('Report', 'D-1', discard=True, by=by),
                 lambda: project.accept_chronology('Report', by=by)):
        with pytest.raises(ValueError):
            call()
    assert json.dumps(project['Report'].blocks) == before


def test_the_station_is_not_said_to_be_anyone():
    """Whoever reaches the station's own listener is taken as the person there; the words claim no
    more than that. A script that names a person is taken at its word."""
    at = '2026-11-02T10:00:00+00:00'
    said = acts.line('Accepted', acts.who({'by': 'person', 'at': at}))
    assert said == f'Accepted at the station, not named, {at}'
    named = acts.line('Accepted', acts.who({'by': 'person', 'name': 'EF', 'at': at}))
    assert named == f'Accepted by a person, EF, {at}'


# ---- the other acts on a report --------------------------------------------------------

IDENTITY = {'number': 'R-1', 'revision': 'A', 'laboratory': 'Lab', 'address': 'Here',
            'customer': 'Them', 'contact': 'EF', 'received': '1 Nov 2026',
            'tested': '2 Nov 2026', 'issued': '3 Nov 2026'}


@pytest.fixture
def identified(project):
    project['Report'].features = [*FEATURES, 'report_identity']
    return project


def identify(project, asker, *people):
    return run(project, 'project.report_identity', asker, source='Report', **IDENTITY,
               authorized=', '.join(people))


def status_of(project):
    return {(row['label'], row['value'])
            for row in run(project, 'project.report_check', report='Report')[-1]['rows']}


def issued(project):
    """The report as issued: its page, recorded."""
    report = project['Report']
    identity.mark_issued(report, 'issued')
    identity.record_issue(report, viewer_html(report, project, theme='light'), b'pdf')


def test_a_removed_finding_says_who_removed_it(project, tmp_path):
    tables = run(project, 'project.report_finding', HELPER, report='Report', number='D-1',
                 remove=True)
    said = 'Deviation D-1 removed ' + BY_HELPER
    assert findings.register(project['Report']) == []
    assert any(said in str(table) for table in tables)
    assert said in page(project) and said in page(saved(project, tmp_path))
    assert any(value.startswith(said) for _label, value in status_of(project))
    assert "'name': 'helper'" in project.journal[-1] or "'helper'" in project.journal[-2]


def test_each_person_authorizing_says_who_named_them(identified, tmp_path):
    identify(identified, None, 'EF; quality')
    identify(identified, HELPER, 'EF; quality', 'GH; test lead')
    first, second = identity.named(identified['Report'])
    assert first.startswith('EF; quality named ' + STATION)
    assert second.startswith('GH; test lead named ' + BY_HELPER)
    assert "'name': 'helper'" in identified.journal[-1]
    for held in (identified, saved(identified, tmp_path)):
        said = page(held)
        assert 'Named ' + STATION in said and 'Named ' + BY_HELPER in said
        assert ('Authorized by', second) in status_of(held)
    # taken off, nothing is said of them; put back by another, it is theirs
    identify(identified, HELPER, 'GH; test lead')
    identify(identified, HELPER, 'EF; quality', 'GH; test lead')
    assert identity.named(identified['Report'])[0].startswith('EF; quality named ' + BY_HELPER)


def test_a_name_from_before_is_not_recorded_and_leaves_the_issued_page(identified, monkeypatch):
    identified.report_identity('Report', **IDENTITY, authorized=['EF'])
    now = [draw(identified['Report'], identified) for draw in (render_html, viewer_html)]
    held = [identity._first_form_hash(now[0]), first_form.digest(first_form.drawn(identified['Report'], identified))]
    assert 'Not recorded: who named EF to authorize the report.' in now[0]
    assert ('Authorized by', 'EF, not recorded who named them') in status_of(identified)
    with monkeypatch.context() as before:
        before.setattr(identity, 'not_recorded', lambda report: '')
        then = [draw(identified['Report'], identified) for draw in (render_html, viewer_html)]
        was = [identity._first_form_hash(then[0]), first_form.digest(first_form.drawn(identified['Report'], identified))]
    assert 'Not recorded: who named' not in then[0]
    assert held == was


def test_an_amendment_says_who_made_it(identified, tmp_path):
    identify(identified, None, 'EF')
    issued(identified)
    run(identified, 'project.amend_report', HELPER, source='Report', where='Page 1', was='2',
        now='3', reason='', revision='B', number='')
    assert "'name': 'helper'" in identified.journal[-1]
    for held in (identified, saved(identified, tmp_path)):
        assert 'Amendment made ' + BY_HELPER in page(held)
        assert any(label == 'Amendment' and value.startswith('Amendment made ' + BY_HELPER)
                   for label, value in status_of(held))


def test_what_is_typed_on_a_flash_report_says_who_typed_it(identified, tmp_path):
    report = identified['Report']
    report.features = [*FEATURES, 'test_requirement', 'report_identity', 'flash_report']

    def flash_report(asker, **given):
        return run(identified, 'project.report_flash', asker, report='Report', **given)

    flash_report(None, opinions='EF: sound', condition='No damage')
    flash_report(HELPER, opinions='EF: sound; GH: loose', next_steps='Review')
    said = page(identified)
    assert 'Opinion of EF entered ' + STATION in said
    # an agent speaks for itself, whatever name it types
    mine = BY_HELPER.removeprefix('by ').rstrip(', ')
    assert f'Opinion, by {mine}:' in said and 'Opinion, by GH:' not in said
    assert 'Opinion, by EF:' in said and f'Opinion of {mine} entered {BY_HELPER}' in said
    assert 'Condition on release entered ' + STATION in said
    assert "'name': 'helper'" in identified.journal[-1]
    assert said == page(saved(identified, tmp_path))
    assert any(f'Opinion of {mine} entered {BY_HELPER}' in value
               for _label, value in status_of(identified))


def test_a_flash_report_from_before_is_not_recorded(identified):
    from hertzforge.report import flash

    report = identified['Report']
    report.features = [*FEATURES, 'test_requirement', 'report_identity', 'flash_report']
    flash.enter(report, opinions=[('EF', 'sound')], condition='No damage')
    said = page(identified)
    assert ('Not recorded: who entered "Condition on release"; who entered the opinion of EF.'
            in said)


@pytest.mark.parametrize('asker, by', [(HELPER, BY_HELPER), (None, STATION)])
def test_an_edit_in_the_report_editor_says_who_made_it(project, tmp_path, asker, by):
    from hertzforge.service import reports

    def operate(**given):
        return acting.running_as(asker, reports.operate, project, {'name': 'Report', **given})

    operate(op='title', value='Bracket')
    operate(op='title', value='Bracket, axis Z')
    operate(op='insert', kind='markdown')
    last = project['Report'].num_blocks - 1
    operate(op='text', at=last, value='Fine.')
    operate(op='remove', at=last)
    lines = [value for label, value in status_of(project) if label == 'Report editor']
    assert sorted(line.split(' ' + by)[0] for line in lines) == [
        f'Block {last + 1} inserted', f'Block {last + 1} removed',
        f'Text of block {last + 1} written', 'Title written']
    assert project.journal[-1].startswith('# ') and ' removed ' + by in project.journal[-1]
    assert sum('Title written' in line for line in project.journal) == 1
    assert {value for label, value in status_of(saved(project, tmp_path))
            if label == 'Report editor'} == set(lines)


def test_the_connection_tells_the_editor_who_asked(project):
    connection = Connection(Service(workers=1), None)
    connection.project = projects.OpenProject(project)
    connection.agent = Client('helper', agent_levels.PLAN)

    async def send(*_args, **_kwargs):
        return None

    connection.send = send
    try:
        asyncio.run(connection.answer({'id': 1, 'method': 'report.operate', 'params': {
            'name': 'Report', 'op': 'title', 'value': 'Bracket'}}))
    finally:
        connection.service.close()
    assert 'Title written ' + BY_HELPER in project.journal[-1]


# ---- an act on an issued report --------------------------------------------------------

def export(project, tmp_path):
    from hertzforge.service import reports

    return reports.export(project, {'name': 'Report', 'path': str(tmp_path / 'out.html'),
                                    'anyway': True})


@pytest.mark.parametrize('op, given, done', [
    (FINDING, {'number': 'D-1', 'decision': 'discard'}, 'Drafted fact of D-1 discarded '),
    (FINDING, {'number': 'D-1'}, 'Drafted fact of D-1 accepted '),
    (CHRONOLOGY, {}, 'Chronology accepted '),
    ('project.report_finding', {'number': 'D-1', 'remove': True}, 'Finding D-1 removed ')])
def test_an_act_on_an_issued_report_says_so_at_once_and_harms_nothing(
        identified, tmp_path, op, given, done):
    identify(identified, None, 'EF')
    issued(identified)
    assert export(identified, tmp_path)['path']
    views = run(identified, op, HELPER, report='Report', **given)
    stands = 'Report R-1, Revision A was issued on 3 Nov 2026 and stands as issued. '
    since = 'Recorded in the project since: ' + done + BY_HELPER
    change = 'The page changes only through an amendment: Amend, then Issue.'

    def said(held):
        (row,) = [row for view in held for row in view.get('rows', ())
                  if isinstance(row, dict) and row['label'] == 'Issued report']
        assert row['value'].startswith(stands + since) and row['value'].endswith(change)
        assert row['status'] == 'info'
        return row['value']

    words = said(views)
    for held in (identified, saved(identified, tmp_path)):
        assert said(run(held, 'project.report_check', report='Report')) == words
        with pytest.raises(ProtocolError) as refusal:
            export(held, tmp_path)
        assert words in str(refusal.value)
        for word in ('has changed', 'altered', 'damaged', 'does not match'):
            assert word not in str(refusal.value) and word not in words
        # what was issued is still on record as it was
        assert identity.value(held['Report'], 'status') == 'issued'
        assert len(identity.record(held['Report'])) == 1
    run(identified, 'project.amend_report', HELPER, source='Report', where='9', was='a draft',
        now='none', reason='', revision='B', number='')
    assert identity.since_issue(identified['Report']) == ''
    assert export(identified, tmp_path)['path']


def test_a_draft_says_nothing_of_an_issue(identified):
    views = run(identified, FINDING, HELPER, report='Report', number='D-1', decision='discard')
    assert 'Issued report' not in str(views) and identity.since_issue(identified['Report']) == ''
