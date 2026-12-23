"""Whether a station can run a specification as it stands: its peak
acceleration, velocity, travel and force against limits typed for the
station, before the specification is issued.

It only looks. A limit exceeded is a `SpecifyFinding` and not a refusal,
and what cannot be read is a finding too ('Cannot check'), so a quantity
nobody judged is never taken for one that passed.

How each kind is read, channel by channel, from the specification alone:

- **Random.** The autospectrum S(f) on a fine grid, S / (2 pi f)^2 for the
  velocity and S / (2 pi f)^4 for the displacement. Each is a Gaussian
  signal whose expected largest peak over `duration` is its rms times the
  peak factor its own crossing rate gives (`drive_prediction` has the
  method and Bendat and Piersol as its reference). A narrowband is laid
  where it adds the most: a swept one at its highest center for the
  acceleration and its lowest for the velocity and the travel. A tone's
  peak is added to the random's, as if the two came at one instant. Both
  give a bound and not an estimate; the choice is this project's own.
- **Sine.** a, a / (2 pi f) and a / (2 pi f)^2 along the sweep; several
  tones add their peaks, a bound again.
- **Shock.** A spectrum has no waveform of its own, so a pulse that meets
  it is synthesized (`shock_synthesis.synthesize`) and integrated from
  rest (`stroke.read_stroke`). Another pulse with the same spectrum asks
  for something else. When none the station can play meets it, the one
  made without regard to the station is judged, and that is said.
- **Replication.** The waveform, integrated from rest with nothing
  removed.

The force is the moving mass times the peak acceleration, and the velocity
and the travel count the shaker body's motion (`core.shaker`). A force
needs one shaker under one control: with several controls it is not read
here, and `from_drives` reads it from an FRF.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import numpy as np

from .drive_prediction import DURATION
from .shaker import ShakerRating
from .specify_findings import SpecifyFinding

if TYPE_CHECKING:                                    # pragma: no cover
    from .drive_prediction import DrivePrediction
    from .limit_prediction import LimitPrediction
    from .sine import SineSweepSpecification

#: what is judged, in the order it is listed: its title, its SI unit and
#: the name of the limit it is held to
QUANTITIES: dict[str, tuple[str, str, str]] = {
    'acceleration': ('Peak acceleration', 'm/s**2', 'acceleration limit'),
    'velocity': ('Peak velocity', 'm/s', 'velocity rating'),
    'displacement': ('Peak travel each way', 'm', 'stroke'),
    'force': ('Peak force', 'N', 'force rating'),
}

#: lines a density is read on between its first and last points
_LINES = 4000

#: what a finding of a peak over its limit offers, by kind of
#: specification: only what leaves a specification of that kind possible
_WAYS = {'random': ('lengthen_test', 'use_another_station'),
         'sine': ('use_another_station',), 'shock': ('use_another_station',),
         'replication': ('choose_another_segment', 'high_pass', 'scale',
                         'use_another_station')}


@dataclass
class StationCheck:
    """What a specification asks of a station.

    Attributes
    ----------
    kind : str
        'random', 'sine', 'shock' or 'replication'; '' for an object that
        is none of them.
    peaks : list of dict
        One per channel and quantity, in SI: `channel`, `quantity` (of
        `QUANTITIES`), `value` (None when it could not be read), `limit`
        (None when none was given) and `within` (None when not judged).
    findings : list of SpecifyFinding
        Each limit exceeded, and each quantity that could not be judged.
    notes : list of str
        How the peaks were read.
    """

    kind: str
    peaks: list[dict[str, Any]] = field(default_factory=list)
    findings: list[SpecifyFinding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def within(self) -> bool | None:
        """Whether every quantity was judged and is within its limit;
        False when one is over it, and None when none is over and
        something was not judged, which is not a pass."""
        judged = [each['within'] for each in self.peaks]
        if False in judged:
            return False
        return None if not judged or None in judged else True


def cannot(effect: str, channel: int | None = None, name: str = '') -> SpecifyFinding:
    """A finding that says a check could not be made, and why."""
    return SpecifyFinding.of('cannot_check', channel=channel, channel_name=name, effect=effect)


def check_station(specification: Any, *, rating: ShakerRating | None = None,
                  acceleration: float | None = None, duration: float = DURATION,
                  tones: SineSweepSpecification | None = None) -> StationCheck:
    """Read a specification's peaks and hold them to a station's limits.

    Parameters
    ----------
    specification : Specification, ShockSpecification, TransientSpecification or \
