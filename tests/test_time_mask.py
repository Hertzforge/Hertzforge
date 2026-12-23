"""The time mask: which samples of a record are data, on its true time.

Every expected value here is counted by hand from where the gap was put.
"""

from __future__ import annotations

import json

import numpy as np
import pytest
from scipy import signal as sps

from hertzforge.core.averaging import Averaging
from hertzforge.core.data import SIM, TimeHistory
from hertzforge.core.time_mask import (
    TimeMask,
    filled_samples,
    flat_samples,
    grid_from_counter,
    grid_from_losses,
    grid_from_times,
    missing_samples,
    on_time_grid,
    runs_of,
)

RATE = 1000.0


def history(times, rows):
    rows = np.atleast_2d(rows)
    return TimeHistory(times, rows,
                       response_dof=[f'{k + 1}Z+' for k in range(len(rows))],
                       ordinate_dim='acceleration')


def test_a_jump_in_time_opens_a_gap_and_later_samples_keep_their_times():
    times = 5.0 + np.arange(100) / RATE
    kept = np.r_[0:40, 47:100]                       # 7 samples lost
    placed, mask = on_time_grid(history(times[kept], kept.astype(float)))
    assert len(placed.abscissa) == 100
    np.testing.assert_allclose(placed.abscissa, times, atol=1e-9)
    assert np.isnan(placed.ordinate[0, 40:47]).all()
    np.testing.assert_array_equal(placed.ordinate[0, kept], kept)
    run, = mask.runs()
    assert (run.first, run.stop, run.reason) == (40, 47, 'gap')
    assert run.start_time == pytest.approx(5.040)
    assert mask.share_valid() == pytest.approx(0.93)


def test_an_even_record_is_returned_as_it_is():
    data = history(np.arange(50) / RATE, np.arange(50.0))
    placed, mask = on_time_grid(data)
    assert placed is data
    assert mask.valid.all()


def test_placing_carries_the_source_and_the_averaging():
    data = history(np.r_[0:10, 14:30] / RATE, np.arange(26.0))
    data.source = SIM
    data.averaging = Averaging(8)
    placed, _mask = on_time_grid(data)
    assert placed.source == SIM
    assert placed.averaging == Averaging(8)


@pytest.mark.parametrize('step, lost', [(1.4, 0), (1.6, 1), (3.0, 2)])
def test_a_jump_is_a_step_over_one_and_a_half_intervals(step, lost):
    steps = np.ones(99)
    steps[50] = step
    grid = grid_from_times(np.concatenate(([0.0], np.cumsum(steps))) / RATE)
    assert grid.lost == lost


def test_jitter_does_not_add_up_to_a_sample():
    # a fifth of an interval of jitter over 200,000 samples: summing the
    # steps before rounding would drift, and none of this is a gap
    jitter = np.random.default_rng(1).uniform(-0.1, 0.1, 200_000)
    grid = grid_from_times((np.arange(200_000) + jitter) / RATE)
    assert grid.lost == 0
    assert grid.sample_rate == pytest.approx(RATE, rel=1e-5)


@pytest.mark.parametrize('times, said', [
    ([0.0, 1.0, 1.0, 2.0], 'sample 3'),
    ([0.0, 1.0, 0.5, 2.0], 'sample 3'),
    ([0.0, np.nan, 2.0], 'sample 2'),
    ([0.0], 'two samples'),
])
def test_times_with_more_than_one_reading_are_refused(times, said):
    with pytest.raises(ValueError, match=said):
        grid_from_times(times)


def test_a_rounded_time_column_is_refused_and_a_stated_interval_reads_it():
    # 0.7 ms samples written to the nearest 0.5 ms step 0.5 or 1.0 ms
    times = np.round(np.arange(1000) * 0.7e-3 / 0.5e-3) * 0.5e-3
    with pytest.raises(ValueError, match='state the sample interval'):
        grid_from_times(times)
    assert grid_from_times(times, sample_interval=0.7e-3).lost == 0


def test_one_wrong_time_does_not_ask_for_all_the_memory():
    with pytest.raises(ValueError, match='split the record'):
        grid_from_times(np.r_[np.arange(100) / RATE, 1.7e9])


