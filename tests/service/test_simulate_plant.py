"""Simulate's plant from the project: the Plant panel's preview
(`project.simulation_plant`) and the plant file the station is selected
with (`project.plant_file`), on a small set of modes and a channel table
with two drives."""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

import hertzforge
from hertzforge.core.channel_table import ChannelTable
from hertzforge.core.data import Frf
from hertzforge.io.setup_convert import BAND_SHARE_OF_RATE
from hertzforge.service import ops_simulate, projects, verbs
from hertzforge.service.ops_simulate import OPERATIONS, PREVIEW_ELEMENTS, plant_file
from hertzforge.service.protocol import ProtocolError
from hertzforge.units import si_factor

from .conftest import wire_views
from .test_projects import _exchange

OP = OPERATIONS[0]
LBF = si_factor('lbf', 'force')


def _table(outputs=3):
    """`outputs` accelerations in g at nodes 2 on, then drives at nodes 1 and 2."""
    directions = ['X+', 'X-', 'X+'] + ['X+'] * outputs
    table = ChannelTable({
        'channel': list(range(1, outputs + 3)),
        'node': [*range(2, outputs + 2), 1, 2],
        'direction': [*directions[:outputs], 'X+', 'X+'],
        'channel_type': [*['acceleration'] * outputs, '', ''],
        'unit': [*['g'] * outputs, 'V', 'V'],
        'role': ['response'] * (outputs + 2)})
    table.add_controller_settings()
    for row in (outputs, outputs + 1):
        table.frame.loc[row, 'drive'] = 'True'
    return table


@pytest.fixture
def project():
    held = hertzforge.Project()
    held.add('Modes', hertzforge.ShapeSet(
        frequency=[0.0, 50.0, 120.0, 900.0, 5000.0],
        damping=[0.0, 0.01, 0.03, 0.02, 0.02],
        coordinate=['1X+', '2X+', '3X+', '4X+'],
        shape_matrix=[[0.50, 0.50, 0.50, 0.50],
                      [0.31, -0.62, 0.44, 0.27],
                      [-0.58, 0.12, 0.73, -0.35],
                      [0.21, 0.66, -0.17, 0.52],
                      [0.40, -0.30, 0.20, 0.10]],
        modal_mass=[1.0, 1.0, 2.0, 0.5, 1.0], mass_unit='kg'))
    held.add('Channels', _table())
    return held


def values(project, **given):
    given = {'source': 'Modes', 'table': 'Channels', 'force_per_volt': 100.0 * LBF,
             'maximum': 2000.0, **given}
    return OP.resolve(given, objects={name: projects.kind_of(obj)
                                      for name, obj in project.items()}, verbs={})


def run(project, **given):
    return OP.run(project, values(project, **given))


def test_the_preview_is_the_plants_rows_and_the_frfs_it_plays(project, validate):
    views = run(project)
    wire_views(views, validate)
    spectrum, table, reading = views
    plant = project.simulation_plant('Modes', 'Channels', force_per_volt=100.0,
                                     force_unit='lbf', maximum_frequency=2000.0)
    assert table['columns'] == ['Channel', 'Plays as', 'DOF', 'Type', 'Unit']
    assert table['rows'] == [['4', 'Drive', '1X+', '', 'V'], ['5', 'Drive', '2X+', '', 'V'],
                             ['1', 'Output', '2X+', 'acceleration', 'g'],
                             ['2', 'Output', '3X-', 'acceleration', 'g'],
                             ['3', 'Output', '4X+', 'acceleration', 'g']]
    # every element of a small plant, each drive's outputs together
    assert [line['name'] for line in spectrum['series']] == [
        '2X+ / 1X+', '3X- / 1X+', '4X+ / 1X+', '2X+ / 2X+', '3X- / 2X+', '4X+ / 2X+']
    assert spectrum['y']['unit'] == 'g/V' and spectrum['title'].endswith('of the structure')
    lines = np.asarray(spectrum['series'][0]['x'])
    assert lines[-1] == pytest.approx(1.25 * 900.0)
    want = np.abs(plant.frf(lines))
    assert np.allclose(spectrum['series'][1]['y'], want[:, 1, 0])
    assert np.allclose(spectrum['series'][5]['y'], want[:, 2, 1])
    rows = {row['label']: row['value'] for row in reading['rows']}
    assert rows['Modes'] == '4 of 5' and rows['Moved up'] == 1.0 and rows['Left out'] == 1.0
    assert (rows['Drives'], rows['Outputs'], rows['Units']) == (2.0, 3.0, 'g')
    assert rows['Drawn'] == 'all 6 FRFs' and rows['Filter'].startswith('plain')
    assert 'sample rate' in rows['Note']
    assert list(project) == ['Modes', 'Channels'], 'a preview keeps nothing'


