"""A field record made into a replication reference: the segment chosen,
the segment conditioned, and its motion checked against the station.

A replication test plays a waveform sample by sample, so its reference is
one unbroken stretch of a record. This module chooses that stretch, edits
it only as asked, says what each edit changed, and gives the result as
the target the replication tests take.

**The segment.** `valid_segments` lists the unbroken runs of good samples
of at least a given length. A gap is never bridged: a sample marked bad,
or one that is not a number, ends a run, and nothing is filled in. For
several channels a sample is good only where it is good on every one, so
a segment is common to them all. `rank_segments` orders the candidates by
a measure the caller chooses and returns every one with its number.

**The conditioning.** Each step is off until it is asked for, and
`condition` runs those asked in one order:

1. trim to a start and a stop (`truncate.truncate`);
2. remove each channel's mean;
3. taper both ends with a half-cosine (`replication_fit.taper`);
4. high-pass, low-pass or both (`filters.filtered`, a Butterworth run
   forward and back, so nothing moves in time);
5. resample, with the filter named in the step;
6. put the motion at rest at both ends;
7. scale.

The taper comes before the filters, as it does in `replication_fit`. A
taper leaves a small velocity behind at each end, which over a long
record is a long walk: tapered over half a second after a 3 Hz
high-pass, a 10 Hz tone of two minutes that should move the table 25 mm
wandered two meters. Tapered first, the high-pass takes that out. The
rest correction comes after everything that would undo it. Each step leaves a `Step`: its settings, each channel's
rms before and after, and, where the samples still line up, the signal
it added, with that signal's rms and spectrum.

**At rest.** The table must start and end a replicated record with no
acceleration, no velocity and no displacement. The method is the one
`io.drive_convert.fix_ends` puts a drive's ends at rest with:
c(t) = a sin(pi t / T) + b sin(2 pi t / T), T the record's length, is
subtracted, with a and b solved so that the record integrated twice from
rest by the trapezoid rule ends at zero velocity and zero displacement.
c is zero at both ends, so the acceleration there is what the steps
before left: the first and last sample must be within `ENDS_AT_REST` of
the peak from zero, and are set to zero. A high-pass moves a tapered end
off zero again by an amount that falls as about the square of the taper's
length; on white noise a taper of ten periods of the high-pass keeps it
inside that share, and a shorter one does where the record holds little
below the cutoff. Ends further off are refused, with the share they are
at.
What it adds is a half and a whole cycle over the record, at 1/(2T) and
1/T, far below the band of a record of any length; its rms and spectrum
are on the step. A large one says that the record holds an offset or a
drift a high-pass should have removed first.

**No scaling, no compression.** A replication runs the record as measured.
A scale factor is applied only when given, and is recorded. Time
compression is refused: it rests on a damage law for a steady random
level, and a waveform played faster is another waveform, at other
frequencies.

**The check.** `peak_check` integrates the record from rest, with no
high-pass of its own, and compares the peak acceleration, velocity and
displacement with limits the caller gives, the station's. Displacement is
from the starting position, one way. Each exceedance is a
`SpecifyFinding` (`core.specify_findings`).

**The reference set.** `replication_reference` does it all for the
controls of one test. A MIMO time waveform test reads a reference set
folder, which `io.drive_convert.convert_reference` writes from time
histories; so the result is one `TransientSpecification` with a record
per control on one time vector, which that function takes. The
conditioning is done by then, so it is called with ``remove_mean=False``
and ``fix_ends=False``.

References
----------
The half-cosine taper and the correction that puts a record at rest are
worked out above. The filters' own references are in `core.filters` and
those of the ranking measures in `core.fatigue` and `core.averaging`.

1. NASA-STD-7003A (2011), *Pyroshock Test Criteria*. A record integrated
   once or twice as the check of its offset and drift.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import ArrayLike

from .ranges import hertz, lasting
from .specify_findings import SpecifyFinding
from .wording import agreeing, count_of

if TYPE_CHECKING:                                    # pragma: no cover
    from .data import TimeHistory, TransientSpecification

#: what a candidate segment can be ranked by
MEASURES = ('rms', 'peak', 'damage', 'spectrum')

#: lines of the overall spectrum this far under its highest are left out
#: of a comparison of spectra, in dB: what is there is mostly noise and
#: leakage. The project's own, and the floor `replication_segments` uses
SPECTRUM_FLOOR_DB = 40.0

#: an end sample within this share of the record's peak is at rest: the
#: control service's own check (`io.drive_convert.ENDS_AT_REST`)
ENDS_AT_REST = 1e-3

#: records are on one time base when their samples coincide within this
#: share of a sample interval, the project's own: a hundredth of a sample
#: is 1.8 degrees of phase at the Nyquist frequency
ALIGNED = 0.01


# ---- choosing a segment --------------------------------------------------


@dataclass(frozen=True)
class SegmentSpan:
    """An unbroken stretch of a record: samples `first` up to but not
    including `stop`, which are at `start_s` and, for its last sample,
    `end_s` on the record's own clock."""

    first: int
    stop: int
    start_s: float
    end_s: float

    @property
    def samples(self) -> int:
        """How many samples it holds."""
        return self.stop - self.first

    @property
    def duration(self) -> float:
        """From its first sample to its last, in seconds."""
        return self.end_s - self.start_s


def _good(history: TimeHistory, valid: ArrayLike | None) -> np.ndarray:
    """Which samples are good on every channel, and are numbers."""
    count, samples = np.shape(history.ordinate)
    good = np.all(np.isfinite(history.ordinate), axis=0)
    if valid is None:
        return good
    marks = np.asarray(valid)
    if marks.dtype != np.bool_:
        raise ValueError('the validity marks are true or false, one per '
                         'sample')
    if marks.shape not in ((samples,), (count, samples)):
        raise ValueError(f'the validity marks have shape {marks.shape}; the '
                         f'record has {count_of(samples, "sample")} on '
                         f'{count_of(count, "channel")}')
    return good & (marks if marks.ndim == 1 else np.all(marks, axis=0))


