"""A long run is imported through a window chosen on a preview.

Brandon (2026-09-18): a 22.5 GB stream fits a 64 GB machine and not a
32 GB one, so the import of a stream that would take a large share
of the machine asks how much of it to read — one channel's envelope
over the whole run to choose from, the truncate reading's own span
over it, and the cost of the window in samples and gigabytes against
the machine's memory. The window is read as a slice of the file, on
the run's own clock, and a script says the same thing the dialog
asks: `import_file(path, start=, stop=, channels=)`.
"""

import tracemalloc

import netCDF4
import numpy as np
import pytest
from test_large_records import _stream
from test_rattlesnake_transformation import CONTROL, MATRIX, MEASURED, write_run

import hertzforge
from hertzforge.core import sparse_solve
from hertzforge.io import rattlesnake

MB = 2 ** 20

G = 9.80665


def _raw(path, variable='time_data'):
    with netCDF4.Dataset(path) as ds:
        return np.asarray(ds.variables[variable][()])


def test_a_window_is_the_slice_on_the_runs_own_clock(tmp_path):
    path = _stream(str(tmp_path / 'run.nc4'), samples=1 << 14)   # 4 s at 4096
    raw = _raw(path)
    history = hertzforge.import_file(path, start=1.0, stop=2.0)['time_data']
    assert history.ordinate.shape == (8, 4097), 'inclusive at both instants'
    assert history.abscissa[0] == 1.0 and history.abscissa[-1] == 2.0, \
        'the clock is the run\'s, as a truncation keeps it'
    assert np.allclose(history.ordinate.real, raw[:, 4096:8193] * G)
    assert history.ordinate_unit[0] == 'g'
    assert history.comment[0] == '1 to 2 s of run.nc4'


def test_either_end_of_the_window_may_be_open(tmp_path):
    path = _stream(str(tmp_path / 'run.nc4'), samples=1 << 14)
    late = hertzforge.import_file(path, start=3.0)['time_data']
    early = hertzforge.import_file(path, stop=0.5)['time_data']
    assert late.abscissa[0] == 3.0 and late.ordinate.shape[1] == 16384 - 12288
    assert early.abscissa[0] == 0.0 and early.ordinate.shape[1] == 2049


def test_a_window_that_misses_a_stream_leaves_it_out(tmp_path):
    """A system-ID stream a few seconds long, asked for its second
    minute, is not an empty history: it is not there, and everything
    else in the file still is."""
    path, _raw_run = write_run(str(tmp_path / 'run.nc4'))      # 2 s at 256
    out = hertzforge.import_file(path, start=5.0, stop=6.0)
    assert 'time_data' not in out
    assert 'Random_specification' in out and 'channel_table' in out


def test_a_backward_or_empty_window_is_refused_by_name(tmp_path):
    path = _stream(str(tmp_path / 'run.nc4'), samples=1 << 12)
    with pytest.raises(ValueError, match='runs forward'):
        hertzforge.import_file(path, start=2.0, stop=1.0)
    with pytest.raises(ValueError, match='finite'):
        hertzforge.import_file(path, start=float('nan'))


def test_channels_import_by_coordinate_or_row_in_the_order_asked(tmp_path):
    path = _stream(str(tmp_path / 'run.nc4'), samples=1 << 12)
    raw = _raw(path)
    history = hertzforge.import_file(path, channels=['103Z+', 0, '103Z+'])['time_data']
    assert history.response_dof == ['103Z+', '101Z+'], 'once each, as asked'
    assert np.allclose(history.ordinate.real, raw[[2, 0]] * G)
    assert history.comment == ['', ''], 'a subset is not a window'
    with pytest.raises(ValueError, match=r"'999X\+' is not in the table"):
        hertzforge.import_file(path, channels=['999X+'])


def test_a_windowed_subset_reads_only_what_it_keeps(tmp_path, monkeypatch):
    """The window is a slice of the file, not the stream read and cut:
    a quarter of two channels costs a quarter of two channels."""
    path = _stream(str(tmp_path / 'run.nc4'))                  # 8 × 1M, 64 MB
    monkeypatch.setattr(rattlesnake, 'READ_SAMPLES', 1 << 16)
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        history = hertzforge.import_file(
            path, start=0.0, stop=64.0, channels=['101Z+', '105Z+'])['time_data']
        _now, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert history.ordinate.shape == (2, 262145)
    assert peak < 3 * history.ordinate.nbytes, \
        f'peak {peak / MB:.0f} MB for a {history.ordinate.nbytes / MB:.0f} MB window'


def test_virtual_rows_follow_only_when_every_control_channel_does(tmp_path):
    path, raw = write_run(str(tmp_path / 'run.nc4'))
    whole = hertzforge.Project()
    whole.import_file(path, channels=[f'{101 + i}Z+' for i in range(MEASURED)])
    assert whole['Time History'].num_records == MEASURED, 'the controls'
    assert np.allclose(whole['Time History Transformed'].ordinate.real, MATRIX @ raw[CONTROL])
    part = hertzforge.Project()
    names = part.import_file(path, channels=['101Z+', '102Z+'])
    assert 'Time History Transformed' not in names, \
        'a row over a missing channel is left out, not made up'
    windowed = hertzforge.Project()
    windowed.import_file(path, start=0.5, stop=1.0)
    assert windowed['Time History Transformed'].comment[-1].startswith(
        '0.5 to 1 s of run.nc4; row 2 of the Random')


