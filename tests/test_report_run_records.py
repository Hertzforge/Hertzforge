"""Reports read run records: each of the nine golden run folders
(`schema/golden/runs/`, written by the control service's own tests on the
simulator) converts with `hertzforge.io.run_convert`, and its report's
runs block, its chronology and its template's blocks carry what the run
record holds: the level and level changes, the outcome in the record's
words, the operator, the article, the specification document and clause,
the counts each test keeps, SIM labeled SIM, and units on every number.
A project with no run record reports as before. Each block is also
falsified: a record changed on purpose changes what the block says, and
a record that lacks a fact makes the block say so."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil

import numpy as np
import pytest

import hertzforge
from hertzforge import Project
from hertzforge.core.data import TimeHistory
from hertzforge.core.report import TEMPLATE_BUILDERS, TEST_TEMPLATES
from hertzforge.core.run_record import RunRecord
from hertzforge.core.run_reports import RUN_REPORTS
from hertzforge.core.sine import LINEAR, LOG
from hertzforge.io import run_convert, run_folder
from hertzforge.report import _scalogram_candidates, render_html
from hertzforge.report import run_records as rec
from hertzforge.report import runs as rr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(ROOT, 'schema', 'golden', 'runs')

#: what each golden run's record holds, as the report must say it
EXPECTED = {
    'random': {'clause': 'clause 3.1', 'level': 0.0,
               'levels': '-3 dB at 19.0 s, 0 dB at 22.0 s',
               'counts': ('11 control loops', '3 spectra kept'),
               'outcome': 'completed: Test complete: 0.5 s held at full level'},
    'mimo_random': {'clause': 'clause 4.1', 'level': None,
                    'levels': 'no level change in the run record',
                    'counts': ('3 control loops', '3 law calls'),
                    'outcome': 'completed: The run completed its time at full level'},
    'sine': {'clause': 'clause 3.2', 'level': 0.0, 'levels': '0 dB at 18.0 s',
             'counts': ('4 sweep passes',), 'outcome': 'completed: Test complete'},
    'mixed': {'clause': 'clause 3.4', 'level': 0.0, 'levels': '0 dB at 11.0 s',
              'counts': (), 'outcome': 'completed: Test complete: the schedule finished'},
    'classical_shock': {'clause': 'clause 4.2', 'level': 0.0,
                        'levels': '-6 dB at 13.0 s, 0 dB at 16.0 s',
                        'counts': ('2 pulses fired', '2 pulses passed', '2 pulses logged'),
                        'outcome': 'completed: The schedule finished'},
    'srs': {'clause': 'clause 4.2', 'level': 0.0, 'levels': '0 dB at 17.0 s',
            'counts': ('2 pulses fired', '1 pulse passed'),
            'outcome': 'completed: The schedule finished'},
    'twr': {'clause': 'clause 4.2', 'level': 0.0,
            'levels': '-6 dB at 14.0 s, 0 dB at 20.0 s',
            'counts': ('3 plays', '1 playback play', '1 law call'),
            'outcome': 'completed: The playback schedule finished: 1 play at full level'},
    'recorder': {'clause': 'clause 4.2', 'level': None,
                 'levels': 'no level change in the run record',
                 'counts': ('1 recording',),
                 'outcome': 'stopped on command: Stopped by Operator at Shell'},
    'explorer': {'clause': 'clause 4.2', 'level': None,
                 'levels': 'no level change in the run record',
                 'counts': ('2 steering actions',),
                 'outcome': 'stopped on command: Stopped by Operator at Shell'},
}


@pytest.fixture(scope='module')
def projects(tmp_path_factory):
    out = {}
    for name in EXPECTED:
        folder = str(tmp_path_factory.mktemp('runs') / name)
        shutil.copytree(os.path.join(GOLDEN, name), folder)
        out[name] = Project.open(run_convert.convert(folder).path)
    return out


def _payload(html):
    data = html.split('<script id="data" type="application/json">')[1]
    return json.loads(data.split('</script>')[0].replace('<\\/', '</'))


def _page(project, report):
    html = render_html(report, project, object_groups=project.object_groups,
                       unit_system=hertzforge.SI)
    blocks = _payload(html)['blocks']
    text = ' '.join(re.sub(r'<[^>]+>', ' ', b.get('html', '')) for b in blocks
                    if b['kind'] == 'text')
    return html, blocks, re.sub(r'\s+', ' ', text)


def _report(project):
    record = project['Run Record']
    return TEMPLATE_BUILDERS[TEST_TEMPLATES[record.test]](project, project.object_groups)


# ---- the chronology and the runs block ---------------------------------------

@pytest.mark.parametrize('name', sorted(EXPECTED))
def test_the_chronology_reads_the_run_record(projects, name):
    project, expected = projects[name], EXPECTED[name]
    found = rr.chronology(project)
    # one run, however many streams the run has
    assert len(found.rows) == 1
    row = found.rows[0]
    assert row.record is not None
    assert set(row.together) | {row.name} == set(rr.histories(project))
    text = rr.draft(found)
    assert expected['outcome'] in text
    assert 'operator Operator; article Bracket; specification Example procedure, ' \
        f'{expected["clause"]}' in text
    assert 'SIM (simulator)' in text
    assert f'levels {expected["levels"]}' in text
    for count in expected['counts']:
        assert count in text
    assert 'Each run is read from the record the control service kept' in text
    # nothing is read from the signal: no running-RMS reading is claimed
    assert 'running RMS' not in text and 'Read from' not in text
    level = '' if expected['level'] is None else '0 dB'
    assert f'| {row.identity.run} |  | {level} |' in text


@pytest.mark.parametrize('name', sorted(EXPECTED))
def test_the_runs_block_takes_the_level_from_the_record(projects, name):
    project, expected = projects[name], EXPECTED[name]
    first = rr.histories(project)[0]
    found = rr.identity(project, first)
    assert found.level_db == expected['level']
    if expected['level'] is not None:
        assert found.source('level_db') == 'controller'
        assert '0 dB' in rr.heading(first, found)
    outcome = rr.outcomes(project)[first]
    assert outcome.text.startswith(expected['outcome'])


def test_a_project_with_no_run_record_reports_as_before(projects):
    """The same histories without their record are read from their signal
    and name, with the table and words of a project that never had one."""
    project = projects['random']
    bare = Project()
    for name in ('inputs', 'drives'):
        bare[name] = copy.deepcopy(project[name])
    found = rr.chronology(bare)
    assert len(found.rows) == 2 and all(row.record is None for row in found.rows)
    text = rr.draft(found)
    assert 'run record' not in text and 'Read from' not in text
    assert 'The time at level is read from the running RMS' in text
    assert rr.outcomes(bare) == {}
    # the level of a record with no run record is never the controller's
    assert rr.identity(bare, 'inputs').source('level_db') != 'controller'
    # and no Run section is added to a template's report
    report = TEMPLATE_BUILDERS['random'](bare, bare.object_groups)
    assert not any(b.get('text', '').startswith('## The Run\n') for b in report.blocks)


def test_runs_with_and_without_a_record_say_which_each_was_read_from(projects):
    project = projects['random']
    mixed = copy.deepcopy(project)
    mixed['extra'] = copy.deepcopy(project['inputs'])
    mixed['extra'].run_identity = None
    mixed.set_run_identity('extra', run='2')
    mixed.set_run_identity('inputs', start='')
    text = rr.draft(rr.chronology(mixed))
    assert '| Read from |' in text
    assert '| run record |' in text and '| signal levels |' in text
    assert 'A run marked "signal levels" has no run record' in text


# ---- the templates' blocks ---------------------------------------------------

@pytest.mark.parametrize('name', sorted(EXPECTED))
def test_each_template_carries_the_record_facts(projects, name):
    project, expected = projects[name], EXPECTED[name]
    report = _report(project)
    html, _blocks, text = _page(project, report)
    assert 'RunRecord' not in re.sub(r'class="[^"]*"', '', text)
    assert '{{@basis:RunRecord' not in html
    assert 'Operator: Operator' in text and 'Article: Bracket' in text
    assert f'Example procedure, {expected["clause"]}' in text
    assert 'Source: SIM (simulator)' in text
    assert expected['outcome'] in text
    for count in expected['counts']:
        assert count in text


def test_the_mixed_template_shows_each_part_with_its_unit(projects):
    _html, blocks, text = _page(projects['mixed'], _report(projects['mixed']))
    assert 'narrowband 1 at 417.373 Hz: 0.002566 g^2/Hz measured, 0.0025 g^2/Hz its ' \
        'reference, error +0.19 dB (at 6.5 s from engage, 0 dB)' in text
    # its level and its reference are over different lines: their ratio is not its error
    assert 'the floor: +0.07 dB from its reference, over the lines no tone or narrowband has' in text
    assert '0.3123' not in text
    assert 'tone 1: no point recorded' in text
    captions = [b.get('caption', '') for b in blocks]
    assert any(c.startswith('Floor with the tones taken out') for c in captions)
    assert any(c.startswith('Random part of the drive') for c in captions)


def test_the_explorer_template_gives_the_survey_and_steering(projects):
    _html, _blocks, text = _page(projects['explorer'], _report(projects['explorer']))
    assert '1 point (200 Hz 0 g peak); the highest 0 g peak at 200 Hz' in text
    assert 'at 4.0 s: steer: 0.1 V pk' in text
    assert 'channel 1 0 g rms' in text and 'measured frequency not recorded' in text


def test_the_recorder_template_gives_each_recording(projects):
    _html, _blocks, text = _page(projects['recorder'], _report(projects['recorder']))
    assert 'rec_0001: trigger level, 300 frames, 0.3 s, 100 frames before its trigger, ' \
        '0 gaps' in text
    assert 'row 1: mean 0 g, rms 0 g, peak 0 g' in text
    assert 'row 1 overload: 0.4755 reached 0.45' in text


def test_the_mimo_template_binds_its_owed_blocks_to_the_run(projects):
    project = projects['mimo_random']
    report = _report(project)
    _html, blocks, text = _page(project, report)
    assert 'condition number (dimensionless) of the identified transfer function over 4 ' \
        'lines runs from 4.709 to 6.926 at 166 Hz; the gate allowed at most 1000, and ' \
        'passed' in text
    assert "the control law's seed, before the loop engaged, asked for Shaker 1 0.4847 V " \
        'rms (ceiling 5 V rms)' in text
    assert 'over the run the drives played Shaker 1 0.576 V rms' in text
    assert 'Control 1 2.736 g rms against its reference 2.401 g rms, +1.13 dB' in text
    assert any(b.get('caption', '').startswith('Drive spectra') for b in blocks)
    owed = [b['text'] for b in report.blocks if b['kind'] == 'text'
            and b['text'].startswith(('## Drives', '## Conditioning'))]
    assert owed and not any('NOT YET WRITTEN' in t for t in owed)


def test_the_drive_prediction_is_the_seed_diagonal(projects):
    """The seed's rms, read by hand from the packed matrix: the first,
    fifth, eighth and tenth packed rows are the diagonal."""
    record = projects['mimo_random']['Run Record']
    seed = record.arrays['law_calls']['drive'][0]
    hand = np.sqrt(np.real(seed[[0, 4, 7, 9]]).sum(axis=1) * 2.0)
    text = rec.drive_prediction_text(record)
    for value in hand:
        assert f'{value:.4g} V rms' in text


def test_the_mimo_shock_template_says_what_waits_for_its_record(projects):
    project = projects['classical_shock']
    report = TEMPLATE_BUILDERS['mimo_shock'](project, project.object_groups)
    _html, blocks, text = _page(project, report)
    assert 'Verdicts NOT YET WRITTEN' in text
    assert 'which the control service does not write yet' in text
    assert any(b.get('caption', '').startswith('Measured shock response spectra')
               for b in blocks)
    # an empty project keeps the outline
    outline = TEMPLATE_BUILDERS['mimo_shock']({}, None)
    assert any('{{@basis:RunRecord.known_operator}}' in b.get('text', '')
               for b in outline.blocks)


@pytest.mark.parametrize('key', ['mixed_mode', 'explorer', 'recorder', 'mimo_shock', 'article_model'])
def test_the_new_templates_are_registered(key):
    from hertzforge.service import reports

    assert key in TEMPLATE_BUILDERS and key in reports.TEMPLATES
    assert key in TEST_TEMPLATES.values()


def test_the_service_picks_the_template_of_the_run(projects):
    from hertzforge.service import reports
    from hertzforge.service.protocol import ProtocolError

    project = copy.deepcopy(projects['recorder'])
    name = reports.generate(project, {'template': 'run', 'name': 'From the run'})
    assert project[name].title == 'Recording Report'
    with pytest.raises(ProtocolError, match='no run record'):
        reports.generate(Project(), {'template': 'run'})


def test_a_model_finder_run_is_reported_as_its_model_and_never_as_a_modal_test(tmp_path):
    from hertzforge.service import reports

    folder = str(tmp_path / 'smooth')
    shutil.copytree(os.path.join(GOLDEN, 'model_finder', 'smooth'), folder)
    project = Project.open(run_convert.convert(folder).path)
    name = reports.generate(project, {'template': 'run'})
    assert project[name].title == 'Article Model Report'
    text = '\n'.join(b.get('text', '') for b in project[name].blocks)
    assert 'Not in this project' in text and '## The Run' in text
    _html, _blocks, page = _page(project, project[name])
    assert '[no value' not in page and 'Modal Test' not in page


@pytest.mark.parametrize('name, title', [('mimo_sine', 'MIMO Sine Run Report'),
                                         ('mimo_twr', 'MIMO Time Waveform Replication Run Report'),
                                         ('mimo_mixed', 'MIMO Mixed Mode Run Report')])
def test_a_multiple_input_run_is_not_reported_as_its_single_input_counterpart(tmp_path, name, title):
    from hertzforge.service import reports

    folder = str(tmp_path / name)
    shutil.copytree(os.path.join(GOLDEN, name), folder)
    project = Project.open(run_convert.convert(folder).path)
    made = reports.generate(project, {'template': 'run', 'name': 'From the run'})
    assert project[made].title == title


# ---- falsifications: the blocks follow the record -----------------------------

def _changed(project, change):
    other = copy.deepcopy(project)
    change(other['Run Record'])
    return other


def test_a_changed_operator_article_and_clause_change_every_block(projects):
    def change(record):
        record.manifest['operator'] = 'Second Shift'
        record.manifest['article'] = 'Housing'
        record.manifest['specification'] = {'document': 'Other procedure', 'clause': '9'}
    project = _changed(projects['random'], change)
    text = rr.draft(rr.chronology(project))
    assert 'operator Second Shift; article Housing; specification Other procedure, ' \
        'clause 9' in text
    _html, _blocks, page = _page(project, _report(project))
    assert 'Operator: Second Shift' in page and 'Bracket' not in page


def test_a_record_with_no_end_says_the_run_did_not_end_cleanly(projects):
    def change(record):
        record.end = None
        record.manifest['complete'] = False
    project = _changed(projects['srs'], change)
    text = rr.draft(rr.chronology(project))
    assert 'did not end cleanly: the run record holds no end' in text
    assert 'completed' not in text


def test_what_an_abort_broke_off_is_in_the_outcome(projects):
    words = ('Not finished, left out: the burst 6.0 dB under the ceiling. It was aborted by A after '
             '3.2 s of drive. The reading nearest to a cut was gauge 1, 4.0 dB under its limit at '
             '143.00 Hz.')

    def change(record):
        record.end['end']['left_out'] = {'part': 'climb', 'burst': 2, 'message': words}
    project = _changed(projects['random'], change)
    assert words.rstrip('.') in rr.draft(rr.chronology(project))
    _html, _blocks, page = _page(project, _report(project))
    assert 'left out: the burst 6.0 dB under the ceiling' in page


def test_a_trip_and_a_hold_in_the_log_are_interruptions(projects):
    def change(record):
        record.log.append({'seq': 99, 'at_unix': record.log[-1]['at_unix'] + 1,
                           'frame': None, 'kind': 'state', 'text': 'running to held',
                           'data': {'from': 'running', 'to': 'held'}})
        record.log.append({'seq': 100, 'at_unix': record.log[-1]['at_unix'] + 1,
                           'frame': None, 'kind': 'trip', 'text': 'drive over its abort',
                           'data': {'level_db': -6.0}})
    project = _changed(projects['random'], change)
    text = rr.draft(rr.chronology(project))
    assert 'hold at 28.0 s: running to held; trip at 29.0 s: drive over its abort' in text


def test_the_pre_run_checks_are_neither_an_interruption_nor_an_operator_action(projects):
    """The pre-run checks entry, even one that warns, is the controller's
    advice at the review hold: the chronology lists it as no hold, trip,
    alarm or operator action, and does not print it."""
    def change(record):
        entry = next(e for e in record.log if e['kind'] == 'feasibility'
                     and 'checks' in (e.get('data') or {}))
        entry['text'] = 'pre-run checks: 1 warning. The drive at full level is over its ceiling.'
        entry['data']['checks'][0]['severity'] = 'warning'
    project = _changed(projects['random'], change)
    found = rec.facts(project['Run Record'])
    listed = (*found.holds, *found.resumes, *found.trips, *found.alarms,
              *found.overloads, *found.operator_actions)
    assert not [e for e in listed if e.kind == 'feasibility']
    assert any(e.kind == 'feasibility' and e.data.get('checks') for e in found.events)
    text = rr.draft(rr.chronology(project))
    assert 'pre-run checks' not in text and 'over its ceiling' not in text


def test_a_level_the_schedule_changed_is_not_an_operator_action(projects):
    # the Random record's ladder is the schedule's; a level sent by a seat
    # holder is an action, credited to whoever sent it
    record = projects['random']['Run Record']
    found = rr.facts(record)
    assert any(e.data.get('by') == 'schedule' for e in found.events)
    assert not any(e.data.get('by') == 'schedule' for e in found.operator_actions)

    def change(record):
        record.log.append({'seq': 99, 'at_unix': record.log[-1]['at_unix'] + 1,
                           'frame': None, 'kind': 'level',
                           'text': 'level -3.0 dB, from Bench agent (controller)',
                           'data': {'level_db': -3.0, 'by': 'Bench agent (controller)'}})
    changed = rr.facts(_changed(projects['random'], change)['Run Record'])
    assert [e.text for e in changed.operator_actions
            if e.kind == 'level'] == ['level -3.0 dB, from Bench agent (controller)']


def test_the_services_own_stops_are_not_operator_actions(projects):
    # a safe stop when nobody held control, one at shutdown and a sender the run
    # was never told of are the service's; a client's stop is an action
    entries = [
        ('state', 'stop began: the service (nobody held control)',
         {'action': 'stop', 'cause': 'safe_stop', 'by': 'the service (nobody held control)'}),
        ('operator', 'stop requested by the service (shutting down)',
         {'action': 'stop', 'by': 'the service (shutting down)'}),
        ('state', 'ended safe_stop: Nobody held control; the controlled stop ended the run.',
         {'outcome': 'safe_stop', 'by': 'the service (nobody held control)'}),
        ('state', 'stop began: a stop command from a sender the run was not told of',
         {'action': 'stop', 'by': 'a sender the run was not told of'}),
        ('state', 'stop began: a stop command from Bench agent (controller)',
         {'action': 'stop', 'by': 'Bench agent (controller)'}),
    ]

    def change(record):
        for kind, text, data in entries:
            record.log.append({'seq': record.log[-1]['seq'] + 1,
                               'at_unix': record.log[-1]['at_unix'] + 1, 'frame': None,
                               'kind': kind, 'text': text, 'data': data})
    changed = rr.facts(_changed(projects['random'], change)['Run Record'])
    added = {text for _kind, text, _data in entries}
    assert [e.text for e in changed.operator_actions if e.text in added] == [
        'stop began: a stop command from Bench agent (controller)']


def test_an_agent_note_is_no_operator_or_controller_event(projects):
    # an agent client's own note names its sender as a level change does, but it
    # is the agent's record of its reasoning: kept, listed apart, never an action
    entries = [
        ('agent_note', 'Bench agent: the third resonance moved; holding at -6 dB',
         {'time': '2026-12-09T10:00:00Z', 'action': 'observe', 'actor': 'Bench agent',
          'by': 'Bench agent (controller)', 'text': 'the third resonance moved'}),
        ('level', 'level -3.0 dB, from Bench agent (controller)',
         {'level_db': -3.0, 'by': 'Bench agent (controller)'}),
    ]

    def change(record):
        for kind, text, data in entries:
            record.log.append({'seq': record.log[-1]['seq'] + 1,
                               'at_unix': record.log[-1]['at_unix'] + 1, 'frame': None,
                               'kind': kind, 'text': text, 'data': data})
    changed = rr.facts(_changed(projects['random'], change)['Run Record'])
    added = {text for _kind, text, _data in entries}
    assert [e.text for e in changed.operator_actions if e.text in added] == [
        'level -3.0 dB, from Bench agent (controller)']
    listed = (*changed.holds, *changed.resumes, *changed.trips, *changed.alarms,
              *changed.overloads)
    assert not [e for e in listed if e.kind == 'agent_note']
    assert [e.data['action'] for e in changed.agent_notes] == ['observe']


def test_a_sequence_entry_is_no_operator_action(projects):
    # the sequence runner's entries name the series' starter as their sender, but
    # they are the series' record: never counted as an operator's action
    entries = [
        ('sequence', 'step 1 of 2: run random',
         {'action': 'sequence', 'sequence': 'two lengths', 'step': 0,
          'by': 'Bench agent (agent)'}),
        ('level', 'level -3.0 dB, from Operator',
         {'level_db': -3.0, 'by': 'Operator'}),
    ]

    def change(record):
        for kind, text, data in entries:
            record.log.append({'seq': record.log[-1]['seq'] + 1,
                               'at_unix': record.log[-1]['at_unix'] + 1, 'frame': None,
                               'kind': kind, 'text': text, 'data': data})
    changed = rr.facts(_changed(projects['random'], change)['Run Record'])
    added = {text for _kind, text, _data in entries}
    assert [e.text for e in changed.operator_actions if e.text in added] == [
        'level -3.0 dB, from Operator']


def test_the_controller_lost_and_back_notes_are_no_operator_actions(projects):
    # the service's notes that the controller's connection was lost, that
    # control is back, and that a hand-off's scope ended name the client they
    # are about in `by`: not a sender
    entries = [
        ('note', ('controller lost: Operator closed its connection; the run goes on, and '
                  'stops with its controlled stop in 30 s unless control is claimed'),
         {'action': 'controller_lost', 'by': 'Operator closed its connection'}),
        ('note', 'controller back: Operator holds control again',
         {'action': 'controller_back', 'by': 'Operator'}),
        ('note', 'the run scope ended with its run: the seat returns to Operator',
         {'action': 'run_scope_ended', 'by': 'Bench (agent)', 'to': 'Operator'}),
        ('note', 'the series scope ended with its last run: the seat returns to Operator',
         {'action': 'series_scope_ended', 'by': 'Bench (agent)', 'to': 'Operator'}),
        ('level', 'level -3.0 dB, from Operator',
         {'level_db': -3.0, 'by': 'Operator'}),
    ]

    def change(record):
        for kind, text, data in entries:
            record.log.append({'seq': record.log[-1]['seq'] + 1,
                               'at_unix': record.log[-1]['at_unix'] + 1, 'frame': None,
                               'kind': kind, 'text': text, 'data': data})
    changed = rr.facts(_changed(projects['random'], change)['Run Record'])
    added = {text for _kind, text, _data in entries}
    assert [e.text for e in changed.operator_actions if e.text in added] == [
        'level -3.0 dB, from Operator']
    # still in the run's events, as before
    assert {e.data.get('action') for e in changed.events if e.text in added} >= {
        'controller_lost', 'controller_back', 'run_scope_ended', 'series_scope_ended'}


def test_the_service_senders_are_the_services_own():
    # the report's list is the one the service names in its run logs
    with open(os.path.join(ROOT, 'crates', 'sds-control', 'src', 'session.rs'),
              encoding='utf-8') as f:
        session = f.read()
    consts = dict(re.findall(r'pub const ([A-Z_]+): &str = "([^"]*)";', session))
    names = re.search(r'pub const SERVICE_SENDERS: \[&str; \d+\] = \[([^\]]*)\];',
                      session).group(1)
    assert rec.SERVICE_SENDERS == {consts[n.strip()] for n in names.split(',')}


def test_a_record_with_no_identification_leaves_the_conditioning_owed(projects):
    def change(record):
        record.arrays.pop('identification')
        record.arrays.pop('law_calls')
        record.end = {**record.end, 'report': None}
    project = _changed(projects['mimo_random'], change)
    report = _report(project)
    conditioning = next(b['text'] for b in report.blocks
                        if b.get('text', '').startswith('## Conditioning'))
    assert 'NOT YET WRITTEN' in conditioning
    drives = next(b['text'] for b in report.blocks
                  if b.get('text', '').startswith('## Drives'))
    assert 'drive prediction, from the run record' not in drives


def test_a_hardware_run_is_not_labeled_sim_and_no_label_is_never_guessed(projects):
    hardware = _changed(projects['random'], lambda r: setattr(r, 'source', 'HARDWARE'))
    text = rr.draft(rr.chronology(hardware))
    assert 'Random run r-0001, HARDWARE;' in text and 'SIM' not in text
    unlabeled = _changed(projects['random'], lambda r: setattr(r, 'source', None))
    assert 'source not stated in the run record' in rr.draft(rr.chronology(unlabeled))


def test_a_history_with_no_group_has_no_record():
    history = TimeHistory(abscissa=np.arange(4) / 4.0, ordinate=np.zeros((1, 4)),
                          response_dof=['1X+'], ordinate_dim=['acceleration'],
                          ordinate_unit=['g'])
    project = Project()
    project['h'] = history
    project['Run Record'] = RunRecord({'test': 'random'}, {}, {})
    assert rec.record_of(project, 'h') is None


def test_a_band_of_a_few_lines_has_no_octave_scale_to_read(projects):
    """A run controlled on four lines inside one third-octave band has no
    octave cells to read a scale from: the reading says none, where it
    raised before and took the whole MIMO report with it."""
    from hertzforge.core.compliance import comparison_scale_db, read_scale_db

    project = projects['mimo_random']
    spec, measured = project['Specification'], project['control_spectra']
    assert read_scale_db(spec, measured) is None
    assert comparison_scale_db(spec, measured) == 0


def test_the_mimo_comparison_draws_the_controlled_spectra(projects):
    """On a converted MIMO Random run the control matrix is the run's
    controlled spectra, not the identification's spectral matrices,
    which come first in the project."""
    from hertzforge.core.report import resolve_binding

    project = projects['mimo_random']
    assert resolve_binding('@basis:Psd', project, project.object_groups) == \
        'identification_response'
    report = _report(project)
    compared = [b for b in report.blocks if b['kind'] != 'table'
                and b.get('specification') == '@basis:Specification'
                or (b['kind'] == 'bars' and b.get('mode') in ('error', 'lines'))]
    assert compared
    for block in compared:
        assert block.get('source') == 'control_spectra' or \
            block.get('measured') == 'control_spectra'
    _html, blocks, _text = _page(project, report)
    assert any(b.get('caption', '').startswith('Control against specification')
               for b in blocks)


# ---- which kept spectrum the comparison reads ----------------------------------

def _comparison(blocks, caption):
    return next(b for b in blocks if b.get('caption', '').startswith(caption))


def _kept(project, why):
    """The block label of the control spectrum the run kept for `why`."""
    lines = project['Run Record'].results['control_psd']['records']
    return [f'record {line["index"]}' for line in lines if line['why'] == why]


def test_the_random_comparison_reads_the_full_level_estimate(projects):
    """A completed Random run keeps its spectra before each level change, once at full level before
    the controlled stop ramps down, and at its end. The report compares the controller's estimate
    of the full-level one with the specification, and says what it is."""
    project = projects['random']
    assert _kept(project, 'full_level') == ['record 1']
    held = np.asarray(project['Run Record'].arrays['control_psd']['composite'][1], dtype=float)
    _html, blocks, _text = _page(project, _report(project))
    figure = _comparison(blocks, 'Control against specification')
    assert figure['caption'].endswith('the control estimate at full level')
    measured = next(c for c in figure['curves'] if c['label'].startswith('measured'))
    assert np.allclose(measured['y'], np.log10(held * 9.80665 ** 2), atol=1e-5)


def test_a_run_with_no_full_level_spectrum_judges_nothing(projects):
    """An aborted run kept no spectrum at full level: the highest level it kept is drawn, said to be
    that, and not judged."""
    def change(record):
        for line in record.results['control_psd']['records']:
            if line['why'] == 'full_level':
                line['why'] = 'level'
            line['level_db'] = min(line['level_db'], -3.0)
        record.end['outcome']['spectra'] = None
    project = _changed(projects['random'], change)
    assert _kept(project, 'full_level') == []
    _html, blocks, _text = _page(project, _report(project))
    figure = _comparison(blocks, 'Control against specification')
    assert 'kept at -3 dB, which the run did not judge' in figure['caption']
    assert 'readouts' not in figure['channels'][0]


# ---- the outcome summary -------------------------------------------------------

#: what each golden run's outcome summary must say in its report
OUTCOME = {
    'random': 'control estimate: 9 of 9 lines within the alarm limits -3/+3 dB, worst +0.82 dB at 120 Hz',
    'sine': (('control composite: 12 of 12 points within -1.5/+1.5 dB, worst -0.28 dB at '
              '312.527 Hz'),
             "24 points in the controller's settle window, not judged"),
    'mixed': 'floor: 12 of 12 lines within the alarm limits -3/+3 dB, worst +0.81 dB at 128 Hz',
    'classical_shock': ('control channel 1: 1 of 1 pulse within its tolerance, worst '
                        'pulse 2 with 0.4% error'),
    'srs': 'control channel 1: 7 of 7 bands within -3/+3 dB, worst +2.31 dB at 634.96 Hz',
    'twr': (('control channel 1: 1 of 1 play within the 5.5% rms gate, worst play 3 with '
             '5.03% rms error'),
            '1 earlier play at full level, not judged (1 within the gate)'),
    'recorder': 'nothing was judged against a tolerance',
}


@pytest.mark.parametrize('name', sorted(OUTCOME))
def test_the_outcome_summary_is_read_and_reported(projects, name):
    with open(os.path.join(GOLDEN, name, 'end.json'), encoding='utf-8') as f:
        kept = json.load(f)['outcome']
    assert run_folder.read(os.path.join(GOLDEN, name)).outcome_summary == kept
    project = projects[name]
    summary = project['Run Record'].outcome_summary
    assert summary == kept
    assert summary['reason'] in ('completed', 'stop')
    # Who ended it is kept for a stop, an abort or a safe stop.
    assert (summary['by'] is not None) == (summary['reason'] == 'stop')
    _html, _blocks, text = _page(project, _report(project))
    met = text.split('Against its tolerances: ')[1]
    expected = OUTCOME[name] if isinstance(OUTCOME[name], tuple) else (OUTCOME[name],)
    for words in expected:
        assert words in met.split(' What the record lacked')[0]


def test_a_changed_outcome_summary_changes_what_the_report_says(projects):
    def missed(record):
        record.end['outcome']['judged'][0]['within'] = 7
    text = rec.outcome_summary_text(_changed(projects['random'], missed)['Run Record'])
    assert 'control estimate: 7 of 9 lines within' in text

    def gone(record):
        del record.end['outcome']
    project = _changed(projects['random'], gone)
    assert project['Run Record'].outcome_summary is None
    _html, _blocks, text = _page(project, _report(project))
    assert 'Against its tolerances: the outcome summary is not in the run record' in text


# ---- a run opened into a project that held other records first ----------------------------------

def _beside(run, *others):
    """The run's objects in a project after `others`, in the group the run came in."""
    project = Project('Life')
    for name, obj in others:
        project.add(name, obj)
    for name, obj in run.items():
        project.add(name, obj)
    project.object_groups.extend(copy.deepcopy(run.object_groups))
    return project