def test_with_the_runs_sample_rate_the_preview_is_what_the_simulator_plays(project):
    spectrum, _table, reading = run(project, sample_rate=2048.0, band=950.0, delay=2)
    plant = project.simulation_plant('Modes', 'Channels', force_per_volt=100.0,
                                     force_unit='lbf', maximum_frequency=2000.0,
                                     sample_rate=2048.0, band_hz=950.0,
                                     transport_delay_samples=2)
    lines = np.asarray(spectrum['series'][0]['x'])
    assert spectrum['title'].endswith('as played') and lines[-1] < 1024.0
    assert np.allclose(spectrum['series'][0]['y'], np.abs(plant.frf(lines, 2048.0))[:, 0, 0])
    rows = {row['label']: (row['value'], row['status']) for row in reading['rows']}
    assert rows['Delay'][0] == 6.0 and 'Note' not in rows
    # the preview runs past the fitted band, and says the plant is not held there
    assert rows['Filter'][1] == 'warn'
    assert rows['Filter'][0] == ('fitted to 950 Hz; above it the structure is not held to these '
                                 'FRFs')
    plain, _table, _reading = run(project, sample_rate=2048.0)
    plant = project.simulation_plant('Modes', 'Channels', force_per_volt=100.0,
                                     force_unit='lbf', maximum_frequency=2000.0)
    assert np.allclose(plain['series'][0]['y'], np.abs(plant.frf(lines, 2048.0))[:, 0, 0])
    assert not np.allclose(plain['series'][0]['y'], np.abs(plant.frf(lines))[:, 0, 0], rtol=0.05)


def test_the_preview_holds_the_modes_picked_and_the_name_given(project):
    spectrum, table, reading = run(project, modes='2, 4', name='Bracket')
    rows = {row['label']: row['value'] for row in reading['rows']}
    assert rows['Modes'] == '2 of 5' and rows['Moved up'] == 0.0
    assert spectrum['title'].startswith('Bracket: ') and table['title'].startswith('Bracket: ')


def test_a_large_plant_is_drawn_at_its_drive_points_and_says_so(project):
    outputs = PREVIEW_ELEMENTS // 2 + 1
    nodes = np.arange(1, outputs + 2)
    project.add('Wide', hertzforge.ShapeSet(
        frequency=[50.0, 120.0], damping=[0.01, 0.03],
        coordinate=[f'{node}X+' for node in nodes],
        shape_matrix=[np.sin(0.7 * nodes), np.cos(0.4 * nodes)], mass_unit='kg'))
    project.add('Many', _table(outputs))
    spectrum, table, reading = run(project, source='Wide', table='Many')
    assert len(table['rows']) == outputs + 2
    # the drive at 1X has no output there and is drawn at the first; the one at 2X at its own
    assert [line['name'] for line in spectrum['series']] == ['2X+ / 1X+', '2X+ / 2X+']
    rows = {row['label']: row['value'] for row in reading['rows']}
    assert rows['Drawn'] == f'2 of the {2 * outputs} FRFs'


