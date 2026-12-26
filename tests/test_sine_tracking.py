"""A sweep read through a tracking filter and a detector.

The readings a controller takes of a swept tone, held to closed forms
on synthetic records: a clean sweep, the same with a third harmonic
riding it (a clipped drive's signature), and the same under broadband
noise. A pure sine's peak, its RMS times root two and its mean
absolute value times pi/2 are all its amplitude; a harmonic in phase
adds its own amplitude to the peak and its power to the RMS; white
noise adds its variance to the mean square. The filter sees none of
it — and pays in time, which the step tests pin.
"""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.data import TimeHistory
from hertzforge.core.sine import LOG, SineSweepSpecification, SineTone, find_environment
from hertzforge.core.sine_tracking import (
    SineTracking,
    track_sine,
)

RATE = 16384.0

#: where the tone's sweep begins in the record: after a quiet lead-in,
#: as a controller's recording starts before its sweep does
ONSET = 0.5

AMPLITUDE = 3.0          # m/s**2

HARMONIC = 0.3           # of the amplitude, at three times the drive

NOISE = 0.3              # standard deviation, of the amplitude

DOF = '101Z+'


def _tone():
    # 20 to 320 Hz at 60 oct/min: four octaves in four seconds, and the
    # top of it under a fiftieth of the sample rate, where a sampled
    # peak reads within 0.2 % of the true one
    return SineTone('Sine Tone 1', ONSET, [20.0, 320.0],
                    [[AMPLITUDE], [AMPLITUDE]], [LOG], [60.0])


@pytest.fixture(scope='module')
def spec():
    return SineSweepSpecification([_tone()], [DOF], ordinate_unit='m/s**2')


def _record(content='clean', seed=0):
    tone = _tone()
    t = np.arange(int((ONSET + tone.duration() + 0.25) * RATE)) / RATE
    local = np.clip(t - ONSET, 0.0, None)
    inside = (t >= ONSET) & (local <= tone.duration())
    phase = tone.phase_at(local)
    wave = np.cos(phase)
    if content == 'harmonic':
        wave = wave + HARMONIC * np.cos(3.0 * phase)
    x = np.where(inside, AMPLITUDE * wave, 0.0)
    if content == 'noise':
        x = x + AMPLITUDE * NOISE * np.random.default_rng(seed).standard_normal(len(t))
    return TimeHistory(t, x[None], response_dof=[DOF],
                       ordinate_dim=['acceleration'])


@pytest.fixture(scope='module')
def clean():
    return _record('clean')


@pytest.fixture(scope='module')
def harmonic():
    return _record('harmonic')


@pytest.fixture(scope='module')
def noisy():
    return _record('noise')


def _read(level):
    """A level's readings on its one channel, as amplitudes."""
    return np.abs(level.ordinate[0])


FILTERED = [SineTracking(proportional=0.5), SineTracking(proportional=0.1),
            SineTracking(fixed=10.0)]


def test_a_band_is_proportional_or_fixed_never_both():
    with pytest.raises(ValueError, match='not both'):
        SineTracking(proportional=0.5, fixed=10.0)
    assert SineTracking(proportional=0.5).kind == 'proportional'
    assert SineTracking(fixed=10.0).kind == 'fixed'
    assert SineTracking(detector='peak').kind == 'unfiltered'


def test_the_filters_own_output_needs_a_filter():
    with pytest.raises(ValueError, match='needs a filter'):
        SineTracking()
    with pytest.raises(ValueError, match='not a detector'):
        SineTracking(detector='quasi-peak', proportional=0.5)


def test_a_proportional_band_must_stay_about_the_drive():
    """Half of a band twice the drive reaches zero frequency: past
    that it is not about the drive anywhere."""
    with pytest.raises(ValueError, match='between zero and two'):
        SineTracking(proportional=2.0)
    with pytest.raises(ValueError, match='between zero and two'):
        SineTracking(proportional=0.0)
    with pytest.raises(ValueError, match='wider than zero'):
        SineTracking(fixed=-5.0)


