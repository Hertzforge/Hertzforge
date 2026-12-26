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

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from .drive_prediction import DURATION
from .ranges import lasting
from .shaker import ShakerRating
from .specify_findings import SpecifyFinding
from .wording import kind_said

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

#: what a limit may be stated as, each compared with the same measure of what is asked
MEASURES = {'peak': 'Peak', 'rms': 'Random rms'}

#: lines a density is read on between its first and last points
_LINES = 4000

#: what a finding of a peak over its limit offers, by kind of
#: specification: only what leaves a specification of that kind possible
_WAYS = {'random': ('lengthen_test', 'use_another_station'),
         'sine': ('use_another_station',), 'shock': ('use_another_station',),
         'replication': ('choose_another_segment', 'high_pass', 'scale',
                         'use_another_station')}


@dataclass(frozen=True)
class StationAsk:
    """One thing asked of a station against one limit of it, in SI.

    `measure` ('peak' or 'rms') is what the limit is stated as and so what is
    compared; `rms` and `peak` are both given where both are known, and `factor`
    is the second over the first. `limit` is None where none was given, and
    `within` and `share` are None where nothing could be compared."""

    quantity: str
    channel: str
    unit: str
    measure: str
    limit: float | None
    rms: float | None
    peak: float | None

    @property
    def value(self) -> float | None:
        """What is compared with the limit; None when it could not be read."""
        return self.rms if self.measure == 'rms' else self.peak

    @property
    def share(self) -> float | None:
        """The value over the limit."""
        return None if self.value is None or self.limit is None else self.value / self.limit

    @property
    def within(self) -> bool | None:
        """Whether the value is no more than the limit."""
        return None if self.value is None or self.limit is None else bool(self.value <= self.limit)

    @property
    def factor(self) -> float | None:
        """The peak over the rms."""
        return None if not self.rms or self.peak is None else self.peak / self.rms


def station_ask(quantity: str, channel: str, unit: str,
                limits: Mapping[str, float | None] | None = None, *,
                rms: float | None = None, peak: float | None = None) -> list[StationAsk]:
    """Hold one quantity to a station's limits of it: the one place it is done, for
    a specification read alone (`check_station`) and for the drives predicted on
    an article (`tailoring.station_asks`).

    A limit is compared with its own kind and never with the other: a peak limit
    with the peak, an rms limit with the rms.

    Parameters
    ----------
    quantity, channel, unit : str
        What is asked, where, and its SI unit.
    limits : mapping, optional
        The limits by what each is stated as (`MEASURES`), None for one not known.
        With no limits the peak is reported and not judged.
    rms, peak : float, optional
        What is asked, None for one that could not be read.

    Returns
    -------
    list of StationAsk
        One per limit.
    """
    return [StationAsk(quantity, channel, unit, measure, limit, rms, peak)
            for measure, limit in (limits or {'peak': None}).items()]


def compared_as(duration: float) -> str:
    """What ties the two measures of a random quantity together, in words."""
    return ('A limit is compared with its own kind: a peak limit with the peak, an rms limit '
            'with the rms. The peak of random is the largest expected of a Gaussian signal in '
            f'{lasting(duration)}, its rms times the factor listed.')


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
        (None when none was given), `within` (None when not judged), and
        the `measure` compared ('peak' or 'rms') with the `rms` and the
        `peak` behind it, None where not known.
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


def cannot(what: str, effect: str, channel: int | None = None, name: str = '', **facts: Any
           ) -> SpecifyFinding:
    """A finding that says a check could not be made, and why: `what` was not checked, by the key
    of it, and `facts` are the values and the names `effect` says."""
    return SpecifyFinding.of('cannot_check', channel=channel, channel_name=name, effect=effect,
                             facts={'what': what, **facts})


