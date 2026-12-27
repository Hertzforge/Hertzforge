"""A shock a person marks by hand on a record of an event is a step of the event's derivation."""

from __future__ import annotations

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge.core.derivation import open_findings, replay
from hertzforge.report import derivation as told
from hertzforge.service import marked_sources
from hertzforge.service import ops_environment as env

from . import specify_requests as asked
from .test_specify_shock import flights, made_by, project  # noqa: F401 (fixtures)

RECORDS = 'Flight\nFlight (2)\nShort'


@pytest.fixture
def listed(flights):  # noqa: F811
    p = flights
    for name in RECORDS.split('\n'):
        asked.done(p, 'add_environment_source', environment='Life', event='Release', source=name,
                   source_class='field')
    asked.done(p, 'propose_shocks_of_several', records=RECORDS, derivation='Record')
    return p


def mark(p, stop, shock=1, start=0.0):
    return asked.done(p, 'set_shock', history='Short', shock=shock, start=start, stop=stop)


def by_hand(p):
    return [step for step in p['Record'].steps if step.get('by_hand')]


def test_marking_by_hand_is_a_step_with_who_and_the_start_and_stop(listed):
    p = listed
    mark(p, 0.012)
    (step,) = by_hand(p)
    assert step['operation'] == 'Mark Shock' and step['stage'] == 'screen'
    assert (step['params']['start'], step['params']['stop']) == (0.0, 0.012)
    assert step['recorded_by']['by'] == 'person'
    assert 'Short' in step['note'] and 'marked by hand' in step['note'] \
        and '0 to 0.012 s' in step['note']
    assert [each['name'] for each in step['reads']] == ['Short'] and not step['produced']
    # drawn again it is one step still, of what stands
    mark(p, 0.015)
    (step,) = by_hand(p)
    assert '0 to 0.015 s' in step['note'] and '0.012' not in step['note']
    asked.done(p, 'remove_shock', history='Short', shock=1)
    (step,) = by_hand(p)
    assert 'no shock' in step['note'].lower()


def test_a_step_done_again_says_a_record_marked_by_hand_is(listed):
    p = listed
    mark(p, 0.012)
    asked.done(p, 'bring_up_to_date', derivation='Record')
    step = next(each for each in p['Record'].steps if not each.get('by_hand'))
    assert 'Short: not marked' not in step['note']
    assert 'Short: marked already, 1 shock, 0 to 0.012 s' in step['note']
    record, life = p['Record'], p['Life']
    held = [str(each.finding) for each in open_findings(p, record, life, life.event('Release'), '')]
    assert not any('Short' in each and ('changed' in each or 'again' in each) for each in held), held
    assert replay(p, record)['matches']


def test_the_report_says_the_record_was_marked_by_hand(listed):
    p = listed
    mark(p, 0.012)
    asked.done(p, 'bring_up_to_date', derivation='Record')
    limit, _ = made_by(p, 'limit_shocks', source='Drop A', more='Drop B', low=25.0,
                       high=2000.0, per_octave='12', statistic='envelope', derivation='Record')
    made_by(p, 'shape_shock', limit=limit, tolerance='MIL-STD-810H', dof='1Z+',
            derivation='Record')
    accept_no_check(p)
    asked.done(p, 'issue_derivation', derivation='Record', by='A. Person', with_open=True)
    said = str(told.derivation_blocks(p))
    assert 'Short: 1 shock, 0 to 0.012 s, marked by hand' in said
    assert 'recorded by hand by a person' in said
    assert 'Short: not marked' not in said


def test_undoing_the_step_takes_back_the_marks_it_made(listed):
    p = listed
    mark(p, 0.012)
    mark(p, 0.015)
    undo = {'derivation': 'Record', 'by': 'A. Person'}
    asked.done(p, 'undo_last_step', **undo)
    assert [each.duration for each in p['Short'].shocks] == [0.012]
    assert '0 to 0.012 s' in by_hand(p)[0]['note']
    asked.done(p, 'undo_last_step', **undo)
    assert not p['Short'].shocks and not by_hand(p)
    mark(p, 0.012)
    mark(p, 0.015)
    asked.done(p, 'remove_derivation_step', derivation='Record', step=2)
    assert not p['Short'].shocks and not by_hand(p)
    record, life = p['Record'], p['Life']
    assert not [each for each in open_findings(p, record, life, life.event('Release'), '')
                if 'Short' in str(each.finding) and 'changed' in str(each.finding)]


def test_a_record_of_no_event_is_marked_with_no_step(flights):  # noqa: F811
    mark(flights, 0.012)
    assert not flights['Record'].steps