def _field(rate=100.0, count=500):
    return TimeHistory(np.arange(count) / rate, np.random.default_rng(0).standard_normal((1, count)),
                       response_dof=['9Z+'], ordinate_dim=['acceleration'], ordinate_unit=['g'])


@pytest.mark.parametrize('name', ['mimo_random', 'random', 'srs', 'twr', 'mixed', 'sine'])
def test_a_runs_report_is_of_its_own_records_and_not_of_those_before_it(projects, name):
    from hertzforge.core.report import resolve_binding

    project = _beside(projects[name], ('Field Flight', _field()))
    report = project[project.generate_report(TEST_TEMPLATES[name])]
    own = set(project.object_groups[0]['members'])
    bound = {resolve_binding(block.get(key), project, project.object_groups)
             for block in report.blocks for key in ('source', 'measured', 'specification')
             if block.get(key)}
    assert bound and bound - {None} <= own
    _html, _blocks, text = _page(project, report)
    assert '9Z+' not in text and 'no value for' not in text


def test_a_section_of_what_the_run_did_not_record_is_left_out(projects):
    from hertzforge.core.data import Frf

    x = np.arange(1.0, 20.0)
    frf = Frf(x, np.ones((1, x.size), dtype=complex), response_dof=['9Z+'], reference_dof=['1Z+'],
              ordinate_dim=['acceleration/force'], ordinate_unit=['g/N'])
    run = Project('Run')
    for name, obj in projects['random'].items():
        if not isinstance(obj, Frf):
            run.add(name, obj)
    run.object_groups.append({'members': list(run), 'role': None, 'name': 'run'})
    project = _beside(run, ('Shop FRF', frf))
    report = project[project.generate_report('random')]
    assert not any('Frf' in str(block.get('source', '')) for block in report.blocks)


