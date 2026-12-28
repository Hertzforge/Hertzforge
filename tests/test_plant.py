"""A shape set at a channel table's rows as a plant for the simulator.

The plant is checked against the set's own synthesized FRF, the one the
rest of the package already trusts, as complex values in the table's
units; its response at a sample rate against the simulator's filter
written out here from its coefficients; and the two together against the
simulator's own numbers in `schema/golden/plant_frf.json`, which
the control service's tests hold the simulator to.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pytest

import hertzforge
from hertzforge.core.channel_table import ChannelTable
from hertzforge.core.plant import (
    FITTED_DELAY_SAMPLES,
    RIGID_DAMPING,
    ModalPlant,
    drive_volts,
    modal_plant,
    scale_to,
    soften,
)
from hertzforge.io.run_convert import rows_from_channel_table
from hertzforge.units import si_factor

GOLDEN = Path(__file__).resolve().parents[1] / 'schema' / 'golden' / 'plant_frf.json'
#: set to write the golden's plants and lines again (the control service's
#: test, run with the same variable, then writes the simulator's numbers)
WRITE = 'HERTZFORGE_WRITE_GOLDEN_PLANT'

LINES = np.array([0.5, 20.0, 47.0, 50.0, 300.0, 900.0, 1500.0])
LBF = si_factor('lbf', 'force')
#: force per volt at the two drives, in lbf
PER_VOLT = (100.0, 50.0)


def _shapes(**changes):
    """Five modes at four DOFs: a rigid one at 0 Hz with no damping, three
    elastic ones and one far above the others, with unequal modal masses."""
    given = {
        'frequency': [0.0, 50.0, 120.0, 900.0, 5000.0],
        'damping': [0.0, 0.01, 0.03, 0.02, 0.02],
        'coordinate': ['1X+', '2X+', '3X+', '4Y+'],
        'shape_matrix': [[0.50, 0.50, 0.50, 0.00],
                         [0.31, -0.62, 0.44, 0.27],
                         [-0.58, 0.12, 0.73, -0.35],
                         [0.21, 0.66, -0.17, 0.52],
                         [0.40, -0.30, 0.20, 0.10]],
        'modal_mass': [1.0, 1.0, 2.0, 0.5, 1.0],
        'mass_unit': 'kg'}
    given.update(changes)
    return hertzforge.ShapeSet(**given)


def _table(drives=(4, 5), **changes):
    """Two accelerations, the force at the first drive, and two drives: the
    first pushes along X- at node 1, where the force is read along X+. The force
    row is a response: a reference row is the drive read back, which the simulator
    answers itself."""
    columns = {
        'channel': [1, 2, 3, 4, 5],
        'node': [2, 3, 1, 1, 4],
        'direction': ['X+', 'X-', 'X+', 'X-', 'Y+'],
        'channel_type': ['acceleration', 'acceleration', 'force', '', ''],
        'unit': ['g', 'm/s^2', 'lbf', 'V', 'V'],
        'role': ['response', 'response', 'response', 'monitor', 'monitor']}
    columns.update(changes)
    table = ChannelTable(columns)
    table.add_controller_settings()
    for channel in drives:
        table.frame.loc[list(table['channel']).index(channel), 'drive'] = 'True'
    return table


def _plant(shapes=None, table=None, **settings):
    given = {'force_per_volt': PER_VOLT, 'force_unit': 'lbf', 'maximum_frequency': 2000.0}
    given.update(settings)
    return modal_plant(_shapes() if shapes is None else shapes,
                       _table() if table is None else table, **given)


def _kept():
    """The set as the plant holds it: the rigid mode at 1 Hz with the
    damping it is given, the 5000 Hz mode left out."""
    whole = _shapes()
    return hertzforge.ShapeSet(
        frequency=[1.0, 50.0, 120.0, 900.0],
        damping=[RIGID_DAMPING, 0.01, 0.03, 0.02],
        coordinate=whole.coordinate, shape_matrix=whole.shape_matrix[:4],
        modal_mass=whole.modal_mass[:4], mass_unit='kg')


def test_the_plant_is_the_sets_synthesized_frf_per_volt_in_the_tables_units():
    plant = _plant()
    got = plant.frf(LINES)
    assert got.shape == (len(LINES), 3, 2)
    kept = _kept()
    for i, (dof, unit) in enumerate([('2X+', 'g'), ('3X-', 'm/s^2')]):
        for j, reference in enumerate(['1X-', '4Y+']):
            want = kept.synthesize_frf(LINES, [dof], [reference], power=2)[0].ravel()
            want = want * PER_VOLT[j] * LBF / si_factor(unit, 'acceleration')
            # complex values: a sign of the phase or of a direction shows here
            assert np.allclose(got[:, i, j], want, rtol=1e-9, atol=0.0), (dof, reference)
            assert np.abs(want.imag).max() > 0.01 * np.abs(want).max()
    assert plant.lifted == 1 and plant.dropped == 1
    assert list(plant.frequency) == [1.0, 50.0, 120.0, 900.0]
    assert plant.q[0] == pytest.approx(1.0 / (2.0 * RIGID_DAMPING))
    # with that damping the mode moved up adds no peak at the frequency it was moved to
    near = np.linspace(0.1, 10.0, 400)
    alone = modal_plant(_shapes().kept([0]), _table(), force_per_volt=1.0)
    rise = np.abs(alone.frf(near)[:, 0, 0])
    assert np.all(np.diff(rise) > 0.0) and rise[-1] < np.abs(alone.frf([1e6])[0, 0, 0])
    assert list(plant.q[1:]) == pytest.approx([50.0, 1 / 0.06, 25.0])


def test_a_force_row_reads_the_force_of_the_drive_at_its_dof():
    plant = _plant()
    got = plant.frf(LINES)
    # the drive pushes along X-, the row reads along X+: 100 lbf a volt, negative,
    # at every line, and nothing of the other drive
    assert np.allclose(got[:, 2, 0], -100.0) and not got[:, 2, 1].any()
    assert not plant.output_shape[:, 2].any()
    newtons = _plant(table=_table(unit=['g', 'm/s^2', 'N', 'V', 'V']))
    assert np.allclose(newtons.frf(LINES)[:, 2, 0], -100.0 * LBF)
    with pytest.raises(ValueError, match=r'force row at 2X\+ has no drive at its DOF'):
        _plant(table=_table(node=[2, 3, 2, 1, 4]))


def test_the_rows_are_the_tables_as_the_control_service_is_sent_them():
    table = _table()
    plant = _plant(table=table)
    sent = rows_from_channel_table(table)
    assert [(r.dof, r.quantity, r.unit) for r in plant.outputs] == [
        (f'{row["node"]}{row["direction"]}', row['channel_type'], row['units'])
        for row in sent[:3]]
    assert [(r.dof, r.quantity, r.unit) for r in plant.drives] == [
        ('1X-', '', 'V'), ('4Y+', '', 'V')]
    # a row turned off is not played, so the plant leaves it out
    table.frame.loc[1, 'enabled'] = 'False'
    fewer = _plant(table=table)
    assert [r.dof for r in fewer.outputs] == ['2X+', '1X+']
    assert np.array_equal(fewer.frf(LINES), plant.frf(LINES)[:, [0, 2], :])


def test_one_force_per_volt_serves_every_drive():
    one = _plant(force_per_volt=100.0)
    each = _plant(force_per_volt=[100.0, 100.0])
    assert np.array_equal(one.drive_shape, each.drive_shape)
    assert np.allclose(_plant().drive_shape[:, 1] * 2.0, each.drive_shape[:, 1])


def _biquad(f_n, q, fs, f):
    """The simulator's acceleration filter at `f`, from its coefficients."""
    w0 = 2.0 * np.pi * f_n / fs
    alpha = np.sin(w0) / (2.0 * max(q, 0.5))
    b = np.array([(1 + np.cos(w0)) / 2, -(1 + np.cos(w0)), (1 + np.cos(w0)) / 2]) / (1 + alpha)
    a = np.array([1 + alpha, -2 * np.cos(w0), 1 - alpha]) / (1 + alpha)
    z = np.exp(-2j * np.pi * f / fs)
    return (b[0] + b[1] * z + b[2] * z * z) / (a[0] + a[1] * z + a[2] * z * z)


