"""A channel table linked to the records of a derivation: linking settles the roles once, a step
changes none of its sources, and what a link changes of a product is an edit like any other."""

from __future__ import annotations

import pytest

from hertzforge.core.channel_table import ChannelTable
from hertzforge.core.derivation import open_findings, replay
from hertzforge.core.environment import content_hash
from hertzforge.service.protocol import ProtocolError

from .test_hand_edits import asked
from .test_specify_shock import made_by, run, service, shaped


def table(roles=None, **more):
    columns = {'channel': [1, 2], 'node': [1, 2], 'direction': ['Z+'] * 2,
               'unit': ['m/s**2'] * 2, 'channel_type': ['acceleration'] * 2, **more}
    return ChannelTable({**columns, **({} if roles is None else {'role': roles})})


def issued(p, spec):
    record_ = p['Record']
    for each in open_findings(p, record_, p['Life'], p['Life'].event('Release'), spec):
        if each.severity == 'blocks' and each.accepts:
            run(p, 'accept_derivation_finding', derivation='Record', finding=each.finding,
                by='A. Person', text='Looked at')
    run(p, 'issue_derivation', with_open=True, derivation='Record', specification=spec, by='A. Person')


def test_a_step_does_not_change_its_source_through_a_linked_table():
    p = service()
    p.add('Channels', table())
    p.link('Drop A', 'Channels')
    was = {name: content_hash(p[name]) for name in ('Drop A', 'Drop B', 'Channels')}
    _limit, spec = shaped(p)
    run(p, 'screen_shocks', source='Drop A', per_octave='12', low=25.0, high=2000.0,
        derivation='Record')
    assert {name: content_hash(p[name]) for name in was} == was
    told = [each.finding for each in open_findings(p, p['Record'], p['Life'],
                                                   p['Life'].event('Release'), spec)]
    assert not [each for each in told if 'changed' in each], told
    issued(p, spec)
    said = replay(p, p['Record'])
    assert said['identical'] and said['sources_changed'] == []


def test_a_step_does_not_take_a_role_from_a_table_already_linked():
    p = service()
    p.add('Channels', table(['response', 'response']))
    p.link('Drop A', 'Channels')
    p['Drop A'].roles = {('1Z+', 'acceleration'): 'monitor'}
    was = {name: content_hash(p[name]) for name in ('Drop A', 'Channels')}
    shaped(p)
    assert {name: content_hash(p[name]) for name in was} == was


def test_linking_a_product_is_an_edit_of_it():
    p = service()
    held, _ = made_by(p, 'condition_shocks', source='Drop A', high_pass=1.0, derivation='Record')
    p.unlink(held)
    p.add('Channels', table(['monitor', 'response']))
    was, groups = content_hash(p[held]), [dict(each) for each in p.object_groups]
    with pytest.raises(ProtocolError, match='made in Record') as refusal:
        asked(p, 'project.link', 'helper', first=held, second='Channels')
    assert refusal.value.reason == 'needs_derivation'
    assert content_hash(p[held]) == was and p.object_groups == groups
    asked(p, 'project.link', first=held, second='Channels')
    assert content_hash(p[held]) != was
    step = p['Record'].steps[-1]
    assert step['by_hand'] and [each['name'] for each in step['produced']] == [held]


def test_a_link_that_changes_nothing_of_a_product_is_not_an_edit():
    p = service()
    held, _ = made_by(p, 'condition_shocks', source='Drop A', high_pass=1.0, derivation='Record')
    p.unlink(held)
    p.add('Channels', table())
    asked(p, 'project.link', 'helper', first=held, second='Channels')
    assert len(p['Record'].steps) == 1