def test_the_project_with_a_basis_is_read_by_it(projects):
    from hertzforge.core.report import resolve_binding

    project = _beside(projects['random'], ('Field Flight', _field()))
    project.object_groups.append({'members': ['Field Flight'], 'role': 'Basis', 'name': 'Basis'})
    assert resolve_binding('@basis:TimeHistory', project, project.object_groups) == 'Field Flight'


def test_the_specification_a_run_was_seeded_from_is_in_its_report(projects):
    def seeded(record):
        record.manifest.pop('specification', None)
        record.manifest['notes'] = ('A line of the operator\'s.\nSetup seeded from "Gust", '
                                    'revision A, which is superseded by revision B.')
    project = _changed(projects['mimo_random'], seeded)
    _html, _blocks, text = _page(project, _report(project))
    assert ('Specification: "Gust", revision A, which is superseded by revision B, by its setup'
            in text)


def test_a_fact_nobody_gave_is_among_what_the_record_lacked(projects):
    def bare(record):
        for key in ('operator', 'article', 'specification', 'notes'):
            record.manifest.pop(key, None)
    record = _changed(projects['mimo_random'], bare)['Run Record']
    assert rec.field_value(record, 'missing') == 'operator, article, specification not given'
    assert rec.field_value(projects['mimo_random']['Run Record'], 'missing') == 'nothing'


