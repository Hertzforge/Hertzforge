"""A Rattlesnake run whose specification has fewer channels than the
environment controls.

Rattlesnake cuts a specification down to the control channels only when
the specification file carries coordinates. One without them is stored
at its own size, so a run can hold a three-channel specification beside
six control channels, and nothing in the file says which channel each
row was meant for. Such a run imports whole, with the specification's
rows named rather than placed.
"""

from __future__ import annotations

import netCDF4
import numpy as np
import pytest

import hertzforge
from hertzforge.core.compliance import compare_all, matched_records
from hertzforge.core.data import parse_dof
from hertzforge.units import UNKNOWN

FS, FRAME = 128.0, 128
LINES = FRAME // 2 + 1
CONTROLS, DRIVES, SPEC = 6, 2, 3
G = 9.80665


def write_run(path, units=None):
    """A random run's file: six control channels, two drives, and a
    three-channel specification with cross terms and warning limits."""
    units = units or ['g'] * CONTROLS
    channels = CONTROLS + DRIVES
    freq = FS / FRAME * np.arange(LINES)
    rng = np.random.default_rng(3)
    with netCDF4.Dataset(path, 'w', format='NETCDF4') as ds:
        ds.sample_rate = FS
        ds.createDimension('response_channels', channels)
        ds.createDimension('time_samples', None)
        ds.createVariable('time_data', 'f8',
                          ('response_channels', 'time_samples'))[:, :512] = (
            rng.standard_normal((channels, 512)))
        table = ds.createGroup('channels')
        for name, values in (
                ('node_number', [str(100 + i) for i in range(channels)]),
                ('node_direction', ['Z+'] * channels),
                ('unit', list(units) + ['N'] * DRIVES),
                ('feedback_device', [''] * CONTROLS + ['Input'] * DRIVES)):
            table.createVariable(name, str, ('response_channels',))[:] = \
                np.array(values, dtype=object)
        env = ds.createGroup('Random')
        env.samples_per_frame = FRAME
        env.createDimension('fft_lines', LINES)
        env.createDimension('two', 2)
        env.createDimension('specification_channels', SPEC)
        env.createVariable('specification_frequency_lines', 'f8',
                           ('fft_lines',))[...] = freq
        spec = np.zeros((LINES, SPEC, SPEC), dtype=complex)
        spec[:] = np.diag([0.01, 0.02, 0.03])
        spec[:, 0, 1] = 0.004 + 0.003j
        spec[:, 1, 0] = np.conj(spec[:, 0, 1])
        dims = ('fft_lines', 'specification_channels', 'specification_channels')
        env.createVariable('specification_cpsd_matrix_real', 'f8', dims)[...] = spec.real
        env.createVariable('specification_cpsd_matrix_imag', 'f8', dims)[...] = spec.imag
        warning = np.full((2, LINES, SPEC), np.nan)
        warning[0] = np.array([0.01, 0.02, 0.03]) / 2
        warning[1] = np.array([0.01, 0.02, 0.03]) * 2
        env.createVariable('specification_warning_matrix', 'f8',
                           ('two', 'fft_lines', 'specification_channels'))[...] = warning
        env.createVariable('specification_abort_matrix', 'f8',
                           ('two', 'fft_lines', 'specification_channels'))[...] = np.nan
        env.createDimension('control_channels', CONTROLS)
        env.createVariable('control_channel_indices', 'i4',
                           ('control_channels',))[...] = range(CONTROLS)
        env.createDimension('drive_channels', DRIVES)
        frf = rng.standard_normal((LINES, CONTROLS, DRIVES))
        for name in ('frf_data_real', 'frf_data_imag'):
            env.createVariable(name, 'f8', ('fft_lines', 'control_channels',
                                            'drive_channels'))[...] = frf
    return path


@pytest.fixture
def run(tmp_path):
    return hertzforge.import_file(write_run(str(tmp_path / 'run.nc4')))


