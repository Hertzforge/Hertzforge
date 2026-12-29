"""A set of FRFs at a channel table's rows as a plant for the simulator.

The plant is checked against the FRFs it was made from, synthesized here
from a shape set so each one is known as a complex value, in the table's
units and directions; its response at a sample rate against the matrix
itself where the simulator plays the matrix exactly; and against the
simulator's own numbers in `schema/golden/plant_frf.json`, which the
control service's tests hold the simulator to.
"""

from __future__ import annotations

import hashlib
import json
import os

import numpy as np
import pytest
import test_plant
from test_plant import GOLDEN, LBF, PER_VOLT, WRITE, _golden, _shapes, _table

import hertzforge
from hertzforge.core.channel_table import ChannelTable
from hertzforge.core.data import Frf
from hertzforge.core.plant import (
    FRF_BLOCK_FRAMES,
    FRF_MAX_GRID,
    FRF_MAX_TAPS,
    FrfPlant,
    ModalPlant,
    frf_plant,
    modal_plant,
)
from hertzforge.io.run_convert import rows_from_channel_table
from hertzforge.units import si_factor

G = si_factor('g', 'acceleration')
#: lines 32 Hz apart to 2048 Hz: at 4096 Hz their period is 128 samples
LINES = np.arange(0.0, 2049.0, 32.0)
#: the responses and references the table of `test_plant._table` reads, along X+ and Y+
PAIRS = [('2X+', '1X+'), ('2X+', '4Y+'), ('3X+', '1X+'), ('3X+', '4Y+')]


def _elastic():
    """The three elastic modes below 2 kHz."""
    return _shapes().kept([1, 2, 3])


def _frfs(pairs=PAIRS, lines=LINES, units=('m/s^2', 'N'), power=2, scale=1.0, shapes=None):
    """FRFs of the elastic modes for `pairs` of (response, reference), written in
    `units` and declared in them, so the values held are the structure's in SI."""
    shapes = _elastic() if shapes is None else shapes
    response, reference = [p[0] for p in pairs], [p[1] for p in pairs]
    si = shapes.synthesize_frf(lines, response, reference, power=power) * scale
    written = si * si_factor(units[1]) / si_factor(units[0])
    frf = Frf(lines, written, response_dof=response, reference_dof=reference)
    frf.define_units(*units)
    return frf


def _joined(*frfs):
    """One FRF object holding the records of several on the same lines."""
    whole = Frf(frfs[0].abscissa, np.vstack([f.ordinate for f in frfs]),
                response_dof=[d for f in frfs for d in f.response_dof],
                reference_dof=[d for f in frfs for d in f.reference_dof],
                ordinate_dim=[d for f in frfs for d in f.ordinate_dim],
                ordinate_unit=[u for f in frfs for u in f.ordinate_unit],
                reference_unit=[u for f in frfs for u in f.reference_unit])
    return whole


def _plant(frf=None, table=None, **settings):
    given = {'force_per_volt': PER_VOLT, 'force_unit': 'lbf'}
    given.update(settings)
    return frf_plant(_frfs() if frf is None else frf,
                     _table() if table is None else table, **given)


def _one(direction='X+', quantity='acceleration', unit='g'):
    """One output at node 2 and one drive at node 1."""
    table = ChannelTable({
        'channel': [1, 2], 'node': [2, 1], 'direction': [direction, 'X+'],
        'channel_type': [quantity, ''], 'unit': [unit, 'V'],
        'role': ['response', 'monitor']})
    table.add_controller_settings()
    table.frame.loc[1, 'drive'] = 'True'
    return table


