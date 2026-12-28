"""Infer Geometry and Infer Orientations as the shell reaches them: the preview
of the sensors read from their rigid motion, with the motions the band was read
from, and Apply."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_motion_geometry import FOUR, KINDS, Layout

from hertzforge import Geometry, Project
from hertzforge.core.data import TimeHistory
from hertzforge.service import projects, verbs
from hertzforge.service.action_table import action_table
from hertzforge.service.ops_motion import OPERATIONS, SLIDE
from hertzforge.service.protocol import ProtocolError

from .conftest import wire_views

OP, TURNED = OPERATIONS


@pytest.fixture(scope='module')
def layout():
    return Layout()


@pytest.fixture(scope='module')
def measured(layout):
    return layout.history()


@pytest.fixture
def project(layout, measured):
    out = Project()
    out.add('Run', TimeHistory(measured.abscissa, measured.ordinate,
                               response_dof=list(measured.response_dof),
                               ordinate_dim='acceleration', ordinate_unit='m/s**2'))
    out.add('Some Nodes', Geometry(node_id=list(FOUR),
                                   node_xyz=[layout.position[node] for node in FOUR],
                                   length_unit='m'))
    return out


def run(project, op=OP, **given):
    values = op.resolve({'source': 'Run', **given},
                        objects={name: projects.kind_of(obj) for name, obj in project.items()},
                        verbs={name: projects.verbs_of(project, name) for name in project})
    return op.run(project, values)


def _rows(reading):
    return {row['label']: (row['value'], row['status']) for row in reading['rows']}


def test_the_preview_draws_the_sensors_and_changes_nothing(project, validate):
    journal = list(project.journal)
    scene, motions, table, reading = run(project)
    wire_views([scene, motions, table, reading], validate)
    assert list(project) == ['Run', 'Some Nodes'] and project.journal == journal
    assert [param.name for param in OP.params] == ['source', 'low', 'high', 'known', 'span',
                                                   'mirror', 'model', 'records', 'more',
                                                   'more_records', 'slides', 'x', 'y', 'z',
                                                   'seen', 'handle', 'slide_by', 'keep']
    # what a click or a drag in the 3-D view sets is kept with the form and not asked on it
    assert [param.name for param in OP.params if param.in_view] == [
        'slides', 'x', 'y', 'z', 'seen', 'handle', 'slide_by']
    assert OP.commits == 'keep' and OP.opens_previewed
    # a point a sensor, an arrow a channel, and a line through each one-axis sensor
    assert scene['unit'] == 'undefined' and scene['nodes'].shape == (11, 3)
    assert scene['node_ids'].tolist() == [10 * k for k in range(1, 12)]
    (points,) = scene['points']
    assert points['xyz'].shape == (11, 3) and points['colors'].shape == (11, 3)
    assert scene['arrows']['labels'] == list(project['Run'].response_dof)
    assert scene['arrows']['axes'].tolist() == ['XYZ'.index(axis) for kind in KINDS for axis in kind]
    (slides,) = scene['segments']
    assert slides['xyz'].shape == (6, 3) and slides['color'] == list(SLIDE)
    # the table: no unit with no size, and a one-axis sensor's place said
    assert table['columns'] == ['Node', 'Axes', 'X', 'Y', 'Z', 'Expected error', 'Misfit [%]',
                                'Note']
    assert table['rows'][0][:2] == ['10', 'X Y Z'] and table['rows'][0][-1] == ''
    assert table['rows'][8][1:2] == ['Z'] and table['rows'][8][-1] == 'anywhere along its Z'
    # with two and three axes the sensors farthest apart are one apart, so an error is small
    assert all(0.0 < float(row[5]) < 0.005 for row in table['rows'])
    said = _rows(reading)
    assert said['Sensors'] == ('11 placed: 5 of three axes, 3 of two axes, 3 of one axis', 'pass')
    assert said['Band'][0].endswith('the lowest in which six motions stand 5 times above the '
                                    'seventh')
    assert said['Size'][1] == 'warn' and 'nodes 20 and 40 are one apart' in said['Size'][0]
    assert said['Mirror image'][1] == 'warn' and said['Mirror image'][0].startswith('open')
    assert said['Motion not explained'][1] == 'pass'
    assert said['Position error'][1] == 'pass'
    assert said['Position error'][0].startswith('expected to be about 0.')
    # sensors of three axes settle which way every axis points, and nothing is said of it
    assert 'Direction of the axes' not in said
    assert said['Not created'] == ('Apply adds the geometry', 'info')


def test_with_no_sensor_of_three_axes_the_reading_says_every_axis_may_be_reversed():
    flat = Layout(kinds=('XY', 'YZ', 'XZ', 'XY', 'YZ', 'XZ', 'Z', 'X', 'Y'))
    out = Project()
    out.add('Run', flat.history())
    out.add('Held', flat.geometry((10, 20, 30, 40)))
    said = _rows(run(out)[-1])
    value, status = said['Direction of the axes']
    assert status == 'warn' and value.startswith('open: every axis of every sensor may be '
                                                 'reversed at once')
    said = _rows(run(out, known='Held')[-1])
    assert said['Direction of the axes'] == ('settled by Held', 'pass')
    assert said['Frame'][1] == 'pass'


def test_an_error_that_is_large_or_read_from_few_channels_is_warned_of(layout):
    out = Project()
    for axis in range(3):
        out.add(f'Rocked {axis}', layout.table_test(axis, rocking=0.002, own=1.0, noise=2e-3))
    out.add('Few', Layout(kinds=('XYZ',) * 3, seed=2).history())
    *_views, table, reading = run(out, source='Rocked 0', more='Rocked 1\nRocked 2')
    said = _rows(reading)
    # the positions rest on the rocking, and that says nothing of how well
    assert said['Positions'][1] == 'info' and said['Position error'][1] == 'warn'
    assert 'Expected error' in table['columns']
    value, status = _rows(run(out, source='Few')[-1])['Position error']
    assert status == 'warn' and value.endswith('It is read from few channels and may be several '
                                               'times that')


def test_the_singular_values_are_stepped_across_their_bands_with_the_band_to_drag(project):
    _scene, motions, _table, _reading = run(project)
    assert motions['x']['scale'] == 'log' and motions['y']['unit'] is None
    assert motions['title'] == 'Singular values of Run'
    assert motions['y']['label'] == 'Singular value, of the largest'
    assert [line['name'] for line in motions['series']] == [f'Singular value {k}'
                                                            for k in range(1, 9)]
    for line in motions['series']:
        assert line['shape'] == 'steps' and len(line['edges']) == len(line['y']) + 1
        assert (line['y'] > 0).all() and line['y'].max() <= 1.0
    assert max(line['y'].max() for line in motions['series']) == 1.0
    (band,) = motions['regions']
    assert band['kind'] == 'span' and band['label'] == 'Band, chosen'
    # dragged on the plot, the band is the form's own Band from and Band to, previewed again
    assert band['drag'] == {'op': 'project.geometry_from_motion', 'params': {}, 'low': 'low',
                            'high': 'high'}
    # each band is the fewest lines that hold 160 spectra, of lines 1 Hz apart here
    from hertzforge.core.motion_geometry import BAND_SPECTRA

    frames = project['Run'].default_averaging().frames
    lines = int(np.ceil(BAND_SPECTRA / frames))
    edges = motions['series'][0]['edges']
    assert lines == 5 and edges[0] == 1.5 and np.allclose(np.diff(edges), float(lines))
    # dragged, an edge stops only midway between two lines
    assert band['grid'] == {'origin': 0.5, 'step': 1.0}
    # typed, the band is read on the lines it holds, its edges midway between them, and the
    # reading says so
    _scene, again, _table, reading = run(project, low=20.3, high=60.0)
    (band,) = again['regions']
    assert (band['x0'], band['x1'], band['label']) == (20.5, 59.5, 'Band')
    said = ('20.5 to 59.5 Hz, each edge midway between two lines 1 Hz apart', 'info')
    assert _rows(reading)['Band'] == said


def test_a_sensor_is_colored_by_what_the_fit_leaves_of_its_motion(project):
    from hertzforge.core.motion_geometry import POOR_MISFIT
    from hertzforge.service.ops_scan import AT_LIMIT, FAR, ON_SURFACE, _colors

    shades = _colors(np.array([0.0, POOR_MISFIT / 2, POOR_MISFIT, 4 * POOR_MISFIT]),
                     POOR_MISFIT / 2)
    assert shades.tolist() == [list(ON_SURFACE), list(AT_LIMIT), list(FAR), list(FAR)]
    scene, *_rest = run(project)
    # every sensor here is fitted to a fraction of a percent: all near green
    assert np.abs(scene['points'][0]['colors'].astype(int) - ON_SURFACE).max() < 25


def test_a_known_geometry_or_a_span_gives_the_size(project, layout):
    scene, _motions, table, reading = run(project, known='Some Nodes')
    said = _rows(reading)
    assert said['Size'] == ('from Some Nodes', 'pass')
    assert said['Mirror image'] == ('settled by Some Nodes', 'pass')
    assert scene['unit'] == 'm' and table['columns'][2:5] == ['X [m]', 'Y [m]', 'Z [m]']
    np.testing.assert_allclose([float(cell) for cell in table['rows'][4][2:5]],
                               layout.position[50], atol=2e-3)
    _scene, _motions, table, reading = run(project, span=0.5)
    assert _rows(reading)['Size'] == ('the span typed, between nodes 20 and 40', 'pass')
    at = {row[0]: np.array([float(cell) for cell in row[2:5]]) for row in table['rows']}
    assert np.linalg.norm(at['20'] - at['40']) == pytest.approx(0.5, rel=1e-5)


def test_the_known_nodes_are_held_where_the_data_places_every_sensor(project, layout):
    """With six motions clear, the sensors a known geometry holds are at its nodes to the
    digit, each row says which they are, and a geometry that measures its nodes in systems of
    their own gives those, with the reading counting the channels that agree."""
    _scene, _motions, table, reading = run(project, known='Some Nodes')
    rows = {row[0]: row for row in table['rows']}
    for node in FOUR:
        assert [float(cell) for cell in rows[str(node)][2:5]] == pytest.approx(
            layout.position[node], abs=5e-6)
        assert rows[str(node)][-1] == 'at its node in Some Nodes'
    assert rows['50'][-1] == 'placed from the data'
    said = _rows(reading)
    assert said['Sensors'][0].startswith('4 at their nodes in Some Nodes and 7 placed from the '
                                         'data: ')
    # positions alone: every node measured along the global axes, which turns no sensor
    assert 'Frame' not in said and 'Off [deg]' not in table['columns']
    project.add('Turned Nodes', layout.geometry(FOUR))
    _scene, _motions, table, reading = run(project, known='Turned Nodes')
    assert _rows(reading)['Frame'] == (
        ('from Turned Nodes: the sensors at its nodes in coordinate systems of their own are '
         'given those systems, and 12 of 12 of their channels read within 15 degrees of their '
         'directions there'), 'pass')
    off = table['columns'].index('Off [deg]')
    assert {row[off] for row in table['rows'] if int(row[0]) not in FOUR} == {''}
    assert all(float(row[off]) < 0.25 for row in table['rows'] if int(row[0]) in FOUR)


def test_mirror_draws_the_other_image(project):
    _scene, _motions, table, _reading = run(project)
    _scene, _motions, other, _reading = run(project, mirror=True)
    for row, was in zip(other['rows'], table['rows'], strict=True):
        if not row[6]:
            np.testing.assert_allclose([float(cell) for cell in row[2:5]],
                                       [-float(cell) for cell in was[2:5]], atol=1e-5)


def _labeled(project, measured, change):
    project.add('Labeled', TimeHistory(
        measured.abscissa, measured.ordinate,
        response_dof=[change.get(dof, dof) for dof in measured.response_dof],
        ordinate_dim='acceleration', ordinate_unit='m/s**2'))
    return run(project, source='Labeled')


def test_a_left_handed_sensor_is_said_in_its_row_and_drawn_as_it_reads(project, measured):
    scene, _motions, table, reading = _labeled(project, measured,
                                               {'20X+': '20Y+', '20Y+': '20X+'})
    notes = {row[0]: row[-1] for row in table['rows']}
    assert notes['20'] == 'left-handed as labeled' and notes['10'] == ''
    assert notes['90'] == 'anywhere along its Z'
    warned = [row['value'] for row in reading['rows']
              if row['label'] == 'Note' and row['status'] == 'warn']
    assert len(warned) == 1 and warned[0].startswith('Sensor 20: its X, Y and Z are a left-')
    # placed, and not passed: its DOFs are not as labeled
    assert _rows(reading)['Sensors'][1] == 'warn'
    # the three arrows of sensor 20 as the data has them: a left-handed set
    labels = scene['arrows']['labels']
    rows = [labels.index(dof) for dof in ('20X+', '20Y+', '20Z+')]
    assert np.linalg.det(scene['arrows']['directions'][rows].astype(float)) == pytest.approx(
        -1.0, abs=1e-3)
    others = [labels.index(dof) for dof in ('10X+', '10Y+', '10Z+')]
    assert np.linalg.det(scene['arrows']['directions'][others].astype(float)) == pytest.approx(
        1.0, abs=1e-3)


def test_a_channel_left_out_of_its_node_has_no_arrow_and_is_said(project, measured):
    scene, _motions, table, reading = _labeled(project, measured,
                                               {'20Z+': '40Z+', '40Z+': '20Z+'})
    labels = scene['arrows']['labels']
    assert '20Z+' not in labels and '40Z+' not in labels and len(labels) == 22
    notes = {row[0]: (row[1], row[-1]) for row in table['rows']}
    assert notes['20'] == ('X Y', '20Z+ left out') and notes['40'] == ('X Y', '40Z+ left out')
    said = [row['value'] for row in reading['rows'] if row['label'] == 'Note']
    assert any('20Z+ does not measure at node 20 with 20X+ and 20Y+: its line passes through '
               'sensor 40' in note for note in said)


def test_apply_adds_the_geometry(project):
    *_views, reading = run(project, known='Some Nodes', keep=True)
    assert list(project) == ['Run', 'Some Nodes', 'Run Sensors']
    assert _rows(reading)['Created'] == ('Run Sensors', 'info')
    assert 'Not created' not in _rows(reading)
    assert project.journal[-1].startswith("project.geometry_from_motion('Run', ")
    assert project['Run Sensors'].num_nodes == 11 and project['Run Sensors'].length_unit == 'm'


def test_the_records_picked_and_more_histories_are_read(project, layout):
    _scene, _motions, table, _reading = run(project, records='1-21')
    assert [row[0] for row in table['rows']] == [str(10 * k) for k in range(1, 9)]
    again = layout.history(seed=5)
    project.add('Second', TimeHistory(again.abscissa, again.ordinate,
                                      response_dof=list(again.response_dof),
                                      ordinate_dim='acceleration', ordinate_unit='m/s**2'))
    _scene, _motions, table, reading = run(project, more='Second', records='1-21',
                                           more_records='1-21')
    assert _rows(reading)['Histories'] == ('Run, Second', 'info')
    assert len(table['rows']) == 8
    # the second history's own picks: its channels then differ from the first's
    with pytest.raises(ProtocolError, match='the histories hold different channels'):
        run(project, more='Second', records='1-21', more_records='1-18')


@pytest.mark.parametrize('given, said', [
    ({'low': 80.0, 'high': 20.0}, 'from a lower frequency to a higher one'),
    ({'records': '1-6'}, '6 channels of translation; at least seven'),
    ({'span': 0.5, 'known': 'Some Nodes'}, 'not both'),
    ({'known': 'Some Nodes', 'mirror': True}, 'nothing for Mirror to choose'),
])
def test_what_cannot_be_read_is_refused_in_the_cores_words(project, given, said):
    journal = list(project.journal)
    for keep in (False, True):
        with pytest.raises(ProtocolError, match=said):
            run(project, keep=keep, **given)
    assert list(project) == ['Run', 'Some Nodes'] and project.journal == journal


def test_a_band_that_does_not_hold_six_places_the_sensors_and_says_it_is_a_guess(
        project, validate):
    """Across the first mode six motions do not stand clear. The sensors are placed on the
    six strongest all the same, and the reading says so and that the positions are a
    guess; the preview still makes nothing."""
    journal = list(project.journal)
    views = run(project, low=250.0, high=350.0)
    wire_views(views, validate)
    _scene, motions, _table, reading = views
    assert motions['view'] == 'spectrum' and motions['title'] == 'Singular values of Run'
    assert [line['role'] for line in motions['series']] == ['measured'] * 6 + ['other'] * 2
    (band,) = motions['regions']
    assert (band['x0'], band['x1'], band['label']) == (249.5, 349.5, 'Band')
    said = _rows(reading)
    assert said['Six motions'][1] == 'warn'
    assert said['Six motions'][0].startswith('Six rigid motions do not stand clear in 249.5 to '
                                             '349.5 Hz: the sixth strongest motion is ')
    assert said['Six motions'][0].endswith('and 5 times is needed. The sensors are placed on '
                                           'the six strongest all the same')
    assert said['Positions'] == (('a guess, not to be relied on: the notes say why. Infer '
                                  'Orientations reads the directions alone'), 'warn')
    assert said['Sensors'][0].startswith('11 placed')
    assert said['Not created'] == ('Apply adds the geometry', 'info')
    assert any(str(row['value']).startswith('The positions and directions are a guess')
               for row in reading['rows'])
    assert list(project) == ['Run', 'Some Nodes'] and project.journal == journal


def test_one_table_test_is_placed_as_a_guess_in_the_band_it_names(table_project, validate):
    """With the band left to be chosen and nothing standing clear, the band marked is the one
    read, the one the reading says six motions do not stand clear in."""
    views = run(table_project, source='Table X')
    wire_views(views, validate)
    _scene, motions, _table, reading = views
    (band,) = motions['regions']
    said = _rows(reading)
    assert said['Six motions'][0].startswith(
        f"Six rigid motions do not stand clear in {band['x0']:.4g} to {band['x1']:.4g} Hz")
    assert said['Band'][0].endswith('the lowest the data moves in')
    assert said['Positions'][1] == 'warn' and band['label'] == 'Band, chosen'
    assert len(motions['series']) == 8


def _offered(project, names, records=None):
    return {row['id']: row for row in action_table(project, names, records or {})['rows']}


def test_one_history_offers_it_and_a_geometry_beside_is_the_known_one(project):
    row = _offered(project, ['Run'], {'Run': [0, 1, 2]})[OP.id]
    assert row['ready'] and row['verb'] == 'Infer Geometry'
    assert row['fill'] == {'source': 'Run', 'records': '1-3', 'more': '', 'more_records': '',
                           'known': '', 'model': ''}
    assert {'records', 'more', 'more_records'} <= set(row['omit'])
    both = _offered(project, ['Run', 'Some Nodes'])[OP.id]
    assert both['ready'] and both['fill']['source'] == 'Run'
    assert both['fill']['known'] == 'Some Nodes'
    assert set(verbs.modules_of(OP)) == {'signals', 'sysid', 'random', 'modal'}


def test_several_histories_are_read_together_with_a_geometry_beside(project, measured):
    for name in ('Second', 'Third'):
        project.add(name, TimeHistory(measured.abscissa, measured.ordinate,
                                      response_dof=list(measured.response_dof),
                                      ordinate_dim='acceleration', ordinate_unit='m/s**2'))
    row = _offered(project, ['Run', 'Second', 'Third'], {'Second': [0, 1]})[OP.id]
    assert row['ready']
    assert row['fill'] == {'source': 'Run', 'more': 'Second\nThird', 'records': '',
                           'more_records': '1-2\n', 'known': '', 'model': ''}
    row = _offered(project, ['Run', 'Second', 'Some Nodes', 'Third'])[OP.id]
    assert row['ready'] and row['fill']['known'] == 'Some Nodes'
    assert (row['fill']['source'], row['fill']['more']) == ('Run', 'Second\nThird')
    # the operations that copy each history take no geometry with them
    assert 'project.rescale' not in _offered(project, ['Run', 'Second', 'Some Nodes'])
    assert _offered(project, ['Run', 'Second'])['project.rescale']['ready']


def test_it_is_under_averaging_and_reads_the_frames_set_there(project, measured):
    """The rigid motion is read in the frames a history's Averaging sets, as its PSDs
    are, so Infer Geometry is listed under Averaging. With several histories picked,
    Averaging is not offered, since it sets one history's frames, and Infer Geometry
    stands on its own."""
    from hertzforge.service.ops_settings import OPERATIONS as SETTINGS

    rows = _offered(project, ['Run'])
    assert rows['project.set_averaging']['ready']
    assert rows[OP.id]['ready'] and rows[OP.id]['under'] == 'project.set_averaging'
    (averaging,) = [op for op in SETTINGS if op.id == 'project.set_averaging']
    rate = 1.0 / float(measured.abscissa[1] - measured.abscissa[0])
    for length in (512, 2048):
        averaging.run(project, averaging.resolve(
            {'source': 'Run', 'frame_length': length, 'frames': 20},
            objects={name: projects.kind_of(obj) for name, obj in project.items()},
            verbs={name: projects.verbs_of(project, name) for name in project}))
        # the bands are lines of the frames set, from the second line up: eight of them
        # hold the 160 spectra of twenty frames
        bands = project.motion_sensors('Run').motion.bands
        assert bands[0] == pytest.approx(1.5 * rate / length)
        assert np.diff(bands) == pytest.approx(8.0 * rate / length)
    project.add('Second', TimeHistory(measured.abscissa, measured.ordinate,
                                      response_dof=list(measured.response_dof),
                                      ordinate_dim='acceleration', ordinate_unit='m/s**2'))
    together = _offered(project, ['Run', 'Second'])
    assert 'project.set_averaging' not in together
    assert together[OP.id]['ready'] and 'under' not in together[OP.id]


def test_a_history_with_too_few_translations_says_why_not(project, measured):
    project.add('Few', TimeHistory(measured.abscissa, measured.ordinate[:6],
                                   response_dof=list(measured.response_dof[:6]),
                                   ordinate_dim='acceleration', ordinate_unit='m/s**2'))
    row = _offered(project, ['Few'])[OP.id]
    assert not row['ready']
    assert row['reason'] == 'It needs seven channels of translation with their units declared'


# ---- tests on a table ----------------

SOME = (10, 20, 30, 60, 90)
TABLE = {'source': 'Table X', 'more': 'Table Y\nTable Z'}


@pytest.fixture(scope='module')
def on_table(layout):
    return layout.table_tests()


@pytest.fixture
def table_project(layout, on_table):
    out = Project()
    for axis, one in zip('XYZ', on_table, strict=True):
        out.add(f'Table {axis}', TimeHistory(one.abscissa, one.ordinate,
                                             response_dof=list(one.response_dof),
                                             ordinate_dim='acceleration', ordinate_unit='m/s**2'))
    out.add('Layout', layout.geometry(SOME))
    return out


def test_table_tests_with_no_geometry_are_placed_as_a_guess(table_project, validate):
    """Three translations and no rotation, and no geometry to give the positions: the
    sensors are placed all the same, and the reading says it is a guess and which action
    reads the directions."""
    journal = list(table_project.journal)
    scene, motions, table, reading = run(table_project, **TABLE)
    wire_views([scene, motions, table, reading], validate)
    assert table_project.journal == journal and len(table_project) == 4
    assert scene['title'] == 'Sensors of Table X, Table Y, Table Z from their motion'
    assert scene['unit'] == 'undefined' and scene['nodes'].shape == (11, 3)
    assert scene['arrows']['labels'] == list(table_project['Table X'].response_dof)
    assert [line['role'] for line in motions['series']] == ['measured'] * 6 + ['other'] * 2
    assert table['columns'] == ['Node', 'Axes', 'X', 'Y', 'Z', 'Misfit [%]', 'Note']
    said = _rows(reading)
    assert said['Sensors'] == (('11 placed: 5 of three axes, 3 of two axes, 3 of one axis'),
                               'pass')
    assert said['Six motions'][1] == 'warn' and said['Positions'][1] == 'warn'
    assert said['Not created'] == ('Apply adds the geometry', 'info')
    assert said['Mirror image'][1] == 'warn' and said['Size'][1] == 'warn'


def test_a_known_geometry_gives_a_guess_its_nodes_and_compares_nothing_with_it(table_project,
                                                                               layout):
    scene, _motions, table, reading = run(table_project, known='Layout', **TABLE)
    assert scene['title'] == ('Sensors of Table X, Table Y, Table Z: at their nodes in Layout, '
                              'and the others at a guess')
    assert scene['unit'] == 'm' and scene['node_ids'].tolist() == layout.nodes
    held = [layout.nodes.index(node) for node in SOME]
    np.testing.assert_allclose(scene['nodes'][held], [layout.position[node] for node in SOME],
                               atol=1e-6)
    # the line a one-axis sensor may sit anywhere along: through 100 and 110, which are a
    # guess, and not through 90, which is at its node
    assert len(scene['segments'][0]['xyz']) == 4
    assert table['columns'] == ['Node', 'Axes', 'X [m]', 'Y [m]', 'Z [m]', 'Misfit [%]', 'Note']
    notes = {row[0]: row[-1] for row in table['rows']}
    assert all(notes[str(node)] == 'at its node in Layout' for node in SOME)
    assert notes['40'] == 'a guess' and notes['110'] == 'a guess; anywhere along its Y'
    said = _rows(reading)
    assert said['Sensors'] == (('5 at their nodes in Layout and 6 placed at a guess: 5 of three '
                                'axes, 3 of two axes, 3 of one axis'), 'pass')
    assert said['Positions'] == (('of the sensors Layout does not hold: a guess, not to be '
                                  'relied on: the notes say why. Infer Orientations reads the '
                                  'directions alone'), 'warn')
    assert said['Size'] == ('from Layout', 'pass')
    assert not {'Frame', 'Known nodes', 'Directions'} & set(said)


def test_the_known_nodes_are_checked_against_where_the_data_puts_them(project, layout):
    """The layout is fitted without them, so a node the geometry has wrong shows."""
    said = _rows(run(project, known='Some Nodes')[3])
    value, status = said['Known nodes']
    assert status == 'pass' and value.startswith('the data puts the sensors within 0.0')
    wrong = layout.geometry(FOUR)
    wrong.node_xyz[1] = wrong.node_xyz[1] + [0.0, 0.08, 0.0]
    project.add('Wrong', wrong)
    value, status = _rows(run(project, known='Wrong')[3])['Known nodes']
    assert status == 'warn' and 'from their nodes in Wrong, the most at node ' in value


def test_apply_on_table_tests_makes_a_guess(table_project, layout):
    *_views, reading = run(table_project, keep=True, known='Layout', **TABLE)
    assert _rows(reading)['Created'] == ('Table X Sensors', 'info')
    made = table_project['Table X Sensors']
    assert list(made.node_id) == layout.nodes and made.length_unit == 'm'
    # with no geometry a span sizes the layout
    *_views, reading = run(table_project, keep=True, span=0.5, **TABLE)
    said = _rows(reading)
    assert said['Created'] == ('Table X Sensors (2)', 'info') and said['Positions'][1] == 'warn'
    guess = table_project['Table X Sensors (2)']
    assert guess.num_nodes == 11 and guess.length_unit == 'm'


# ---- Infer Orientations ------------------------------------------------------


def test_orientations_with_no_geometry_are_drawn_on_a_grid_and_made_at_the_origin(
        table_project, layout, validate):
    journal = list(table_project.journal)
    scene, motions, table, reading = run(table_project, TURNED, **TABLE)
    wire_views([scene, motions, table, reading], validate)
    assert table_project.journal == journal and len(table_project) == 4
    assert [param.name for param in TURNED.params] == ['source', 'low', 'high', 'known',
                                                       'records', 'more', 'more_records', 'keep']
    assert TURNED.commits == 'keep' and TURNED.opens_previewed
    assert scene['title'] == ('Sensors of Table X, Table Y, Table Z as they are turned, set out '
                              'on a grid to be read')
    assert len(np.unique(scene['nodes'], axis=0)) == 11 and 'segments' not in scene
    assert [line['role'] for line in motions['series']] == ['measured'] * 3 + ['other'] * 5
    assert motions['regions'][0]['drag']['op'] == 'project.orientations_from_motion'
    assert table['columns'] == ['Node', 'Axes', 'X reads along', 'Y reads along',
                                'Z reads along', 'Misfit [%]', 'Note']
    said = _rows(reading)
    assert said['Sensors'][0].startswith('11 turned, not placed: 5 of three axes')
    assert said['Positions'] == (('not in the data, which holds three translations and no '
                                  'rotation: every sensor has blank coordinates. A geometry that '
                                  'holds the nodes gives them'), 'warn')
    assert said['Frame'][1] == 'warn' and said['Mirror image'] == ('settled', 'pass')
    assert said['Not created'] == ('Apply adds the geometry', 'info')
    *_views, reading = run(table_project, TURNED, keep=True, **TABLE)
    assert _rows(reading)['Created'] == ('Table X Orientations', 'info')
    made = table_project['Table X Orientations']
    assert list(made.node_id) == layout.nodes and not made.node_xyz.any()


def test_orientations_take_the_known_nodes_and_leave_the_rest_at_the_origin(
        table_project, layout, on_table, validate):
    scene, _motions, table, reading = run(table_project, TURNED, known='Layout', **TABLE)
    wire_views([scene, table, reading], validate)
    where = np.array([layout.position[node] if node in SOME else np.zeros(3)
                      for node in layout.nodes])
    np.testing.assert_allclose(scene['nodes'], where, atol=1e-6)
    assert scene['unit'] == 'm' and scene['arrows']['labels'] == layout.dofs
    assert scene['title'].endswith('as they are turned, at their nodes in Layout')
    off = {row[0]: row[6] for row in table['rows']}
    assert all(float(off[str(node)]) < 0.25 for node in SOME) and off['40'] == ''
    said = _rows(reading)
    assert said['Positions'] == (('not in the data, which holds three translations and no '
                                  'rotation: 5 of 11 sensors are at their nodes in Layout, and '
                                  'the others have blank coordinates'), 'warn')
    assert said['Frame'] == (('fitted to Layout: 12 of 12 channels read within 15 degrees of '
                              'their directions there'), 'pass')
    *_views, reading = run(table_project, TURNED, keep=True, known='Layout', **TABLE)
    made = table_project['Table X Orientations']
    np.testing.assert_allclose(made.node_xyz, where)
    np.testing.assert_array_equal(made.dof_direction('60X+'), layout.frame[60][0])
    truth = layout.frame[70][2]
    assert np.degrees(np.arccos(min(1.0, made.dof_direction('70Z+') @ truth))) < 0.25
    # a one-axis sensor wired backwards fits as well as before, and the geometry shows it
    for axis, one in zip('XYZ', on_table, strict=True):
        dofs = ['90Z-' if dof == '90Z+' else dof for dof in one.response_dof]
        table_project.add(f'Wired {axis}', TimeHistory(
            one.abscissa, one.ordinate, response_dof=dofs, ordinate_dim='acceleration',
            ordinate_unit='m/s**2'))
    _scene, _motions, table, reading = run(table_project, TURNED, source='Wired X',
                                           more='Wired Y\nWired Z', known='Layout')
    row = next(row for row in table['rows'] if row[0] == '90')
    assert float(row[6]) > 179.0 and row[7] == 'Z reversed'
    said = _rows(reading)
    assert said['Sensors'][1] == 'warn' and said['Frame'][1] == 'warn'
    assert ('90Z- reads opposite to its direction in the geometry: its polarity is reversed',
            'warn') in [(row['value'], row['status']) for row in reading['rows']
                        if row['label'] == 'Note']


def test_orientations_leave_a_wrong_channel_out_with_no_arrow(table_project, on_table):
    for axis, one in zip('XYZ', on_table, strict=True):
        swap = {'40Z+': '90Z+', '90Z+': '40Z+'}
        table_project.add(f'Crossed {axis}', TimeHistory(
            one.abscissa, one.ordinate, response_dof=[swap.get(dof, dof) for dof in one.response_dof],
            ordinate_dim='acceleration', ordinate_unit='m/s**2'))
    scene, _motions, table, reading = run(table_project, TURNED, source='Crossed X',
                                          more='Crossed Y\nCrossed Z')
    assert '40Z+' not in scene['arrows']['labels'] and len(scene['arrows']['labels']) == 23
    row = next(row for row in table['rows'] if row[0] == '40')
    assert row[1] == 'X Y' and row[-1] == '40Z+ left out'
    assert _rows(reading)['Sensors'][1] == 'warn'
    assert any('40Z+ does not read at right angles to 40X+ and 40Y+' in str(line['value'])
               for line in reading['rows'])


def test_rocking_with_the_table_is_said_as_degrees_and_the_axes_are_off_by_about_that(layout):
    rocked = Project()
    names = [rocked.add(f'Table {axis}', one)
             for axis, one in zip('XYZ', layout.table_tests(rocking=0.03), strict=True)]
    rocked.add('Layout', layout.geometry())
    *_views, reading = run(rocked, TURNED, known='Layout', **TABLE)
    value, status = _rows(reading)['Motion not explained']
    said = float(value.split('about ')[1].split(' degrees')[0])
    off = sorted(rocked.motion_orientations(*names, known='Layout').off.values())
    assert status == 'pass' and 0.8 < said < 1.5
    # most within it, and the worst about twice it
    assert off[len(off) // 2] < said < off[-1] < 3 * said


def test_the_reading_says_which_turn_the_motion_not_explained_does_not_show(layout):
    turning = Project()
    names = [turning.add(f'Table {axis}', one) for axis, one in
             zip('XYZ', layout.table_tests(rocking=0.03, on_axis=True), strict=True)]
    turning.add('Layout', layout.geometry())
    *_views, reading = run(turning, TURNED, known='Layout', **TABLE)
    value, status = _rows(reading)['Motion not explained']
    said = float(value.split('about ')[1].split(' degrees')[0])
    off = sorted(turning.motion_orientations(*names, known='Layout').off.values())
    assert status == 'pass' and said <= 0.1 and off[len(off) // 2] > 0.5
    assert value.endswith('A turn about the axis each test moves along tilts them and does not '
                          'show here')


def test_orientations_of_a_test_that_turns_the_structure_are_refused_with_the_motions_drawn(
        project, validate):
    journal = list(project.journal)
    views = run(project, TURNED)
    wire_views(views, validate)
    motions, reading = views
    assert motions['view'] == 'spectrum' and motions['regions'][0]['label'] == 'Band, 6 stood clear'
    said = _rows(reading)
    assert said['Sensors'][1] == 'fail' and 'Infer Geometry reads the directions' in said['Sensors'][0]
    assert 'three that stand 5 times above the rest turn the sensors' in said['Bands'][0]
    with pytest.raises(ProtocolError, match='Six rigid motions stand clear'):
        run(project, TURNED, keep=True)
    assert project.journal == journal


def test_orientations_are_offered_beside_infer_geometry_with_a_geometry_as_the_known_one(
        table_project):
    names = ['Table X', 'Table Y', 'Table Z']
    for picked, known in (([*names], ''), ([*names, 'Layout'], 'Layout'),
                          (['Table X'], ''), (['Table X', 'Layout'], 'Layout')):
        row = _offered(table_project, picked)[TURNED.id]
        assert row['ready'] and row['verb'] == 'Infer Orientations'
        assert row['fill']['source'] == 'Table X' and row['fill']['known'] == known
        # the known one is the only part a geometry can play here, so nothing is asked
        assert 'roles' not in row
    assert _offered(table_project, ['Table X'])[TURNED.id]['under'] == 'project.set_averaging'


# ---- a model drawn behind the sensors ---------------------------------------


def _model(length_unit='m'):
    """A plate of one four-sided element and a bar off its corner: two
    triangles, and five lines with the plate's outline."""
    return Geometry(node_id=[1, 2, 3, 4, 5, 6],
                    node_xyz=[[-0.3, -0.3, 0.0], [0.3, -0.3, 0.0], [0.3, 0.3, 0.0],
                              [-0.3, 0.3, 0.0], [0.3, 0.3, 0.3], [9.0, 9.0, 9.0]],
                    elem_id=[1, 2], elem_type=[44, 21],
                    elem_conn=[np.array([1, 2, 3, 4]), np.array([3, 5])], elem_group=[1, 1],
                    group_id=[1], length_unit=length_unit)