def autos(spec):
    return [i for i in range(spec.num_records)
            if spec.response_dof[i] == spec.reference_dof[i]]


def test_the_rest_of_the_run_still_imports(run):
    assert run['time_data'].num_records == CONTROLS + DRIVES
    assert run['Random_frf'].num_records == CONTROLS * DRIVES


def test_the_rows_are_named_and_placed_nowhere(run):
    spec = run['Random_specification']
    names = [spec.response_dof[i] for i in autos(spec)]
    assert names == ['Spec 1', 'Spec 2', 'Spec 3']
    assert all(parse_dof(name) == (None, '') for name in names)


def test_each_row_stays_its_own_channel(run):
    """A blank DOF would make every row one channel, and every cross
    term look like an autospectrum."""
    spec = run['Random_specification']
    assert spec.num_records == SPEC * SPEC, 'the cross terms come too'
    assert len(autos(spec)) == SPEC
    # records are paired by response, reference and quantity, so against
    # itself each record finds itself and no other
    assert [(a, b) for _label, a, b in matched_records(spec, spec)] == [
        (i, i) for i in range(spec.num_records)]


def test_the_comment_names_the_mismatch(run):
    spec = run['Random_specification']
    assert set(spec.comment) == {
        ('the specification has 3 channels but the environment controls 6; '
         'the file does not say which channel each row is for')}


def test_the_values_and_limits_are_the_files(run):
    spec = run['Random_specification']
    rows = autos(spec)
    assert {spec.ordinate_unit[i] for i in rows} == {'g'}
    levels = np.asarray(spec.ordinate)[rows, 5].real / G**2
    assert levels == pytest.approx([0.01, 0.02, 0.03])
    upper = np.asarray(spec.limits['warning_upper'])[rows, 5] / G**2
    assert upper == pytest.approx([0.02, 0.04, 0.06])
    cross = next(i for i in range(spec.num_records)
                 if spec.response_dof[i] == 'Spec 1'
                 and spec.reference_dof[i] == 'Spec 2')
    # stored conj(X)Y: the controller's X conj(Y) conjugated
    assert np.asarray(spec.ordinate)[cross, 5] / G**2 == pytest.approx(0.004 - 0.003j)


def test_mixed_control_units_leave_the_rows_undeclared(tmp_path):
    path = write_run(str(tmp_path / 'mixed.nc4'),
                     units=['g'] * (CONTROLS - 1) + ['in/s'])
    spec = hertzforge.import_file(path)['Random_specification']
    assert set(spec.ordinate_dim) == {UNKNOWN}
    assert np.asarray(spec.ordinate)[0, 5].real == pytest.approx(0.01)


def test_no_row_pairs_with_a_control_channel(run):
    spec = run['Random_specification']
    measured = hertzforge.Psd(
        abscissa=spec.abscissa,
        ordinate=np.ones((CONTROLS, len(spec.abscissa))),
        response_dof=[f'{100 + i}Z+' for i in range(CONTROLS)],
        ordinate_dim=['acceleration**2/frequency'] * CONTROLS,
        ordinate_unit=['g'] * CONTROLS)
    assert matched_records(spec, measured) == []
    assert compare_all(spec, measured) == []


def test_the_project_imports_the_run_whole(tmp_path):
    project = hertzforge.Project()
    names = project.import_file(write_run(str(tmp_path / 'run.nc4')))
    assert sorted(type(project[name]).__name__ for name in names) == [
        'ChannelTable', 'Frf', 'Specification', 'TimeHistory']


def test_a_random_report_says_why_it_has_nothing_to_compare(tmp_path):
    """Every page of the random report pairs a control channel with its
    specification; with rows tied to none it refuses, naming the cause
    rather than a channel the recording lacks."""
    path = write_run(str(tmp_path / 'run.nc4'))
    with pytest.raises(ValueError) as refused:
        hertzforge.random_vibration_run(path)
    message = str(refused.value)
    assert 'tied to no control channel' in message
    assert 'has 3 channels but the environment controls 6' in message