def test_the_plant_is_the_frfs_per_volt_in_the_tables_units_and_directions():
    plant = _plant()
    assert isinstance(plant, FrfPlant) and plant.reference == 'force'
    assert plant.matrix.shape == (len(LINES), 3, 2) and plant.df_hz == 32.0
    assert plant.first_line == 0 and plant.last_hz == 2048.0
    elastic = _elastic()
    # the table reads 3X- and drives along 1X-: the set's own FRF along those
    for i, (dof, unit) in enumerate([('2X+', 'g'), ('3X-', 'm/s^2')]):
        for j, reference in enumerate(['1X-', '4Y+']):
            want = elastic.synthesize_frf(LINES, [dof], [reference], power=2)[0]
            want = want * PER_VOLT[j] * LBF / si_factor(unit, 'acceleration')
            # complex values: a sign of the phase or of a direction shows here
            assert np.allclose(plant.matrix[:, i, j], want, rtol=1e-12, atol=0.0), (dof, reference)
            assert np.abs(want.imag).max() > 0.01 * np.abs(want).max()
    assert plant.summary() == ('65 lines to 2048 Hz, 2 drives, 3 outputs; '
                               'outputs in g, m/s^2, lbf per volt')


def test_the_units_the_frfs_were_written_in_do_not_change_the_plant():
    si = _plant().matrix
    assert np.allclose(_plant(_frfs(units=('g', 'lbf'))).matrix, si, rtol=1e-12, atol=0.0)
    assert np.allclose(_plant(_frfs(units=('in/s^2', 'N'))).matrix, si, rtol=1e-12, atol=0.0)


def test_a_record_along_the_other_direction_is_turned():
    turned = _frfs(pairs=[('2X-', '1X-'), ('2X+', '4Y-'), ('3X-', '1X+'), ('3X+', '4Y+')])
    assert np.allclose(_plant(turned).matrix, _plant().matrix, rtol=1e-12, atol=0.0)


def test_frfs_per_volt_of_drive_are_played_as_they_are():
    # the same structure measured against the drive voltage: 40 N a volt at both drives
    per_volt = _frfs(units=('m/s^2', 'V'), scale=40.0)
    table = _table(channel_type=['acceleration', 'acceleration', 'acceleration', '', ''],
                   unit=['g', 'm/s^2', 'g', 'V', 'V'], node=[2, 3, 3, 1, 4],
                   direction=['X+', 'X-', 'X+', 'X-', 'Y+'])
    plant = frf_plant(per_volt, table)
    assert plant.reference == 'voltage'
    want = frf_plant(_frfs(), table, force_per_volt=40.0)
    assert np.allclose(plant.matrix, want.matrix, rtol=1e-12, atol=0.0)
    with pytest.raises(ValueError, match='per volt of drive already'):
        frf_plant(per_volt, table, force_per_volt=40.0)
    with pytest.raises(ValueError, match='no force at 1X for the reference at 1X,'):
        frf_plant(per_volt, _table())


def test_a_force_row_reads_the_drives_force_or_the_frf_that_holds_it():
    plant = _plant()
    # the drive pushes along X-, the row reads along X+: 100 lbf a volt, negative, at
    # every line, and nothing of the other drive
    assert np.allclose(plant.matrix[:, 2, 0], -100.0) and not plant.matrix[:, 2, 1].any()
    # read along X- as the drive pushes, it is positive
    along = _plant(table=_table(direction=['X+', 'X-', 'X-', 'X-', 'Y+']))
    assert np.allclose(along.matrix[:, 2, 0], 100.0)
    # FRFs that hold the force at the gauge are read instead: here 0.9 of the drive's own
    # force and 0.1 of the other's, in newtons per newton
    held = _plant(_joined(_frfs(), _gauge()))
    assert np.allclose(held.matrix[:, 2, 0], -(0.9 + 0.2j) * 100.0)
    assert np.allclose(held.matrix[:, 2, 1], (0.1 - 0.05j) * 50.0)
    with pytest.raises(ValueError, match='no force at 2X for the reference at 1X,'):
        _plant(table=_table(node=[2, 3, 2, 1, 4]))


