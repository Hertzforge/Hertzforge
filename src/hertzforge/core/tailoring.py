"""Tailoring a specification to a measured model of the test article: the
arithmetic of it.

A notch lowers the specification in a band at a resonance of the article, so
that a gauge stays under its limit, and never raises a level; what the station
and the gauges would then see is predicted. No tailoring has a setting for the
statistic, the margin, the exponent, the duration or an event left out: those
belong to whoever derived the specification.

**The notch.** Through the model the specification gives a response at every
gauge (`core.drive_prediction.predict_drives`). Where that is over a gauge's
limit in a run of lines a resonance's half-power band touches, the notch is
flat over the run at the depth that brings the worst line to the limit, with
edges one line of the model wide. Every record of the specification is
lowered alike, cross terms too, so a matrix that could be driven still can
be. A response over its limit where the article has no resonance is said and
nothing is proposed for it.

**The policy** (`core.tailoring_policy`) is what a person allows without being
asked, class by class. An agent goes no further; a person can, and what is
outside it then waits to be accepted before an issue.

Levels are in decibels of spectral density, `10 log10`, and widths in
octaves between a notch's outer edges.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from .article_model import CURRENT, ArticleModel, Resonance, dof_of
from .canonical import plain
from .data import Psd
from .drive_prediction import DURATION, DrivePrediction, predict_drives
from .environment import PREDICTED
from .matrix_checks import runs
from .ranges import digits, hertz
from .shaker import ShakerRating
from .specify_check import station_ask
from .specify_findings import SpecifyFinding
from .tailoring_policy import TailoringPolicy as TailoringPolicy  # noqa: PLC0414 (read from here)
from .wording import count_of, kind_said

#: a response this far over its limit, as a ratio, is rounding
ROUNDING = 1e-6

#: how much shallower than a person's a notch may read and be the same one, in
#: dB. This project's own
SAME_DB = 0.01

#: the multiple coherence at a control gauge under which a line is counted as
#: one to be careful of. This project's own
COHERENCE = 0.9

#: how far over the highest response measured a specification is before it is
#: said, in dB: no measurement is known better. This project's own
ABOVE_DB = 0.1


# ---- the prediction ------------------------------------------------------------------------


def predict(model: ArticleModel, specification: Psd, level: int | None = None,
            duration: float = DURATION) -> DrivePrediction:
    """The drives a specification asks for through the model's response at a
    level, and the response at every gauge (`predict_drives`).

    Raises
    ------
    ValueError
        For what has no spectral density, for a floor with narrowbands laid
        over it, whose response is not the floor's alone, and as
        `predict_drives` does.
    """
    if not isinstance(specification, Psd):
        raise ValueError('a specification is tailored as a spectral density; '    # noqa: TRY004
                         f'this is {kind_said(specification)}')
    if getattr(specification, 'narrowbands', ()):
        raise ValueError('the specification has narrowbands laid over it, and tailoring reads '
                         'only a random spectrum')
    return predict_drives(model.frf(level), specification, duration=duration)


def response_limits(model: ArticleModel, prediction: DrivePrediction,
                    stated: Mapping[str, float] | None = None
                    ) -> dict[int, tuple[np.ndarray, str]]:
    """The spectral limit at each limited gauge, {row of the prediction:
    (density per line in SI, whose it is)}: the ones in force when the model
    was measured, and those `stated`, by the gauge's name as the prediction
    writes it, in the gauge's own unit squared per hertz. The lower holds
    where a gauge has both.

    A limit in force on an rms or a peak is not a spectrum and is not here.
    """
    from ..units import si_factor

    placed = [model.gauges[k] for k in model.placed()]
    scales = [si_factor(row['units']) ** 2 for row in placed]
    out: dict[int, tuple[np.ndarray, str]] = {}

    def add(row: int, values: np.ndarray, whose: str) -> None:
        if row in out:
            before, said = out[row]
            values, whose = np.fmin(before, values), f'{said} and {whose}'
        out[row] = (values, whose)

    numbers = [row['channel'] for row in placed]
    for limit in model.header.get('limits', {}).get('response', ()):
        if limit['statistic'] != 'psd' or limit['channel'] not in numbers:
            continue
        row = numbers.index(limit['channel'])
        values = (model.array(limit['spectrum'])[model.valid] if 'spectrum' in limit
                  else np.full(len(prediction.frequency), float(limit['value'])))
        add(row, values * scales[row], 'in force when it was measured')
    for name, value in (stated or {}).items():
        if name not in prediction.rows:
            raise ValueError(f'a limit is stated at {name}, which is not a gauge of the model '
                             f'({", ".join(prediction.rows)})')
        if not (math.isfinite(value) and value > 0.0):
            raise ValueError(f'the limit at {name} is above zero, not {value:g}')
        row = prediction.rows.index(name)
        add(row, np.full(len(prediction.frequency), float(value) * scales[row]), 'stated')
    return out


def limits_not_used(model: ArticleModel, prediction: DrivePrediction,
                    stated: Mapping[str, float]) -> list[str]:
    """For each gauge a limit is `stated` at that the model has a lower one for, that it does and
    that the lower was used, with both values in the gauge's own unit squared per hertz."""
    from ..units import pretty_unit, si_factor

    own, placed = response_limits(model, prediction), [model.gauges[k] for k in model.placed()]
    out = []
    for name, value in stated.items():
        row = prediction.rows.index(name)
        if row not in own:
            continue
        unit = placed[row]['units']
        held = own[row][0] / si_factor(unit) ** 2
        lower = held[held < value]
        if lower.size:
            least, most = digits(np.min(lower)), digits(np.max(lower))
            said = least if least == most else f'{least} to {most}'
            density = pretty_unit(f'({unit})**2/Hz' if '/' in unit else f'{unit}**2/Hz')
            out.append(f'the model\'s limit of {said} {density} at {name} is lower than the '
                       f'{digits(value)} {density} typed and was used'
                       + ('' if lower.size == np.isfinite(held).sum() else ' where it is lower'))
    return out


