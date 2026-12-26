"""What a derivation rests on, renamed: an event of the life, a source, a channel table. A new name
is no change, in an open derivation and in an issued one, however it is asked about."""

from __future__ import annotations

import copy

import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core.derivation import findings, life_since, replay
from hertzforge.service import ops_specify_mission as om
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.specify_status import status

from .specify_clients import Client
from .specify_states import RECORD, flat, life_of
from .test_hand_edits import asked
from .test_specify_changed_inputs import released as linked  # noqa: F401 (a fixture)
from .test_specify_mission import (
    LIFE,
    TEST,
    accept,
    last,
    make,
    noise,
    project,  # noqa: F401 (a fixture)
    run,
)

EDIT = 'project.edit_environment_event'


def renamed(p, event, name):
    run(p, EDIT, environment='Life', event=event, new_name=name)


def waits(p):
    record, life = p['Record'], p['Life']
    return [each[1] for each in findings(p, record, life, life.event(record.event))]


def as_issued(p, name='Record'):
    said, held = replay(p, p[name]), status(p, name, False)
    plan = [each for each in run(p, 'project.plan_specifications', environment='Life')
            if 'Now' in each['columns']]
    return (said['matches'], said['sources_changed'], held['issued']['inputs_changed'],
            [row[-1] for table in plan for row in table['rows']])


def issue(p, specification):
    accept_no_check(p)
    run(p, 'project.issue_derivation', with_open=True, derivation='Record', specification=specification,
        by='A. Person')


@pytest.mark.parametrize('swapped', [False, True])
def test_an_open_derivation_follows_the_events_of_its_life(project, swapped):  # noqa: F811
    make(project, om.TEST, test_duration=600.0, events='Cruise\nClimb', **TEST)
    accept_no_check(project)
    if swapped:
        for old, new in (('Climb', 'X'), ('Cruise', 'Climb'), ('X', 'Cruise')):
            renamed(project, old, new)
    else:
        renamed(project, 'Climb', 'Ascent')
        renamed(project, 'Cruise', 'Transit')
    own, other = ('Climb', 'Cruise') if swapped else ('Transit', 'Ascent')
    assert project['Record'].event == own and waits(project) == []
    assert last(project)['params']['events'] == f'{own}\n{other}'
    said = replay(project, project['Record'])
    assert said['matches'], said['steps']
    run(project, EDIT, environment='Life', event=other, occurrences=4)
    assert any(f'The event {other} was changed after step 1' in each for each in waits(project))


def test_an_issued_revision_follows_them_and_so_does_the_next(project, tmp_path):  # noqa: F811
    made, _views = make(project, om.TEST, test_duration=600.0, **TEST)
    issue(project, made)
    seal = project['Record'].seal
    renamed(project, 'Climb', 'Ascent')
    renamed(project, 'Cruise', 'Transit')
    project = Project.open(project.save(str(tmp_path / 'life.hforge')))
    assert as_issued(project) == (True, [], [], ['As issued'])
    assert project['Record'].seal == seal and project['Record'].intact
    with pytest.raises(ProtocolError, match='rests on the event Ascent'):
        asked(project, EDIT, 'helper', environment='Life', event='Ascent', occurrences=9)
    # another event that takes the name is not the one that had it
    run(project, 'project.add_environment_event', environment='Life', event='Climb',
        kind='random', duration_s=5.0)
    assert as_issued(project) == (True, [], [], ['As issued'])
    run(project, 'project.start_derivation', environment='Life', event='Transit',
        revises='Record', steps_kept='1', name='Next', by='A. Person')
    assert [e['event']['name'] for e in project['Next'].steps[0]['quality'] if 'event' in e] == [
        'Transit', 'Ascent']
    run(project, EDIT, environment='Life', event='Ascent', occurrences=9)
    assert 'the event Ascent was changed' in life_since(project['Record'], project['Life'])[0]


def test_what_a_person_accepted_of_an_event_follows_it(project):  # noqa: F811
    project.add('Climb History', noise(on=0.25))
    run(project, 'project.add_environment_source', environment='Life', event='Climb',
        source='Climb History', source_class='field')
    given = {**{k: v for k, v in LIFE.items() if k != 'steady_gaussian'},
             'steady_gaussian': True, 'spectra': 'Cruise PSD\nClimb History'}
    make(project, om.LIFE, **given)
    held = next(each['finding'] for each in status(project, 'Record', False)['findings']
                if 'Climb' in each['finding'] and each['can_be_accepted'])
    accept(project, held)
    renamed(project, 'Climb', 'Ascent')
    assert project['Record'].acceptances[0]['finding'] == held.replace('Climb', 'Ascent', 1)
    make(project, om.LIFE, **given)
    assert not [each for each in waits(project) if 'Ascent' in each]