SineSweepSpecification
        What is to be issued.
    rating : ShakerRating, optional
        The shaker's ratings and masses, in SI. One left out is not judged,
        and the check says so.
    acceleration : float, optional
        The largest acceleration allowed, m/s^2.
    duration : float, default `DURATION`
        How long a random test runs, in seconds. The default is this
        project's own choice.
    tones : SineSweepSpecification, optional
        The tones run with a random specification.

    Returns
    -------
    StationCheck

    Raises
    ------
    ValueError
        For a limit or a duration that is not above zero and finite.
    """
    from .data import ShockSpecification, Specification, TransientSpecification
    from .sine import SineSweepSpecification

    for what, value in (('acceleration limit', acceleration), ('duration', duration)):
        if value is not None and not (np.isfinite(value) and value > 0.0):
            raise ValueError(f'the {what} has to be above zero and finite, not {value:g}')
    rating = rating or ShakerRating()
    if isinstance(specification, ShockSpecification):
        out, read = StationCheck('shock'), _shock
    elif isinstance(specification, Specification):
        out, read = StationCheck('random'), _random
    elif isinstance(specification, SineSweepSpecification):
        out, read = StationCheck('sine'), _sine
    elif isinstance(specification, TransientSpecification):
        out, read = StationCheck('replication'), _replication
    else:
        out = StationCheck('')
        out.findings.append(cannot(
            f'nothing here reads the peaks of a {type(specification).__name__}'))
        return out
    held = read(specification, out, rating, duration, tones)
    limits = {'acceleration': acceleration, 'velocity': rating.velocity,
              'displacement': rating.room, 'force': rating.force}
    said = set()
    for channel, name, motion in held:
        force = rating.force_needed(motion['acceleration'])
        values = {'acceleration': motion['acceleration'],
                  'velocity': float(rating.relative(motion['velocity'])),
                  'displacement': float(rating.relative(motion['displacement'])),
                  'force': force if len(held) == 1 else None}
        for quantity, value in values.items():
            limit = limits[quantity]
            title, unit, limited_by = QUANTITIES[quantity]
            within = None if value is None or limit is None else bool(value <= limit)
            out.peaks.append({'channel': name, 'quantity': quantity, 'value': value,
                              'limit': limit, 'within': within})
            if within is False:
                out.findings.append(SpecifyFinding.of(
                    f'peak_{quantity}', channel=channel, channel_name=name, measured=value,
                    unit=unit, limit=limit, severity='look', actions=_WAYS[out.kind],
                    effect=f'The station cannot run the specification as it stands: its '
                           f'{limited_by} is reached at {100.0 * limit / value:.0f} % of it.'))
            if within is None and quantity not in said:
                said.add(quantity)
                out.findings.append(cannot(_why_not(title, limited_by, value, limit, len(held))))
    if rating.body_mass is None and held:
        out.notes.append('The shaker body is taken as fixed: no body mass was given.')
    return out


def _why_not(title: str, limited_by: str, value: float | None, limit: float | None,
             channels: int) -> str:
    """Why one quantity was not judged."""
    if value is None and channels > 1:
        return (f'{title}: with {channels} controls the force on each shaker depends on how '
                'they move together, which an FRF from the drives says')
    if value is None:
        return f'{title}: no moving mass was given'
    return f'{title}: no {limited_by} was given, so it is reported and not judged'


#: one channel read: its index, its name, and its peaks by quantity
_Read = list[tuple[int, str, dict[str, float]]]


def _declared(obj: Any, out: StationCheck, index: int, name: str) -> bool:
    """Whether a record is an acceleration (or its density) in declared units; a
    finding says when it is not."""
    dimension = str(obj.ordinate_dim[index])
    if dimension in ('acceleration', 'acceleration**2/frequency'):
        return True
    out.findings.append(cannot(
        f'its units are {"not declared" if dimension == "unknown" else dimension}, and the '
        'peaks are read from an acceleration', index, name))
    return False


def _tone_peaks(tones: SineSweepSpecification, column: int) -> dict[str, float]:
    """The peaks of every tone at one channel, added as if at one instant."""
    total = dict.fromkeys(('acceleration', 'velocity', 'displacement'), 0.0)
    for tone in tones.tones:
        curve = tones.tone_curve(tone.name)
        f = np.concatenate([np.asarray(curve.abscissa, dtype=float), tone.frequency])
        a = np.abs(np.concatenate([np.asarray(curve.ordinate)[column],
                                   tone.amplitude[:, column]]))
        w = 2.0 * np.pi * f
        for quantity, power in (('acceleration', 0), ('velocity', 1), ('displacement', 2)):
            total[quantity] += float(np.nanmax(a / w ** power))
    return total


def _tones_declared(tones: SineSweepSpecification, out: StationCheck) -> bool:
    if tones.ordinate_dim == 'acceleration' and tones.ordinate_unit is not None:
        return True
    out.findings.append(cannot('the tones are not an acceleration in declared units'))
    return False


def _random(spec: Any, out: StationCheck, rating: ShakerRating, duration: float,
            tones: SineSweepSpecification | None) -> _Read:
    from .compliance import record_at
    from .data import autospectrum
    from .drive_prediction import _gaussian

    if tones is not None and not _tones_declared(tones, out):
        tones = None
    bands = tuple(getattr(spec, 'narrowbands', ()) or ())
    held: _Read = []
    for i in range(spec.num_records):
        if not autospectrum(spec, i):
            continue
        name = str(spec.response_dof[i])
        if not _declared(spec, out, i, name):
            continue
        f = np.asarray(spec.abscissa, dtype=float)
        level = np.real(np.asarray(spec.ordinate)[i])
        written = f[np.isfinite(level) & (level > 0.0) & (f > 0.0)]
        if written.size < 2:
            out.findings.append(cannot('fewer than two points of it are written', i, name))
            continue
        edges = [edge for band in bands for center in (band.center, band.sweep_to)
                 if center is not None for edge in band.edges(center)]
        inside = [edge for edge in edges if written[0] < edge < written[-1]]
        lines = np.unique(np.concatenate([
            np.geomspace(written[0], written[-1], _LINES), written, inside]))
        floor = np.nan_to_num(np.real(record_at(spec, i, lines)), nan=0.0)
        peaks = {}
        for quantity, power, pick in (('acceleration', 0, max), ('velocity', 2, min),
                                      ('displacement', 4, min)):
            density = floor.copy()
            for band in bands:
                low, high = band.edges(pick(
                    c for c in (band.center, band.sweep_to) if c is not None))
                density[(lines >= low) & (lines <= high)] += band.level
            _rms, peaks[quantity], _factor = _gaussian(
                lines, density / (2.0 * np.pi * lines) ** power, duration, None)
        if tones is not None:
            if name in tones.response_dof:
                more = _tone_peaks(tones, tones.response_dof.index(name))
                peaks = {key: value + more[key] for key, value in peaks.items()}
            else:
                out.findings.append(cannot(f'the tones have no level at {name}, so only the '
                                           'random is read', i, name))
        held.append((i, name, peaks))
    if held:
        out.notes.append(f'Each peak is the largest expected of Gaussian random in '
                         f'{duration:g} s.')
        if bands:
            out.notes.append('A swept narrowband is counted where it adds the most, so these '
                             'peaks are a bound.')
        if tones is not None:
            out.notes.append('The tones\' peaks are added to the random\'s, as if at one '
                             'instant, so these peaks are a bound.')
    return held


def _sine(spec: Any, out: StationCheck, rating: ShakerRating, duration: float,
          tones: Any) -> _Read:
    if not _tones_declared(spec, out):
        return []
    if len(spec.tones) > 1:
        out.notes.append('The peaks of the tones are added, as if at one instant, so they '
                         'are a bound.')
    return [(k, str(name), _tone_peaks(spec, k)) for k, name in enumerate(spec.response_dof)]


def _strokes(history: Any, out: StationCheck) -> _Read:
    """The peaks of a time history's channels, integrated from rest."""
    from .stroke import read_stroke

    held: _Read = []
    for i in range(history.num_records):
        name = str(history.response_dof[i])
        try:
            reading = read_stroke(history, i)
        except ValueError as error:
            out.findings.append(cannot(str(error), i, name))
            continue
        held.append((i, name, {
            'acceleration': reading.peak_acceleration, 'velocity': reading.peak_velocity,
            'displacement': max(reading.travel_down, reading.travel_up)}))
    return held