# ---- notches -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Notch:
    """A band the specification is lowered in: `low` to `high` by `depth_db`,
    with edges out to `start` and `stop`, all in Hz. `modes` and `at` name the
    resonances it is for, and `gauge` the one whose limit set the depth."""

    start: float
    low: float
    high: float
    stop: float
    depth_db: float
    modes: tuple[int, ...]
    at: tuple[float, ...]
    gauge: str

    @property
    def octaves(self) -> float:
        """Its width between its outer edges."""
        return math.log2(self.stop / self.start)

    def describe(self) -> str:
        """The notch and why, in a sentence."""
        modes = ', '.join(f'{hertz(f)} (mode {mode})'
                          for mode, f in zip(self.modes, self.at, strict=True))
        return (f'{self.depth_db:.2f} dB from {hertz(self.low, self.high)}, for the '
                f'resonance{"s" * (len(self.modes) != 1)} at {modes}: {self.gauge} would be over '
                'its limit by that much')


@dataclass(frozen=True)
class Excess:
    """A response predicted over its limit where the article has no
    resonance, so no notch is proposed."""

    low: float
    high: float
    over_db: float
    gauge: str


def propose(prediction: DrivePrediction, limits: Mapping[int, tuple[np.ndarray, str]],
            resonances: Sequence[Resonance], specification: Psd
            ) -> tuple[list[Notch], list[Excess]]:
    """The notches that hold every limited gauge at its limit at the article's
    resonances, in order of frequency, and where a response is over its limit
    away from one. The module text gives the rule."""
    f = prediction.frequency
    df = float(np.median(np.diff(f)))
    over = np.zeros((len(f), max(len(limits), 1)))
    rows = list(limits)
    for k, row in enumerate(rows):
        with np.errstate(invalid='ignore', divide='ignore'):
            over[:, k] = prediction.asd[:, row] / limits[row][0]
    over = np.where(np.isfinite(over), over, 0.0)
    worst = over.max(axis=1)
    first, last = written_band(specification)
    notches: list[Notch] = []
    elsewhere: list[Excess] = []
    for a, b in runs(worst > 1.0 + ROUNDING):
        line = a + int(np.argmax(worst[a:b + 1]))
        depth = 10.0 * math.log10(worst[line])
        gauge = prediction.rows[rows[int(np.argmax(over[line]))]]
        near = [mode for mode in resonances
                if mode.frequency * (1.0 - mode.damping) <= f[b] + df
                and mode.frequency * (1.0 + mode.damping) >= f[a] - df]
        if not near:
            elsewhere.append(Excess(float(f[a]), float(f[b]), depth, gauge))
            continue
        low, high = max(f[a] - df / 2, first), min(f[b] + df / 2, last)
        notches.append(Notch(max(low - df / 2, first), low, high, min(high + df / 2, last), depth,
                             tuple(mode.mode for mode in near),
                             tuple(mode.frequency for mode in near), gauge))
    return _apart([_on_bins(each, specification) for each in notches]), elsewhere