def test_the_band_and_its_settling_follow_the_drive():
    proportional = SineTracking(proportional=0.5)
    assert proportional.bandwidth(200.0) == pytest.approx(100.0)
    assert proportional.settling(200.0) == pytest.approx(0.01)
    fixed = SineTracking(fixed=10.0)
    assert np.allclose(fixed.bandwidth([20.0, 300.0]), 10.0)
    with pytest.raises(ValueError, match='no band'):
        SineTracking(detector='rms').bandwidth(100.0)


def test_a_reading_names_itself():
    assert SineTracking(detector='peak').describe() == 'peak, unfiltered'
    assert SineTracking(proportional=0.5).describe() == \
        'filter output, 50 % proportional'
    assert SineTracking(fixed=10.0, detector='rms').describe() == \
        'rms as peak, 10 Hz fixed'
    assert SineTracking(proportional=0.07, detector='mean').describe() == \
        'mean as peak, 7 % proportional'


def test_every_reading_of_a_clean_tone_is_its_amplitude(clean, spec):
    """Every detector is exact for a pure sine, filtered or not —
    which is why the differences on a real record are worth seeing."""
    settings = FILTERED + [SineTracking(detector=d)
                           for d in ('peak', 'rms', 'mean')]
    for setting, level in zip(settings, track_sine(clean, spec, settings,
                                                   onset=ONSET)):
        read = _read(level)
        assert np.max(np.abs(read / AMPLITUDE - 1.0)) < 0.015, \
            setting.describe()
        assert np.median(read) == pytest.approx(AMPLITUDE, rel=1e-3), \
            setting.describe()


def test_the_filtered_level_recovers_the_tone_within_one_percent(clean,
                                                                  spec):
    """Fixed and proportional both: every line within 1 % of the
    amplitude the record was made with, from the first line to the
    last."""
    for setting, level in zip(FILTERED, track_sine(clean, spec, FILTERED,
                                                   onset=ONSET)):
        assert np.max(np.abs(_read(level) / AMPLITUDE - 1.0)) < 0.01, \
            setting.describe()


def test_the_onset_is_found_when_not_given(clean, spec):
    level, = track_sine(clean, spec, SineTracking(proportional=0.5))
    assert level.onset == pytest.approx(ONSET, abs=2.0 / RATE)
    assert np.median(_read(level)) == pytest.approx(AMPLITUDE, rel=1e-3)


def test_an_unfiltered_peak_counts_the_harmonic(harmonic, spec):
    """A third harmonic in phase with its tone peaks with it, so the
    unfiltered peak reads the sum of their amplitudes."""
    level, = track_sine(harmonic, spec, SineTracking(detector='peak'),
                        onset=ONSET)
    assert np.median(_read(level)) == pytest.approx(
        AMPLITUDE * (1.0 + HARMONIC), rel=0.005)


def test_an_unfiltered_rms_counts_the_harmonics_power(harmonic, spec):
    level, = track_sine(harmonic, spec, SineTracking(detector='rms'),
                        onset=ONSET)
    assert np.median(_read(level)) == pytest.approx(
        AMPLITUDE * np.sqrt(1.0 + HARMONIC ** 2), rel=0.005)


def test_the_filtered_level_does_not_see_the_harmonic(harmonic, spec):
    for setting, level in zip(FILTERED, track_sine(harmonic, spec, FILTERED,
                                                   onset=ONSET)):
        assert np.max(np.abs(_read(level) / AMPLITUDE - 1.0)) < 0.01, \
            setting.describe()


def test_a_detector_after_the_filter_does_not_see_it_either(harmonic, spec):
    """The filter is what rejects the harmonic, not the detector: a
    peak read after the band is the tone's peak."""
    filtered, raw = track_sine(
        harmonic, spec, [SineTracking(proportional=0.5, detector='peak'),
                         SineTracking(detector='peak')], onset=ONSET)
    assert np.median(_read(filtered)) == pytest.approx(AMPLITUDE, rel=0.005)
    assert np.median(_read(raw)) > 1.25 * AMPLITUDE


def test_an_unfiltered_rms_counts_the_noise_power(noisy, spec):
    """The mean square of tone plus white noise is A**2/2 + sigma**2,
    so the RMS as peak reads A * sqrt(1 + 2 (sigma/A)**2)."""
    level, = track_sine(noisy, spec, SineTracking(detector='rms'),
                        onset=ONSET)
    assert np.median(_read(level)) == pytest.approx(
        AMPLITUDE * np.sqrt(1.0 + 2.0 * NOISE ** 2), rel=0.01)


