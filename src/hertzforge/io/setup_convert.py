"""Conversions between a control test's tables and the analysis objects
they describe, written once, both ways.

The control service is configured in its own forms: a Random profile of
breakpoints in g²/Hz, a Sine profile of rows in g, in/s or inches peak
to peak, an SRS target of points in g, a classical pulse of a shape, a
peak in g and a duration in milliseconds, a TWR reference of samples in
the control channel's unit. The analysis side holds the same
requirements as objects, in SI: a `Specification`, a
`SineSweepSpecification`, a `ShockSpecification`, a `ClassicalPulse`, a
`TransientSpecification`. Each function here goes one way between them;
the run converter (`io.run_convert`) uses the same functions to turn a
run's setup into objects, and the seeds (`io.seeds`) use their inverses
to fill a test's setup from an object.

Units are never implied. Every scale comes from the package's unit code
(`units.si_transform`): `G` is one g in m/s², `IPS` one inch a second
in m/s, `INCH` one inch in metres; a profile's value in inches peak to
peak is twice the peak displacement. A band in decibels is a ratio of
amplitudes (20 log10) on a Sine profile and an SRS target, and of
densities (10 log10) on a Random profile, as the control service reads
each.

What a test cannot control to is refused with the reason
(`ConversionRefused`), never adapted: a Random profile is one
autospectrum, so a specification with cross terms or with channels at
different levels is refused; a Sine test plays one tone at one rate on
one law; the SRS module holds one band over its target, at maximax.

Tolerance: a conversion there and back gives the same numbers within
`TOLERANCE` (relative) and its bands within `DB_TOLERANCE`; a recognized
classical pulse is within `PULSE_TOLERANCE` of the waveform it was read
from, as a share of its peak.
"""

from __future__ import annotations

import itertools
import os
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from hertzforge.core.ranges import hertz, lasting
from hertzforge.core.wording import count_of, kind_said

from ..core.limit_words import pair_word
from ..units import UNKNOWN, dimension_of, si_transform

#: one g, in m/s²
G = si_transform('g')[0]
#: one inch a second, in m/s
IPS = si_transform('inch/s')[0]
#: one inch, in metres
INCH = si_transform('inch')[0]

#: a round trip agrees to this, relative
TOLERANCE = 1e-6
#: bands agree, and a band is read as one band, to this many decibels
DB_TOLERANCE = 1e-4
#: two amplitudes each rounded to seven digits give the decibels between them to within this
LEVEL_DIGITS_DB = 1e-5
#: a waveform is a classical pulse when it is within this share of its
#: peak of the pulse read from it, at every sample
PULSE_TOLERANCE = 0.02

#: a reference longer than this many samples is imported as a file
MOST_REFERENCE_SAMPLES = 1 << 20

#: the density dimension a Random profile is of
_ACCEL_DENSITY = 'acceleration**2/frequency'

#: a Sine profile row's quantity, by the dimension of the analysis
#: object, and the factor from the row's value to SI peak
SINE_QUANTITIES = {'acceleration': ('accel_g', G),
                   'velocity': ('velocity_ips', IPS),
                   # a row's displacement is peak to peak; the analysis holds the peak
                   'displacement': ('disp_pp_in', INCH / 2.0)}

#: a classical pulse's shape in the analysis, by its name on the wire
PULSE_SHAPES = {'half_sine': 'half-sine', 'terminal_peak_sawtooth': 'sawtooth',
                'trapezoid': 'trapezoid'}


class ConversionRefused(ValueError):
    """An object a test cannot control to, or a table no analysis object
    holds, with the reason in words."""


def _close(a: Any, b: Any, rtol: float = TOLERANCE) -> bool:
    return bool(np.allclose(np.asarray(a, dtype=float), np.asarray(b, dtype=float),
                            rtol=rtol, atol=0.0))


def _band(values: Sequence[float] | None, default: Sequence[float]) -> tuple[float, float]:
    """A wire band `[below, above]`, positive decibels."""
    below, above = values if values is not None else default
    return float(below), float(above)


def _db_pairs(target: np.ndarray, lower: np.ndarray, upper: np.ndarray,
              per: float) -> np.ndarray:
    """`[below, above]` in decibels at each point: `per` 20 for
    amplitudes, 10 for densities."""
    with np.errstate(divide='ignore', invalid='ignore'):
        below = per * np.log10(target / lower)
        above = per * np.log10(upper / target)
    return np.stack([below, above], axis=-1)


def _uniform(pairs: np.ndarray) -> bool:
    return bool(len(pairs) and np.all(np.abs(pairs - pairs[0]) <= DB_TOLERANCE))


def _stated_db(value: float) -> float:
    """The decibels a limit was stated in. An object holds the level the limit comes to, and a
    level kept to seven digits, as a file in single precision keeps it, gives a stated 4 dB back
    as 4.000002: what is nearer a whole millidecibel than such levels can tell is that number.
    Any other value is carried to the microdecibel."""
    stated = round(float(value), 3)
    return stated if abs(value - stated) <= LEVEL_DIGITS_DB else round(float(value), 6)


def _wire_db(pair: Sequence[float]) -> list[float]:
    """A band as the wire carries it."""
    return [_stated_db(pair[0]), _stated_db(pair[1])]


# ---- Random: a profile and a Specification ---------------------------------------------------

def specification_from_random_profile(profile: Mapping[str, Any], channels: Sequence[str],
                                      comment: str = '') -> Any:
    """A Random profile (its breakpoints in g²/Hz, a level at every row)
    as the analysis holds a target: a `Specification` asked of each of
    `channels`, in SI, its alarm band as the warning limits and its abort
    band as the abort limits. A row's bands hold from that row to the
    next, the profile's own where a row has none, as the control service
    reads them.

    Raises
    ------
    ConversionRefused
        When a row gives no level (a slope row: resolve the profile
        first) or there are no channels.
    """
    from ..core.author import SpecificationDraft

    points = [p for p in profile.get('breakpoints') or [] if isinstance(p, Mapping)]
    if len(points) < 2:
        raise ConversionRefused('the profile has fewer than two breakpoints')
    try:
        frequencies = [float(p['freq_hz']) for p in points]
        levels = [float(p['psd_g2_hz']) for p in points]
    except (KeyError, TypeError, ValueError) as error:
        raise ConversionRefused('the profile does not give every breakpoint as freq_hz and '
                                'psd_g2_hz') from error
    if not channels:
        raise ConversionRefused('no channel holds the profile')
    scale = G ** 2

    def band(name: str, default: Sequence[float]) -> list[tuple[float, float]]:
        # the wire's [below, above] in positive dB, as the draft holds a
        # band: signed, below the target negative
        own = profile.get(name, default)
        return [(-float(below), float(above))
                for below, above in (p.get(name) or own for p in points[:-1])]

    warning, abort = band('alarm_db', (3.0, 3.0)), band('abort_db', (6.0, 6.0))
    draft = SpecificationDraft(
        channels=list(channels), dims=['acceleration'] * len(channels),
        frequencies=frequencies, levels=[[v * scale for v in levels] for _ in channels],
        bands=[{'warning': warning, 'abort': abort,
                'symmetric': all(lo == -hi for lo, hi in warning + abort),
                'uniform': len(set(warning)) == 1 and len(set(abort)) == 1}
               for _ in channels])
    spec = draft.make(comment or 'a Random profile')
    spec.ordinate_unit = ['g'] * spec.num_records
    return spec


def _has_limit(spec: Any, kind: str, record: int) -> bool:
    """Whether `spec` gives both sides of its `kind` ('warning' or
    'abort') limit at `record`, somewhere in its band."""
    sides = [spec.limits.get(f'{kind}_{side}') for side in ('lower', 'upper')]
    return all(s is not None and np.isfinite(np.real(s[record])).any() for s in sides)


def _curve(values: Any) -> bool:
    """Whether one side of a limit is given, somewhere along it."""
    return values is not None and bool(np.isfinite(np.real(np.asarray(values))).any())


def _one_sided(kind: str, given: Mapping[str, tuple[Any, Any]], every: bool = False
               ) -> list[dict[str, Any]]:
    """What is not filled of a specification's `kind` limits at the channels in `given`
    ({channel: (lower, upper)}): the limits with one side alone, which no test here holds, and,
    where the test takes them at `every` channel or none, those the other channels lack. An
    entry each of `dofs`, `said` and the `facts` it says; none where every limit is filled, or there is none."""
    word, out = pair_word(kind), []
    for side, k in (('upper', 1), ('lower', 0)):
        dofs = [dof for dof, pair in given.items() if _curve(pair[k]) and not _curve(pair[1 - k])]
        if dofs:
            other = 'lower' if side == 'upper' else 'upper'
            out.append({'dofs': dofs, 'facts': {'limit': kind, 'side': side}, 'said': (
                f'The specification has an {side} {word} limit at {", ".join(dofs)} and no '
                f'{other} one, and the test holds both: nothing is filled in for it, and the '
                f'draft keeps its own {word} band. Set it yourself.').replace('an lower',
                                                                             'a lower')})
    whole = [dof for dof, (lower, upper) in given.items() if _curve(lower) and _curve(upper)]
    if every and whole and len(whole) < len(given):
        out.append({'dofs': whole, 'facts': {'limit': kind, 'side': 'both'}, 'said': (
            f'The specification has an {word} band at {", ".join(whole)} and at no other '
            f'channel, and the seed fills one at every control or none: the draft keeps its own '
            f'{word} bands. Set them yourself.')})
    return out


def _of_tone(name: str, entry: Mapping[str, Any]) -> dict[str, Any]:
    """An entry of `_one_sided` as one tone's."""
    return {**entry, 'said': f'{name}: {entry["said"]}', 'facts': {**entry['facts'], 'tone': name}}


def _record_sides(spec: Any, kind: str, record: int) -> tuple[Any, Any]:
    """The lower and the upper `kind` limit of one record, None for one there is not."""
    lower, upper = (spec.limits.get(f'{kind}_{side}') for side in ('lower', 'upper'))
    return (None if lower is None else lower[record], None if upper is None else upper[record])


def _tone_sides(tone: Any, kind: str, column: int) -> tuple[Any, Any]:
    """The lower and the upper `kind` limit of a tone at one of its channels, as
    `_record_sides`."""
    lower, upper = (tone.limits.get(f'{kind}_{side}') for side in ('lower', 'upper'))
    return (None if lower is None else lower[:, column],
            None if upper is None else upper[:, column])


def _alike(curves: Sequence[Any]) -> bool:
    """Whether every curve is the first, with a gap where it has one."""
    first = np.real(np.asarray(curves[0]))
    return all(np.allclose(np.real(np.asarray(each)), first, rtol=TOLERANCE, atol=0.0,
                           equal_nan=True) for each in curves)


def _read_at(dofs: Sequence[str], channel: str | None, levels: Sequence[Any],
             limits: Mapping[str, Sequence[Any]], test: str) -> tuple[int, list[str]]:
    """Which of a specification's channels a test of one profile is read at, by its place among
    `dofs`, and what to say of it. The channel named; with none named, any of channels that ask
    for the same, levels and limits, which is said; refused where they do not."""
    if channel is not None:
        if channel not in dofs:
            raise ConversionRefused(f'it asks for nothing at {channel}; its channels are '
                                    f'{", ".join(dofs)}')
        return list(dofs).index(channel), []
    if len(dofs) == 1:
        return 0, []
    differ = ('levels' if not _alike(levels) else
              'limits' if not all(_alike(each) for each in limits.values()) else None)
    if differ:
        raise ConversionRefused(
            f'its {len(dofs)} channels ({", ".join(dofs[:4])}{", ..." * (len(dofs) > 4)}) ask '
            f'for different {differ}, and a {test} test controls every control channel to one '
            'profile; choose one channel')
    return 0, [f'its {len(dofs)} channels ask for the same, so one profile is filled for all']


#: the most lines a reference matrix is made on, those of a frame of 2^20 points
#: (`module_lines.LONGEST_FRAME`). This project's own
MOST_REFERENCE_LINES = (1 << 19) + 1