def written_band(specification: Psd) -> tuple[float, float]:
    """The lowest and the highest frequency the specification is written at."""
    f = np.asarray(specification.abscissa, dtype=float)
    if getattr(specification, 'interpolation', 'bin') != 'log_log':
        left, right = specification.bin_bounds()
        there = _written(specification)
        return float(left[there].min()), float(right[there].max())
    there = _written(specification) & (f > 0.0)
    return float(f[there].min()), float(f[there].max())


def _written(specification: Psd) -> np.ndarray:
    values = np.abs(np.asarray(specification.ordinate))
    there = (np.isfinite(values) & (values > 0.0)).any(axis=0)
    if not there.any():
        raise ValueError('the specification is written at no frequency')
    return there


def _on_bins(notch: Notch, specification: Psd) -> Notch:
    """A notch in a specification written on lines or bands is as wide as the
    bins it takes, with no edges between them."""
    if getattr(specification, 'interpolation', 'bin') == 'log_log':
        return notch
    left, right = specification.bin_bounds()
    taken = (left < notch.high) & (right > notch.low)
    low, high = float(left[taken].min()), float(right[taken].max())
    return replace(notch, start=low, low=low, high=high, stop=high)


def _apart(notches: list[Notch]) -> list[Notch]:
    """Notches that meet, as one at the deeper depth."""
    out: list[Notch] = []
    for notch in notches:
        if out and notch.start <= out[-1].stop:
            before = out.pop()
            deeper = max(before, notch, key=lambda each: each.depth_db)
            modes = dict(zip((*before.modes, *notch.modes), (*before.at, *notch.at), strict=True))
            notch = replace(notch, start=before.start, low=before.low, depth_db=deeper.depth_db,
                            gauge=deeper.gauge, modes=tuple(modes), at=tuple(modes.values()))
        out.append(notch)
    return out


def notched(specification: Psd, notches: Sequence[Notch]) -> Psd:
    """A copy of the specification with the notches in it: every record and
    every tolerance curve lowered alike. Breakpoints are added at a notch's
    corners; a specification on lines or bands keeps its own."""
    from .compliance import record_at

    out = copy.deepcopy(specification)
    if not notches:
        return out
    f = np.asarray(specification.abscissa, dtype=float)
    if getattr(specification, 'interpolation', 'bin') != 'log_log':
        left, right = specification.bin_bounds()
        middle = np.sqrt(np.maximum(left, 1e-300) * right)
        down = np.zeros(len(f))
        for notch in notches:
            down[(middle > notch.low) & (middle < notch.high)] = notch.depth_db
        factor = 10.0 ** (-down / 10.0)
        out.ordinate = np.asarray(specification.ordinate) * factor
        for name, values in _limits(specification).items():
            out.limits[name] = np.asarray(values) * factor
        return out
    corners = [each for notch in notches
               for each in (notch.start, notch.low, notch.high, notch.stop)]
    lines = np.union1d(f, corners)
    down = np.zeros(len(lines))
    for notch in notches:
        x = np.log([notch.start, notch.low, notch.high, notch.stop])
        inside = (lines >= notch.start) & (lines <= notch.stop)
        depth = np.interp(np.log(lines[inside]), x, [0.0, notch.depth_db, notch.depth_db, 0.0])
        # an edge cut off by the end of the specification leaves the notch at full depth there
        depth[(lines[inside] >= notch.low) & (lines[inside] <= notch.high)] = notch.depth_db
        down[inside] = depth
    factor = 10.0 ** (-down / 10.0)
    old = np.isin(lines, f)

    def onto(data: Any, values: np.ndarray) -> np.ndarray:
        rows = []
        for record in range(len(values)):
            read = np.zeros(len(lines), dtype=values.dtype)
            read[~old] = record_at(data, record, lines[~old])
            read[old] = values[record]
            rows.append(read * factor)
        return np.array(rows)

    out.ordinate = onto(specification, np.asarray(specification.ordinate))
    for name, values in _limits(specification).items():
        out.limits[name] = onto(specification.limit(name), np.asarray(values))
    out.abscissa = lines
    return out


