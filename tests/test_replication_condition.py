"""A field record made into a replication reference: the segment, the
conditioning and what it says it changed, the station's limits, and
several controls on one time base.

Pinned against signals whose answer is known: a sine of amplitude A at
frequency f moves the table A/(2 pi f)^2; an added signal's spectrum sums
to its mean square; a record built with gaps where they are looked for.
"""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import replication_condition as rc
from hertzforge.core.data import SIM, TimeHistory, TransientSpecification
from hertzforge.core.filters import integrate

RATE = 1024.0


def record(rows, rate=RATE, start=0.0, dofs=None, dim='acceleration'):
    rows = np.atleast_2d(rows)
    return TimeHistory(start + np.arange(rows.shape[1]) / rate, rows,
                       response_dof=dofs or [f'{k + 1}Z+' for k in range(len(rows))],
                       ordinate_dim=[dim] * len(rows))


def noise(samples, seed=0):
    return np.random.default_rng(seed).standard_normal(samples)


# ---- segments --------------------------------------------------------------

def test_a_gap_is_never_bridged():
    x = noise(8192)
    good = np.ones(8192, bool)
    good[2048:2050] = False                 # two bad samples are a gap
    x[5000] = np.nan                        # and so is one marked good
    found = rc.valid_segments(record(x), good, 0.5)
    assert [(s.first, s.stop) for s in found] == [(0, 2048), (2050, 5000), (5001, 8192)]
    assert found[1].start_s == 2050 / RATE
    # a length only a bridged run has finds nothing
    assert rc.valid_segments(record(x), good, 4.0) == []
    bridged = rc.SegmentSpan(0, 4096, 0.0, 4095 / RATE)
    with pytest.raises(ValueError, match='never bridged'):
        rc.rank_segments(record(x), [bridged], 'rms', valid=good)
    with pytest.raises(ValueError, match='never bridged'):
        rc.condition(record(x))


def test_a_gap_filled_with_zeros_is_refused_where_it_is_marked():
    """Zeros are numbers, so the samples alone do not show the gap."""
    x = noise(4096)
    x[2000:2010] = 0.0
    good = np.ones(4096, bool)
    good[2000:2010] = False
    assert rc.condition(record(x), remove_mean=True).steps
    for marks in (good, good[None]):
        with pytest.raises(ValueError, match='never bridged'):
            rc.condition(record(x), remove_mean=True, valid=marks)
    with pytest.raises(ValueError, match='never bridged'):
        rc.condition(record(x), trim=(1.0, 3.0), valid=good)
    # what is trimmed away is not crossed, to the sample
    for trim in ((0.0, 1999 / RATE), (2010 / RATE, 3.0)):
        kept = rc.condition(record(x), trim=trim, valid=good)
        assert len(kept.history.abscissa) > 1000
    with pytest.raises(ValueError, match='never bridged'):
        rc.condition(record(x), trim=(0.0, 2000 / RATE), valid=good)
    with pytest.raises(ValueError, match='true or false'):
        rc.condition(record(x), valid=good.astype(float))
    assert 'trusts its input' in ' '.join(rc.condition.__doc__.split())


def test_a_segment_is_good_on_every_channel_and_exactly_long_enough():
    good = np.ones((2, 1000), bool)
    good[0, 300] = good[1, 600] = False
    two = record([noise(1000), noise(1000, 1)])
    assert [(s.first, s.stop) for s in rc.valid_segments(two, good, 0.1)] \
        == [(0, 300), (301, 600), (601, 1000)]
    # 300 samples span 299 intervals
    assert len(rc.valid_segments(two, good, 299 / RATE)) == 2
    assert len(rc.valid_segments(two, good, 299.5 / RATE)) == 1
    with pytest.raises(ValueError, match='true or false'):
        rc.valid_segments(two, good.astype(float), 0.1)
    with pytest.raises(ValueError, match='shape'):
        rc.valid_segments(two, good[:, :10], 0.1)
    with pytest.raises(ValueError, match='positive time'):
        rc.valid_segments(two, good, 0.0)
    clock = np.arange(1000) / RATE
    clock[500:] += 1.0
    with pytest.raises(ValueError):
        rc.valid_segments(TimeHistory(clock, noise(1000)[None], '1Z+'), None, 0.1)


