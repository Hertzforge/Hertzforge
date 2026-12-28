"""What the shock steps say: a record cut while it rings is called that, what clears a finding does,
what was stated once goes on to the next step, and a sentence is in the unit of its table."""

import re

import numpy as np
import pytest

from hertzforge.core import shock_environment as se
from hertzforge.core.derivation import open_findings
from hertzforge.service import acting
from hertzforge.service.ops_specify_issue import list_findings
from hertzforge.service.ops_specify_shock import OPERATIONS
from hertzforge.service.protocol import ProtocolError

from .specify_clients import Client
from .test_specify_shock import RATE, G, made_by, record, run, service

GIVEN = {'source': 'Drop A', 'more': 'Drop B', 'per_octave': '12', 'derivation': 'Record'}
CHANNEL = 'Drop B event 1, 2Z+'


def shifted(rows):
    rows[1, 5200:] += 2 * G


def said(views, title):
    return {row['label']: row['value'] for view in views
            if view['view'] == 'reading' and view['title'] == title for row in view['rows']}


def rows_of(project):
    return [row for row in list_findings(project, {'derivation': 'Record'})[1]['rows']]


def cut_short(cycles, f=20.0, drift=0.0):
    """A lightly damped ring cut after some of its cycles, its velocity swinging about zero."""
    t = np.arange(round(cycles / f * RATE)) / RATE
    w = 2 * np.pi * f
    speed = np.exp(-0.005 * w * t) * np.sin(w * t)
    return np.gradient(speed, 1 / RATE) + drift


# ---- a record that ends while it rings -------------------------------------------------------


@pytest.mark.parametrize('cycles', (8.25, 9.6, 12.75))
def test_a_record_cut_while_it_rings_is_not_called_a_zero_shift(cycles):
    (found,), check = se.find_zero_shift(cut_short(cycles), RATE)
    assert check.flagged
    assert found.title == 'Record ends while still ringing'
    assert 'ends too soon' in found.effect and 'Nothing shifted' in found.effect


def test_a_shift_under_a_ring_is_still_a_zero_shift():
    (found,), _check = se.find_zero_shift(cut_short(8.25, drift=2.0), RATE)
    assert found.kind == 'zero_shift'


def test_the_change_an_event_had_is_read_through_its_ringing():
    x = cut_short(8.25)
    x[:200] += 0.5 / (200 / RATE)                              # 0.5 m/s that stays
    (found,), _check = se.find_zero_shift(x, RATE, known_change=0.5)
    assert found.kind == 'ends_ringing'
    (found,), _check = se.find_zero_shift(x, RATE, known_change=20.0)
    assert found.kind == 'zero_shift'


# ---- what clears a finding -------------------------------------------------------------------


@pytest.mark.parametrize('step', ('screen_shocks', 'limit_shocks'))
def test_what_clears_a_shift_names_the_operation_and_clears_it(step):
    p = service(b=record(1.3, seed=1, change=shifted))
    run(p, step, **GIVEN, **({} if step == 'screen_shocks' else {'statistic': 'envelope'}))
    about = [row for row in rows_of(p) if CHANNEL in row[2]]
    assert any(row[2].startswith('Zero shift') for row in about)
    title = next(op.title for op in OPERATIONS if op.id == 'project.limit_shocks')
    for row in about:
        assert row[4].startswith(f'Type "{CHANNEL}" under "Leave out" in {title}')
        assert '`' not in row[4] and 'Limit Shocks' not in row[4]
    run(p, 'limit_shocks', **GIVEN, statistic='envelope', reject=CHANNEL)
    assert not [row for row in rows_of(p) if CHANNEL in row[2]]


def test_one_left_out_by_default_stays_for_a_person_to_look_at():
    p = service(b=record(1.3, seed=1, change=shifted))
    run(p, 'limit_shocks', **GIVEN, statistic='envelope')
    assert any('Zero shift' in each.finding for each in open_findings(
        p, p['Record'], None, None))


# ---- stated once -----------------------------------------------------------------------------


def test_what_an_event_was_said_to_have_is_carried_from_step_to_step():
    p = service()
    run(p, 'screen_shocks', **GIVEN, known_change='1Z+ 2', full_scale=2000.0 * G, low=30.0)
    # a field nobody touched says nothing, whether it is left out or sent as the form filled it in
    out = acting.with_preselected(('known_change', 'full_scale'), lambda: run(
        p, 'reduce_shocks', **GIVEN, known_change='', full_scale=0.0))
    step = p['Record'].steps[-1]
    assert step['params']['known_change'] == '1Z+ 2'
    assert step['params']['full_scale'] == pytest.approx(2000.0 * G)
    assert step['params']['low'] == 30.0
    assert step['chosen']['known_change']['by'] == 'person'
    assert 'in step 1' in str(said(out, 'Kept from Before'))
    run(p, 'limit_shocks', **GIVEN, statistic='envelope')
    assert p['Record'].steps[-1]['params']['known_change'] == '1Z+ 2'


