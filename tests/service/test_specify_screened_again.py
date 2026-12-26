"""One press is one act: a record screened again takes the place of the step before with what a
person decided of it, one Undo takes a press back whole, and who asks is asked first."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import screen_record as kept
from hertzforge.core.environment import content_hash
from hertzforge.service import op_progress, redo
from hertzforge.service.ops_specify_redo import undoes
from hertzforge.service.protocol import ProtocolError

from .specify_clients import Client
from .test_environment_ops import run, stage_rows
from .test_specify_screen import REDUCE, SCREEN, act, flawed, history, life, noise

UNDO, BRING = 'project.undo_last_step', 'project.bring_up_to_date'
NAME = 'Flight Screened'


def flown():
    return life({'Flight': flawed()})


def steps(p):
    return [step['operation'].partition('.')[2] for step in p['Record'].steps]


def state(p):
    return ([(step['operation'], str(step['params']), [e['sha256'] for e in step['produced']])
             for step in p['Record'].steps],
            {name: content_hash(p[name]) for name in p if name not in ('Record', 'Life')})


@pytest.mark.parametrize('agent', [None, 'an agent'])
def test_a_record_screened_again_has_one_live_screen_step(agent):
    p = flown()
    run(p, SCREEN, agent, derivation='Record')
    run(p, SCREEN, agent, derivation='Record', lowest_hz=5.0)
    assert steps(p) == ['screen_data']
    assert p['Record'].steps[0]['params']['lowest_hz'] == 5.0
    assert [each['what'] for each in p['Record'].history if 'step' in each] == ['done_again']


def test_what_a_person_decided_is_done_again_in_the_place_it_had():
    p = flown()
    run(p, SCREEN, derivation='Record')
    act(p, 'spike', 'mask')
    run(p, REDUCE, source=NAME, derivation='Record', spectrum='density')
    run(p, SCREEN, derivation='Record', lowest_hz=5.0)
    assert steps(p) == ['screen_data', 'apply_finding_action', 'reduce_data']
    assert any(each['action'] == 'mask' for each in kept.screen_of(p[NAME])['findings']
               if each['kind'] == 'spike')
    run(p, SCREEN, derivation='Record', afresh=True)
    assert steps(p) == ['screen_data', 'reduce_data'], 'what was decided went with the screen'


def test_records_screened_together_are_screened_again_together():
    p = life({'Flight': flawed(), 'Flight 2': history(noise(3, 40, 5))})
    run(p, SCREEN, source='Flight', more='Flight 2', derivation='Record')
    said = run(p, SCREEN, source='Flight 2', derivation='Record')
    assert steps(p) == ['screen_data']
    assert len(p['Record'].steps[0]['reads']) == 2
    assert 'Flight screened again too' in str(said)


def test_a_record_added_and_screened_again_gives_each_copy_its_own_name():
    p = life({'Spin 1': history(noise(3, 40, 1)), 'Spin 2': history(noise(3, 40, 5))},
             sources=['Spin 2'])
    run(p, SCREEN, derivation='Record')
    alone = p['Spin 2 Screened']
    run(p, 'project.add_environment_source', event='Cruise', source='Spin 1',
        source_class='field')
    run(p, SCREEN, derivation='Record', source='Spin 1', more='Spin 2')
    assert steps(p) == ['screen_data']
    assert [each['name'] for each in p['Record'].steps[0]['produced']] == [
        'Spin 1 Screened', 'Spin 2 Screened']
    np.testing.assert_array_equal(p['Spin 1 Screened'].ordinate, p['Spin 1'].ordinate)
    np.testing.assert_array_equal(p['Spin 2 Screened'].ordinate, alone.ordinate)
    # its screen says the same but for how many channel records were tested for a steady level
    was, now = kept.screen_of(alone), kept.screen_of(p['Spin 2 Screened'])
    assert (was['asked'].pop('tests'), now['asked'].pop('tests')) == (3, 6)
    assert was == now
    # another record in place of the one a step had is named for itself
    with redo.doing_again(0):
        run(p, SCREEN, derivation='Record', source='Spin 1')
    with redo.doing_again(0):
        run(p, SCREEN, derivation='Record', source='Spin 2')
    assert [each['name'] for each in p['Record'].steps[0]['produced']] == ['Spin 2 Screened']


def test_records_screened_apart_and_then_together_leave_one_step():
    p = life({'Flight': flawed(), 'Flight 2': history(noise(3, 40, 5))})
    run(p, SCREEN, source='Flight', derivation='Record')
    act(p, 'spike', 'mask')
    run(p, SCREEN, source='Flight 2', derivation='Record')
    assert steps(p) == ['screen_data', 'apply_finding_action', 'screen_data']
    run(p, SCREEN, derivation='Record')
    assert steps(p) == ['screen_data', 'apply_finding_action']


def test_who_asks_is_asked_before_a_step_is_replaced():
    p = flown()
    run(p, SCREEN, derivation='Record')
    was = state(p)
    with pytest.raises(ProtocolError, match='Run it again and replace step 1') as asked:
        redo.asking_first(True, lambda: run(p, SCREEN, derivation='Record', lowest_hz=5.0))
    assert asked.value.reason == 'replaces_step'
    assert asked.value.detail == {'step': 1, 'operation': SCREEN, 'title': 'Screen Data',
                                  'reads': ['Flight']}
    assert state(p) == was
    # nothing to replace is nothing to ask
    redo.asking_first(True, lambda: act(p, 'spike', 'mask'))
    assert steps(p) == ['screen_data', 'apply_finding_action']


def test_a_request_can_ask_first():
    p = flown()
    client = Client(p)
    first = {'op': 'project.screen_data', 'params': {'derivation': 'Record'}, 'ask_replace': True}
    assert client.ask('op.run', **first).error is None
    held = client.ask('op.run', **first).error
    assert (held['code'], held['reason']) == ('refused', 'replaces_step')
    assert client.ask('op.run', **{**first, 'ask_replace': False}).error is None
    assert client.ask('op.run', **{**first, 'ask_replace': 'yes'}).error['code'] == 'bad_request'


# ---- one press, one undo --------------------------------------------------------------------


def test_one_undo_takes_back_a_screen_done_again_with_all_it_did():
    p = flown()
    run(p, SCREEN, derivation='Record')
    act(p, 'spike', 'mask')
    was = state(p)
    run(p, SCREEN, derivation='Record', lowest_hz=5.0)
    assert state(p) != was
    assert undoes(p, 'Record') == {'label': 'Screen Data, Flight', 'steps': 2}
    run(p, UNDO, derivation='Record', by='A. Person')
    assert state(p) == was


def test_undo_names_the_action_and_the_record_and_makes_nothing_again(monkeypatch):
    p = flown()
    run(p, SCREEN, derivation='Record')
    was = state(p)
    act(p, 'spike', 'mask')
    label = undoes(p, 'Record')['label']
    assert label.startswith('Mask') and label.endswith(', Flight Screened')
    from hertzforge.service import ops_specify_screen as screen
    monkeypatch.setattr(screen, 'screen_record', lambda *a, **k: pytest.fail('screened again'))
    said = run(p, UNDO, derivation='Record', by='A. Person')
    assert state(p) == was
    row = next(row for view in said for row in view.get('rows', ())
               if isinstance(row, dict) and row.get('label') == 'Undone')
    assert row.get('status') != 'pass', 'an undo is no check that passed'


def test_an_undo_in_a_project_opened_again_goes_a_step_at_a_time():
    """What the press replaced is held while the project is open; after, each step is made again."""
    p = flown()
    run(p, SCREEN, derivation='Record')
    act(p, 'spike', 'mask')
    run(p, SCREEN, derivation='Record', lowest_hz=5.0)
    p._before_brought = {}
    run(p, UNDO, derivation='Record', by='A. Person')
    assert steps(p) == ['screen_data', 'apply_finding_action']


# ---- bringing up to date --------------------------------------------------------------------


def test_the_bar_runs_once_and_names_the_step():
    p = flown()
    run(p, SCREEN, derivation='Record')
    act(p, 'spike', 'mask')
    run(p, REDUCE, source=NAME, derivation='Record', spectrum='density')
    x = np.asarray(p['Flight'].ordinate).copy()
    x[0] *= 1.5
    p['Flight'] = history(x)
    seen = []
    op_progress.running_with(lambda done, total: seen.append((done / total, op_progress.named())),
                             lambda: run(p, BRING, derivation='Record', keep=True))
    shares = [share for share, _named in seen]
    assert shares == sorted(shares) and shares[-1] == pytest.approx(1.0)
    named = list(dict.fromkeys(words for _share, words in seen if words))
    assert named[0] == 'Step 1, Screen Data' and named[-1].endswith('Reduce Data')


def test_a_step_whose_input_is_gone_says_which_step_makes_it():
    p = flown()
    run(p, SCREEN, derivation='Record')
    run(p, REDUCE, source=NAME, derivation='Record', spectrum='density')
    with p.journal_as(None):
        p.remove(NAME)
    with pytest.raises(ProtocolError, match=f'reads {NAME}, which is not in the project any more'
                                            ': do step 1 again, which made it'):
        run(p, BRING, derivation='Record', keep=True)


def test_steps_a_press_runs_again_are_not_offered_to_be_accepted_as_they_are():
    p = flown()
    run(p, SCREEN, derivation='Record')
    act(p, 'spike', 'mask')
    run(p, REDUCE, source=NAME, derivation='Record', spectrum='density')
    p['Flight'].ordinate[:] *= 2.0
    waiting = stage_rows(p, derivation='Record')[1]
    (stale,) = [row for row in waiting if row['Default action'].startswith('Bring')]
    assert stale['Can be accepted'] == 'No'
    assert 'Bring Up to Date runs these steps again' in stale['Why it cannot be accepted']