def test_a_record_an_issue_rests_on_gets_the_step_and_is_still_said_to_have_changed(
        listed, monkeypatch):
    p = listed
    monkeypatch.setattr(marked_sources, 'resting', lambda _p: {'Short': 'Drop, revision A'})
    mark(p, 0.012)
    (step,) = by_hand(p)
    assert '0 to 0.012 s, marked by hand' in step['note']
    life = p['Life']
    assert 'source_changed' in {each.kind for each in open_findings(
        p, p['Record'], life, life.event('Release'))}


# ---- a proposed shock corrected by hand --------------------------------------------------------

COPY = 'Flight with shocks'


def correct(p, stop, shock=1):
    first = p[COPY].shocks[shock - 1]
    asked.done(p, 'set_shock', history=COPY, shock=shock, start=first.start, stop=stop)


def read_as(p):
    """{object: step} of what the forms of the derivation read, as they are offered."""
    return {made: step for made, _source, step in env.became(p, 'Record')}


def found(p):
    life = p['Life']
    return [str(each.finding) for each in open_findings(
        p, p['Record'], life, life.event('Release'), '') if 'rests on' in str(each.finding)
        or COPY in str(each.finding) and 'changed' in str(each.finding)]


def limited(p, **more):
    return made_by(p, 'limit_shocks', source=COPY, more='Flight (2) with shocks', low=25.0,
                   high=2000.0, per_octave='12', statistic='envelope', derivation='Record', **more)


def test_a_proposal_corrected_by_hand_is_the_record_offered_and_read(listed):
    p = listed
    correct(p, 3.25)
    assert COPY in read_as(p) and not found(p)
    (step,) = by_hand(p)
    assert [each['name'] for each in step['reads'] + step['produced']] == [COPY, COPY]
    assert step['recorded_by']['by'] == 'person'
    assert 'marked by hand' in step['note'] and '2.98 to 3.25 s' in step['note'] \
        and 'in place of' in step['note'] and 'outside this derivation' not in step['note']
    asked.done(p, 'reduce_shocks', source=COPY, more='Flight (2) with shocks',
               per_octave='12', derivation='Record')
    limited(p)
    assert not found(p)
    assert replay(p, p['Record'])['matches']
    asked.done(p, 'remove_shock', history=COPY, shock=3)
    (step,) = by_hand(p)
    assert COPY in read_as(p) and len(p[COPY].shocks) == 2 and '2 shocks' in step['note']


def test_the_steps_after_a_correction_are_brought_up_to_date_and_it_is_kept(listed):
    p = listed
    asked.done(p, 'reduce_shocks', source=COPY, more='Flight (2) with shocks',
               per_octave='12', derivation='Record')
    limited(p)
    correct(p, 3.25)
    assert found(p)
    asked.done(p, 'bring_up_to_date', derivation='Record')
    assert not found(p) and p[COPY].shocks[0].stop == pytest.approx(3.25)
    assert len(by_hand(p)) == 1 and len(p['Record'].steps) == 4


def louder(p, name, by=1.5, last=None):
    """The record imported again under its name: other values, and no marks on it."""
    was = p[name]
    p[name] = type(was)(was.abscissa[:last], np.real(np.asarray(was.ordinate))[:, :last] * by,
                        **{key: value for key, value in was.record_fields().items()
                           if key != 'shocks'})


def spans(p, name):
    return [(each.start, each.duration) for each in p[name].shocks or ()]


def test_a_correction_is_kept_as_made_where_its_source_changed(listed):
    p = listed
    correct(p, 3.25)
    limit, _ = limited(p)
    marks, was, (made,) = spans(p, COPY), np.asarray(p[limit].ordinate).copy(), by_hand(p)
    louder(p, 'Flight')
    foreseen = str(asked.done(p, 'bring_up_to_date', keep=False, derivation='Record').views)
    assert 'Stops it' not in foreseen and 'kept as made by hand' in foreseen
    asked.done(p, 'bring_up_to_date', derivation='Record')
    assert spans(p, COPY) == marks and not found(p)
    assert np.asarray(p[COPY].ordinate) == pytest.approx(np.asarray(p['Flight'].ordinate))
    assert np.asarray(p[limit].ordinate).max() > was.max() * 1.2
    (step,) = by_hand(p)
    assert (step['recorded_by'], step['params'], step['chosen']) == (
        made['recorded_by'], made['params'], made['chosen'])
    assert step['reads'][0]['sha256'] != made['reads'][0]['sha256']
    assert replay(p, p['Record'])['matches']
    asked.done(p, 'undo_last_step', derivation='Record', by='A. Person')
    assert spans(p, COPY) == marks and np.asarray(p[limit].ordinate) == pytest.approx(was)