def test_outputs_in_several_units_are_drawn_with_no_unit(project):
    table = _table()
    table.frame.loc[1, 'unit'] = 'm/s^2'
    project.add('Mixed', table)
    spectrum, _table_view, reading = run(project, table='Mixed')
    assert spectrum['y']['unit'] is None
    assert {row['label']: row['value'] for row in reading['rows']}['Units'] == 'g, m/s^2'


def test_a_mode_above_half_the_sample_rate_is_refused_by_the_plain_filter_and_kept_for_a_run(
        project):
    """The plain filter has no way to play such a mode, and says a fitted band keeps
    it; the plant made for a run is fitted, so it keeps the mode."""
    with pytest.raises(ProtocolError, match='at or above the Nyquist frequency, 800 Hz') as no:
        run(project, sample_rate=1600.0)
    assert 'fit the modes over a band' in str(no.value)
    kept = plant_file(project, values(project, sample_rate=1600.0))
    assert 'at or above 800 Hz, half the sample rate, kept' in kept['summary']
    with open(kept['path'], encoding='utf-8') as file:
        written = json.load(file)
    assert written['discretization']['kind'] == 'fitted'
    assert max(mode['f_hz'] for mode in written['modes']) >= 800.0


@pytest.mark.parametrize('given, message', [
    ({'modes': '2', 'maximum': 40.0}, 'drops every mode'),
    ({'modes': '9'}, 'mode'),
])
def test_what_the_plant_refuses_the_preview_and_the_file_refuse_in_its_words(
        project, given, message):
    with pytest.raises(ProtocolError, match=message) as refused:
        run(project, **given)
    assert refused.value.code == 'refused'
    with pytest.raises(ProtocolError, match=message):
        plant_file(project, values(project, **given))


def test_left_blank_a_volt_of_drive_is_a_unit_of_force(project):
    """Nothing in a project states an amplifier's and a shaker's gain: left at zero, a
    volt of drive is one newton when the table reads no force."""
    blank = OP.resolve({'source': 'Modes', 'table': 'Channels', 'maximum': 2000.0},
                       objects={name: projects.kind_of(obj) for name, obj in project.items()},
                       verbs={})
    assert blank['force_per_volt'] == 0.0
    plant = project.simulation_plant('Modes', 'Channels', force_per_volt=1.0,
                                     maximum_frequency=2000.0)
    lines = np.array([20.0, 50.0, 300.0])
    assert np.allclose(ops_simulate._plant(project, blank).frf(lines), plant.frf(lines),
                       rtol=1e-12)