def test_the_narrow_band_rejects_the_noise(noisy, spec):
    """The noise a band lets through is its share of the whole: a
    tenth of the drive at a few hundred Hz is a few hundredths of the
    noise. The filtered level sits on the tone; the unfiltered peak
    does not."""
    narrow, raw = track_sine(
        noisy, spec, [SineTracking(proportional=0.1),
                      SineTracking(detector='peak')], onset=ONSET)
    assert np.median(_read(narrow)) == pytest.approx(AMPLITUDE, rel=0.005)
    assert np.percentile(np.abs(_read(narrow) / AMPLITUDE - 1.0), 95) < 0.03
    assert np.median(_read(raw)) > 1.4 * AMPLITUDE


@pytest.fixture(scope='module')
def stepped():
    """A linear sweep whose level doubles two seconds in: 50 to 450 Hz
    at 100 Hz/s, so the step lands at 250 Hz."""
    tone = SineTone('Sine Tone 1', 0.0, [50.0, 450.0], [[1.0], [1.0]],
                    [0], [100.0])
    t = np.arange(int(tone.duration() * 8192.0) + 1) / 8192.0
    x = np.where(t < 2.0, 1.0, 2.0) * np.cos(tone.phase_at(t))
    history = TimeHistory(t, x[None], response_dof=[DOF],
                          ordinate_dim=['acceleration'])
    return history, SineSweepSpecification([tone], [DOF])


def _half_way(level):
    """Seconds after the step at which the reading first reaches half
    of it."""
    after = (level.seconds > 2.0) & (_read(level) >= 1.5)
    return float(level.seconds[np.flatnonzero(after)[0]] - 2.0)


def test_a_narrow_band_follows_a_step_later(stepped):
    history, spec = stepped
    wide, narrow = track_sine(
        history, spec, [SineTracking(proportional=0.5),
                        SineTracking(proportional=0.1)],
        onset=0.0, lines=2000)
    assert _half_way(narrow) > 3.0 * _half_way(wide), \
        'a fifth of the band, several times the lag'


def test_the_lag_is_about_one_over_the_bandwidth(stepped):
    """The rule of thumb, held loosely: the fourth-order filter is half
    way at 0.9 of 1/B."""
    history, spec = stepped
    for setting in (SineTracking(proportional=0.1),
                    SineTracking(fixed=25.0)):
        level, = track_sine(history, spec, setting, onset=0.0, lines=2000)
        bandwidth = float(setting.bandwidth(250.0))
        assert _half_way(level) * bandwidth == pytest.approx(0.9, abs=0.15), \
            setting.describe()


def test_an_unfiltered_reading_follows_within_its_cycle(stepped):
    history, spec = stepped
    level, = track_sine(history, spec, SineTracking(detector='peak'),
                        onset=0.0, lines=2000)
    assert _half_way(level) < 1.5 / 250.0


def test_the_levels_carry_units_tone_and_reading(clean, spec):
    settings = [SineTracking(detector='peak'), SineTracking(fixed=10.0)]
    levels = track_sine(clean, spec, settings, onset=ONSET, lines=50)
    assert len(levels) == 2
    for setting, level in zip(settings, levels):
        assert level.ordinate_dim == ['acceleration']
        assert level.ordinate_unit == ['m/s**2']
        assert level.response_dof == [DOF]
        assert level.tone == 'Sine Tone 1'
        assert level.onset == ONSET
        assert level.comment == [f'Sine Tone 1 at {DOF}, {setting.describe()}']
        assert len(level.abscissa) == 50
        assert np.all(np.diff(level.abscissa) > 0), 'ascending in frequency'
        tone = spec.tone('Sine Tone 1')
        assert np.allclose(tone.frequency_at(level.seconds - ONSET),
                           level.abscissa), \
            'each line is stamped with the second it was read'


