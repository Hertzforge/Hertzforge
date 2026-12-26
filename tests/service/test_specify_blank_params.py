"""No param of a Specify operation left blank ends in an internal error: a blank is taken for
what it means, or refused in words."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.service.server import OPERATIONS

from . import specify_projects
from .specify_states import RECORD, REQUESTS, ask, request, state
from .test_generate_ops import _notch_project
from .test_specify_screen import history, noise, number

BY_ID = {op.id: op for op in OPERATIONS}
#: what a field left blank, or with no more than a mark in it, sends
MATRIX = {'specification': 'Cruise Reference Matrix', **RECORD}
#: the operations neither table of requests has one for: the state each runs on and its request
OTHERS = {
    'edit_specification': ('reference', {**MATRIX, 'warning': '-1, 1'}),
    'set_breakpoint': ('reference', {**MATRIX, 'row': 3, 'column': '1X+', 'value': '0.5'}),
    'add_breakpoint': ('random', {'specification': '{spec}', 'frequency': 33.0, **RECORD}),
    'remove_breakpoint': ('reference', {**MATRIX, 'frequency': 30.0}),
    'scale_specification': ('random', {'specification': '{spec}', 'decibels': 2.0, **RECORD}),
    'set_tolerance': ('random', {'specification': '{spec}', 'alarm_db': 2.0, 'abort_db': 5.0, **RECORD}),
    'set_band_edge': ('reference', {**MATRIX, 'kind': 'abort', 'side': 'upper', 'segments': '1',
                                    'decibels': 5.0}),
    'specification_areas': ('random', {'specification': '{spec}'}),
    'create_specification': ('random', {'name': 'Typed', 'rows': '1Z+',
                                        'breakpoints': '20, 1\n200, 1'}),
    'fatigue': ('random', {'source': 'Flight 1', 'duration': 60.0}),
    'field_limit': ('random', {'source': 'Flight 1', **RECORD}),
    'octave_bands': ('random', {'spectrum': 'Flight 1', 'per_octave': 3, **RECORD}),
    'drive_prediction': ('reference', {'specification': '{spec}', 'frf': 'Lab FRFs'}),
    'notch_prediction': ('notched', {'specification': 'Spec', 'frf': 'T', 'profiles': 'Spec'}),
}
#: what a request holds besides the choice that shows a field, where that choice alone is not taken:
#: by operation and field. A field that is not in the request it comes from is not tried by one
#: that is refused ahead of it
RESPONSE = {'function': 'Transfer', 'channel': '7Z+', 'response_limit': 98.0, 'center_hz': 0.0,
            'width_hz': 0.0, 'depth_db': 0.0}
MORE = {
    ('apply_finding_action', 'corner_hz'): {'findings': '{offset}'},
    ('apply_finding_action', 'order'): {'data': 'Drifting Screened', 'findings': '{trend}'},
    ('choose_gauges_and_controls', 'factor'): {'factor': 1.2},
    # one record has no scatter to estimate
    ('derive_table_reference', 'statistic'): {'sigma_db': 3.0},
    ('expand_field', 'factor'): {'factor': 1.2},
    ('propose_shocks', 'events'): {'events': '1'},
    ('reference_from_levels', 'measured'): {'measured': 'Run 1'},
    ('set_test_duration', 'test_duration'): {'test_duration': 60.0},
    ('shape_shock', 'points'): {'points': 4},
    ('shape_sine', 'segments'): {'segments': '5 to 14 Hz: 0.2 in peak to peak\n14 to 100 Hz: 2 g'},
    **{('notch_sine', field): RESPONSE for field in ('function', 'channel', 'response_limit')},
}
ALL = sorted({*REQUESTS, *specify_projects.REQUESTS, *OTHERS})
BLANKS = {'string': ('', ' ', ','), 'number': ('', None), 'integer': ('', None),
          'enum': ('', ' ', None), 'boolean': ('', None)}


def asked(op, path):
    if op in REQUESTS:
        return request(op, path)
    if op in specify_projects.REQUESTS:
        return specify_projects.asked(op, path)
    which, given = OTHERS[op]
    if which == 'notched':
        return _notch_project(0.18), given
    project, names = state(which)
    return project, {key: value.format(**names) if isinstance(value, str) else value
                     for key, value in given.items()}


def filled(op, param, path):
    """A request that uses a field: the operation's own, with the choice that shows it made and
    what that choice needs."""
    project, given = asked(op, path)
    if param.shown_with:
        given = {**given, **dict([param.shown_with[:2]])}
    more = MORE.get((op, param.name), {})
    if more.get('data'):
        x = noise(1)
        project.add('Drifting', history(x + np.linspace(-8.0, 8.0, x.shape[1])))
        assert ask(project, 'screen_data', source='Drifting', **RECORD).kind == 'ok'
    if op == 'apply_finding_action' and more:
        name, kind = more.get('data', given['data']), more['findings'].strip('{}')
        more = {**more, 'findings': number(project, kind, name)}
    return project, {**given, **more}


@pytest.fixture(autouse=True)
def in_its_own_folder(tmp_path, monkeypatch):
    """A file name typed as "," is a file name, so it is written where the test runs."""
    monkeypatch.chdir(tmp_path)


@pytest.mark.parametrize('op', ALL)
def test_the_request_is_taken_with_nothing_blank(op, tmp_path):
    """By each field in use: one refused for another reason would never come to the blank."""
    refused, tried = {}, []
    for k, param in enumerate(BY_ID[f'project.{op}'].params):
        project, given = filled(op, param, tmp_path / f'File {k}')
        if given not in tried:
            answer = ask(project, op, **given)
            refused |= {} if answer.kind == 'ok' else {param.name: answer.said}
            tried += [] if str(tmp_path) in str(given) and tried else [given]
    assert refused == {}


def test_every_operation_of_the_workspace_has_a_request_here():
    ids = {op.id.removeprefix('project.') for op in OPERATIONS if op.workspace == 'specify'
           or any(param.name == 'derivation' for param in op.params)}
    assert ids - {*REQUESTS, *specify_projects.REQUESTS, *OTHERS} == set()


@pytest.mark.parametrize('op', ALL)
def test_a_blank_is_taken_or_refused_in_words(op, tmp_path):
    crashed, tried = [], []
    for param in BY_ID[f'project.{op}'].params:
        for blank in BLANKS.get(param.type, ('',)):
            project, given = filled(op, param, tmp_path / f'File {len(tried)}')
            tried.append(param.name)
            answer = ask(project, op, **{**given, param.name: blank})
            if answer.kind == 'crash':
                crashed.append((param.name, blank, answer.said))
    assert not crashed
    assert {*tried} == {param.name for param in BY_ID[f'project.{op}'].params}


@pytest.mark.parametrize('blank', ['', ' ', ','])
@pytest.mark.parametrize('keep', [True, False])
def test_blank_slopes_are_refused_with_what_to_type(blank, keep):
    project, names = state('random')
    given = {'limit': names['limit'], 'max_breakpoints': 12, 'slopes': blank, 'keep': keep, **RECORD}
    answer = ask(project, 'shape_profile', **given)
    assert answer.kind == 'refused' and 'no slopes are given' in answer.said
    assert ask(project, 'shape_profile', **given, shape='lines').kind == 'ok'