def depth_ratio(before: Psd, after: Psd, lines: np.ndarray | None = None) -> np.ndarray:
    """How far each autospectrum of `before` was lowered, as a ratio of
    densities, records by lines (the breakpoints of both when none are
    given): above 1 where `after` is lower. Not a number where either is not
    written."""
    from .compliance import record_at
    from .data import autospectrum

    if lines is None:
        lines = np.union1d(before.abscissa, after.abscissa)
    there = {str(after.response_dof[k]): k for k in range(after.num_records)
             if autospectrum(after, k)}
    rows = []
    for record in range(before.num_records):
        dof = str(before.response_dof[record])
        if autospectrum(before, record) and dof in there:
            with np.errstate(invalid='ignore', divide='ignore'):
                rows.append(np.real(record_at(before, record, lines))
                            / np.real(record_at(after, there[dof], lines)))
    return np.array(rows) if rows else np.empty((0, len(lines)))


def _limits(specification: Psd) -> dict[str, np.ndarray]:
    return dict(getattr(specification, 'limits', None) or {})


def check_not_raised(before: Psd, after: Psd) -> None:
    """Refuse a tailored specification that is anywhere above the one it was
    made from, is written where that one is not, or has other records.

    Raises
    ------
    ValueError
        Naming the first place it is.
    """
    from .compliance import record_at
    from .data import autospectrum

    same = ('num_records', 'response_dof', 'reference_dof', 'ordinate_dim')
    if any(getattr(before, name) != getattr(after, name) for name in same):
        raise ValueError('tailoring does not change what a specification is written at')
    lines = np.union1d(before.abscissa, after.abscissa)
    pairs = [('level', before, after)]
    pairs += [(name.replace('_', ' '), before.limit(name), after.limit(name))
              for name in _limits(after) if name in _limits(before)]
    for what, one, two in pairs:
        for record in range(before.num_records):
            if not autospectrum(before, record):
                continue
            was, is_now = (np.nan_to_num(np.real(record_at(each, record, lines)))
                           for each in (one, two))
            above = is_now > was * (1.0 + 1e-9)
            if above.any():
                at = int(np.argmax(above))
                raise ValueError(f'tailoring may not raise a level: the {what} at '
                                 f'{before.response_dof[record]} would be raised at '
                                 f'{hertz(lines[at])}')


# ---- the station and the gauges ------------------------------------------------------------


@dataclass(frozen=True)
class Asked:
    """One thing the specification asks of the station or of a gauge:
    `asked` against `limit`, both in `unit`; `share` is the first over the
    second, None where no limit is known. `rms` and `peak` are the two measures
    of what is asked, where both are known: `asked` is the one the limit is
    stated as."""

    what: str
    channel: str
    asked: float
    limit: float | None
    unit: str
    rms: float | None = None
    peak: float | None = None

    @property
    def share(self) -> float | None:
        """`asked` over `limit`; None where no limit is known."""
        return None if self.limit is None else self.asked / self.limit