def test_a_row_reads_the_frf_of_its_own_quantity():
    velocity = _frfs(pairs=[('2X+', '1X+')], units=('in/s', 'lbf'), power=1)
    both = _joined(velocity, _frfs(pairs=[('2X+', '1X+')]))
    plant = frf_plant(both, _one(quantity='velocity', unit='in/s'), force_per_volt=2.0,
                      force_unit='lbf')
    want = _elastic().synthesize_frf(LINES, ['2X+'], ['1X+'], power=1)[0]
    assert np.allclose(plant.matrix[:, 0, 0], want * 2.0 * LBF / si_factor('in/s'),
                       rtol=1e-12, atol=0.0)
    assert plant.outputs[0].quantity == 'velocity' and plant.outputs[0].unit == 'in/s'
    # the acceleration at the same DOF is another record, and another row
    acceleration = frf_plant(both, _one(), force_per_volt=2.0, force_unit='lbf')
    want = _elastic().synthesize_frf(LINES, ['2X+'], ['1X+'], power=2)[0]
    assert np.allclose(acceleration.matrix[:, 0, 0], want * 2.0 * LBF / G, rtol=1e-12, atol=0.0)
    with pytest.raises(ValueError, match='no length at 2X for the reference at 1X.*'
                                         'at 2X they hold acceleration and velocity'):
        frf_plant(both, _one(quantity='displacement', unit='mil'), force_per_volt=2.0)


def test_only_the_picked_records_are_read():
    twice = _joined(_frfs(), _frfs(pairs=[('2X+', '1X+')], scale=3.0))
    with pytest.raises(ValueError, match=r'record 1 \(2X\+ / 1X\+\) and record 5 \(2X\+ / 1X\+\) '
                                         r'are both the acceleration at 2X for the reference '
                                         r'at 1X; pick one'):
        _plant(twice)
    picked = _plant(twice, records=[1, 2, 3, 4])
    assert np.allclose(picked.matrix[:, 0, 0], 3.0 * _plant().matrix[:, 0, 0])
    assert np.array_equal(picked.matrix[:, 1:], _plant().matrix[:, 1:])
    with pytest.raises(ValueError, match='no acceleration at 3X for the reference at 4Y'):
        _plant(records=[0, 1, 2])
    with pytest.raises(ValueError, match='no FRF is picked'):
        _plant(records=[])
    with pytest.raises(ValueError, match='4 records; there is no record 9'):
        _plant(records=[8])
    with pytest.raises(ValueError, match='4 records; there is no record 5'):
        _plant(records=[0, 1, 2, 4])


def test_frfs_that_start_above_zero_play_nothing_below_their_first_line():
    lines = np.arange(64.0, 1025.0, 32.0)
    plant = _plant(_frfs(lines=lines))
    assert plant.first_line == 2 and plant.matrix.shape[0] == 33 and plant.last_hz == 1024.0
    assert not plant.matrix[:2, :2].any()
    # the two sets are synthesized on arrays of different lengths, so their values agree to
    # rounding and not bit for bit
    assert np.allclose(plant.matrix[2:], _plant().matrix[2:33], rtol=1e-12, atol=0.0)
    # the gauge at the drive reads the drive at every line
    assert np.allclose(plant.matrix[:, 2, 0], -100.0)
    assert plant.summary() == ('33 lines to 1024 Hz, 2 drives, 3 outputs; no response '
                               'below 64 Hz; outputs in g, m/s^2, lbf per volt')
    assert not plant.frf([1500.0])[0].any(), 'nothing above the last line'


@pytest.mark.parametrize('lines, message', [
    (np.array([0.0, 32.0, 64.0, 128.0]), r'not evenly spaced: 64 Hz from 64 Hz to the next'),
    (LINES + 0.05 * (np.arange(len(LINES)) == 9), 'not evenly spaced: 32.05 Hz from 256 Hz'),
    (np.arange(16.0, 600.0, 32.0), 'first line, 16 Hz, is not a whole number of their 32 Hz'),
    (np.array([32.0]), 'have one line'),
    (np.array([64.0, 32.0, 0.0]), 'not evenly spaced'),
    # the step named is the one furthest from the average, short or long
    (np.array([0.0, 32.0, 64.0, 80.0, 112.0]), 'not evenly spaced: 16 Hz from 64 Hz to the next'),
    (np.array([32.0, 32.0, 32.0]), 'not evenly spaced: 0 Hz from 32 Hz'),
    (np.array([-32.0, 0.0, 32.0]), '0 Hz or more'),
])
def test_lines_the_file_cannot_hold_are_refused(lines, message):
    values = np.ones((len(PAIRS), len(lines)), dtype=complex)
    frf = Frf(lines, values, response_dof=[p[0] for p in PAIRS],
              reference_dof=[p[1] for p in PAIRS])
    frf.define_units('m/s^2', 'N')
    with pytest.raises(ValueError, match=message):
        _plant(frf)