@pytest.mark.parametrize('taken_out', [True, False], ids=['taken out', 'done again'])
def test_a_correction_stands_where_a_step_after_it_is_replaced_and_its_follower_run_again(
        listed, taken_out):
    p = listed
    correct(p, 3.25)
    limit, _ = limited(p)

    def shaped(margin_db, **band):
        spec, _ = made_by(p, 'shape_shock', limit=limit, tolerance='MIL-STD-810H', dof='1Z+',
                          derivation='Record', **band)
        made_by(p, 'margin_shock', specification=spec, margin_db=margin_db, derivation='Record')

    shaped(3.0)
    if taken_out:
        k = [each['operation'] for each in p['Record'].steps].index('project.shape_shock')
        asked.done(p, 'remove_derivation_step', derivation='Record', step=k + 1)
    shaped(4.0, band_high=1000.0)
    marks = spans(p, COPY)
    louder(p, 'Flight')
    asked.done(p, 'bring_up_to_date', derivation='Record')
    steps = [each['operation'] for each in p['Record'].steps]
    assert steps.count('project.shape_shock') == steps.count('project.margin_shock') == 1, steps
    assert spans(p, COPY) == marks and len(by_hand(p)) == 1 and not found(p)
    assert replay(p, p['Record'])['matches']


def test_marks_made_by_hand_on_a_source_are_kept_where_it_changed(listed):
    p = listed
    mark(p, 0.012)
    asked.done(p, 'bring_up_to_date', derivation='Record')
    louder(p, 'Short')
    asked.done(p, 'bring_up_to_date', derivation='Record')
    assert spans(p, 'Short') == [(0.0, 0.012)] and len(by_hand(p)) == 1
    record, life = p['Record'], p['Life']
    assert not [each for each in open_findings(p, record, life, life.event('Release'), '')
                if 'Short' in str(each.finding) and 'changed' in str(each.finding)]
    asked.done(p, 'undo_last_step', derivation='Record', by='A. Person')
    assert not p['Short'].shocks