def _runs(good: np.ndarray) -> list[tuple[int, int]]:
    edges = np.flatnonzero(np.diff(np.concatenate(([0], good.view(np.int8), [0]))))
    return [(int(a), int(b)) for a, b in edges.reshape(-1, 2)]


def _span(history: TimeHistory, first: int, stop: int) -> SegmentSpan:
    return SegmentSpan(first, stop, float(history.abscissa[first]),
                       float(history.abscissa[stop - 1]))


def valid_segments(history: TimeHistory, valid: ArrayLike | None,
                   min_duration: float) -> list[SegmentSpan]:
    """The unbroken runs of good samples lasting at least a given time.

    Parameters
    ----------
    history : TimeHistory
        The record, evenly sampled.
    valid : array of bool, or None
        True where a sample is good: one per sample, or a row per
        channel. A sample that is not a number is never good, whatever
        its mark. None marks every number good.
    min_duration : float
        The shortest run kept, in seconds from its first sample to its
        last.

    Returns
    -------
    list of SegmentSpan
        In time order; empty when no run is long enough.

    Raises
    ------
    ValueError
        For marks that are not boolean or do not fit the record, a length
        that is not positive, or uneven sampling (a jump in time is a gap
        the marks do not show).
    """
    rate = history.sample_rate
    shortest = float(min_duration)
    if not (np.isfinite(shortest) and shortest > 0.0):
        raise ValueError('the shortest segment is a positive time')
    return [_span(history, a, b) for a, b in _runs(_good(history, valid))
            if b - a > 1 and (b - a - 1) >= shortest * rate * (1.0 - 1e-9)]


@dataclass(frozen=True)
class RankedSegment:
    """A candidate and its numbers.

    Attributes:
        segment: The candidate.
        score: The number it is ranked by.
        channels: Each channel's own number, in the record's order: an
            rms or a peak in SI, the caller's damage, or a distance in dB.
        frames: How many frames its spectrum averaged, for 'spectrum'.
    """

    segment: SegmentSpan
    score: float
    channels: tuple[float, ...]
    frames: int | None = None


@dataclass(frozen=True)
class SegmentRanking:
    """Candidates in order, the best first.

    Attributes:
        measure: What they were ranked by (`MEASURES`).
        rule: In words, what the score is.
        ranked: The candidates.
    """

    measure: str
    rule: str
    ranked: tuple[RankedSegment, ...]

    @property
    def best(self) -> SegmentSpan:
        """The first candidate."""
        return self.ranked[0].segment


def rank_segments(history: TimeHistory, segments: Sequence[SegmentSpan],
                  measure: str, *, valid: ArrayLike | None = None,
                  damage: Callable[[np.ndarray, float], float] | None = None,
                  frame_length: int | None = None) -> SegmentRanking:
    """Order candidate segments by a measure, and give the numbers.

    'rms' and 'peak' (the largest magnitude) are taken about each
    segment's own mean, so an offset does not win; 'damage' is the
    caller's function of one channel's samples and the sample rate. The
    highest is first. With several channels each channel's number is
    divided by its largest among the candidates, and the score is the
    average of those shares, so channels of different size or quantity
    count alike.

    'spectrum' puts first the segment most like the whole record: the rms
    over frequency of the difference in decibels between the segment's
    PSD and the PSD averaged over every good frame, on lines within
    `SPECTRUM_FLOOR_DB` of the latter's highest, and the rms of that over
    the channels. The estimate's own scatter is in it, about 4.3/sqrt(n)
    dB for n independent frames, so a short segment reads further away
    than a long one of the same motion; each candidate's frames are given.

    Both ways of combining channels are the project's own.

    Parameters
    ----------
    history : TimeHistory
        The record.
    segments : sequence of SegmentSpan
        The candidates: those of `valid_segments`, or shorter stretches
        inside them.
    measure : str
        One of `MEASURES`.
    valid : array of bool, optional
        The marks `valid_segments` was given; a candidate that crosses a
        bad sample is refused.
    damage : callable, optional
        ``damage(samples, sample_rate)``, zero or more, for 'damage'.
    frame_length : int, optional
        The frame of the spectra, in samples, for 'spectrum': by default
        about a second (`detect.frame_length_for`), or less where the
        shortest candidate is shorter.

    Returns
    -------
    SegmentRanking

    Raises
    ------
    ValueError
        For no candidates, one outside the record or across a gap, an
        unknown measure, `damage` missing or given for another measure,
        a damage that is negative or not a number, a frame longer than a
        candidate, or a channel with no motion in any candidate.
    """
    if measure not in MEASURES:
        raise ValueError(f'unknown measure {measure!r}; one of '
                         + ', '.join(MEASURES))
    if (damage is not None) != (measure == 'damage'):
        raise ValueError('a damage function goes with the damage measure, '
                         'and that measure needs one')
    if frame_length is not None and measure != 'spectrum':
        raise ValueError('a frame length goes with the spectrum measure')
    if not segments:
        raise ValueError('no segment to rank: no run of good samples is long '
                         'enough')
    rate = history.sample_rate
    good = _good(history, valid)
    for each in segments:
        if not 0 <= each.first < each.stop <= len(good) or each.samples < 2:
            raise ValueError(f'a segment of samples {each.first} to '
                             f'{each.stop} is not inside the record')
        if not good[each.first:each.stop].all():
            raise ValueError(f'the segment from {each.start_s:g} to '
                             f'{each.end_s:g} s crosses a gap; a gap is never '
                             'bridged')
    rows = np.real(history.ordinate)
    for row, name in zip(rows, history.response_dof, strict=True):
        if all(np.ptp(row[each.first:each.stop]) == 0.0 for each in segments):
            raise ValueError(f'{name or "a channel"} has no motion in any '
                             'candidate: a dead channel gives nothing to '
                             'rank by')
    if measure == 'spectrum':
        table, frames = _distances(history, segments, good, frame_length)
        score = np.sqrt(np.mean(table ** 2, axis=1))
        order = np.argsort(score, kind='stable')
        rule = ('rms difference from the whole record\'s PSD, in dB, over '
                'lines and channels; the least is first')
    else:
        table = np.array([[_number(row[each.first:each.stop], rate, measure,
                                   damage) for row in rows]
                          for each in segments])
        frames = [None] * len(segments)
        score = table[:, 0]
        rule = {'rms': 'rms about the mean', 'peak': 'largest magnitude about '
                'the mean', 'damage': 'the damage function given'}[measure]
        if len(rows) > 1:
            most = table.max(axis=0)
            score = np.mean(table / np.where(most > 0.0, most, 1.0), axis=1)
            rule += (', each channel as a share of its largest among the '
                     'candidates, averaged over the channels')
        rule += '; the highest is first'
        order = np.argsort(-score, kind='stable')
    return SegmentRanking(measure, rule, tuple(
        RankedSegment(segments[i], float(score[i]),
                      tuple(float(v) for v in table[i]), frames[i])
        for i in order))