def no_gap(frequency: Any, levels: Sequence[Any]) -> None:
    """Refuse levels with none at a line inside the band they are stated over: a test joins its
    points, and would play a level there that nobody stated. Lines with no level under and over
    the band are how a file holds a band narrower than its lines, and are no gap."""
    f = np.asarray(frequency, dtype=float)
    held = np.array([np.isfinite(each) & (np.asarray(each) > 0.0) for each in levels])
    written = np.flatnonzero(held.any(axis=0) & (f > 0.0)) if held.size else []
    if not len(written):
        return
    none = np.zeros(f.size, dtype=bool)
    none[written[0]:written[-1] + 1] = ~held.all(axis=0)[written[0]:written[-1] + 1]
    edges = np.flatnonzero(np.diff(np.concatenate([[0], none.astype(int), [0]])))
    bands = [(float(f[a]), float(f[b - 1])) for a, b in edges.reshape(-1, 2)]
    if bands:
        said = [f'at {hertz(a)}' if a == b else f'from {hertz(a, b)}' for a, b in bands]
        raise ConversionRefused(
            f'it has no level {", ".join(said[:4])}{", ..." * (len(said) > 4)}, inside its band, '
            f'{hertz(float(f[written[0]]), float(f[written[-1]]))}; a test would join the levels '
            'on either side across it. State a level there, or make a specification of each band')


def all_numbers(history: Any, records: Sequence[int]) -> None:
    """Refuse a waveform with a sample missing or infinite, and say where the first is."""
    for k in records:
        bad = np.flatnonzero(~np.isfinite(np.asarray(history.ordinate[k])))
        if len(bad):
            at, value = int(bad[0]), history.ordinate[k][bad[0]]
            raise ConversionRefused(
                f'{history.response_dof[k]} holds a value that is not a finite number: sample '
                f'{at + 1:,}, at {lasting(float(history.abscissa[at]))}, is '
                f'{"missing" if np.isnan(value) else "infinite"}'
                + (f', and {count_of(len(bad) - 1, "sample")} after it' if len(bad) > 1 else ''))


def random_profile(spec: Any, channel: str | None = None, *,
                   floor: bool = False) -> dict[str, Any]:
    """The Random profile a `Specification` asks for: its breakpoints in
    g²/Hz and its bands as decibels, the inverse of
    `specification_from_random_profile`.

    Parameters
    ----------
    spec : Specification
        Autospectra of acceleration, with no cross term.
    channel : str, optional
        The channel whose autospectrum is the profile. Needed when the
        channels' autospectra differ.

    Returns
    -------
    dict
        `breakpoints` (rows of `freq_hz` and `psd_g2_hz`, with a row's
        own `alarm_db` or `abort_db` where the bands vary), `alarm_db`
        and `abort_db` (one band for the profile, or None where the bands
        vary or the specification has no such limit), `channel` (the
        channel read), `limits` (which kinds the specification gave) and
        `notes` (what the reading did, in words). With `floor` the
        specification is a Mixed Mode floor, and its narrowbands are
        left to `mixed_parts`.

    Raises
    ------
    ConversionRefused
        For an object that is not a random specification, has cross
        terms or (unless `floor`) narrowbands, is not of acceleration, or whose channels
        differ when no channel is named.
    """
    from ..core.author import SpecificationDraft
    from ..core.data import Specification, autospectrum

    if not isinstance(spec, Specification):
        raise ConversionRefused(f'{kind_said(spec)} is not a random specification')
    if getattr(spec, 'narrowbands', None) and not floor:
        raise ConversionRefused('it holds narrowbands, which a Random test does not play; it '
                                'seeds Mixed Mode')
    autos = [i for i in range(spec.num_records) if autospectrum(spec, i)]
    if len(autos) != spec.num_records:
        raise ConversionRefused('it holds cross terms between channels, which a Random test '
                                'does not control; it seeds MIMO Random')
    for i in autos:
        dim = spec.ordinate_dim[i]
        if dim == UNKNOWN:
            raise ConversionRefused(f'{spec.response_dof[i]} has no declared units; declare '
                                    'them first')
        if dim != _ACCEL_DENSITY:
            raise ConversionRefused(f'{spec.response_dof[i]} is a density of {dim}, and a '
                                    'Random profile is of acceleration (g²/Hz)')
    dofs = [spec.response_dof[i] for i in autos]
    at, said = _read_at(dofs, channel, [spec.ordinate[i] for i in autos],
                        {key: [held[i] for i in autos] for key, held in spec.limits.items()},
                        'Mixed Mode' if floor else 'Random')
    channel, record = dofs[at], autos[at]
    no_gap(spec.abscissa, [np.real(spec.ordinate[record])])
    try:
        draft = SpecificationDraft.from_specification(spec, channels=[channel])
    except ValueError as error:
        raise ConversionRefused(str(error)) from error
    notes = list(draft.notes)
    if draft.form == 'lines':
        draft = draft.to_breakpoints()
        notes = list(draft.notes)
    levels = np.asarray(draft.levels[0], dtype=float) / G ** 2
    rows: list[dict[str, Any]] = [{'freq_hz': float(f), 'psd_g2_hz': float(v)}
                                  for f, v in zip(draft.frequencies, levels, strict=True)]
    out: dict[str, Any] = {'breakpoints': rows, 'alarm_db': None, 'abort_db': None,
                           'channel': channel, 'limits': [], 'notes': [*notes, *said],
                           'not_held': []}
    for kind, wire in (('warning', 'alarm_db'), ('abort', 'abort_db')):
        out['not_held'] += _one_sided(kind, {channel: _record_sides(spec, kind, record)})
        if not _has_limit(spec, kind, record):
            continue
        out['limits'].append(kind)
        pairs = np.array([(-lo, hi) for lo, hi in draft.bands[0][kind]], dtype=float)
        if np.any(pairs < 0):
            raise ConversionRefused(f'its {pair_word(kind)} limit crosses the target, so it is no band '
                                    'around it')
        if _uniform(pairs):
            out[wire] = _wire_db(pairs[0])
        else:
            for row, pair in zip(rows, pairs, strict=False):
                row[wire] = _wire_db(pair)
    return out


# ---- Sine: a profile and a SineSweepSpecification --------------------------------------------

def sine_tone(test: Mapping[str, Any], frequencies: Any, target: Any,
              limits: Mapping[str, Any], columns: int, name: str = 'Tone 1') -> Any:
    """The tone a Sine test plays, as the analysis holds one: a sweep is
    one pass across its band in the direction it starts, at its rate on
    its law; a dwell holds its frequency for its time. `frequencies` (Hz)
    and `target` (SI peak) are the profile at its points, `limits` the
    curves {'warning_lower': values, ...} at the same points, each asked
    of `columns` control channels alike.

    Raises
    ------
    ConversionRefused
        For a test that is neither a sweep nor a dwell.
    """
    from ..core.sine import LINEAR, LOG, SineTone

    kind = test.get('kind')
    frequencies = np.asarray(frequencies, dtype=np.float64)
    target = np.asarray(target, dtype=np.float64)

    def held(values: Any) -> np.ndarray:
        return np.tile(np.asarray(values, dtype=np.float64)[:, np.newaxis], (1, columns))

    if kind == 'dwell':
        dwell = test.get('dwell') or test.get('end') or {}
        frequency = float(test['freq_hz'])
        seconds = (float(dwell['seconds']) if 'seconds' in dwell
                   else float(dwell.get('cycles', 0)) / frequency)
        at = np.interp(frequency, frequencies, target)
        return SineTone.dwell(name, frequency, np.full(columns, at), seconds,
                              **{k: np.full(columns, np.interp(frequency, frequencies, v))
                                 for k, v in limits.items()})
    if kind != 'sweep':
        raise ConversionRefused(f'a {kind or "Sine"} test plays no one tone the analysis holds')
    rate = test.get('rate') or {}
    law = LOG if rate.get('law') == 'log' else LINEAR
    speed = float(rate['oct_per_min'] if law == LOG else rate['hz_per_s'])
    order = np.argsort(frequencies)
    if test.get('direction') == 'down':
        order, speed = order[::-1], -speed
    return SineTone(name, 0.0, frequencies[order], held(target[order]),
                    [law] * (len(order) - 1), [speed] * (len(order) - 1),
                    **{k: held(np.asarray(v, dtype=np.float64)[order])
                       for k, v in limits.items()})


def sine_specification_from_profile(profile: Mapping[str, Any], test: Mapping[str, Any],
                                    channels: Sequence[str], comment: str = '') -> Any:
    """A Sine profile and its test as a `SineSweepSpecification`: the
    rows' values in SI, the bands (a row's own, else the profile's; a
    segment takes its left row's, as the control service reads it) as
    the tone's warning and abort curves at the rows.

    Raises
    ------
    ConversionRefused
        For rows of more than one quantity, which no one tone holds.
    """
    from ..core.sine import SineSweepSpecification

    rows = [r for r in profile.get('rows') or [] if isinstance(r, Mapping)]
    quantities = {r.get('quantity') for r in rows}
    if len(rows) < 2 or len(quantities) != 1:
        raise ConversionRefused('a tone holds rows of one quantity, at least two of them')
    quantity = quantities.pop()
    found = [(dim, scale) for dim, (q, scale) in SINE_QUANTITIES.items() if q == quantity]
    if not found:
        raise ConversionRefused(f'{quantity!r} is no Sine quantity')
    dim, scale = found[0]
    frequencies = np.array([float(r['freq_hz']) for r in rows])
    target = np.array([float(r['value']) for r in rows]) * scale
    limits = {}
    for kind, wire, default in (('warning', 'alarm_db', (1.5, 1.5)),
                                ('abort', 'abort_db', (3.0, 3.0))):
        own = _band(profile.get(wire), default)
        bands = [_band(r.get(wire), own) for r in rows[:-1]]
        bands.append(bands[-1])
        below = np.array([b for b, _a in bands])
        above = np.array([a for _b, a in bands])
        limits[f'{kind}_lower'] = target * 10.0 ** (-below / 20.0)
        limits[f'{kind}_upper'] = target * 10.0 ** (above / 20.0)
    tone = sine_tone(test, frequencies, target, limits, len(channels))
    unit = {'acceleration': 'm/s**2', 'velocity': 'm/s', 'displacement': 'm'}[dim]
    return SineSweepSpecification([tone], list(channels), ordinate_dim=dim, ordinate_unit=unit,
                                  comment=comment or 'a Sine profile')


