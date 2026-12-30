"""A map to a component applied to a time history.

`core.component_map` takes a spectral density matrix from a structure's gauges to a component. A shock
and a replication need the waveform there, so this applies the same bands to the signals themselves.

**Which bands.** A waveform goes through a band whose matrix is a ratio of motions: direct, rigid,
modal, measured or predicted (`WAVEFORMS`). The nearest gauge, a zone's highest level, the lab's gauges
and a stated level give a level and no field waveform. The mapped history holds the bands from the
lowest that has a waveform up to the first line that has none (`reach`), and says where it stops.

**How.** Where one constant matrix holds over every line of the record, each sample is multiplied by
it, and that is exact. Otherwise each unbroken run of samples (`replication_condition.valid_segments`:
a gap is never bridged) is tapered at its ends, padded with zeros, transformed, multiplied at each line
by the map read there (`frf_map.between_lines`), and transformed back. The map is a ratio of two
responses and not a filter that has to be causal: it is applied with its own phase and nothing added,
so a mapped sample can rest on samples after it. A causal form would add a delay that is not the
structure's.

**The taper** is a half-cosine at each end, `TAPER` of the run, shortened to stay clear of the run's
marked events and of its largest sample. What is inside it is lower than it was.

**Edges.** Two bands that meet are blended across `EDGE` of an octave about the line they meet at, by
weights that add to one, and at the lowest and the highest line the motion falls to nothing over `EDGE`
of an octave inside the band. A step in a transfer function rings in time, and nothing is read past the
lines a map holds.

**The check** (`compare`) is of the arithmetic alone: the spectrum of the mapped history beside the
record's own matrix through the same map, by octave. It says nothing of whether the map is right.

A signal goes through as x_t = T x_k. In the package's convention its matrix goes through as
conj(T) S T^T, the same map.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

import numpy as np

from . import component_map as cm
from . import frf_map as fm
from .ranges import hertz
from .replication_condition import valid_segments
from .replication_fit import taper
from .specify_findings import SpecifyFinding
from .wording import Needs, count_of

#: the routes whose matrix is a ratio of motions, so that a waveform goes through them
WAVEFORMS = ('direct', 'rigid', 'modal', *cm.BY_FRFS)
#: what gives a level and no waveform, in words
ROUTE_SAID = {'nearest': 'the nearest gauge\'s level', 'zone': 'the zone\'s level',
              'lab': 'the lab\'s gauges', 'stated': 'a stated level',
              'direct': 'a matrix to a line of its own', 'rigid': 'a matrix to a line of its own',
              'modal': 'a matrix to a line of its own'}
#: the width bands are blended over, and the ends fall over, in octaves. This project's own
EDGE = 1.0 / 12.0
#: the share of an unbroken run tapered at each end, at most. This project's own
TAPER = 0.05
#: the shortest run mapped line by line, in samples: beside it, one cycle of the lowest line
FEWEST = 16
#: the share of a target's motion an octave has to hold for the check to judge it. This project's own
LEAST = 1e-6
#: how many lines are multiplied at a time
_LINES = 1 << 14
#: the share of the sample rate a record is taken to be good to where nothing says: an anti-alias
#: filter's usual corner
USABLE = 1.0 / 2.56


class Piece(NamedTuple):
    """A band of the map a waveform goes through: which, and the lines it is read over, Hz."""

    band: int
    low: float
    high: float


class Reach(NamedTuple):
    """How far a history goes through a map: the `pieces`, from `low` to `high` Hz, and `stops`,
    the route of the band the history stops at, '' where the map or the record ends there or the map
    has a gap. `below` is the bands under it that give a level alone, each its route, from and to,
    and `again` where the map next gives a waveform above `high`, None where it does not."""

    pieces: tuple[Piece, ...]
    low: float
    high: float
    stops: str
    below: tuple[tuple[str, float, float], ...] = ()
    again: float | None = None

    @property
    def said(self) -> str:
        """The span, in words."""
        return cm.span_said(self.low, self.high)


class Run(NamedTuple):
    """An unbroken run that was mapped: samples `first` up to `stop`, and how many were tapered at
    its start and at its end."""

    first: int
    stop: int
    rise: int
    fall: int


class Mapped(NamedTuple):
    """A record's motion at the targets: `ordinate`, targets by samples, not a number where nothing
    was mapped; the `reach`; the `runs`; whether it is `exact`, sample by sample; `short`, how many
    runs were too short to map; and `in_taper`, whether a marked event is in a taper or meets the end
    of its run."""

    ordinate: np.ndarray
    reach: Reach
    runs: tuple[Run, ...]
    exact: bool
    short: int
    in_taper: bool


def reach(held: cm.ComponentMap, rate: float) -> Reach:
    """The bands of a map a record sampled at `rate` goes through; `Needs` where there is none."""
    nyquist = rate / 2.0
    pieces: list[Piece] = []
    stops, below, again, ended = '', [], None, False
    for k, band in enumerate(held.bands):
        low, high = band['low'], np.inf if band['high'] is None else band['high']
        if low >= nyquist:
            break
        if band['route'] not in WAVEFORMS or (
                'lines' not in band and np.ndim(band['matrix']) != 2):
            if not pieces:
                below.append((band['route'], low, min(high, nyquist)))
            elif not ended:
                stops = band['route'] if low <= pieces[-1].high * (1.0 + 1e-9) else ''
                ended = True
            continue
        if 'lines' in band:
            low, high = max(low, float(band['lines'][0])), min(high, float(band['lines'][-1]))
        if not low < min(high, nyquist):
            continue
        if ended or (pieces and low > pieces[-1].high * (1.0 + 1e-9)):
            again = low
            break
        pieces.append(Piece(k, low, min(high, nyquist)))
    if not pieces:
        raise Needs('no band of the map gives a waveform in the band of the record: a time history goes '
                    'through a direct, rigid, modal, measured or predicted band, and not through a level '
                    'or the lab\'s gauges. Map the record\'s spectral density matrix, or make the map '
                    'with one of those routes', 'map')
    return Reach(tuple(pieces), pieces[0].low, pieces[-1].high, stops, tuple(below), again)


def _rise(f: np.ndarray, low: float, high: float) -> np.ndarray:
    """From zero at `low` to one at `high`, a half-cosine over the logarithm of frequency."""
    if high <= low:
        return (f >= low).astype(float)
    with np.errstate(divide='ignore'):
        part = np.clip(np.log(f / low) / np.log(high / low), 0.0, 1.0)
    return 0.5 - 0.5 * np.cos(np.pi * part)


def _joins(held: cm.ComponentMap, over: Reach) -> list[tuple[float, float]]:
    """Where each piece gives way to the next: from which line to which."""
    def lines(piece: Piece) -> tuple[float, float]:
        at = held.bands[piece.band].get('lines')
        return (0.0, np.inf) if at is None else (float(at[0]), float(at[-1]))

    out, half = [], 2.0 ** (EDGE / 2.0)
    for one, after in zip(over.pieces, over.pieces[1:], strict=False):
        edge = after.low
        low = min(max(edge / half, lines(after)[0], one.low), edge)
        out.append((low, max(min(edge * half, lines(one)[1], after.high), edge)))
    return out


def weights(held: cm.ComponentMap, over: Reach, f: np.ndarray, nyquist: float) -> np.ndarray:
    """What each piece counts for at each line, pieces by lines: they add to one inside the reach,
    and fall to zero at its ends unless the record's own lines end there."""
    out = np.ones((len(over.pieces), f.size))
    for k, (low, high) in enumerate(_joins(held, over)):
        up = _rise(f, low, high)
        out[k] *= 1.0 - up
        out[k + 1] *= up
    span = 2.0 ** EDGE
    if over.low > 0.0:
        out *= _rise(f, over.low, over.low * span)
    if over.high < nyquist:
        out *= 1.0 - _rise(f, over.high / span, over.high)
    return out