def test_at_a_sample_rate_the_plain_filter_is_the_simulators_and_is_delayed():
    fs = 4096.0
    plant = _plant(transport_delay_samples=3)
    lines = np.array([20.0, 50.0, 300.0, 900.0, 1500.0, 2000.0])
    got = plant.frf(lines, fs)
    want = sum(_biquad(f_n, q, fs, lines)[:, None, None] * out[None, :, None] * drive[None, None, :]
               for f_n, q, drive, out in zip(plant.frequency, plant.q, plant.drive_shape,
                                             plant.output_shape))
    want = (want + plant.residual) * np.exp(-2j * np.pi * lines * 3 / fs)[:, None, None]
    assert np.allclose(got, want, rtol=1e-9, atol=1e-12)
    # near half the sample rate the plain filter is not the structure
    assert not np.allclose(got[-2:, :2], plant.frf(lines)[-2:, :2], rtol=0.05)


def test_a_fitted_plant_is_the_structure_behind_the_fits_delay():
    fs = 4096.0
    plant = _plant(band_hz=1200.0, transport_delay_samples=3)
    assert plant.delay_samples() == 3 + FITTED_DELAY_SAMPLES
    turn = np.exp(-2j * np.pi * LINES * (3 + FITTED_DELAY_SAMPLES) / fs)
    assert np.allclose(plant.frf(LINES, fs), plant.frf(LINES) * turn[:, None, None])
    assert _plant(transport_delay_samples=3).delay_samples() == 3
    assert _plant().delay_samples() == 0 and _plant().as_file()['transport_delay_samples'] == 0