def sine_profile(spec: Any, channel: str | None = None) -> dict[str, Any]:
    """The Sine profile and test a `SineSweepSpecification` asks for at
    `channel`, which is named when its channels differ: the inverse of
    `sine_specification_from_profile`.

    Returns
    -------
    dict
        `rows` (`freq_hz`, `quantity`, `value`, with a row's own bands
        where they vary), `alarm_db` and `abort_db` (one band, or None),
        `test` (a sweep of one pass at its rate on its law, or a dwell),
        `limits` (which kinds the tone gave), `not_held` (those it gave
        that the test does not hold) and `notes`.

    Raises
    ------
    ConversionRefused
        For several tones at once, channels that differ when none is named,
        a sweep that changes law or rate or turns back, a dwell inside a
        sweep, or a quantity a Sine profile does not hold.
    """
    from ..core.sine import LOG, SineSweepSpecification

    if not isinstance(spec, SineSweepSpecification):
        raise ConversionRefused(f'{kind_said(spec)} is not a sine specification')
    if len(spec.tones) != 1:
        raise ConversionRefused(f'it plays {count_of(len(spec.tones), "tone")} at once, and a '
                                f'Sine test '
                                'plays one; Mixed Mode plays several')
    if spec.ordinate_dim not in SINE_QUANTITIES:
        raise ConversionRefused(f'it is in {spec.ordinate_dim}, which a Sine profile does not '
                                'hold (acceleration, velocity or displacement)')
    quantity, scale = SINE_QUANTITIES[spec.ordinate_dim]
    tone = spec.tones[0]
    amplitude = tone.amplitude
    dofs = [str(dof) for dof in spec.response_dof]
    column, notes = _read_at(dofs, channel, list(amplitude.T),
                             {key: list(held.T) for key, held in tone.limits.items()}, 'Sine')
    if tone.start_time:
        notes.append(f'the tone starts {tone.start_time:g} s into its test; the Sine test '
                     'starts it at once')
    n = len(tone.frequency)
    if n == 2 and tone.is_dwell(0):
        order = np.array([0, 1])
        test: dict[str, Any] = {'kind': 'dwell', 'freq_hz': float(tone.frequency[0]),
                                'end': {'seconds': float(f'{tone.duration():.9g}')}}
    else:
        if any(tone.is_dwell(s) for s in range(n - 1)):
            raise ConversionRefused('its tone holds a dwell inside a sweep, which a Sine test '
                                    'does not play')
        laws = {int(t) for t in tone.segment_type}
        rates = np.abs(tone.segment_rate)
        steps = np.sign(np.diff(tone.frequency))
        if len(laws) != 1 or not _close(rates, rates[0]):
            raise ConversionRefused('its tone changes its sweep law or rate, and a Sine test '
                                    'sweeps at one rate on one law')
        if len(set(steps)) != 1:
            raise ConversionRefused('its tone turns back, and a Sine test sweeps one way at a '
                                    'time')
        law = laws.pop()
        down = steps[0] < 0
        order = np.argsort(tone.frequency)
        rate = ({'law': 'log', 'oct_per_min': float(rates[0])} if law == LOG
                else {'law': 'linear', 'hz_per_s': float(rates[0])})
        test = {'kind': 'sweep',
                'band_hz': [float(tone.frequency.min()), float(tone.frequency.max())],
                'rate': rate, 'start_hz': float(tone.frequency[0]),
                'direction': 'down' if down else 'up', 'end': {'sweeps': 1}}
    frequency = tone.frequency[order]
    target = amplitude[order, column]
    if not (np.isfinite(target).all() and (target > 0.0).all()):
        raise ConversionRefused('its tone has no level at a point of its sweep, and a test would '
                                'join the levels on either side across it')
    rows: list[dict[str, Any]] = [{'freq_hz': float(f), 'quantity': quantity,
                                   'value': float(v / scale)}
                                  for f, v in zip(frequency, target, strict=True)]
    out: dict[str, Any] = {'rows': rows, 'alarm_db': None, 'abort_db': None, 'test': test,
                           'limits': [], 'notes': notes, 'not_held': []}
    for kind, wire in (('warning', 'alarm_db'), ('abort', 'abort_db')):
        lower, upper = _tone_sides(tone, kind, column)
        out['not_held'] += _one_sided(kind, {dofs[column]: (lower, upper)})
        if not (_curve(lower) and _curve(upper)):
            continue
        out['limits'].append(kind)
        pairs = _db_pairs(target, lower[order], upper[order], 20.0)
        if not np.all(np.isfinite(pairs)) or np.any(pairs < 0):
            raise ConversionRefused(f'its {pair_word(kind)} limit is no band around the tone')
        segments = pairs[:-1] if len(pairs) > 1 else pairs
        if _uniform(pairs):
            out[wire] = _wire_db(pairs[0])
        else:
            notes.append(f'its {pair_word(kind)} band varies; each row holds its own, from that row to '
                         'the next')
            for row, pair in zip(rows, segments, strict=False):
                row[wire] = _wire_db(pair)
    return out


def motion_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """A Sine profile's rows in g with each stretch of constant displacement or velocity as a row
    of that quantity, the way the module writes one. The test is the same: between two rows in g
    the control service follows a straight line on logarithms, which is what a constant
    displacement or velocity is in acceleration, and from a row to one of another quantity it
    holds the first row's value. A stretch after a slope that holds nothing constant stays in g,
    since the slope needs a row in g at its end."""
    rows = [dict(row) for row in rows]
    if len(rows) < 2 or any(row['quantity'] != 'accel_g' for row in rows):
        return rows
    w = 2.0 * np.pi * np.array([row['freq_hz'] for row in rows])
    level = np.array([row['value'] for row in rows]) * G
    values = {'accel_g': level / G, 'velocity_ips': level / w / IPS,
              'disp_pp_in': level / w ** 2 / (INCH / 2.0)}

    def held(a: int, b: int, among: Sequence[str]) -> str | None:
        return next((each for each in among if abs(
            20.0 * np.log10(values[each][b] / values[each][a])) <= DB_TOLERANCE), None)

    def bands(k: int) -> tuple[Any, Any]:
        return rows[k].get('alarm_db'), rows[k].get('abort_db')

    out, k, last, constant = [], 0, len(rows) - 1, True
    while k < last:
        what, end = held(k, k + 1, tuple(values)), k + 1
        while what is not None and end < last and bands(end) == bands(k) \
                and held(k, end + 1, (what,)):
            end += 1
        if constant and what in ('velocity_ips', 'disp_pp_in'):
            value = float(f'{values[what][k]:.9g}')
            out.append({**rows[k], 'quantity': what, 'value': value})
            if end == last:
                out.append({**rows[last], 'quantity': what, 'value': value})
        else:
            constant = what == 'accel_g'
            out += rows[k:end] if end < last else rows[k:]
        k = end
    return out


# ---- the order a test of several shakers holds its controls in -------------------------------

def _places(dofs: Sequence[str], order: Sequence[str] | None) -> list[int]:
    """Where each of `order` stands among a specification's `dofs`: the one place its channels are
    put in the order a test holds its controls in, by name. The specification's own order with
    none given."""
    if order is None:
        return list(range(len(dofs)))
    if len(set(dofs)) != len(dofs) or sorted(order) != sorted(dofs):
        raise ConversionRefused(f'its channels are {", ".join(dofs)}, and the controls to fill are '
                                f'{", ".join(order)}')
    return [list(dofs).index(dof) for dof in order]


# ---- MIMO Sine: a reference at each control and a SineSweepSpecification ---------------------

def _one_channel(spec: Any, column: int) -> Any:
    """The one tone of a sine specification at one of its control channels."""
    from ..core.sine import SineSweepSpecification, SineTone

    def at(values: np.ndarray | None) -> np.ndarray | None:
        return None if values is None else values[:, [column]]

    return SineSweepSpecification(
        [SineTone(tone.name, tone.start_time, tone.frequency, at(tone.amplitude),
                  tone.segment_type, tone.segment_rate, at(tone.phase),
                  **{key: at(held) for key, held in tone.limits.items()}) for tone in spec.tones],
        [spec.response_dof[column]], spec.ordinate_dim, spec.ordinate_unit)


def mimo_sine_references(spec: Any, order: Sequence[str] | None = None) -> dict[str, Any]:
    """The reference a `SineSweepSpecification` asks for at each control of
    a MIMO Sine test: Sine's profile of its own (`sine_profile`) and its
    phase, the inverse of `specification_from_mimo_sine`. `order` names the
    channels in the order the test holds its controls in.

    Returns
    -------
    dict
        `controls`, one per control channel in `order` (the
        specification's with none given), each with `rows`, `alarm_db`, `abort_db` and `phase` (rows of
        `freq_hz` and `phase_deg`); `channels`; `test`; `in_phase`, whether
        every phase is zero, which is what a specification that says
        nothing of phase holds; and `notes`.

    Raises
    ------
    ConversionRefused
        For one control channel, for what `sine_profile` refuses of any
        channel, and for a phase the module would not join as the tone
        does: one that passes 180 degrees between two points, or one that
        changes along a linear sweep (the module joins phases on the
        logarithm of frequency).
    """
    from ..core.sine import LINEAR, SineSweepSpecification

    if not isinstance(spec, SineSweepSpecification):
        raise ConversionRefused(f'{kind_said(spec)} is not a sine specification')
    dofs = [str(dof) for dof in spec.response_dof]
    if len(dofs) < 2:
        raise ConversionRefused('it has one control channel, and nothing for several shakers to '
                                'share; it seeds Sine')
    at = _places(dofs, order)
    dofs = [dofs[k] for k in at]
    read = [sine_profile(_one_channel(spec, k)) for k in at]
    tone = spec.tones[0]
    rising = np.argsort(tone.frequency, kind='stable')
    points = [0] if read[0]['test']['kind'] == 'dwell' else list(rising)
    degrees = np.degrees(tone.phase[points][:, at])
    # above -180 and at most 180, as the module takes a phase
    wrapped = 180.0 - np.mod(180.0 - degrees, 360.0)
    steps, held = np.diff(degrees, axis=0), np.diff(wrapped, axis=0)
    for k, dof in enumerate(dofs):
        if not np.allclose(steps[:, k], held[:, k], rtol=0.0, atol=1e-6):
            raise ConversionRefused(f'its phase at {dof} passes 180 degrees between two points, '
                                    'and MIMO Sine would join them the other way round')
        if np.any(np.abs(steps[:, k]) > 1e-6) and LINEAR in set(tone.segment_type.tolist()):
            raise ConversionRefused(f'its phase changes along a linear sweep at {dof}, and MIMO '
                                    'Sine joins phases on the logarithm of frequency')
    controls = [{**{key: each[key] for key in ('rows', 'alarm_db', 'abort_db')},
                 'phase': [{'freq_hz': float(f), 'phase_deg': float(p)} for f, p in
                           zip(tone.frequency[points], wrapped[:, k], strict=True)]}
                for k, each in enumerate(read)]
    notes = list(dict.fromkeys(note for each in read for note in each['notes']))
    return {'controls': controls, 'channels': dofs, 'test': read[0]['test'],
            'in_phase': not np.any(tone.phase), 'notes': notes,
            'not_held': [found for kind in ('warning', 'abort') for found in _one_sided(
                kind, {dof: _tone_sides(tone, kind, k)
                       for k, dof in zip(at, dofs, strict=True)})]}


def specification_from_mimo_sine(controls: Sequence[Mapping[str, Any]], test: Mapping[str, Any],
                                 channels: Sequence[str], comment: str = '') -> Any:
    """MIMO Sine's `channels.controls` and test as a
    `SineSweepSpecification`: each control's profile as Sine's is read
    (`sine_specification_from_profile`), its phase at the profile's points,
    joined on the logarithm of frequency as the module joins it. Every
    profile's rows are at the same frequencies."""
    from ..core.sine import SineSweepSpecification, SineTone

    if len(controls) != len(channels):
        raise ConversionRefused(f'{count_of(len(channels), "channel")} for '
                                f'{count_of(len(controls), "control")}')
    tones = [sine_specification_from_profile(each['profile'], test, [dof]).tones[0]
             for each, dof in zip(controls, channels, strict=True)]
    first = tones[0]
    if any(not np.array_equal(tone.frequency, first.frequency) for tone in tones):
        raise ConversionRefused('the controls\' profiles have rows at different frequencies')

    def together(values: Sequence[np.ndarray]) -> np.ndarray:
        return np.concatenate(list(values), axis=1)

    phase = [np.radians(np.interp(np.log(first.frequency),
                                  np.log([row['freq_hz'] for row in each['phase']]),
                                  [row['phase_deg'] for row in each['phase']]))[:, np.newaxis]
             for each in controls]
    tone = SineTone(first.name, 0.0, first.frequency, together([t.amplitude for t in tones]),
                    first.segment_type, first.segment_rate, together(phase),
                    **{key: together([t.limits[key] for t in tones]) for key in first.limits})
    return SineSweepSpecification([tone], list(channels), ordinate_dim='acceleration',
                                  ordinate_unit='m/s**2',
                                  comment=comment or 'the MIMO Sine references')


# ---- SRS: a target and a ShockSpecification --------------------------------------------------

def shock_specification_from_target(target: Mapping[str, Any], bands: Mapping[str, Any],
                                    envelope: Mapping[str, Any] | None, channel: str,
                                    comment: str = '') -> Any:
    """An SRS target (points in g, at the bands' Q) as a
    `ShockSpecification` at `channel`, in SI, maximax, its alarm band as
    the warning limits and its abort band as the abort limits (amplitude
    decibels; the module's defaults where the envelope gives none).

    Raises
    ------
    ConversionRefused
        For a flat target, which has no points, or per-band bands, which
        are on the module's analysis bands and not on the target.
    """
    from ..core.data import ShockSpecification

    if target.get('kind') != 'breakpoints':
        raise ConversionRefused('a flat target has no points of its own')
    points = np.asarray(target.get('points') or [], dtype=float)
    if points.ndim != 2 or points.shape[0] < 2 or points.shape[1] != 2:
        raise ConversionRefused('the target has fewer than two points')
    envelope = envelope or {}
    if envelope.get('per_band'):
        raise ConversionRefused('the bands are per analysis band, not on the target')
    level = points[:, 1] * G
    limits = {}
    for kind, wire, default in (('warning', 'alarm_db', (3.0, 3.0)),
                                ('abort', 'abort_db', (9.0, 6.0))):
        below, above = _band(envelope.get(wire), default)
        limits[f'{kind}_lower'] = (level * 10.0 ** (-below / 20.0))[np.newaxis]
        limits[f'{kind}_upper'] = (level * 10.0 ** (above / 20.0))[np.newaxis]
    return ShockSpecification(
        abscissa=points[:, 0], ordinate=level[np.newaxis], response_dof=[channel],
        ordinate_dim=['acceleration'], ordinate_unit=['g'],
        comment=comment or 'an SRS target', q=bands.get('q', 10.0), kind='maximax', **limits)