def test_a_descending_sweep_reads_ascending(spec):
    tone = SineTone('Down', 0.0, [300.0, 30.0], [[1.0], [1.0]], [0],
                    [-135.0])
    t = np.arange(int(tone.duration() * 8192.0) + 1) / 8192.0
    history = TimeHistory(t, np.cos(tone.phase_at(t))[None],
                          response_dof=[DOF], ordinate_dim=['acceleration'])
    level, = track_sine(history, SineSweepSpecification([tone], [DOF]),
                        SineTracking(proportional=0.5), onset=0.0)
    assert np.all(np.diff(level.abscissa) >= 0)
    assert np.all(np.diff(level.seconds) < 0), 'read late at the low end'
    assert np.max(np.abs(_read(level) - 1.0)) < 0.01


def test_a_named_channel_is_read_and_a_missing_one_refused(clean, spec):
    level, = track_sine(clean, spec, SineTracking(proportional=0.5),
                        onset=ONSET, channels=[DOF])
    assert level.response_dof == [DOF]
    with pytest.raises(ValueError, match='no record'):
        track_sine(clean, spec, SineTracking(proportional=0.5),
                   onset=ONSET, channels=['999X+'])


def test_the_bands_shape_is_three_db_down_at_its_edges():
    """The drive plus and minus half the bandwidth are the Butterworth's
    corners after demodulation: −3 dB, by definition."""
    for setting, drive in ((SineTracking(proportional=0.5), 100.0),
                           (SineTracking(proportional=0.1), 250.0),
                           (SineTracking(fixed=5.0), 300.0)):
        half = float(setting.bandwidth(drive)) / 2.0
        shape = setting.response(drive, [drive - half, drive, drive + half])
        assert shape == pytest.approx([-3.0103, 0.0, -3.0103], abs=1e-3), \
            setting.describe()


def test_the_shape_drawn_is_the_shape_the_band_passes():
    """The response is the band's own: a steady tone a given offset
    from the drive comes through `track_sine`'s filter at the level
    the shape reads there."""
    from hertzforge.core.sine_tracking import _band_passed

    rate = 8192.0
    t = np.arange(int(3.0 * rate)) / rate
    setting = SineTracking(fixed=50.0)
    for offset in (10.0, 25.0, 40.0):
        through = _band_passed(np.exp(2j * np.pi * offset * t),
                               np.full(len(t), 25.0), rate, setting.order,
                               0j)
        measured = 20.0 * np.log10(np.mean(np.abs(through[-2000:])))
        assert measured == pytest.approx(
            float(setting.response(100.0, 100.0 + offset)), abs=0.01)


def test_the_weight_is_the_bands_settling():
    """The impulse response integrates to one, and its running integral
    — the step response — is half way at 0.9 of one over the band and
    overshoots by about a tenth, the numbers the guide states."""
    for setting in (SineTracking(proportional=0.1), SineTracking(fixed=5.0)):
        width = float(setting.bandwidth(250.0))
        lags = np.linspace(0.0, 20.0 / width, 200001)
        step = np.cumsum(setting.weighting(250.0, lags)) * (lags[1] - lags[0])
        assert step[-1] == pytest.approx(1.0, abs=1e-4)
        half = lags[np.argmax(step >= 0.5)] * width
        assert half == pytest.approx(0.9, abs=0.01), setting.describe()
        assert step.max() == pytest.approx(1.108, abs=0.005)
    assert SineTracking(fixed=5.0).weighting(250.0, -0.1) == 0.0, \
        'the band cannot see ahead'


def test_the_waveform_is_read_through_the_same_band_as_the_levels(harmonic,
                                                                   spec):
    """One implementation: the waveform's output amplitude at the
    instants a level was read is that level."""
    from hertzforge.core.sine_tracking import track_waveform

    for setting in FILTERED:
        level, = track_sine(harmonic, spec, setting, onset=ONSET, lines=50)
        waveform = track_waveform(harmonic, spec, setting, onset=ONSET)
        at = np.searchsorted(waveform.time, level.seconds - 0.5 / RATE)
        assert np.allclose(waveform.level[at], _read(level), rtol=1e-12), \
            setting.describe()