def test_a_model_is_drawn_behind_sensors_a_known_geometry_has_framed(project, layout, validate):
    project.add('Model', _model())
    plain, *_rest = run(project, known='Some Nodes')
    scene, _motions, _table, reading = run(project, known='Some Nodes', model='Model')
    wire_views([scene], validate)
    # the sensors first, as without the model, then the nodes its faces and lines use
    assert scene['nodes'].shape == (16, 3) and scene['unit'] == 'm'
    np.testing.assert_array_equal(scene['nodes'][:11], plain['nodes'])
    np.testing.assert_allclose(scene['nodes'][11:], project['Model'].node_xyz[:5], atol=1e-6)
    assert scene['node_ids'].tolist() == [10 * k for k in range(1, 12)] + [1, 2, 3, 4, 5]
    assert scene['triangles'].shape == (2, 3) and scene['triangles'].min() == 11
    assert scene['lines'].shape == (5, 2) and scene['lines'].min() == 11
    assert int(max(scene['triangles'].max(), scene['lines'].max())) == 15
    assert scene['opacity'] == pytest.approx(0.3)
    # the sensors are drawn as they were
    np.testing.assert_array_equal(scene['points'][0]['xyz'], plain['points'][0]['xyz'])
    assert scene['arrows']['labels'] == plain['arrows']['labels']
    assert 'triangles' not in plain and 'opacity' not in plain
    assert _rows(reading)['Model'] == (('Model is drawn behind the sensors, in the frame Some '
                                        'Nodes sets them in'), 'info')
    assert 'Model' not in _rows(run(project, known='Some Nodes')[3])