def test_a_packet_counter_that_rolls_over():
    # packets of 4 samples numbered modulo 8; packets 0 and 1 are lost
    # right after the counter rolls
    grid = grid_from_counter([5, 6, 7, 2, 3], RATE, samples_per_count=4,
                             modulo=8)
    assert [tuple(g) for g in grid.gaps] == [(12, 20)]
    assert grid.samples == 28
    with pytest.raises(ValueError, match='packet 4'):
        grid_from_counter([5, 6, 7, 2, 3], RATE)
    with pytest.raises(ValueError, match='packet 2'):
        grid_from_counter([5, 5, 6], RATE, modulo=8)


def test_losses_a_recorder_listed():
    grid = grid_from_losses(100, [(40, 7), (60, 3)], RATE)
    # the second loss is at stored sample 60, which now sits at 67
    assert [tuple(g) for g in grid.gaps] == [(40, 47), (67, 70)]
    with pytest.raises(ValueError, match='sample 0'):
        grid_from_losses(100, [(0, 7)], RATE)


def test_a_clock_too_coarse_for_the_rate_is_kept_on_the_mask():
    at = np.r_[0:400, 450:1000]
    late = history(1.7e9 + at / RATE, np.sin(at / 9.0))
    placed, mask = on_time_grid(late)
    assert placed.sample_rate == pytest.approx(RATE, rel=1e-6)
    assert placed.abscissa[0] == 0.0 and mask.start == 1.7e9
    assert [(r.first, r.stop) for r in mask.runs()] == [(400, 450)]
    assert mask.time_of(500) == pytest.approx(1.7e9 + 0.5, abs=1e-6)
    # losses a recorder listed, on the same clock
    even = history(1.7e9 + np.arange(950) / RATE, np.sin(at / 9.0))
    placed, mask = on_time_grid(even, losses=[(400, 50)])
    assert mask.sample_rate == pytest.approx(RATE, rel=1e-6)
    assert [(r.first, r.stop) for r in mask.runs()] == [(400, 450)]
    # an ordinary start stays on the history
    placed, mask = on_time_grid(history(1000.0 + at / RATE, np.sin(at / 9.0)))
    assert placed.abscissa[0] == 1000.0 == mask.start
    with pytest.raises(ValueError):
        on_time_grid(late, losses=[(400, 50)])


def test_flat_runs_from_eight_samples_up():
    row = np.arange(100.0)
    row[10:17] = 3.0                                 # seven: under it
    row[30:38] = 4.0                                 # eight: on it
    flags = flat_samples(row)[0]
    assert np.flatnonzero(flags).tolist() == list(range(30, 38))
    assert not flat_samples([[np.nan] * 20]).any()   # missing is not flat


def _counts(rms, n, seed, corner=None):
    """Gaussian noise in whole counts, low-passed when asked."""
    x = np.random.default_rng(seed).standard_normal(n)
    if corner is not None:
        x = sps.sosfilt(sps.butter(2, corner, output='sos'), x)
        x /= x.std()
    return np.round(rms * x)


@pytest.mark.parametrize('rms', [0.2, 0.3, 0.4, 0.6, 1.0, 2.0])
@pytest.mark.parametrize('scale', [1.0, 0.0371])
def test_a_quiet_stretch_in_a_few_counts_is_not_flat(rms, scale):
    """Half a record at a fraction of a count, and half at 40 counts."""
    for seed in range(5):
        row = scale * np.r_[_counts(rms, 20000, seed),
                            _counts(40.0, 20000, seed + 50)]
        assert not flat_samples(row).any()
        assert not flat_samples(row[::-1]).any()
        # a held value is, in the loud half and the quiet one
        held = row.copy()
        held[30000:30012] = held[30000]
        held[5000:7000] = held[5000]
        flags = flat_samples(held)[0]
        assert flags[30000:30012].all() and flags[5000:7000].all()
        # and nothing but those, as far as each value goes on by itself
        assert len(runs_of(flags)) == 2


def test_a_quiet_stretch_that_moves_slowly_is_not_flat():
    for seed in range(5):
        row = np.r_[_counts(0.6, 20000, seed, corner=0.3),
                    _counts(40.0, 20000, seed + 50)]
        assert not flat_samples(row).any()


def test_a_constant_stretch_beside_a_loud_one_is_flat():
    row = _counts(40.0, 4000, 3)
    row[1000:2000] = 0.0
    assert flat_samples(row)[0, 1000:2000].all()