def test_a_mode_at_the_rigid_frequency_is_left_where_it_is():
    """Only a mode below the rigid frequency is moved up to it and given its damping."""
    shapes = _shapes(frequency=[0.0, 1.0, 120.0, 900.0, 5000.0])
    plant = _plant(shapes)
    assert plant.lifted == 1
    assert list(plant.frequency[:2]) == [1.0, 1.0]
    assert np.allclose(plant.q[:2], [0.5 / RIGID_DAMPING, 0.5 / 0.01])


def test_a_plant_with_no_noise_is_taken():
    assert _plant(noise_rms=0.0).as_file()['noise_rms'] == 0.0


def test_the_file_is_the_plant_file_format(tmp_path):
    plant = _plant(name='Bracket', noise_rms=0.002)
    said = plant.as_file()
    assert set(said) == {'kind', 'name', 'outputs', 'drives', 'modes', 'feedthrough',
                         'transport_delay_samples', 'noise_rms', 'residual'}
    assert (said['kind'], said['name'], said['feedthrough']) == ('modal', 'Bracket', 0.0)
    assert said['outputs'][2] == {'dof': '1X+', 'unit': 'lbf', 'quantity': 'force'}
    assert said['drives'][0] == {'dof': '1X-', 'unit': 'V'}
    assert all(set(mode) == {'f_hz', 'q', 'drive_shape', 'output_shape', 'response'}
               and mode['response'] == 'acceleration' for mode in said['modes'])
    # row-major, outputs by drives
    assert said['residual'] == [0.0, 0.0, 0.0, 0.0, -100.0, 0.0]
    path = tmp_path / 'plant.json'
    checksum = plant.write(path)
    assert checksum == hashlib.sha256(path.read_bytes()).hexdigest()
    assert json.loads(path.read_text(encoding='utf-8')) == said

    fitted = _plant(table=_table(node=[2, 3, 3, 1, 4], direction=['X+', 'X-', 'X+', 'X-', 'Y+'],
                                 channel_type=['acceleration', 'acceleration', 'acceleration',
                                               '', ''],
                                 unit=['g', 'm/s^2', 'g', 'V', 'V']),
                    band_hz=1200.0, noise_seed=7).as_file()
    assert fitted['discretization'] == {'kind': 'fitted', 'band_hz': 1200.0}
    assert fitted['noise_seed'] == 7 and 'residual' not in fitted


def test_the_summary_says_what_was_changed():
    said = _plant().summary()
    assert said == ('4 modes, 2 drives, 3 outputs; 1 mode moved up to 1 Hz; 1 mode above '
                    'the maximum frequency left out; driven at its Drive rows; '
                    'outputs in g, m/s^2, lbf per volt')


@pytest.mark.parametrize('shapes, message', [
    ({'shape_matrix': np.array(_shapes().shape_matrix) * (1 + 0.1j)}, 'is complex'),
    ({'mass_unit': None}, 'no mass unit'),
    ({'unscaled': True}, 'no drive point'),
    ({'damping': [0.0, 0.01, 0.0, 0.0, 0.02]},
     '2 modes of the set have no damping, the first at 120 Hz'),
    ({'coordinate': ['1X+', '2X+', '9X+', '4Y+']}, 'no coefficient at 3X'),
])
def test_a_set_the_plant_cannot_be_built_from_is_refused_by_its_cause(shapes, message):
    with pytest.raises(ValueError, match=message):
        _plant(shapes=_shapes(**shapes))