def station_asks(model: ArticleModel, prediction: DrivePrediction
                 ) -> tuple[list[Asked], list[str], DrivePrediction]:
    """What the predicted drives ask of the station against the limits the
    model holds, what could not be judged, and the prediction rated by those
    limits (`DrivePrediction.with_ratings`, which reads the peaks). A random
    test is held to the random figures: a force rated for sine or a pulse is
    not used. Each limit is held by `specify_check.station_ask`, against its own
    kind."""
    named = {row['channel']: dof_of(row) for row in model.drives}
    held = {named[row['channel']]: row for row in model.station_limits}
    shakers, notes = {}, []
    for label in prediction.drives:
        row = held.get(label)
        if row is None:
            notes.append(f'No station limit is known for the drive {label}')
            continue
        known = {'moving_mass': row.get('moving_mass_kg'),
                 'velocity': row.get('velocity_peak_m_per_s'),
                 'stroke': row.get('stroke_peak_to_peak_m')}
        if 'force_random_rms_n' in row and known['moving_mass'] is None:
            notes.append(f'The force at {label} is not judged: its moving mass is not known')
        if 'force_random_rms_n' not in row:
            known['moving_mass'] = None
        if not any(known.values()):
            continue
        if prediction.single or (label, 'acceleration') in prediction.row_channels:
            shakers[label] = ShakerRating(**known)
        else:
            notes.append(f'The force, velocity and stroke at {label} are not judged: no gauge '
                         'reads the acceleration there')
    volts = {label: held[label]['voltage_peak_v'] for label in prediction.drives
             if 'voltage_peak_v' in held.get(label, {})}
    rated = prediction.with_ratings(drive_limit=volts or None, shakers=shakers or None,
                                    duration=prediction.duration)
    out = []
    for demand in rated.demands:
        row = held.get(demand.channel, {})
        limits, title, unit = {
            'drive': ({'peak': row.get('voltage_peak_v'), 'rms': row.get('voltage_rms_v')},
                      'Drive, {}', 'V'),
            'force': ({'rms': row.get('force_random_rms_n')}, 'Force, {}', 'N'),
            'velocity': ({'peak': demand.rating}, 'Velocity, {}', 'm/s'),
            'stroke': ({'peak': demand.rating}, 'Travel each way', 'm')}[demand.kind]
        out += [Asked(title.format(each.measure), each.channel, float(each.value or 0.0),
                      each.limit, each.unit, each.rms, each.peak)
                for each in station_ask(demand.kind, demand.channel, unit, limits,
                                        rms=demand.rms, peak=demand.peak)]
    return out, notes, rated


def gauge_rms(model: ArticleModel, prediction: DrivePrediction) -> list[Asked]:
    """The rms predicted at every gauge, in the gauge's own unit, against its
    rms limit in force when the model was measured, where it had one."""
    from ..units import si_factor
    from .compliance import rms

    limits = {row['channel']: float(row['value'])
              for row in model.header.get('limits', {}).get('response', ())
              if row['statistic'] == 'band_rms'}
    out = []
    for k, place in enumerate(model.placed()):
        row = model.gauges[place]
        out.append(Asked('Response, rms', prediction.rows[k],
                         rms(prediction.frequency, prediction.asd[:, k]) / si_factor(row['units']),
                         limits.get(row['channel']), row['units']))
    return out


def predicted_response(prediction: DrivePrediction, what: str) -> Psd:
    """The response predicted at every gauge as spectral densities, marked as
    a model's prediction; `what` says of what through what."""
    there = prediction.judged
    dimension = [f'{quantity}**2/frequency' for quantity in prediction.row_quantities]
    dofs = [dof for dof, _quantity in prediction.row_channels]
    return Psd(prediction.frequency[there], prediction.asd[there].T, dofs,
               ordinate_dim=dimension, comment=f'{PREDICTED}: {what}')


# ---- what stands in the way ----------------------------------------------------------------