#: the most bands an octave the shock modules judge at
SHOCK_BANDS_PER_OCTAVE = 24


def _band_centres(f_lo: float, count: int, per_octave: int) -> list[float]:
    """The first `count` centres of the shock modules' band grid, by the
    module's own arithmetic: each the one before times the same ratio."""
    ratio, out = 2.0 ** (1.0 / per_octave), [float(f_lo)]
    while len(out) < count:
        out.append(out[-1] * ratio)
    return out


def _to_top_band(frequency: Any) -> list[float]:
    """A shock target's frequencies, with a last one that is a band centre
    to within its rounding (one part in a million) written so that the
    shock modules take it as one.

    Both modules refuse a target whose last point is below their top band
    centre, by any amount, and step up to that centre by repeated
    multiplication, whose last digits depend on the bands an octave. The
    last frequency is the highest of those centres, so it covers the grid
    at any number of bands an octave that ends there. One that is no band
    centre is left as it is."""
    out = [float(f) for f in frequency]
    if len(out) < 2:
        return out
    octaves, near = np.log2(out[-1] / out[0]), []
    for per_octave in range(1, SHOCK_BANDS_PER_OCTAVE + 1):
        top = _band_centres(out[0], round(octaves * per_octave) + 1, per_octave)[-1]
        if np.isclose(top, out[-1], rtol=1e-6, atol=0.0) and top > out[-2]:
            near.append(top)
    if near:
        out[-1] = max(near)
    return out


#: how far from a line, in decibels, a point of a grid may stand and be of it: over the rounding of
#: a table to seven digits, and under anything a test could hold
ON_THE_LINE_DB = 1e-4


def _corners(points: list[float], level: np.ndarray) -> list[tuple[float, float]]:
    """The points the lines of a spectrum go through, on log axes, where it is straight lines
    written on a grid; every point where it is not.

    A corner between two grid points is where the lines on its two sides cross. What the corners
    give at the grid is checked against it, and the points are kept as they are where the two
    differ by more than `ON_THE_LINE_DB`."""
    x, y = np.log2(points), 20.0 * np.log10(level)
    whole = list(zip(points, map(float, level), strict=True))
    lines, first = [], 0
    while first < x.size - 1:
        last = first + 1
        while last + 1 < x.size and np.abs(y[first:last + 2] - np.interp(
                x[first:last + 2], x[[first, last + 1]], y[[first, last + 1]])).max() \
                <= ON_THE_LINE_DB:
            last += 1
        lines.append((first, last, (y[last] - y[first]) / (x[last] - x[first])))
        first = last
    # a grid interval a corner is inside is a line of its own, between two that go on past it
    kept = [each for k, each in enumerate(lines)
            if not (each[1] - each[0] == 1 and 0 < k < len(lines) - 1
                    and all(lines[at][1] - lines[at][0] > 1 for at in (k - 1, k + 1)))]
    f, db = [float(points[0])], [float(y[0])]
    for (a, b, up), (c, _d, on) in itertools.pairwise(kept):
        if b == c:
            f.append(float(points[b]))
            db.append(float(y[b]))
            continue
        if abs(up - on) < 1e-9:
            return whole
        at = (y[c] - y[a] + up * x[a] - on * x[c]) / (up - on)
        # to nine digits: what the crossing of two lines leaves after them is rounding
        f.append(float(f'{2.0 ** at:.9g}'))
        db.append(float(y[a] + up * (at - x[a])))
    f.append(float(points[-1]))
    db.append(float(y[-1]))
    if np.any(np.diff(f) <= 0.0) or np.abs(
            np.interp(x, np.log2(f), db) - y).max() > ON_THE_LINE_DB:
        return whole
    return [(hz, float(f'{10.0 ** (each / 20.0):.9g}')) for hz, each in zip(f, db, strict=True)]


def srs_target(spec: Any, channel: str | None = None, *, corners: bool = False,
               tightest: bool = False) -> dict[str, Any]:
    """The SRS target a `ShockSpecification` asks for: its points in g,
    the band they span and their Q, and its bands in decibels, the
    inverse of `shock_specification_from_target`.

    With `corners`, the points are those its lines go through and not every
    one of the grid it is written on (`_corners`), and `bands` has the
    grid's `bands_per_octave`. With `tightest`, a band that varies from
    point to point is given as its tightest, and a note says so; it is
    refused otherwise.

    Returns
    -------
    dict
        `target`, `bands` (`f_lo_hz`, `f_hi_hz`, and `q` when the
        specification states one), `alarm_db` and `abort_db` (or None
        where it has no such limit), `channel`, `limits` and `notes`.

    Raises
    ------
    ConversionRefused
        For an object that is not a shock specification, not maximax,
        not of acceleration, whose channels differ when none is named, or
        whose bands vary from point to point.
    """
    from ..core.data import ShockSpecification

    if not isinstance(spec, ShockSpecification):
        raise ConversionRefused(f'{kind_said(spec)} is not a shock specification')
    kind = str(getattr(spec, 'kind', 'maximax') or 'maximax')
    if kind != 'maximax':
        raise ConversionRefused(f'it is a {kind} SRS, and the SRS module controls to maximax')
    dofs = list(spec.response_dof)
    for i, dim in enumerate(spec.ordinate_dim):
        if dim == UNKNOWN:
            raise ConversionRefused(f'{dofs[i]} has no declared units; declare them first')
        if dim != 'acceleration':
            raise ConversionRefused(f'{dofs[i]} is of {dim}, and an SRS target is of '
                                    'acceleration (g)')
    record, notes = _read_at(dofs, channel, list(spec.ordinate),
                             {key: list(held) for key, held in spec.limits.items()}, 'SRS')
    channel = dofs[record]
    frequency = np.asarray(spec.abscissa, dtype=float)
    level = np.real(np.asarray(spec.ordinate[record], dtype=float))
    no_gap(frequency, [level])
    if not (np.isfinite(frequency).all() and np.isfinite(level).all() and (frequency > 0).all()
            and (np.diff(frequency) > 0).all() and (level > 0).all()):
        raise ConversionRefused('its points are not positive levels at ascending positive '
                                'frequencies')
    points = _to_top_band(frequency)
    bands: dict[str, Any] = {'f_lo_hz': points[0], 'f_hi_hz': points[-1]}
    if abs(points[-1] / frequency[-1] - 1.0) > 1e-9:
        notes.append(f'its last point, {frequency[-1]:.10g} Hz, is written at the band centre it '
                     f'was rounded from, {points[-1]:.10g} Hz')
    if spec.q is not None:
        bands['q'] = float(spec.q)
    else:
        notes.append('it states no Q; the setup keeps its own')
    pairs_of = list(zip(points, level, strict=True))
    if corners:
        pairs_of = _corners(points, level)
        per = _per_octave(points)
        if per:
            bands['bands_per_octave'] = per
    out: dict[str, Any] = {
        'target': {'kind': 'breakpoints',
                   'points': [[f, float(v / G)] for f, v in pairs_of]},
        'bands': bands, 'alarm_db': None, 'abort_db': None, 'channel': channel,
        'limits': [], 'notes': notes, 'not_held': []}
    for kind, wire in (('warning', 'alarm_db'), ('abort', 'abort_db')):
        out['not_held'] += _one_sided(kind, {channel: _record_sides(spec, kind, record)})
        if not _has_limit(spec, kind, record):
            continue
        out['limits'].append(kind)
        pairs = _db_pairs(level, np.real(spec.limits[f'{kind}_lower'][record]),
                          np.real(spec.limits[f'{kind}_upper'][record]), 20.0)
        if not np.all(np.isfinite(pairs)) or np.any(pairs < 0):
            raise ConversionRefused(f'its {pair_word(kind)} limit is no band around the target')
        if not _uniform(pairs):
            if not tightest:
                raise ConversionRefused(f'its {pair_word(kind)} band varies from point to point, '
                                        'and the SRS module holds one band over the target')
            least, most = pairs.min(axis=0), pairs.max(axis=0)
            out['notes'].append(
                f'its {pair_word(kind)} band varies with frequency, from '
                f'-{least[0]:.3g}/+{least[1]:.3g} to -{most[0]:.3g}/+{most[1]:.3g} dB, and the SRS '
                'module holds one band over the target: it is given the tightest, '
                f'-{least[0]:.3g}/+{least[1]:.3g} dB, at every frequency')
            pairs = least[None, :]
        out[wire] = _wire_db(pairs[0])
    return out


def _per_octave(points: Sequence[float]) -> int:
    """The whole number of points to the octave a grid has; 0 for one that has none."""
    frequency = np.asarray(points, dtype=float)
    octaves = np.diff(np.log2(frequency))
    per = round(1.0 / float(np.mean(octaves))) if len(octaves) else 0
    return per if 1 <= per <= SHOCK_BANDS_PER_OCTAVE and np.allclose(
        _band_centres(frequency[0], len(frequency), per), frequency, rtol=1e-6, atol=0.0) else 0


# ---- MIMO Shock: a target at each control and a ShockSpecification ---------------------------

def mimo_shock_target(spec: Any, order: Sequence[str] | None = None) -> dict[str, Any]:
    """The SRS target a `ShockSpecification` of several control channels
    asks for: MIMO Shock's `target`, the inverse of
    `specification_from_mimo_shock`. `order` names the channels in the
    order the test holds its controls in.

    Returns
    -------
    dict
        `target` (of kind `srs`: `bands`, a breakpoint target at each
        control with positive polarity, and `tolerance_db` when the
        specification has a tolerance band), `channels`, `abort_db` (the
        specification's abort band of each channel that has one, which
        the module does not hold: its abort is a margin over the target
        waveform's peak) and `notes`.

    Raises
    ------
    ConversionRefused
        For one control channel, for what `srs_target` refuses of any
        channel, and for tolerance bands that differ between channels:
        the module holds one for every control.
    """
    from ..core.data import ShockSpecification

    if not isinstance(spec, ShockSpecification):
        raise ConversionRefused(f'{kind_said(spec)} is not a shock specification')
    dofs = [str(dof) for dof in spec.response_dof]
    if len(set(dofs)) != len(dofs):
        raise ConversionRefused('a control channel is listed more than once')
    if len(dofs) < 2:
        raise ConversionRefused('it has one control channel, and nothing for several shakers to '
                                'share; it seeds SRS')
    at = _places(dofs, order)
    dofs = [dofs[k] for k in at]
    read = [srs_target(spec, dof) for dof in dofs]
    alarms = [each['alarm_db'] for each in read]
    if any((each is None) != (alarms[0] is None) for each in alarms) or (
            alarms[0] is not None and not np.allclose(alarms, alarms[0], rtol=0.0, atol=1e-3)):
        raise ConversionRefused('its tolerance band differs between the channels, and MIMO Shock '
                                'holds one for every control')
    notes = list(dict.fromkeys(note for each in read for note in each['notes']))
    bands = dict(read[0]['bands'])
    frequency = np.asarray(spec.abscissa, dtype=float)
    octaves = np.diff(np.log2(frequency))
    per = round(1.0 / float(np.mean(octaves))) if len(octaves) else 0
    if 1 <= per <= SHOCK_BANDS_PER_OCTAVE and np.allclose(
            _band_centres(frequency[0], len(frequency), per), frequency, rtol=1e-6, atol=0.0):
        bands['bands_per_octave'] = per
    else:
        notes.append('its lines are not a whole number an octave; the module judges at its own '
                     'bands, 3 an octave unless the setup says otherwise')
    target: dict[str, Any] = {
        'kind': 'srs', 'bands': bands,
        'controls': [{'target': each['target'], 'polarity': 'positive'} for each in read]}
    if alarms[0] is None:
        notes.append('it has no tolerance band; the module\'s own holds, 3 dB either way')
    else:
        lower, upper = alarms[0]
        if not (lower > 0 and upper > 0):
            raise ConversionRefused('its tolerance band has no width on one side of the target')
        target['tolerance_db'] = [-lower, upper]
    not_held = [found for kind in ('warning', 'abort') for found in _one_sided(
        kind, {dof: _record_sides(spec, kind, k) for k, dof in zip(at, dofs, strict=True)})]
    return {'target': target, 'channels': dofs, 'notes': notes, 'not_held': not_held,
            'abort_db': {dof: each['abort_db'] for dof, each in zip(dofs, read, strict=True)
                         if each['abort_db'] is not None}}


