"""A long record read in blocks: the same findings, masks and spectra as one
read whole, and a history whose samples stay in its file until they are read.

The block is made small here, so a short record takes many; the results are
compared with those of one block, which reads the record as numpy does.
"""

from __future__ import annotations

import copy
import math

import numpy as np
import pytest

from hertzforge.core import memory, screening, srs, stored_rows
from hertzforge.core.averaging import Averaging
from hertzforge.core.data import SIM, TimeHistory
from hertzforge.core.environment import content_hash
from hertzforge.core.fingerprint import take
from hertzforge.core.screening import (
    check_spikes,
    finite_mask,
    highest_psd,
    masked_cpsds,
    masked_psds,
    screen,
)
from hertzforge.core.shock_environment import propose_events, reduce_event
from hertzforge.core.shocks import Shock
from hertzforge.core.stored_rows import StoredRows, samples
from hertzforge.core.time_mask import TimeMask, flat_samples
from hertzforge.io import native

RATE = 1024.0
BLOCKS = (1000, 4097)


def record(faults=True, seconds=24, channels=4, seed=3):
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(channels, int(seconds * RATE)))
    if faults:
        x[0, 5000:5003] = np.nan
        x[0, 14000:14400] = np.nan
        x[1] = np.clip(x[1], -1.2, 1.2)
        x[2, [2999, 3000, 17003]] = 45.0, -50.0, 60.0
        x[2, 9990:10120] = x[2, 9990]
        x[3] += np.linspace(0.0, 6.0, x.shape[1])
        x[3, 12000:12300] *= 9.0
    out = TimeHistory(np.arange(x.shape[1]) / RATE, x,
                      response_dof=[f'{k + 1}Z+' for k in range(channels)],
                      ordinate_dim='acceleration')
    out.source = SIM
    return out


def small(monkeypatch, block):
    monkeypatch.setattr(stored_rows, 'BLOCK', block)
    monkeypatch.setattr(screening, 'BLOCK', block)
    monkeypatch.setattr(screening, 'TOGETHER', 4 * block)


def alike(one, two, where=''):
    """Hold two nested results to each other, numbers to rounding."""
    if isinstance(one, dict):
        assert one.keys() == two.keys(), where
        for key in one:
            alike(one[key], two[key], f'{where}.{key}')
    elif isinstance(one, (list, tuple)):
        assert len(one) == len(two), where
        for k, (a, b) in enumerate(zip(one, two, strict=True)):
            alike(a, b, f'{where}[{k}]')
    elif isinstance(one, float) and not math.isnan(one):
        assert two == pytest.approx(one, rel=1e-9, abs=1e-12), where
    elif not (isinstance(one, float) and math.isnan(two)):
        assert one == two, where


def of_screen(said):
    return ([f.as_dict() for f in said.findings], [m.as_dict() for m in said.masks],
            [{str(k): v for k, v in b.items()} for b in said.bands],
            [repr(a) for a in said.averagings])


# ---- the statistics, in blocks and whole --------------------------------


@pytest.mark.parametrize('signal', ['random', 'transient'])
@pytest.mark.parametrize('block', BLOCKS)
def test_a_screen_in_blocks_finds_what_one_of_the_whole_finds(monkeypatch, block, signal):
    made = [record(), record(faults=False)]
    given = {'signal': signal, 'full_scales': [None, 3.0]}
    whole = of_screen(screen(made, **given))
    assert whole[0]
    small(monkeypatch, block)
    alike(whole, of_screen(screen(made, **given)))


@pytest.mark.parametrize('block', BLOCKS)
def test_the_median_and_the_moments_are_exact_in_blocks(monkeypatch, block):
    rng = np.random.default_rng(0)
    counts = np.round(rng.normal(size=20001) * 3.0)
    slope = np.linspace(-1.0, 7.0, 20000)
    small(monkeypatch, block)
    for x in (rng.normal(size=20000), rng.normal(size=20001), counts, slope,
              np.r_[np.zeros(15000), slope], rng.standard_cauchy(20000)):
        held = screening._Held.of(
            lambda x=x: (x[a:b] for a, b in stored_rows.pieces(x.size)))
        assert held.median() == np.median(x)
        assert (held.size, held.low, held.high) == (x.size, x.min(), x.max())
        assert held.mean == pytest.approx(x.mean(), rel=1e-9, abs=1e-12)
        assert held.std() == pytest.approx(x.std(), rel=1e-9)


@pytest.mark.parametrize('block', BLOCKS)
def test_flat_runs_are_the_same_in_blocks(monkeypatch, block):
    rng = np.random.default_rng(1)
    x = np.round(rng.normal(size=(3, 20000)) * 2.0)
    x[0, 995:1100] = 1.0
    x[1, 4000:4400] = 0.0
    x[2] = rng.normal(size=20000)
    x[2, 8190:8200] = 5.0
    whole = flat_samples(x)
    assert whole.any(axis=1).sum() >= 2
    small(monkeypatch, block)
    np.testing.assert_array_equal(flat_samples(x), whole)