def test_a_model_is_refused_where_the_sensors_are_in_a_frame_of_their_own(project, layout):
    project.add('Model', _model())
    project.add('Two Nodes', Geometry(node_id=[10, 20],
                                      node_xyz=[layout.position[node] for node in (10, 20)],
                                      length_unit='m'))
    project.add('Bare Model', _model(length_unit=None))
    journal = list(project.journal)
    for given, said in (
            ({}, ('the sensors are in a frame of their own, so Model cannot be drawn behind '
                  'them: a geometry that holds three of the nodes, not in a line, sets them in '
                  'its frame$')),
            ({'span': 0.5}, 'sets them in its frame$'),
            # two known nodes give the size and not the frame
            ({'known': 'Two Nodes'}, 'sets them in its frame, and Two Nodes does not$')):
        for keep in (False, True):
            with pytest.raises(ProtocolError, match=said):
                run(project, model='Model', keep=keep, **given)
    with pytest.raises(ProtocolError, match='Bare Model has no length unit, so its coordinates '
                                            'cannot be drawn with those of Some Nodes: define '
                                            'its units'):
        run(project, known='Some Nodes', model='Bare Model')
    assert project.journal == journal and 'Run Sensors' not in project


def test_a_model_is_drawn_behind_table_tests_only_with_the_geometry_that_holds_the_nodes(
        table_project, layout):
    table_project.add('Model', _model())
    with pytest.raises(ProtocolError, match='so Model cannot be drawn behind them: a geometry '
                                            'that holds three of the nodes, not in a line, '
                                            'sets them in its frame$'):
        run(table_project, model='Model', **TABLE)
    scene, _motions, _table, reading = run(table_project, known='Layout', model='Model', **TABLE)
    assert scene['nodes'].shape == (11 + 5, 3) and scene['triangles'].min() == 11
    assert scene['node_ids'].tolist() == [*layout.nodes, 1, 2, 3, 4, 5]
    assert _rows(reading)['Model'][0].endswith('in the frame Layout sets them in')
    # Apply makes the sensors' geometry, and nothing of the model is in it
    *_views, reading = run(table_project, known='Layout', model='Model', keep=True, **TABLE)
    assert list(table_project['Table X Sensors'].node_id) == layout.nodes