def test_the_summary_costs_nothing_to_read(tmp_path):
    path = _stream(str(tmp_path / 'run.nc4'), streams=2)        # 2 × 64 MB
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        summary = rattlesnake.stream_summary(path)
        _now, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 4 * MB, f'peak {peak / MB:.1f} MB reading a summary'
    assert summary['sample_rate'] == 4096.0
    assert summary['channels'] == [f'{101 + i}Z+' for i in range(8)]
    assert [s['key'] for s in summary['streams']] == ['time_data', 'time_data_2']
    assert summary['streams'][0]['bytes'] == 8 * (1 << 20) * 8
    assert summary['streams'][0]['seconds'] == ((1 << 20) - 1) / 4096.0
    assert summary['memory'] == sparse_solve.physical_memory() > 0


def test_a_package_has_no_streams_to_summarize(tmp_path):
    import netCDF4 as nc

    path = str(tmp_path / 'package.nc4')
    with nc.Dataset(path, 'w') as ds:
        ds.createGroup('Random').sysid_sample_rate = 256.0
    assert rattlesnake.stream_summary(path)['streams'] == []


def test_the_preview_is_the_channels_envelope_in_the_files_unit(tmp_path):
    path = _stream(str(tmp_path / 'run.nc4'), samples=1 << 16)
    raw = _raw(path)
    preview = rattlesnake.stream_preview(path, '103Z+', points=64)
    grid = raw[2].reshape(64, 1024)
    assert np.array_equal(preview['low'], grid.min(axis=1))
    assert np.array_equal(preview['high'], grid.max(axis=1))
    assert preview['dof'] == '103Z+' and preview['unit'] == 'g'
    assert preview['times'][0] == pytest.approx(1023 / 2 / 4096.0)
    assert preview['times'][-1] <= ((1 << 16) - 1) / 4096.0
    assert preview['samples'] == 1 << 16 and preview['sample_rate'] == 4096.0


def test_the_preview_is_read_a_slab_at_a_time(tmp_path, monkeypatch):
    """A 22 GB run's preview holds a slab, never the channel."""
    path = _stream(str(tmp_path / 'run.nc4'), channels=2)        # 2 × 1M
    monkeypatch.setattr(rattlesnake, 'READ_SAMPLES', 1 << 14)
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        preview = rattlesnake.stream_preview(path, 1, points=1000)
        _now, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    channel = (1 << 20) * 8
    assert len(preview['low']) == 1000 and np.all(preview['low'] <= preview['high'])
    assert peak < channel / 8, f'peak {peak / MB:.1f} MB against an {channel / MB:.0f} MB channel'


def test_a_lead_in_of_nan_is_a_gap_in_the_envelope(tmp_path):
    """The stress stream opens with a hundred seconds of NaN — what
    the controller writes before the first sample arrives — and the
    preview said so with a numpy warning per slab. A bucket of nothing
    is NaN, quietly."""
    import warnings

    path = _stream(str(tmp_path / 'run.nc4'), samples=1 << 12)
    with netCDF4.Dataset(path, 'a') as ds:
        ds.variables['time_data'][:, :1024] = np.nan
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        preview = rattlesnake.stream_preview(path, 0, points=8)
    assert np.isnan(preview['low'][:2]).all() and np.isnan(preview['high'][:2]).all()
    assert np.isfinite(preview['low'][2:]).all()


def test_a_stream_shorter_than_the_points_previews_whole(tmp_path):
    path = _stream(str(tmp_path / 'run.nc4'), samples=100)
    preview = rattlesnake.stream_preview(path, 0)
    assert len(preview['low']) == 100
    assert np.array_equal(preview['low'], preview['high'])
    assert preview['times'][-1] == 99 / 4096.0


def test_the_machine_answers_its_memory():
    assert 0 < rattlesnake.LARGE_STREAM_SHARE < 1


def test_memory_that_cannot_be_read_is_said_by_every_guard_on_it(monkeypatch, tmp_path):
    """One query of the machine's memory (`sparse_solve.physical_memory`),
    and it raises when the system does not answer, in place of a size of
    zero: the stream summary carries None, and the factorization's and
    the iterative solve's guards refuse, saying the memory could not be
    read and what went unchecked."""
    from types import SimpleNamespace

    from hertzforge.core import iterative_modes

    def unanswered(name):
        raise ValueError(f'unrecognized configuration name {name!r}')

    monkeypatch.setattr(sparse_solve.os, 'sysconf', unanswered)
    monkeypatch.setattr(sparse_solve.sys, 'platform', 'linux')
    with pytest.raises(OSError, match="^the machine's physical memory could not be read: "
                                      'unrecognized configuration name'):
        sparse_solve.physical_memory()
    assert rattlesnake.stream_summary(_stream(str(tmp_path / 'run.nc4'), samples=100)
                                      )['memory'] is None
    with pytest.raises(ValueError, match="could not be read: .*, so the factor's size cannot "
                                         'be checked against it$'):
        sparse_solve._refuse_beyond_memory(2**20, 'superlu', 100)
    held = SimpleNamespace(deflated=np.zeros((10, 0)))
    with pytest.raises(ValueError, match="could not be read: .*, so the solve's size cannot "
                                         'be checked against it$'):
        iterative_modes.IterativeSolver.check_memory(held, 4)


def test_the_last_window_rule():
    """One rule for the dialog's field and a script's `last=`: the
    window opens `last` seconds before the end, and a run no longer
    than that is taken whole (Brandon, 2026-09-19)."""
    assert rattlesnake.last_window(28.0, 10.0) == pytest.approx(18.0)
    assert rattlesnake.last_window(28.0, 28.0) is None
    assert rattlesnake.last_window(28.0, 100.0) is None
    with pytest.raises(ValueError, match='positive'):
        rattlesnake.last_window(28.0, 0.0)