def test_marks_that_do_not_fit_the_record_as_it_is_now_stop_it_with_nothing_changed(listed):
    p = listed
    correct(p, 3.25)
    louder(p, 'Flight', last=len(p['Flight'].abscissa) // 8)
    before, held = p['Record'].as_dict(), spans(p, COPY)
    answer = asked.request(p, 'bring_up_to_date', derivation='Record')
    assert answer.kind == 'refused' and COPY in answer.said and 'Nothing was changed' in answer.said
    assert p['Record'].as_dict() == before and spans(p, COPY) == held


def test_undoing_a_correction_takes_back_only_that_one(listed):
    p = listed
    was = p[COPY].shocks
    correct(p, 3.25)
    correct(p, 3.3)
    assert len(by_hand(p)) == 1
    undo = {'derivation': 'Record', 'by': 'A. Person'}
    asked.done(p, 'undo_last_step', **undo)
    assert p[COPY].shocks[0].stop == pytest.approx(3.25) and COPY in read_as(p) and not found(p)
    asked.done(p, 'undo_last_step', **undo)
    assert p[COPY].shocks == was and not by_hand(p) and not found(p)
    correct(p, 3.25)
    correct(p, 3.3)
    asked.done(p, 'remove_derivation_step', derivation='Record', step=2)
    assert p[COPY].shocks == was and not by_hand(p) and not found(p)


def test_the_report_says_the_record_was_changed_with_the_units_of_its_window(listed):
    p = listed
    correct(p, 3.25)
    limit, _ = limited(p)
    made_by(p, 'shape_shock', limit=limit, tolerance='MIL-STD-810H', dof='1Z+',
            derivation='Record')
    accept_no_check(p)
    asked.done(p, 'issue_derivation', derivation='Record', by='A. Person', with_open=True)
    text = '\n'.join(each['text'] for each in told.derivation_blocks(p) if each['kind'] == 'text')
    line = next(each for each in text.split('\n') if 'Step 2' in each and 'Mark Shock' in each)
    assert f'changed `{COPY}`' in line and ' made ' not in line, line
    assert '| Stop | 3.25 s |' in text


def stage_rows(p, title):
    views = asked.done(p, 'derivation_stages', derivation='Record').views
    table = next(view for view in views if view.get('title') == title)
    return [dict(zip(table['columns'], row, strict=False)) for row in table['rows']]


@pytest.mark.parametrize('revision', ['', 'A'])
def test_mark_shock_opens_on_the_first_shock_and_applied_untouched_moves_nothing(listed, revision):
    """Also at an issued revision, whose records can still be marked."""
    p = listed
    mark(p, 0.012, start=0.002)
    p['Record'].revision = revision
    was = p['Short'].shocks
    opens = {row['Param']: float(row['Value'])
             for row in stage_rows(p, 'Values kept from earlier steps')
             if row['Operation'] == 'project.set_shock' and row['Object'] == 'Short'}
    views = asked.done(p, 'set_shock', history='Short', shock=int(opens['shock']),
                       start=opens['start'], stop=opens['stop']).views
    np.testing.assert_allclose([(each.start, each.stop) for each in p['Short'].shocks],
                               [(each.start, each.stop) for each in was], atol=1e-9)
    assert not [view for view in views if view.get('title') == 'Moved off what it marked']


def test_a_shock_moved_off_what_it_marked_is_said(listed):
    p = listed
    mark(p, 0.012)
    (was,) = p['Short'].shocks
    views = mark(p, was.stop + 0.004, start=was.stop + 0.002).views
    (row,) = next(view for view in views if view.get('title') == 'Moved off what it marked')['rows']
    assert row['status'] == 'warn'


def test_mark_shock_applied_as_it_opens_sends_no_times_and_moves_nothing(listed):
    """The shell does not send what the form opened on, so what it shows is what is used."""
    p = listed
    mark(p, 0.012, start=0.002)
    was = p['Short'].shocks
    asked.done(p, 'set_shock', history='Short')
    np.testing.assert_allclose([(each.start, each.stop) for each in p['Short'].shocks],
                               [(each.start, each.stop) for each in was], atol=1e-9)


def test_a_shock_nobody_named_is_not_moved_off_what_it_marks(listed):
    p = listed
    mark(p, 0.012)
    was, steps = p['Short'].shocks, len(by_hand(p))
    moved = asked.request(p, 'set_shock', history='Short', start=0.014, stop=0.016)
    assert moved.kind == 'refused' and 'To mark another, give it number 2' in moved.said
    assert p['Short'].shocks == was and len(by_hand(p)) == steps
    untimed = asked.request(p, 'set_shock', history='Short', shock=2)
    assert untimed.kind == 'refused'
    assert 'state the start and the stop of shock 2' in untimed.said
    mark(p, 0.016, shock=2, start=0.014)
    assert len(p['Short'].shocks) == 2 and p['Short'].shocks[0] == was[0]


def test_a_record_with_every_shock_unmarked_is_not_ticked_to_be_read(listed):
    p = listed

    def ticked():
        return next(row['Sources'] for row in stage_rows(p, 'Sources each operation opens with')
                    if row['Operation'] == 'project.screen_shocks').split('\n')

    mark(p, 0.012)
    before = ticked()
    assert 'Short' in before
    asked.done(p, 'remove_shock', history='Short', shock=1)
    assert ticked() == [name for name in before if name != 'Short']


def test_every_shock_marked_one_at_a_time_is_kept_where_an_issue_rests_on_the_record(
        listed, monkeypatch):
    p = listed
    monkeypatch.setattr(marked_sources, 'resting', lambda _p: {'Short': 'Drop, revision A'})
    spans = [(0.0, 0.004), (0.005, 0.008), (0.009, 0.012)]
    for start, stop in spans:
        mark(p, stop, shock=len(p['Short'].shocks or ()) + 1, start=start)
    (step,) = by_hand(p)
    assert '3 shocks' in step['note']
    for _press in range(2):
        asked.request(p, 'bring_up_to_date', derivation='Record')
        assert [round(each.start, 6) for each in p['Short'].shocks] == [0.0, 0.005, 0.009]
        assert '3 shocks' in by_hand(p)[0]['note']
    life = p['Life']
    assert not {'source_changed', 'input_changed', 'step_stale'} & {
        each.kind for each in open_findings(p, p['Record'], life, life.event('Release'))}


def test_a_mark_past_the_end_of_its_record_is_a_finding_that_names_it(listed):
    p = listed
    mark(p, 0.012)
    short = p['Short']
    keep = int(np.searchsorted(short.abscissa, 0.008))
    p['Short'] = type(short)(short.abscissa[:keep], short.ordinate[:, :keep], short.response_dof)
    life = p['Life']

    def outside():
        return [each for each in open_findings(p, p['Record'], life, life.event('Release'))
                if each.kind == 'mark_outside']

    (each,) = outside()
    assert '0 to 0.012 s' in each.words and 'Short' in each.words
    assert each.severity == 'blocks' and not each.accepts
    assert asked.request(p, 'bring_up_to_date', derivation='Record').kind == 'refused'
    mark(p, 0.006)
    assert not outside()