def test_rocking_of_the_tables_own_places_the_sensors_a_geometry_does_not_hold(layout):
    """Where the table turns the structure on its own, the sensors the geometry does not
    hold are placed from the data, in its frame, and the views say what they rest on."""
    rocked = Project()
    for axis in range(3):
        rocked.add(f'Table {"XYZ"[axis]}', layout.table_test(axis, rocking=0.003, own=1.0))
    rocked.add('Layout', layout.geometry(FOUR))
    scene, motions, table, reading = run(rocked, known='Layout', **TABLE)
    assert scene['title'] == ('Sensors of Table X, Table Y, Table Z: at their nodes in Layout, '
                              'and the others from their motion')
    assert [line['role'] for line in motions['series']] == ['measured'] * 6 + ['other'] * 2
    notes = {row[0]: row[-1] for row in table['rows']}
    assert notes['10'] == 'at its node in Layout' and notes['50'] == 'placed from the data'
    assert notes['90'] == 'placed from the data; anywhere along its Z'
    where = {int(row[0]): np.array(row[2:5], dtype=float) for row in table['rows']}
    assert all(np.linalg.norm(where[node] - layout.position[node]) < 0.03
               for node in (50, 60, 70, 80))
    said = _rows(reading)
    assert said['Sensors'][0].startswith('4 at their nodes in Layout and 7 placed from the data')
    value, status = said['Positions']
    assert status == 'info' and value.startswith('of the sensors Layout does not hold: rest on '
                                                 'the three weaker motions, 99.')
    # a one-axis sensor placed this way slides along its axis as any other
    assert scene['pick']['params']['handle'] == 90
    *_views, reading = run(rocked, known='Layout', keep=True, slides='90: 0.05', **TABLE)
    assert _rows(reading)['Created'] == ('Table X Sensors', 'info')
    assert rocked['Table X Sensors'].num_nodes == 11