def three():
    """Three segments with a gap between: steady; quiet with one spike;
    loud, at another frequency, and offset the least."""
    t = np.arange(4096) / RATE
    tone, other = np.sin(2 * np.pi * 50 * t), np.sin(2 * np.pi * 200 * t)
    spike = 0.1 * tone
    spike[2000] = 9.0
    x = np.concatenate((tone + 20.0, [0], spike, [0], 2.0 * other))
    good = np.ones(len(x), bool)
    good[[4096, 8193]] = False
    return record(x), good


def test_the_ranking_follows_the_measure_and_gives_the_numbers():
    held, good = three()
    found = rc.valid_segments(held, good, 1.0)
    by_rms = rc.rank_segments(held, found, 'rms', valid=good)
    # the offset of the first does not win it
    assert [r.segment for r in by_rms.ranked] == [found[2], found[0], found[1]]
    assert by_rms.ranked[0].score == pytest.approx(np.sqrt(2.0), rel=1e-6)
    assert rc.rank_segments(held, found, 'peak', valid=good).best == found[1]
    fourth = rc.rank_segments(held, found, 'damage', valid=good,
                              damage=lambda x, rate: np.mean(x ** 4))
    assert fourth.best == found[0]          # the caller's function has the offset
    with pytest.raises(ValueError, match='goes with the damage'):
        rc.rank_segments(held, found, 'damage', valid=good)
    with pytest.raises(ValueError, match='zero or more'):
        rc.rank_segments(held, found, 'damage', valid=good,
                         damage=lambda x, rate: np.nan)
    with pytest.raises(ValueError, match='no segment'):
        rc.rank_segments(held, [], 'rms')
    with pytest.raises(ValueError, match='no motion'):
        rc.rank_segments(record(np.zeros(4096)), [found[0]], 'rms')


def test_the_segment_like_the_whole_record_is_first():
    x = noise(40960)
    x[20480:30720] *= 4.0
    held = record(x)
    cuts = [rc._span(held, a, a + 5120) for a in (0, 20480, 35840)]
    # the whole record is 13/4 + ... : a quarter at 16, the rest at 1, a
    # mean square of 4.75, 6.8 dB over the quiet parts and 5.3 under
    out = rc.rank_segments(held, cuts, 'spectrum')
    assert out.best == cuts[1]
    scores = {r.segment.first: r.score for r in out.ranked}
    assert scores[20480] == pytest.approx(5.3, abs=1.2)
    assert scores[0] == pytest.approx(6.8, abs=1.2)
    assert all(r.frames == 9 for r in out.ranked)


def test_channels_of_different_size_count_alike():
    a, b = noise(4096), noise(4096, 1)
    a[2049:] *= 1.5                         # the large channel, a little louder
    b[:2048] *= 3.0                         # the small one, three times
    good = np.ones(4096, bool)
    good[2048] = False
    held = record([1000.0 * a, 0.001 * b])
    found = rc.valid_segments(held, good, 1.0)
    out = rc.rank_segments(held, found, 'rms', valid=good)
    assert out.best == found[0]
    assert len(out.ranked[0].channels) == 2


# ---- conditioning ----------------------------------------------------------

def test_nothing_is_done_unless_it_is_asked():
    held = record(noise(4096) + 5.0)
    out = rc.condition(held)
    assert out.steps == ()
    np.testing.assert_array_equal(out.history.ordinate, held.ordinate)
    everything = rc.condition(held, trim=(0.5, 3.5), remove_mean=True, high_pass=5.0,
                              low_pass=300.0, taper_s=0.5, at_rest=True)
    assert everything.step('scale') is None
    scaled = rc.condition(held, scale=2.0)
    np.testing.assert_allclose(scaled.history.ordinate, 2 * held.ordinate)
    assert scaled.step('scale').settings == {'factor': 2.0}
    for factor in (0.0, -1.0, np.nan):
        with pytest.raises(ValueError, match='scale factor'):
            rc.condition(held, scale=factor)


