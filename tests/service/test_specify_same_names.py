"""Two channels given one name are never averaged into one, by any operation that reads a time
history: their mean is the level of neither. A name is what tells one channel from another, so
each operation refuses, says which records share one, and how to tell them apart."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.averaging import Averaging
from hertzforge.core.data import TimeHistory
from hertzforge.core.mission import Event, closed_form_gap
from hertzforge.core.screening import told_apart
from hertzforge.project import Project

from .specify_projects import OPERATIONS, asked
from .specify_requests import recording, request, state

#: the operations that read a record's samples through its channels' names
READING = ('condition_shocks', 'find_tones', 'lift_tones', 'limit_shocks', 'propose_shocks',
           'propose_shocks_of_several',
           'reduce_data', 'reduce_shocks', 'replicate_shock', 'replication_reference',
           'screen_shocks', 'suggest_reduction', 'suggest_shock_settings', 'track_sweep')
#: and those that take a time history and read no spectrum of it by name: Screen Data judges
#: record by record, and Apply Action works on the channels a finding names
BY_NUMBER = ('apply_finding_action', 'screen_data', 'screen_findings')

#: and those that take one a derivation has issued, which is changed by nothing since
ISSUED = ('issue_to_classical_shock', 'issue_to_mimo_twr', 'issue_to_playback', 'issue_to_twr')


def twinned(project):
    """Every time history of the project with its first channel there twice, ten times as strong
    the second time; the names of those changed."""
    changed = []
    for name, held in list(project.items()):
        if not isinstance(held, TimeHistory):
            continue
        rows = [0, *range(held.num_records)]
        y = np.array([held.ordinate[i] for i in rows])
        y[1] *= 10.0
        made = TimeHistory(held.abscissa, y, **{
            key: None if each is None else [each[i] for i in rows]
            for key, each in held.record_fields().items()})
        for key in ('averaging', 'source', 'shocks'):
            if getattr(held, key, None) is not None:
                setattr(made, key, getattr(held, key))
        project[name] = made
        changed.append(name)
    return changed


def read_by(op):
    """Whether what `asked` gives this operation is a time history."""
    project, params = asked(op)
    names = {each for value in params.values() if isinstance(value, str)
             for each in value.split('\n')}
    return any(isinstance(project.get(each), TimeHistory) for each in names if each)


def test_every_operation_that_reads_a_time_history_is_in_the_lists():
    assert {op for op in OPERATIONS if read_by(op)} == {*READING, *BY_NUMBER, *ISSUED}


@pytest.mark.parametrize(('op', 'given'), [
    *((op, {}) for op in READING),
    *(('reduce_data', {'spectrum': option.value}) for option in next(
        each for each in OPERATIONS['reduce_data'].params if each.name == 'spectrum').options),
    ('reduce_shocks', {'dofs': '1Z+'})])
def test_two_channels_of_one_name_are_refused_and_named(op, given):
    project, params = asked(op)
    assert twinned(project)
    before = state(project)
    answer = request(project, op, **{**params, **given})
    assert answer.kind == 'refused', answer.said
    assert '1Z+' in answer.said and 'Rename DOF' in answer.said
    assert state(project) == before


@pytest.mark.parametrize('op', ISSUED)
def test_an_issued_record_takes_no_second_channel_of_one_name(op):
    project, _params = asked(op)
    with pytest.raises(ValueError, match='was issued .* and does not change'):
        twinned(project)


def two_named_alike():
    rng = np.random.default_rng(0)
    return recording([0.05 * rng.standard_normal(20000), 0.5 * rng.standard_normal(20000)],
                     dofs=['1Z+', '1Z+'])


@pytest.mark.parametrize('spectrum', ['density', 'maximax'])
def test_named_apart_they_keep_their_own_levels(spectrum):
    project = Project('Two')
    project.add('Run', two_named_alike())
    given = {'source': 'Run', 'spectrum': spectrum}
    answer = request(project, 'reduce_data', **given)
    assert answer.kind == 'refused' and 'records 1, 2' in answer.said
    project['Run'].response_dof = ['1Z+', '2Z+']
    before = set(project)
    answer = request(project, 'reduce_data', **given)
    assert answer.kind == 'ok', answer.said
    made = project[(set(project) - before).pop()]
    assert made.num_records == 2
    level = np.median(np.real(made.ordinate), axis=1)
    assert level[1] / level[0] == pytest.approx(100.0, rel=0.1)


def test_one_of_them_is_picked_by_its_record_number():
    project, params = asked('find_tones')
    twinned(project)
    for record in ('1', '2'):
        answer = request(project, 'find_tones', **{**params, 'records': record, 'more': ''})
        assert answer.kind == 'ok', answer.said


def test_the_captures_a_controller_saved_apart_are_one_channel():
    history = two_named_alike()
    history.averaging = Averaging(20000, frames=1)
    assert history.split_into_frames
    told_apart(history)
    project = Project('Captures')
    project.add('Run', history)
    for spectrum in ('density', 'maximax'):
        before = set(project)
        answer = request(project, 'reduce_data', source='Run', spectrum=spectrum)
        assert answer.kind == 'ok', answer.said
        assert project[(set(project) - before).pop()].num_records == 1


@pytest.mark.parametrize('record', [0, 1])
def test_the_closed_form_is_read_off_the_events_own_record(record):
    history = two_named_alike()
    gap = closed_form_gap(Event('Run', history, 20.0, 1.0, record), b=4.0, q=10.0,
                          frequencies=[20.0, 40.0], averaging=Averaging(1000).filled(20000, 1e3))
    assert np.all(np.abs(gap.level_db) < 1.0)