def test_a_value_that_is_not_finite_is_refused():
    matrix = np.array(_shapes().shape_matrix)
    matrix[2, 1] = np.nan
    with pytest.raises(ValueError, match='a value that is not finite'):
        _plant(shapes=_shapes(shape_matrix=matrix))
    # at a DOF the table does not name, the plant does not read it
    table = _table(drives=(5,), node=[3, 3, 4, 4, 4], direction=['X+', 'X-', 'Y+', 'Y-', 'Y+'],
                   channel_type=['acceleration'] * 3 + ['', ''], unit=['g'] * 3 + ['V', 'V'])
    table.frame.loc[1, 'enabled'] = 'False'
    table.frame.loc[3, 'enabled'] = 'False'
    plant = _plant(shapes=_shapes(shape_matrix=matrix), table=table, force_per_volt=100.0)
    assert [r.dof for r in plant.outputs] == ['3X+', '4Y+']
    assert np.isfinite(plant.frf(LINES)).all()


def _plain_table():
    table = _table()
    table.remove_controller_settings()
    return table


def _only_drives():
    table = _table()
    for row in range(3):
        table.frame.loc[row, 'enabled'] = 'False'
    return table


@pytest.mark.parametrize('table, message', [
    (lambda: _table(drives=()), 'no enabled Drive row'),
    (_plain_table, 'no enabled Drive row'),
    (_only_drives, 'nothing to read'),
    (lambda: _table(unit=['g', 'm/s^2', 'lbf', 'lbf', 'V']), 'channel 4 is a drive in lbf'),
    (lambda: _table(node=['', 3, 1, 1, 4]), 'channel 1 has no node or direction'),
    (lambda: _table(direction=['X+', '', 'X+', 'X-', 'Y+']), 'channel 2 has no node or direction'),
    (lambda: _table(channel_type=['length', 'acceleration', 'force', '', ''],
                    unit=['mm', 'm/s^2', 'lbf', 'V', 'V']),
     'channel 1 is a length; a structure from modes reads accelerations'),
    (lambda: _table(channel_type=['', 'acceleration', 'force', '', ''],
                    unit=['', 'm/s^2', 'lbf', 'V', 'V']), 'channel 1 has no type'),
    (lambda: _table(channel_type=['acceleration', 'acceleration', 'force', 'voltage', ''],
                    drives=(5,)), 'channel 4 is a voltage; a structure from modes reads'),
    (lambda: _table(node=[2, 3, 1, 1, 1], direction=['X+', 'X-', 'X+', 'X-', 'X+']),
     'channel 5 is a second drive at 1X'),
    (lambda: _table(node=[2, 2, 1, 1, 4], direction=['X+', 'X+', 'X+', 'X-', 'Y+']),
     r'channel 2 is a second acceleration at 2X\+'),
    (lambda: _table(unit=['lbf', 'm/s^2', 'lbf', 'V', 'V']), 'lbf'),
])
def test_a_table_the_plant_cannot_be_put_on_is_refused_by_its_row(table, message):
    with pytest.raises(ValueError, match=message):
        _plant(table=table())


@pytest.mark.parametrize('settings, message', [
    ({'force_per_volt': [1.0, 2.0, 3.0]}, 'one for each of the 2 drives'),
    ({'force_per_volt': 0.0}, 'a positive number for every drive'),
    ({'force_per_volt': [100.0, float('nan')]}, 'a positive number for every drive'),
    ({'maximum_frequency': 0.0}, 'drops every mode'),
    ({'sample_rate': 1600.0},
     '1 mode of the set, the lowest at 900 Hz, are at or above the Nyquist frequency, 800 Hz'),
    ({'sample_rate': 1800.0}, 'at or above the Nyquist frequency, 900 Hz'),
    ({'sample_rate': 4096.0, 'band_hz': 2048.0}, 'reaches the Nyquist frequency, 2048 Hz'),
    ({'sample_rate': 0.0}, 'sample rate'),
    ({'band_hz': 0.0}, 'fitted band'),
    ({'rigid_frequency': 0.0}, 'cannot run a mode at 0 Hz'),
    ({'transport_delay_samples': -1}, 'whole number of samples'),
    ({'transport_delay_samples': 1.5}, 'whole number of samples'),
    ({'noise_rms': -1.0}, 'standard deviation'),
])
def test_a_setting_out_of_range_is_refused(settings, message):
    with pytest.raises(ValueError, match=message):
        _plant(**settings)


def test_left_out_a_volt_of_drive_is_a_unit_of_the_tables_force():
    """Nothing states an amplifier's and a shaker's gain: a volt of drive is one unit
    of the force the table's force rows read, lbf here, and the summary says so."""
    plant = modal_plant(_shapes(), _table(), maximum_frequency=2000.0)
    assert np.allclose(plant.drive_shape, _plant(force_per_volt=1.0).drive_shape, rtol=1e-12)
    assert plant.summary().endswith('per volt of drive, each 1 lbf')
    newtons = modal_plant(_shapes(), _table(unit=['g', 'm/s^2', 'N', 'V', 'V']),
                          maximum_frequency=2000.0)
    assert np.allclose(newtons.drive_shape * LBF, plant.drive_shape, rtol=1e-12)