def test_the_plant_file_is_the_previewed_plant_with_its_checksum(project):
    said = plant_file(project, values(project, sample_rate=4096.0, band=1200.0, noise=0.002))
    path = Path(said['path'])
    assert said['sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert (said['name'], said['kind']) == ('Modes', 'modal')
    assert said['summary'].startswith('4 modes, 2 drives, 3 outputs')
    plant = project.simulation_plant('Modes', 'Channels', force_per_volt=100.0,
                                     force_unit='lbf', maximum_frequency=2000.0,
                                     band_hz=1200.0, noise_rms=0.002)
    assert json.loads(path.read_text(encoding='utf-8')) == plant.as_file()
    # a second file does not take the first one's place
    assert plant_file(project, values(project))['path'] != said['path']


def test_the_operation_has_no_row_until_the_plant_panel_asks_it():
    assert OP.id in verbs.HIDDEN and verbs.modules_of(OP) == ('simulate',)


def test_over_the_socket_the_force_is_typed_in_the_display_system(project, tmp_path, validate):
    """The file is built from the values the preview was run with, taken from the
    display system the same way: 100 typed in pounds is 100 lbf a volt in both."""
    saved = str(tmp_path / 'plant.hforge')
    project.save(saved)
    given = {'source': 'Modes', 'table': 'Channels', 'force_per_volt': 100.0,
             'maximum': 2000.0}
    opened, previewed, written, unknown = (got[-1] for got in asyncio.run(_exchange([
        ('project.open', {'path': saved}),
        ('op.run', {'op': 'project.simulation_plant', 'params': given}),
        ('project.plant_file', {'params': given}),
        ('project.plant_file', {'params': given, 'path': 'elsewhere.json'})])))
    assert 'result' in opened and 'result' in previewed and 'result' in written
    validate({'params': given}, 'projectPlantFileParams')
    validate(written['result'], 'projectPlantFileResult')
    plant = project.simulation_plant('Modes', 'Channels', force_per_volt=100.0,
                                     force_unit='lbf', maximum_frequency=2000.0)
    held = json.loads(Path(written['result']['path']).read_text(encoding='utf-8'))
    # the file is made for a run: with no rate given, at `RUN_RATE_HZ`, fitted over the
    # share of it a seeded test analyzes
    rate = ops_simulate.RUN_RATE_HZ
    assert held == project.simulation_plant(
        'Modes', 'Channels', force_per_volt=100.0, force_unit='lbf', maximum_frequency=2000.0,
        sample_rate=rate, band_hz=BAND_SHARE_OF_RATE * rate).as_file()
    assert held['discretization'] == {'kind': 'fitted', 'band_hz': BAND_SHARE_OF_RATE * rate}
    spectrum = previewed['result']['views'][0]
    lines = np.asarray(spectrum['series'][0]['x'])
    assert np.allclose(spectrum['series'][0]['y'], np.abs(plant.frf(lines))[:, 0, 0], rtol=1e-6)
    assert spectrum['y']['unit'] == 'g/V', 'a plant is read in its own units'
    assert 'result' not in unknown and 'path' in unknown['error']['message']


# ---- a plant from FRFs -------------------------------------------------------------

FRF_OP = OPERATIONS[1]
#: every output of the fixture's table against both of its drives
PAIRS = [(response, reference) for response in ('2X+', '3X+', '4X+')
         for reference in ('1X+', '2X+')]


def _frfs(shapes, lines, units=('m/s^2', 'N'), scale=1.0):
    """The elastic modes' accelerations per unit force at `PAIRS`, declared in `units`."""
    response, reference = [p[0] for p in PAIRS], [p[1] for p in PAIRS]
    si = shapes.kept([1, 2, 3]).synthesize_frf(lines, response, reference, power=2) * scale
    frf = Frf(lines, si * si_factor(units[1]) / si_factor(units[0]),
              response_dof=response, reference_dof=reference)
    frf.define_units(*units)
    return frf


@pytest.fixture
def measured(project):
    """The fixture project with FRFs to 1024 Hz, 2 Hz apart, per unit force; the same per
    volt of a drive that makes 40 N a volt; and lines too fine to play whole."""
    shapes = project['Modes']
    project.add('Measured', _frfs(shapes, np.arange(0.0, 1025.0, 2.0)))
    project.add('Per volt', _frfs(shapes, np.arange(0.0, 1025.0, 2.0), ('g', 'V'), 40.0))
    project.add('Fine', _frfs(shapes, np.arange(0.0, 60.01, 0.25)))
    return project


def frf_values(project, **given):
    given = {'source': 'Measured', 'table': 'Channels', 'force_per_volt': 100.0 * LBF, **given}
    return FRF_OP.resolve(given, objects={name: projects.kind_of(obj)
                                          for name, obj in project.items()}, verbs={})


def frf_run(project, **given):
    return FRF_OP.run(project, frf_values(project, **given))


def test_the_preview_of_a_plant_from_frfs_is_its_rows_and_the_frfs_it_holds(measured, validate):
    views = frf_run(measured)
    wire_views(views, validate)
    spectrum, table, reading = views
    plant = measured.simulation_plant('Measured', 'Channels', force_per_volt=100.0,
                                      force_unit='lbf')
    assert plant.kind == 'frf'
    assert table['rows'] == [['4', 'Drive', '1X+', '', 'V'], ['5', 'Drive', '2X+', '', 'V'],
                             ['1', 'Output', '2X+', 'acceleration', 'g'],
                             ['2', 'Output', '3X-', 'acceleration', 'g'],
                             ['3', 'Output', '4X+', 'acceleration', 'g']]
    assert [line['name'] for line in spectrum['series']] == [
        '2X+ / 1X+', '3X- / 1X+', '4X+ / 1X+', '2X+ / 2X+', '3X- / 2X+', '4X+ / 2X+']
    assert spectrum['y']['unit'] == 'g/V' and spectrum['title'].endswith('of the structure')
    # drawn at the FRFs' own lines above 0 Hz
    lines = np.asarray(spectrum['series'][0]['x'])
    assert np.array_equal(lines, np.arange(2.0, 1025.0, 2.0))
    assert np.allclose(spectrum['series'][1]['y'], np.abs(plant.matrix[1:, 1, 0]))
    assert np.allclose(spectrum['series'][5]['y'], np.abs(plant.matrix[1:, 2, 1]))
    rows = {row['label']: row['value'] for row in reading['rows']}
    assert rows['Lines'] == '513, 2 Hz apart, to 1024 Hz'
    assert rows['Per'] == 'unit force, scaled by the force per volt'
    assert (rows['Drives'], rows['Outputs'], rows['Units']) == (2.0, 3.0, 'g')
    assert rows['Delay'] == 256.0 and rows['Drawn'] == 'all 6 FRFs'
    assert 'above 1024 Hz is nothing' in rows['Note'] and 'Below' not in rows
    assert 'Measured' in measured and len(list(measured)) == 5, 'a preview keeps nothing'


def test_with_the_runs_sample_rate_the_frf_preview_says_what_the_simulator_plays(measured):
    spectrum, _table_view, reading = frf_run(measured, sample_rate=4096.0, delay=3, block=64)
    plant = measured.simulation_plant('Measured', 'Channels', force_per_volt=100.0,
                                      force_unit='lbf', block_frames=64,
                                      transport_delay_samples=3)
    lines = np.asarray(spectrum['series'][0]['x'])
    assert spectrum['title'].endswith('as played')
    assert np.allclose(spectrum['series'][4]['y'], np.abs(plant.frf(lines, 4096.0))[:, 1, 1])
    rows = {row['label']: (row['value'], row['status']) for row in reading['rows']}
    assert rows['Delay'][0] == 67.0 and 'Note' not in rows
    assert rows['Above'] == (('no response above 1024 Hz, the last line of the FRFs; the run '
                             'reaches 2048 Hz'), 'warn')
    # 2 Hz lines are half a second, 2048 samples: all of it is played
    assert rows['Played'] == ('all 0.5 s the lines hold', 'info')
    # at a rate the FRFs reach half of, nothing is missing above them
    _spectrum, _table_view, reading = frf_run(measured, sample_rate=2048.0)
    assert 'Above' not in {row['label'] for row in reading['rows']}


def test_lines_finer_than_the_simulator_plays_are_said_on_the_reading(measured):
    spectrum, _table_view, reading = frf_run(measured, source='Fine', sample_rate=4096.0)
    rows = {row['label']: (row['value'], row['status']) for row in reading['rows']}
    assert rows['Played'] == (('2 s of the 4 s the lines hold: a peak narrower than 0.5 Hz is '
                              'played wider and lower than the FRFs have it'), 'warn')
    # the peak at 50 Hz is drawn as it is played, lower than the FRFs hold it
    plant = measured.simulation_plant('Fine', 'Channels', force_per_volt=100.0, force_unit='lbf')
    lines = np.asarray(spectrum['series'][0]['x'])
    at = int(np.argmin(np.abs(lines - 50.0)))
    assert lines[at] == 50.0
    assert spectrum['series'][0]['y'][at] < 0.99 * np.abs(plant.frf([50.0])[0, 0, 0])
    with pytest.raises(ProtocolError, match='more than 16777216 points') as refused:
        frf_run(measured, source='Fine', sample_rate=5e6)
    assert refused.value.code == 'refused'


def test_frfs_per_volt_are_played_as_they_are_and_take_no_force(measured):
    spectrum, _table_view, reading = frf_run(measured, source='Per volt', force_per_volt=0.0)
    rows = {row['label']: row['value'] for row in reading['rows']}
    assert rows['Per'] == 'volt of drive'
    same = measured.simulation_plant('Measured', 'Channels', force_per_volt=40.0)
    assert np.allclose(spectrum['series'][2]['y'], np.abs(same.matrix[1:, 2, 0]))
    with pytest.raises(ProtocolError, match='per volt of drive already'):
        frf_run(measured, source='Per volt')
    with pytest.raises(ProtocolError, match='per unit force, so the structure needs the force'):
        frf_run(measured, force_per_volt=0.0)


@pytest.mark.parametrize('given, message', [
    ({'records': '1, 2, 3'}, 'no acceleration at 3X for the reference at 2X'),
    ({'records': '9'}, 'record'),
    ({'block': 100}, 'a power of two samples; 100 is not'),
    ({'table': 'Modes'}, 'table'),
    ({'source': 'Modes'}, 'source'),
])
def test_what_a_plant_from_frfs_refuses_the_preview_and_the_file_refuse(
        measured, given, message):
    with pytest.raises(ProtocolError, match=message):
        frf_run(measured, **given)
    with pytest.raises(ProtocolError, match=message):
        plant_file(measured, frf_values(measured, **given))


def test_the_plant_file_of_frfs_is_the_previewed_plant(measured):
    said = plant_file(measured, frf_values(measured, block=128, noise=0.002,
                                           records='1, 2, 3, 4, 5, 6'))
    path = Path(said['path'])
    assert said['sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert (said['name'], said['kind']) == ('Measured', 'frf')
    assert said['summary'] == ('513 lines to 1024 Hz, 2 drives, 3 outputs; outputs in g per volt')
    plant = measured.simulation_plant('Measured', 'Channels', force_per_volt=100.0,
                                      force_unit='lbf', block_frames=128, noise_rms=0.002)
    assert json.loads(path.read_text(encoding='utf-8')) == plant.as_file()


def test_the_frf_operation_has_no_row_until_the_plant_panel_asks_it():
    assert FRF_OP.id == 'project.simulation_plant_frf'
    assert FRF_OP.id in verbs.HIDDEN and verbs.modules_of(FRF_OP) == ('simulate',)
    # each operation asks for the settings of its own kind of source, and no others
    assert {p.name for p in FRF_OP.params} & {'maximum', 'rigid', 'band', 'modes'} == set()
    assert {p.name for p in OP.params} & {'records', 'block'} == set()


def test_over_the_socket_the_file_of_frfs_is_built_from_the_frf_operations_values(
        measured, tmp_path, validate):
    """`project.plant_file` reads its values as the operation for its source does: FRFs
    take 100 typed in pounds as 100 lbf a volt, and no setting of a plant from modes."""
    saved = str(tmp_path / 'plant.hforge')
    measured.save(saved)
    given = {'source': 'Measured', 'table': 'Channels', 'force_per_volt': 100.0, 'block': 64}
    opened, previewed, written, other = (got[-1] for got in asyncio.run(_exchange([
        ('project.open', {'path': saved}),
        ('op.run', {'op': 'project.simulation_plant_frf', 'params': given}),
        ('project.plant_file', {'params': given}),
        ('project.plant_file', {'params': {**given, 'maximum': 500.0}})])))
    assert 'result' in opened and 'result' in previewed and 'result' in written
    validate(written['result'], 'projectPlantFileResult')
    assert written['result']['kind'] == 'frf'
    plant = measured.simulation_plant('Measured', 'Channels', force_per_volt=100.0,
                                      force_unit='lbf', block_frames=64)
    held = json.loads(Path(written['result']['path']).read_text(encoding='utf-8'))
    assert held == plant.as_file()
    spectrum = previewed['result']['views'][0]
    assert np.allclose(spectrum['series'][0]['y'], np.abs(plant.matrix[1:, 0, 0]), rtol=1e-6)
    assert 'result' not in other and 'maximum' in other['error']['message']


def test_a_plant_file_for_a_specification_takes_its_rate_and_band_and_the_rows_to_send(project):
    """A specification on lines 1 Hz apart to 512 Hz, written from 20 to 400 Hz, is tested on
    1024 points at 1024 Hz: the plant is made for that rate, fitted to 1.1 times the top of
    the specification's band, with control at its channel and the table's rows to send."""
    lines = np.arange(0.0, 513.0)
    level = np.where((lines >= 20.0) & (lines <= 400.0), 0.01 * si_factor('g') ** 2, 0.0)
    project.add('Spec', hertzforge.Specification(
        abscissa=lines, ordinate=level[None, :].astype(complex), response_dof=['3X-'],
        reference_dof=['3X-'], ordinate_dim=['acceleration**2/frequency']))
    said = plant_file(project, values(project, specification='Spec'))
    held = json.loads(Path(said['path']).read_text(encoding='utf-8'))
    assert held['discretization'] == {'kind': 'fitted', 'band_hz': pytest.approx(440.0)}
    assert 'at 1024 Hz' in said['summary']
    assert [row['role'] for row in said['channels']] == [
        'monitor', 'control', 'monitor', 'drive', 'drive']
    # a plant from FRFs is put on the table as it stands, and sends no rows of its own
    project.add('Measured', _frfs(project['Modes'], np.arange(0.0, 1025.0, 2.0)))
    assert 'channels' not in plant_file(project, frf_values(project))


def _specified(project):
    lines = np.arange(0.0, 513.0)
    level = np.where((lines >= 20.0) & (lines <= 400.0), 0.01 * si_factor('g') ** 2, 0.0)
    project.add('Spec', hertzforge.Specification(
        abscissa=lines, ordinate=level[None, :].astype(complex), response_dof=['2X+'],
        reference_dof=['2X+'], ordinate_dim=['acceleration**2/frequency']))


def test_a_plant_file_softens_by_the_percent_given_and_not_by_itself(project):
    _specified(project)
    linear = plant_file(project, values(project, specification='Spec'))
    held = json.loads(Path(linear['path']).read_text(encoding='utf-8'))
    assert 'softening' not in held and 'soften' not in linear['summary']
    said = plant_file(project, values(project, specification='Spec', softening=12.0))
    held = json.loads(Path(said['path']).read_text(encoding='utf-8'))
    # the 0 Hz mode is rigid, and the one at 900 Hz is above half the run's 1024 Hz
    assert held['softening']['modes'] == [1, 2]
    assert held['softening']['fraction'] == pytest.approx(0.12)
    assert held['softening']['read_samples'] == 512
    assert '2 modes from 50 to 120 Hz soften with level, up to 12 % lower' in said['summary']
    above = plant_file(project, values(project, specification='Spec', softening=12.0,
                                       softening_above=60.0))
    held = json.loads(Path(above['path']).read_text(encoding='utf-8'))
    assert held['softening']['modes'] == [2]
    with pytest.raises(ProtocolError, match='give the specification') as refused:
        plant_file(project, values(project, softening=12.0))
    assert refused.value.code == 'refused'


def test_the_preview_says_the_plant_softens(project):
    _specified(project)
    _spectrum, _table_view, reading = run(project, specification='Spec', softening=12.0,
                                          sample_rate=2048.0, band=950.0)
    rows = {row['label']: (row['value'], row['status']) for row in reading['rows']}
    assert rows['Softening'][1] == 'warn'
    assert rows['Softening'][0].startswith('3 modes from 50 to 900 Hz soften')
    _spectrum, _table_view, reading = run(project, specification='Spec')
    assert 'Softening' not in {row['label'] for row in reading['rows']}