@pytest.mark.parametrize('rate', [1024.0, 25600.0])
def test_the_motion_starts_and_ends_at_rest(rate):
    held = record([noise(int(8 * rate)) + 0.3, 50 * noise(int(8 * rate), 1)], rate)
    out = rc.condition(held, remove_mean=True, taper_s=0.5, at_rest=True)
    speed = integrate(out.history, None)
    travel = integrate(speed, None)
    # the compensation is solved to rounding: a billionth of the peak is
    # far above that and far below anything a table resolves
    for each in (speed.ordinate, travel.ordinate):
        peak = np.abs(each).max(axis=1)
        assert np.all(np.abs(each[:, -1]) < 1e-9 * peak)
        assert np.all(each[:, 0] == 0.0)
    assert np.all(np.abs(out.history.ordinate[:, [0, -1]]) < 1e-9)
    # without it the same record ends in motion
    loose = rc.condition(held, remove_mean=True, taper_s=0.5)
    speed = integrate(loose.history, None).ordinate
    assert np.all(np.abs(speed[:, -1]) > 1e-3 * np.abs(speed).max(axis=1))


def test_the_compensation_says_what_it_added():
    held = record(noise(8192))
    out = rc.condition(held, remove_mean=True, taper_s=0.5, at_rest=True)
    step = out.step('at_rest')
    a, b = step.settings['a'][0], step.settings['b'][0]
    u = np.arange(8192) / 8191
    np.testing.assert_allclose(
        step.added[0], -a * np.sin(np.pi * u) - b * np.sin(2 * np.pi * u), atol=1e-12)
    assert step.rms_added[0] == pytest.approx(np.sqrt((a * a + b * b) / 2), rel=1e-3)
    f, power = step.added_spectrum()
    assert power.sum() == pytest.approx(step.rms_added[0] ** 2, rel=1e-12)
    # a half and a whole cycle over eight seconds: under 1 Hz but for a
    # half cycle's leakage
    assert power[0, f < 1.0].sum() > 0.999 * power.sum()


def test_a_long_record_does_not_wander_from_its_taper():
    # two minutes of 10 Hz at 100 m/s^2 moves the table 25.3 mm, and the
    # rest correction leaves it 2.4 mm of walk; tapered after the
    # high-pass instead of before, it wanders 90 mm here
    t = np.arange(int(120 * RATE)) / RATE
    held = record(100 * np.sin(2 * np.pi * 10 * t))
    out = rc.condition(held, high_pass=3.0, taper_s=2.0, at_rest=True)
    travel = rc.peak_check(out.history).peaks[2]
    assert travel['quantity'] == 'displacement'
    assert travel['value'] == pytest.approx(100 / (20 * np.pi) ** 2, rel=0.10)


@pytest.mark.parametrize('samples', [1000, 1001])
def test_an_added_spectrum_sums_to_its_mean_square(samples):
    step = rc.condition(record(noise(samples)), taper_s=0.2).step('taper')
    _f, power = step.added_spectrum()
    assert power.sum() == pytest.approx(step.rms_added[0] ** 2, rel=1e-12)


def test_rest_is_refused_where_it_cannot_be_had():
    with pytest.raises(ValueError, match='taper its ends'):
        rc.condition(record(noise(1000)), at_rest=True)
    with pytest.raises(ValueError, match='not an acceleration'):
        rc.condition(record(noise(1000), dim='force'), taper_s=0.1, at_rest=True)
    # a short taper that a high-pass moves off zero again
    with pytest.raises(ValueError, match='over a longer time'):
        rc.condition(record(noise(20480)), taper_s=0.1, high_pass=5.0, at_rest=True)
    dead = rc.condition(record(np.zeros(1000)), taper_s=0.1, at_rest=True)
    assert not dead.history.ordinate.any()