def specification_from_mimo_shock(target: Mapping[str, Any], channels: Sequence[str],
                                  comment: str = '') -> Any:
    """MIMO Shock's `target` of kind `srs` as a `ShockSpecification`, one
    record a control, its `tolerance_db` the tolerance band. Every
    control's breakpoints are at the same frequencies."""
    from ..core.data import ShockSpecification

    points = [np.array(each['target']['points'], dtype=float) for each in target['controls']]
    if len(points) != len(channels):
        raise ConversionRefused(f'{count_of(len(channels), "channel")} for '
                                f'{count_of(len(points), "control")}')
    if any(not np.array_equal(each[:, 0], points[0][:, 0]) for each in points):
        raise ConversionRefused('the controls\' targets have points at different frequencies')
    level = np.array([each[:, 1] for each in points]) * G
    lower, upper = target.get('tolerance_db', (-3.0, 3.0))
    return ShockSpecification(
        points[0][:, 0], level, response_dof=list(channels),
        ordinate_dim=['acceleration'] * len(points), ordinate_unit=['m/s**2'] * len(points),
        q=target['bands'].get('q', 10.0), comment=comment or 'the MIMO Shock target',
        warning_lower=level * 10 ** (lower / 20), warning_upper=level * 10 ** (upper / 20))


# ---- Classical Shock: a pulse ----------------------------------------------------------------

def classical_pulse(pulse: Mapping[str, Any]) -> Any:
    """A Classical Shock pulse on the wire as a `ClassicalPulse`: the
    peak signed in SI, the duration in seconds, a trapezoid's edge from
    its fractions.

    Raises
    ------
    ConversionRefused
        For a shape the analysis has no pulse of (haversine, initial-peak
        sawtooth, rectangle) or a trapezoid whose rise and fall differ.
    """
    from ..core.classical_pulse import ClassicalPulse

    shape = PULSE_SHAPES.get(str(pulse.get('shape')))
    if shape is None:
        raise ConversionRefused(f'a {pulse.get("shape")} pulse has no analysis shape')
    sign = -1.0 if pulse.get('polarity') == 'negative' else 1.0
    duration = float(pulse['duration_ms']) * 1e-3
    edge = None
    if shape == 'trapezoid':
        rise, fall = float(pulse.get('rise_frac') or 0.0), float(pulse.get('fall_frac') or 0.0)
        if not np.isclose(rise, fall, rtol=TOLERANCE, atol=0.0):
            raise ConversionRefused('the trapezoid rises and falls at different rates, and the '
                                    'analysis pulse has one edge')
        edge = rise * duration
    elif shape == 'sawtooth':
        edge = 0.0
    return ClassicalPulse(shape, sign * float(pulse['amplitude_g']) * G, duration, edge)


def shock_pulse(pulse: Any) -> dict[str, Any]:
    """A `ClassicalPulse` as the Classical Shock pulse on the wire, the
    inverse of `classical_pulse`: `shape`, `amplitude_g`, `duration_ms`,
    `polarity`, and a trapezoid's `rise_frac` and `fall_frac`.

    Raises
    ------
    ConversionRefused
        For a sawtooth whose fall takes time: the module's terminal-peak
        sawtooth falls at once.
    """
    wire = {v: k for k, v in PULSE_SHAPES.items()}[pulse.shape]
    out: dict[str, Any] = {'shape': wire, 'amplitude_g': abs(pulse.peak) / G,
                           'duration_ms': pulse.duration * 1e3,
                           'polarity': 'negative' if pulse.peak < 0 else 'positive',
                           'rise_frac': None, 'fall_frac': None}
    if pulse.shape == 'trapezoid':
        share = float(pulse.edge) / pulse.duration
        out['rise_frac'] = out['fall_frac'] = share
    elif pulse.shape == 'sawtooth' and pulse.edge:
        raise ConversionRefused(f'its sawtooth falls over {pulse.edge * 1e3:g} ms, and the '
                                'module\'s terminal-peak sawtooth falls at once')
    return out


def pulse_waveform(pulse: Any, rate_hz: float, before: float = 0.5) -> tuple[np.ndarray,
                                                                            np.ndarray]:
    """(time, acceleration in SI) of `pulse` sampled at `rate_hz`, with
    `before` durations of quiet before it and after it."""
    quiet = before * pulse.duration
    count = round((pulse.extent + 2 * quiet) * rate_hz) + 1
    time = np.arange(count) / rate_hz - quiet
    return time, pulse.at(time)


def pulse_of_waveform(time: Any, values: Any) -> tuple[Any, float]:
    """The classical pulse a waveform is, and how far the waveform is
    from it as a share of its peak; the shape that fits best.

    Raises
    ------
    ConversionRefused
        When the waveform is not within `PULSE_TOLERANCE` of any of the
        three shapes.
    """
    from ..core.classical_pulse import SHAPES, measure_pulse, suggest_pulse

    time = np.asarray(time, dtype=float)
    values = np.real(np.asarray(values))
    # what is no pulse at a look is refused before a fit is tried: over a recording of minutes the
    # fits take seconds, and a pulse goes one way from rest
    if not np.isfinite(values).all():
        raise ConversionRefused('its waveform is no classical pulse: samples are missing from it')
    up, down = max(float(values.max(initial=0.0)), 0.0), max(-float(values.min(initial=0.0)), 0.0)
    if min(up, down) > 0.5 * max(up, down):
        raise ConversionRefused(
            'its waveform is no classical pulse: it goes both ways, to '
            f'{100 * min(up, down) / max(up, down):.3g}% of its peak the other way')
    best, best_off = None, np.inf
    for shape in SHAPES:
        try:
            pulse = suggest_pulse(time, values, shape)
            found = measure_pulse(time, values, shape, 1.0 if pulse.peak > 0 else -1.0)
        except ValueError:
            continue
        off = float(np.max(np.abs(values - pulse.at(time - found.start))) / abs(pulse.peak))
        if off < best_off:
            best, best_off = pulse, off
    if best is None or best_off > PULSE_TOLERANCE:
        raise ConversionRefused(
            'its waveform is no classical pulse: ' + (
                'none of the shapes reads from it' if best is None else
                f'the nearest, a {best.shape}, is {100 * best_off:.3g}% of its peak away '
                f'(within {100 * PULSE_TOLERANCE:g}% is a pulse)'))
    return best, best_off


# ---- TWR: a reference and a time history -----------------------------------------------------

#: the start of the name of a temporary folder a seed's reference is written in
REFERENCE_PREFIX = 'hertzforge-reference-'


def _in_units(history: Any, record: int, units: str) -> None:
    """Refuse a record that is not of the quantity `units` measures."""
    dim, want = history.ordinate_dim[record], dimension_of(units)
    if dim == UNKNOWN:
        raise ConversionRefused(f'{history.response_dof[record]} has no declared units; '
                                'declare them first')
    if want is None or dim != want:
        raise ConversionRefused(f'{history.response_dof[record]} is of {dim}, and the control '
                                f'channel is in {units} ({want or "no quantity"})')


#: how far, as a share, a rate read off time stamps may stand from a whole number of hertz and be
#: that number: a part in a million, over what the stamps' own rounding moves it and under any
#: two rates a recorder has
RATE_TOLERANCE = 1e-6


def _sample_rate(history: Any) -> float:
    """The rate of a history's evenly spaced samples, Hz: the whole number it is within
    `RATE_TOLERANCE` of, or what its time stamps give."""
    steps = np.diff(np.asarray(history.abscissa, dtype=float))
    if len(steps) < 1 or not _close(steps, steps[0], rtol=1e-6) or steps[0] <= 0:
        raise ConversionRefused('its samples are not evenly spaced in time')
    rate = 1.0 / float(np.mean(steps))
    # stamps written to so many digits give 2047.99999992807 of a record at 2048 Hz
    whole = float(round(rate))
    return whole if whole and abs(rate / whole - 1.0) <= RATE_TOLERANCE else rate


def twr_reference(history: Any, record: int = 0, units: str = 'g', write: bool = True
                  ) -> dict[str, Any]:
    """A record of a `TimeHistory` (or `TransientSpecification`) as a TWR
    reference the control service imports as pasted text: one sample a
    line, in `units` (the control channel's), at `fs_hz`. With `write` off
    the text is not written and `text` is blank: it only says whether the
    record could be sent.

    Returns
    -------
    dict
        `text`, `fs_hz`, `units`, `samples`, `channel`.

    Raises
    ------
    ConversionRefused
        For units not declared, of another quantity than `units`, an
        abscissa that is not evenly spaced, or a record too long to send
        as text.
    """
    from ..core.data import TimeHistory

    if not isinstance(history, TimeHistory):
        raise ConversionRefused(f'{kind_said(history)} is not a time history')
    if not 0 <= record < history.num_records:
        raise ConversionRefused(f'it has no record {record}')
    _in_units(history, record, units)
    fs = _sample_rate(history)
    time = history.abscissa
    if len(time) > MOST_REFERENCE_SAMPLES:
        raise ConversionRefused(f'it holds {count_of(len(time), "sample")}; import a reference '
                                f'that long '
                                'from a file')
    all_numbers(history, [record])
    text = ''
    if write:
        values = np.real(np.asarray(history.ordinate[record])) / si_transform(units)[0]
        text = '\n'.join(f'{v:.12g}' for v in values) + '\n'
    return {'text': text, 'fs_hz': fs, 'units': units, 'samples': len(time),
            'channel': history.response_dof[record]}


def transient_from_reference(values: Any, fs_hz: float, units: str, channel: str,
                             comment: str = '') -> Any:
    """A TWR reference (samples in `units` at `fs_hz`) as a
    `TransientSpecification` at `channel`, in SI, time from its first
    sample: the inverse of `twr_reference`."""
    from ..core.data import TransientSpecification

    scale = si_transform(units)[0]
    values = np.asarray(values, dtype=float)
    return TransientSpecification(
        np.arange(len(values)) / float(fs_hz), values[np.newaxis] * scale,
        response_dof=[channel], ordinate_dim=[dimension_of(units) or UNKNOWN],
        ordinate_unit=[units], comment=comment or 'a TWR reference')