def check_station(specification: Any, *, rating: ShakerRating | None = None,
                  acceleration: float | None = None, duration: float = DURATION,
                  tones: SineSweepSpecification | None = None,
                  force_random_rms: float | None = None) -> StationCheck:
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
    force_random_rms : float, optional
        The shaker's force rating for random, an rms in newtons. It is held
        to the rms of a random test's force and to no other kind of test.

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

    for what, value in (('acceleration limit', acceleration), ('duration', duration),
                        ('force rating', force_random_rms)):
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
            'specification', f'nothing here reads the peaks of {kind_said(specification)}',
            kind=type(specification).__name__))
        return out
    held = read(specification, out, rating, duration, tones)
    limits: dict[str, dict[str, float | None]] = {
        'acceleration': {'peak': acceleration}, 'velocity': {'peak': rating.velocity},
        'displacement': {'peak': rating.room}, 'force': {'peak': rating.force}}
    if force_random_rms is not None:
        if out.kind == 'random':
            limits['force'] = {**({} if rating.force is None else limits['force']),
                               'rms': force_random_rms}
        elif held:
            out.findings.append(cannot(
                'force_rms', 'Force: the rating given is an rms for random, and this is no random '
                'test; give the rating for its peak'))
    said = set()
    for channel, name, motion in held:
        read = [_of_shaker(rating, motion, len(held) == 1),
                _of_shaker(rating, motion['rms'], len(held) == 1)]
        for each in (each for quantity in QUANTITIES for each in station_ask(
                quantity, name, QUANTITIES[quantity][1], limits[quantity],
                peak=read[0].get(quantity), rms=read[1].get(quantity))):
            quantity, value, limit, within = each.quantity, each.value, each.limit, each.within
            title, unit, limited_by = QUANTITIES[quantity]
            out.peaks.append({'channel': name, 'quantity': quantity, 'value': value,
                              'limit': limit, 'within': within, 'measure': each.measure,
                              'rms': each.rms, 'peak': each.peak, 'factor': each.factor})
            if within is False:
                out.findings.append(SpecifyFinding.of(
                    f'peak_{quantity}', channel=channel, channel_name=name, measured=value,
                    unit=unit, limit=limit, severity='look',
                    measure='rms' if each.measure == 'rms' else '', actions=_WAYS[out.kind],
                    effect=f'The station cannot run the specification as it stands: its '
                           f'{limited_by} is reached at {100.0 * limit / value:.0f} % of it.'))
            if within is None and quantity not in said:
                said.add(quantity)
                out.findings.append(cannot(
                    quantity, _why_not(title, limited_by, value, limit, len(held)),
                    value=value, limit=limit, channels_held=len(held)))
    if rating.body_mass is None and held:
        out.notes.append('The shaker body is taken as fixed: no body mass was given.')
    return out


def _of_shaker(rating: ShakerRating, motion: Mapping[str, Any] | None, alone: bool
               ) -> dict[str, float | None]:
    """What a table's motion asks of its shaker, by quantity; the force with one control
    alone."""
    if motion is None:
        return {}
    return {'acceleration': motion['acceleration'],
            'velocity': float(rating.relative(motion['velocity'])),
            'displacement': float(rating.relative(motion['displacement'])),
            'force': rating.force_needed(motion['acceleration']) if alone else None}


#: what the force finding of several controls says, which the drives of an FRF answer
FORCE_OF_SEVERAL = 'which an FRF from the drives says'


def _why_not(title: str, limited_by: str, value: float | None, limit: float | None,
             channels: int) -> str:
    """Why one quantity was not judged."""
    if value is None and channels > 1:
        return (f'{title}: with more than one motion controlled the force on each shaker depends '
                f'on how they move together, {FORCE_OF_SEVERAL}')
    if value is None:
        return f'{title}: no moving mass was given'
    return f'{title}: no {limited_by} was given, so it is reported and not judged'


#: one channel read: its index, its name, and its peaks by quantity, with their rms by quantity
#: under 'rms', None for a waveform that is not a steady signal
_Read = list[tuple[int, str, dict[str, Any]]]


