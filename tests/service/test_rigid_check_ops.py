"""Rigid Body Check as the shell reaches it: the bars, the picked channel's
two traces, the score table and what was judged."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_motion_geometry import Layout

from hertzforge import Project
from hertzforge.core.data import TimeHistory
from hertzforge.service import projects, verbs
from hertzforge.service.action_table import action_table
from hertzforge.service.ops_rigid_check import OPERATIONS
from hertzforge.service.protocol import ProtocolError

from .conftest import wire_views

(OP,) = OPERATIONS


@pytest.fixture(scope='module')
def layout():
    return Layout()


@pytest.fixture(scope='module')
def measured(layout):
    return layout.history()


def project_of(layout, rows, abscissa):
    out = Project()
    out.add('Run', TimeHistory(abscissa, rows, response_dof=list(layout.dofs),
                               ordinate_dim='acceleration', ordinate_unit='m/s**2'))
    out.add('Layout', layout.geometry())
    return out


@pytest.fixture
def project(layout, measured):
    return project_of(layout, np.array(measured.ordinate, dtype=float), measured.abscissa)


@pytest.fixture
def spoiled(layout, measured):
    """Channel 4 a fifth high, channel 8 reversed, channel 1 dead."""
    rows = np.array(measured.ordinate, dtype=float)
    rows[3] *= 1.2
    rows[7] *= -1.0
    rows[0] = 0.0
    return project_of(layout, rows, measured.abscissa)


def run(project, **given):
    values = OP.resolve({'source': 'Run', 'geometry': 'Layout', 'low': 8.0, 'high': 60.0,
                         **given},
                        objects={name: projects.kind_of(obj) for name, obj in project.items()},
                        verbs={name: projects.verbs_of(project, name) for name in project})
    return OP.run(project, values)


def _rows(reading):
    return {row['label']: (row['value'], row['status']) for row in reading['rows']}


def test_the_reading_draws_both_scores_and_changes_nothing(project, layout, validate):
    journal = list(project.journal)
    views = run(project)
    wire_views(views, validate)
    trac, strac, overlay, table, reading = views
    assert list(project) == ['Run', 'Layout'] and project.journal == journal
    assert [param.name for param in OP.params] == ['source', 'geometry', 'low', 'high',
                                                   'records', 'station']
    assert OP.commits is None and not OP.edits, 'a reading: nothing to apply'
    assert trac['title'] == 'TRAC of Run against the rigid motion of Layout'
    assert trac['labels'] == strac['labels'] == layout.dofs
    assert min(trac['values']) > 0.99 and trac['under'] == 0.9
    assert (strac['under'], strac['over'], strac['baseline']) == (0.9, 1.1, 1.0)
    assert trac['states'] == strac['states'] == [None] * 24 and 'notes' not in trac
    assert overlay['title'].startswith('10X+: TRAC 1.000, sTRAC 1.00')
    # the rigid-body trace follows the measured one, so the shell draws the two in the
    # comparison pair of colors
    assert [(line.get('color'), line.get('follows')) for line in overlay['series']] == [
        (None, None), (None, 0)]
    (window,) = overlay['regions']
    assert (window['x0'], window['x1']) == pytest.approx((1.0, 23.0), abs=2e-3)
    assert table['columns'] == ['Channel', 'DOF', 'TRAC', 'sTRAC', 'Not given [%]', 'Level [%]',
                                'Leverage', 'In the fit', 'Note']
    assert [row[1] for row in table['rows']] == layout.dofs
    assert table['select']['param'] == 'station' and table['select']['column'] == 0
    said = _rows(reading)
    assert said['Geometry'] == ('Layout', 'info') and said['Band'] == ('8 to 60 Hz', 'info')
    assert said['Scored'][0].endswith('the ends, where the filter settles, are left out')
    assert said['Channels'] == ('24 judged of 24 on Layout', 'info')
    assert said['Rigid motions read'] == ('6 of 6', 'info')
    assert said['Rotation'][1] == 'info'
    assert said['Result'] == (('24 of 24 channels judged move with the others and read what '
                              'they give: TRAC at least 0.9, sTRAC within 0.1 of 1'), 'pass')


def test_a_row_picked_in_the_table_draws_that_channel(project, layout):
    overlay = run(project, station=6)[2]
    assert overlay['title'].startswith(f'{layout.dofs[5]}: TRAC ')
    assert [line['name'] for line in overlay['series']] == [f'{layout.dofs[5]} Measured',
                                                            f'{layout.dofs[5]} Rigid body']


def test_channels_that_are_off_are_said_and_one_not_scored_is_never_a_pass(spoiled, layout,
                                                                          validate):
    views = run(spoiled)
    wire_views(views, validate)
    trac, strac, _overlay, table, reading = views
    # the dead channel draws no bar in either, with why; it is not under a line
    assert trac['values'][0] is None and strac['values'][0] is None
    assert trac['states'][0] is None and strac['states'][0] is None
    assert trac['notes'][0] == 'does not move in the band'
    assert strac['states'][3] == 'over' and strac['values'][3] == pytest.approx(1.2, abs=0.01)
    assert strac['states'][7] == 'under' and strac['values'][7] == pytest.approx(-1.0, abs=0.01)
    assert trac['states'][3] is None and trac['states'][7] is None, 'TRAC is blind to both'
    assert strac['notes'][3] == 'reads 1.20 times what the others give'
    assert [state for k, state in enumerate(strac['states']) if k not in (3, 7)] == [None] * 22
    assert [row[1] for row in table['rows']] == layout.dofs[1:], 'the table is of what was scored'
    assert table['rows'][2][7:] == ['no', 'reads 1.20 times what the others give']
    said = _rows(reading)
    assert said['Channels'] == ('23 judged of 24 on Layout', 'warn')
    assert said['Result'] == (('21 of 23 channels judged move with the others and read what '
                              'they give'), 'warn')
    assert said[layout.dofs[3]] == ('reads 1.20 times what the others give', 'warn')
    assert said[layout.dofs[7]] == ('reversed', 'warn')
    assert said[layout.dofs[0]] == ('not scored: does not move in the band', 'info')


def test_a_test_that_hardly_turns_the_structure_says_so_where_it_is_read(layout, validate):
    table_test = layout.table_test(0)
    project = project_of(layout, np.array(table_test.ordinate, dtype=float), table_test.abscissa)
    views = run(project)
    wire_views(views, validate)
    trac, _strac, _overlay, _table, reading = views
    said = _rows(reading)
    assert said['Rotation'][1] == 'warn'
    assert said['Rotation'][0].endswith('what a sensor\'s position is checked by')
    faint = [k for k, note in enumerate(trac['notes']) if note]
    assert faint and all(trac['values'][k] is None for k in faint)
    assert all('too little to judge it by' in trac['notes'][k] for k in faint)
    assert said[layout.dofs[faint[0]]][0].startswith('not judged: the rigid motion gives it ')
    notes = [row['value'] for row in reading['rows'] if row['status'] == 'warn']
    assert any(str(note).startswith('The structure hardly turns in the band') for note in notes)


def test_the_band_as_it_stands_and_the_linked_geometry(project, layout):
    project.link('Run', 'Layout')
    reading = run(project, geometry='', low=0.0, high=60.0)[-1]
    said = _rows(reading)
    assert said['Geometry'] == ('Layout', 'info') and said['Band'] == ('below 60 Hz', 'info')
    whole = _rows(run(project, low=0.0, high=0.0)[-1])
    assert whole['Band'] == ('as it stands, not filtered', 'info')
    assert not whole['Scored'][0].endswith('left out')


def test_what_the_core_refuses_is_refused_with_its_words(project, layout, measured):
    with pytest.raises(ProtocolError, match='takes 80 s to settle at each end'):
        run(project, low=0.1, high=60.0)
    lone = Project()
    lone.add('Run', TimeHistory(measured.abscissa, np.asarray(measured.ordinate),
                                response_dof=list(layout.dofs), ordinate_dim='acceleration',
                                ordinate_unit='m/s**2'))
    values = OP.resolve({'source': 'Run', 'low': 8.0, 'high': 60.0},
                        objects={'Run': 'time_history'},
                        verbs={'Run': projects.verbs_of(lone, 'Run')})
    with pytest.raises(ProtocolError, match='Run is on no geometry'):
        OP.run(lone, values)


def test_it_is_offered_for_a_history_of_translations(project):
    assert 'rigid_body_check' in projects.verbs_of(project, 'Run')
    assert 'rigid_body_check' not in projects.verbs_of(project, 'Layout')
    assert verbs.VERBS['project.rigid_body_check'] == 'Rigid Check'
    assert 'signals' in verbs.MODULES['project.rigid_body_check']
    row = _offered(project, ['Run'], {'Run': [0, 1, 2]})[OP.id]
    assert row['ready'] and row['verb'] == 'Rigid Check'
    assert row['fill'] == {'source': 'Run', 'records': '1-3'} and row['omit'] == ['records']
    # a geometry picked beside the history is the one checked
    both = _offered(project, ['Run', 'Layout'])[OP.id]
    assert both['ready'] and both['fill'] == {'source': 'Run', 'geometry': 'Layout',
                                              'records': ''}


def _offered(project, names, records=None):
    return {row['id']: row for column in action_table(project, names, records or {})['columns']
            for row in column['rows']}