def mimo_twr_reference(history: Any, units: str = 'g', write: bool = True,
                       order: Sequence[str] | None = None) -> dict[str, Any]:
    """A `TimeHistory` (or `TransientSpecification`) of several control
    channels as a MIMO TWR reference set: a folder of its own in the
    computer's temporary files, one column a channel, in `units` (the
    control channels'), at the history's own rate and with nothing
    conditioned. The control service imports it by its path and keeps a
    copy; `transient_from_reference_set` reads it back. With `write` off
    nothing is written, and it only says whether it could be: `folder` is
    blank and `sha256` None. A column is found by its name, so the set is in
    the history's order whatever `order`, the test's controls, is.

    Returns
    -------
    dict
        `folder`, `sha256` (the set's), `fs_hz`, `units`, `samples` and
        `channels`, which are the columns' names in `order` (the history's
        with none given).

    Raises
    ------
    ConversionRefused
        For one control channel, a channel listed twice, units not
        declared or of another quantity than `units`, samples that are not
        evenly spaced, and what `drive_convert.convert_reference` refuses:
        a value that is not finite, a record too long, or a channel whose
        ends are not at rest.
    """
    import tempfile

    from ..core.data import TimeHistory
    from . import drive_convert

    if not isinstance(history, TimeHistory):
        raise ConversionRefused(f'{kind_said(history)} is not a time history')
    dofs = [str(dof) for dof in history.response_dof]
    if len(set(dofs)) != len(dofs):
        raise ConversionRefused('a control channel is listed more than once')
    if len(dofs) < 2:
        raise ConversionRefused('it has one control channel, and nothing for several shakers to '
                                'share; it seeds TWR')
    channels = [dofs[k] for k in _places(dofs, order)]
    for k in range(len(dofs)):
        _in_units(history, k, units)
    fs = _sample_rate(history)
    samples = history.ordinate.shape[1]
    if samples > drive_convert.REFERENCE_MAX_FRAMES:
        raise ConversionRefused(f'it holds {count_of(samples, "sample")} a channel, over the '
                                f'{drive_convert.REFERENCE_MAX_FRAMES} a reference may have')
    all_numbers(history, range(len(dofs)))
    if not write:
        for dof, row in zip(dofs, np.asarray(history.ordinate), strict=True):
            if not drive_convert.ends_at_rest(np.real(row)):
                raise ConversionRefused(f'{dof}: its first or last value is over '
                                        f'{drive_convert.ENDS_AT_REST:g} of its peak, so its ends '
                                        'are not at rest')
        return {'folder': '', 'sha256': None, 'fs_hz': fs, 'units': units, 'samples': samples,
                'channels': channels}
    shown = TimeHistory(np.arange(samples) / fs, np.real(np.asarray(history.ordinate)),
                        response_dof=dofs, ordinate_dim=list(history.ordinate_dim),
                        ordinate_unit=[units] * len(dofs))
    folder = os.path.join(tempfile.mkdtemp(prefix=REFERENCE_PREFIX), 'reference')
    try:
        made = drive_convert.convert_reference(
            {'specification': shown},
            [{'signal': f'object:specification:record:{k + 1}', 'name': dof}
             for k, dof in enumerate(dofs)], remove_mean=False, fix_ends=False, out=folder)
    except ValueError as error:
        os.rmdir(os.path.dirname(folder))
        raise ConversionRefused(str(error)) from error
    return {'folder': made.folder, 'sha256': made.sidecar['sha256'], 'fs_hz': fs, 'units': units,
            'samples': history.ordinate.shape[1], 'channels': channels}


def playback_drives(history: Any, name: str) -> dict[str, Any]:
    """The drives a `TimeHistory` (or `TransientSpecification`) in volts,
    called `name` in its project, holds for Playback: the analysis
    service's `drive.convert` request that writes them as a drive folder.
    Nothing is written here.

    Returns
    -------
    dict
        `params` (`drive.convert`'s), `drives` (their names, in order),
        `fs_hz`, `samples` and `at_rest`, whether every drive starts and
        ends at rest (`drive_convert.drive_at_rest`).

    Raises
    ------
    ConversionRefused
        For a record that is not a voltage: Playback plays a drive as it
        is and finds none for a requirement at a control. For units not
        declared, a name listed twice and samples that are not evenly
        spaced.
    """
    from ..core.data import TimeHistory
    from .drive_convert import drive_at_rest

    if not isinstance(history, TimeHistory):
        raise ConversionRefused(f'{kind_said(history)} is not a time history')
    dofs = [str(dof) for dof in history.response_dof]
    for dof, dim in zip(dofs, history.ordinate_dim, strict=True):
        if dim == UNKNOWN:
            raise ConversionRefused(f'{dof} has no declared units; declare them first')
        if dim != 'voltage':
            raise ConversionRefused(
                f'{dof} is of {dim}, and Playback plays a drive in volts as it is, with no loop '
                'to find the drive that gives a required response; it seeds '
                f'{"TWR" if len(dofs) == 1 else "MIMO TWR"}')
    if len(set(dofs)) != len(dofs):
        raise ConversionRefused('a drive is listed more than once')
    fs = _sample_rate(history)
    all_numbers(history, range(len(dofs)))
    return {'params': {'objects': [name], 'selections': [
                {'signal': f'object:{name}:record:{k + 1}', 'name': dof}
                for k, dof in enumerate(dofs)]},
            'drives': dofs, 'fs_hz': fs, 'samples': history.ordinate.shape[1],
            'at_rest': all(drive_at_rest(np.real(row), fs)
                           for row in np.asarray(history.ordinate))}


def transient_from_reference_set(folder: str, channels: Sequence[str] | None = None,
                                 comment: str = '') -> Any:
    """A MIMO TWR reference set's columns, or those of `channels`, as a
    `TransientSpecification` in SI: the inverse of `mimo_twr_reference`."""
    from ..core.data import TransientSpecification
    from .drive_convert import read_reference

    held = read_reference(folder)
    names = list(channels) if channels is not None else held.names
    at = [held.names.index(name) for name in names]
    units = [held.units[k] for k in at]
    return TransientSpecification(
        np.arange(len(held.values)) / held.rate_hz,
        np.array([held.values[:, k] * si_transform(unit)[0]
                  for k, unit in zip(at, units, strict=True)]),
        response_dof=names, ordinate_dim=[dimension_of(unit) or UNKNOWN for unit in units],
        ordinate_unit=units, comment=comment or 'a MIMO TWR reference')


# ---- Mixed Mode: the parts and a mixed specification -----------------------------------------

def _sweep(start: float, end: float, rate: float, mode: int) -> dict[str, Any]:
    """A sweep schedule from `start` towards `end`: the inverse of the
    run converter's reading of one (`run_convert._mixed_span`)."""
    from ..core.sine import LOG

    return {'kind': 'sweep', 'band_hz': [min(start, end), max(start, end)],
            'rate': ({'law': 'log', 'oct_per_min': float(rate)} if mode == LOG
                     else {'law': 'linear', 'hz_per_s': float(rate)}),
            'start_hz': float(start), 'direction': 'up' if end > start else 'down'}


def _tones_read_at(floor: Any, tones: Any, channel: str | None) -> tuple[int, list[str]]:
    """Which channel of its tones a Mixed Mode seed reads, by its place among theirs, and what
    to say of it: the floor's own channel where one is named, and otherwise any, where the tones
    ask for the same at every channel the floor has. Tones of one channel with no name are asked
    of every channel. Refused where the tones ask for nothing at the channel read."""
    named = [str(dof) for dof in tones.response_dof]
    asked = [str(dof) for dof in floor.response_dof]
    if len(named) == 1 and not named[0].strip():
        return 0, ([f'its tones name no channel, so they are filled at {channel or "every one"}']
                   if channel or len(asked) > 1 else [])
    missing = [dof for dof in ([channel] if channel else asked) if dof not in named]
    if missing:
        raise ConversionRefused(f'its tones are at {", ".join(named)} and its floor at '
                                f'{", ".join(asked)}: they ask for nothing at '
                                f'{", ".join(missing)}' + ('' if channel or len(missing) ==
                                                           len(asked) else '; choose one channel'))
    if channel:
        return named.index(channel), []
    columns = [named.index(dof) for dof in asked]
    others = [dof for dof in named if dof not in asked]
    for tone in tones.tones:
        _read_at(asked, None, [tone.amplitude[:, c] for c in columns],
                 {key: [held[:, c] for c in columns] for key, held in tone.limits.items()},
                 'Mixed Mode')
    return columns[0], ([(f'its tones are at {", ".join(others)} too, where its floor asks for '
                         'nothing: those are left out')] if others else [])


def mixed_parts(floor: Any, tones: Any = None, channel: str | None = None) -> dict[str, Any]:
    """The Mixed Mode parts a mixed specification asks for: the floor
    (`random_profile` of the floor), a narrowband part for each of the
    floor's narrowbands, and a tone part for each tone of `tones` (a
    `SineSweepSpecification`, or None), with the width left out around
    each tone. The run converter reads a run's parts into the same
    objects (`run_convert._mixed_parts`); this is that reading the other
    way.

    Returns
    -------
    dict
        `parts`, `exclusion_hz` (or None), `floor` (the floor's
        `random_profile`), `tone_limits` ({part id: {'alarm_db', 'abort_db'}}
        for the tones whose specification gives them), `not_held` (the
        limits given that the test does not hold), `notes`.

    Raises
    ------
    ConversionRefused
        For a floor `random_profile` refuses, more parts than the module
        plays, a tone whose amplitude changes along it, or one of
        several segments.
    """
    from ..core.mixed_mode import Tone
    from ..core.sine import SineSweepSpecification

    profile = random_profile(floor, channel, floor=True)
    notes, not_held = list(profile['notes']), list(profile['not_held'])
    part: dict[str, Any] = {'kind': 'floor', 'id': 'floor', 'name': 'Floor',
                            'breakpoints': profile['breakpoints']}
    for wire in ('alarm_db', 'abort_db'):
        if profile[wire] is not None:
            part[wire] = profile[wire]
    parts = [part]
    bands = list(getattr(floor, 'narrowbands', ()) or ())
    if len(bands) > 12:
        raise ConversionRefused(f'it has {len(bands)} narrowbands, and Mixed Mode plays 12')
    for k, band in enumerate(bands, 1):
        schedule = ({'kind': 'fixed', 'freq_hz': float(band.center)} if band.sweep_to is None
                    else _sweep(band.center, band.sweep_to, band.rate, band.mode))
        out: dict[str, Any] = {'kind': 'narrowband', 'id': f'band{k}',
                               'name': band.name or f'Narrowband {k}', 'schedule': schedule,
                               'level_g2_hz': float(band.level) / G ** 2}
        if band.width is not None:
            out['width_hz'] = float(band.width)
        else:
            out['width_share'] = float(band.share)
        if band.tolerance_db is not None:
            out['alarm_db'] = [float(band.tolerance_db), float(band.tolerance_db)]
        parts.append(out)
    tone_limits: dict[str, dict[str, Any]] = {}
    if tones is not None:
        if not isinstance(tones, SineSweepSpecification):
            raise ConversionRefused(f'{kind_said(tones)} is not a sine specification')
        if tones.ordinate_dim != 'acceleration':
            raise ConversionRefused(f'its tones are in {tones.ordinate_dim}, and a Mixed Mode '
                                    'tone is of acceleration (g)')
        if len(tones.tones) > 12:
            raise ConversionRefused(f'it has {count_of(len(tones.tones), "tone")}, and Mixed Mode '
                                    'plays 12')
        column, said = _tones_read_at(floor, tones, channel)
        notes += said
        for k, tone in enumerate(tones.tones, 1):
            amplitude = tone.amplitude[:, column]
            if not _close(amplitude, amplitude[0]):
                raise ConversionRefused(f'{tone.name}\'s amplitude changes along it, and a '
                                        'Mixed Mode tone holds one amplitude')
            row = Tone.of(tone)
            if not row.fixed and row.rate is None:
                raise ConversionRefused(f'{tone.name} sweeps in several segments, and a Mixed '
                                        'Mode tone sweeps in one')
            if tone.start_time:
                notes.append(f'{tone.name or f"Tone {k}"} starts {tone.start_time:g} s into its '
                             'specification; a Mixed Mode setup starts every tone at once')
            ident = f'tone{k}'
            schedule = ({'kind': 'fixed', 'freq_hz': float(row.frequency),
                         'end': {'seconds': float(f'{tone.duration():.9g}')}} if row.fixed
                        else {**_sweep(row.frequency, row.sweep_to, row.rate, row.mode),
                              'end': {'sweeps': 1}})
            parts.append({'kind': 'tone', 'id': ident, 'name': tone.name or f'Tone {k}',
                          'schedule': schedule, 'amplitude_g': float(amplitude[0]) / G})
            found: dict[str, Any] = {}
            for kind, wire in (('warning', 'alarm_db'), ('abort', 'abort_db')):
                lower, upper = _tone_sides(tone, kind, column)
                not_held += [_of_tone(tone.name, each) for each in
                             _one_sided(kind, {profile['channel']: (lower, upper)})]
                if not (_curve(lower) and _curve(upper)):
                    continue
                pairs = _db_pairs(amplitude, lower, upper, 20.0)
                if not np.all(np.isfinite(pairs)) or not _uniform(pairs) or np.any(pairs < 0):
                    raise ConversionRefused(f'{tone.name}\'s {pair_word(kind)} band varies, and a Mixed '
                                            'Mode tone holds one band')
                found[wire] = _wire_db(pairs[0])
            if found:
                tone_limits[ident] = found
    exclusion = getattr(floor, 'tone_exclusion', None)
    # the floor, the tones, then the narrowbands: the order the module's screen lists them in
    parts = [parts[0], *(p for p in parts if p['kind'] == 'tone'),
             *(p for p in parts if p['kind'] == 'narrowband')]
    return {'parts': parts, 'exclusion_hz': None if exclusion is None else float(exclusion),
            'floor': profile, 'tone_limits': tone_limits, 'notes': notes,
            'not_held': not_held}


