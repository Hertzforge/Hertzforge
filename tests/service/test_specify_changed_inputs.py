"""What an issued revision rests on, changed since: a replay names it, and an agent may not write
over what it may not remove."""

from __future__ import annotations

import pytest

from hertzforge.core.channel_table import ChannelTable
from hertzforge.core.derivation import replay
from hertzforge.core.environment import content_hash
from hertzforge.service import projects
from hertzforge.service.protocol import ProtocolError

from .test_hand_edits import asked
from .test_specify_linked_tables import issued, table
from .test_specify_shock import service, shaped


@pytest.fixture
def released():
    p = service()
    p.add('Channels', table(['response', 'response'], daq_range=['100', '100'],
                              sensitivity=['100', '100'], unit=['g', 'g']))
    p.link('Drop A', 'Channels')
    _limit, spec = shaped(p)
    issued(p, spec)
    return p


def test_a_replay_names_a_linked_table_changed_since_issue(released):
    said = replay(released, released['Record'])
    assert said['identical'] and said['sources_changed'] == []
    released['Channels'].set_cell('daq_range', 0, '90')
    views = asked(released, 'project.replay_derivation', derivation='Record')
    assert "'Changed since issue', 'value': 'Channels" in str(views), 'it gives the same'
    released['Channels'].set_cell('daq_range', 0, '9')
    said = replay(released, released['Record'])
    assert said['sources_changed'] == ['Channels, linked to what it read, was changed since']
    assert not {'differs', 'failed'} & {each['status'] for each in said['steps']}
    views = asked(released, 'project.replay_derivation', derivation='Record')
    assert 'The sources changed since issue: Channels' in str(views)
    released['Channels'].set_cell('daq_range', 0, '100')
    assert replay(released, released['Record'])['sources_changed'] == []


def test_a_linked_table_taken_away_is_named_too(released):
    released.remove('Channels')
    assert replay(released, released['Record'])['sources_changed'] == [
        'Channels, linked to what it read, is not there now']


def test_a_step_a_changed_source_makes_fail_says_the_source_changed(released):
    released['Drop A'].shocks = ()
    said = replay(released, released['Record'])
    assert said['sources_changed'] == ['Drop A was changed since']
    assert 'failed' not in {each['status'] for each in said['steps']}
    assert any(each['status'] == 'sources_changed' and each['why'] for each in said['steps'])


def put(p, agent=None, name='Channels', method='project.put_channel_table'):
    rows = projects.channel_table(projects.OpenProject(p), {'name': name})['channels'][:1]
    return asked(p, agent=agent, method=method, name=name, channels=rows, replace=True)


def test_an_agent_does_not_write_over_what_it_may_not_remove(released):
    was = content_hash(released['Channels'])
    with pytest.raises(ProtocolError, match="replacing it is a person's act") as refusal:
        put(released, 'helper')
    assert refusal.value.reason == 'person_only' and 'revision A' in str(refusal.value)
    assert content_hash(released['Channels']) == was
    released.add('Loose table', ChannelTable(released['Channels'].frame.copy()))
    put(released, 'helper', 'Loose table')
    assert released['Loose table'].num_channels == 1
    put(released)
    assert released['Channels'].num_channels == 1