def test_two_lines_are_a_plant():
    plant = _plant(_frfs(lines=np.array([32.0, 64.0])))
    assert (plant.df_hz, plant.first_line, len(plant.matrix)) == (32.0, 1, 3)
    assert np.array_equal(plant.matrix[1:], _plant().matrix[1:3])


def test_lines_rounded_by_a_file_are_still_even():
    rounded = LINES * (1.0 + 3e-8 * np.sin(np.arange(len(LINES))))
    plant = _plant(_frfs(lines=rounded))
    assert plant.df_hz == pytest.approx(32.0, rel=1e-7) and plant.first_line == 0


def _undeclared():
    frf = _frfs()
    return Frf(LINES, frf.ordinate, response_dof=list(frf.response_dof),
               reference_dof=list(frf.reference_dof))


def _changed(index, value):
    frf = _frfs()
    frf.ordinate[index] = value
    return frf


@pytest.mark.parametrize('frf, settings, message', [
    (_undeclared, {}, r'record 1 \(2X\+ / 1X\+\) has no declared units'),
    (lambda: _frfs(pairs=[('2X+', '4Y+'), ('3X+', '4Y+')]), {},
     "no reference at 1X, the DOF of channel 4's drive; their references are at 4Y$"),
    (lambda: _joined(_frfs(), _frfs(pairs=[('2X+', '1X+')], units=('m/s^2', 'V'))), {},
     'at 1X are per unit of force and of voltage'),
    # the same FRF along the other direction of its reference is the same FRF again
    (lambda: _joined(_frfs(), _frfs(pairs=[('2X+', '1X-')])), {},
     r'record 1 \(2X\+ / 1X\+\) and record 5 \(2X\+ / 1X-\) are both'),
    (lambda: _frfs(units=('m/s^2', 'm/s^2')), {},
     'at 1X are per unit of acceleration'),
    (lambda: _joined(_frfs(pairs=PAIRS[::2]),
                     _frfs(pairs=PAIRS[1::2], units=('m/s^2', 'V'))), {'force_per_volt': None},
     'a force at 1X, a voltage at 4Y.*not both'),
    (_frfs, {'force_per_volt': None}, 'per unit force, so the structure needs the force'),
    (_frfs, {'force_per_volt': (1.0, 2.0, 3.0)}, 'one for each of the 2 drives'),
    (lambda: _changed((2, 7), np.nan), {}, r'record 3 \(3X\+ / 1X\+\) is not finite at 224 Hz'),
    (lambda: _changed((1, 0), np.inf), {}, r'record 2 \(2X\+ / 4Y\+\) is not finite at 0 Hz'),
    (lambda: _changed(slice(None), 0.0), {'force_per_volt': 1.0}, None),
    (_frfs, {'block_frames': 100}, 'a power of two samples; 100 is not'),
    (_frfs, {'block_frames': 0}, 'a power of two samples'),
    (_frfs, {'transport_delay_samples': -1}, 'whole number of samples'),
    (_frfs, {'noise_rms': -1.0}, 'standard deviation'),
    (_frfs, {'sample_rate': 0.0}, 'sample rate is above 0 Hz'),
])
def test_frfs_the_plant_cannot_be_built_from_are_refused_by_their_cause(frf, settings, message):
    if message is None:
        # the gauge row alone would still play: a table with no gauge has nothing
        table = _table(channel_type=['acceleration', 'acceleration', 'acceleration', '', ''],
                       unit=['g', 'm/s^2', 'g', 'V', 'V'], node=[2, 3, 3, 1, 4],
                       direction=['X+', 'X-', 'X+', 'X-', 'Y+'])
        with pytest.raises(ValueError, match='every FRF the table reads is zero'):
            _plant(frf(), table, **settings)
        return
    with pytest.raises(ValueError, match=message):
        _plant(frf(), **settings)