def _declared(obj: Any, out: StationCheck, index: int, name: str) -> bool:
    """Whether a record is an acceleration (or its density) in declared units; a
    finding says when it is not."""
    dimension = str(obj.ordinate_dim[index])
    if dimension in ('acceleration', 'acceleration**2/frequency'):
        return True
    of = dimension.removesuffix('**2/frequency').replace('_', ' ')
    said = ('its units are not declared' if dimension == 'unknown' else
            f'it is a rotation, an {of}' if of.startswith('angular') else
            f'it is a density of {of}' if dimension.endswith('**2/frequency') else f'it is of {of}')
    out.findings.append(cannot(
        'units', f'{said}, and the peaks are read from an acceleration along a line', index, name, dimension=dimension))
    return False


def _tone_peaks(tones: SineSweepSpecification, column: int) -> dict[str, Any]:
    """The peaks of every tone at one channel, added as if at one instant, and under 'rms' the
    rms of them together, each tone at its largest."""
    total: dict[str, Any] = dict.fromkeys(('acceleration', 'velocity', 'displacement'), 0.0)
    square = dict(total)
    for tone in tones.tones:
        curve = tones.tone_curve(tone.name)
        f = np.concatenate([np.asarray(curve.abscissa, dtype=float), tone.frequency])
        a = np.abs(np.concatenate([np.asarray(curve.ordinate)[column],
                                   tone.amplitude[:, column]]))
        w = 2.0 * np.pi * f
        for quantity, power in (('acceleration', 0), ('velocity', 1), ('displacement', 2)):
            largest = float(np.nanmax(a / w ** power))
            total[quantity] += largest
            square[quantity] += largest ** 2 / 2.0
    total['rms'] = {key: float(np.sqrt(value)) for key, value in square.items()}
    return total


def _tones_declared(tones: SineSweepSpecification, out: StationCheck) -> bool:
    if tones.ordinate_dim == 'acceleration' and tones.ordinate_unit is not None:
        return True
    out.findings.append(cannot('tones',
                                   'the tones are not an acceleration in declared units'))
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
            out.findings.append(cannot(
                'points', 'fewer than two points of it are written', i, name))
            continue
        edges = [edge for band in bands for center in (band.center, band.sweep_to)
                 if center is not None for edge in band.edges(center)]
        inside = [edge for edge in edges if written[0] < edge < written[-1]]
        lines = np.unique(np.concatenate([
            np.geomspace(written[0], written[-1], _LINES), written, inside]))
        floor = np.nan_to_num(np.real(record_at(spec, i, lines)), nan=0.0)
        peaks: dict[str, Any] = {}
        level_rms = {}
        for quantity, power, pick in (('acceleration', 0, max), ('velocity', 2, min),
                                      ('displacement', 4, min)):
            density = floor.copy()
            for band in bands:
                low, high = band.edges(pick(
                    c for c in (band.center, band.sweep_to) if c is not None))
                density[(lines >= low) & (lines <= high)] += band.level
            level_rms[quantity], peaks[quantity], _factor = _gaussian(
                lines, density / (2.0 * np.pi * lines) ** power, duration, None)
        if tones is not None:
            if name in tones.response_dof:
                more = _tone_peaks(tones, tones.response_dof.index(name))
                peaks = {key: value + more[key] for key, value in peaks.items()}
                level_rms = {key: float(np.hypot(value, more['rms'][key]))
                             for key, value in level_rms.items()}
            else:
                out.findings.append(cannot(
                    'tones', f'the tones have no level at {name}, so only the random is read', i,
                    name))
        held.append((i, name, {**peaks, 'rms': level_rms}))
    if held:
        out.notes.append(compared_as(duration))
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
            out.findings.append(cannot('stroke', str(error), i, name))
            continue
        held.append((i, name, {
            'acceleration': reading.peak_acceleration, 'velocity': reading.peak_velocity,
            'displacement': max(reading.travel_down, reading.travel_up), 'rms': None}))
    return held