def whole(held: cm.ComponentMap, over: Reach, f: np.ndarray, nyquist: float) -> np.ndarray:
    """Which lines go through one band whole: clear of the ends the mapped motion falls over, and
    of where two bands are blended."""
    span = 2.0 ** EDGE
    blended = np.zeros(f.size, dtype=bool)
    for low, high in _joins(held, over):
        blended |= (f > low) & (f < high)
    return ~blended & ((f >= (over.low * span if over.low > 0.0 else 0.0))
            & (f <= (over.high / span if over.high < nyquist else nyquist)))


def value_at(held: cm.ComponentMap, over: Reach, f: np.ndarray, nyquist: float) -> np.ndarray:
    """The matrix a waveform goes through at each line: lines by targets by inputs."""
    out = np.zeros((f.size, len(held.targets), len(held.inputs)), dtype=complex)
    for piece, weight in zip(over.pieces, weights(held, over, f, nyquist), strict=True):
        at = np.flatnonzero(weight > 0.0)
        if not at.size:
            continue
        band = held.bands[piece.band]
        matrix = band['matrix'][None] if 'lines' not in band else fm.between_lines(
            band['lines'], band['matrix'], f[at])
        out[at] += weight[at, None, None] * matrix
    return out


def _ends(run: Any, events: Sequence[tuple[int, int]], signals: np.ndarray) -> tuple[int, int, bool]:
    """How many samples to taper at the start and at the end of a run, and whether an event leaves
    no room for one."""
    most = int(TAPER * run.samples)
    peak = run.first + int(np.argmax(np.abs(signals[:, run.first:run.stop]).max(axis=0)))
    inside = [(max(a, run.first), min(b, run.stop)) for a, b in events
              if a < run.stop and b > run.first]
    before = min([most, peak - run.first, *(a - run.first for a, _b in inside)])
    after = min([most, run.stop - 1 - peak, *(run.stop - b for _a, b in inside)])
    return before, after, bool(inside) and min(before, after) < min(most, FEWEST)