def test_a_renamed_source_and_channel_table_are_no_change(linked):  # noqa: F811
    before = replay(linked, linked['Record'])
    assert before['sources_changed'] == []
    for name in sorted(linked['Record'].rests_on() - {'Life', 'Record'}):
        linked.rename(name, f'{name} Again')
    said = replay(linked, linked['Record'])
    assert said['sources_changed'] == [] and said['matches'] == before['matches']
    assert status(linked, 'Record', False)['issued']['inputs_changed'] == []


def test_an_open_derivation_follows_a_renamed_source(project):  # noqa: F811
    make(project, om.LIFE, **LIFE)
    for name in ('Climb PSD', 'Cruise PSD'):
        project.rename(name, f'{name} Again')
    assert waits(project) == [] and replay(project, project['Record'])['sources_changed'] == []


def drafted_report(tmp_path):
    """A client, and a report of an issued specification: its limit is of S1 and S2."""
    life = life_of(flat(1.0), flat(2.0))
    client = Client(life)
    limit = client.do('combine_sources', source='S1', more='S2', statistic='envelope', keep=True,
                      **RECORD).added[0]
    line = client.do('shape_profile', limit=limit, max_breakpoints=8, keep=True, **RECORD).added[0]
    accept_no_check(client.project)
    client.do('issue_derivation', specification=line, by='A. Person', with_open=True, **RECORD)
    return client, limit, client.ask('report.generate', template='specify',
                                     specification=line).added[0]


@pytest.mark.parametrize('swapped', [False, True])
def test_a_report_draws_what_was_only_renamed(swapped, tmp_path):
    client, limit, name = drafted_report(tmp_path)
    derived = [each for each in client.project[name].blocks if each.get('mode') == 'derived']
    assert derived and set(derived[0]['holds']) == {'S1', 'S2', limit}
    drawn = client.ask('report.render', name=name).said
    assert 'Drawn without' not in drawn
    if swapped:
        for old, new in (('S1', 'Between'), ('S2', 'S1'), ('Between', 'S2')):
            client.project.rename(old, new)
    else:
        client.project.rename('S1', 'Flight 7')
        client.project.rename(limit, 'Most of Them')
    assert 'Drawn without' not in client.ask('report.render', name=name).said


def test_a_report_issued_before_a_source_was_renamed_is_what_was_issued(tmp_path):
    client, limit, name = drafted_report(tmp_path)
    report = client.project[name]
    report.features = [*report.features, 'report_identity']
    report.identity = {**report.identity, 'number': 'R-1', 'revision': '-', 'laboratory': 'Lab',
                       'address': 'x', 'location': 'x', 'customer': 'c', 'contact': 'c',
                       'received': '2026-01-01', 'tested': '2026-01-01', 'issued': '2026-01-02',
                       'authorized': 'A', 'title': 'x'}
    assert client.ask('report.issue', name=name, step='begin').ok
    pdf = tmp_path / 'a.pdf'
    pdf.write_bytes(b'%PDF-1.4 x')
    recorded = client.ask('report.issue', name=name, step='record', path=str(pdf))
    assert recorded.ok, recorded.said
    entry = copy.deepcopy(client.project[name].identity)
    for old, new in (('S1', 'Flight 7'), (limit, 'Most of Them')):
        client.project.rename(old, new)
        said = client.ask('report.export', name=name, path=str(tmp_path / f'{new}.html'))
        assert said.ok, said.said
    assert client.project[name].identity == entry


def test_a_report_brought_in_draws_from_the_names_its_sources_took(tmp_path):
    client = drafted_report(tmp_path)[0]
    client.project.save(str(tmp_path / 'one.hforge'))
    other = Project('Other')
    other.add('S1', flat(9.0))
    names = other.import_file(str(tmp_path / 'one.hforge'))
    (report,) = [other[each] for each in names if type(other[each]).__name__ == 'Report']
    (derived,) = [each for each in report.blocks if each.get('mode') == 'derived']
    assert 'S1' not in derived['holds'] and 'S1 (2)' in derived['holds']
