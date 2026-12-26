"""What a person stated of a shock record stays with that record: through runs on others, through
a rename, and until a person says otherwise."""

from __future__ import annotations

import pytest

from hertzforge.core.derivation import replay
from hertzforge.service.protocol import ProtocolError

from .test_specify_shock import run, service

READ = {'per_octave': '12', 'low': 25.0, 'high': 2000.0, 'derivation': 'Record'}
LIMIT = {**READ, 'statistic': 'envelope'}
OUT = 'Drop A event 1, 1Z+'


def last(p):
    return p['Record'].steps[-1]


@pytest.mark.parametrize('agent', ['helper', None])
def test_a_rejection_outlasts_a_run_on_another_record(agent):
    p = service()
    run(p, 'limit_shocks', source='Drop A', reject=OUT, **LIMIT)
    run(p, 'limit_shocks', agent, source='Drop B', **LIMIT)
    assert last(p)['params']['reject'] == ''
    run(p, 'limit_shocks', agent, source='Drop A', more='Drop B', **LIMIT)
    step = last(p)
    assert step['params']['reject'] == OUT and step['chosen']['reject'] == {'by': 'person'}
    assert OUT not in step['quality'][0]['used'] and 'stated it in step' in step['note']


def test_a_range_outlasts_a_run_on_another_record():
    p = service()
    run(p, 'screen_shocks', source='Drop A', full_scale=2e4, **READ)
    run(p, 'screen_shocks', 'helper', source='Drop B', **READ)
    run(p, 'screen_shocks', 'helper', source='Drop A', more='Drop B', **READ)
    assert last(p)['params']['full_scale'] == 2e4
    assert last(p)['chosen']['full_scale'] == {'by': 'person'}


def test_rejections_of_two_records_are_put_together_and_taken_apart():
    p = service()
    run(p, 'limit_shocks', source='Drop A', reject=OUT, **LIMIT)
    run(p, 'limit_shocks', source='Drop B', reject='Drop B event 2, 2Z+', **LIMIT)
    run(p, 'limit_shocks', 'helper', source='Drop A', more='Drop B', **LIMIT)
    assert last(p)['params']['reject'] == f'{OUT}\nDrop B event 2, 2Z+'
    run(p, 'limit_shocks', 'helper', source='Drop B', **LIMIT)
    assert last(p)['params']['reject'] == 'Drop B event 2, 2Z+'
    run(p, 'limit_shocks', 'helper', source='Drop A', **LIMIT)
    assert last(p)['params']['reject'] == OUT


def test_ranges_stated_apart_are_a_persons_to_settle():
    p = service()
    for name, value in (('Drop A', 2e4), ('Drop B', 3e4)):
        run(p, 'screen_shocks', source=name, full_scale=value, **READ)
    for agent, given in (('helper', {}), ('helper', {'full_scale': 5e4}), (None, {})):
        with pytest.raises(ProtocolError, match='differently for these records'):
            run(p, 'screen_shocks', agent, source='Drop A', more='Drop B', **READ, **given)
    run(p, 'screen_shocks', source='Drop A', more='Drop B', full_scale=3e4, **READ)
    assert last(p)['params']['full_scale'] == 3e4


def test_a_person_who_states_another_is_told_what_it_replaces():
    p = service()
    run(p, 'limit_shocks', source='Drop A', reject=OUT, **LIMIT)
    run(p, 'limit_shocks', source='Drop A', more='Drop B', reject='Drop B event 1, 1Z+', **LIMIT)
    assert f'in place of {OUT}, as a person stated it in step 1' in last(p)['note']
    run(p, 'limit_shocks', source='Drop A', more='Drop B', afresh=True, **LIMIT)
    assert last(p)['params']['reject'] == ''


def test_a_weight_stays_with_its_source():
    p = service()
    run(p, 'limit_shocks', source='Drop A', adders='Drop A: 3\nfield: 1', **LIMIT)
    run(p, 'limit_shocks', source='Drop B', adders='Drop B: 2', **LIMIT)
    run(p, 'limit_shocks', 'helper', source='Drop A', more='Drop B', **LIMIT)
    assert last(p)['params']['adders'].split() == ['Drop', 'A:', '3.0', 'Drop', 'B:', '2.0']


# ---- a rename ---------------------------------------------------------------------------------


@pytest.mark.parametrize('agent', ['helper', None])
def test_a_rejection_follows_a_rename(agent):
    p = service()
    run(p, 'limit_shocks', source='Drop A', more='Drop B', reject=f'{OUT}\nDrop B event 2',
        **LIMIT)
    p.rename('Drop A', 'Fall')
    assert last(p)['params']['reject'] == 'Fall event 1, 1Z+\nDrop B event 2'
    assert replay(p, p['Record'])['matches']
    run(p, 'limit_shocks', agent, source='Fall', more='Drop B', **LIMIT)
    assert last(p)['params']['reject'] == 'Fall event 1, 1Z+\nDrop B event 2'
    assert replay(p, p['Record'])['matches']


def test_a_rename_leaves_a_record_whose_name_begins_the_same():
    p = service()
    p.rename('Drop B', 'Drop A, left')
    run(p, 'limit_shocks', source='Drop A', more='Drop A, left',
        reject=f'{OUT}\nDrop A, left event 2, 1Z+', **LIMIT)
    p.rename('Drop A', 'Fall')
    assert last(p)['params']['reject'] == 'Fall event 1, 1Z+\nDrop A, left event 2, 1Z+'
    assert replay(p, p['Record'])['matches']


def test_a_filled_gap_follows_a_rename():
    from .test_specify_shock import gap, record

    p = service(a=record(1.0, change=gap(9000, 3)))
    run(p, 'condition_shocks', source='Drop A', salvage=OUT, derivation='Record')
    p.rename('Drop A', 'Fall')
    assert last(p)['params']['salvage'] == 'Fall event 1, 1Z+'
    assert replay(p, p['Record'])['matches']


def test_an_issued_record_replays_after_a_rename():
    from .test_specify_linked_tables import issued
    from .test_specify_shock import shaped

    p = service()
    _limit, spec = shaped(p, reject=OUT)
    issued(p, spec)
    p.rename('Drop A', 'Fall')
    assert replay(p, p['Record'])['matches']