def test_each_step_accounts_for_its_change():
    held = record([noise(8192) + 2.0, noise(8192, 1) - 1.0], start=10.0)
    out = rc.condition(held, trim=(11.0, 17.0), remove_mean=True, high_pass=5.0,
                       low_pass=200.0, taper_s=2.0, at_rest=True, scale=0.5)
    assert [s.name for s in out.steps] == ['trim', 'remove_mean', 'taper', 'filter',
                                           'at_rest', 'scale']
    first = out.step('trim')
    assert first.added is None and first.rms_added is None
    assert first.settings['samples_after'] == 6145
    cut = held.ordinate[:, 1024:7169]
    np.testing.assert_allclose(cut + sum(s.added for s in out.steps[1:]),
                               out.history.ordinate, atol=1e-12)
    np.testing.assert_allclose(out.step('remove_mean').settings['means'],
                               cut.mean(axis=1))
    assert out.history.abscissa[0] == 11.0
    assert set(out.steps[-1].as_dict()) == {'step', 'said', 'settings', 'rms_before',
                                            'rms_after', 'rms_added'}


@pytest.mark.parametrize('target', [512.0, 768.0, 1536.0, 4096.0])
def test_resampling_keeps_a_tone_and_stops_an_alias(target):
    t = np.arange(8192) / RATE
    # going down, a tone over the new Nyquist frequency; going up, one
    # clear of the old one, which the polyphase filter is cut off at
    high = 400 if target < RATE else 300
    held = record(3.0 + np.sin(2 * np.pi * 40 * t) + np.sin(2 * np.pi * high * t))
    out = rc.condition(held, resample_to=target)
    slow = out.history
    assert slow.sample_rate == pytest.approx(target)
    clock = slow.abscissa
    want = 3.0 + np.sin(2 * np.pi * 40 * clock)
    if target > RATE:
        want = want + np.sin(2 * np.pi * high * clock)
    middle = slice(len(clock) // 8, -len(clock) // 8)
    # the two filters' ripple, under one percent each, and what they
    # leave of a tone 4 percent over the new Nyquist frequency
    np.testing.assert_allclose(slow.ordinate[0, middle], want[middle], atol=0.02)
    step = out.step('resample')
    assert step.added is None
    assert ('low-pass at' in step.settings['filter']) == (target < RATE)


def test_time_compression_is_refused():
    held = record(noise(1000))
    with pytest.raises(ValueError, match='not compressed in time'):
        rc.condition(held, time_compression=2.0)
    with pytest.raises(ValueError, match='not compressed in time'):
        rc.replication_reference(held, min_duration=0.1, time_compression=0.5)
    with pytest.raises(ValueError, match='already'):
        rc.condition(held, resample_to=RATE)
    with pytest.raises(ValueError, match='half the record'):
        rc.condition(held, taper_s=0.6)


# ---- the station's limits --------------------------------------------------

def test_each_exceedance_is_a_finding():
    t = np.arange(20480) / RATE
    # ten hertz at 100 m/s^2: 1.59 m/s and 25.3 mm, about the middle
    held = rc.condition(record(100 * np.sin(2 * np.pi * 10 * t)), remove_mean=True,
                        high_pass=2.0, taper_s=2.0, at_rest=True).history
    out = rc.peak_check(held, acceleration=101.0, velocity=1.5, displacement=0.020)
    values = {p['quantity']: p['value'] for p in out.peaks}
    assert values['acceleration'] == pytest.approx(100.0, rel=0.01)
    assert values['velocity'] == pytest.approx(100 / (20 * np.pi), rel=0.01)
    assert values['displacement'] == pytest.approx(100 / (20 * np.pi) ** 2, rel=0.02)
    assert [f.kind for f in out.findings] == ['peak_velocity', 'peak_displacement']
    assert out.within is False
    for finding in out.findings:
        assert finding.measured > finding.limit
        assert finding.details['ratio'] == finding.measured / finding.limit
        assert (finding.default_action, finding.person_only) == ('review', True)
        assert 'high_pass' in finding.actions
        (start, stop), = finding.times
        assert start == stop
    assert [f.unit for f in out.findings] == ['m/s', 'm']


def test_a_limit_not_given_is_not_a_pass():
    held = record([np.sin(np.arange(1000)), 3 * np.sin(np.arange(1000))])
    none = rc.peak_check(held)
    assert none.within is None and none.judged == 0
    assert all(p['within'] is None for p in none.peaks)
    each = rc.peak_check(held, acceleration=[2.0, 2.0])
    assert [(f.channel, f.channel_name) for f in each.findings] == [(1, '2Z+')]
    assert rc.peak_check(held, acceleration=5.0).within is True
    with pytest.raises(ValueError, match='3 acceleration limits'):
        rc.peak_check(held, acceleration=[1.0, 2.0, 3.0])
    with pytest.raises(ValueError, match='positive'):
        rc.peak_check(held, velocity=0.0)
    with pytest.raises(ValueError, match='not an acceleration'):
        rc.peak_check(record(noise(100), dim='velocity'))


# ---- several controls ------------------------------------------------------

def test_several_records_share_one_time_base_and_one_segment():
    a, b = noise(8192), noise(8192, 1)
    one = record(a, dofs=['1Z+'])
    # the second starts a second later
    two = record(b, start=1.0, dofs=['2Z+'])
    two.source = SIM
    bad = np.ones(8192, bool)
    bad[4096] = False                       # at 4 s on the first
    out = rc.replication_reference([one, two], [bad, None], min_duration=2.0,
                                   measure='rms', limits={'acceleration': 100.0})
    spec = out.specification
    assert isinstance(spec, TransientSpecification)
    assert spec.response_dof == ['1Z+', '2Z+']
    assert spec.source == SIM
    assert len(out.ranking.ranked) == 2
    first, stop = out.segment.first, out.segment.stop
    np.testing.assert_array_equal(spec.abscissa, one.abscissa[1024 + first:1024 + stop])
    np.testing.assert_array_equal(spec.ordinate[0], a[1024 + first:1024 + stop])
    np.testing.assert_array_equal(spec.ordinate[1], b[first:stop])
    assert out.conditioned.step('scale') is None
    assert out.check.within is True
    chosen = rc.replication_reference([one, two], [bad, None], min_duration=1.0,
                                      segment=(1.5, 3.5))
    assert chosen.ranking is None
    assert chosen.specification.abscissa[[0, -1]].tolist() == [1.5, 3.5]
    with pytest.raises(ValueError, match='crosses a gap'):
        rc.replication_reference([one, two], [bad, None], min_duration=1.0,
                                 segment=(3.0, 5.0))
    with pytest.raises(ValueError, match='the longest is 3.99'):
        rc.replication_reference([one, two], [bad, None], min_duration=6.0)


def test_records_that_are_not_on_one_time_base_are_refused():
    one = record(noise(4096), dofs=['1Z+'])
    with pytest.raises(ValueError, match='of a sample interval'):
        rc.common_time_base([one, record(noise(4096), start=0.3 / RATE, dofs=['2Z+'])])
    with pytest.raises(ValueError, match='one rate first'):
        rc.common_time_base([one, record(noise(4096), rate=2048.0, dofs=['2Z+'])])
    # a clock 100 parts per million fast slips 0.4 of a sample by the end
    with pytest.raises(ValueError, match='of a sample interval'):
        rc.common_time_base([one, record(noise(4096), rate=RATE * 1.0001, dofs=['2Z+'])])
    with pytest.raises(ValueError, match='no stretch'):
        rc.common_time_base([one, record(noise(4096), start=10.0, dofs=['2Z+'])])
    with pytest.raises(ValueError, match='given twice'):
        rc.common_time_base([one, one])


def test_the_mimo_reference_set_takes_the_result_unchanged(tmp_path):
    from hertzforge.io.drive_convert import convert_reference, read_reference

    held = record([noise(8192), noise(8192, 1)])
    made = rc.replication_reference(held, min_duration=2.0, remove_mean=True,
                                    high_pass=5.0, taper_s=0.5, at_rest=True)
    out = convert_reference({'Reference': made.specification}, ['Z1', 'Z2'],
                            remove_mean=False, fix_ends=False, out=tmp_path / 'set')
    read = read_reference(out.folder)
    np.testing.assert_allclose(read.values.T, made.specification.ordinate, rtol=1e-12)
    assert read.rate_hz == RATE