def test_a_replication_uses_the_velocity_change_its_form_shows():
    """What the form says is kept is recorded and used, of the channels it reads."""
    from hertzforge.service import kept_values

    p = service()
    run(p, 'screen_shocks', source='Drop A', per_octave='12', derivation='Record',
        known_change='1Z+ 2, 2Z+ 3', full_scale=2000.0 * G)
    shown = {row[1]: row[2] for row in kept_values.rows(p, 'Record')
             if row[0] == 'project.replicate_shock'}
    out = acting.with_preselected(('known_change',), lambda: run(
        p, 'replicate_shock', source='Drop A', dofs='1Z+', known_change='', derivation='Record'))
    step = p['Record'].steps[-1]
    assert step['params']['known_change'] == shown['known_change'] == '1Z+ 2, 2Z+ 3'
    assert step['params']['full_scale'] == pytest.approx(2000.0 * G)
    assert step['chosen']['known_change']['by'] == 'person'
    assert 'in step 1' in str(said(out, 'Kept from Before'))
    # what a person sends stands, the blank included, and is kept for the next replication
    run(p, 'replicate_shock', source='Drop A', known_change='', derivation='Record')
    assert p['Record'].steps[-1]['params']['known_change'] == ''


def test_a_velocity_change_carried_to_a_replication_answers_its_finding():
    """The finding that blocked the issue: the velocity that does not come back."""
    p = service()
    alone = se.replicate(p['Drop A'], p['Drop A'].shocks[0], dofs=['1Z+'])
    real = alone.velocity['1Z+'].end_velocity
    run(p, 'screen_shocks', source='Drop A', per_octave='12', derivation='Record',
        known_change=f'1Z+ {real!r}')
    run(p, 'replicate_shock', source='Drop A', dofs='1Z+', derivation='Record')
    told = se.replicate(p['Drop A'], p['Drop A'].shocks[0], dofs=['1Z+'], known_change=real)
    kinds = [each['kind'] for each in p['Record'].steps[-1]['quality'][0]['findings']]
    assert ('net_velocity' in kinds) == ('net_velocity' in [f.kind for f in told.findings])


def test_a_person_clears_what_was_carried():
    p = service()
    run(p, 'screen_shocks', **GIVEN, known_change='1Z+ 2', full_scale=2000.0 * G)
    run(p, 'reduce_shocks', **GIVEN, known_change='', full_scale=0.0)
    step = p['Record'].steps[-1]
    assert (step['params']['known_change'], step['params']['full_scale']) == ('', 0.0)


def test_a_person_changes_what_was_carried_and_starts_afresh():
    p = service()
    run(p, 'screen_shocks', **GIVEN, known_change='1Z+ 2', low=30.0)
    run(p, 'reduce_shocks', **GIVEN, known_change='1Z+ 4')
    assert p['Record'].steps[-1]['params']['known_change'] == '1Z+ 4'
    run(p, 'limit_shocks', **GIVEN, statistic='envelope')
    assert p['Record'].steps[-1]['params']['known_change'] == '1Z+ 4', 'the last said'
    run(p, 'reduce_shocks', **GIVEN, afresh=True)
    # done again in its place, before the limit that rests on it
    (step,) = [each for each in p['Record'].steps if each['operation'] == 'project.reduce_shocks']
    assert step['params']['known_change'] == '' and step['params']['low'] == 0.0


# ---- proposing, and a record with nothing marked ----------------------------------------------


def test_proposing_alone_says_nothing_is_marked_and_what_marks_it():
    p = service()
    p['Drop A'].shocks = ()
    out = run(p, 'propose_shocks', source='Drop A', derivation='Record')
    marked = said(out, 'Shocks proposed')['Marked']
    assert marked.startswith('Not marked') and 'no copy was made' in marked
    assert '"Mark"' in marked


def test_a_record_too_short_to_search_says_how_long_it_would_have_to_be():
    short = record(1.0)
    short = type(short)(short.abscissa[:1200], short.ordinate[:, :1200],
                        **{key: value for key, value in short.record_fields().items()})
    with pytest.raises(ValueError, match=r'is 0\.05859 s long, .*at least 0\.\d+ s') as refused:
        se.propose_events(short)
    assert 'mark it by hand' in str(refused.value)


def test_reducing_a_shock_with_none_marked_says_so_first():
    p = service()
    p['Drop A'].shocks = ()
    with pytest.raises(ProtocolError, match='no shocks marked'):
        run(p, 'reduce_shocks', **GIVEN)
    out = run(p, 'reduce_data', source='Drop A', per_octave='12', spectrum='shock',
              derivation='Record')
    told = ' '.join(row['value'] for view in out if view['view'] == 'reading'
                    for row in view['rows'] if isinstance(row['value'], str))
    assert 'has no shock marked' in told and 'whole 1.5 s' in told and 'Propose Shocks' in told


