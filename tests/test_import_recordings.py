"""Recordings from MATLAB, WAV, RPC III, TDMS and uneven text files.

Every fixture is synthetic and written by the test: a MATLAB file by scipy
or h5py, a WAV by scipy, an RPC III file from its published layout here,
and a TDMS file by npTDMS where it is installed. The samples are compared
exactly unless a test says why it cannot be.
"""

from __future__ import annotations

import struct
import warnings

import h5py
import numpy as np
import pytest
from scipy.io import savemat, wavfile

import hertzforge
from hertzforge.core.data import TimeHistory
from hertzforge.io import ImportNote, importers, mat_arrays, rpc3, tdms, wav
from hertzforge.io.channel_records import clock

G = 9.80665
RATE = 512.0
T = np.arange(256) / RATE
TWO = np.vstack([np.sin(2 * np.pi * 16 * T), 3.0 * np.cos(2 * np.pi * 40 * T)])


def read(path, **options):
    """The import with its notes: (objects, notes)."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        found = hertzforge.import_file(str(path), **options)
    return found, [str(w.message) for w in caught if issubclass(w.category, ImportNote)]


def gapped():
    """T with 20 samples lost after the 100th."""
    keep = np.r_[0:100, 120:256]
    return keep, T[keep]


# ---- MATLAB ----------------------------------------------------------------------

def v73(path, **values):
    """A version 7.3 file as MATLAB lays one out: arrays stored columns
    first, each with its class, a struct as a group."""
    with h5py.File(path, 'w', userblock_size=512) as f:
        for name, value in values.items():
            item = f.create_dataset(name.replace('.', '/'),
                                    data=np.atleast_2d(np.asarray(value)).T)
            kind = {'f8': 'double', 'f4': 'single', 'u2': 'char'}[item.dtype.str[1:]]
            item.attrs['MATLAB_class'] = np.bytes_(kind)
    return path


def v5(path, **values):
    held = {}
    for name, value in values.items():
        top, _, field = name.partition('.')
        if field:
            held.setdefault(top, {})[field] = value
        else:
            held[top] = value
    savemat(path, held)
    return path


@pytest.mark.parametrize('write', [v5, v73])
def test_a_mat_file_lists_its_arrays_with_matlabs_shapes(tmp_path, write):
    path = write(tmp_path / 'run.mat', accel=TWO.T, t=T[:, None], **{'run.fs': RATE})
    found = {a.name: a.shape for a in mat_arrays.arrays(path)}
    assert found == {'accel': (256, 2), 't': (256, 1), 'run.fs': (1, 1)}


@pytest.mark.parametrize('write', [v5, v73])
@pytest.mark.parametrize('timing', [{'time': 't'}, {'sample_rate': 'run.fs'},
                                    {'sample_rate': RATE}, {'time_step': 1 / RATE}])
def test_named_mat_variables_read_as_a_history(tmp_path, write, timing):
    path = write(tmp_path / 'run.mat', accel=TWO.T, t=T[:, None], **{'run.fs': RATE})
    found, _ = read(path, format='mat_arrays', data='accel', units=['g', 'N'],
                    names=['101Z+', 'Load'], **timing)
    history, table = found['time_data'], found['channel_table']
    assert history.sample_rate == pytest.approx(RATE, rel=1e-12)
    assert history.response_dof == ['101Z+', 'Load']
    assert history.ordinate_dim == ['acceleration', 'force']
    np.testing.assert_allclose(history.ordinate, TWO * [[G], [1.0]], rtol=1e-14)
    assert list(table['node']) == ['101', ''] and list(table['unit']) == ['g', 'N']


def test_channels_in_rows_are_found_by_the_time_and_refused_without_it(tmp_path):
    path = v5(tmp_path / 'run.mat', accel=TWO, t=T)
    found, _ = read(path, format='mat_arrays', data='accel', time='t')
    np.testing.assert_array_equal(found['time_data'].ordinate, TWO)
    with pytest.raises(ValueError, match='run.mat: accel is 2 x 256.*channels_in'):
        read(path, format='mat_arrays', data='accel', sample_rate=RATE)
    square = v5(tmp_path / 'square.mat', accel=np.arange(16.0).reshape(4, 4), t=T[:4])
    with pytest.raises(ValueError, match='channels_in'):
        read(square, format='mat_arrays', data='accel', time='t')


def test_a_mat_time_vector_with_a_gap_is_kept(tmp_path):
    keep, times = gapped()
    path = v5(tmp_path / 'run.mat', accel=TWO[0, keep], t=times)
    found, notes = read(path, format='mat_arrays', data='accel', time='t', units='g')
    np.testing.assert_array_equal(found['time_data'].abscissa, times)
    assert found['time_data'].ordinate.shape == (1, 236)
    assert any('kept as given' in n and 'after sample 100' in n for n in notes)


def test_single_precision_times_are_read_as_the_even_step_they_were(tmp_path):
    # 1/5120 s has no exact single: the steps differ by the spacing at 1 s,
    # 6e-8, a third of a percent of nothing any clock did
    rate = 5120.0
    t = np.float32(np.arange(8000) / rate)
    path = v5(tmp_path / 'run.mat', a=np.arange(8000.0), t=t)
    found, notes = read(path, format='mat_arrays', data='a', time='t')
    # a millionth of the rate: half a spacing over the record's length
    assert found['time_data'].sample_rate == pytest.approx(rate, rel=1e-6)
    assert any('rounded when it was stored' in n for n in notes)


@pytest.mark.parametrize('options, said', [
    ({}, r'data=; it holds accel \(256 x 2\), t \(1 x 256\)'),
    ({'data': 'acel', 'time': 't'}, "no real numeric array 'acel'"),
    ({'data': 'accel'}, 'time=, sample_rate='),
    ({'data': 'accel', 'time': 't', 'sample_rate': 500.0}, 'one of them is wrong'),
    ({'data': 'accel', 'sample_rate': 't'}, 'it is one number'),
    ({'data': 'accel', 'time': 't', 'units': 'Hz'}, 'which no channel'),
])
def test_a_mat_read_that_is_not_pinned_down_is_refused(tmp_path, options, said):
    path = v5(tmp_path / 'run.mat', accel=TWO.T, t=T)
    with pytest.raises(ValueError, match=said):
        read(path, format='mat_arrays', **options)


def test_a_time_that_turns_back_is_refused_by_sample(tmp_path):
    t = T.copy()
    t[7] = t[5]
    path = v5(tmp_path / 'run.mat', a=TWO[0], t=t)
    with pytest.raises(ValueError, match='run.mat: the time t is out of order: sample 8'):
        read(path, format='mat_arrays', data='a', time='t')


def test_a_broken_mat_is_refused_and_a_strangers_names_the_way_in(tmp_path):
    broken = tmp_path / 'broken.mat'
    broken.write_bytes(b'MATLAB 5.0 MAT-file'.ljust(200, b'\1'))
    with pytest.raises(ValueError, match='broken.mat is not a readable MATLAB file'):
        mat_arrays.arrays(broken)
    with pytest.raises(ValueError, match="format='mat_arrays'"):
        hertzforge.import_file(str(v5(tmp_path / 'run.mat', a=TWO[0])))
    with pytest.raises(ValueError, match="format='mat_arrays'"):
        hertzforge.import_file(str(v73(tmp_path / 'run73.mat', a=TWO[0])))


# ---- WAV ---------------------------------------------------------------------------

@pytest.mark.parametrize('dtype', ['i2', 'i4', 'u1', 'f4', 'f8'])
def test_a_wav_reads_scaled_to_engineering_units(tmp_path, dtype):
    shares = TWO / [[2.0], [4.0]]                # within full scale
    kind = np.dtype(dtype)
    if kind.kind == 'f':
        stored, step = shares.astype(kind), 1e-7
    else:
        full = 2.0 ** (8 * kind.itemsize - 1)
        stored = np.round(shares * full + (full if kind.kind == 'u' else 0)).astype(kind)
        step = 0.5 / full                        # half a count
    path = tmp_path / 'run.wav'
    wavfile.write(path, int(RATE), stored.T)
    found, _ = read(path, scale=[50.0, 200.0], units=['g', 'N'], names=['1X+', 'Load'])
    history = found['time_data']
    assert history.sample_rate == RATE and history.response_dof == ['1X+', 'Load']
    assert history.ordinate_unit == ['g', 'N']
    np.testing.assert_allclose(history.ordinate / [[50 * G], [200.0]], shares,
                               rtol=0, atol=1.001 * step)


def test_a_24_bit_wav_reads_at_its_own_full_scale(tmp_path):
    counts = [0, 1 << 22, -(1 << 23), (1 << 23) - 1]
    body = b''.join(struct.pack('<i', c)[:3] for c in counts)
    path = tmp_path / 'deep.wav'
    path.write_bytes(b'RIFF' + struct.pack('<I', 36 + len(body)) + b'WAVEfmt '
                     + struct.pack('<IHHIIHH', 16, 1, 1, 48000, 144000, 3, 24)
                     + b'data' + struct.pack('<I', len(body)) + body)
    found, _ = read(path)
    np.testing.assert_allclose(found['time_data'].ordinate[0],
                               np.array(counts) / 2.0 ** 23, rtol=1e-15)


def test_a_wav_with_no_scale_says_so_and_refuses_a_unit(tmp_path):
    path = tmp_path / 'run.wav'
    wavfile.write(path, 512, np.int16(TWO.T * 1000))
    found, notes = read(path)
    assert found['time_data'].ordinate_unit == [None, None]
    assert any('fractions of full scale' in n for n in notes)
    with pytest.raises(ValueError, match="run 1 is stated in 'g' with no scale"):
        read(path, units='g')
    with pytest.raises(ValueError, match='run 1 is given 0'):
        read(path, scale=0)


def test_a_wav_cut_short_is_refused_with_both_counts(tmp_path):
    path = tmp_path / 'run.wav'
    wavfile.write(path, 512, np.int16(TWO.T * 1000))
    path.write_bytes(path.read_bytes()[:-100])
    assert wav.sniff(path)
    with pytest.raises(ValueError, match='1024 bytes of samples and it holds 924'):
        read(path)


# ---- RPC III -------------------------------------------------------------------------

def rpc_file(path, values, *, order='<', frame=64, group=128, fill=True,
             scales=(0.01, 0.002), blocks=5, **changes):
    """An RPC III file from the published layout: `values` (channels,
    samples) in the unit, stored as 16-bit counts in groups of `group`
    samples a channel, the last group filled out with zeros."""
    channels, samples = values.shape
    head = {
        'FORMAT': f'BINARY_IEEE_{"LITTLE" if order == "<" else "BIG"}_END',
        'NUM_HEADER_BLOCKS': blocks, 'NUM_PARAMS': 0, 'FILE_TYPE': 'TIME_HISTORY',
        'DATA_TYPE': 'SHORT_INTEGER', 'DELTA_T': repr(1 / RATE), 'CHANNELS': channels,
        'PTS_PER_FRAME': frame, 'PTS_PER_GROUP': group, 'FRAMES': samples // frame,
        'HALF_FRAMES': 0, 'INT_FULL_SCALE': 32752}
    for k, (name, unit) in enumerate(zip(('101Z+', 'Load'), ('g', 'N'))):
        head |= {f'DESC.CHAN_{k + 1}': name, f'UNITS.CHAN_{k + 1}': unit,
                 f'SCALE.CHAN_{k + 1}': scales[k]}
    head |= changes
    head = {k: v for k, v in head.items() if v is not None}
    head['NUM_PARAMS'] = len(head)
    raw = b''.join(str(k).encode().ljust(32, b'\0') + str(v).encode().ljust(96, b'\0')
                   for k, v in head.items()).ljust(512 * blocks, b'\0')
    stored = np.round(values / np.array(scales)[:, None]).astype(f'{order}i2')
    for at in range(0, samples, group):
        for row in stored:
            part = row[at:at + group]
            if fill:
                part = np.concatenate([part, np.zeros(group - len(part), stored.dtype)])
            raw += part.astype(stored.dtype).tobytes()
    path.write_bytes(raw)
    return path


@pytest.mark.parametrize('order, changes', [
    ('<', {}),
    ('>', {}),
    ('<', {'FORMAT': 'BINARY'}),
    ('<', {'DATA_TYPE': None}),
    ('>', {'DATA_TYPE': None}),
], ids=['little', 'big', 'BINARY', 'no DATA_TYPE', 'big, no DATA_TYPE'])
def test_an_rpc_file_reads_channel_by_channel(tmp_path, order, changes):
    # 192 samples in groups of 128: the second group is half filled
    values = TWO[:, :192]
    path = rpc_file(tmp_path / 'run.rsp', values, order=order, **changes)
    found, notes = read(path)
    history = found['time_data']
    assert history.response_dof == ['101Z+', 'Load']
    assert history.ordinate_unit == ['g', 'N'] and history.sample_rate == RATE
    assert history.ordinate.shape == (2, 192), 'the zeros that fill a group are not data'
    # half a count of each channel's scale
    allowed = np.array([[0.005], [0.001]])
    assert (np.abs(history.ordinate / [[G], [1.0]] - values) <= allowed * 1.001).all()
    assert list(found['channel_table']['channel_type']) == ['acceleration', 'force']
    assert notes == []


def test_an_rpc_file_of_many_groups_keeps_each_channel_whole(tmp_path):
    path = rpc_file(tmp_path / 'run.rsp', TWO, group=64)      # four whole groups
    found, _ = read(path)
    assert (np.abs(found['time_data'].ordinate / [[G], [1.0]] - TWO)
            <= np.array([[0.005], [0.001]]) * 1.001).all()


@pytest.mark.parametrize('changes, said', [
    ({'FORMAT': 'ASCII'}, 'FORMAT is ASCII'),
    ({'FORMAT': 'BINARY_IEEE_LITTLE_ENDIAN'}, 'FORMAT is BINARY_IEEE_LITTLE_ENDIAN,'),
    ({'DATA_TYPE': 'FLOATING_POINT'}, 'DATA_TYPE is FLOATING_POINT.*SCALE'),
    ({'DATA_TYPE': 'LONG_INTEGER'}, 'DATA_TYPE is LONG_INTEGER'),
    ({'FILE_TYPE': 'HISTOGRAM'}, 'FILE_TYPE is HISTOGRAM'),
    ({'DELTA_T': None}, 'no DELTA_T'),
    ({'DELTA_T': 'fast'}, "DELTA_T is 'fast'"),
    ({'DELTA_T': '0'}, 'DELTA_T is 0'),
    ({'CHANNELS': '2.5'}, "CHANNELS is '2.5'"),
    ({'SCALE.CHAN_2': None}, 'no SCALE.CHAN_2'),
    ({'HALF_FRAMES': 1}, 'HALF_FRAMES'),
    ({'FRAMES': 9}, 'the file holds 1024 bytes'),
    ({'NUM_HEADER_BLOCKS': 40}, 'ends inside its header'),
])
def test_an_rpc_file_that_is_not_right_is_refused_by_name(tmp_path, changes, said):
    path = rpc_file(tmp_path / 'run.rsp', TWO, **changes)
    assert rpc3.sniff(path)
    with pytest.raises(ValueError, match=f'run.rsp.*{said}'):
        read(path)


def test_an_rpc_file_whose_last_group_is_short_is_refused(tmp_path):
    path = rpc_file(tmp_path / 'run.rsp', TWO[:, :192], fill=False)
    with pytest.raises(ValueError, match='run.rsp: the last group is not filled out.*768 bytes'):
        read(path)


def test_an_rpc_unit_this_cannot_read_leaves_the_channel_undeclared(tmp_path):
    path = rpc_file(tmp_path / 'run.rsp', TWO, **{'UNITS.CHAN_2': 'Gs'})
    found, notes = read(path)
    assert found['time_data'].ordinate_unit == ['g', None]
    assert any("Load: the unit 'Gs'" in n for n in notes)


# ---- TDMS ------------------------------------------------------------------------------

def tdms_file(path, channels):
    nptdms = pytest.importorskip('nptdms')
    with nptdms.TdmsWriter(str(path)) as writer:
        writer.write_segment([nptdms.ChannelObject(group, name, data, properties=props)
                              for group, name, data, props in channels])
    return path


def waveform(unit, rate=RATE, offset=0.0):
    return {'wf_increment': 1 / rate, 'wf_start_offset': offset, 'unit_string': unit}


def test_a_tdms_file_reads_with_its_units_and_names(tmp_path):
    path = tdms_file(tmp_path / 'run.tdms', [('Run', '101Z+', TWO[0], waveform('g')),
                                             ('Run', 'Load', TWO[1], waveform('N'))])
    found, notes = read(path)
    history = found['time_data']
    assert history.response_dof == ['101Z+', 'Load']
    assert history.ordinate_unit == ['g', 'N'] and history.sample_rate == RATE
    np.testing.assert_allclose(history.ordinate, TWO * [[G], [1.0]], rtol=1e-14)
    assert notes == []


def test_tdms_channels_at_two_rates_stay_two_histories(tmp_path):
    path = tdms_file(tmp_path / 'run.tdms', [
        ('Fast', '1X+', TWO[0], waveform('g')),
        ('Slow', '2X+', TWO[1, :64], waveform('g', rate=64.0, offset=0.5))])
    found, notes = read(path)
    fast, slow = found['time_data - 1'], found['time_data - 2']
    assert (fast.sample_rate, slow.sample_rate) == (RATE, 64.0)
    assert slow.abscissa[0] == 0.5 and slow.ordinate.shape == (1, 64)
    assert list(found['channel_table']['node']) == ['1', '2']
    assert any('nothing was resampled' in n for n in notes)


def test_a_tdms_time_channel_with_a_gap_is_kept(tmp_path):
    keep, times = gapped()
    path = tdms_file(tmp_path / 'run.tdms', [('Log', 'Time', times, {}),
                                             ('Log', 'A', TWO[0, keep], {})])
    with pytest.raises(ValueError, match='run.tdms: Log/Time has no wf_increment'):
        read(path)
    found, notes = read(path, time='Log/Time', units='g')
    np.testing.assert_array_equal(found['time_data'].abscissa, times)
    assert found['time_data'].num_records == 1
    assert any('kept as given' in n for n in notes)


def test_a_tdms_refusal_names_what_is_wrong(tmp_path):
    path = tdms_file(tmp_path / 'run.tdms', [('Run', 'A', TWO[0], waveform('g'))])
    with pytest.raises(ValueError, match="'B' is not a channel; the file holds Run/A"):
        read(path, channels=['B'])
    with pytest.raises(ValueError, match='one of them is wrong'):
        read(path, sample_rate=100.0)
    broken = tmp_path / 'broken.tdms'
    broken.write_bytes(b'TDSm' + b'\xff' * 40)
    with pytest.raises(ValueError, match='broken.tdms'):
        read(broken)


def test_a_tdms_cut_short_says_so_or_is_refused(tmp_path):
    path = tdms_file(tmp_path / 'run.tdms', [('Run', 'A', TWO[0], waveform('g'))])
    path.write_bytes(path.read_bytes()[:-800])
    found, notes = read(path)
    held = found['time_data'].ordinate[0] / G
    assert len(held) == 156, '100 of the 256 samples were cut off'
    np.testing.assert_allclose(held, TWO[0, :156], rtol=1e-14)
    assert any('ends partway' in n for n in notes)


def test_without_nptdms_a_tdms_says_what_to_install(tmp_path, monkeypatch):
    monkeypatch.setitem(__import__('sys').modules, 'nptdms', None)
    path = tmp_path / 'run.tdms'
    path.write_bytes(b'TDSm' + b'\0' * 40)
    assert tdms.sniff(path)
    with pytest.raises(ValueError, match=r"pip install 'hertzforge\[tdms\]'"):
        read(path)


# ---- delimited text with an uneven clock ---------------------------------------------------

def test_an_uneven_time_column_is_kept_when_asked(tmp_path):
    keep, times = gapped()
    path = tmp_path / 'run.csv'
    path.write_text('Time (s),101Z+ (g)\n' + ''.join(
        f'{float(t)!r},{float(v)!r}\n' for t, v in zip(times, TWO[0, keep])))
    with pytest.raises(ValueError, match='rows look to be missing'):
        read(path)
    found, notes = read(path, uneven='keep')
    np.testing.assert_array_equal(found.abscissa, times)
    np.testing.assert_allclose(found.ordinate[0], TWO[0, keep] * G, rtol=1e-14)
    assert any('kept as given' in n and 'after sample 100' in n for n in notes)


def test_gaps_that_rounding_could_explain_are_still_kept(tmp_path):
    # 1 ms steps printed to the millisecond with four rows lost, spread out:
    # an even step 2 percent longer lies within half a digit of every time
    lost = np.arange(204)
    lost = np.delete(lost, [25, 76, 127, 178])
    path = tmp_path / 'run.csv'
    path.write_text('Time (s),A (g)\n' + ''.join(f'{k / 1000:.3f},{k % 7}\n' for k in lost))
    evened, _ = read(path)
    assert np.ptp(np.diff(evened.abscissa)) < 1e-9, 'the fixture must be one rounding explains'
    found, _ = read(path, uneven='keep')
    np.testing.assert_allclose(found.abscissa, lost / 1000, rtol=0, atol=1e-12)


def test_a_stored_time_that_rounding_could_explain_keeps_its_gaps():
    # the same lost samples, for the readers whose times are not printed
    lost = np.delete(np.arange(204), [25, 76, 127, 178]) / 1000
    kept, notes = clock(lost, 'the time', reach=5.0e-4)
    np.testing.assert_array_equal(kept, lost)
    assert any('kept as given' in n for n in notes)


def test_keeping_gaps_leaves_an_even_rounded_clock_even(tmp_path):
    path = tmp_path / 'run.csv'
    path.write_text('Time (s),A (g)\n' + ''.join(f'{k / 5120:.6f},{k % 7}\n'
                                                 for k in range(2000)))
    found, _ = read(path, uneven='keep')
    # the times are rounded to a microsecond over 0.4 s
    assert found.sample_rate == pytest.approx(5120.0, rel=1e-5)


def test_keeping_gaps_still_refuses_a_wrong_order_and_a_wrong_rate(tmp_path):
    path = tmp_path / 'run.csv'
    path.write_text('Time (s),A (g)\n0,1\n0.1,2\n0.4,3\n0.3,4\n0.5,5\n')
    with pytest.raises(ValueError, match='out of order: sample 4'):
        read(path, uneven='keep')
    _, times = gapped()
    path.write_text('Time (s),A (g)\n' + ''.join(f'{float(t)!r},1.5\n' for t in times))
    with pytest.raises(ValueError, match='one of them is wrong'):
        read(path, uneven='keep', sample_rate=2 * RATE)


# ---- through a project ------------------------------------------------------------------------

def test_a_kept_gap_survives_the_project_and_its_file(tmp_path):
    keep, times = gapped()
    path = v5(tmp_path / 'run.mat', accel=TWO[0, keep], t=times)
    project = hertzforge.Project()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', ImportNote)
        names = project.import_file(path, format='mat_arrays', data='accel', time='t',
                                    units='g')
    history = next(project[n] for n in names if isinstance(project[n], TimeHistory))
    history.save(tmp_path / 'kept.hforge')
    np.testing.assert_array_equal(hertzforge.load(tmp_path / 'kept.hforge').abscissa, times)
    with pytest.raises(ValueError, match='evenly spaced'):
        history.compute_spectra()


def test_every_new_reader_is_registered():
    assert {'mat_arrays', 'wav', 'rpc3', 'tdms', 'asd_table', 'srs_table',
            'punch_results'} <= {i.name for i in importers()}


def test_a_wav_scaled_with_no_unit_does_not_say_it_holds_the_file_s_numbers(tmp_path):
    path = tmp_path / 'run.wav'
    wavfile.write(path, 1000, np.full(100, 16384, dtype=np.int16))
    found, notes = read(path, scale=100.0)
    assert found['time_data'].ordinate[0, 0] == pytest.approx(50.0)
    said = ' '.join(notes)
    assert 'no unit is stated' in said and 'times the scale given' in said
    assert "the file's numbers;" not in said and not said.endswith("the file's numbers")