def model_findings(model: ArticleModel, name: str, specification: Psd | None = None,
                   level: int | None = None) -> list[SpecifyFinding]:
    """What stands in the way of tailoring to this model, called `name`: a
    last check that did not find it current, or none, and lines the
    specification is written at that it does not hold. Each waits for a person
    to accept it."""
    out = []
    check = model.last_check
    if not check.current:
        out.append(SpecifyFinding.of(
            'model_not_current', record_name=name,
            effect=f'The model was {check.describe()}, so what is tailored to it may not fit the '
                   'article as it is.',
            details={'check': check.seq, 'verdict': check.verdict},
            facts={'check': check.seq, 'verdict': check.verdict}))
    if specification is None or not isinstance(specification, Psd):
        return out
    low, high = model.valid_band
    df = float(model.header['grid']['df_hz'])
    first, last = written_band(specification)
    bands = [(a, b) for a, b in ((first, min(low - df / 2, last)), (max(high + df / 2, first), last))
             if b - a > 1e-9 * max(b, 1.0)]
    f = model.frequency
    unknown = (~np.isfinite(model.response(level)).all(axis=(1, 2)) & model.valid
               & (f >= first) & (f <= last))
    bands += [(float(f[a]), float(f[b])) for a, b in runs(unknown)]
    if bands:
        said = ', '.join(hertz(a, b) for a, b in bands[:3])
        out.append(SpecifyFinding.of(
            'model_band', record_name=name, bands=tuple(bands), facts={'written': [first, last]},
            effect=f'The specification is written from {hertz(first, last)} and the '
                   'model '
                   f'does not hold {said}{", and more" if len(bands) > 3 else ""}, where nothing '
                   'is predicted and nothing tailored.'))
    return out


def closing_said(model: ArticleModel) -> str:
    """How the closing check of the measurement read, when it was not Current,
    or that a climb made none; '' for a model with nothing to say of it. A
    later check in the ledger does not change it. A model that no climb made
    has no closing check to miss."""
    from ..io.article_model import _judged
    from .article_model_reading import VERDICTS, climb

    held = model.read()
    surveys = held.header['surveys']
    if 'closing_reading' not in surveys:
        return ('' if held.header['provenance']['made_by'] != 'model_finder' else
                "The model's closing check was not made, so the article was not shown to be after "
                'the climb what it was before it.')
    verdict = _judged(surveys['closing_reading'], surveys['gates'])
    closing = (climb(held) or {}).get('closing')
    if verdict == CURRENT and (closing is None or closing['state'] == 'unchanged'):
        return ''
    if closing is None:
        return f"The model's closing check was not Current: {VERDICTS[verdict]}."
    return (f"The model's closing check was not Current: {closing['label']}. "
            f"{closing['message']}").rstrip()


def abrupt_said(model: ArticleModel, level: int | None = None) -> list[str]:
    """The warning of each abrupt step of the climb at or below the level
    read, the highest when none is given, in the words of the model's page."""
    from .article_model_reading import climb

    level = model.level(level)
    held = climb(model.read())
    if held is None:
        return []
    reached = model.levels[level]['reached']['overall_db']
    asked = model.levels[level].get('asked_db', reached)
    out = []
    for step in held['abrupt']:
        k = step['level']
        if k is None:
            if step['asked_db'] <= asked:
                out.append(f'The burst asked for {step["asked_db"]:+.1f} dB: '
                           f'{held["abrupt_words"]}')
        elif (at := model.levels[k]['reached']['overall_db']) <= reached:
            out.append(f'Level {k}, {at:+.1f} dB: {held["abrupt_words"]}')
    return out


def over_measured(model: ArticleModel, specification: Psd) -> dict[str, float | None]:
    """How far the specification is over the highest response measured at each
    of its controls the model has, in dB (below 0 is under it), as the rms
    over the lines both have; None where no response spectrum was kept."""
    from ..units import dimension_of, si_factor
    from .compliance import record_at
    from .data import autospectrum

    there = model.valid
    places = {dof_of(model.gauges[k]): k for k in model.placed()}
    measured = [autos[there] for level in model.random_levels
                if (autos := model.autospectra(level)) is not None]
    out: dict[str, float | None] = {}
    for row in range(specification.num_records):
        dof = str(specification.response_dof[row])
        if dof not in places or not autospectrum(specification, row):
            continue
        unit = model.gauges[places[dof]]['units']
        if f'{dimension_of(unit)}**2/frequency' != specification.known_dim(row):
            continue                                     # which the prediction refuses
        asked = np.real(record_at(specification, row, model.frequency[there]))
        shares = []
        for autos in measured:
            put = autos[:, places[dof]] * si_factor(unit) ** 2
            both = np.isfinite(asked) & (asked > 0.0) & np.isfinite(put)
            if put[both].sum() > 0.0:
                shares.append(float(asked[both].sum() / put[both].sum()))
        out[dof] = 10.0 * math.log10(min(shares)) if shares else None
    return out