# ---- a sensor of one axis slid to where it is clicked --------------------------------------


def test_a_click_slides_the_nearest_one_axis_sensor_and_the_form_keeps_how_far(
        project, layout, validate):
    """In a known geometry's frame the 3-D view takes a click: the one-axis sensor whose line
    passes nearest the place slides along its axis to it. What comes back holds how far, so
    the form keeps it, and the form run again does not act on the click twice."""
    views = run(project, known='Some Nodes')
    wire_views(views, validate)
    pick = views[0]['pick']
    assert pick['op'] == OP.id and pick['target'] == 'point' and 'in_display' not in pick
    assert pick['hint'] == ('Click where a one-axis sensor sits and it slides along its axis '
                            'to there, or drag the arrow on one')
    assert pick['params']['keep'] is False and pick['params']['seen'] == '0, 0, 0'
    assert pick['params']['slides'] == '' and 'span' not in pick['params']
    before = next(row for row in views[2]['rows'] if row[0] == '90')
    # the known geometry's nodes are held, so a sensor it does not hold says it was placed
    assert before[-1] == 'placed from the data; anywhere along its Z'
    x, y, z = (float(value) for value in layout.position[90])
    journal = list(project.journal)
    clicked = run(project, **{**pick['params'], 'x': x, 'y': y, 'z': z})
    wire_views(clicked, validate)
    assert project.journal == journal, 'a click previews'
    after = next(row for row in clicked[2]['rows'] if row[0] == '90')
    assert after[-1] == 'placed from the data; slid along its Z to where it was put'
    assert np.linalg.norm(np.array(after[2:5], dtype=float) - layout.position[90]) < 2e-3
    assert np.linalg.norm(np.array(before[2:5], dtype=float) - layout.position[90]) > 0.02
    kept = clicked[0]['pick']['params']
    assert kept['slides'].startswith('90: ') and kept['seen'] != '0, 0, 0'
    assert kept['handle'] == 90, 'the sensor clicked to its place has the arrow'
    assert _rows(clicked[-1])['One-axis sensors'][0].endswith('Slid: 90')
    # the form holds those params now: run again, the click is not acted on again
    again = run(project, **{**kept, 'x': x, 'y': y, 'z': z})
    assert again[0]['pick']['params']['slides'] == kept['slides']
    assert next(row for row in again[2]['rows'] if row[0] == '90') == after
    # and Apply makes the geometry with the sensor where it was slid to
    made = run(project, **{**kept, 'x': x, 'y': y, 'z': z, 'keep': True})
    assert _rows(made[-1])['Created'] == ('Run Sensors', 'info')
    geometry = project['Run Sensors']
    where = dict(zip(geometry.node_id.tolist(), geometry.node_xyz, strict=True))
    assert np.linalg.norm(where[90] - layout.position[90]) < 2e-3


