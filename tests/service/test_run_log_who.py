"""Who made an entry of the run log, beside the author typed on it: an agent types whatever
initials it is given, so the typed author alone says nothing about who entered it."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from hertzforge.core import run_log
from hertzforge.core import run_log_model as model
from hertzforge.core.report import Report
from hertzforge.core.run_log import RunLog
from hertzforge.core.run_log_export import machine_log_csv, to_csv, to_text
from hertzforge.core.run_log_extract import take
from hertzforge.core.run_log_model import OwedLine
from hertzforge.report import flash
from hertzforge.service import acting, agent_levels, projects, run_logs
from hertzforge.service.server import Connection, Service

from .test_run_log_events_service import project  # noqa: F401

HELPER = acting.Agent('helper', agent_levels.PREPARE)
BY_HELPER = "entered by an agent, helper, at Prepare level, as author 'KC'"
AT_STATION = "entered at the station, not named, as author 'KC'"
UNKNOWN = "who entered it not recorded, author 'KC'"


@pytest.fixture
def keeper(tmp_path):
    keeper = run_logs.Keeper()
    keeper.new(str(tmp_path / 'floor.hflog'), 'Bracket')
    yield keeper
    keeper.close()


def note(keeper, asker, text='Fan on', form='note', **values):
    return acting.running_as(asker, run_logs.request, keeper, 'runlog.write', {
        'form': form, 'values': values, 'text': text, 'author': 'KC'})


@pytest.mark.parametrize('asker, said, held', [
    (HELPER, BY_HELPER, {'by': 'agent', 'name': 'helper', 'level': 'prepare'}),
    (None, AT_STATION, {'by': 'person'})])
def test_an_entry_says_who_made_it_beside_the_typed_author(keeper, asker, said, held):
    row = note(keeper, asker)['log']['rows'][-1]
    assert row['line'].endswith(said)
    entry = keeper.log.entries[-1]
    assert entry.author == 'KC'
    assert {key: value for key, value in entry.entered_by.items() if key != 'at'} == held
    assert said in to_text(keeper.log)
    assert said.split(', as author')[0].removeprefix('entered ') in to_csv(keeper.log)
    # in the file, inside the entry's hash
    again = RunLog.read(keeper.log.path)
    assert again.entries[-1].entered_by == entry.entered_by and again.verify().ok
    stored = json.loads(Path(keeper.log.path).read_text(encoding='utf-8').splitlines()[-1])
    del stored['entered_by']
    assert run_log._hash_v1(stored) != stored['hash']


def test_a_correction_says_who_made_it(keeper):
    note(keeper, None, form='person in', person='EF')
    acting.running_as(HELPER, run_logs.request, keeper, 'runlog.write', {
        'form': 'correct', 'target': 1, 'values': {'person': 'EG'}, 'text': 'Wrong',
        'author': 'KC'})
    row = run_logs.request(keeper, 'runlog.state', {})['log']['rows'][0]
    assert AT_STATION in row['line'] and BY_HELPER in row['corrections'][0]


def test_every_entry_of_a_form_and_the_next_request_are_told_apart(keeper):
    values = {'title': 'Bracket', 'test_kind': 'Random Vibration'}
    note(keeper, HELPER, form='open test', **values)
    note(keeper, None)
    first, *_, last = keeper.log.entries
    assert first.entered_by['by'] == 'agent' and last.entered_by == {
        'by': 'person', 'at': last.entered_by['at']}
    assert BY_HELPER not in run_logs.entry_line(last)
    assert str(OwedLine('k', 'Chain', first)).startswith(f'[x] Chain: {BY_HELPER}, ')


def test_a_runs_event_says_who_accepted_it(keeper, project):  # noqa: F811
    events = run_logs.request(keeper, 'runlog.run_events', {'record': 'Run Record'}, project)
    index = next(e['index'] for e in events['events'] if e['kind'] == 'run_stop')
    done = acting.running_as(HELPER, run_logs.request, keeper, 'runlog.accept_event', {
        'record': 'Run Record', 'index': index, 'author': 'KC', 'test': 1, 'run': 1,
        'axis': 'Z'}, project)
    assert done['log']['rows'][-1]['line'].endswith(BY_HELPER)
    assert keeper.log.entry(done['entry']).entered_by['name'] == 'helper'


def test_an_entry_from_before_is_not_recorded(tmp_path):
    with RunLog.create(tmp_path / 'old.hflog', title='Bracket') as log:
        log.append('note', author='KC', text='Fan on')
        log.append('abort', author='KC', fields={'stop': 'power loss'})
    stored = (tmp_path / 'old.hflog').read_text(encoding='utf-8')
    assert 'entered_by' not in stored
    old = RunLog.read(tmp_path / 'old.hflog')
    assert old.verify().ok and old.entries[0].entered_by is None
    assert run_logs.entry_line(old.entries[0]).endswith(UNKNOWN)
    assert to_text(old).count('who entered it not recorded') == 2
    assert to_csv(old).count('not recorded') == 2 and 'not recorded' in machine_log_csv(old)


def test_no_request_can_say_who_entered_it(keeper):
    acting.running_as(HELPER, run_logs.request, keeper, 'runlog.write', {
        'form': 'note', 'values': {}, 'text': 'x', 'author': 'KC', 'entered_by': 'person'})
    assert keeper.log.entries[-1].entered_by['name'] == 'helper'


def test_an_agents_opinion_is_not_the_typed_authors_on_the_flash_page(keeper):
    note(keeper, None, form='open test', title='Bracket', test_kind='Random Vibration')
    note(keeper, HELPER, form='opinion', opinion='Looks sound', to='EF')
    extract = take(keeper.log.path, test=1)
    report, objects = Report('Flash'), {'Log': extract}
    parts = dict(flash.log_lines(report, extract)[0])
    assert parts['Opinions logged'] == [
        'by KC (entered by an agent, helper, at Prepare level) to EF: Looks sound']
    assert flash._opinions_unrecorded(report, objects) == ''


def test_an_old_opinion_leaves_an_issued_flash_page_as_it_was(tmp_path):
    with RunLog.create(tmp_path / 'old.hflog') as log:
        model.open_test(log, author='KC', test_kind='Random Vibration',
                        header={'title': 'Bracket'})
        model.append(log, 'opinion_given', author='KC', test=1, fields={'opinion': 'Sound'})
    extract = take(tmp_path / 'old.hflog')
    report = Report('Flash')
    assert dict(flash.log_lines(report, extract)[0])['Opinions logged'] == ['by KC: Sound']
    blocks = flash.page_blocks(report, {'Log': extract})
    (said,) = [block for block in blocks if block.get('unrecorded')]
    assert 'Not recorded: who entered the logged opinion #2.' in said['html']


class Client:
    name, level = 'helper', agent_levels.PREPARE

    async def standing(self, method, params):
        return self.level, True

    def guard(self, params):
        return None


def test_the_connection_says_who_entered_it(keeper, project):  # noqa: F811
    connection = Connection(Service(workers=1), None)
    connection.project, connection.agent = projects.OpenProject(project), Client()
    connection.run_log = keeper
    sent = []

    async def send(frame, *_args, **_kwargs):
        sent.append(frame)

    connection.send = send
    try:
        asyncio.run(connection.answer({'id': 1, 'method': 'runlog.write', 'params': {
            'form': 'note', 'values': {}, 'text': 'Fan on', 'author': 'KC'}}))
    finally:
        connection.service.close()
    assert keeper.log.entries[-1].entered_by['name'] == 'helper', sent