def memory(held: cm.ComponentMap, samples: int) -> int:
    """About how many bytes the mapping of a record takes at once."""
    return 8 * samples * (4 * len(held.inputs) + 4 * len(held.targets)) + 16 * _LINES * len(
        held.targets) * len(held.inputs)


def through_history(held: cm.ComponentMap, history: Any, events: Sequence[tuple[int, int]] = ()
                    ) -> Mapped:
    """A record at the map's targets.

    Parameters
    ----------
    held : ComponentMap
        The map.
    history : TimeHistory
        The record at the map's inputs, a row each in their order, SI, with what was masked not a
        number.
    events : sequence of (int, int)
        The marked events, each its first sample and the one after its last, to keep the taper
        clear of.
    """
    from scipy import fft

    rate = float(history.sample_rate)
    signals = np.real(np.asarray(history.ordinate))
    if len(signals) != len(held.inputs):
        raise ValueError(f'the record has {count_of(len(signals), "channel")}, and the map reads '
                         f'{count_of(len(held.inputs), "gauge")}')
    over = reach(held, rate)
    out = np.full((len(held.targets), signals.shape[1]), np.nan)
    first = held.bands[over.pieces[0].band]
    if (len(over.pieces) == 1 and 'lines' not in first and not np.iscomplexobj(first['matrix'])
            and over.low <= 0.0 and over.high >= rate / 2.0):
        good = valid_segments(history, None, 0.5 / rate)
        for each in good:
            out[:, each.first:each.stop] = first['matrix'] @ signals[:, each.first:each.stop]
        lone = _count(signals) - len(good)
        if not good:
            raise ValueError('the record has no two good samples together on every gauge the map reads')
        return Mapped(out, over, tuple(Run(x.first, x.stop, 0, 0) for x in good), True, lone, False)
    least = max(FEWEST, rate / over.low if over.low > 0.0 else 0.0)
    runs, close = [], False
    good = valid_segments(history, None, (least - 1.0) / rate)
    if not good:
        raise ValueError(f'no unbroken run of the record is as long as {least / rate:.3g} s, a cycle of '
                         'the lowest line the map reads: take a longer record, or fill its gaps at '
                         'Screen Data')
    # the map's own memory, and the ringing of its edges, stay out of the run
    slow = min([over.low or np.inf, *(e for e, _h in _joins(held, over)), over.high])
    fine = min([np.diff(held.bands[p.band]['lines']).min() for p in over.pieces
                if 'lines' in held.bands[p.band] and len(held.bands[p.band]['lines']) > 1]
               or [np.inf])
    pad = int(np.ceil(rate / min(fine, max(slow * (2.0 ** EDGE - 1.0), 1e-9 * rate))))
    for each in good:
        rise, fall, at_end = _ends(each, events, signals)
        close = close or at_end
        n = each.samples
        window = np.ones(n)
        window[:rise] = taper(2 * rise, rise)[:rise]
        window[n - fall:] = taper(2 * fall, fall)[fall:]
        size = fft.next_fast_len(n + min(pad, 4 * n + 1024), real=True)
        lines = fft.rfft(signals[:, each.first:each.stop] * window, n=size, axis=1)
        f = np.arange(lines.shape[1]) * rate / size
        got = np.zeros((len(held.targets), f.size), dtype=complex)
        for at in range(0, f.size, _LINES):
            here = slice(at, at + _LINES)
            got[:, here] = np.einsum('kij,jk->ik', value_at(held, over, f[here], rate / 2.0),
                                     lines[:, here])
        out[:, each.first:each.stop] = fft.irfft(got, n=size, axis=1)[:, :n]
        runs.append(Run(each.first, each.stop, rise, fall))
    return Mapped(out, over, tuple(runs), False, _count(signals) - len(good), close)