def _number(samples: np.ndarray, rate: float, measure: str,
            damage: Callable[[np.ndarray, float], float] | None) -> float:
    if damage is not None:
        value = float(damage(samples.copy(), rate))
        if not (np.isfinite(value) and value >= 0.0):
            raise ValueError(f'the damage function gave {value:g}; a damage '
                             'is a number, zero or more')
        return value
    moving = samples - samples.mean()
    return float(np.std(samples) if measure == 'rms'
                 else np.max(np.abs(moving)))


def _distances(history: TimeHistory, segments: Sequence[SegmentSpan],
               good: np.ndarray, frame_length: int | None
               ) -> tuple[np.ndarray, list[int | None]]:
    """Each candidate's distance from the whole record, by channel in dB,
    and the frames each averaged."""
    from .averaging import Averaging
    from .data import TimeHistory
    from .detect import frame_length_for

    rate = history.sample_rate
    shortest = min(each.samples for each in segments)
    if frame_length is None:
        frame = min(frame_length_for(rate), 2 ** int(np.log2(shortest)))
    else:
        frame = int(frame_length)
    if not 2 <= frame <= shortest:
        raise ValueError(f'a frame of {count_of(frame, "sample")} does not fit the '
                         f'shortest candidate, of {shortest}')
    hop = max(frame // 2, 1)

    def psd(first: int, stop: int) -> tuple[np.ndarray, int]:
        frames = 1 + (stop - first - frame) // hop
        averaging = Averaging(frame, overlap=1.0 - hop / frame, frames=frames,
                              detrend='mean')
        # a channel at a time: the spectra of one object pool the records
        # at one DOF, and here each record is its own channel
        rows = [np.real(TimeHistory(
            np.arange(stop - first) / rate, row[first:stop],
            response_dof='1Z+').compute_psds(averaging).ordinate[0])
            for row in np.real(history.ordinate)]
        return np.asarray(rows)[:, 1:], frames

    whole, total = np.zeros(1), 0
    for first, stop in _runs(good):
        if stop - first >= frame:
            power, frames = psd(first, stop)
            whole, total = whole + frames * power, total + frames
    whole = whole / total
    top = whole.max(axis=1, keepdims=True)
    judged = whole > top * 10.0 ** (-SPECTRUM_FLOOR_DB / 10.0)
    table, counts = [], []
    for each in segments:
        power, frames = psd(each.first, each.stop)
        # a stretch with nothing at a line is far away, not infinitely so
        db = 10.0 * np.log10(np.maximum(power, whole * 1e-12)
                             / np.where(judged, whole, 1.0))
        table.append([float(np.sqrt(np.mean(row[keep] ** 2)))
                      for row, keep in zip(db, judged, strict=True)])
        counts.append(frames)
    return np.asarray(table), counts


# ---- conditioning --------------------------------------------------------


@dataclass(frozen=True, eq=False)
class Step:
    """One conditioning step, and what it changed.

    Attributes:
        name: 'trim', 'remove_mean', 'filter', 'resample', 'taper',
            'at_rest' or 'scale'.
        said: The step in words.
        settings: What it was run with, and what it worked out (a mean, a
            compensation's two amplitudes), as plain values.
        rms_before, rms_after: Each channel's rms, in SI.
        added: The signal it added, a row per channel in SI, the record
            after less the record before; None for a trim and a resample,
            whose samples do not line up.
        sample_rate: The rate of `added`, in Hz.
    """

    name: str
    said: str
    settings: Mapping[str, Any]
    rms_before: tuple[float, ...]
    rms_after: tuple[float, ...]
    added: np.ndarray | None
    sample_rate: float

    @property
    def rms_added(self) -> tuple[float, ...] | None:
        """The rms of the signal added, by channel; None without one."""
        return None if self.added is None else _rms(self.added)

    def added_spectrum(self) -> tuple[np.ndarray, np.ndarray] | None:
        """(frequencies, mean square at each line) of the signal added, a
        row per channel: one transform of the whole record, no window, so
        the lines are 1/(N dt) apart and each row sums to `rms_added`
        squared. None without one."""
        if self.added is None:
            return None
        n = self.added.shape[1]
        power = np.abs(np.fft.rfft(self.added, axis=1)) ** 2 / n ** 2
        # every line but 0 Hz and, for an even count, the Nyquist line
        # stands for its mirror image too
        power[:, 1:(n + 1) // 2] *= 2.0
        return np.fft.rfftfreq(n, 1.0 / self.sample_rate), power

    def as_dict(self) -> dict[str, Any]:
        """The step for a record: everything but the signal."""
        return {'step': self.name, 'said': self.said,
                'settings': dict(self.settings),
                'rms_before': list(self.rms_before),
                'rms_after': list(self.rms_after),
                'rms_added': (None if self.rms_added is None
                              else list(self.rms_added))}


@dataclass(frozen=True, eq=False)
class Conditioned:
    """A conditioned record and the steps that made it, in order."""

    history: TimeHistory
    steps: tuple[Step, ...]

    def step(self, name: str) -> Step | None:
        """The step of that name, or None where it was not run."""
        return next((each for each in self.steps if each.name == name), None)

    def specification(self, comment: str = '') -> TransientSpecification:
        """The record as the target of a replication test, every channel
        on one time vector, saying in each record's comment what was
        done to it."""
        from .data import TransientSpecification

        fields = self.history.record_fields()
        said = comment or 'replication reference: ' + (
            '; '.join(each.said for each in self.steps) or 'as measured')
        fields['comment'] = [said] * self.history.num_records
        return _labeled(TransientSpecification(
            self.history.abscissa, np.real(self.history.ordinate), **fields),
            [self.history])


def _rms(rows: np.ndarray) -> tuple[float, ...]:
    return tuple(float(v) for v in np.sqrt(np.mean(np.square(rows), axis=1)))


def _labeled(made: Any, sources: Sequence[Any]) -> Any:
    """`made` with where its values came from: simulated when any source
    is (`data.source_of`)."""
    from .data import source_of

    made.source = source_of(each.source for each in sources)
    return made


def _remade(history: TimeHistory, rows: np.ndarray,
            abscissa: np.ndarray | None = None) -> TimeHistory:
    from .data import TimeHistory

    return TimeHistory(history.abscissa if abscissa is None else abscissa,
                       rows, **history.record_fields())


def _step(name: str, said: str, settings: Mapping[str, Any],
          before: TimeHistory, after: TimeHistory) -> Step:
    old, new = np.real(before.ordinate), np.real(after.ordinate)
    lined_up = name not in ('trim', 'resample')
    return Step(name, said, settings, _rms(old), _rms(new),
                new - old if lined_up else None, after.sample_rate)


def _refuse_compression(ratio: float | None) -> None:
    if ratio is not None and float(ratio) != 1.0:
        raise ValueError(
            'a replication reference is not compressed in time: a waveform '
            'played faster is another waveform, at other frequencies, and the '
            'exponent rule for shortening a test is for a steady random '
            'level. Run the record at its own length, or repeat it')


def condition(history: TimeHistory, *,
              trim: tuple[float, float] | None = None,
              remove_mean: bool = False,
              high_pass: float | None = None,
              low_pass: float | None = None,
              filter_order: int = 4,
              resample_to: float | None = None,
              taper_s: float | None = None,
              at_rest: bool = False,
              scale: float | None = None,
              time_compression: float | None = None,
              valid: ArrayLike | None = None) -> Conditioned:
    """Condition a segment for replication: only the steps asked for, in
    the order the module's text gives, each saying what it changed.

        ready = condition(segment, remove_mean=True, high_pass=3.0,
                          taper_s=0.5, at_rest=True)
        ready.step('at_rest').rms_added

    Parameters
    ----------
    history : TimeHistory
        One unbroken segment, evenly sampled, with every sample a number.
    trim : (float, float), optional
        The start and stop kept, in seconds on the record's clock.
    remove_mean : bool, default False
        Take each channel's mean out.
    high_pass, low_pass : float, optional
        The edges of the band kept, in Hz.
    filter_order : int, default 4
        The Butterworth's design order (`filters.Filtering`), before it
        is run forward and back.
    resample_to : float, optional
        The sample rate wanted, in Hz. Going down, the record is first
        filtered through `resample.anti_alias_filter`; a rate that is not
        a whole division of the record's, and any rate above it, is
        reached by a polyphase filter the step names.
    taper_s : float, optional
        A half-cosine taper of this many seconds at each end.
    at_rest : bool, default False
        Put the motion at rest at both ends (the module's text has the
        method). Every channel must be an acceleration with its units
        declared, and its first and last sample within `ENDS_AT_REST` of
        its peak from zero, which a long enough taper sees to.
    scale : float, optional
        A factor on every channel, positive. None is applied unless one
        is given.
    time_compression : float, optional
        Refused, unless one: see the module's text.
    valid : array of bool, optional
        The marks of good samples, as `valid_segments` takes them. A
        sample marked bad is refused where it is kept. Without them this
        trusts its input: a gap already filled, with zeros or with a
        line, is numbers like any others and is conditioned as if it had
        been measured.

    Returns
    -------
    Conditioned

    Raises
    ------
    ValueError
        For uneven sampling, a sample that is not a number or is marked
        bad, time compression, or a setting that a step cannot use.
    """
    from .filters import Filtering, filtered, refuse_non_finite
    from .replication_fit import taper
    from .truncate import Truncation, truncate

    _refuse_compression(time_compression)
    _ = history.sample_rate                # raises on uneven sampling
    if trim is not None:
        # before the numbers are checked: what is trimmed away need not be
        cut = Truncation(*trim)
        kept = truncate(history, cut)
    else:
        kept = history
    refuse_non_finite(kept, np.real(kept.ordinate),
                      list(range(kept.num_records)),
                      'is a gap, and a gap is never bridged')
    if valid is not None:
        clock = np.asarray(history.abscissa)
        inside = (clock >= kept.abscissa[0]) & (clock <= kept.abscissa[-1])
        bad = np.flatnonzero(inside & ~_good(history, valid))
        if bad.size:
            raise ValueError(
                f'{count_of(bad.size, "sample")} marked bad {agreeing(bad.size, "are")} inside '
                f'what is '
                f'kept, the '
                f'first at {clock[bad[0]]:g} s; a gap is never bridged')
    steps: list[Step] = []
    now = kept
    if trim is not None:
        whole = np.where(np.isfinite(history.ordinate), np.real(history.ordinate), 0.0)
        steps.append(_step(
            'trim', cut.describe(),
            {'start_s': float(now.abscissa[0]), 'stop_s': float(now.abscissa[-1]),
             'samples_before': len(history.abscissa),
             'samples_after': len(now.abscissa)}, _remade(history, whole), now))
    if remove_mean:
        rows = np.real(now.ordinate)
        means = rows.mean(axis=1, keepdims=True)
        new = _remade(now, rows - means)
        steps.append(_step('remove_mean', 'the mean removed',
                           {'means': [float(v) for v in means[:, 0]]}, now, new))
        now = new
    if taper_s is not None:
        rate, samples = now.sample_rate, len(now.abscissa)
        length = float(taper_s)
        ramp = round(length * rate) if np.isfinite(length) else 0
        if not 1 <= ramp <= samples // 2:
            raise ValueError(f'a taper of {lasting(length)} at each end is not '
                             'between one sample and half the record of '
                             f'{lasting((samples - 1) / rate)}')
        new = _remade(now, np.real(now.ordinate) * taper(samples, ramp))
        steps.append(_step(
            'taper', f'a half-cosine taper of {lasting(ramp / rate)} at each end',
            {'taper_s': ramp / rate, 'samples': ramp}, now, new))
        now = new
    if high_pass is not None or low_pass is not None:
        band = Filtering(low=high_pass, high=low_pass, order=filter_order)
        new = filtered(now, band)
        steps.append(_step(
            'filter', f'{band.describe()}, Butterworth order {band.order} run '
            'forward and back', {'high_pass_hz': band.low, 'low_pass_hz': band.high,
                                 'order': band.order}, now, new))
        now = new
    if resample_to is not None:
        new, settings = _at_rate(now, float(resample_to))
        steps.append(_step(
            'resample', f'resampled from {settings["from_hz"]:g} to '
            f'{hertz(settings["to_hz"])} ({settings["filter"]})', settings, now, new))
        now = new
    if at_rest:
        new, amplitudes, ends = _rested(now)
        steps.append(_step(
            'at_rest', 'velocity and displacement returned to zero by '
            'a sin(pi t/T) + b sin(2 pi t/T) subtracted',
            {'method': 'a sin(pi t/T) + b sin(2 pi t/T), T the record\'s '
             'length, subtracted', 'a': [a for a, _b in amplitudes],
             'b': [b for _a, b in amplitudes], 'ends_set_to_zero': ends},
            now, new))
        now = new
    if scale is not None:
        factor = float(scale)
        if not (np.isfinite(factor) and factor > 0.0):
            raise ValueError('a scale factor is a positive number')
        new = _remade(now, np.real(now.ordinate) * factor)
        steps.append(_step('scale', f'scaled by {factor:g}',
                           {'factor': factor}, now, new))
        now = new
    if now is not history:
        now = _labeled(now, [history])
    return Conditioned(now, tuple(steps))


def _at_rate(history: TimeHistory, target: float
             ) -> tuple[TimeHistory, dict[str, Any]]:
    """The record at another rate, and the filter that did it."""
    from scipy.signal import resample_poly

    from ..io.drive_convert import RESAMPLE_WINDOW, describe_resampling, resample_ratio
    from .filters import filtered
    from .memory import refuse_over
    from .resample import anti_alias_filter, resample

    rate = history.sample_rate
    if not (np.isfinite(target) and target > 0.0):
        raise ValueError('a sample rate is a positive number')
    if target > rate:
        # said before a sample is made; the rows, their filtered copies and the clock
        refuse_over(8.0 * 4 * (history.num_records + 1) * len(history.abscissa) * target / rate,
                    f'The record at {hertz(target)}, up from {hertz(rate)}',
                    'Use a lower sample rate')
    up, down = resample_ratio(rate, target, 'the record')
    if up == down:
        raise ValueError(f'the record is at {hertz(rate)} already')
    words = []
    if target < rate:
        guard = anti_alias_filter(target)
        words.append(f'{guard.describe()}, Butterworth order {guard.order} run '
                     'forward and back')
    if up == 1:
        made = resample(history, target)
    else:
        source = filtered(history, guard) if target < rate else history
        words.append(describe_resampling(up, down))
        keep = (len(history.abscissa) - 1) * up // down + 1
        # past its ends the record is taken along the line through them:
        # taken as zero, an offset would ring at both
        rows = resample_poly(np.real(source.ordinate), up, down, axis=1,
                             window=RESAMPLE_WINDOW, padtype='line')[:, :keep]
        made = _remade(history, rows,
                       history.abscissa[0] + np.arange(keep) / target)
    return made, {'from_hz': rate, 'to_hz': target, 'up': up, 'down': down,
                  'filter': ', then '.join(words)}


def _accelerations(history: TimeHistory, what: str) -> None:
    """Refuse a record that is not all accelerations in declared units."""
    for i, dim in enumerate(history.ordinate_dim):
        if dim != 'acceleration':
            raise ValueError(
                f'{history.record_label(i)} is not an acceleration in declared '
                f'units, and {what} is worked out by integrating one')


def unrested(rows: Any) -> np.ndarray:
    """Each channel's larger end sample as a share of its peak, where that is over `ENDS_AT_REST`,
    and 0 where the channel starts and ends at rest."""
    rows = np.abs(np.real(np.asarray(rows)))
    peak = np.max(rows, axis=1)
    off = np.max(rows[:, [0, -1]], axis=1)
    return np.divide(off, peak, out=np.zeros(len(rows)), where=off > ENDS_AT_REST * peak)


def ends_findings(waveform: Any, name: str = '') -> list[SpecifyFinding]:
    """A finding for a waveform whose ends the replication modules refuse: one for its channels,
    by the control service's own measure. Empty for one that starts and ends at rest."""
    shares = unrested(waveform.ordinate)
    over = [k for k in range(len(shares)) if shares[k] > 0.0]
    if not over:
        return []
    dofs = [str(waveform.response_dof[k]) for k in over]
    return [SpecifyFinding.of(
        'ends_not_at_rest', record_name=name, channel_name=', '.join(dofs),
        measured=float(np.max(shares)), limit=ENDS_AT_REST, measure='of its peak at an end',
        facts={'channels': dofs, 'shares': [float(shares[k]) for k in over]},
        effect='Time Waveform Replication and MIMO TWR do not take it as it is: a channel\'s '
               f'first and last value are within {ENDS_AT_REST:g} of its peak.')]


#: how much of its peak or its rms, about the mean, a waveform may lose or gain by its conditioning
#: before that is a finding, the project's own: half of the 10 % a replication test is usually held to
LEVEL_KEPT = 0.05


def level_changes(channels: Sequence[Any], measured: ArrayLike, played: ArrayLike
                  ) -> list[dict[str, Any]]:
    """What conditioning did to the level of each channel: its peak and rms about the mean over
    the part kept, as measured and as played, a row of samples a channel, in SI. The mean is taken out
    of both, so that an offset removed is no level lost."""
    out = []
    for dof, was, now in zip(channels, np.asarray(measured), np.asarray(played), strict=True):
        row: dict[str, Any] = {'channel': str(dof)}
        for when, x in (('before', np.real(was)), ('after', np.real(now))):
            x = x - x.mean()
            row[f'peak_{when}'] = float(np.max(np.abs(x)))
            row[f'rms_{when}'] = float(np.sqrt(np.mean(x ** 2)))
        out.append(row)
    return out


def level_findings(changes: Sequence[Mapping[str, Any]], name: str = '', scale: float = 1.0
                   ) -> list[SpecifyFinding]:
    """A finding for each channel whose peak or rms conditioning moved by more than `LEVEL_KEPT`,
    beside the `scale` a person gave it, which is a finding of its own."""
    out = []
    for k, each in enumerate(changes):
        moved = {what: each[f'{what}_after'] / (each[f'{what}_before'] * scale) - 1.0
                 for what in ('peak', 'rms') if each[f'{what}_before'] > 0.0}
        if not any(abs(by) > LEVEL_KEPT for by in moved.values()):
            continue
        said = ', and '.join(
            f'its {what} is {each[f"{what}_after"]:.4g} m/s², {abs(by) * 100.0:.3g} % '
            f'{"over" if by > 0.0 else "under"} the {each[f"{what}_before"] * scale:.4g} m/s² '
            f'{"measured" if scale == 1.0 else "measured and scaled"}'
            for what, by in moved.items())
        out.append(SpecifyFinding.of(
            'level_conditioned', record_name=name, channel=k, channel_name=each['channel'],
            measured=each['peak_after'], unit='m/s²', measure='at the peak once conditioned',
            limit=each['peak_before'] * scale, facts=dict(each),
            effect=f'About the mean, {said}. The test plays the waveform as conditioned.'))
    return out


def _rested(history: TimeHistory
            ) -> tuple[TimeHistory, list[tuple[float, float]], list[list[float]]]:
    """The record at rest at both ends, with each channel's a and b and
    the two end samples that were set to zero."""
    from ..io.drive_convert import put_at_rest

    _accelerations(history, 'a motion at rest')
    rows = np.real(history.ordinate)
    if rows.shape[1] < 4:
        raise ValueError('four samples are the fewest a motion can be put at '
                         'rest over')
    out, amplitudes, ends = [], [], []
    for i, row in enumerate(rows):
        ends.append([float(row[0]), float(row[-1])])
        peak = float(np.max(np.abs(row)))
        off = max(abs(row[0]), abs(row[-1]))
        if off > ENDS_AT_REST * peak:
            raise ValueError(
                f'{history.record_label(i)} starts or ends at {off / peak:.2g} '
                f'of its peak, over the {ENDS_AT_REST:g} taken as no '
                'acceleration, so it cannot start and end at rest; taper its '
                'ends (taper_s), or over a longer time')
        if peak == 0.0:
            out.append(row)
            amplitudes.append((0.0, 0.0))
            continue
        closed = row.copy()
        closed[[0, -1]] = 0.0
        fixed, a, b = put_at_rest(closed, 1.0 / history.sample_rate)
        out.append(fixed)
        amplitudes.append((a, b))
    return _remade(history, np.asarray(out)), amplitudes, ends


# ---- the station's limits ------------------------------------------------


@dataclass(frozen=True)
class PeakCheck:
    """A record's peak motion against a station's limits.

    Attributes:
        peaks: A dictionary per channel and quantity, in the record's
            order: `channel`, `quantity`, `value`, `time_s` and `unit`
            (SI), `limit` (None when none was given) and `within` (None
            when nothing was judged).
        findings: A `SpecifyFinding` per exceedance.
    """

    peaks: list[dict[str, Any]]
    findings: list[SpecifyFinding]

    @property
    def judged(self) -> int:
        """How many peaks were compared with a limit."""
        return sum(each['limit'] is not None for each in self.peaks)

    @property
    def within(self) -> bool | None:
        """Whether every peak judged is within its limit; None when no
        limit was given, which is not a pass."""
        return None if not self.judged else not self.findings


_EFFECTS = {
    'acceleration': 'The force needed, or the station\'s own acceleration '
                    'limit, is passed at this peak, and the run stops or '
                    'clips there.',
    'velocity': 'The amplifier runs out of voltage at this peak, and the '
                'waveform is not reproduced.',
    'displacement': 'The table reaches its travel limit, and the run stops.',
}


def peak_check(history: TimeHistory, *,
               acceleration: float | Sequence[float] | None = None,
               velocity: float | Sequence[float] | None = None,
               displacement: float | Sequence[float] | None = None
               ) -> PeakCheck:
    """Compare a conditioned record's peak motion with the station's
    limits.

    Velocity and displacement come from integrating from rest by the
    trapezoid rule with nothing removed (`filters.integrate`), which is
    what the table does when it plays the record. A record that was not
    put at rest drifts here as it would there.

    Parameters
    ----------
    history : TimeHistory
        The record: accelerations in declared units.
    acceleration, velocity, displacement : float or sequence, optional
        The limits, in m/s^2, m/s and m; one for every channel, or one
        each. Displacement is one way from the starting position, half
        the stroke of a table that starts at its middle. A limit left out
        is not judged, and its peaks say so.

    Returns
    -------
    PeakCheck

    Raises
    ------
    ValueError
        For a channel that is not an acceleration in declared units, a
        sample that is not a number, or limits that are not positive or
        do not match the channels.
    """
    from .filters import integrate

    _accelerations(history, 'its velocity and displacement')
    speeds = integrate(history, None)
    travels = integrate(speeds, None)
    count = history.num_records
    peaks: list[dict[str, Any]] = []
    findings: list[SpecifyFinding] = []
    table = [(name, unit, np.real(data.ordinate), _limits(limit, count, name))
             for name, unit, data, limit in (
                 ('acceleration', 'm/s**2', history, acceleration),
                 ('velocity', 'm/s', speeds, velocity),
                 ('displacement', 'm', travels, displacement))]
    for i in range(count):
        channel = history.response_dof[i]
        for name, unit, rows, limits in table:
            at = int(np.argmax(np.abs(rows[i])))
            value, limit = float(abs(rows[i, at])), limits[i]
            time = float(history.abscissa[at])
            peaks.append({
                'channel': channel, 'quantity': name, 'value': value,
                'time_s': time, 'unit': unit, 'limit': limit,
                'within': None if limit is None else value <= limit})
            if limit is None or value <= limit:
                continue
            findings.append(SpecifyFinding.of(
                f'peak_{name}', channel=i, channel_name=channel,
                times=((time, time),), measured=value, unit=unit,
                measure='at the peak', limit=limit, effect=_EFFECTS[name],
                details={'ratio': value / limit}))
    return PeakCheck(peaks, findings)


def _limits(limit: float | Sequence[float] | None, count: int,
            name: str) -> list[float | None]:
    if limit is None:
        return [None] * count
    values = np.atleast_1d(np.asarray(limit, dtype=float))
    if values.size == 1:
        values = np.repeat(values, count)
    if values.shape != (count,):
        raise ValueError(f'{values.size} {name} limits were given for '
                         f'{count_of(count, "channel")}')
    if not np.all(np.isfinite(values) & (values > 0.0)):
        raise ValueError(f'a limit on {name} is a positive number')
    return [float(v) for v in values]


# ---- several controls on one time base -----------------------------------


@dataclass(frozen=True, eq=False)
class ReplicationReference:
    """A replication reference and how it was made.

    Attributes:
        specification: The target: one record per control, on one time
            vector.
        segment: The common segment, on the first record's clock.
        ranking: The candidates and their numbers; None when the segment
            was given.
        conditioned: The conditioning, step by step.
        check: The peak motion against the station's limits.
    """

    specification: TransientSpecification
    segment: SegmentSpan
    ranking: SegmentRanking | None
    conditioned: Conditioned
    check: PeakCheck


def common_time_base(histories: Sequence[TimeHistory],
                     valid: Sequence[ArrayLike | None] | None = None
                     ) -> tuple[TimeHistory, np.ndarray]:
    """Several records as one, over the time they share, and which of its
    samples are good on every channel.

    The records must be at one sample rate with their samples coinciding
    within `ALIGNED` of an interval, from the first shared sample to the
    last. Nothing is shifted or resampled to make them fit: aligning two
    recorders is a decision of its own, made before this.

    Parameters
    ----------
    histories : sequence of TimeHistory
        The records.
    valid : sequence, optional
        Each record's marks, as `valid_segments` takes them.

    Returns
    -------
    (TimeHistory, numpy.ndarray)
        Every channel on the first record's clock, and one mark a sample.

    Raises
    ------
    ValueError
        For no records, marks that do not match them, rates that differ,
        samples that do not coincide, no time in common, or one channel
        given twice.
    """
    from .data import TimeHistory

    histories = list(histories)
    if not histories:
        raise ValueError('give at least one record')
    marks = [None] * len(histories) if valid is None else list(valid)
    if len(marks) != len(histories):
        raise ValueError(f'{count_of(len(marks), "set")} of marks {agreeing(len(marks), "were")} '
                         f'given for '
                         f'{count_of(len(histories), "record")}')
    first = histories[0]
    rate = first.sample_rate
    begins, ends = [], []
    for k, each in enumerate(histories):
        at = (np.asarray(each.abscissa[[0, -1]]) - first.abscissa[0]) * rate
        begin = round(float(at[0]))
        end = begin + len(each.abscissa) - 1
        if abs(each.sample_rate / rate - 1.0) > 1e-3:
            raise ValueError(f'record {k + 1} is at {hertz(each.sample_rate)} and '
                             f'the first at {hertz(rate)}; resample them to one '
                             'rate first')
        off = max(abs(at[0] - begin), abs(at[1] - end))
        if off > ALIGNED:
            raise ValueError(f'the samples of record {k + 1} fall '
                             f'{off:.3g} of a sample interval from those of the '
                             'first; align the records first')
        begins.append(begin)
        ends.append(end + 1)
    low, high = max(begins), min(ends)
    if high - low < 2:
        raise ValueError('the records share no stretch of time')
    keys = [key for each in histories
            for key in map(each.channel_key, range(each.num_records))]
    for key in keys:
        if keys.count(key) > 1:
            raise ValueError(f'{key[0] or "a channel with no DOF"} is given '
                             'twice; a reference has one record per control')
    fields: dict[str, list[Any]] = {name: [] for name in (
        'response_dof', 'ordinate_dim', 'ordinate_unit', 'dimension_hint',
        'comment')}
    rows, good = [], np.ones(high - low, dtype=bool)
    for each, mark, begin in zip(histories, marks, begins, strict=True):
        part = slice(low - begin, high - begin)
        rows.append(np.real(each.ordinate)[:, part])
        good &= _good(each, mark)[part]
        own = each.record_fields()
        for name, values in fields.items():
            values.extend(own[name])
    clock = first.abscissa[low:high]
    return _labeled(TimeHistory(clock, np.vstack(rows), **fields),
                    histories), good


def replication_reference(
        histories: TimeHistory | Sequence[TimeHistory],
        valid: ArrayLike | Sequence[ArrayLike | None] | None = None, *,
        min_duration: float, measure: str = 'rms',
        damage: Callable[[np.ndarray, float], float] | None = None,
        frame_length: int | None = None,
        segment: tuple[float, float] | None = None,
        limits: Mapping[str, float | Sequence[float]] | None = None,
        comment: str = '', **conditioning: Any) -> ReplicationReference:
    """From field records to a replication reference: one time base, one
    segment, one conditioning and one check across every control.

        made = replication_reference(
            [bracket, panel], [good_1, good_2], min_duration=10.0,
            limits={'displacement': 0.025}, remove_mean=True,
            high_pass=3.0, taper_s=0.5, at_rest=True)
        convert_reference({'Reference': made.specification}, names,
                          remove_mean=False, fix_ends=False)

    Parameters
    ----------
    histories : TimeHistory, or a sequence of them
        The records, a channel per control.
    valid : array of bool, or one per record, optional
        The marks of good samples, as `valid_segments` takes them.
    min_duration : float
        The shortest segment, in seconds.
    measure, damage, frame_length
        As `rank_segments` takes them; the best segment is used. 'rms' by
        default, the project's own choice.
    segment : (float, float), optional
        The start and stop to use instead, in seconds on the first
        record's clock. It must cross no gap and last `min_duration`.
    limits : mapping, optional
        The station's limits, as `peak_check` takes them.
    comment : str, optional
        For the reference's records; what was done when omitted.
    **conditioning
        As `condition` takes them, but for `trim`, which the segment sets.

    Returns
    -------
    ReplicationReference

    Raises
    ------
    ValueError
        As the functions it calls raise it, and when no run of good
        samples is long enough, with the longest there is.
    """
    from .data import TimeHistory
    from .truncate import Truncation

    if 'trim' in conditioning:
        raise ValueError('the segment sets the trim; give it as segment')
    _refuse_compression(conditioning.get('time_compression'))
    if isinstance(histories, TimeHistory):
        together, good = common_time_base([histories], [valid])
    else:
        together, good = common_time_base(histories, valid)
    ranking = None
    if segment is None:
        found = valid_segments(together, good, min_duration)
        if not found:
            longest = max((b - a - 1 for a, b in _runs(good)), default=0)
            raise ValueError(
                f'no unbroken stretch good on every channel lasts '
                f'{lasting(float(min_duration))}; the longest is '
                f'{lasting(max(longest, 0) / together.sample_rate)}, and a gap is '
                'never bridged')
        ranking = rank_segments(together, found, measure, valid=good,
                                damage=damage, frame_length=frame_length)
        chosen = ranking.best
    else:
        if damage is not None or frame_length is not None:
            raise ValueError('the segment was given, so there is nothing to '
                             'rank')
        cut = Truncation(*segment)
        clock = together.abscissa
        inside = np.flatnonzero((clock >= cut.start) & (clock <= cut.stop))
        if len(inside) < 2:
            raise ValueError(f'the segment {cut.start:g} to {cut.stop:g} s is '
                             'not inside the time the records share')
        chosen = _span(together, int(inside[0]), int(inside[-1]) + 1)
        if not good[chosen.first:chosen.stop].all():
            raise ValueError(f'the segment {cut.start:g} to {cut.stop:g} s '
                             'crosses a gap; a gap is never bridged')
        if chosen.duration < float(min_duration) * (1.0 - 1e-9):
            raise ValueError(f'the segment lasts {lasting(chosen.duration)} inside '
                             'the time the records share, under the '
                             f'{lasting(float(min_duration))} asked')
    ready = condition(together, trim=(chosen.start_s, chosen.end_s),
                      valid=good, **conditioning)
    return ReplicationReference(
        specification=ready.specification(comment), segment=chosen,
        ranking=ranking, conditioned=ready,
        check=peak_check(ready.history, **(limits or {})))