# ---- MIMO Mixed Mode: a reference matrix and the parts over it --------------------------------

def _one_or_each(pairs: Sequence[Any]) -> Any:
    """A value of each control as the module takes it: one where all agree."""
    return pairs[0] if all(each == pairs[0] for each in pairs) else list(pairs)


def _mimo_sweep(start: float, end: float, rate: float, mode: int) -> dict[str, Any]:
    """One pass from `start` to `end`, as a MIMO Mixed Mode part sweeps."""
    from ..core.sine import LOG

    return {'kind': 'sweep', 'lo_hz': float(min(start, end)), 'hi_hz': float(max(start, end)),
            'start_hz': float(start), 'direction': 'up' if end > start else 'down',
            'law': 'log_oct_per_min' if mode == LOG else 'linear_hz_per_s', 'rate': abs(float(rate)),
            'target': {'kind': 'sweeps', 'n': 1}}


def _mimo_tone(tone: Any, columns: Sequence[int], channels: Sequence[str],
               not_held: list[dict[str, Any]]) -> dict[str, Any]:
    """One tone as a MIMO Mixed Mode part's body: its level, phase and
    bands at each control, read at `columns`. The limits it gives that a
    part does not hold are added to `not_held`."""
    from ..core.mixed_mode import Tone

    amplitude, phase = tone.amplitude[:, columns], np.degrees(tone.phase[:, columns])
    for k, dof in enumerate(channels):
        if not _close(amplitude[:, k], amplitude[0, k]):
            raise ConversionRefused(f'{tone.name}\'s amplitude at {dof} changes along it, and '
                                    'this seed gives a tone one amplitude at each control')
        if not np.allclose(phase[:, k], phase[0, k], rtol=0.0, atol=1e-6):
            raise ConversionRefused(f'{tone.name}\'s phase at {dof} changes along it, and a MIMO '
                                    'Mixed Mode tone holds one phase at each control')
    row = Tone.of(tone)
    if not row.fixed and row.rate is None:
        raise ConversionRefused(f'{tone.name} sweeps in several segments, and a MIMO Mixed Mode '
                                'tone sweeps in one')
    body: dict[str, Any] = {
        'kind': 'tone',
        'schedule': ({'kind': 'fixed', 'hz': float(row.frequency),
                      'for_s': float(f'{tone.duration():.9g}')} if row.fixed
                     else _mimo_sweep(row.frequency, row.sweep_to, row.rate, row.mode)),
        'amplitude': _one_or_each([{'kind': 'constant', 'g_pk': float(value) / G}
                                   for value in amplitude[0]]),
        'phases_stated': True,
        # above -180 and at most 180
        'phase_deg': [float(180.0 - np.mod(180.0 - value, 360.0)) for value in phase[0]]}
    for kind, wire in (('warning', 'alarm_db'), ('abort', 'abort_db')):
        given = {dof: _tone_sides(tone, kind, column)
                 for dof, column in zip(channels, columns, strict=True)}
        not_held += [_of_tone(tone.name, each)
                     for each in _one_sided(kind, given, every=True)]
        if not all(_curve(lower) and _curve(upper) for lower, upper in given.values()):
            continue
        lower, upper = tone.limits[f'{kind}_lower'], tone.limits[f'{kind}_upper']
        bands = []
        for k, column in enumerate(columns):
            pairs = _db_pairs(amplitude[:, k], lower[:, column], upper[:, column], 20.0)
            if not np.all(np.isfinite(pairs)) or not _uniform(pairs) or np.any(pairs < 0):
                raise ConversionRefused(f'{tone.name}\'s {pair_word(kind)} band at {channels[k]} '
                                        'varies, and a MIMO Mixed Mode tone holds one band at '
                                        'each control')
            bands.append(_wire_db(pairs[0]))
        body[wire] = _one_or_each(bands)
    return body


def mimo_mixed_parts(floor: Any, tones: Any = None, source: str = 'specification',
                     order: Sequence[str] | None = None) -> dict[str, Any]:
    """The reference and the parts a mixed specification asks for of a MIMO
    Mixed Mode test: the floor's reference matrix (`mimo_reference`), its
    floor part, a tone part for each tone of `tones` (a
    `SineSweepSpecification`, or None) and a narrowband part for each of
    the floor's narrowbands, in g. `order` names the channels in the order
    the test holds its controls in.

    Returns
    -------
    dict
        `reference`, `df_hz`, `lines` and `channels` as `mimo_reference`
        gives them; `parts`; `exclusion_hz` (or None); `in_phase`, the
        names of the tones that hold zero phase at every control;
        `bands`, the narrowbands' names, whose coherence between the
        controls the specification does not state (written as 0, the
        module's own default); `notes`.

    Raises
    ------
    ConversionRefused
        For a floor `mimo_reference` refuses, tones that do not name every
        control, a tone or band the module does not hold, and a narrowband
        that sweeps back and forth without an end, which the module's
        parts have no word for.
    """
    from ..core.data import Specification, autospectrum
    from ..core.sine import SineSweepSpecification

    if isinstance(floor, Specification) and all(autospectrum(floor, i)
                                                for i in range(floor.num_records)):
        raise ConversionRefused('its floor holds no cross term between channels; it seeds Mixed '
                                'Mode')
    found = mimo_reference(floor, 'g', source, order)
    channels = found['channels']

    notes, not_held = list(found['notes']), list(found['not_held'])

    def part(ident: str, name: str, body: dict[str, Any], start: float = 0.0) -> dict[str, Any]:
        return {'id': ident, 'name': name, 'enabled': True, 'window': {'on_s': start},
                'body': body}

    body: dict[str, Any] = {'kind': 'floor'}
    for wire in ('alarm_db', 'abort_db'):
        if found[wire] is not None:
            body[wire] = _one_or_each(found[wire])
    parts, in_phase = [part('floor', 'Floor', body)], []
    if tones is not None:
        if not isinstance(tones, SineSweepSpecification):
            raise ConversionRefused(f'{kind_said(tones)} is not a sine specification')
        if tones.ordinate_dim != 'acceleration':
            raise ConversionRefused(f'its tones are in {tones.ordinate_dim}, and a MIMO Mixed '
                                    'Mode tone is of acceleration (g)')
        named = [str(dof) for dof in tones.response_dof]
        if sorted(named) != sorted(channels):
            raise ConversionRefused(f'its tones are at {", ".join(named)} and its floor at '
                                    f'{", ".join(channels)}; each control needs its own')
        columns = [named.index(dof) for dof in channels]
        for k, tone in enumerate(tones.tones, 1):
            parts.append(part(f'tone{k}', tone.name or f'Tone {k}',
                              _mimo_tone(tone, columns, channels, not_held),
                              float(tone.start_time)))
            if tone.start_time:
                notes.append(f'{parts[-1]["name"]} starts {tone.start_time:g} s into the test, '
                             'as its specification has it')
            if not np.any(tone.phase):
                in_phase.append(parts[-1]['name'])
    bands = []
    for k, band in enumerate(getattr(floor, 'narrowbands', ()) or (), 1):
        name = band.name or f'Narrowband {k}'
        if band.sweep_to is not None:
            raise ConversionRefused(f'{name} sweeps back and forth for as long as the test runs, '
                                    'and a MIMO Mixed Mode part sweeps to an end, which the '
                                    'specification does not give')
        body = {'kind': 'narrowband', 'schedule': {'kind': 'fixed', 'hz': float(band.center)},
                'width': ({'kind': 'hz', 'hz': float(band.width)} if band.width is not None
                          else {'kind': 'share', 'share': float(band.share)}),
                'statement': {'kind': 'added', 'level_g2_hz': float(band.level) / G ** 2,
                              'coherence': 0.0}}
        if band.tolerance_db is not None:
            body['alarm_db'] = [float(band.tolerance_db), float(band.tolerance_db)]
        bands.append(name)
        parts.append(part(f'band{k}', name, body))
    exclusion = getattr(floor, 'tone_exclusion', None)
    return {**{key: found[key] for key in ('reference', 'df_hz', 'lines', 'channels')},
            'notes': notes, 'not_held': not_held, 'parts': parts, 'in_phase': in_phase, 'bands': bands,
            'exclusion_hz': None if exclusion is None else float(exclusion)}


def specifications_from_mimo_mixed(reference: Mapping[str, Any], parts: Sequence[Mapping[str, Any]],
                                   channels: Sequence[str]) -> tuple[Any, Any]:
    """A MIMO Mixed Mode reference and its parts as the floor's
    `Specification`, its fixed narrowbands with it, and the tones'
    `SineSweepSpecification` (None without tones): the inverse of
    `mimo_mixed_parts` for one tone a part at a constant level. A tone at one
    frequency with no end of its own is given a second."""
    from ..core.mixed_mode import Narrowband
    from ..core.sine import LINEAR, LOG, SineSweepSpecification, SineTone

    floor = specification_from_mimo_reference(reference, channels)
    n, bands, tones = len(channels), [], []

    def each(value: Any, plain: bool) -> list[Any]:
        return [value] * n if plain else list(value)

    for part in parts:
        body = part['body']
        if body['kind'] == 'narrowband':
            width = body['width']
            bands.append(Narrowband(
                body['schedule']['hz'], body['statement']['level_g2_hz'] * G ** 2,
                **({'width': width['hz']} if width['kind'] == 'hz' else {'share': width['share']}),
                tolerance_db=body['alarm_db'][0] if 'alarm_db' in body else None,
                name=part['name']))
        if body['kind'] != 'tone':
            continue
        plan, level = body['schedule'], G * np.array([row['g_pk'] for row in each(
            body['amplitude'], isinstance(body['amplitude'], Mapping))])
        if plan['kind'] == 'fixed':
            held = SineTone.dwell(part['name'], plan['hz'], level, plan.get('for_s', 1.0))
            span, law, rate = held.frequency, held.segment_type, held.segment_rate
        else:
            span = [plan['lo_hz'], plan['hi_hz']]
            if plan['direction'] == 'down':
                span.reverse()
            law = [LOG if plan['law'] == 'log_oct_per_min' else LINEAR]
            # a tone's rate has the sign of its direction, and a part's has none
            rate = [plan['rate'] if span[1] > span[0] else -plan['rate']]
        limits = {}
        for kind, wire in (('warning', 'alarm_db'), ('abort', 'abort_db')):
            if wire in body:
                pairs = np.array(each(body[wire], np.ndim(body[wire]) == 1))
                limits[f'{kind}_lower'] = np.tile(level * 10 ** (-pairs[:, 0] / 20), (2, 1))
                limits[f'{kind}_upper'] = np.tile(level * 10 ** (pairs[:, 1] / 20), (2, 1))
        tones.append(SineTone(part['name'], part['window']['on_s'], span, np.tile(level, (2, 1)),
                              law, rate, np.tile(np.radians(body['phase_deg']), (2, 1)),
                              **limits))
    if bands:
        floor.narrowbands = bands
    return floor, (SineSweepSpecification(tones, list(channels), ordinate_dim='acceleration',
                                          ordinate_unit='m/s**2') if tones else None)


# ---- limits and a ceiling --------------------------------------------------------------------

def limit_profile(spec: Any, channel: int, record: int = 0) -> dict[str, Any]:
    """A Random limit channel's ceiling (`limits[]` on the wire, a
    response density in g²/Hz at each row) from a `Specification` record
    whose target is that ceiling. A ceiling is a protective number: a
    seed never fills it without the operator's typed word.

    Raises
    ------
    ConversionRefused
        For a record that is not an acceleration autospectrum.
    """
    from ..core.data import Specification, autospectrum

    if not isinstance(spec, Specification) or not 0 <= record < spec.num_records:
        raise ConversionRefused('a ceiling is read from a record of a random specification')
    if not autospectrum(spec, record) or spec.ordinate_dim[record] != _ACCEL_DENSITY:
        raise ConversionRefused(f'{spec.response_dof[record]} is not an acceleration '
                                'autospectrum, which a Random ceiling is')
    ceiling = np.real(np.asarray(spec.ordinate[record])) / G ** 2
    return {'channel': int(channel), 'kind': 'response',
            'rows': [{'freq_hz': float(f), 'ceiling': float(c)}
                     for f, c in zip(np.asarray(spec.abscissa, dtype=float), ceiling,
                                     strict=True)]}