def above_said(model: ArticleModel, specification: Psd | None, level: int | None = None) -> str:
    """That the specification asks for more response than was measured, by how
    much and at which control; '' when it does not. Above that level the model
    is held as it was and not extended."""
    if not isinstance(specification, Psd) or getattr(specification, 'narrowbands', ()):
        return ''
    held = over_measured(model, specification)
    over = [f'{db:.1f} dB at {dof}' for dof, db in held.items()
            if db is not None and db >= ABOVE_DB]
    unknown = [dof for dof, db in held.items() if db is None]
    said = []
    if over:
        said.append(f'The specification is over the highest response measured, by '
                    f'{", ".join(over)} (rms over the lines both have). The prediction above that '
                    f'level is the model held as it was at level {model.level(level)}, not '
                    'measured.')
    if unknown:
        said.append(f'No response spectrum was kept at {", ".join(unknown)}, so whether the '
                    'specification is over what was measured there is not known.')
    return ' '.join(said)


def rests_on(model: ArticleModel, specification: Psd | None = None, level: int | None = None
             ) -> list[str]:
    """What a person is told before relying on the model at this level, a
    sentence or two each: its closing check, an abrupt step of its climb, and
    a specification over what was measured. Nothing waits for these."""
    return [said for said in (closing_said(model), *abrupt_said(model, level),
                              above_said(model, specification, level)) if said]


def policy_finding(outside: Sequence[str], name: str, **facts: Any) -> SpecifyFinding:
    """A tailoring a person made outside the policy named; `facts` are what was made, by name."""
    said = '; '.join(outside)
    return SpecifyFinding.of('outside_policy', record_name=name,
                             effect=said[:1].upper() + said[1:] + '.', facts=facts)


def over_findings(asked: Sequence[Asked], name: str) -> list[SpecifyFinding]:
    """What of the station or a gauge is asked for more than its limit."""
    return [SpecifyFinding.of(
        'over_station' if each.what != 'Response, rms' else 'over_response',
        record_name=name, channel_name=each.channel, measured=each.asked, unit=each.unit,
        measure=each.what.lower(), limit=each.limit,
        effect='The test would be stopped or held down before its level.')
        for each in asked if each.share is not None and each.share > 1.0 + ROUNDING]


def elsewhere_findings(elsewhere: Sequence[Excess], name: str) -> list[SpecifyFinding]:
    """Responses over a limit away from a resonance: one finding for each gauge, with every band
    it is over in and the most it is over by."""
    by_gauge: dict[str, list[Excess]] = {}
    for each in elsewhere:
        by_gauge.setdefault(each.gauge, []).append(each)
    return [SpecifyFinding.of(
        'over_response', record_name=name, channel_name=gauge,
        bands=tuple((each.low, each.high) for each in held),
        measured=max(each.over_db for each in held), unit='dB',
        measure='over its limit' + (', at most' if len(held) > 1 else ''),
        effect='The article has no resonance there, so no notch is proposed.')
        for gauge, held in by_gauge.items()]


def low_coherence(model: ArticleModel, level: int, specification: Psd) -> str:
    """A note of the lines a control gauge's coherence is low at; '' for
    none."""
    first, last = written_band(specification)
    there = model.valid & (model.frequency >= first) & (model.frequency <= last)
    controls = [k for k, row in enumerate(model.gauges) if row['role'] == 'control']
    low = int((model.coherence(level)[there][:, controls] < COHERENCE).any(axis=1).sum())
    return '' if not low else (f'the multiple coherence at a control is under {COHERENCE:g} at '
                               f'{low} of {count_of(int(there.sum()), "line")}')


def as_quality(record: str, findings: Sequence[SpecifyFinding], notes: Sequence[str] = ()
               ) -> list[dict[str, Any]]:
    """What a step's quality keeps of the object `record` it read: the
    findings, as plain data, and the notes. Empty when there is nothing."""
    out: dict[str, Any] = {'record': record}
    if findings:
        out['findings'] = [plain(each.as_dict()) for each in findings]
    if notes:
        out['notes'] = list(notes)
    return [out] if len(out) > 1 else []