def _count(signals: np.ndarray) -> int:
    """How many unbroken runs of good samples there are, of any length."""
    good = np.isfinite(signals).all(axis=0)
    return int(np.count_nonzero(np.diff(np.concatenate(([False], good)).astype(int)) == 1))


class Spectra(NamedTuple):
    """A record's matrix at the map's inputs and the power of its mapped history at the targets, in
    the same frames and at the same lines, neither scaled."""

    frequency: np.ndarray
    matrix: np.ndarray
    power: np.ndarray


def spectra(held: cm.ComponentMap, history: Any, mapped: Mapped) -> Spectra | None:
    """The two sides of the check, in half-overlapped Hann frames clear of the tapers, at the lines
    where the mapped motion is whole. None where no run is long enough for a frame, or fewer than
    three lines are left."""
    from scipy import fft

    rate, signals = float(history.sample_rate), np.real(np.asarray(history.ordinate))
    clear = [(run.first + run.rise, run.stop - run.fall) for run in mapped.runs]
    longest = max(b - a for a, b in clear)
    frame = 1 << int(np.log2(max(min(longest, rate), 1)))
    if frame < 2 * FEWEST:
        return None
    shape = np.hanning(frame + 1)[:-1]
    f = np.arange(frame // 2 + 1) * rate / frame
    keep = np.flatnonzero(whole(held, mapped.reach, f, rate / 2.0) & (f > 0.0) & (f < rate / 2.0))
    if keep.size < 3:
        return None
    matrix = np.zeros((keep.size, len(signals), len(signals)), dtype=complex)
    power = np.zeros((keep.size, len(held.targets)))
    for a, b in clear:
        for start in range(a, b - frame + 1, frame // 2):
            x = fft.rfft(signals[:, start:start + frame] * shape, axis=1)[:, keep]
            y = fft.rfft(mapped.ordinate[:, start:start + frame] * shape, axis=1)[:, keep]
            matrix += np.einsum('ik,jk->kij', np.conj(x), x)
            power += np.abs(y.T) ** 2
    return Spectra(f[keep], matrix, power)


def compare(held: cm.ComponentMap, read: Spectra) -> list[dict[str, Any]]:
    """The spectrum of the mapped history over that of the record's matrix through the map, by
    octave: the largest difference over the targets, in dB, and at which. An octave with fewer than
    three lines, or at a target under `LEAST` of its motion, is not judged: what is read there is the
    leakage of the others."""
    want = held.apply(read.frequency, read.matrix)
    level = np.real(np.einsum('kii->ki', want.density))
    got, lines = read.power[want.kept], want.frequency
    if lines.size < 3:
        return []
    out, total = [], level.sum(axis=0)
    for low, high in cm.octaves(float(lines[0]), float(lines[-1])):
        at = (lines >= low) & (lines <= high)
        if at.sum() < 3:
            continue
        a, b = got[at].sum(axis=0), level[at].sum(axis=0)
        some = b > LEAST * total
        if not some.any():
            continue
        off = np.full(a.shape, 0.0)
        off[some] = 10.0 * np.log10(np.maximum(a[some] / b[some], 1e-30))
        k = int(np.argmax(np.abs(off)))
        out.append({'low': low, 'high': high, 'worst_db': float(off[k]), 'at': held.targets[k]})
    return out


#: how a mapped history's comment gives the lines it holds, for what is computed from it
_HOLDS = 'a waveform mapped over '
_HELD = re.compile(re.escape(_HOLDS) + r'(\S+) to (\S+) Hz')


def holds(mapped: Mapped, rate: float) -> str:
    """The words of the lines a mapped history holds, for its comment; '' where it holds all of its
    record's."""
    if mapped.reach.low <= 0.0 and mapped.reach.high >= rate / 2.0:
        return ''
    return holding((mapped.reach.low, mapped.reach.high))


def holding(span: tuple[float, float] | None) -> str:
    """The same of the lines `held_by` read, for what is made from a mapped history; '' for none."""
    return '' if span is None else f'{_HOLDS}{span[0]:.6g} to {span[1]:.6g} Hz'


def held_by(obj: Any) -> tuple[float, float] | None:
    """The lines a mapped history says it holds, Hz; None for one that says nothing."""
    comment = getattr(obj, 'comment', None) or ()
    for each in [comment] if isinstance(comment, str) else comment:
        found = _HELD.search(str(each))
        if found:
            return float(found[1]), float(found[2])
    return None


def findings(name: str, mapped: Mapped, rate: float) -> list[SpecifyFinding]:
    """That a mapped history stops under the lines its record is good to, and that it starts above a
    band of the map that gives a level alone, where it does."""
    over, asked = mapped.reach, USABLE * rate
    out = []
    if over.below:
        spans = tuple((low, high) for _route, low, high in over.below)
        why = f'Under it the map is by {_levels(over)}, which gives a level and no waveform'
        out.append(SpecifyFinding.of(
            'history_starts_above_band', record_name=name, bands=spans,
            measured=over.low, unit='Hz', measure='the lowest line mapped',
            facts={'routes': [route for route, _low, _high in over.below]},
            effect=f'{why}. What is made from the history holds down to there, and what is under it is '
                   'left out and not estimated.',
            details={'sheet': (
                f'The motion of the component against time was mapped {over.said}. {why}. The shock '
                'response, the replication or the tones made from it hold no motion under that.')}))
    if over.high >= asked * (1.0 - 1e-6):
        return out
    why = (f'The band above it is by {ROUTE_SAID[over.stops]}, which gives a level and no waveform'
           if over.stops else 'The map gives no waveform above it' if over.again is None
           else f'The map gives nothing from there to {hertz(over.again)}')
    if over.again is not None:
        why += (f'. It gives a waveform again from {hertz(over.again)}, which is not used, as a history '
                'is mapped over one unbroken band')
    return [*out, SpecifyFinding.of(
        'history_stops_below_band', record_name=name, bands=((over.high, asked),),
        measured=over.high, unit='Hz', measure='the highest line mapped', limit=asked,
        facts={'stops_at': over.stops, 'from': over.low},
        effect=f'{why}. What is made from the history holds up to there, and what is above it is '
               'left out and not estimated.',
        details={'sheet': (
            f'The motion of the component against time was mapped {over.said}, and the record is good to '
            f'{hertz(asked)}. {why}. The shock response, the replication or the tones made from it hold no '
            'motion above that.')})]


def _levels(over: Reach) -> str:
    """The bands under a reach that give a level alone, in words: how each is reached, and over what."""
    return ' and '.join(f'{ROUTE_SAID[route]} {cm.span_said(low, high)}'
                        for route, low, high in over.below)


#: the kinds of finding what a waveform through a map rests on is told by
OF_WAVEFORMS = ('history_stops_below_band', 'history_starts_above_band', 'map_level_not_the_shocks',
                'map_on_pyroshock', 'lines_outside_mapped_band')
#: the routes whose matrix is of a structure at the level it was measured or modeled at
OF_A_LEVEL = ('modal', *cm.BY_FRFS)


def on_a_shock(held: cm.ComponentMap, name: str, over: Reach) -> list[SpecifyFinding]:
    """That a shock went through a map made at another level, by the bands it went through; none
    where every one is direct or a rigid body."""
    pieces = [each for each in over.pieces if held.bands[each.band]['route'] in OF_A_LEVEL]
    if not pieces:
        return []
    of = list(dict.fromkeys(_basis(held.bands[each.band]) for each in pieces))
    spans = ', '.join(cm.span_said(each.low, each.high) for each in pieces)
    what = (f'the map is of {" and of ".join(of)}. At the level of a shock joints slip and close, '
            'so the frequencies and the damping may be others')
    return [SpecifyFinding.of(
        'map_level_not_the_shocks', record_name=name, facts={'of': of},
        bands=tuple((each.low, each.high) for each in pieces),
        effect=f'{what[0].upper()}{what[1:]}, and the mapped shock is off where they are.',
        details={'sheet': (
            f'The shock was taken to the component, {spans}, by a map that was not made at its level: '
            f'{what}.')})]


def _basis(band: Mapping[str, Any]) -> str:
    """What a band rests on, in words: a run, a test or a model."""
    held = band['conditions']
    if band['route'] == 'modal':
        return {'model': 'a model', 'test': 'a modal test'}.get(held.get('shapes_from'), 'mode shapes')
    if band['route'] == 'predicted':
        return f'a model, {held["read"]}'
    return f'a {"simulated " if cm.of_simulated(band) else ""}lab run, {held["read"]}'


#: why a map says little of a pyroshock, whatever the record: nothing was measured to say it
NEAR_ITS_SOURCE = ('Near its source a pyroshock is a stress wave in the structure at frequencies far above '
                   'its first modes, and a map between points of a structure in vibration says little of it')


def on_a_pyroshock(name: str) -> SpecifyFinding:
    """That a record marked a pyroshock came to the component through a map."""
    return SpecifyFinding.of(
        'map_on_pyroshock', record_name=name,
        effect=f'{NEAR_ITS_SOURCE}. Measure at the component, or take the mapped shock as an estimate.',
        details={'sheet': (
            f'The shock is a pyroshock and was taken to the component by a map. {NEAR_ITS_SOURCE}.')})


def outside(name: str, held: tuple[float, float], low: float, high: float) -> SpecifyFinding | None:
    """That a spectrum from `low` to `high` Hz has lines past those its mapped history holds; None
    where it has none."""
    bands = tuple((a, b) for a, b in ((low, min(held[0], high)), (max(held[1], low), high))
                  if b > a * (1.0 + 1e-6))
    if not bands:
        return None
    said = ' and '.join(hertz(a, b) for a, b in bands)
    return SpecifyFinding.of(
        'lines_outside_mapped_band', record_name=name, bands=bands,
        facts={'mapped': list(held)},
        effect=f'The history holds motion from {hertz(*held)} alone. A line outside that, {said}, is what '
               'the motion inside it does there, and not the level of the event.',
        details={'sheet': (
            f'The spectrum has lines at {said}, outside the {hertz(*held)} that was mapped to the '
            'component. The level there is not that of the event.')})


def said(mapped: Mapped, rate: float) -> list[str]:
    """How the history was mapped and what was left out of it, a sentence each."""
    if mapped.exact:
        out = ['one matrix holds over every line of the record, so it was applied to each sample']
    else:
        ends = max((max(run.rise, run.fall) for run in mapped.runs), default=0) / rate
        out = [(f'each unbroken run was mapped line by line, with the map\'s own phase and no delay '
               f'added; its ends were tapered over up to {ends:.3g} s, and bands blended over '
               f'{EDGE:.3g} octave, this project\'s own')]
        if mapped.reach.low > 0.0:
            why = (f'where the map is by {_levels(mapped.reach)}, a level and no waveform'
                   if mapped.reach.below else 'where the map begins')
            out.append(f'nothing is mapped under {hertz(mapped.reach.low)}, {why}, and the '
                       'motion there is left out')
    if mapped.in_taper:
        out.append('a marked event begins or ends where its run does, so there is no room there to taper '
                   'clear of it')
    if len(mapped.runs) > 1 or mapped.short:
        out.append(f'{count_of(len(mapped.runs), "unbroken run")} mapped apart: a gap is not mapped across'
                   + (f', and {count_of(mapped.short, "run")} too short to map left out'
                      if mapped.short else ''))
    return out