def test_a_sample_rate_above_every_kept_mode_is_taken():
    plant = _plant(sample_rate=4096.0, band_hz=1200.0)
    assert plant.band_hz == 1200.0 and len(plant.frequency) == 4


def test_the_project_builds_the_plant_from_its_own_objects():
    project = hertzforge.Project()
    project.add('Modes', _shapes())
    project.add('Channels', _table())
    plant = project.simulation_plant('Modes', 'Channels', force_per_volt=PER_VOLT,
                                     force_unit='lbf', maximum_frequency=2000.0)
    assert isinstance(plant, ModalPlant) and plant.name == 'Modes'
    assert np.array_equal(plant.frf(LINES), _plant().frf(LINES))
    picked = project.simulation_plant('Modes', 'Channels', force_per_volt=100.0, modes=[1, 3],
                                      name='Two modes')
    assert list(picked.frequency) == [50.0, 900.0] and picked.name == 'Two modes'
    assert list(project) == ['Modes', 'Channels'], 'the plant is not kept in the project'
    with pytest.raises(TypeError, match="'Channels' is not a shape set"):
        project.simulation_plant('Channels', 'Modes', force_per_volt=1.0)
    with pytest.raises(TypeError, match="'Modes' is not a channel table"):
        project.simulation_plant('Modes', 'Modes', force_per_volt=1.0)
    with pytest.raises(ValueError, match='no modes are picked'):
        project.simulation_plant('Modes', 'Channels', force_per_volt=1.0, modes=[])


# ---- the simulator's own numbers ---------------------------------------------------

#: the golden's cases: the plant's settings, the rate it is played at, and its lines
CASES = {
    # the plain filter, to half the sample rate
    'plain': ({'transport_delay_samples': 3}, 4096.0,
              [0.5, 1.0, 20.0, 47.0, 50.0, 119.0, 120.0, 300.0, 900.0, 1500.0, 2000.0]),
    # a fitted band, to its top
    'fitted': ({'band_hz': 1200.0, 'transport_delay_samples': 2}, 4096.0,
               [20.0, 47.0, 50.0, 119.0, 120.0, 300.0, 600.0, 900.0, 1100.0, 1200.0]),
}
#: how closely the fitted filter holds the structure's response over its band, as a share
#: of the output's largest value at the line: the fit's own error, which the plain case
#: has none of. It is 2e-4 at most in this band.
FITTED_TOLERANCE = 5e-4


def _golden():
    return json.loads(GOLDEN.read_text(encoding='utf-8'))


def test_the_goldens_plants_are_the_ones_built_here():
    if os.environ.get(WRITE):
        # the cases built here; the FRF plants' cases are `test_plant_frf`'s to write
        cases = _golden()['cases'] if GOLDEN.exists() else {}
        for name, (settings, rate, lines) in CASES.items():
            cases[name] = {'plant': _plant(name=name, **settings).as_file(),
                           'channels': rows_from_channel_table(_table()),
                           'sample_rate': rate, 'lines_hz': lines,
                           're': cases.get(name, {}).get('re', []),
                           'im': cases.get(name, {}).get('im', [])}
        GOLDEN.write_text(json.dumps({'cases': cases}, indent=1) + '\n', encoding='utf-8')
    golden = _golden()['cases']
    assert set(CASES) <= set(golden)
    for name, (settings, rate, lines) in CASES.items():
        built, held = _plant(name=name, **settings).as_file(), golden[name]['plant']
        assert (golden[name]['sample_rate'], golden[name]['lines_hz']) == (rate, lines)
        # the table the plant was made from, as the control service is sent it
        assert golden[name]['channels'] == rows_from_channel_table(_table())
        assert set(built) == set(held)
        for key in set(built) - {'modes', 'residual'}:
            assert built[key] == held[key], (name, key)
        assert built['residual'] == pytest.approx(held['residual'], rel=1e-12)
        for mine, theirs in zip(built['modes'], held['modes'], strict=True):
            for key in ('f_hz', 'q', 'drive_shape', 'output_shape'):
                assert mine[key] == pytest.approx(theirs[key], rel=1e-12), (name, key)