def test_the_fill_that_spills_out_of_a_known_gap():
    row = np.arange(1.0, 101.0)
    zeros, held = row.copy(), row.copy()
    zeros[38:52] = 0.0
    held[40:52] = held[39]
    gap = [(42, 50)]
    assert np.flatnonzero(filled_samples(zeros, gap)[0]).tolist() == list(
        range(38, 52))
    # sample 39 is the last one measured, and stays
    assert np.flatnonzero(filled_samples(held, gap)[0]).tolist() == list(
        range(40, 52))
    # data left in a gap somebody logged is still not trusted
    assert np.flatnonzero(filled_samples(row, gap)[0]).tolist() == list(
        range(42, 50))


def test_the_common_mask_is_the_union_across_channels():
    mask = (TimeMask.empty(100, RATE, 3)
            .mark_runs([(10, 20)], 'gap', 0)
            .mark_runs([(15, 30)], 'spike', 1))
    common = mask.common()
    assert common.channels == 1
    assert [tuple(s) for s in common.segments()] == [(0, 10), (30, 100)]
    assert [tuple(s) for s in mask.segments(2)] == [(0, 100)]
    assert [tuple(s) for s in mask.common([1, 2]).segments()] == [
        (0, 15), (30, 100)]
    assert mask.share_valid() == pytest.approx(0.8)
    assert mask.share_valid(0) == pytest.approx(0.9)
    # both reasons are kept where the two overlap
    assert {(r.first, r.stop, r.reason) for r in common.runs()} == {
        (10, 20, 'gap'), (15, 30, 'spike')}


def test_frames_hold_no_masked_sample_and_restart_after_a_gap():
    mask = TimeMask.empty(100, RATE).mark_runs([(35, 38)], 'gap')
    starts = mask.frame_starts(10, 5)
    # the last frame that fits before 35 starts at 25; the next segment
    # starts at 38, off the first one's grid
    assert starts.tolist() == [*range(0, 26, 5), *range(38, 91, 5)]
    valid = mask.valid[0]
    assert all(valid[a:a + 10].all() for a in starts)
    assert mask.frame_starts(80, 40).size == 0
    # the limits hold too
    assert mask.frame_starts(10, 10, first=20, stop=60).tolist() == [20, 38, 48]


def test_with_nothing_masked_the_frames_are_the_averagings():
    averaging = Averaging(64, overlap=0.5).filled(1000, RATE)
    starts = TimeMask.empty(1000, RATE).frame_starts(64, averaging.hop)
    assert len(starts) == averaging.frames
    assert starts.tolist() == [k * 32 for k in range(averaging.frames)]


def test_a_mask_does_not_change_in_place():
    mask = TimeMask.empty(10, RATE)
    marked = mask.mark_runs([(2, 4)], 'user')
    assert mask.valid.all()
    cleared = marked.clear(np.ones(10, dtype=bool))
    assert not marked.valid.all()
    assert cleared.valid.all()


def test_spans_marked_in_seconds_are_on_the_records_clock():
    mask = TimeMask.empty(100, RATE, start=5.0).mark_times([(5.01, 5.02)])
    assert [(r.first, r.stop) for r in mask.runs()] == [(10, 20)]
    with pytest.raises(ValueError, match='no sample'):
        mask.mark_times([(0.0, 1.0)])


def test_masks_of_other_samples_do_not_combine():
    mask = TimeMask.empty(100, RATE)
    for other in (TimeMask.empty(99, RATE), TimeMask.empty(100, 2 * RATE),
                  TimeMask.empty(100, RATE, start=1.0)):
        with pytest.raises(ValueError, match='same samples'):
            mask.union(other)


def test_bad_marks_are_refused():
    mask = TimeMask.empty(10, RATE, 2)
    with pytest.raises(ValueError, match='unknown reason'):
        mask.mark_runs([(1, 2)], 'tired')
    with pytest.raises(ValueError, match='not a run'):
        mask.mark_runs([(5, 11)], 'gap')
    with pytest.raises(ValueError, match='no channel 2'):
        mask.mark_runs([(1, 2)], 'gap', 2)


def test_a_mask_goes_through_json():
    mask = (TimeMask.empty(100, RATE, 2, start=3.0)
            .mark_runs([(10, 20)], 'gap')
            .mark_runs([(15, 30)], 'clipped', 1))
    back = TimeMask.from_dict(json.loads(json.dumps(mask.as_dict())))
    np.testing.assert_array_equal(back.codes, mask.codes)
    assert (back.sample_rate, back.start) == (RATE, 3.0)


def test_missing_samples_are_nan_and_infinite():
    assert missing_samples([1.0, np.nan, np.inf, 0.0]).tolist() == [
        [False, True, True, False]]