def test_a_shock_run_that_never_reached_full_level_does_not_say_its_pulses_did(projects):
    def held(record):
        record.end['outcome'].update(judged=[], all_within=None, full_level_s=None)
    text = rec.outcome_summary_text(_changed(projects['classical_shock'], held)['Run Record'])
    assert text.startswith('nothing was judged: ')


def test_two_inputs_at_one_point_are_two_channels_of_a_runs_own_recording():
    from hertzforge.core.runs import RunIdentity
    from hertzforge.report import _field_value

    t = np.arange(8) / 8
    twice = TimeHistory(t, np.ones((2, 8)), ['1Z+', '1Z+'], ordinate_dim=['acceleration'] * 2,
                        ordinate_unit=['g'] * 2)
    from hertzforge.units import DEFAULT_SYSTEM as us
    # repeats of one channel, until it is known the records were taken together
    assert _field_value(twice, 'num_inputs', us) == '1'
    twice.run_identity = RunIdentity(run='r-0001', sources=(('run', 'controller'),))
    assert _field_value(twice, 'num_inputs', us) == '2'


def test_a_run_record_on_screen_names_its_clock_and_says_its_levels_and_hold(projects):
    from hertzforge.service import show

    record = projects['random']['Run Record']
    shown = {label: rec.field_value(record, field) for label, field in show.RUN_FACTS}
    assert '(UTC' in shown['Started'] and 'T' not in shown['Started'].split(' (')[0]
    assert 'recorded time from the start of the run' in shown['Levels']
    # one hold, said once: the judgment does not count the ramp to full level as time there
    assert re.match(r'[\d.]+ s, from ', shown['At full level'])
    assert 's at full level' not in shown['Against its tolerances']
    assert 'control_psd' not in shown['Against its tolerances']