def _shock(spec: Any, out: StationCheck, rating: ShakerRating, duration: float,
           tones: Any) -> _Read:
    from .shock_synthesis import suggested_rate, synthesize

    rate = suggested_rate(spec)
    try:
        made = synthesize(spec, sample_rate=rate, rating=rating)
    except ValueError as error:
        if rating == ShakerRating():
            out.findings.append(cannot('pulse', f'no pulse was synthesized to it: {error}'))
            return []
        out.findings.append(SpecifyFinding.of(
            'not_synthesized', facts={'rate': rate, 'rating': vars(rating)}, effect=f'None that the shaker can play was found: {error}'))
        try:
            made = synthesize(spec, sample_rate=rate)
        except ValueError as again:
            out.findings.append(cannot('pulse', f'no pulse was synthesized to it: {again}'))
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


#: a drive's demand as the table names it, and its SI unit where that is not the drive's own
_DEMANDS = {'drive': ('Drive', ''), 'force': ('Force at the drive', 'N'),
            'velocity': ('Velocity at the drive', 'm/s'),
            'stroke': ('Travel each way at the drive', 'm'), 'response': ('Response', '')}
#: two readings of one quantity this near are one, as a ratio: they are read on different lines.
#: This project's own
_SAME = 0.01


def drive_asks(prediction: DrivePrediction, checked: StationCheck,
               force_random_rms: float | None = None) -> list[StationAsk]:
    """What the predicted drives ask of the station, each held by `station_ask`: a
    quantity read at the drive that `checked` read already against the same limit, the
    same within a hundredth, is left out."""
    from ..units import SI

    quantity = {'force': 'force', 'velocity': 'velocity', 'stroke': 'displacement'}
    out = []
    for each in prediction.demands:
        read = [row['peak'] for row in checked.peaks if row['quantity'] == quantity.get(each.kind)
                and row['peak'] is not None and row['limit'] == each.rating]
        if any(abs(value - each.peak) <= _SAME * each.peak for value in read):
            continue
        limits = {'peak': each.rating}
        if each.kind == 'force' and force_random_rms is not None:
            limits = {**({} if each.rating is None else limits), 'rms': force_random_rms}
        title, unit = _DEMANDS[each.kind]
        out += station_ask(title, each.channel, unit or SI.label_text(each.dimension), limits,
                           rms=each.rms, peak=each.peak)
    return out


def from_asks(asked: Iterable[StationAsk]) -> list[SpecifyFinding]:
    """What `drive_asks` found over a limit or with none to hold it to, as findings."""
    kinds = {'Drive': 'peak_drive', 'Force at the drive': 'peak_force',
             'Velocity at the drive': 'peak_velocity',
             'Travel each way at the drive': 'peak_displacement', 'Response': 'peak_drive'}
    asked = list(asked)
    unheld = [each for each in asked if each.within is None]
    return [*(SpecifyFinding.of(
                kinds[each.quantity], channel_name=each.channel, measured=each.value,
                unit=each.unit, limit=each.limit, severity='look',
                measure='rms' if each.measure == 'rms' else '', actions=_WAYS['random'],
                effect='The station cannot run the specification as it stands.')
              for each in asked if each.within is False),
            *(cannot('response' if quantity == 'Response' else kinds[quantity],
                     f'{quantity}, {", ".join(at)}: no limit was given, so it is '
                     'reported and not judged', name=at[0] if len(at) == 1 else '',
                     channels_held=at)
              for quantity in dict.fromkeys(each.quantity for each in unheld)
              for at in [list(dict.fromkeys(each.channel for each in unheld
                                            if each.quantity == quantity))])]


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
            out.append(cannot(each.kind, f'{each.name}: no limit was given, so it is reported and '
                              'not judged', name=each.channel))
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
        return [cannot('notches', 'no limit channel has a profile over the lines read')]
    out = []
    for notch in prediction.notches:
        if notch.outside is False:
            continue
        out.append(SpecifyFinding.of(
            'notched', channel_name=prediction.control_label, bands=((notch.low, notch.high),),
            measured=float(notch.depth_db), unit='dB', measure='of notch',
            facts={'below_tolerance': bool(notch.outside)},
            effect=('The notch that holds the limit channel is below the tolerance.'
                    if notch.outside else 'The specification has no lower limit to hold the '
                    'notch to.')))
    return out