def specification_from_limit(limit: Mapping[str, Any], dof: str) -> Any:
    """A Random limit channel's ceiling as a `Specification` at `dof`
    whose target is the ceiling, in SI: the inverse of `limit_profile`."""
    from ..core.data import Specification

    if limit.get('kind', 'response') != 'response':
        raise ConversionRefused('a force limit is no acceleration ceiling')
    rows = list(limit.get('rows') or [])
    frequency = np.array([float(r['freq_hz']) for r in rows])
    ceiling = np.array([float(r['ceiling']) for r in rows]) * G ** 2
    spec = Specification(abscissa=frequency, ordinate=ceiling[np.newaxis], response_dof=[dof],
                         ordinate_dim=[_ACCEL_DENSITY], ordinate_unit=['g**2/Hz'],
                         comment='a Random limit channel\'s ceiling')
    spec.interpolation = Specification.reading_of(frequency)
    return spec


# ---- MIMO Random: a reference and a specification with cross terms ---------------------------

#: the fewest points a MIMO Random reference given inline holds
MOST_INLINE_POINTS_AT_LEAST = 8
#: The most complex values a reference given inline may hold, as the control service has it.
MOST_INLINE_VALUES = 262_144

#: the densities a MIMO Random reference is of, an autospectrum's and a cross term's
_MIMO_DIMS = (_ACCEL_DENSITY, 'acceleration*acceleration/frequency')


#: the most of its sample rate a test's band reaches: a rate of two and a half times
#: the band's top, the room an anti-alias filter needs on hardware and a simulated
#: structure needs to be played as it is
BAND_SHARE_OF_RATE = 0.4


def frame_points(own_points: int, df_hz: float, top_hz: float) -> int:
    """The points in the frame of a test whose band reaches `top_hz` on lines
    `df_hz` apart: `own_points`, the frame that ends the lines where the
    specification's end, doubled until the band's top is within
    `BAND_SHARE_OF_RATE` of the sample rate, `points * df_hz`. The lines stay
    where the specification's are. A frame that is not a power of two points
    is answered as it is."""
    points = int(own_points)
    if points < 2 or points & (points - 1):
        return points
    while top_hz > BAND_SHARE_OF_RATE * points * df_hz:
        points *= 2
    return points


def specification_frame(spec: Any) -> tuple[int, float, float] | None:
    """The frame a test of `spec` estimates on, as `(points, df_hz, top_hz)`:
    the points that put the test's lines where the specification's are, `df_hz`
    apart, at a sample rate, `points * df_hz`, with room above the highest line
    an autospectrum is written at, `top_hz` (`frame_points`). None when the
    specification's lines are not evenly spaced or none is written."""
    from ..core.data import autospectrum

    frequency = np.asarray(spec.abscissa, dtype=float)
    steps = np.diff(frequency)
    if len(frequency) < 2 or not _close(steps, steps[0]) or steps[0] <= 0:
        return None
    autos = [i for i in range(spec.num_records) if autospectrum(spec, i)]
    ordinate = np.atleast_2d(np.asarray(spec.ordinate))
    written = np.flatnonzero(np.any(np.real(ordinate[autos]) > 0.0, axis=0)) if autos else []
    if not len(written):
        return None
    df, top = float(steps[0]), float(frequency[written[-1]])
    own = round(frequency[-1] / df) + 1
    return frame_points(2 * (own - 1), df, top), df, top


def mimo_reference(spec: Any, unit: str = 'g', source: str = 'specification',
                   order: Sequence[str] | None = None) -> dict[str, Any]:
    """The MIMO Random reference a `Specification` with cross terms asks
    for, as the setup takes one inline: through `reference_convert.build`
    (the controller's grid, the checks of Hermitian symmetry and positive
    semi-definiteness, the one conjugation from the file's convention to
    the controller's), in `unit` squared per hertz: the specification's
    SI densities are divided by `si_transform(unit)` squared here, and
    nowhere else. `order` names the channels in the order the test holds its
    controls in, the order of the reference's rows and columns.

    Returns
    -------
    dict
        `reference` (`{kind: 'inline', freqs_hz, n, re, im}`, the upper
        triangle row by row at each line of the band), `channels` (the
        specification's channels, in the reference's order: `order`), `alarm_db`
        and `abort_db` (one band per channel, or None where it has no such
        limit), `limits`, `notes`.

    Raises
    ------
    ConversionRefused
        For an object that is not a random specification, has no cross
        term, is not of acceleration, is not on evenly spaced lines, whose
        matrix `build` refuses, or whose bands vary along a channel.
    """
    from ..core.data import Specification, autospectrum
    from . import reference_convert

    if not isinstance(spec, Specification):
        raise ConversionRefused(f'{kind_said(spec)} is not a random specification')
    autos = [i for i in range(spec.num_records) if autospectrum(spec, i)]
    if len(autos) == spec.num_records:
        raise ConversionRefused('it holds no cross term between channels; it seeds Random')
    for i in range(spec.num_records):
        dim = spec.ordinate_dim[i]
        if dim == UNKNOWN:
            raise ConversionRefused(f'{spec.response_dof[i]} has no declared units; declare '
                                    'them first')
        if dim not in _MIMO_DIMS:
            raise ConversionRefused(f'a record of {spec.response_dof[i]} is a density of {dim}, '
                                    'and a MIMO Random reference is of acceleration')
    autos = [autos[k] for k in _places([str(spec.response_dof[i]) for i in autos], order)]
    channels = [spec.response_dof[i] for i in autos]
    n = len(channels)
    at = {dof: k for k, dof in enumerate(channels)}
    references = spec.reference_dof or list(spec.response_dof)
    frequency = np.asarray(spec.abscissa, dtype=float)
    steps = np.diff(frequency)
    if len(frequency) < 2 or not _close(steps, steps[0]) or steps[0] <= 0:
        raise ConversionRefused('its lines are not evenly spaced, as a controller\'s are')
    df = float(steps[0])
    scale = si_transform(unit)[0] ** 2
    # the file's convention, conj(X) Y, as the specification holds it; a pair it
    # does not hold is zero, as the controller's specification writer has it
    cpsd = np.zeros((len(frequency), n, n), dtype=np.complex128)
    held = set()
    for i in range(spec.num_records):
        a, b = at.get(spec.response_dof[i]), at.get(references[i])
        if a is None or b is None:
            raise ConversionRefused(f'a cross term names {references[i]}, which has no '
                                    'autospectrum')
        cpsd[:, a, b] = np.asarray(spec.ordinate[i]) / scale
        held.add((a, b))
    for a, b in list(held):
        if (b, a) not in held:
            cpsd[:, b, a] = np.conj(cpsd[:, a, b])
    limits = {}
    found = []
    for kind in ('warning', 'abort'):
        if all(_has_limit(spec, kind, i) for i in autos):
            found.append(kind)
            for side in ('lower', 'upper'):
                limits[f'{kind}_{side}'] = np.stack(
                    [np.real(spec.limits[f'{kind}_{side}'][i]) for i in autos], axis=1) / scale
    # the test's lines are the specification's, on a frame with room above the band
    own = round(frequency[-1] / df) + 1
    frame = specification_frame(spec)
    lines = own if frame is None else max(own, frame[0] // 2 + 1)
    # said before the lines are made: two lines a hair apart ask for every line down to 0 Hz
    if lines > MOST_REFERENCE_LINES:
        raise ConversionRefused(
            f'its lines are {hertz(df)} apart up to {hertz(float(frequency[-1]))}, and a reference '
            f'holds every line from 0 Hz: {lines:,.0f}, over the {MOST_REFERENCE_LINES:,} taken '
            'here. Use a coarser line spacing')
    try:
        ref = reference_convert.build(
            cpsd, frequency, df_hz=df, lines=lines, labels=channels,
            unit=unit, limits=limits, conjugate_on_import=True, method='hforge', source=source,
            created_unix_secs=0)
    except ValueError as error:
        raise ConversionRefused(str(error)) from error
    lo, hi = ref.band
    if hi - lo < MOST_INLINE_POINTS_AT_LEAST:
        raise ConversionRefused(f'it holds {hi - lo} lines in its band, and a reference given '
                                f'inline holds at least {MOST_INLINE_POINTS_AT_LEAST}; write it '
                                'as a reference file')
    upper = [(r, c) for r in range(n) for c in range(r, n)]
    if (hi - lo) * len(upper) > MOST_INLINE_VALUES:
        # too large to travel in a setup: written as a reference folder, which the
        # control service reads by its path
        import tempfile
        folder = tempfile.mkdtemp(prefix=REFERENCE_PREFIX)
        content = reference_convert.write(ref, folder)
        wire: dict[str, Any] = {'kind': 'file', 'path': folder,
                                'sha256': content.removeprefix('sha256:')}
    else:
        values = [ref.sdm[k, r, c] for k in range(lo, hi) for r, c in upper]
        wire = {'kind': 'inline', 'freqs_hz': [float(k * df) for k in range(lo, hi)],
                'n': n, 're': [float(np.real(v)) for v in values],
                'im': [float(np.imag(v)) for v in values]}
    out: dict[str, Any] = {
        'reference': wire,
        'channels': channels, 'alarm_db': None, 'abort_db': None, 'limits': found,
        'df_hz': df, 'lines': int(ref.sdm.shape[0]),
        'not_held': [each for kind in ('warning', 'abort') for each in _one_sided(
            kind, {dof: _record_sides(spec, kind, i)
                   for dof, i in zip(channels, autos, strict=True)}, every=True)],
        'notes': [f'the reference\'s channels, in order: {", ".join(channels)}']}
    for kind, wire in (('warning', 'alarm_db'), ('abort', 'abort_db')):
        if kind not in found:
            continue
        bands = []
        # a band is read on the lines the reference holds: outside them the
        # specification is zero and a band in decibels has no value
        inside = (frequency >= (lo - 0.5) * df) & (frequency < (hi - 0.5) * df)
        for a, i in enumerate(autos):
            target = np.real(spec.ordinate[i])[inside]
            pairs = _db_pairs(target, np.real(spec.limits[f'{kind}_lower'][i])[inside],
                              np.real(spec.limits[f'{kind}_upper'][i])[inside], 10.0)
            if not np.all(np.isfinite(pairs)) or np.any(pairs < 0) or not _uniform(pairs):
                raise ConversionRefused(f'{channels[a]}\'s {kind} band varies along it, and MIMO '
                                        'Random holds one band per channel')
            bands.append(_wire_db(pairs[0]))
        out[wire] = bands
    return out


def specification_from_mimo_reference(reference: Mapping[str, Any], channels: Sequence[str],
                                      unit: str = 'g') -> Any:
    """An inline MIMO Random reference (`unit` squared per hertz, the
    controller's convention `E[X X^H]`) as a `Specification` in SI and the
    file's convention: the inverse of `mimo_reference`, with no limits."""
    from ..core.data import Specification

    n = int(reference['n'])
    if len(channels) != n:
        raise ConversionRefused(f'{count_of(len(channels), "channel")} for a reference of {n}')
    upper = [(r, c) for r in range(n) for c in range(r, n)]
    values = (np.asarray(reference['re'], dtype=float)
              + 1j * np.asarray(reference['im'], dtype=float)).reshape(-1, len(upper))
    scale = si_transform(unit)[0] ** 2
    # back to the file's convention: the one conjugation, undone
    ordinate = np.conj(values.T) * scale
    spec = Specification(
        abscissa=np.asarray(reference['freqs_hz'], dtype=float), ordinate=ordinate,
        response_dof=[channels[r] for r, _c in upper], reference_dof=[channels[c] for _r, c in upper],
        ordinate_dim=[_ACCEL_DENSITY if r == c else 'acceleration*acceleration/frequency'
                      for r, c in upper],
        ordinate_unit=['m**2/s**4/Hz'] * len(upper), comment='a MIMO Random reference')
    return spec