# ---- the margin, and the number of shocks -----------------------------------------------------


def shaped(p, **given):
    limit, _views = made_by(p, 'limit_shocks', **GIVEN, statistic='envelope')
    return made_by(p, 'shape_shock', limit=limit, tolerance='MIL-STD-810H', dof='1Z+',
                   derivation='Record', **given)


def test_a_margin_is_in_what_stands_over_the_limit():
    p = service()
    name, before = shaped(p)
    _added, after = made_by(p, 'margin_shock', specification=name, margin_db=3.0,
                           derivation='Record')
    was, now = said(before, 'Shape'), said(after, 'Margin')
    for label in ('Over the limit on average', 'Over the limit at most'):
        assert now[f'{label}, with the margin'] == pytest.approx(was[label] + 3.0)
        assert now[f'{label}, before the margin'] == pytest.approx(was[label])
        assert label not in now
    held = p['Record'].steps[-1]['quality'][0]['overshoot_db']
    assert held == pytest.approx({'mean': was['Over the limit on average'],
                                  'most': was['Over the limit at most'], 'margin': 3.0})


def test_the_number_of_shocks_is_asked_recorded_and_carried():
    p = service()
    name, views = shaped(p, shocks=3, directions='both')
    assert said(views, 'Shape')['Shocks to run'] == '3 each way, on each axis tested'
    want = {'count': 3, 'directions': 'both'}
    assert p['Record'].steps[-1]['quality'][0]['shocks_to_run'] == want
    _added, views = made_by(p, 'margin_shock', specification=name, margin_db=3.0,
                            derivation='Record')
    assert p['Record'].steps[-1]['quality'][0]['shocks_to_run'] == want
    assert '3 each way' in said(views, 'Margin')['Shocks to run']
    _added, views = made_by(p, 'margin_shock', specification=name, margin_db=3.0, shocks=5,
                            directions='one', derivation='Record')
    assert p['Record'].steps[-1]['quality'][0]['shocks_to_run'] == {'count': 5, 'directions': 'one'}


def test_a_number_of_shocks_not_stated_is_said():
    p = service()
    _name, views = shaped(p)
    assert said(views, 'Shape')['Shocks to run'].startswith('Not stated')
    assert p['Record'].steps[-1]['quality'][0]['shocks_to_run'] is None


# ---- one unit, and digits that mean something --------------------------------------------------


@pytest.mark.parametrize('system, wrong', (('m-kg-N-s (g)', r'\d m/s²'),
                                           ('in-slinch-lbf-s', r'\d m/s')))
def test_no_sentence_is_in_a_unit_its_table_is_not_in(system, wrong):
    def answers(p, *asked):
        client = Client(p, units=system)
        for op, given in asked:
            answer = client.ask('op.run', op=f'project.{op}', params=given)
            assert answer.ok, (op, answer.error)
            views.extend(answer.result['views'])

    views, held = [], {**GIVEN, 'full_scale': '2000 g'}
    p = service(b=record(1.3, seed=1, change=shifted))
    p['Drop A'].shocks = ()
    answers(p, ('propose_shocks', {'source': 'Drop A'}))
    p = service(b=record(1.3, seed=1, change=shifted))
    answers(p, ('screen_shocks', held), ('reduce_shocks', held),
            ('limit_shocks', {**held, 'statistic': 'envelope'}))
    limit = p['Record'].steps[-1]['produced'][0]['name']
    answers(p, ('shape_shock', {'limit': limit, 'tolerance': 'MIL-STD-810H', 'dof': '1Z+'}),
            ('open_findings', {'derivation': 'Record'}))
    words = [cell for view in views if view['view'] == 'table' for row in view['rows']
             for cell in row] + [
        str(row['value']) for view in views if view['view'] == 'reading' for row in view['rows']]
    # a value typed is echoed with what it was taken to beside it, '2000 g (19613 m/s²)'
    assert not [each for each in words if re.search(wrong, re.sub(r' \(\d+ m/s²\)$', '', each))]


def test_a_velocity_change_of_nothing_has_no_digits_of_noise():
    p = service()
    out = run(p, 'screen_shocks', **GIVEN)
    table = next(view for view in out if view.get('title') == 'Events')
    at = [k for k, name in enumerate(table['columns']) if name.startswith('Velocity')]
    for row in table['rows']:
        for k in at:
            assert len(row[k].lstrip('-').replace('.', '').lstrip('0')) <= 4
    # what each duration is stands with it
    heads = ' '.join(table['columns'])
    assert 'over a crest' in heads and 'over the noise' in heads