@pytest.mark.parametrize('block', BLOCKS)
def test_spectra_averaged_in_parts_are_those_averaged_at_once(monkeypatch, block):
    made = record()
    mask = check_spikes(made, finite_mask(made, None)).mask
    used = Averaging(512, overlap=0.5, window='hann').filled(len(made.abscissa), RATE)
    each = Averaging(256, frames=7, overlap=0.5, window='hann')

    def read():
        steps = []
        density, of_density = masked_psds(
            made, mask, used, progress=lambda done, total: steps.append((done, total)))
        matrix, of_matrix = masked_cpsds(made, mask, used)
        top = highest_psd(made, mask, each, 1024, range(0, 20000, 512), 2, least=3)
        return ((density.ordinate, density.statistical_dof, matrix.ordinate, top.values),
                [q.as_dict() for q in (*of_density, *of_matrix)], steps)

    arrays, quality, steps = read()
    assert steps == [(0, 1)]
    small(monkeypatch, block)
    in_parts, quality_in_parts, steps = read()
    assert len(steps) == steps[0][1] > 1
    for one, two in zip(arrays, in_parts, strict=True):
        np.testing.assert_allclose(two, one, rtol=1e-10, atol=1e-14 * np.abs(one).max())
    alike(quality, quality_in_parts)


def test_a_shock_spectrum_in_blocks_is_that_of_the_whole(monkeypatch):
    made = record(faults=False)
    lines = np.geomspace(5.0, 200.0, 25)
    one = srs.peaks(made.ordinate[0], lines, RATE)
    event = reduce_event(made, Shock(2.0, 9.0), per_octave=6, low=5.0, high=100.0)
    small(monkeypatch, 777)
    for a, b in zip(one, srs.peaks(made.ordinate[0], lines, RATE), strict=True):
        np.testing.assert_allclose(b, a, rtol=1e-12)
    again = reduce_event(made, Shock(2.0, 9.0), per_octave=6, low=5.0, high=100.0,
                         valid=TimeMask.empty(len(made.abscissa), RATE, 4))
    np.testing.assert_allclose(again.spectra['maximax'].ordinate,
                               event.spectra['maximax'].ordinate, rtol=1e-12)


# ---- a record left in its file ------------------------------------------


@pytest.fixture(params=['float32', 'float64'])
def on_disk(request, tmp_path, monkeypatch):
    """(a history whose rows are mapped, the same history as an array)."""
    made = record()
    values = np.asarray(made.ordinate, dtype=request.param)
    path = tmp_path / 'rows.dat'
    values.tofile(path)
    fields = {'response_dof': made.response_dof, 'ordinate_dim': 'acceleration'}
    mapped = TimeHistory(made.abscissa, np.memmap(path, dtype=request.param, mode='c',
                                                  shape=values.shape), **fields)
    array = TimeHistory(made.abscissa, values.astype(float), **fields)
    mapped.source = array.source = SIM
    assert isinstance(mapped.stored, StoredRows)
    return mapped, array


def test_a_mapped_record_is_the_same_object_to_whoever_asks(on_disk, tmp_path):
    mapped, array = on_disk
    assert content_hash(mapped) == content_hash(array)
    alike(take(mapped, 'R'), take(array, 'R'))
    native.save(mapped, tmp_path / 'one.hforge')
    assert isinstance(mapped.stored, StoredRows)
    back = native.load(tmp_path / 'one.hforge')
    np.testing.assert_array_equal(back.ordinate, array.ordinate)
    np.testing.assert_array_equal(mapped.ordinate, array.ordinate)


def test_a_change_to_one_record_does_not_reach_a_copy(on_disk):
    mapped, array = on_disk
    other = copy.deepcopy(mapped)
    mapped.ordinate[:] = 7.0
    np.testing.assert_array_equal(other.ordinate, array.ordinate)


def test_no_step_reads_a_mapped_record_whole(on_disk, monkeypatch):
    mapped, array = on_disk
    expected = of_screen(screen(array))
    used = Averaging(512, overlap=0.5).filled(len(array.abscissa), RATE)
    spectrum = masked_cpsds(array, None, used, channels=[2, 3]).spectrum.ordinate

    def refuse(self):
        raise AssertionError('the record was read whole')

    monkeypatch.setattr(StoredRows, 'whole', refuse)
    alike(expected, of_screen(screen(mapped)))
    np.testing.assert_array_equal(
        masked_cpsds(mapped, None, used, channels=[2, 3]).spectrum.ordinate, spectrum)
    reduce_event(mapped, Shock(1.0, 3.0), per_octave=6, low=5.0, high=100.0)
    propose_events(mapped)
    content_hash(mapped)


def test_samples_puts_the_mask_in(on_disk):
    mapped, array = on_disk
    mask = TimeMask.empty(len(array.abscissa), RATE, 4).mark_runs([(100, 200)], 'user', 1)
    read = samples(mapped, 1, 50, 250, mask)
    assert np.isnan(read[50:150]).all()
    np.testing.assert_array_equal(read[:50], array.ordinate[1, 50:100])
    np.testing.assert_array_equal(samples(mapped, 0, 50, 250, mask), array.ordinate[0, 50:250])


# ---- how much memory ----------------------------------------------------


def test_an_operation_over_the_limit_is_refused_with_its_size(monkeypatch):
    memory.refuse_over(memory.most_bytes(), 'This', 'Ask for less')
    monkeypatch.setattr(memory, 'physical_memory', lambda: 4 * 2 ** 30)
    with pytest.raises(ValueError, match=r'^This would take about 5 GB of memory, over the 3 GB '
                                         r'one step may take here\. Ask for less$'):
        memory.refuse_over(5 * 2 ** 30, 'This', 'Ask for less')


def test_half_an_hour_of_sixteen_channels_is_within_the_limit():
    count = 1800 * 51200
    assert screening.memory_to_screen(count, 16) < 8 * 2 ** 30
    assert screening.memory_to_average(count, 16, 51200, cross=True) < 8 * 2 ** 30