@pytest.mark.parametrize('name', sorted(CASES))
def test_the_plants_frf_is_the_simulators_own(name):
    """One formula, two languages: the response this side previews is the one
    the simulator computes for the same plant file, as complex values."""
    case = _golden()['cases'][name]
    settings, rate, lines = CASES[name]
    got = _plant(name=name, **settings).frf(np.array(lines), rate)
    want = (np.array(case['re']) + 1j * np.array(case['im'])).reshape(got.shape)
    assert np.abs(want.imag).max() > 0.01 * np.abs(want).max()
    # against each output's own largest value at the line: the outputs are in different
    # units, and the force row would hide an error in an acceleration a thousandth its size
    scale = np.abs(want).max(axis=2, keepdims=True)
    error = np.abs(got - want) / scale
    assert error.max() < (FITTED_TOLERANCE if 'band_hz' in settings else 1e-9), error.max()


# ---- every mode given is kept, and a volt is scaled to the specification -------------------

def test_a_fitted_plant_keeps_a_mode_at_or_above_half_the_sample_rate():
    """The modes at 900 and 5000 Hz are above half of 1600 Hz. A plant with a fitted
    band keeps them, says so, writes them, and reads differently below 800 Hz from
    the plant they are left out of."""
    kept = _plant(maximum_frequency=None, sample_rate=1600.0, band_hz=600.0)
    assert (kept.above, kept.half_rate_hz) == (2, 800.0)
    assert '2 modes at or above 800 Hz, half the sample rate, kept' in kept.summary()
    assert [mode['f_hz'] for mode in kept.as_file()['modes']][-2:] == [900.0, 5000.0]
    without = _plant(maximum_frequency=800.0, sample_rate=1600.0, band_hz=600.0)
    assert without.above == 0 and 'half the sample rate' not in without.summary()
    lines = np.array([100.0, 500.0])
    whole, cut = kept.frf(lines, 1600.0), without.frf(lines, 1600.0)
    assert np.abs(whole - cut).max() > 1e-3 * np.abs(whole).max()
    with pytest.raises(ValueError, match='fit the modes over a band to keep what they add'):
        _plant(maximum_frequency=None, sample_rate=1600.0)


def _flat_specification(dof='2X+', level=0.01):
    """`level` g²/Hz at one channel on lines 2 Hz apart from 20 to 500 Hz."""
    lines = np.arange(20.0, 501.0, 2.0)
    g = si_factor('g', 'acceleration')
    return hertzforge.Specification(
        abscissa=lines, ordinate=np.full((1, len(lines)), level * g ** 2, dtype=complex),
        response_dof=[dof], reference_dof=[dof], ordinate_dim=['acceleration**2/frequency'])


def test_the_drive_a_specification_asks_for_is_the_one_through_the_plants_own_frf():
    """One control and two drives: the least drive that makes the specification puts
    S |h_k|² / |h|⁴ on drive k, with h the control's FRF row in the plant row's own
    unit, g, though the specification is held in SI."""
    plant = _plant(force_per_volt=None)
    spec = _flat_specification()
    lines = np.asarray(spec.abscissa)
    row = [row.dof for row in plant.outputs].index('2X+')
    h = np.abs(plant.frf(lines)[:, row, :])
    # the specification as it is read on lines: its two end lines hold half a bin
    level = np.full(len(lines), 0.01)
    level[[0, -1]] = 0.005
    truth = np.sqrt(np.sum(level[:, None] * h ** 2
                           / np.sum(h ** 2, axis=1, keepdims=True) ** 2, axis=0) * 2.0)
    assert drive_volts(plant, spec) == pytest.approx(truth, rel=1e-9)
    # a channel the plant does not read gives nothing to scale by
    assert drive_volts(plant, _flat_specification(dof='9Z+')) is None


def test_a_plant_scaled_to_its_specification_asks_one_volt_of_its_largest_drive():
    plant = _plant(force_per_volt=None)
    spec = _flat_specification()
    before = drive_volts(plant, spec)
    assert before.max() != pytest.approx(1.0, rel=0.05)
    shape, residual = plant.drive_shape.copy(), plant.residual.copy()
    gain = scale_to(plant, spec)
    assert gain == pytest.approx(before.max(), rel=1e-12)
    assert drive_volts(plant, spec).max() == pytest.approx(1.0, rel=1e-9)
    assert f'each {gain:.4g} lbf' in plant.summary() and '1 V rms' in plant.summary()
    # every path from a drive is scaled, a force row's reading of it included
    assert np.allclose(plant.drive_shape, gain * shape, rtol=1e-12)
    assert np.allclose(plant.residual, gain * residual, rtol=1e-12)


# ---- a table with no Drive row, and control where a specification asks for it -------------

def _gauged():
    """The table with no drive and its two voltage rows off: the force gauge at 1X+ is
    a reference, and nothing else says where the structure is driven."""
    table = _table(drives=(), role=['response', 'response', 'reference', 'monitor', 'monitor'])
    table.frame.loc[[3, 4], 'enabled'] = 'False'
    return table