def test_the_energy_in_time_is_read_from_a_pulse_at_the_highest_level(projects):
    """The scalogram of an SRS run read the first row of its history, the pulse fired lowest."""
    from hertzforge.report.run_shock import highest_fired

    project = projects['srs']
    record = next(obj for obj in project.values() if type(obj).__name__ == 'RunRecord')
    block = next(each for each in RUN_REPORTS['srs'](project, project.object_groups).blocks
                 if each.get('mode') == 'scalogram')
    assert block['pulse'] in highest_fired(record)[1]
    source = project[block['source']]
    assert source.block[_scalogram_candidates(block, source)[0]] == f'pulse {block["pulse"]}'


def test_a_logarithmic_sweep_is_drawn_on_a_log_frequency_axis(projects):
    project = copy.deepcopy(projects['sine'])
    spec = next(obj for obj in project.values() if type(obj).__name__ == 'SineSweepSpecification')
    for kind, wanted in ((LOG, True), (LINEAR, False)):
        for tone in spec.tones:
            tone.segment_type = np.full_like(tone.segment_type, kind)
        drawn = [each for each in RUN_REPORTS['sine'](project, project.object_groups).blocks
                 if each.get('names_curves') == 'Tracked level']
        assert drawn and all(bool(each.get('log_frequency')) is wanted for each in drawn)


def test_the_report_of_a_run_is_called_by_its_run(projects):
    """Reports of several runs were listed as Report, Report (2), Report (3)."""
    from hertzforge.service import reports

    project = copy.deepcopy(projects['srs'])
    run = next(name for name, obj in project.items() if isinstance(obj, RunRecord))
    group = next(each['name'] for each in project.object_groups if run in each['members'])
    assert reports.generate(project, {'template': 'run', 'run': run}) == f'Report of {group}'
    assert reports.generate(project, {'template': 'run', 'run': run, 'name': 'Mine'}) == 'Mine'