@pytest.mark.parametrize('quantity, unit', [('voltage', 'V'), ('force', 'lbf')])
def test_a_reference_row_is_an_output_of_neither_plant(quantity, unit):
    """A drive read back is answered by the simulator itself. The FRF plant asked the FRFs for
    a voltage at 1X, and refused a table the modal plant takes."""
    table = _table(role=['response', 'response', 'reference', 'monitor', 'monitor'],
                   channel_type=['acceleration', 'acceleration', quantity, '', ''],
                   unit=['g', 'm/s^2', unit, 'V', 'V'])
    modal = modal_plant(_shapes(), table, force_per_volt=PER_VOLT, force_unit='lbf',
                        maximum_frequency=2000.0)
    played = _plant(table=table)
    assert [row.dof for row in played.outputs] == ['2X+', '3X-']
    assert played.outputs == modal.outputs
    assert np.array_equal(played.matrix, _plant().matrix[:, :2])


def test_the_tables_own_refusals_are_the_modal_plants():
    with pytest.raises(ValueError, match='no enabled Drive row'):
        _plant(table=_table(drives=()))
    with pytest.raises(ValueError, match='channel 1 has no type, so the structure cannot tell '
                                         'what it reads; set its type$'):
        _plant(table=_table(channel_type=['', 'acceleration', 'force', '', ''],
                            unit=['', 'm/s^2', 'lbf', 'V', 'V']))


def test_between_its_lines_the_matrix_is_read_line_to_line():
    plant = _plant()
    got = plant.frf([48.0, 100.0, 2048.0, 2049.0, 5000.0])
    assert np.allclose(got[0], 0.5 * (plant.matrix[1] + plant.matrix[2]))
    assert np.allclose(got[1], plant.matrix[3] + 0.125 * (plant.matrix[4] - plant.matrix[3]))
    assert np.array_equal(got[2], plant.matrix[-1])
    assert not got[3:].any()


def test_at_a_sample_rate_the_simulator_plays_the_matrix_at_its_lines_behind_the_delay():
    plant = _plant(transport_delay_samples=3)
    # 128 samples a period: all of it is played, in blocks no longer than it
    assert plant.played_samples(4096.0) == (128, 128)
    assert plant.delay_samples() == 3 + FRF_BLOCK_FRAMES and plant.delay_samples(4096.0) == 131
    inside = slice(1, -1)
    got = plant.frf(LINES[inside], 4096.0)
    delay = np.exp(-2j * np.pi * LINES[inside] * 131 / 4096.0)
    assert np.allclose(got, plant.matrix[inside] * delay[:, None, None], rtol=1e-9, atol=1e-12)
    # the lines at 0 Hz and at half the rate are played real
    ends = plant.frf(LINES[[0, -1]], 4096.0)
    assert np.allclose(ends[0], plant.matrix[0].real, atol=1e-9)
    assert np.allclose(ends[1], -plant.matrix[-1].real, atol=1e-9), 'half a cycle a sample, 131 odd'
    # a shorter block is a shorter delay
    short = _plant(block_frames=16).frf(LINES[inside], 4096.0)
    assert np.allclose(short, plant.matrix[inside]
                       * np.exp(-2j * np.pi * LINES[inside] * 16 / 4096.0)[:, None, None])
    # a block of one sample is a power of two
    assert _plant(block_frames=1).delay_samples(4096.0) == 1