def _shock(spec: Any, out: StationCheck, rating: ShakerRating, duration: float,
           tones: Any) -> _Read:
    from .shock_synthesis import suggested_rate, synthesize

    rate = suggested_rate(spec)
    try:
        made = synthesize(spec, sample_rate=rate, rating=rating)
    except ValueError as error:
        if rating == ShakerRating():
            out.findings.append(cannot(f'no pulse was synthesized to it: {error}'))
            return []
        out.findings.append(SpecifyFinding.of(
            'not_synthesized', effect=f'None that the shaker can play was found: {error}'))
        try:
            made = synthesize(spec, sample_rate=rate)
        except ValueError as again:
            out.findings.append(cannot(f'no pulse was synthesized to it: {again}'))
            return []
        out.notes.append('The peaks are of the pulse made without regard to the shaker.')
    out.notes.append('The peaks are of one pulse synthesized to the spectrum. Another that '
                     'meets it has others.')
    return _strokes(made.history, out)


def _replication(spec: Any, out: StationCheck, rating: ShakerRating, duration: float,
                 tones: Any) -> _Read:
    out.notes.append('The waveform is integrated from rest with nothing removed, as the '
                     'table plays it.')
    return _strokes(spec, out)


def from_drives(prediction: DrivePrediction) -> list[SpecifyFinding]:
    """What a drive prediction found over a limit or short of the target, as findings.

    Parameters
    ----------
    prediction : DrivePrediction
        What `drive_prediction.predict_drives` returned.

    Returns
    -------
    list of SpecifyFinding
        One per demand over its rating, one per demand with no rating to hold it to,
        and one per control the drives do not bring to its target.
    """
    from ..units import SI
    from .drive_prediction import UNMET_DB

    kinds = {'drive': 'peak_drive', 'response': 'peak_drive', 'force': 'peak_force',
             'velocity': 'peak_velocity', 'stroke': 'peak_displacement'}
    out = []
    for each in prediction.demands:
        if each.exceeds:
            out.append(SpecifyFinding.of(
                kinds[each.kind], channel_name=each.channel, measured=each.peak,
                unit=SI.label_text(each.dimension), limit=each.rating, severity='look',
                bands=(each.band,) if np.all(np.isfinite(each.band)) else (),
                actions=_WAYS['random'],
                effect='The station cannot run the specification as it stands.'))
        elif each.exceeds is None:
            out.append(cannot(f'{each.name}: no limit was given, so it is reported and not '
                              'judged', name=each.channel))
    for k, row in enumerate(prediction.controls):
        missed = int(np.count_nonzero(prediction.missed(k)))
        if missed:
            out.append(SpecifyFinding.of(
                'target_missed', channel_name=str(prediction.rows[row]), measured=float(missed),
                unit='lines', measure=f'off by more than {UNMET_DB:g} dB',
                effect='The drives predicted do not make the level written there.'))
    return out


def from_limits(prediction: LimitPrediction) -> list[SpecifyFinding]:
    """What a notch prediction found, as findings: each notch below the tolerance's
    lower edge or with no lower edge to hold it to, and that nothing was judged when
    no channel had a profile.

    Parameters
    ----------
    prediction : LimitPrediction
        What `limit_prediction.predict_limits` returned.

    Returns
    -------
    list of SpecifyFinding
    """
    if not prediction.judged:
        return [cannot('no limit channel has a profile over the lines read')]
    out = []
    for notch in prediction.notches:
        if notch.outside is False:
            continue
        out.append(SpecifyFinding.of(
            'notched', channel_name=prediction.control_label, bands=((notch.low, notch.high),),
            measured=float(notch.depth_db), unit='dB', measure='of notch',
            effect=('The notch that holds the limit channel is below the tolerance.'
                    if notch.outside else 'The specification has no lower limit to hold the '
                    'notch to.')))
    return out


def merged(first: StationCheck, findings: Sequence[SpecifyFinding]) -> StationCheck:
    """The check with more findings after its own."""
    return replace(first, findings=[*first.findings, *findings])