def test_a_table_with_no_drive_row_is_driven_at_its_force_references():
    """A drive is added at the gauge's DOF, after the table's rows; a volt of it is a pound
    there, and the gauge becomes a row that reads that force."""
    plant = modal_plant(_shapes(), _gauged(), maximum_frequency=2000.0)
    assert [(r.dof, r.channel) for r in plant.drives] == [('1X+', 6)]
    assert [(r.dof, r.quantity) for r in plant.outputs] == [
        ('2X+', 'acceleration'), ('3X-', 'acceleration'), ('1X+', 'force')]
    got = plant.frf(LINES)
    for i, (dof, unit) in enumerate([('2X+', 'g'), ('3X-', 'm/s^2')]):
        want = _kept().synthesize_frf(LINES, [dof], ['1X+'], power=2)[0].ravel()
        assert np.allclose(got[:, i, 0], want * LBF / si_factor(unit, 'acceleration'),
                           rtol=1e-9, atol=0.0), dof
    assert np.allclose(got[:, 2, 0], 1.0)
    assert 'driven at its force references, since the table has no Drive row' in plant.summary()
    assert plant.summary().endswith('outputs in g, m/s^2, lbf per lbf of drive')
    # the rows the control service is sent: the gauge reads, the drive is the new row
    gauge, drive = plant.rows[2], plant.rows[-1]
    assert (gauge['role'], drive['role'], drive['index'], drive['units']) == (
        'monitor', 'drive', 6, 'V')
    assert drive['description'] == 'simulated drive: one unit is 1 lbf at 1X+'


def test_with_drive_rows_a_reference_row_is_not_an_output_of_the_plant():
    """The reference is the drive read back, which the simulator answers itself."""
    table = _table(role=['response', 'response', 'reference', 'monitor', 'monitor'])
    plant = _plant(table=table)
    assert [r.dof for r in plant.outputs] == ['2X+', '3X-']
    assert np.allclose(plant.frf(LINES), _plant().frf(LINES)[:, :2], rtol=1e-12)
    assert 'driven at its Drive rows' in plant.summary()


@pytest.mark.parametrize('table, message', [
    (lambda: _table(drives=()), 'no enabled Drive row and no reference row'),
    (lambda: _table(drives=(), role=['reference', 'response', 'response', 'monitor', 'monitor']),
     'channel 1 is a reference of acceleration; a shape set gives the response to a force'),
])
def test_a_table_with_no_drive_and_no_force_reference_is_refused(table, message):
    with pytest.raises(ValueError, match=message):
        modal_plant(_shapes(), table(), maximum_frequency=2000.0)


def test_a_specification_puts_control_at_its_channels_and_scales_the_drives_to_it():
    """Control goes on the acceleration rows at the specification's autospectra, and on no
    other row; with no force per volt given the drives are scaled so the largest one the
    specification asks for is 1 V rms. A force per volt given is kept as given."""
    project = hertzforge.Project()
    project.add('Modes', _shapes())
    project.add('Channels', _table())
    project.add('Spec', _flat_specification('3X-'))
    plant = project.simulation_plant('Modes', 'Channels', specification='Spec',
                                     maximum_frequency=2000.0)
    assert [row['role'] for row in plant.rows] == ['monitor', 'control', 'monitor',
                                                   'drive', 'drive']
    assert drive_volts(plant, project['Spec']).max() == pytest.approx(1.0, rel=1e-9)
    assert '1 V rms' in plant.summary()
    given = project.simulation_plant('Modes', 'Channels', specification='Spec',
                                     force_per_volt=PER_VOLT, force_unit='lbf',
                                     maximum_frequency=2000.0)
    assert np.allclose(given.drive_shape, _plant().drive_shape, rtol=1e-12)
    project.add('Elsewhere', _flat_specification('4Y+'))
    with pytest.raises(ValueError, match='no enabled acceleration row at 4Y, where the '
                                         'specification asks for control'):
        project.simulation_plant('Modes', 'Channels', specification='Elsewhere')


# ---- modes that soften -------------------------------------------------------------

def _softening(**settings):
    """The fixture's plant fitted to 1200 Hz for a run at 4096 Hz, softening by up to 16 %
    against the flat specification at 2X+."""
    project = hertzforge.Project()
    project.add('Modes', _shapes())
    project.add('Channels', _table())
    project.add('Spec', _flat_specification())
    given = {'specification': 'Spec', 'maximum_frequency': 2000.0, 'sample_rate': 4096.0,
             'band_hz': 1200.0, 'softening': 0.16, **settings}
    return project.simulation_plant('Modes', 'Channels', **given)