def test_at_a_rate_its_lines_do_not_divide_the_plant_is_read_line_to_line():
    plant = _plant(transport_delay_samples=3)
    # the grid is the next power of two samples that holds a period of the lines, so
    # its lines are closer than the FRFs' and fall between them
    assert plant.played_samples(5000.0) == (256, 256)
    assert plant.played_samples(4128.0) == (256, 256), '129 samples a period'
    assert plant.played_samples(4096.0) == (128, 128), '128 samples a period'
    grid = np.arange(1, 128) * 5000.0 / 256
    got = plant.frf(grid, 5000.0)
    assert plant.delay_samples(5000.0) == 3 + 256
    delay = np.exp(-2j * np.pi * grid * 259 / 5000.0)
    at = grid / 32.0
    below = np.floor(at).astype(int)
    inside = below < len(LINES) - 1
    share = (at - below)[inside, None, None]
    read = (plant.matrix[below[inside]] * (1.0 - share)
            + plant.matrix[below[inside] + 1] * share)
    assert share.min() < 0.1 and share.max() > 0.9, 'near and far from the FRFs own lines'
    assert np.allclose(got[inside], read * delay[inside, None, None], rtol=1e-9, atol=1e-12)
    # and nothing above the FRFs' last line, which is below half this rate
    assert inside.sum() == 104
    assert np.abs(got[~inside]).max() < 1e-9 * np.abs(plant.matrix).max()
    # a rate of two samples a period or fewer is played on two points
    assert plant.played_samples(64.0) == (2, 2) and plant.played_samples(40.0) == (2, 2)
    # the most points the simulator makes are taken, and one more is refused
    most = FRF_MAX_GRID * 32.0
    assert plant.played_samples(most) == (FRF_MAX_GRID, FRF_MAX_TAPS)
    with pytest.raises(ValueError, match='need more than 16777216 points'):
        plant.played_samples(most + 32.0)


def _narrow():
    """One lightly damped mode at 20 Hz on lines 0.25 Hz apart: at 4096 Hz a period of
    its lines is 16384 samples, twice what the simulator plays."""
    shapes = hertzforge.ShapeSet(
        frequency=[20.0], damping=[0.002], coordinate=['1X+', '2X+'],
        shape_matrix=[[0.6, 0.9]], modal_mass=[1.0], mass_unit='kg')
    lines = np.arange(0.0, 40.01, 0.25)
    return _frfs(pairs=[('2X+', '1X+')], lines=lines, shapes=shapes)


def test_lines_finer_than_the_simulator_plays_are_played_wider_and_lower():
    plant = frf_plant(_narrow(), _one(), force_per_volt=10.0, sample_rate=4096.0)
    assert plant.played_samples(4096.0) == (16384, FRF_MAX_TAPS)
    held = np.abs(plant.frf([20.0])[0, 0, 0])
    played = np.abs(plant.frf([19.0, 20.0, 21.0], 4096.0)[:, 0, 0])
    assert played[1] < 0.7 * held, 'the peak is played lower than the FRFs hold it'
    off = np.abs(plant.frf([19.0, 21.0])[:, 0, 0])
    assert np.all(played[[0, 2]] > off), 'and wider'
    # lines the simulator cannot play at all at the run's rate are refused here
    fine = _frfs(lines=np.arange(0.0, 0.001, 1e-4))
    with pytest.raises(ValueError, match='more than 16777216 points of impulse response'):
        _plant(fine, sample_rate=4096.0)
    assert _plant(fine).df_hz == pytest.approx(1e-4), 'with no rate given there is none to refuse'