def test_the_band_passes_the_tone_and_not_its_harmonic(harmonic, spec):
    """What comes through the band is the tone alone, sample by sample:
    the harmonic's 30 % is gone from the waveform, not only from the
    level."""
    from hertzforge.core.sine_tracking import track_waveform

    waveform = track_waveform(harmonic, spec,
                              SineTracking(proportional=0.5), onset=ONSET)
    tone = _tone()
    clean = AMPLITUDE * np.cos(tone.phase_at(waveform.time - ONSET))
    assert np.max(np.abs(waveform.passed - clean)) < 0.01 * AMPLITUDE
    raw = harmonic.ordinate[0, np.searchsorted(harmonic.abscissa,
                                               waveform.time[0]):]
    assert np.max(np.abs(raw[:len(clean)] - clean)) > 0.25 * AMPLITUDE
    assert waveform.unit == 'm/s**2' or waveform.unit is None
    assert (waveform.dof, waveform.dimension) == (DOF, 'acceleration')


def test_the_instant_a_drive_passes_a_frequency(clean, spec):
    """An octave a second from 20 Hz: 100 Hz is log2(5) seconds in."""
    from hertzforge.core.sine_tracking import track_waveform

    waveform = track_waveform(clean, spec, SineTracking(fixed=5.0),
                              onset=ONSET)
    assert waveform.instant(100.0) == pytest.approx(
        ONSET + np.log2(5.0), abs=1.0 / RATE)
    with pytest.raises(ValueError, match='never passes 1000 Hz'):
        waveform.instant(1000.0)


def test_a_waveform_needs_a_band(clean, spec):
    from hertzforge.core.sine_tracking import track_waveform

    with pytest.raises(ValueError, match='no band'):
        track_waveform(clean, spec, SineTracking(detector='peak'),
                       onset=ONSET)


@pytest.fixture(scope='module')
def dirty():
    """The guide's record: the tone, its third harmonic and broadband
    noise together."""
    record = _record('harmonic')
    noise = AMPLITUDE * 0.2 * np.random.default_rng(3).standard_normal(
        record.ordinate.shape[1])
    return TimeHistory(record.abscissa, record.ordinate + noise,
                       response_dof=[DOF], ordinate_dim=['acceleration'])


def _edges(view):
    """The corridor as drawn: (seconds, lower Hz, upper Hz)."""
    lower, upper = view.picture.corridor
    t, low = lower.getData()
    _t, high = upper.getData()
    return t, 10.0 ** low, 10.0 ** high


def test_rms_and_mean_are_exact_with_few_samples_a_cycle():
    """At a controller's sample rate a cycle near the top of the band
    is a few samples long. Read off the samples, RMS was 3.6 % off at
    10 samples a cycle and mean 9 % at 5.5, on a clean tone (found in
    review, 2026-10-05; the fixtures above run at 51). Read from the
    band-limited waveform over exactly the span, both are exact; the
    peak stays the peak of the samples, by design, and reads low."""
    rate, amplitude = 4096.0, 2.0
    tone = SineTone('Up', 0.5, [100.0, 800.0], [[amplitude]] * 2, [0],
                    [100.0])
    spec = SineSweepSpecification([tone], [DOF], ordinate_unit='m/s**2')
    t = np.arange(int(9.0 * rate)) / rate
    local = np.clip(t - 0.5, 0.0, None)
    inside = (t >= 0.5) & (local <= tone.duration())
    x = np.where(inside, amplitude * np.cos(tone.phase_at(local)), 0.0)
    history = TimeHistory(t, x[None], response_dof=[DOF],
                          ordinate_dim=['acceleration'])
    settings = [SineTracking(detector='rms', proportional=0.1),
                SineTracking(detector='mean', proportional=0.1),
                SineTracking(detector='rms'), SineTracking(detector='mean'),
                SineTracking(detector='peak')]
    levels = track_sine(history, spec, settings, onset=0.5)
    top = (levels[0].abscissa > 400.0) & (levels[0].abscissa < 780.0)
    error = [np.max(np.abs(np.abs(np.asarray(level.ordinate[0]))[top]
                           / amplitude - 1.0)) for level in levels]
    assert error[0] < 5e-4 and error[2] < 5e-4, f'rms {error[0]}, {error[2]}'
    assert error[1] < 1.5e-3 and error[3] < 1.5e-3, f'mean {error[1]}, {error[3]}'
    assert error[4] > 0.05, 'the peak still reads the samples, low up here'