def test_a_plant_is_linear_unless_it_is_asked_to_soften():
    plant = _softening(softening=None)
    assert plant.softening is None and 'softening' not in plant.as_file()
    assert 'soften' not in plant.summary() and plant.softens() == ''


def test_the_elastic_modes_soften_and_the_rigid_one_does_not():
    plant = _softening()
    said = plant.as_file()['softening']
    # the rigid mode is the plant's first, moved up from 0 Hz to 1 Hz
    assert plant.frequency[0] == 1.0 and said['modes'] == [1, 2, 3]
    assert len(said['reference_rms']) == 3 and min(said['reference_rms']) > 0.0
    assert said['fraction'] == 0.16
    # a new frequency every half second of the run
    assert said['read_samples'] == 2048
    assert set(said) == {'modes', 'reference_rms', 'fraction', 'smoothing', 'read_samples'}
    assert '3 modes from 50 to 900 Hz soften with level, up to 16 % lower' in plant.summary()
    # the response before any mode has moved is the linear plant's
    assert np.array_equal(plant.frf(LINES), _softening(softening=None).frf(LINES))


def test_a_modes_reference_is_its_displacement_at_the_specifications_full_level():
    """Worked out here line by line: one control and two drives, so the least drive that
    makes the specification is x = conj(h) y / |h|², and a mode moves by g·x through
    1 / (s² + s ω / Q + ω²)."""
    plant = _softening()
    lines = np.arange(20.0, 501.0, 2.0)
    level = np.full(len(lines), 0.01)
    level[[0, -1]] = 0.005
    row = [r.dof for r in plant.outputs].index('2X+')
    h = plant.frf(lines, 4096.0)[:, row, :]
    for at, mode in enumerate(plant.softening.modes):
        s, w = 2j * np.pi * lines, 2.0 * np.pi * plant.frequency[mode]
        x = np.conj(h) / np.sum(np.abs(h) ** 2, axis=1, keepdims=True)
        moved = (x @ plant.drive_shape[mode]) / (s ** 2 + s * w / plant.q[mode] + w ** 2)
        truth = np.sqrt(np.sum(level * np.abs(moved) ** 2) * 2.0)
        assert plant.softening.reference_rms[at] == pytest.approx(truth, rel=1e-9)


def test_the_reference_follows_the_level_and_not_the_drives_gain():
    plant = _softening()
    reference = plant.softening.reference_rms
    soften(plant, _flat_specification(level=0.04), 0.16, sample_rate=4096.0)
    assert np.allclose(plant.softening.reference_rms, 2.0 * reference, rtol=1e-9)
    given = _softening(force_per_volt=PER_VOLT[0], force_unit='lbf')
    assert np.allclose(given.softening.reference_rms, reference, rtol=1e-9)


@pytest.mark.parametrize('settings, modes', [
    # rigid-body modes on soft supports are above the rigid frequency: the floor is over them
    ({'softening_above': 50.0}, [2, 3]),
    # a floor under the rigid frequency frees no rigid-body mode
    ({'softening_above': 0.5}, [1, 2, 3]),
    # at or below the rigid frequency a mode is rigid, moved up to it or not
    ({'rigid_frequency': 50.0}, [2, 3]),
    # a mode at or above half the sample rate has no resonance to lower
    ({'sample_rate': 1600.0, 'band_hz': 700.0}, [1, 2]),
])
def test_what_never_softens(settings, modes):
    assert _softening(**settings).as_file()['softening']['modes'] == modes


def test_a_mode_the_drives_do_not_reach_does_not_soften():
    shapes = _shapes()
    shapes.shape_matrix = np.array(shapes.shape_matrix)
    shapes.shape_matrix[2, [0, 3]] = 0.0
    plant = _plant(shapes=shapes, sample_rate=4096.0, band_hz=1200.0)
    soften(plant, _flat_specification(), 0.16, sample_rate=4096.0)
    assert list(plant.softening.modes) == [1, 3]


@pytest.mark.parametrize('settings, message', [
    ({'softening': 0.0}, 'above 0 and below 1'),
    ({'softening': 1.0}, 'above 0 and below 1'),
    ({'softening': float('nan')}, 'above 0 and below 1'),
    ({'band_hz': None}, 'fitted over a band; give the band'),
    ({'specification': None}, "a specification's full level; give the specification"),
    ({'softening_above': 900.0}, 'no mode of the structure can soften: none above 900 Hz'),
])
def test_a_softening_that_cannot_be_set_is_refused(settings, message):
    with pytest.raises(ValueError, match=message):
        _softening(**settings)