def test_the_file_is_the_plant_file_format(tmp_path):
    plant = _plant(name='Measured', block_frames=64, transport_delay_samples=2,
                   noise_rms=0.003, noise_seed=11)
    said = plant.as_file()
    assert set(said) == {'kind', 'name', 'outputs', 'drives', 'frf',
                         'transport_delay_samples', 'noise_rms', 'noise_seed'}
    assert (said['kind'], said['name']) == ('frf', 'Measured')
    assert said['outputs'] == [{'dof': '2X+', 'unit': 'g', 'quantity': 'acceleration'},
                               {'dof': '3X-', 'unit': 'm/s^2', 'quantity': 'acceleration'},
                               {'dof': '1X+', 'unit': 'lbf', 'quantity': 'force'}]
    assert said['drives'] == [{'dof': '1X-', 'unit': 'V'}, {'dof': '4Y+', 'unit': 'V'}]
    assert set(said['frf']) == {'df_hz', 're', 'im', 'block_frames'}
    assert (said['frf']['df_hz'], said['frf']['block_frames']) == (32.0, 64)
    # lines by outputs by drives, row by row
    held = (np.array(said['frf']['re']) + 1j * np.array(said['frf']['im'])).reshape(65, 3, 2)
    assert np.array_equal(held, plant.matrix)
    assert (said['transport_delay_samples'], said['noise_rms'], said['noise_seed']) == (2, 0.003, 11)
    assert 'noise_seed' not in _plant().as_file()
    path = tmp_path / 'plant.json'
    checksum = plant.write(path)
    assert checksum == hashlib.sha256(path.read_bytes()).hexdigest()
    assert json.loads(path.read_text(encoding='utf-8')) == said


def test_the_project_builds_either_plant_and_refuses_the_other_ones_settings():
    project = hertzforge.Project()
    project.add('Modes', _shapes())
    project.add('Measured', _frfs())
    project.add('Channels', _table())
    plant = project.simulation_plant('Measured', 'Channels', force_per_volt=PER_VOLT,
                                     force_unit='lbf')
    assert isinstance(plant, FrfPlant) and plant.name == 'Measured'
    assert plant.block_frames == FRF_BLOCK_FRAMES
    assert np.array_equal(plant.matrix, _plant().matrix)
    picked = project.simulation_plant('Measured', 'Channels', force_per_volt=1.0,
                                      records=[0, 1, 2, 3], block_frames=32, name='Four')
    assert (picked.name, picked.block_frames) == ('Four', 32)
    modal = project.simulation_plant('Modes', 'Channels', force_per_volt=1.0,
                                     maximum_frequency=2000.0)
    assert isinstance(modal, ModalPlant)
    assert list(project) == ['Modes', 'Measured', 'Channels'], 'no plant is kept in the project'
    for setting in ({'modes': [1]}, {'maximum_frequency': 500.0}, {'rigid_frequency': 2.0},
                    {'band_hz': 900.0}):
        with pytest.raises(ValueError, match=f'a structure from FRFs takes no {next(iter(setting))}'):
            project.simulation_plant('Measured', 'Channels', force_per_volt=1.0, **setting)
    for setting in ({'records': [0]}, {'block_frames': 64}):
        with pytest.raises(ValueError, match=f'a structure from modes takes no {next(iter(setting))}'):
            project.simulation_plant('Modes', 'Channels', force_per_volt=1.0, **setting)
    with pytest.raises(TypeError, match="'Channels' is not a shape set or FRFs"):
        project.simulation_plant('Channels', 'Channels', force_per_volt=1.0)


# ---- the simulator's own numbers ---------------------------------------------------


def _gauge():
    """The force at the first drive's gauge as FRFs: a complex share of each drive's
    force, the same at every line, so it is complex at 0 Hz and at the last line."""
    gauge = Frf(LINES, np.array([np.full(len(LINES), 0.9 + 0.2j),
                                 np.full(len(LINES), 0.1 - 0.05j)]),
                response_dof=['1X+', '1X+'], reference_dof=['1X+', '4Y+'])
    gauge.define_units('N', 'N')
    return gauge


def _measured():
    """Three outputs and two drives, per unit force, all of the lines' period played.
    The last line is at half the sample rate, and the force row is complex there and at
    0 Hz, where the simulator plays the real part alone."""
    return _plant(_joined(_frfs(), _gauge()), name='measured',
                  transport_delay_samples=3), _table()


