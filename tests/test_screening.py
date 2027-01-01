"""Screening: each check finds what was put in a record, and nothing in a
clean one.

`synthetic` makes Gaussian records of a known density and puts gaps,
spikes, clipping and a level trend in at stated places. The averages are
held to the estimator they are built on where nothing is masked, and to
the known density of white noise where frames are left out. A tolerance
on a random quantity says what scatter it allows for.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace

import numpy as np
import pytest
from scipy import signal as sps

from hertzforge.core.averaging import Averaging
from hertzforge.core.data import SIM, TimeHistory
from hertzforge.core.kurtosis import kurtosis
from hertzforge.core.screening import (
    SharedSignal,
    align,
    check_averages,
    check_clipping,
    check_kurtosis,
    check_levels,
    check_missing,
    check_offset,
    check_spikes,
    check_steady,
    check_timing,
    estimate_skew,
    fill_gap,
    high_pass,
    masked_cpsds,
    masked_psds,
    noise_floor,
    remove_trend,
    replace_spikes,
    reverse_arrangements,
    reverse_arrangements_limits,
    reverse_arrangements_moments,
    screen,
    steady_significance,
    with_repair,
)
from hertzforge.core.specify_findings import SpecifyFinding, suggest
from hertzforge.core.time_mask import TimeMask
from hertzforge.service.ops_specify_screen import screen_record

RATE = 2048.0
FRAMES = Averaging(1024, overlap=0.5, window='hann')


# ---- synthetic records with known faults --------------------------------


@dataclass(frozen=True)
class Faults:
    """What to put in one channel. `gaps` are (first, stop) samples taken
    out of every channel; `flats` hold the last value; `spikes` are
    (sample, size in standard deviations); `clip` is a level in standard
    deviations; `trend_db` is the rise of the level over the record;
    `offset` and `drift` are in standard deviations."""

    gaps: tuple = ()
    missing: tuple = ()
    flats: tuple = ()
    spikes: tuple = ()
    clip: float | None = None
    trend_db: float = 0.0
    offset: float = 0.0
    drift: float = 0.0
    dead: bool = False
    settings: dict = field(default_factory=dict)


def synthetic(seconds=40.0, channels=1, seed=0, density=1.0, faults=None,
              start=0.0, gaps=()):
    """White Gaussian records of one-sided `density`, with the `faults`
    given as {channel: Faults}, and `gaps` samples left out of the record
    and its time column altogether."""
    n = round(seconds * RATE)
    sigma = math.sqrt(density * RATE / 2.0)
    rows = sigma * np.random.default_rng(seed).standard_normal((channels, n))
    for i, f in (faults or {}).items():
        row = rows[i]
        row *= 10.0 ** (f.trend_db * np.linspace(-0.5, 0.5, n) / 20.0)
        if f.clip is not None:
            np.clip(row, -f.clip * sigma, f.clip * sigma, out=row)
        for at, size in f.spikes:
            row[at] = size * sigma
        for a, b in f.flats:
            row[a:b] = row[a - 1]
        for a, b in f.missing:
            row[a:b] = np.nan
        row += sigma * (f.offset + f.drift * np.linspace(-1.0, 1.0, n))
        if f.dead:
            row[:] = 0.25
    kept = np.ones(n, dtype=bool)
    for a, b in gaps:
        kept[a:b] = False
    return TimeHistory(start + np.flatnonzero(kept) / RATE, rows[:, kept],
                       response_dof=[f'{k + 1}Z+' for k in range(channels)],
                       ordinate_dim='acceleration')


def kinds(findings, channel=None):
    return [f.kind for f in findings
            if channel is None or f.channel == channel]


def runs(mask, reason, channel=0):
    return [(r.first, r.stop) for r in mask.runs(channel, reason)]


# ---- the screen, end to end ---------------------------------------------


def test_a_clean_record_has_no_findings():
    result = screen(synthetic(channels=3, seed=11), averaging=FRAMES,
                    full_scales=[10.0 * math.sqrt(RATE / 2.0)])
    assert result.findings == ()
    assert result.masks[0].valid.all()
    assert result.usable(0) == [0, 1, 2]
    # what was not looked at is said, never passed
    assert len(result.skipped) == 2


def test_clean_records_are_flagged_no_oftener_than_the_defaults_say():
    # 200 clean channels. The steady level test is made at 5 % for the 40
    # pieces here and the spike review at 1 % for the ten of a record; the
    # scatter of a count of 200 at 5 % is 3.1, so 20 is over three of them
    # past 10, and more than two of 20 records at 1 % is one time in 900
    found = []
    for seed in range(20):
        found += screen(synthetic(channels=10, seed=100 + seed),
                        averaging=FRAMES).findings
    assert set(kinds(found)) <= {'unsteady', 'spike'}
    assert kinds(found).count('unsteady') <= 20
    assert kinds(found).count('spike') <= 2


def test_every_injected_fault_is_found_where_it_was_put():
    history = synthetic(channels=7, seed=3, start=2.0, gaps=[(9000, 9100)],
                        faults={
        1: Faults(spikes=((30000, 15.0),)),
        2: Faults(clip=2.5),
        3: Faults(trend_db=6.0),
        4: Faults(flats=((50000, 50040),), missing=((60000, 60003),)),
        5: Faults(offset=1.0),
        6: Faults(dead=True)})
    result = screen(history, averaging=FRAMES, names=['flight 4'])
    mask, found = result.masks[0], result.findings
    assert kinds(found, None).count('gap') == 1
    assert kinds(found, 0) == []
    # a spike of 15 deviations is in one frame's fourth moment too
    assert kinds(found, 1) == ['spike', 'kurtosis']
    # clipped at 2.5 deviations, no second of it is whole: the checks that
    # needed one say so, and the matrix is told which channel to drop
    assert kinds(found, 2) == ['clipped', 'not_checked']
    few = next(f for f in found if f.kind == 'few_averages')
    assert few.details['costliest_channel'] == 2
    assert few.details['frames_without_it'] > 100
    assert kinds(found, 3) == ['unsteady']
    assert sorted(kinds(found, 4)) == ['flat', 'missing']
    assert kinds(found, 5) == ['offset']
    assert kinds(found, 6) == ['dead']
    # in place, on the record's true time
    assert runs(mask, 'gap') == [(9000, 9100)]
    assert runs(mask, 'missing', 4) == [(60000, 60003)]
    # the value held is the sample before, so the run starts with it
    assert runs(mask, 'flat', 4) == [(49999, 50040)]
    spike = next(f for f in found if f.kind == 'spike')
    assert spike.times == ((2.0 + 30000 / RATE, 2.0 + 30001 / RATE),)
    assert spike.record_name == 'flight 4'
    # a spike is never masked by the screen
    assert runs(mask, 'spike', 1) == []
    assert result.usable(0) == [0, 1, 2, 3, 4, 5]


def test_suggest_gives_an_action_each_and_what_only_a_person_can_settle():
    history = synthetic(channels=2, seed=3, faults={
        0: Faults(spikes=((30000, 15.0),)), 1: Faults(offset=1.0)})
    found = screen(history, averaging=FRAMES).findings
    plan = suggest(found)
    assert kinds(found) == ['offset', 'spike', 'kurtosis']
    assert plan.actions == ('remove_mean', 'review', 'review')
    assert [f.kind for f in plan.person] == ['spike', 'kurtosis']


def test_findings_are_plain_json():
    history = synthetic(channels=3, seed=3, faults={
        0: Faults(spikes=((30000, 15.0),)), 1: Faults(clip=2.0),
        2: Faults(dead=True)})
    result = screen(history, averaging=FRAMES, quiet=[(0.0, 5.0)])
    text = json.dumps(result.as_dict(), allow_nan=False)
    back = [SpecifyFinding.from_dict(f) for f in json.loads(text)['findings']]
    assert [f.as_dict() for f in back] == [f.as_dict() for f in result.findings]
    for finding in result.findings:
        assert finding.effect.endswith('.')
        assert finding.title in finding.describe()


def test_a_record_whose_times_run_backward_is_a_finding_and_not_a_crash():
    good, bad = synthetic(seed=1), synthetic(seed=2)
    bad.abscissa = bad.abscissa.copy()
    bad.abscissa[100] = bad.abscissa[50]
    shared = [SharedSignal((0, 0), (1, 0))]
    result = screen([bad, good], averaging=FRAMES, shared=shared)
    finding, = result.findings
    assert (finding.kind, finding.record) == ('time_order', 0)
    assert finding.person_only
    assert 'sample 101' in finding.effect
    assert result.masks[0] is None
    assert result.usable(0) == []


EPOCH = 1.7e9


@pytest.mark.parametrize('gaps', [(), [(9000, 9100)]])
def test_a_record_on_a_clock_since_1970_reads_as_one_from_zero(gaps):
    """Seconds since 1970 are 0.24 microseconds apart, so the steps of the
    time column scatter; the record under it is the same."""
    faults = {0: Faults(spikes=((30000, 15.0),)), 1: Faults(clip=2.5)}
    plain, late = (synthetic(channels=2, seed=3, faults=faults, gaps=gaps)
                   for _ in range(2))
    # 2048 a second is exact on any clock, and 2000 is not
    plain.abscissa = plain.abscissa * RATE / 2000.0
    late.abscissa = EPOCH + plain.abscissa
    with pytest.raises(ValueError):
        late.sample_rate                                 # noqa: B018
    result = screen([plain, late, synthetic(seed=1)], averaging=FRAMES,
                    quiet=[(0.0, 2.0), (EPOCH, EPOCH + 2.0), None])
    first, second = ([f for f in result.findings if f.record == k]
                     for k in (0, 1))
    assert kinds(first) == kinds(second) and 'clipped' in kinds(first)
    for a, b in zip(first, second):
        if a.measured is not None:
            assert b.measured == pytest.approx(a.measured, rel=1e-6)
        assert [t for t, _ in b.times] == pytest.approx(
            [EPOCH + t for t, _ in a.times], abs=1e-6)
    one, two = result.masks[:2]
    np.testing.assert_array_equal(one.codes, two.codes)
    assert two.start == EPOCH
    # and it can be computed from
    averaged = [masked_psds(result.records[k], result.masks[k],
                            FRAMES.filled(one.samples, 2000.0),
                            channels=[0]).spectrum for k in (0, 1)]
    np.testing.assert_allclose(averaged[1].ordinate, averaged[0].ordinate,
                               rtol=1e-6)


def test_a_quiet_record_on_a_clock_since_1970_is_read():
    quiet, record = synthetic(seed=5, density=1e-6), synthetic(seed=6)
    quiet.abscissa = EPOCH + quiet.abscissa * RATE / 2000.0
    record.abscissa = record.abscissa * RATE / 2000.0
    result = screen(record, averaging=FRAMES, quiet=[quiet])
    assert result.findings == () and result.bands == ({},)


@pytest.mark.parametrize('trouble', [
    {'masks': [None, TimeMask.empty(7, RATE), None]},
    {'full_scales': [None, [1.0, 2.0, 3.0], None]}])
def test_a_record_a_check_fails_on_loses_no_other_records_findings(trouble):
    good = synthetic(seed=3, faults={0: Faults(offset=1.0)})
    result = screen([good, synthetic(seed=1), good], averaging=FRAMES,
                    shared=[SharedSignal((0, 0), (1, 0))], **trouble)
    assert [(f.kind, f.record) for f in result.findings] == [
        ('offset', 0), ('not_screened', 1), ('offset', 2)]
    lost = result.findings[1]
    assert lost.person_only and lost.default_action == 'review'
    assert lost.details['error'] == 'ValueError'
    assert result.masks[1] is None and result.usable(1) == []
    assert result.usable(2) == [0]
    json.dumps(result.as_dict(), allow_nan=False)


def test_a_check_that_breaks_is_a_finding(monkeypatch):
    def broken(history, *args, **given):
        raise IndexError('no such sample')
    monkeypatch.setattr('hertzforge.core.screening.check_offset', broken)
    finding, = screen(synthetic(seed=1), averaging=FRAMES).findings
    assert finding.kind == 'not_screened'
    assert finding.details['error'] == 'IndexError'


def test_a_shared_signal_at_two_rates_is_not_a_crash():
    slow = TimeHistory(np.arange(20480) / 1024.0,
                       np.random.default_rng(1).standard_normal((1, 20480)),
                       response_dof=['1Z+'], ordinate_dim=['acceleration'])
    result = screen([synthetic(seed=1), slow], averaging=FRAMES,
                    shared=[SharedSignal((0, 0), (1, 0))])
    finding, = result.findings
    assert finding.details['check'] == 'timing'
    assert '2048' in finding.effect and '1024' in finding.effect


def test_a_quiet_lead_in_is_not_read_as_the_event():
    history = synthetic(seed=5)
    history.ordinate[0, :round(8 * RATE)] *= 1e-3
    assert 'unsteady' in kinds(screen(history, averaging=FRAMES).findings)
    result = screen(history, averaging=FRAMES, quiet=[(0.0, 8.0)])
    assert result.findings == ()
    assert result.masks[0].share_valid() == pytest.approx(0.8)


def test_a_transient_is_not_held_to_a_steady_level():
    n = round(8 * RATE)
    t = np.arange(n) / RATE
    pulse = np.where(t > 4, np.exp(-20 * (t - 4)) * np.sin(600 * (t - 4)), 0.0)
    pulse += 1e-4 * np.random.default_rng(0).standard_normal(n)
    history = TimeHistory(t, pulse, response_dof='1Z+',
                          ordinate_dim='acceleration')
    result = screen(history, averaging=FRAMES, signal='transient')
    assert result.findings == ()
    assert 'spikes' in result.skipped[0]


def test_per_record_arguments_are_one_each():
    with pytest.raises(ValueError, match='1 names for 2 records'):
        screen([synthetic(), synthetic()], names=['one'])
    with pytest.raises(ValueError, match='no record'):
        screen([])


# ---- one check at a time ------------------------------------------------


def test_clipping_against_a_known_range():
    history = synthetic(seed=7, faults={0: Faults(clip=2.5)})
    scale = 2.5 * math.sqrt(RATE / 2.0)
    found, mask = check_clipping(history, full_scale=scale)
    finding, = found
    assert finding.kind == 'clipped'
    assert finding.default_action == 'mask'
    row = history.ordinate[0]
    np.testing.assert_array_equal(~mask.valid[0], np.abs(row) >= scale * 0.999)
    # over the range the table states: the table is wrong, not the input
    # (and it is still clipped, at its own extreme)
    assert kinds(check_clipping(history, full_scale=0.8 * scale).findings) == [
        'beyond_range', 'clipped']


def _saturated(low=None, high=None, seed=7):
    """Unit noise held between two levels."""
    x = np.random.default_rng(seed).standard_normal(20000)
    return np.clip(x, low, high)


def _one_channel(x):
    return TimeHistory(np.arange(x.size) / RATE, x[None],
                       response_dof=['1Z+'], ordinate_dim=['acceleration'])


@pytest.mark.parametrize('low, high', [(-2.0, None), (None, 2.0)])
@pytest.mark.parametrize('spike', [5.0, 6.0, -5.0, -6.0])
def test_a_sample_on_the_range_or_past_it_hides_no_saturation(low, high, spike):
    x = _saturated(low, high)
    x[777] = spike
    found, mask = check_clipping(_one_channel(x), full_scale=5.0)
    past = abs(spike) > 5.0
    assert kinds(found) == ['beyond_range', 'clipped'] if past else ['clipped']
    level = low if low is not None else high
    held = x == level
    assert held.sum() > 400
    assert not mask.valid[0, held].any()
    # nothing is taken with it but a sample or two against the edge, and
    # the one on the range, which is clipped as well
    others = ~mask.valid[0] & ~held
    assert np.count_nonzero(others & (np.abs(x) < 4.9)) <= 5
    assert others[777] == (not past)


def test_all_samples_at_the_range_and_past_it_are_counted():
    x = _saturated(-2.0, 2.0)
    x[[10, 20, 30]] = 2.4
    found, mask = check_clipping(_one_channel(x), full_scale=2.0)
    beyond, clipped = found
    at = np.abs(x) >= 2.0 * 0.999
    assert beyond.kind == 'beyond_range' and beyond.person_only
    assert beyond.details['samples'] == at.sum() > 800
    assert beyond.details['samples_past_it'] == 3
    # the ones past it are in doubt and not called clipped
    assert not mask.valid[0, np.abs(x) == 2.0].any()
    assert clipped.details['samples'] <= at.sum() - 3
    assert mask.valid[0, [10, 20, 30]].all()


def test_a_range_stated_too_low_masks_nothing_of_a_sound_record():
    x = _saturated()
    found, mask = check_clipping(_one_channel(x), full_scale=2.0)
    assert kinds(found) == ['beyond_range']
    assert found[0].details['samples'] == (np.abs(x) >= 2.0 * 0.999).sum()
    assert mask.valid.all()


def test_a_peak_near_the_range_is_suspected_and_not_masked():
    history = synthetic(seed=7)
    peak = np.abs(history.ordinate).max()
    found, mask = check_clipping(history, full_scale=peak / 0.96)
    assert kinds(found) == ['near_range']
    assert found[0].person_only
    assert mask.valid.all()
    assert check_clipping(history, full_scale=peak / 0.94).findings == []


@pytest.mark.parametrize('level', [1.0, 2.0, 3.0])
def test_clipping_with_no_range_from_the_shape_of_the_record(level):
    history = synthetic(seed=8, faults={0: Faults(clip=level)})
    found, mask = check_clipping(history)
    assert kinds(found) == ['clipped']
    clipped = np.abs(history.ordinate[0]) >= level * math.sqrt(RATE / 2.0)
    # the pile's layer is half a thousandth of the peak, so a sample or
    # two next to the edge may be taken with it
    assert (~mask.valid[0] & clipped).sum() == clipped.sum()
    assert (~mask.valid[0] & ~clipped).sum() <= 0.01 * clipped.sum() + 5


def test_a_clip_on_one_side_is_found():
    history = synthetic(seed=8)
    top = 2.0 * math.sqrt(RATE / 2.0)
    history.ordinate[0] = np.minimum(history.ordinate[0], top)
    found, mask = check_clipping(history)
    assert kinds(found) == ['clipped']
    assert (history.ordinate[0][~mask.valid[0]] > 0).all()


@pytest.mark.parametrize('per_cycle', [3.0, 4.0, 6.0, 8.0, 20.0, 37.3, 1000.0])
@pytest.mark.parametrize('phase', [0.0, 0.3])
def test_a_tone_is_not_clipped_and_a_clipped_tone_is(per_cycle, phase):
    # a tone dwells at its peak, and one sampled a whole number of times
    # a cycle repeats its top value exactly
    x = np.sin(2 * np.pi * np.arange(40000) / per_cycle + phase)
    if per_cycle == int(per_cycle):
        x = np.tile(x[:int(per_cycle)], 40000 // int(per_cycle))
    def tone(values):
        return TimeHistory(np.arange(values.size) / RATE, values,
                           response_dof='1Z+', ordinate_dim='acceleration')
    assert check_clipping(tone(x), signal='periodic').findings == []
    if per_cycle in (37.3, 1000.0):
        found = check_clipping(tone(np.clip(x, -0.9, 0.9)),
                               signal='periodic').findings
        assert kinds(found) == ['clipped']
        assert found[0].default_action == 'reject_channel'


def test_a_record_in_a_few_counts_is_not_clipped():
    history = synthetic(seed=9)
    history.ordinate[0] = np.round(history.ordinate[0] / 20.0) * 0.37
    assert check_clipping(history).findings == []


def test_random_data_clipped_close_in_is_rejected():
    # the limit is on the clipped record's own deviation, which clipping
    # at 1.0 brings down to 0.72: 1.4 of them, inside 1.5
    for level, action in ((1.0, 'reject_channel'), (2.0, 'mask')):
        found = check_clipping(synthetic(
            seed=8, faults={0: Faults(clip=level)})).findings
        assert found[0].default_action == action


def test_a_clipped_flat_top_is_not_called_a_held_value():
    t = np.arange(round(8 * RATE)) / RATE
    history = TimeHistory(t, np.clip(np.sin(2 * np.pi * 5.1 * t), -0.8, 0.8),
                          response_dof='1Z+', ordinate_dim='acceleration')
    found = screen(history, averaging=FRAMES, signal='periodic').findings
    assert 'clipped' in kinds(found)
    assert 'flat' not in kinds(found)


def test_the_spike_limit_rises_with_the_records_length():
    history = synthetic(seed=0)
    n = history.ordinate.size
    found, _mask = check_spikes(history, chance=None)
    # four deviations flat, which a Gaussian record passes by chance:
    # 5.2 expected here, and a Poisson count of 5.2 is under 15 all but
    # once in ten thousand times
    assert kinds(found) == ['spike']
    assert 0 < found[0].details['beyond_sigmas'] < 15
    assert found[0].details['expected_beyond_sigmas'] == pytest.approx(
        6.334e-5 * n, rel=1e-3)
    assert check_spikes(history).findings == []


def test_clean_records_screened_together_seldom_have_a_spike_and_a_real_one_is_found():
    # three simulated Gaussian records of 18 channels, 24 s at 2560 Hz, as one screening. Measured
    # over 1000 sets: 3 have a spike with the chance shared by the 54 channels, and one set in
    # four has with it given to each. Of the 30 here, 2 is four times what 1 % would give
    channels, rate, n = 18, 2560.0, 61440
    t = np.arange(n) / rate

    def record(rng):
        return TimeHistory(t, rng.standard_normal((channels, n)), ordinate_dim='acceleration',
                           response_dof=[f'{k + 1}Z+' for k in range(channels)])

    flagged = 0
    for seed in range(30):
        rng = np.random.default_rng(seed)
        flagged += any(check_spikes(record(rng), tests=3 * channels).findings for _ in range(3))
    assert flagged <= 2

    # one sample with 8 rms added: 352 of 360 found over 20 records, and 359 before the chance
    # was shared; 82 of the 90 here is three standard deviations under that
    found = 0
    for seed in range(5):
        rng = np.random.default_rng(1000 + seed)
        spiked, at = record(rng), rng.integers(0, n, channels)
        spiked.ordinate[np.arange(channels), at] += 8.0
        mask = check_spikes(spiked, tests=3 * channels).mask
        found += sum(not mask.valid_of(k)[at[k]] for k in range(channels))
    assert found >= 82


def test_a_screen_holds_a_spike_to_the_limit_of_all_it_is_screened_with():
    # 6.5 deviations is over the limit of the record alone, 5.3, and under that of 5000 channels
    history = synthetic(seed=4, faults={0: Faults(spikes=((10000, 6.5), (30000, 15.0)))})
    alone = next(f for f in screen(history).findings if f.kind == 'spike')
    assert alone.details['spikes'] == 2
    held = next(f for f in screen(history, tests=5000).findings if f.kind == 'spike')
    assert held.details['spikes'] == 1
    assert 6.5 < held.limit < 7.0
    # and the samples a screen keeps of it, to mask, are those and no more
    _screened, kept = screen_record(history, 'flight', 'random', tests=5000)
    assert [each['runs'] for each in kept['findings'] if each['kind'] == 'spike'] \
        == [[[30000, 30001]]]


def test_a_spike_is_held_to_the_level_around_it():
    # six deviations of the quiet half is under one of the loud half
    n = round(40 * RATE)
    history = synthetic(seed=4)
    history.ordinate[0, n // 2:] *= 10.0
    history.ordinate[0, 10000] = 8.0 * math.sqrt(RATE / 2.0)
    found, mask = check_spikes(history)
    assert kinds(found) == ['spike']
    assert runs(mask, 'spike') == [(10000, 10001)]


def test_a_failed_channel_is_seen_against_its_neighbors():
    history = synthetic(channels=4, seed=2)
    history.ordinate[2] *= 1e-3
    found = check_levels(history).findings
    assert [(f.channel, f.kind) for f in found] == [(2, 'level_outlier')]
    assert found[0].measured == pytest.approx(-60.0, abs=0.5)
    history.ordinate_dim[2] = 'velocity'     # another quantity, no neighbor
    assert check_levels(history).findings == []


def test_kurtosis_is_read_frame_by_frame():
    history = synthetic(seed=6)
    rng = np.random.default_rng(1)
    a, b = 20480, 22528                      # one second, the eleventh
    history.ordinate[0, a:b] = rng.laplace(size=b - a) ** 3
    finding, = check_kurtosis(history).findings
    assert finding.times == ((a / RATE, b / RATE),)
    assert finding.measured == pytest.approx(kurtosis(history.ordinate[0, a:b]))
    short = TimeMask.empty(history.ordinate.size, RATE).mark(
        np.arange(history.ordinate.size) % 100 == 0, 'gap')
    assert kinds(check_kurtosis(history, short).findings) == ['not_checked']


def test_offset_and_trend():
    clean = synthetic(seed=1)
    assert check_offset(clean).findings == []
    drifting = synthetic(seed=1, faults={0: Faults(drift=1.0)})
    finding, = check_offset(drifting).findings
    # a line from -1 to 1 has a deviation of 1/sqrt(3)
    assert finding.kind == 'trend'
    assert finding.measured == pytest.approx(3 ** -0.5, abs=0.02)
    assert finding.default_action == 'detrend'
    # ten over forty seconds is 0.25 Hz
    assert check_offset(drifting, lowest_frequency=5.0).findings[
        0].default_action == 'high_pass'
    # on a shock it may be a shifted zero, and is not to be taken out
    shock, = check_offset(drifting, signal='transient').findings
    assert shock.default_action == 'review'
    assert shock.person_only


def test_empty_and_dead_channels():
    history = synthetic(channels=3)
    history.ordinate[1] = np.nan
    history.ordinate[2] = 0.0
    result = screen(history, averaging=FRAMES)
    assert [(f.channel, f.kind) for f in result.findings] == [
        (1, 'empty'), (2, 'dead')]
    assert result.usable(0) == [0]
    masked_cpsds(result.records[0], result.masks[0],
                 FRAMES.filled(len(history.abscissa), RATE),
                 channels=result.usable(0))


# ---- the reverse arrangements test --------------------------------------


def test_reverse_arrangements_counted_by_hand():
    assert reverse_arrangements([1, 2, 3, 4]) == 0.0
    assert reverse_arrangements([4, 3, 2, 1]) == 6.0
    assert reverse_arrangements([5, 3, 8, 9, 4, 1, 7, 5]) == 14.5   # one tie


@pytest.mark.parametrize('q', [10, 20, 40, 100])
def test_the_moments_of_reverse_arrangements(q):
    # the statistic's own distribution under random order, by simulation
    rng = np.random.default_rng(q)
    trials = 20_000
    y = rng.random((trials, q))
    count = np.zeros(trials)
    for i in range(q - 1):
        count += np.sum(y[:, i, None] > y[:, i + 1:], axis=1)
    mean, variance = reverse_arrangements_moments(q)
    # five standard errors of a simulated mean and variance
    assert count.mean() == pytest.approx(
        mean, abs=5 * math.sqrt(variance / trials))
    assert count.var() == pytest.approx(
        variance, rel=5 * math.sqrt(2.0 / trials))


@pytest.mark.parametrize('q, low, high', [
    (20, 64, 125), (30, 162, 272), (50, 495, 729), (100, 2145, 2804)])
def test_the_limits_agree_with_the_published_table(q, low, high):
    # the 5 % row of the handbook's table; it counts whole arrangements
    mean, variance = reverse_arrangements_moments(q)
    assert mean - 1.96 * math.sqrt(variance) == pytest.approx(low, abs=1.5)
    assert mean + 1.96 * math.sqrt(variance) == pytest.approx(high, abs=1.5)


@pytest.mark.parametrize('seconds, pieces, significance', [
    (10.0, 20, 0.05), (40.0, 40, 0.05), (60.0, 60, 0.02), (300.0, 100, 0.02)])
def test_a_level_trend_is_found_and_how_it_was_judged(seconds, pieces,
                                                      significance):
    history = synthetic(seconds, seed=12, faults={0: Faults(trend_db=4.0)})
    finding, = check_steady(history).findings
    assert finding.details['pieces'] == pieces
    assert finding.details['significance'] == significance
    # 4 dB end to end is 2.7 dB between the middles of the outer thirds
    assert finding.details['change_db'] == pytest.approx(2.7, abs=0.4)
    assert 'rises' in finding.effect


def _by_chance(q):
    """The share of the orders of q values with each count of reverse arrangements, exactly:
    piece j has 0 to j-1 larger ones before it, each as likely as another."""
    share = np.ones(1)
    for j in range(2, q + 1):
        share = np.convolve(share, np.full(j, 1.0 / j))
    return share


@pytest.mark.parametrize('q, low, high', [(50, 473.5, 751.5), (100, 2084.4, 2865.6)])
def test_over_40_pieces_the_limits_are_the_two_percent_ones(q, low, high):
    assert steady_significance(q) == 0.02
    found = reverse_arrangements_limits(q)
    assert found == pytest.approx((low, high), abs=0.1)
    # wider than the 5 % limits the handbook's table prints beside them
    five = reverse_arrangements_limits(q, 0.05)
    assert found[0] < five[0] < five[1] < found[1]
    # no more than 1 % of random orders lie under them, and no more over, counted exactly
    share, count = _by_chance(q), np.arange(q * (q - 1) // 2 + 1)
    assert share[count < found[0]].sum() == pytest.approx(0.01, abs=0.0006)
    assert share[count > found[1]].sum() == pytest.approx(0.01, abs=0.0006)


@pytest.mark.parametrize('q', [50, 100])
def test_a_level_between_the_two_limits_is_steady_at_the_level_used(q):
    """Pieces in an order whose count is outside 5 % and inside 2 % are let be; one outside
    2 % is found, and the finding says the level."""
    def record(count):
        # the largest values first, until the count is reached
        left, order = list(range(q)), []
        for _ in range(q):
            take = min(count, len(left) - 1)
            order.append(left.pop(take))
            count -= take
        level = np.sqrt(1.0 + np.array(order) / q)
        tone = np.sin(2 * np.pi * 8 * np.arange(1024) / 1024)
        return TimeHistory(np.arange(q * 1024) / 1024.0, np.concatenate(
            [a * tone for a in level]), response_dof='1Z+', ordinate_dim='acceleration')
    (low, high), (low5, high5) = (reverse_arrangements_limits(q),
                                  reverse_arrangements_limits(q, 0.05))
    for between in ((low + low5) / 2, (high + high5) / 2):
        assert check_steady(record(int(between)), piece=1.0).findings == []
        assert check_steady(record(int(between)), piece=1.0, significance=0.05).findings
    for outside in (low - 5, high + 5):
        finding, = check_steady(record(int(outside)), piece=1.0).findings
        assert finding.details['significance'] == 0.02 and finding.details['pieces'] == q
        assert '2 % level' in finding.effect


def test_a_steady_level_fails_as_often_as_its_significance():
    # 600 clean channels of 40 pieces at 5 %: 30 expected, 5.3 a deviation
    failed = sum(len(check_steady(synthetic(channels=60, seed=s)).findings)
                 for s in range(10))
    assert 30 - 3.5 * 5.3 < failed < 30 + 3.5 * 5.3


def test_too_few_pieces_are_not_a_pass():
    history = synthetic(20.0)
    n = history.ordinate.size
    mask = TimeMask.empty(n, RATE).mark_runs([(n // 3, n)], 'gap')
    finding, = check_steady(history, mask).findings
    assert finding.kind == 'not_checked'
    assert 'ten' in finding.effect


# ---- averages with the gaps left out ------------------------------------


@pytest.mark.parametrize('settings', [
    Averaging(1024, overlap=0.5, window='hann'),
    Averaging(1000, overlap=0.0, window='boxcar', detrend='mean'),
    Averaging(512, overlap=0.75, window='flattop', frames=30, start=1.25)])
def test_with_no_gaps_the_result_is_the_existing_estimators(settings):
    history = synthetic(channels=3, seed=21, start=7.0)
    history.ordinate[1] += 0.7 * np.roll(history.ordinate[0], 3)
    if settings.frames == 1:
        settings = settings.filled(len(history.abscissa), history.sample_rate)
    for ours, theirs in (
            (masked_psds(history, None, settings), history.compute_psds(settings)),
            (masked_cpsds(history, None, settings),
             history.compute_cpsds(settings))):
        out = ours.spectrum
        np.testing.assert_array_equal(out.ordinate, theirs.ordinate)
        np.testing.assert_array_equal(out.abscissa, theirs.abscissa)
        np.testing.assert_allclose(out.statistical_dof, theirs.statistical_dof,
                                   rtol=1e-12)
        np.testing.assert_allclose(out.line_correlation, theirs.line_correlation,
                                   rtol=1e-12)
        assert out.response_dof == theirs.response_dof
        assert out.reference_dof == theirs.reference_dof
        assert out.ordinate_dim == theirs.ordinate_dim
        assert type(out) is type(theirs)
        quality = ours.quality[0]
        assert quality.frames == quality.frames_unmasked == settings.frames
        assert quality.share_used <= quality.share_valid == 1.0


def test_captures_are_pooled_as_the_existing_estimator_pools_them():
    # two channels of three captures each
    rows = np.random.default_rng(0).standard_normal((6, 4096))
    history = TimeHistory(np.arange(4096) / RATE, rows,
                          response_dof=['1Z+', '2Z+'] * 3,
                          ordinate_dim='acceleration')
    settings = FRAMES.filled(4096, RATE)
    ours = masked_cpsds(history, None, settings).spectrum
    theirs = history.compute_cpsds(settings)
    np.testing.assert_array_equal(ours.ordinate, theirs.ordinate)
    np.testing.assert_allclose(ours.statistical_dof, theirs.statistical_dof)


def gapped(samples, rate, share, seed, length=300, channels=1):
    """A mask with runs of `length` samples lost at random places until
    `share` of the record is."""
    rng = np.random.default_rng(seed)
    flags = np.zeros((channels, samples), dtype=bool)
    for row in flags:
        while row.mean() < share:
            at = rng.integers(samples - length)
            row[at:at + length] = True
    return TimeMask.empty(samples, rate, channels).mark(flags, 'gap')


def test_white_noise_with_gaps_reads_its_density_and_scatters_as_it_says():
    # density 4; each line's scatter over 150 records against what the
    # degrees of freedom say, 2/dof. The mean of 150 x 509 lines of
    # Hann-correlated estimates is good to 0.2 %, the variance to 2 %
    density, trials = 4.0, 150
    variances = []
    for share in (0.0, 0.15, 0.3):
        levels, said, frames = [], [], []
        for k in range(trials):
            history = synthetic(20.0, seed=1000 + k, density=density)
            n = history.ordinate.size
            # what was lost holds nonsense, and must not reach the average
            mask = gapped(n, RATE, share, k)
            history.ordinate[0, ~mask.valid[0]] = 1e6
            out = masked_psds(history, mask, FRAMES.filled(n, RATE))
            levels.append(out.spectrum.ordinate[0, 2:-2])
            said.append(2.0 / out.spectrum.statistical_dof[0])
            frames.append(out.quality[0].frames)
        levels = np.array(levels)
        assert levels.mean() == pytest.approx(density, rel=0.01)
        measured = levels.var(axis=0).mean() / density ** 2
        assert measured == pytest.approx(np.mean(said), rel=0.08)
        variances.append((np.mean(frames), measured))
    # fewer frames, more scatter
    assert variances[0][0] > 1.5 * variances[1][0] > 2.0 * variances[2][0]
    assert variances[0][1] < variances[1][1] < variances[2][1]


def test_a_matrix_is_averaged_over_one_frame_set():
    n = round(40 * RATE)
    history = synthetic(channels=4, seed=31)
    # a complex plant: channel 1 is channel 0 five samples late, so
    # conj(X0) X1 has a phase of -2 pi f 5 / rate
    history.ordinate[1] = np.roll(history.ordinate[0], 5)
    mask = gapped(n, RATE, 0.08, 5, channels=4)
    settings = FRAMES.filled(n, RATE)
    history.ordinate[~mask.valid] = np.nan
    result = masked_cpsds(history, mask, settings)
    matrix = result.spectrum.ordinate.reshape(4, 4, -1).transpose(2, 0, 1)
    np.testing.assert_allclose(matrix, matrix.conj().transpose(0, 2, 1),
                               atol=1e-12)
    low = np.linalg.eigvalsh(matrix)[:, 0]
    assert (low > -1e-10 * np.abs(matrix).max()).all()
    # every level comes from the frames the cross terms do
    common = masked_psds(history, mask, settings, common=True)
    np.testing.assert_allclose(
        np.real(np.diagonal(matrix, axis1=1, axis2=2).T),
        common.spectrum.ordinate, rtol=1e-12)
    own = masked_psds(history, mask, settings)
    quality, = result.quality
    assert all(q.frames > quality.frames for q in own.quality)
    assert quality.frames == mask.common().frame_starts(1024, 512).size
    assert quality.channels == ('1Z+', '2Z+', '3Z+', '4Z+')
    line = 100
    phase = np.angle(matrix[line, 0, 1])
    expected = -2 * np.pi * (line * RATE / 1024) * 5 / RATE
    assert np.angle(np.exp(1j * (phase - expected))) == pytest.approx(0, abs=0.05)


def test_quality_says_what_was_used():
    history = synthetic(10.0, channels=2, seed=2)
    history.source = SIM
    n = history.ordinate.shape[1]
    mask = TimeMask.empty(n, RATE, 2).mark_runs([(5000, 6000)], 'gap', 0)
    settings = Averaging(1000).filled(n, RATE)       # 20 frames of 20480
    out = masked_psds(history, mask, settings, bands={1: [(0.0, 10.0)]})
    first, second = out.quality
    # 5 frames before the gap and 14 after it, of a span of 20000
    assert (first.frames, first.frames_unmasked) == (19, 20)
    assert first.share_valid == pytest.approx(0.95)
    assert first.share_used == pytest.approx(0.95)
    assert first.equivalent_frames == pytest.approx(19)
    assert first.describe().startswith('19 frames, worth 19 independent ones, over 95 %')
    assert second.frames == 20
    assert first.bands_not_valid == {}
    assert second.bands_not_valid == {history.record_label(1): ((0.0, 10.0),)}
    assert out.spectrum.source == SIM
    assert first.source == SIM
    json.dumps([q.as_dict() for q in out.quality], allow_nan=False)


def test_two_quantities_at_one_dof_keep_their_own_repairs_and_bands():
    rows = np.random.default_rng(4).standard_normal((2, 20480))
    rows[1, 9000] = 40.0
    history = TimeHistory(np.arange(20480) / RATE, rows,
                          response_dof=['1Z+', '1Z+'],
                          ordinate_dim=['acceleration', 'force'])
    fixed, mask, repair = with_repair(
        history, None, 1, replace_spikes(rows[1], [(9000, 9001)]))
    bands = {0: [(0.0, 10.0)], 1: [(500.0, 600.0)]}
    out = masked_psds(fixed, mask, FRAMES.filled(20480, RATE),
                      repairs=[repair], bands=bands)
    motion, force = out.quality
    assert motion.repairs == ()
    assert force.repairs[0]['channel'] == '1Z+ force'
    assert force.repairs[0]['key'][:2] == ['1Z+', 'force']
    assert motion.channels == ('1Z+ acceleration',)
    assert motion.bands_not_valid == {'1Z+ acceleration': ((0.0, 10.0),)}
    assert force.bands_not_valid == {'1Z+ force': ((500.0, 600.0),)}
    whole, = masked_cpsds(fixed, mask, FRAMES.filled(20480, RATE),
                          repairs=[repair], bands=bands).quality
    assert whole.bands_not_valid == {**motion.bands_not_valid,
                                     **force.bands_not_valid}
    assert len(whole.repairs) == 1
    json.dumps(whole.as_dict(), allow_nan=False)


def test_the_captures_of_one_channel_keep_the_bands_of_all():
    history = TimeHistory(np.arange(4096) / RATE,
                          np.random.default_rng(4).standard_normal((2, 4096)),
                          response_dof=['1Z+', '1Z+'],
                          ordinate_dim=['acceleration'] * 2)
    said, = masked_psds(history, None, FRAMES.filled(4096, RATE), bands={
        0: [(0.0, 10.0), (50.0, 60.0)], 1: [(5.0, 20.0)]}).quality
    assert said.bands_not_valid == {'1Z+': ((0.0, 20.0), (50.0, 60.0))}


def test_frames_lost_where_the_record_was_loudest_are_said():
    """The loss is in the ten seconds that are 12 dB up."""
    history = synthetic(40.0, channels=2, seed=2)
    n = history.ordinate.shape[1]
    loud = slice(round(20 * RATE), round(30 * RATE))
    history.ordinate[0, loud] *= 4.0
    hit = np.zeros(n, dtype=bool)
    hit[loud] = np.arange(hit[loud].size) % 1000 == 0
    mask = TimeMask.empty(n, RATE, 2).mark(hit, 'gap')
    first, second = masked_psds(history, mask, FRAMES.filled(n, RATE)).quality
    assert first.dropped_level_db == pytest.approx(12.0, abs=0.5)
    note, = first.notes
    assert 'louder' in note and '1Z+' in note and 'reads low' in note
    # the other channel lost the same frames, no louder than the rest
    assert abs(second.dropped_level_db) < 0.3 and second.notes == ()
    whole, = masked_cpsds(history, mask, FRAMES.filled(n, RATE)).quality
    assert whole.dropped_level_db == first.dropped_level_db
    assert '1Z+' in whole.notes[0] and '2Z+' not in whole.notes[0]
    clean, = masked_psds(history, None, FRAMES.filled(n, RATE),
                         channels=[0]).quality
    assert clean.dropped_level_db is None and clean.notes == ()


def test_frames_lost_to_clipping_are_louder():
    history = synthetic(40.0, seed=2)
    loud = slice(round(20 * RATE), round(24 * RATE))
    history.ordinate[0, loud] *= 4.0
    top = 8.0 * math.sqrt(RATE / 2.0)
    np.clip(history.ordinate, -top, top, out=history.ordinate)
    _found, mask = check_clipping(history)
    assert runs(mask, 'clipped')
    said, = masked_psds(history, mask,
                        FRAMES.filled(mask.samples, RATE)).quality
    assert said.dropped_level_db > 9.0 and 'louder' in said.notes[0]


def test_an_averaging_that_states_fewer_frames_than_there_are_is_said():
    history = synthetic(10.0, seed=2)
    n = history.ordinate.shape[1]
    said, = masked_psds(history, None, Averaging(1000)).quality
    assert (said.frames, said.frames_available) == (1, 20)
    note, = said.notes
    assert note.startswith('1 of the 20 whole frames') and 'filled' in note
    full, = masked_psds(history, None, Averaging(1000).filled(n, RATE)).quality
    assert full.notes == () and full.frames_available == 20
    # around a gap: what is whole, and not what would have been
    mask = TimeMask.empty(n, RATE).mark_runs([(5000, 6000)], 'gap')
    some, = masked_psds(history, mask, Averaging(1000, frames=3)).quality
    assert (some.frames, some.frames_available) == (3, 19)
    matrix, = masked_cpsds(history, mask, Averaging(1000, frames=3)).quality
    assert '3 of the 19' in matrix.notes[0]


def test_the_screen_keeps_the_averaging_it_used():
    own = synthetic(seed=2)
    own.averaging = Averaging(512, overlap=0.25)
    bad = synthetic(seed=3)
    bad.abscissa = bad.abscissa[::-1].copy()
    result = screen([synthetic(seed=1), own, bad])
    default, theirs, none = result.averagings
    assert (default.frame_length, default.overlap, default.window) == (
        2048, 0.5, 'hann')
    assert default.frames == 79                          # over all 40 s
    assert (theirs.frame_length, theirs.overlap) == (512, 0.25)
    assert none is None
    assert result.averaging_from == ('default', 'record', None)
    held = json.loads(json.dumps(result.as_dict(), allow_nan=False))
    assert held['averagings'][0]['frame_length'] == 2048
    assert held['averagings'][0]['from'] == 'default'
    assert held['averagings'][2] is None
    given = screen(own, averaging=FRAMES)
    assert given.averagings[0].frame_length == 1024
    assert given.averaging_from == ('given',)


def test_a_pyroshock_is_not_high_passed_over_its_ceiling():
    x = np.random.default_rng(1).standard_normal(100000)
    rate = 100000.0
    # 0.1 percent of 10 kHz is 10 Hz, and of 40 kHz over the 20 Hz there is
    for highest, most in ((10000.0, 10.0), (40000.0, 20.0)):
        out = high_pass(x, rate, corner=most, pyroshock=True, highest=highest)
        assert out.repair.settings['corner'] == most
        with pytest.raises(ValueError, match='zero shift'):
            high_pass(x, rate, corner=1.01 * most, pyroshock=True,
                      highest=highest)
    with pytest.raises(ValueError, match='highest frequency'):
        high_pass(x, rate, corner=5.0, pyroshock=True)
    # ten over a tenth of a second is 100 Hz, and nobody asked for it
    with pytest.raises(ValueError, match='not 100 Hz'):
        high_pass(x[:10000], rate, pyroshock=True, highest=10000.0)
    assert high_pass(x, rate, corner=50.0).repair.settings['corner'] == 50.0


def test_a_matrix_short_of_frames_says_so():
    history = synthetic(1.0, channels=4)
    settings = Averaging(1000, frames=2)
    assert 'full rank' in masked_cpsds(history, None, settings).quality[0].notes[0]


def test_estimates_that_cannot_be_made_say_why():
    history = synthetic(10.0, channels=2)
    n = history.ordinate.shape[1]
    settings = FRAMES.filled(n, RATE)
    every = TimeMask.empty(n, RATE, 2).mark(np.arange(n) % 500 == 0, 'gap', 1)
    with pytest.raises(ValueError, match='in 2Z\\+: the longest valid stretch '
                                         'is 499'):
        masked_psds(history, every, settings)
    with pytest.raises(ValueError, match='every channel at once'):
        masked_cpsds(history, every, settings)
    with pytest.raises(ValueError, match='state an averaging'):
        masked_psds(history)
    # NaN the mask does not name is left out all the same
    history.ordinate[0, 700] = np.nan
    assert np.isfinite(masked_psds(history, None, settings).spectrum.ordinate).all()


def test_few_averages_and_the_channel_that_costs_them():
    history = synthetic(20.0, channels=3, seed=1)
    n = history.ordinate.shape[1]
    settings = Averaging(1024).filled(n, RATE)       # 40 frames
    assert check_averages(history, None, settings).findings == []
    mask = (TimeMask.empty(n, RATE, 3)
            .mark(np.arange(n) % 4096 == 0, 'gap', 1)
            .mark_runs([(0, 1)], 'gap', 2))
    finding, = check_averages(history, mask, settings).findings
    assert finding.measured == mask.common().frame_starts(1024, 1024).size < 32
    assert finding.details['costliest_channel'] == 1
    assert finding.details['frames_without_it'] == 39
    assert finding.default_action == 'overlap'
    short = check_averages(history, None, Averaging(8192).filled(n, RATE))
    assert short.findings[0].default_action == 'shorten_frames'


def test_overlapped_frames_are_counted_beside_what_they_are_worth():
    history = synthetic(8.0, seed=1)
    n = history.ordinate.shape[1]
    settings = Averaging(1024, 0.5, 'hann').filled(n, RATE)
    quality, = masked_psds(history, None, settings).quality
    # Welch's count for a Hann window at half overlap: neighbors correlate by 1/6
    assert quality.frames == 31
    worth = 31 / (1 + 2 * (1 - 1 / 31) / 36)
    assert quality.equivalent_frames == pytest.approx(worth, rel=1e-3)
    assert 'worth 29.4 independent ones' in quality.describe()
    # 32 is a count of frames, as the standard counts blocks; the scatter is of the worth
    finding, = check_averages(history, None, settings).findings
    assert (finding.measured, finding.limit) == (31.0, 32.0)
    assert finding.details['equivalent_frames'] == pytest.approx(worth, rel=1e-3)
    assert 'worth 29.4 independent ones' in finding.effect
    deep = Averaging(1024, 0.875, 'hann').filled(4 * 1024, RATE)     # 25 frames, worth far fewer
    few, = check_averages(synthetic(2.0, seed=1), None, deep).findings
    assert few.measured == 25.0 and few.details['equivalent_frames'] < 10.0
    assert f'{100 / math.sqrt(few.details["equivalent_frames"]):.0f} % of itself' in few.effect


def test_the_noise_floor_marks_the_bands_that_are_not_clear_of_it():
    # signal to 400 Hz at 30 dB over a white floor, nothing above
    n = round(60 * RATE)
    rng = np.random.default_rng(3)
    floor = rng.standard_normal(n)
    sos = sps.butter(8, 400.0, fs=RATE, output='sos')
    signal = 31.6 * sps.sosfilt(sos, rng.standard_normal(n))
    signal[:round(20 * RATE)] = 0.0
    history = TimeHistory(np.arange(n) / RATE, signal + floor,
                          response_dof='1Z+', ordinate_dim='acceleration')
    found, bands = noise_floor(history, (0.0, 20.0), averaging=FRAMES)
    finding, = found
    assert finding.default_action == 'limit_band'
    # where the filter is 20 dB down, 30 dB over the floor is 10
    f, h = sps.sosfreqz(sos, 20000, fs=RATE)
    edge = f[np.argmax(np.abs(h) < 0.1)]
    low = min(a for a, _b in bands[0])
    assert low == pytest.approx(edge, abs=10.0)
    assert bands[0][-1][1] >= RATE / 2.0
    covered = sum(b - a for a, b in bands[0])
    assert covered == pytest.approx(1024.0 - edge, rel=0.03)
    # the same floor as a record of its own
    quiet = TimeHistory(np.arange(n) / RATE, floor, response_dof='1Z+',
                        ordinate_dim='acceleration')
    _found, other = noise_floor(history, quiet, TimeMask.empty(
        n, RATE).mark_times([(0.0, 20.0)]), FRAMES)
    assert min(a for a, _b in other[0]) == pytest.approx(edge, abs=10.0)
    # nothing clear of the floor anywhere rejects the channel
    found, _bands = noise_floor(quiet, (0.0, 20.0), averaging=FRAMES)
    assert found[0].default_action == 'reject_channel'


# ---- timing -------------------------------------------------------------


def late_pair(skew, seconds=20.0, seed=0, noise=0.05, drift=0.0):
    """Two recordings of one band-limited signal, the second `skew`
    samples late, made of tones so that any part of a sample is exact."""
    n = round(seconds * RATE)
    rng = np.random.default_rng(seed)
    k = np.arange(1, 400)
    f = 2.0 * k + rng.uniform(0, 1, k.size)
    phase = rng.uniform(0, 2 * np.pi, k.size)
    t = np.arange(n) / RATE
    moved = t - skew / RATE - drift * t
    a, b = np.zeros(n), np.zeros(n)
    for fi, p in zip(f, phase):
        a += np.sin(2 * np.pi * fi * t + p)
        b += np.sin(2 * np.pi * fi * moved + p)
    size = noise * a.std()
    return a + size * rng.standard_normal(n), b + size * rng.standard_normal(n)


@pytest.mark.parametrize('skew', [0.0, 0.3, -0.5, 7.25, -133.6])
def test_a_skew_is_read_to_a_small_part_of_a_sample(skew):
    a, b = late_pair(skew)
    read = estimate_skew(a, b, RATE)
    assert read.seconds * RATE == pytest.approx(skew, abs=0.01)
    assert abs(read.seconds * RATE - skew) < 5 * read.error * RATE
    assert read.match > 0.9
    assert not abs(read.drift) > 5 * read.drift_error
    # a channel wired backward is still the same signal
    flipped = estimate_skew(a, -b, RATE)
    assert flipped.seconds == pytest.approx(read.seconds, abs=1e-9)


def test_a_skew_is_between_the_clocks_and_reads_around_gaps():
    a, b = late_pair(4.0)
    valid = np.ones(a.size, dtype=bool)
    valid[9000:9500] = False
    b[9000:9500] = 1e5
    read = estimate_skew(a[300:], b, RATE, second_valid=valid,
                         first_start=300 / RATE)
    assert read.seconds * RATE == pytest.approx(4.0, abs=0.01)


def test_a_shared_event():
    t = np.arange(round(4 * RATE)) / RATE
    def pulse(at):
        return np.exp(-((t - at) / 0.004) ** 2) * np.sin(900 * (t - at))
    a, b = pulse(2.0), 0.4 * pulse(2.0 + 5.4 / RATE)
    read = estimate_skew(a, b, RATE, event=(1.9, 2.1))
    assert read.seconds * RATE == pytest.approx(5.4, abs=0.02)
    assert math.isnan(read.error)
    with pytest.raises(ValueError, match='correlates'):
        estimate_skew(a, np.random.default_rng(0).standard_normal(t.size),
                      RATE, event=(1.9, 2.1))
    with pytest.raises(ValueError, match='not inside'):
        estimate_skew(a, b, RATE, event=(3.9, 4.1))


def test_channels_that_share_nothing_are_refused():
    rows = synthetic(channels=2).ordinate
    with pytest.raises(ValueError, match='do not share a signal'):
        estimate_skew(rows[0], rows[1], RATE)


def two_records(a, b):
    return [TimeHistory(np.arange(x.size) / RATE, x, response_dof=dof,
                        ordinate_dim='acceleration')
            for x, dof in ((a, '1Z+'), (b, '2Z+'))]


def test_timing_is_reported_as_phase_at_the_top_frequency():
    records = two_records(*late_pair(0.25))
    pair = SharedSignal((0, 0), (1, 0))
    finding, = check_timing(records, [pair], top_frequency=500.0)
    # 360 x 500 Hz x a quarter of 1/2048 s is 21.97 degrees
    assert finding.measured == pytest.approx(21.97, abs=0.9)
    assert finding.details['skew_seconds'] == pytest.approx(0.25 / RATE, rel=0.04)
    assert (finding.record, finding.default_action) == (1, 'align')
    assert not finding.person_only
    # 5 degrees is where 360 f tau says
    assert finding.bands[0][0] == pytest.approx(113.8, rel=0.05)
    assert check_timing(records, [pair], top_frequency=100.0) == []


def test_a_skew_read_from_the_responses_carries_its_warning():
    records = two_records(*late_pair(0.0))
    finding, = check_timing(records, [SharedSignal((0, 0), (1, 0),
                                                   responses=True)])
    assert finding.person_only
    assert finding.default_action == 'review'
    assert 'align' in finding.actions
    assert 'real delay through the structure' in finding.effect


def test_a_drifting_clock_is_not_put_right_by_a_shift():
    # 5 parts in a million over 60 s is 0.3 ms: 54 degrees at 500 Hz
    records = two_records(*late_pair(0.0, seconds=60.0, drift=5e-6))
    found = {each.kind: each for each in check_timing(
        records, [SharedSignal((0, 0), (1, 0))], top_frequency=500.0)}
    finding = found['drift']
    assert finding.default_action == 'drop_cross_terms' and 'align' not in finding.actions
    assert finding.details['drift'] == pytest.approx(5e-6, rel=0.05)
    assert finding.measured == pytest.approx(0.3, rel=0.05) and finding.unit == 'ms'
    assert 'No one shift' in finding.effect and 'independent' in finding.effect
    # what a shift can take out, the mean, is offered apart
    assert found['skew'].default_action == 'align'
    assert 'drifts' not in found['skew'].details['facts']


def test_timing_that_cannot_be_read_is_not_a_pass():
    a, _b = late_pair(0.0)
    records = two_records(a, np.random.default_rng(9).standard_normal(a.size))
    finding, = check_timing(records, [SharedSignal((0, 0), (1, 0))])
    assert finding.kind == 'not_checked'
    # it is the pair that tells nothing, and no channel is at fault
    assert finding.actions == ('name_another_pair', 'keep')
    assert 'Name another pair' in finding.effect


# ---- repairs ------------------------------------------------------------


def test_a_gap_is_left_unless_asked_and_a_short_one_filled():
    x = np.arange(100.0)
    x[20:23], x[50:60] = np.nan, np.nan
    left = fill_gap(x)
    assert left.repair.samples == 0
    assert not left.valid[20:23].any()
    np.testing.assert_array_equal(fill_gap(x, pyroshock=True).valid, left.valid)
    with pytest.raises(ValueError, match='no gap in a pyroshock'):
        fill_gap(x, method='linear', pyroshock=True)
    out = fill_gap(x, method='linear')
    np.testing.assert_allclose(out.values[20:23], [20, 21, 22])
    assert out.valid[20:23].all()
    assert not out.valid[50:60].any()                # too long to draw across
    assert out.repair.runs == ((20, 23),)
    assert out.repair.samples == 3


def test_a_spike_is_replaced_and_nothing_else_is_touched():
    x = np.sin(np.arange(200) / 30.0)
    spiked = x.copy()
    spiked[80] += 50.0
    out = replace_spikes(spiked, [(80, 81)])
    np.testing.assert_allclose(out.values, x, atol=1e-3)
    assert np.flatnonzero(out.values != spiked).tolist() == [80]
    assert out.repair.runs == ((80, 81),)
    assert out.repair.largest_change == pytest.approx(50.0, abs=1e-3)
    assert replace_spikes(spiked, [(80, 81)], widen=2).repair.runs == ((78, 83),)
    with pytest.raises(ValueError, match='end of the record'):
        replace_spikes(spiked, [(0, 3)])
    with pytest.raises(ValueError, match='no spike in a pyroshock'):
        replace_spikes(spiked, [(80, 81)], pyroshock=True)


def test_mean_and_trend():
    t = np.linspace(-1, 1, 1000)
    x = 3.0 + 2.0 * t - t ** 3
    valid = np.ones(1000, dtype=bool)
    valid[100:200] = False
    bad = np.where(valid, x, 1e9)
    np.testing.assert_allclose(
        remove_trend(bad, valid, order=3).values[valid], 0.0, atol=1e-9)
    mean = remove_trend(x)
    assert mean.repair.kind == 'remove_mean'
    assert mean.repair.settings['mean'] == pytest.approx(x.mean())
    with pytest.raises(ValueError, match='order 0 to 3'):
        remove_trend(x, order=4)


def test_a_high_pass_takes_out_drift_and_keeps_the_band_through_a_gap():
    n = round(40 * RATE)
    t = np.arange(n) / RATE
    band = np.sin(2 * np.pi * 20.0 * t)
    x = band + 5.0 * np.sin(2 * np.pi * 0.02 * t) + 3.0
    x[30000:30050] = np.nan
    out = high_pass(x, RATE)
    assert out.repair.settings['corner'] == pytest.approx(0.25)
    assert not out.valid[30000:30050].any()
    middle = out.valid & (t > 8) & (t < 32)
    # a fourth-order design run both ways is 1e-7 at a twelfth of its
    # corner; what is left is the line drawn across the gap
    np.testing.assert_allclose(out.values[middle], band[middle], atol=0.03)


@pytest.mark.parametrize('skew', [0.4, 12.75, -3.5, 6.0])
def test_alignment_undoes_a_skew(skew):
    a, b = late_pair(skew, noise=0.0)
    out = align(b, skew / RATE, RATE)
    assert out.valid.sum() > a.size - 90
    # tones to 800 Hz, 78 % of the Nyquist frequency
    np.testing.assert_allclose(out.values[out.valid], a[out.valid],
                               atol=2e-3 * a.std())
    assert np.isnan(out.values[~out.valid]).all()


def test_alignment_keeps_a_gap_from_spreading_into_good_samples():
    a, b = late_pair(0.5, noise=0.0)
    valid = np.ones(b.size, dtype=bool)
    valid[5000:5010] = False
    b[5000:5010] = 1e9
    out = align(b, 0.5 / RATE, RATE, valid)
    np.testing.assert_allclose(out.values[out.valid], a[out.valid],
                               atol=2e-3 * a.std())
    assert not out.valid[4970:5040].all()


def test_a_repair_is_put_in_and_carried_to_the_spectrum():
    history = synthetic(20.0, channels=2, seed=3,
                        faults={1: Faults(spikes=((20000, 30.0),))})
    n = history.ordinate.shape[1]
    _found, mask = check_spikes(history)
    spikes = runs(mask, 'spike', 1)
    before = history.ordinate.copy()
    fixed, clean, repair = with_repair(
        history, mask, 1, replace_spikes(history.ordinate[1], spikes))
    np.testing.assert_array_equal(history.ordinate, before)
    assert clean.valid.all()
    out = masked_psds(fixed, clean, FRAMES.filled(n, RATE), repairs=[repair])
    assert out.quality[0].repairs == ()
    said, = out.quality[1].repairs
    assert said['runs'] == [[20000, 20001]]
    assert said['channel'] == history.record_label(1)
    assert '1 repair' in out.quality[1].describe()


def test_a_repair_that_loses_samples_masks_them():
    a, b = late_pair(4.0)
    history = two_records(a, b)[1]
    fixed, mask, _repair = with_repair(history, None, 0,
                                       align(b, 4.0 / RATE, RATE))
    assert runs(mask, 'gap') == [(b.size - 4, b.size)]
    assert np.isnan(fixed.ordinate[0, -4:]).all()


def _marked_channel():
    """One channel masked for every reason, at stated samples, with the
    values gone where a gap and a missing value are."""
    history = synthetic(seconds=4.0, channels=2, seed=41)
    row = history.ordinate[0]
    row[1000:1003] = row[2000:2002] = np.nan
    mask = TimeMask.empty(row.size, RATE, 2)
    for reason, run in (('gap', (1000, 1003)), ('missing', (2000, 2002)),
                        ('clipped', (3000, 3003)), ('flat', (4000, 4020)),
                        ('spike', (5000, 5001)), ('user', (6000, 6500))):
        mask = mask.mark_runs([run], reason, 0)
    return history, mask


def _left(before, after):
    """The reasons that lost a mark, and those that gained one."""
    names = ('gap', 'missing', 'flat', 'clipped', 'spike', 'user')
    return ({r for r in names if set(runs(before, r)) - set(runs(after, r))},
            {r for r in names if set(runs(after, r)) - set(runs(before, r))})


@pytest.mark.parametrize('told', [True, False])
def test_a_filled_gap_clears_only_its_own_marks(told):
    """Whether or not the repair was told which samples are data."""
    history, mask = _marked_channel()
    filled = fill_gap(history.ordinate[0], mask.valid[0] if told else None,
                      method='linear')
    _out, after, repair = with_repair(history, mask, 0, filled)
    assert _left(mask, after) == ({'gap', 'missing'}, set())
    assert repair.cleared == {'gap': ((1000, 1003),),
                              'missing': ((2000, 2002),)}
    assert repair.marked == {}
    np.testing.assert_array_equal(after.codes[1], mask.codes[1])


def test_a_replaced_spike_clears_only_itself():
    history, mask = _marked_channel()
    # inside the stretch a person marked, too: that mark stands
    both = mask.mark_runs([(6100, 6101)], 'spike', 0)
    done = replace_spikes(history.ordinate[0], [(5000, 5001), (6100, 6101)])
    _out, after, repair = with_repair(history, both, 0, done)
    assert _left(both, after) == ({'spike'}, set())
    assert repair.cleared == {'spike': ((5000, 5001), (6100, 6101))}
    assert after.valid[0, 5000] and not after.valid[0, 6100]
    json.dumps(repair.as_dict(), allow_nan=False)


def test_a_repair_of_the_whole_channel_clears_nothing():
    history, mask = _marked_channel()
    x = np.nan_to_num(history.ordinate[0])
    for done in (remove_trend(x), high_pass(x, RATE, corner=5.0),
                 fill_gap(x)):
        _out, after, repair = with_repair(history, mask, 0, done)
        np.testing.assert_array_equal(after.codes, mask.codes)
        assert repair.cleared == {} and repair.marked == {}


@pytest.mark.parametrize('late', [3.0, -3.0, 3.4])
def test_alignment_moves_the_marks_with_the_samples(late):
    history, mask = _marked_channel()
    done = align(history.ordinate[0], late / RATE, RATE)
    out, after, repair = with_repair(history, mask, 0, done)
    whole, reach = round(late), 32 if late % 1 else 0
    assert runs(after, 'clipped') == [(3000 - whole - reach,
                                       3003 - whole + reach)]
    assert runs(after, 'user') == [(6000 - whole - reach,
                                    6500 - whole + reach)]
    # what is valid after holds a number, and the record's end does not
    assert np.isfinite(out.ordinate[0][after.valid[0]]).all()
    assert not after.valid[0, -1 if late > 0 else 0]
    assert repair.marked['user'] and repair.marked['gap']


def test_a_missing_sample_in_a_mask_is_not_reported_twice():
    history = synthetic(faults={0: Faults(missing=((100, 103),))})
    mask = TimeMask.empty(history.ordinate.size, RATE).mark_runs(
        [(100, 103)], 'gap')
    assert check_missing(history, mask).findings == []
    assert kinds(check_missing(history).findings) == ['missing']


def test_the_averaging_given_is_not_changed_by_a_gap():
    # the same settings read a gapped record and a whole one
    history = synthetic(10.0)
    settings = replace(FRAMES, frames=4)
    out = masked_psds(history, None, settings)
    assert out.quality[0].frames == 4