def test_a_place_already_seen_is_not_a_click_and_a_frame_of_its_own_takes_none(project, layout):
    """The form's values hold the last place clicked: sent again with other settings they
    slide nothing. With no geometry to set the frame, a place means nothing and no click is
    taken."""
    x, y, z = (float(value) for value in layout.position[90])
    seen = f'{x:.9g}, {y:.9g}, {z:.9g}'
    views = run(project, known='Some Nodes', x=x, y=y, z=z, seen=seen)
    assert next(row for row in views[2]['rows'] if row[0] == '90')[-1] == (
        'placed from the data; anywhere along its Z')
    assert views[0]['pick']['params']['slides'] == ''
    assert 'pick' not in run(project)[0]
    with pytest.raises(ProtocolError, match="'90 0.05' is not a node and how far it is slid"):
        run(project, known='Some Nodes', slides='90 0.05')
    typed = run(project, known='Some Nodes', slides='90: 0.05')
    assert _rows(typed[-1])['One-axis sensors'][0].endswith('Slid: 90')


def test_the_arrow_on_a_one_axis_sensor_slides_it_and_no_other_way(project, layout, validate):
    """One arrow, along the sensor's axis, with nothing to turn: a drag of it slides the
    sensor it is on by that much. It starts on the first one-axis sensor and goes to the one
    a click put in its place."""
    views = run(project, known='Some Nodes')
    wire_views(views, validate)
    gizmo = views[0]['gizmo']
    assert 'turn' not in gizmo and gizmo['slide']['values'] == {'x': 'slide_by'}
    assert gizmo['slide']['op'] == OP.id and gizmo['slide']['params']['handle'] == 90
    assert gizmo['slide']['params']['keep'] is False
    before = next(row for row in views[2]['rows'] if row[0] == '90')
    assert np.allclose(gizmo['origin'], np.array(before[2:5], dtype=float), atol=1e-5)
    axes = np.array(gizmo['axes'])
    assert np.allclose(axes @ axes.T, np.eye(3), atol=1e-9), 'three axes at right angles'
    journal = list(project.journal)
    dragged = run(project, **{**gizmo['slide']['params'], 'slide_by': 0.03})
    wire_views(dragged, validate)
    assert project.journal == journal, 'a drag previews'
    after = next(row for row in dragged[2]['rows'] if row[0] == '90')
    moved = np.array(after[2:5], dtype=float) - np.array(before[2:5], dtype=float)
    assert np.allclose(moved, 0.03 * axes[0], atol=1e-5), 'along the arrow, by what it was dragged'
    assert after[-1] == 'placed from the data; slid along its Z to where it was put'
    kept = dragged[0]['pick']['params']
    assert kept['slides'] == '90: 0.03' and kept['handle'] == 90
    assert np.allclose(dragged[0]['gizmo']['origin'], np.array(after[2:5], dtype=float), atol=1e-5)
    # the form holds what the drag left and not the drag: run again, nothing slides further
    again = run(project, **kept)
    assert next(row for row in again[2]['rows'] if row[0] == '90') == after
    # a second drag adds to the first, and a click near another sensor moves the arrow to it
    twice = run(project, **{**dragged[0]['gizmo']['slide']['params'], 'slide_by': -0.01})
    assert twice[0]['pick']['params']['slides'] == '90: 0.02'
    x, y, z = (float(value) for value in layout.position[100])
    clicked = run(project, **{**twice[0]['pick']['params'], 'x': x, 'y': y, 'z': z})
    assert clicked[0]['gizmo']['slide']['params']['handle'] == 100
    assert clicked[0]['pick']['params']['slides'].startswith('90: 0.02, 100: ')
    # in a frame of the sensors' own there is nothing to drag
    assert 'gizmo' not in run(project)[0]