def _short():
    """Per volt of drive, from 64 Hz to 1024 Hz, a velocity and an acceleration."""
    lines = np.arange(64.0, 1025.0, 16.0)
    frf = _joined(_frfs(pairs=[('2X+', '4Y+')], lines=lines, units=('in/s', 'V'), power=1,
                        scale=25.0),
                  _frfs(pairs=[('3X-', '4Y-')], lines=lines, units=('g', 'V'), scale=25.0))
    table = ChannelTable({
        'channel': [1, 2, 3], 'node': [2, 3, 4], 'direction': ['X+', 'X+', 'Y+'],
        'channel_type': ['velocity', 'acceleration', ''], 'unit': ['in/s', 'g', 'V'],
        'role': ['response', 'response', 'monitor']})
    table.add_controller_settings()
    table.frame.loc[2, 'drive'] = 'True'
    return frf_plant(frf, table, name='short', block_frames=64), table


def _long():
    """Lines finer than the simulator plays: the impulse response is cut and tapered."""
    table = _one()
    return frf_plant(_narrow(), table, force_per_volt=10.0, name='long'), table


#: the golden's FRF cases: how each is built, the rate it is played at, and its lines,
#: on and off the FRFs' own and past both of their ends
CASES = {
    'measured': (_measured, 4096.0,
                 [0.0, 20.0, 32.0, 47.3, 64.0, 500.5, 896.0, 1500.25, 2040.0, 2048.0]),
    'short': (_short, 4096.0,
              [8.0, 48.0, 56.0, 64.0, 72.0, 500.0, 1000.0, 1024.0, 1030.0, 1040.0, 1500.0]),
    'long': (_long, 4096.0, [5.0, 19.9, 20.0, 20.1, 30.0, 39.9, 40.0, 40.2, 100.0]),
    # a rate the lines' period is not a power of two samples at: read between the lines
    'between': (_short, 5000.0,
                [0.0, 58.59375, 68.359375, 100.0, 500.5, 1015.625, 1020.0, 1025.390625,
                 1500.0, 2500.0]),
}


def test_the_goldens_frf_plants_are_the_ones_built_here():
    if os.environ.get(WRITE):
        golden = _golden()
        for name, (build, rate, lines) in CASES.items():
            plant, table = build()
            held = golden['cases'].get(name, {})
            golden['cases'][name] = {
                'plant': plant.as_file(), 'channels': rows_from_channel_table(table),
                'sample_rate': rate, 'lines_hz': lines,
                're': held.get('re', []), 'im': held.get('im', [])}
        GOLDEN.write_text(json.dumps(golden, indent=1) + '\n', encoding='utf-8')
    golden = _golden()['cases']
    assert set(golden) == set(CASES) | set(test_plant.CASES), 'a case no test builds'
    for name, (build, rate, lines) in CASES.items():
        plant, table = build()
        built, held = plant.as_file(), golden[name]['plant']
        assert (golden[name]['sample_rate'], golden[name]['lines_hz']) == (rate, lines)
        assert golden[name]['channels'] == rows_from_channel_table(table)
        assert set(built) == set(held)
        for key in set(built) - {'frf'}:
            assert built[key] == held[key], (name, key)
        assert (built['frf']['df_hz'], built['frf']['block_frames']) == (
            held['frf']['df_hz'], held['frf']['block_frames'])
        scale = np.abs(plant.matrix).max()
        for part in ('re', 'im'):
            assert built['frf'][part] == pytest.approx(held['frf'][part], rel=1e-12,
                                                       abs=1e-15 * scale), (name, part)


@pytest.mark.parametrize('name', sorted(CASES))
def test_the_frf_plants_response_is_the_simulators_own(name):
    """One rule, two languages: the response this side previews is the one the
    simulator reports for the same plant file on the same table, as complex values."""
    case = _golden()['cases'][name]
    build, rate, lines = CASES[name]
    plant, _ = build()
    got = plant.frf(np.array(lines), rate)
    want = (np.array(case['re']) + 1j * np.array(case['im'])).reshape(got.shape)
    assert np.abs(want.imag).max() > 0.01 * np.abs(want).max()
    # against each output's own largest value: the outputs are in different units, and
    # the largest would hide an error in one a thousandth its size
    scale = np.abs(want).max(axis=(0, 2), keepdims=True)
    error = np.abs(got - want) / scale
    assert error.max() < 1e-9, error.max()
