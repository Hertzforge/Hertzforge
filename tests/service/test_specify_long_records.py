"""Screen Data and Reduce Data on a record left in its file: read in blocks, stopped when they
are told to, and refused before they begin where they would take too much memory."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import memory, screening, srs, stored_rows
from hertzforge.core import shock_environment as se
from hertzforge.core.data import HARDWARE, TimeHistory
from hertzforge.core.progress import Cancelled
from hertzforge.core.shocks import Shock
from hertzforge.core.stored_rows import StoredRows
from hertzforge.service import op_progress
from hertzforge.service import ops_specify_screen as ops
from hertzforge.service.protocol import ProtocolError

from .test_environment_ops import run
from .test_specify_screen import APPLY, RATE, REDUCE, SCREEN, life, noise

GB = 2 ** 30
DERIVE = 'project.reduce_shocks'


def mapped(tmp_path, channels=3, faults=True, pulses=()):
    """A record whose samples are in a file, as 32-bit numbers."""
    x = noise(channels).astype(np.float32)
    if faults:
        x[1, [4000, 9000]] = 60.0
        x[2, 5000:5003] = np.nan
    if pulses:
        x *= 1e-3
    for at in pulses:                              # a burst that leaves no velocity behind it
        t = np.arange(x.shape[1]) / RATE - at
        x += (100.0 * np.exp(-(t / 0.05) ** 2) * np.sin(2.0 * np.pi * 40.0 * t)).astype(x.dtype)
    x.tofile(tmp_path / 'rows.dat')
    out = TimeHistory(np.arange(x.shape[1]) / RATE,
                      np.memmap(tmp_path / 'rows.dat', dtype=np.float32, mode='c', shape=x.shape),
                      response_dof=[f'{k + 1}Z+' for k in range(channels)],
                      ordinate_dim='acceleration', ordinate_unit='m/s**2')
    out.source = HARDWARE
    return out


def in_blocks(monkeypatch, block=3000):
    monkeypatch.setattr(stored_rows, 'BLOCK', block)
    monkeypatch.setattr(screening, 'BLOCK', block)
    monkeypatch.setattr(screening, 'TOGETHER', 4 * block)


def whole_refused(monkeypatch):
    def refuse(self):
        raise AssertionError('the record was read whole')

    monkeypatch.setattr(StoredRows, 'whole', refuse)


@pytest.mark.parametrize('spectrum', ['random', 'density', 'matrix', 'maximax'])
def test_the_flow_reads_no_record_whole(tmp_path, monkeypatch, spectrum):
    in_blocks(monkeypatch)
    whole_refused(monkeypatch)
    p = life({'R': mapped(tmp_path)})
    run(p, SCREEN, derivation='Record')
    held = p[p['Record'].steps[-1]['produced'][0]['name']]
    assert isinstance(held.stored, StoredRows)
    run(p, REDUCE, derivation='Record', spectrum=spectrum)
    assert all(np.isfinite(p[each['name']].ordinate).all()
               for each in p['Record'].steps[-1]['produced'])


def test_a_repair_keeps_the_other_channels_in_the_file(tmp_path, monkeypatch):
    whole_refused(monkeypatch)
    p = life({'R': mapped(tmp_path)})
    run(p, SCREEN, derivation='Record')
    name = p['Record'].steps[-1]['produced'][0]['name']
    held = ops.kept.screen_of(p[name])['findings']
    number = next(k for k, each in enumerate(held, 1) if each['kind'] == 'missing')
    run(p, APPLY, data=name, findings=str(number), action='interpolate', derivation='Record')
    rows = p[name].stored
    assert isinstance(rows, StoredRows)
    assert rows.in_memory == 8 * rows.shape[1]
    assert np.isfinite(rows.read(2)).all()


def test_what_a_line_did_is_measured_a_part_at_a_time(tmp_path, monkeypatch):
    in_blocks(monkeypatch)
    whole_refused(monkeypatch)
    p = life({'R': mapped(tmp_path)})
    run(p, SCREEN, derivation='Record')
    held = ops.kept.screen_of(p['R Screened'])['findings']
    number = next(k for k, each in enumerate(held, 1) if each['kind'] == 'spike')
    run(p, APPLY, data='R Screened', findings=str(number), action='interpolate', widen=8,
        derivation='Record')
    (entry,) = p['Record'].steps[-1]['quality']
    (said,) = entry['findings']
    assert said['kind'] == 'gaps_filled' and said['details']['facts']['compared_hz'][0] > 0.0
    assert isinstance(p['R Screened'].stored, StoredRows)


def test_the_shocks_of_a_long_record_are_read_alone(tmp_path, monkeypatch):
    whole_refused(monkeypatch)
    record = mapped(tmp_path, faults=False, pulses=(5.5, 20.5))
    record.shocks = (Shock(5.0, 6.0), Shock(20.0, 21.5))
    p = life({'R': record}, kind='shock')
    run(p, SCREEN, derivation='Record')
    run(p, REDUCE, derivation='Record')
    assert p['Record'].steps[-1]['produced']


@pytest.mark.parametrize(('op', 'reports'), [(SCREEN, 5), (REDUCE, 3)])
def test_a_long_record_is_stopped_within_a_check(tmp_path, monkeypatch, op, reports):
    in_blocks(monkeypatch, 500)
    monkeypatch.setattr('hertzforge.core.progress.Ticker.__init__.__defaults__', (0.0,))
    p = life({'R': mapped(tmp_path)})
    if op == REDUCE:
        run(p, SCREEN, derivation='Record')
    steps, told = len(p['Record'].steps), []

    def stop(done, total):
        told.append(done)
        if len(told) == reports:
            raise Cancelled

    names = set(p)
    with pytest.raises(Cancelled):
        op_progress.running_with(stop, lambda: run(p, op, derivation='Record'))
    assert len(told) == reports
    assert (set(p), len(p['Record'].steps)) == (names, steps)


# ---- too large ----------------------------------------------------------


@pytest.mark.parametrize('kind', ['random', 'shock'])
def test_a_record_too_large_is_refused_before_it_is_read(tmp_path, monkeypatch, kind):
    p = life({'R': mapped(tmp_path, faults=False)}, kind=kind)
    monkeypatch.setattr(memory, 'physical_memory', lambda: GB)
    with pytest.raises(ProtocolError, match='Screening R, 3 channels of 20,480 samples, would take '
                                            'about 1 GB of memory, over the 0.75 GB one step may '
                                            'take here. Take fewer channels, a shorter span or a '
                                            'lower sample rate'):
        run(p, SCREEN, derivation='Record')
    monkeypatch.undo()
    run(p, SCREEN, derivation='Record')
    monkeypatch.setattr(memory, 'physical_memory', lambda: GB)
    with pytest.raises(ProtocolError, match='Reducing R Screened, 3 channels of 20,480 samples, '
                                            'would take about 1 GB'):
        run(p, REDUCE, derivation='Record')


def test_a_repair_too_large_is_refused(tmp_path, monkeypatch):
    p = life({'R': mapped(tmp_path)})
    run(p, SCREEN, derivation='Record')
    held = ops.kept.screen_of(p['R Screened'])['findings']
    number = next(k for k, each in enumerate(held, 1) if each['kind'] == 'missing')
    monkeypatch.setattr(memory, 'physical_memory', lambda: GB)
    with pytest.raises(ProtocolError, match='Repairing 3Z\\+ of R Screened.*or leave some of its '
                                            'channels out'):
        run(p, APPLY, data='R Screened', findings=str(number), action='interpolate',
            derivation='Record')


def test_a_long_record_held_in_memory_says_so(monkeypatch):
    monkeypatch.setattr(ops, 'SHARED_FROM_BYTES', 1000)
    from .test_specify_screen import history
    p = life({'R': history(noise())})
    assert isinstance(p, Project)
    run(p, SCREEN, derivation='Record')
    assert 'R is held whole in memory' in p['Record'].steps[-1]['note']
    run(p, REDUCE, derivation='Record')
    assert 'R Screened is held whole in memory' in p['Record'].steps[-1]['note']


# ---- a shock's estimate -------------------------------------------------


def shaken(channels, samples):
    """A pulse in the middle of quiet, on every channel."""
    x = noise(1)[0]
    x = 1e-2 * np.resize(x / x.std(), (channels, samples))
    at = np.arange(400)
    x[:, samples // 2:samples // 2 + 400] += 50.0 * np.exp(-at / 60.0) * np.sin(at / 3.0)
    return TimeHistory(np.arange(samples) / RATE, x,
                       response_dof=[f'{k + 1}Z+' for k in range(channels)],
                       ordinate_dim=['acceleration'] * channels)


def measured(channels, samples, threads=srs.MOST_THREADS, **given):
    """What one event took, in bytes, and what is left of it: numpy tells the tracer of each
    array it makes. The oscillators of a spectrum are shared over `threads`."""
    import tracemalloc

    history = shaken(channels, samples)
    event = Shock(samples // 50 / RATE, (samples - samples // 50 - 2) / RATE)
    se.reduce_event(shaken(1, 5000), Shock(100 / RATE, 4000 / RATE), per_octave=6)
    usual, srs.MOST_THREADS = srs.MOST_THREADS, threads
    tracemalloc.start()
    try:
        made = se.reduce_event(history, event, per_octave=6, **given)
        left, most = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
        srs.MOST_THREADS = usual
    assert made.spectra['maximax'].num_records == channels
    return most, left


@pytest.fixture(scope='module')
def alone():
    """`measured` in a process of its own: the tracer counts what every thread of a process makes,
    and the one that runs the tests has threads that other tests left."""
    with ProcessPoolExecutor(1, get_context('spawn')) as pool:
        yield lambda *args, **given: pool.submit(measured, *args, **given).result()


def test_an_event_reduced_takes_no_more_for_more_channels(alone):
    """One thread, since how many blocks of a response eight of them hold at the peak is chance:
    64 to 73 bytes a sample for one channel over six runs, and 63.94 to 63.96 with one."""
    samples = 200_000
    one, few, many = (alone(channels, samples, threads=1, curves=False)[0] / samples
                      for channels in (1, 4, 12))
    # the mask given to it is a byte a sample of each channel, 3 and 11 more, of which 3.05 and
    # 11.17 were measured; one array kept for each channel would be 24 and 88 more
    assert few - one < 4.0 and many - one < 12.0


@pytest.mark.parametrize('curves', [False, True])
@pytest.mark.parametrize('channels', [1, 4, 12])
def test_the_estimate_of_an_event_is_no_less_than_it_takes_and_not_far_over(alone, channels,
                                                                            curves):
    samples = 200_000
    most = alone(channels, samples, curves=curves)[0]
    said = se.memory_to_reduce(samples, channels, [samples], curves) - GB
    assert most <= said < 2.5 * most, f'{most / samples:.0f} and {said / samples:.0f} a sample'


def test_an_event_reduced_without_its_curves_gives_the_same():
    whole, less = (se.reduce_event(shaken(3, 20_000), Shock(0.5, 3.0), per_octave=12, curves=kept)
                   for kept in (True, False))
    assert all(whole.velocity.values()) and not any(less.velocity.values())
    assert whole.findings == less.findings and whole.durations == less.durations
    for kind, spectrum in whole.spectra.items():
        np.testing.assert_array_equal(spectrum.ordinate, less.spectra[kind].ordinate)


@pytest.mark.parametrize('op', [REDUCE, DERIVE])
def test_a_shock_too_large_is_refused_before_it_is_read(monkeypatch, op):
    made = shaken(12, 20_000)
    made.shocks = [Shock(0.5, 2.0), Shock(3.0, 2.0)]
    p = life({'R': made}, kind='shock')
    monkeypatch.setattr(memory, 'physical_memory', lambda: GB)
    monkeypatch.setattr(se, 'reduce_event', lambda *a, **k: pytest.fail('it was read'))
    given = {'spectrum': 'shock'} if op == REDUCE else {'per_octave': '12'}
    said = 'or mark the shocks' if op == REDUCE else 'Mark shorter events'
    with pytest.raises(ProtocolError, match=f'would take about 1 GB of memory.*{said}'):
        run(p, op, derivation='Record', **given)