def test_the_forms_open_on_a_few_lines_and_the_guides_hold_the_rest():
    """A form's description is what is read before its fields: a few sentences, with what a
    click and a drag do in it. The reasoning is in the guides."""
    from hertzforge.service.ops_rigid_check import OPERATIONS as CHECK

    for op in (OP, *CHECK):
        assert len(op.summary) < 420, op.id
        assert op.summary.count('. ') <= 4, op.id
    assert 'Drag the band on the singular values' in OP.summary
    assert 'click or drag the arrow' in OP.summary


def test_the_node_table_shows_blank_coordinates_and_takes_them(table_project, monkeypatch):
    from hertzforge.service import ops_geometry

    made = table_project.orientations_from_motion('Table X', 'Table Y', 'Table Z', known='Layout')
    geometry = table_project[made]
    first, *_others = geometry.without_position()
    row = geometry.node_id.tolist().index(first)

    def typed(column, value):
        views = ops_geometry.set_entity_cell(table_project, {
            'geometry': made, 'kind': 'nodes', 'row': row + 1, 'column': column, 'value': value})
        return views[1]['rows'][row][1:4]

    was = dict(geometry.blank_xyz)
    with monkeypatch.context() as refusing:
        refusing.setattr(geometry, 'validate', lambda: int('not valid'))
        with pytest.raises(Exception, match='is not a number'):
            typed('x', '0')
    assert geometry.blank_xyz == was, 'an edit that is refused changes nothing'
    assert typed('x', '0') == ['0', '', '']
    assert first in geometry.without_position()
    typed('y', '0.5')
    assert typed('z', '0') == ['0', '0.5', '0'] and first not in geometry.without_position()
    assert typed('y', ' ') == ['0', '', '0'] and first in geometry.without_position()
    assert geometry.node_local_xyz([row])[0].tolist() == [0.0, 0.5, 0.0], 'drawn where it was'