def test_a_record_read_in_blocks_reads_as_it_does_whole(monkeypatch):
    from hertzforge.core import sine_tracking as st

    fs, seconds = 2048.0, 20.0
    spec = sn_sweep(10.0, 200.0, seconds)
    t = np.arange(int(fs * (seconds + 2.0))) / fs
    x = 3.0 * np.cos(spec.tones[0].phase_at(t - 1.0)) + 0.1 * np.sin(300.0 * t)
    history = TimeHistory(t, [x], response_dof=['1Z+'], ordinate_dim='acceleration')
    setting = SineTracking(proportional=0.3)
    whole, = track_sine(history, spec, setting, onset=1.0)
    direct = np.abs(st.track_waveform(history, spec, setting, onset=1.0).level)
    at = np.round((whole.seconds - 1.0) * fs).astype(int)
    assert np.abs(whole.ordinate[0]) == pytest.approx(direct[at], rel=1e-10)
    monkeypatch.setattr(st, 'BLOCK', 1000)
    blocks, = track_sine(history, spec, setting, onset=1.0)
    assert np.abs(blocks.ordinate) == pytest.approx(np.abs(whole.ordinate), rel=1e-10)
    # the search for the start, in pieces as whole, is that of the joint matched filter
    found = find_environment([x], 1.0 / fs, spec.tones)
    assert st.sweep_starts(x, 1.0 / fs, spec.tones[0])[0].onset == pytest.approx(found)
    monkeypatch.setattr(st, 'SEARCH', 3000)
    best = st.sweep_starts(x, 1.0 / fs, spec.tones[0])[0]
    assert best.onset == pytest.approx(found) and best.explained > 0.99


def sn_sweep(low, high, seconds):
    from hertzforge.core import sine_environment as sn

    return sn.sweep(sn.Profile(np.array([low, high]), np.ones(2)), ['1Z+'],
                    60.0 * np.log2(high / low) / seconds)


def test_what_tracking_holds_does_not_grow_with_the_record(monkeypatch):
    import tracemalloc

    from hertzforge.core import sine_tracking as st

    monkeypatch.setattr(st, 'BLOCK', 1 << 12)
    monkeypatch.setattr(st, 'SEARCH', 1 << 13)
    fs, peaks = 2048.0, []
    for seconds in (40.0, 320.0):
        spec = sn_sweep(10.0, 200.0, seconds)
        t = np.arange(int(fs * (seconds + 1.0))) / fs
        history = TimeHistory(t, [np.cos(spec.tones[0].phase_at(t - 0.5))],
                              response_dof=['1Z+'], ordinate_dim='acceleration')
        track_sine(history, spec, SineTracking(proportional=0.5), onset=0.5)   # imports
        tracemalloc.start()
        start = st.sweep_starts(history.ordinate[0], 1.0 / fs, spec.tones[0])[0].onset
        track_sine(history, spec, SineTracking(proportional=0.5), onset=start, skip_gaps=True)
        peaks.append(tracemalloc.get_traced_memory()[1])
        tracemalloc.stop()
    # a time of the longer record alone is 5 MB
    assert peaks[1] < 1.5 * peaks[0] + 2e5


def test_lines_on_samples_left_out_are_left_out_and_the_others_are_right():
    fs, seconds = 2048.0, 30.0
    spec = sn_sweep(10.0, 200.0, seconds)
    t = np.arange(int(fs * (seconds + 2.0))) / fs
    x = 5.0 * np.cos(spec.tones[0].phase_at(t - 1.0))
    setting = SineTracking(proportional=0.5)
    for first, last in ((12.0, 12.5), (1.0, 1.02), (20.0, 20.0004)):
        lost = x.copy()
        lost[(t >= first) & (t < last)] = np.nan
        level, = track_sine(TimeHistory(t, [lost], response_dof=['1Z+'],
                                        ordinate_dim='acceleration'), spec, setting, onset=1.0,
                            skip_gaps=True)
        a = np.abs(level.ordinate[0])
        gone = np.isnan(a)
        assert np.max(np.abs(a[~gone] / 5.0 - 1.0)) < 0.03
        assert gone.any() == (last - first > 0.01) and gone.mean() < 0.25
