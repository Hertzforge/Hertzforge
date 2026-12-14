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
from hertzforge.service import projects, verbs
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
    assert rows['Filter'][0] == ('fitted to 950 Hz; above it the plant is not held to these '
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


@pytest.mark.parametrize('given, message', [
    ({'sample_rate': 1600.0}, 'at or above the Nyquist frequency, 800 Hz'),
    ({'force_per_volt': 0.0}, 'a positive number for every drive'),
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


def test_force_per_volt_must_be_given(project):
    with pytest.raises(ProtocolError, match='force_per_volt'):
        OP.resolve({'source': 'Modes', 'table': 'Channels'},
                   objects={name: projects.kind_of(obj) for name, obj in project.items()},
                   verbs={})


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
    assert held == plant.as_file()
    spectrum = previewed['result']['views'][0]
    lines = np.asarray(spectrum['series'][0]['x'])
    assert np.allclose(spectrum['series'][0]['y'], np.abs(plant.frf(lines))[:, 0, 0], rtol=1e-6)
    assert spectrum['y']['unit'] == 'g/V', 'a plant is read in its own units'
    assert 'result' not in unknown and 'path' in unknown['error']['message']
