"""Mission profiles, tests that match their damage, margin and duration.

A structure's life is a list of events, each with its vibration, how
long it lasts and how often it happens. This module adds the damage of
those events, writes the test spectrum that does the same damage in a
chosen time, says what that shortening costs in peak response, and
keeps margin, minimum level and shortening as separate steps whose
effect on the level is listed one by one (`ladder`). The resonators,
the damage of each and the time-compression rule are `core.fatigue`'s;
nothing here computes them a second way.

**The profile.** An `Event` holds an acceleration spectrum or a time
history, its duration per occurrence and its number of occurrences.
Events join in `Series` (all of them happen: the damage spectra add and
the extreme response spectra envelope) or as `Alternatives` (any one of
them happens: both envelope), and either can hold the other. The
fatigue exponent b and the amplification Q are always given; neither
has a default here.

**Each event.** A spectrum is read by the closed form for a narrow-band
Gaussian response, so it is accepted only from an event declared steady
and Gaussian. A time history is counted by rainflow in each resonator's
response. Both are over the event's whole exposure, its duration times
its occurrences. A time history's extreme response stays the largest in
the record, whatever the exposure, which its notes say. `closed_form_gap`
reads a time history both ways and gives the difference.

**The stress proxy.** The stress in a part is taken as proportional to
the resonator's relative displacement z or to its pseudo-velocity
2 pi fn z (`PROXIES`). `core.fatigue` reads the pseudo-acceleration
(2 pi fn)^2 z. At one natural frequency the three differ by a constant,
so the damages differ by that constant to the power b. The choice sets
the units and the slope a damage spectrum is drawn with. It changes no
ratio of damages, no sum and no synthesized spectrum.

**Events that are not Gaussian.** A time history whose kurtosis is over
a threshold is held out of the damage a Gaussian test is written from,
and listed in `MissionSpectra.issue_separately` for replication or
kurtosis control. So is an event marked for either. An `Acceptance`
naming who accepted it is the only way an event over the threshold is
folded in; its damage is still the rainflow count of its own record. The
threshold can be moved, up to `KURTOSIS_CEILING`. The notes of the
mission and of the test name every event folded in that is not Gaussian,
with its kurtosis.

**Synthesis.** `synthesize` finds the spectrum whose damage over the
test duration T is the mission's. Both published inversions (`FORMS`)
work one natural frequency at a time and take the spectrum as flat
across that resonator's band:

- `'closed_form'`: the damage of the relative displacement of a
  resonator under a locally flat G, with K = C = 1, is
  fn T (Q G / (2 (2 pi fn)^3))^(b/2) Gamma(1 + b/2), so

      G = (2 (2 pi fn)^3 / Q) (D / (fn T Gamma(1 + b/2)))^(2/b).

- `'damage_index'`: each event is read at fn alone, as the index
  DP = fn T (G / (fn zeta))^(b/2), the indices add, and

      G = fn zeta (DP / (fn T))^(2/b).

Where every event is locally flat the two agree, since there the index
is the damage times a constant of fn, b and Q. They differ:

- at a peak or notch narrower than a resonator's band fn / Q: the
  closed form spreads it over the resonators that respond to it, the
  index repeats it, and misses it where it falls between the natural
  frequencies;
- where a spectrum begins or ends: the closed form sees part of a
  resonance and falls up to 3 dB, the index holds the level;
- outside every event's band: the closed form still finds the damage of
  resonators driven off their resonance and writes a level for it, the
  index is zero and writes none.

An event given as a time history has no density at fn to read. Its
index is its rainflow damage times the constant above, which is this
project's own bridge between the two forms.

The result is read forward again through the same resonators
(`SynthesizedTest.damage_error_db`), because neither form is exact
where the spectrum is not flat. No published source read for this gives
a rule for iterating the inversion, so the error is shown and not
corrected.

A spectrum that stops at the first and last natural frequency drives the
resonators there over part of their band, and does as little as a tenth
of the damage at them. So the mission is also read past both ends, and
`SynthesizedTest.extended` is the test carried on to where the ends of
the band are done. It is read between the natural frequencies as well,
where a peak narrower than their spacing can hide. The notes give every
shortfall over `LEVEL_TOLERANCE_DB` and where it is.

**The price.** A shortened test is louder, and may reach a response
service never did. Every synthesis and every compressed event carries
the test's extreme response over the highest of any service event
(`ResponsePrice`), and `response_finding` turns an excess over a stated
amount into something to decide.

**The simple rule.** `compress` trades time for level by one exponent,
through `fatigue.TimeCompression`. The exponent is written two ways
(`CONVENTIONS`), t2 being service time and t1 test time:

- `'rms_exponent'`: t2 / t1 = (S1 / S2)^m on the rms, which is
  (W1 / W2)^(m / 2) on the ASD. The usual 7.5 for random is this m.
- `'asd_exponent'`: t2 / t1 = (W1 / W2)^n on the ASD itself, n = m / 2.
  The same trade is 3.75 here.

A level over 2 on the rms, which is 4 on the ASD, is refused without an
acceptance, and the notes then give the level and the name. The same
caps hold for `synthesize`, on the spectrum it writes. A spectrum made
by either carries what it stands for (`Event.service`), so one that is
compressed again is judged against the service it first stood for. A test
longer than service comes out quieter, which is allowed and is in its
notes. An event held for replication or kurtosis control is
refused outright: the rule rests on a Gaussian response.

**Margin and floor.** `MARGINS` and `FLOORS` are values with the
document each came from. Documents disagree on the qualification margin
(3 dB in one family, 6 dB in another), and both are kept under their
own names. A spectrum takes one of them once. A margin below zero takes an
acceptance.

Not here: the uncertainty factor and the test factor of the mission
synthesis literature, whose formulas were not obtained from a source
that could be read. `user_damage_factor` multiplies the damage target
by a number of the user's own, one unless given.

References
----------
The combination of events and the closed form are restated from the
third, which follows the mission synthesis literature; the damage index
is the first's. The margins and minimum levels are the values printed
in the documents named beside each, and the resonator, its damage and
the compression rule are set out in `core.fatigue`.

1. MIL-STD-810H (2019), *Environmental Engineering Considerations and
   Laboratory Tests*, Method 514.8 (Vibration). Annex F, Appendix C: the
   damage index, its sum over events and its inversion. Annex A,
   paragraph 2.2: the time-compression rule and its caps.
2. NASA-HDBK-7005 (2001), *Dynamic Environmental Criteria*. The
   margins of an earlier test standard, as it tabulates them.
3. Angeli, A. *Mission Synthesis of Sine-on-Random Excitations*, MSc
   thesis, https://amslaurea.unibo.it/id/eprint/9759/. The damage and
   extreme response of events in series and in parallel, the closed
   form and its inversion.
4. NASA-STD-7001C (2026) and GSFC-STD-7000B (2021), *General
   Environmental Verification Standard (GEVS)*. Margins, durations and
   minimum workmanship spectra.
5. SMC-S-016 (2014). Margins, durations and a minimum unit spectrum
   that differ from the fourth's.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import pairwise
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import ArrayLike

from . import fatigue
from .breakpoints import running_rms
from .compliance import log_interpolate, record_at
from .fatigue import (
    CAP,
    DENSITY,
    ResponseSpectra,
    TimeCompression,
    checked_b,
    checked_duration,
    checked_q,
    exaggeration,
    history_spectra,
    psd_spectra,
    spectrum_refusal,
)
from .kurtosis import channel_kurtosis
from .specify_findings import SpecifyFinding
from .srs import damping_for
from .time_statistics import KURTOSIS_BAND

if TYPE_CHECKING:                                    # pragma: no cover
    from .averaging import Averaging
    from .data import Psd, Specification, TimeHistory

#: standard gravity, m/s^2: the published minimum spectra are in g^2/Hz
_G = 9.80665

#: the response the stress is taken as proportional to, and the power of
#: 2 pi fn that turns the pseudo-acceleration into it
PROXIES = {'relative_displacement': -2, 'pseudo_velocity': -1}

#: the two published inversions (see the module's text)
FORMS = ('closed_form', 'damage_index')

#: the two ways a time-compression exponent is written, and what the
#: number is the power of
CONVENTIONS = {
    'rms_exponent': 'the power of the rms ratio that gives the time ratio',
    'asd_exponent': 'the power of the ASD ratio that gives the time ratio',
}

#: the kurtosis above which an event is held out of a Gaussian test. No
#: published source sets it: it is this project's own, the top of the
#: band `core.time_statistics` flags a record outside.
KURTOSIS_THRESHOLD = KURTOSIS_BAND[1]

#: the highest that threshold may be set. Gaussian noise that is on for a
#: share of a record and silent for the rest has a kurtosis of 3 over the
#: share, so 6 is noise on for half of it. Past that the record is quiet
#: for most of its length, and no one steady level describes it. The
#: choice of half is this project's own.
KURTOSIS_CEILING = 6.0

#: what an event can be marked for instead of a Gaussian test
ROUTES = ('replication', 'kurtosis_control')

#: how far under its damage target, as decibels of level on the ASD, a
#: synthesized test is before its notes say so. This project's own: the
#: closed form of a smooth spectrum comes back within it.
LEVEL_TOLERANCE_DB = 0.25

#: how many octaves past each end of the band a synthesis is carried on,
#: and the shorter reach it is compared with to say what the reach itself
#: leaves out. This project's own: at Q = 10 the second octave changes
#: the ends by less than 0.1 dB.
REACH_OCTAVES = (1.0, 2.0)

#: how far past the end of a profile or a floor, as a share of the
#: frequency, the other takes over: a step cannot be written on
#: breakpoints, so it is written as a segment this short
_STEP = 1e-6


@dataclass(frozen=True)
class Acceptance:
    """Who accepted what a rule here would refuse, and why."""

    #: the person who accepted it
    by: str
    #: their reason, in their words
    reason: str = ''

    def __post_init__(self) -> None:
        if not (isinstance(self.by, str) and self.by.strip()):
            raise ValueError('an acceptance names the person who accepted')


def _accepted(acceptance: Any) -> Acceptance | None:
    """`acceptance`, or a ValueError for anything that names nobody."""
    if acceptance is None or isinstance(acceptance, Acceptance):
        return acceptance
    raise ValueError('an acceptance is an Acceptance naming who accepted, '
                     f'not {acceptance!r}')


def _who(acceptance: Acceptance) -> str:
    """The person an acceptance names, with their reason when given."""
    return acceptance.by + (f' ({acceptance.reason})' if acceptance.reason
                            else '')


def _positive(name: str, value: Any) -> float:
    """`value` as a positive finite float, or a ValueError naming it."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f'{name} {value!r} is not a number') from None
    if not (math.isfinite(number) and number > 0.0):
        raise ValueError(f'{name} {value!r} is not positive')
    return number


@dataclass(frozen=True, eq=False)
class Service:
    """What a test level stands for: a service event as it was before
    anything was compressed."""

    #: the event's name
    name: str
    #: its seconds, all occurrences together
    duration: float
    #: its spectrum. For a time history, the steady spectrum that does its
    #: damage in its own exposure
    asd: Psd
    #: which record of `asd`
    record: int = 0


def _stands_for(asd: Any) -> tuple[Service, ...]:
    """The service events a spectrum written here carries, () for one
    that is service itself. They are kept on the object and are lost where
    it is saved to a file or rebuilt from its arrays."""
    return getattr(asd, 'stands_for', ())


def _margins(asd: Any) -> tuple[Margin, ...]:
    """The margins a spectrum written here carries, kept as `_stands_for`
    is."""
    return getattr(asd, 'margins', ())


def _carried(made: Psd, asd: Psd) -> Psd:
    """`made` from `asd`, with what `asd` stands for and the margins on it
    kept."""
    made.stands_for = _stands_for(asd)
    made.margins = _margins(asd)
    return made


def _over_service(asd: Psd, service: Sequence[Service], frequency: np.ndarray
                  ) -> tuple[float, float, float, float]:
    """A test's level over the highest service level it stands for: the
    largest ratio on the ASD at `frequency`, where it is, the service
    level there, and the ratio on the overall rms over the test's own
    band, against the loudest one event. The first is infinite where
    service has no level."""
    test = np.real(record_at(asd, 0, frequency))
    held = np.isfinite(test) & (test > 0.0)
    f, test = frequency[held], test[held]
    highest = np.max([np.nan_to_num(np.real(
        record_at(each.asd, each.record, f)), nan=0.0) for each in service],
        axis=0)
    with np.errstate(divide='ignore'):
        ratio = test / highest
    at = int(np.argmax(ratio))
    band = fatigue.held_band(asd)
    loudest = max(np.nan_to_num(each.asd.area(each.record, *band))
                  for each in service)
    rms = math.sqrt(asd.area(0) / loudest) if loudest > 0.0 else math.inf
    return float(ratio[at]), float(f[at]), float(highest[at]), rms


def over_service(asd: Psd) -> tuple[float, float, float, float] | None:
    """How far a spectrum written here is over the service it stands for, at
    every line or breakpoint of its own: the largest ratio on the ASD
    (infinite where service has no level), the frequency it is at, the
    service level there, and the ratio on the overall rms against the
    loudest event. None for a spectrum that is service itself."""
    service = _stands_for(asd)
    if not service:
        return None
    return _over_service(asd, service, np.asarray(asd.abscissa, dtype=float))


def _judged(ratio: float, rms: float, where: str,
            acceptance: Acceptance | None, instead: str = '') -> str | None:
    """What the notes say of a test over the caps that somebody accepted,
    or None for one inside them. Raises for one nobody accepted."""
    # a test exactly at the cap is within it, whatever the last digit of
    # the power that got there
    if (ratio <= CAP['asd'] * (1.0 + 1e-9)
            and rms <= CAP['rms'] * (1.0 + 1e-9)):
        return None
    said = (f'{rms:.3g} on the rms ({ratio:.3g} on the ASD, '
            f'{10.0 * math.log10(ratio):.2f} dB{where}) is over the caps of '
            f'{CAP["rms"]:g} and {CAP["asd"]:g}')
    if acceptance is None:
        raise ValueError(f'{said}; {instead}it takes an acceptance naming who '
                         'accepted')
    return f'{said}, accepted by {_who(acceptance)}'


def _threshold(value: Any) -> float:
    """A kurtosis threshold, or a ValueError for one that would hold
    nothing back."""
    threshold = _positive('the kurtosis threshold', value)
    if threshold > KURTOSIS_CEILING:
        raise ValueError(
            f'a kurtosis threshold is at most {KURTOSIS_CEILING:g}, the '
            'kurtosis of Gaussian noise that is on for half of its record, not '
            f'{threshold:g}; an event over it is folded in by an Acceptance '
            'naming who accepted')
    return threshold


@dataclass(frozen=True)
class Event:
    """One event of a mission: its vibration, how long and how often."""

    #: its name, unique in a profile
    name: str
    #: an acceleration spectrum, or an acceleration time history
    data: Psd | TimeHistory
    #: seconds per occurrence; a time history's own length when None
    duration: float | None = None
    #: how many times it happens
    occurrences: float = 1.0
    #: which record of `data`
    record: int = 0
    #: the declaration a spectrum needs: its closed form holds only for a
    #: steady, Gaussian event
    steady_gaussian: bool = False
    #: one of `ROUTES` when the event is to be replicated or run under
    #: kurtosis control, whatever its kurtosis
    route: str | None = None

    def __post_init__(self) -> None:
        from .data import Psd, TimeHistory

        if not (isinstance(self.name, str) and self.name.strip()):
            raise ValueError('an event needs a name')
        said = f'event {self.name!r}'
        if self.route is not None and self.route not in ROUTES:
            raise ValueError(f'{said}: route {self.route!r} is not one of '
                             f'{", ".join(ROUTES)}')
        _positive(f'{said}: the number of occurrences', self.occurrences)
        if isinstance(self.data, Psd):
            refused = spectrum_refusal(self.data, self.record)
            if refused is None and not self.steady_gaussian:
                refused = ('a spectrum says nothing of how its level moves or '
                           'how its peaks are distributed; declare the event '
                           'steady and Gaussian, or give its time history')
        elif isinstance(self.data, TimeHistory):
            refused = fatigue.history_refusal(self.data, self.record)
            if refused is None and self.steady_gaussian:
                refused = ('a time history is always counted by rainflow, so '
                           'the steady and Gaussian declaration would do '
                           'nothing; give the event its spectrum instead')
        else:
            refused = 'an event holds a PSD or a time history'
        if refused is not None:
            raise ValueError(f'{said}: {refused}')
        if self.duration is not None or not self.is_history:
            try:
                checked_duration(self.duration)
            except ValueError as wrong:
                raise ValueError(f'{said}: {wrong}') from None

    @property
    def is_history(self) -> bool:
        """Whether the event is given as a time history."""
        from .data import TimeHistory

        return isinstance(self.data, TimeHistory)

    @property
    def exposure(self) -> float:
        """The seconds of all its occurrences together."""
        if self.duration is None:
            each = self.data.ordinate.shape[1] / self.data.sample_rate
        else:
            each = float(self.duration)
        return each * float(self.occurrences)

    @property
    def service(self) -> tuple[Service, ...]:
        """What an event given as a spectrum stands for: itself, or the
        events its spectrum was compressed or synthesized from."""
        if self.is_history:
            raise ValueError(f'event {self.name!r} is a time history; its '
                             'level is read from its damage')
        return _stands_for(self.data) or (
            Service(self.name, self.exposure, self.data, self.record),)


@dataclass(frozen=True)
class _Group:
    """Members joined one way; `Series` and `Alternatives` say which."""

    name: str
    members: tuple[Event | Series | Alternatives, ...]

    def __post_init__(self) -> None:
        members = tuple(self.members)
        object.__setattr__(self, 'members', members)
        if not members:
            raise ValueError(f'{self.name!r} holds no events')
        for each in members:
            if not isinstance(each, (Event, Series, Alternatives)):
                raise TypeError(f'{self.name!r} holds {each!r}, which is not '
                                'an event, a series or alternatives')


class Series(_Group):
    """Members that all happen: damage adds, extreme response envelopes."""


class Alternatives(_Group):
    """Members of which one happens: damage and extreme response both
    envelope."""


Profile = Event | Series | Alternatives


def _events(node: Profile) -> Iterator[Event]:
    """Every event of a profile, in order."""
    if isinstance(node, Event):
        yield node
    elif isinstance(node, _Group):
        for each in node.members:
            yield from _events(each)
    else:
        raise TypeError(f'{node!r} is not an event, a series or alternatives')


def _joined(node: Profile, values: Mapping[str, Any], adds: bool) -> Any:
    """`values`, one per event by name, joined up the profile: summed in
    a series when `adds`, enveloped otherwise. None where no event under
    `node` has one."""
    if isinstance(node, Event):
        return values.get(node.name)
    held = [value for value in (_joined(each, values, adds)
                                for each in node.members) if value is not None]
    if not held:
        return None
    if adds and isinstance(node, Series):
        return np.sum(held, axis=0)
    # fmax: a resonator whose extreme response one event does not give is
    # read from the events that do
    return np.fmax.reduce(held)


def _proxy_scale(frequency: np.ndarray, proxy: str) -> np.ndarray:
    """What turns the pseudo-acceleration into `proxy`, at each fn."""
    if proxy not in PROXIES:
        raise ValueError(f'stress proxy {proxy!r} is not one of '
                         f'{", ".join(PROXIES)}')
    return (2.0 * math.pi * frequency) ** PROXIES[proxy]


def damage_index(density: ArrayLike, frequency: ArrayLike, duration: float,
                 *, b: float, q: float) -> np.ndarray:
    """DP = fn T (G / (fn zeta))^(b/2), the damage index of a density G
    read at fn. Comparable between spectra at one fn only: the constants
    and the factors of fn alone are left out of it."""
    b, zeta = checked_b(b), damping_for(checked_q(q))
    fn = np.asarray(frequency, dtype=float)
    return (fn * checked_duration(duration)
            * (np.asarray(density, dtype=float) / (fn * zeta)) ** (b / 2.0))


def index_density(index: ArrayLike, frequency: ArrayLike, duration: float,
                  *, b: float, q: float) -> np.ndarray:
    """G = fn zeta (DP / (fn T))^(2/b), the inverse of `damage_index`."""
    b, zeta = checked_b(b), damping_for(checked_q(q))
    fn = np.asarray(frequency, dtype=float)
    return fn * zeta * (np.asarray(index, dtype=float)
                        / (fn * checked_duration(duration))) ** (2.0 / b)


def closed_form_density(damage: ArrayLike, frequency: ArrayLike,
                        duration: float, *, b: float, q: float) -> np.ndarray:
    """The acceleration density whose narrow-band damage over `duration`
    is `damage`, the damage being of the relative displacement in meters
    with K = C = 1: the closed form of the module's text."""
    b, q = checked_b(b), checked_q(q)
    fn = np.asarray(frequency, dtype=float)
    cycles = fn * checked_duration(duration) * math.gamma(1.0 + b / 2.0)
    return (2.0 * (2.0 * math.pi * fn) ** 3 / q
            * (np.asarray(damage, dtype=float) / cycles) ** (2.0 / b))


def _index_of(fds: np.ndarray, frequency: np.ndarray, b: float) -> np.ndarray:
    """The damage index a pseudo-acceleration damage stands for where the
    spectrum is locally flat. There 2 sigma^2 = pi fn Q G, and the index's
    G / (fn zeta) is 2 Q G / fn, so the two differ by 2 / (pi fn^2)."""
    return (fds * (2.0 / (math.pi * frequency ** 2)) ** (b / 2.0)
            / math.gamma(1.0 + b / 2.0))


@dataclass(frozen=True)
class EventReading:
    """One event's damage and extreme response, and whether it is in the
    damage a test is written from."""

    event: Event
    #: over the event's exposure, in pseudo-acceleration
    spectra: ResponseSpectra
    #: the damage index at each natural frequency
    index: np.ndarray
    #: a time history's kurtosis; None for a spectrum
    kurtosis: float | None = None
    #: why the event is held out, or None when it is folded in
    held: str | None = None
    #: who accepted folding it in, where that was needed
    acceptance: Acceptance | None = None


@dataclass(frozen=True)
class MissionSpectra:
    """A profile's damage and extreme response at one b and Q.

    `fds` and `ers` are of the pseudo-acceleration, as `core.fatigue`
    gives them; `damage` and `extreme` are the same in the stress proxy
    chosen. Both, and `index`, are None when every event is held out.
    """

    profile: Profile
    #: the natural frequencies, Hz
    frequency: np.ndarray
    b: float
    q: float
    #: one of `PROXIES`
    proxy: str
    #: every event's own reading, held out or not
    events: tuple[EventReading, ...]
    #: the damage of the events folded in
    fds: np.ndarray | None
    #: the extreme response of the events folded in
    ers: np.ndarray | None
    #: the damage index of the events folded in
    index: np.ndarray | None
    #: the seconds of the events folded in, the longest of alternatives
    duration: float
    #: the kurtosis above which an event was held out
    kurtosis_threshold: float

    @property
    def folded(self) -> tuple[EventReading, ...]:
        """The events the damage is made of."""
        return tuple(each for each in self.events if each.held is None)

    @property
    def held_out(self) -> tuple[EventReading, ...]:
        """The events left out of it."""
        return tuple(each for each in self.events if each.held is not None)

    @property
    def issue_separately(self) -> list[dict[str, Any]]:
        """The events to issue for replication or kurtosis control: each
        one's name, kurtosis, route when one was chosen, and why."""
        return [{'event': each.event.name, 'kurtosis': each.kurtosis,
                 'route': each.event.route, 'why': each.held}
                for each in self.held_out]

    @property
    def damage(self) -> np.ndarray | None:
        """`fds` in the stress proxy to the power b, SI."""
        if self.fds is None:
            return None
        return self.fds * _proxy_scale(self.frequency, self.proxy) ** self.b

    @property
    def extreme(self) -> np.ndarray | None:
        """`ers` in the stress proxy, SI."""
        if self.ers is None:
            return None
        return self.ers * _proxy_scale(self.frequency, self.proxy)

    @property
    def source(self) -> str | None:
        """Where the events came from together: `SIM` when any is
        simulated (`data.source_of`)."""
        from .data import source_of

        return source_of(each.event.data.source for each in self.events)

    @property
    def notes(self) -> tuple[str, ...]:
        """What the reader should know of each event, named."""
        said = []
        for each in self.events:
            said += [f'{each.event.name}: {note}'
                     for note in each.spectra.notes]
            if each.held is not None:
                said.append(f'{each.event.name}: held out, {each.held}')
        return (*said, *self.kurtosis_notes)

    @property
    def kurtosis_notes(self) -> tuple[str, ...]:
        """What was folded into a Gaussian test without being Gaussian:
        each event accepted and by whom, each let in by a threshold set
        over the default, and each less peaked than the band
        `core.time_statistics` flags a record outside."""
        said = []
        for each in self.folded:
            if each.kurtosis is None:
                continue
            what = f'{each.event.name}: a kurtosis of {each.kurtosis:.3g}'
            if each.acceptance is not None:
                said.append(f'{what} accepted in a Gaussian test by '
                            f'{_who(each.acceptance)}')
            elif each.kurtosis > KURTOSIS_THRESHOLD:
                said.append(f'{what} folded into a Gaussian test by a '
                            f'threshold set to {self.kurtosis_threshold:g}, '
                            f'over the usual {KURTOSIS_THRESHOLD:g}')
            elif each.kurtosis < KURTOSIS_BAND[0]:
                said.append(f'{what} is under {KURTOSIS_BAND[0]:g}, as of a '
                            'sine: a Gaussian test of the same damage has '
                            'higher peaks than the event')
        return tuple(said)


def _exposure(node: Profile, folded: set[str]) -> float:
    """The seconds of the folded events: added in a series, the longest
    of alternatives."""
    if isinstance(node, Event):
        return node.exposure if node.name in folded else 0.0
    each = [_exposure(member, folded) for member in node.members]
    return sum(each) if isinstance(node, Series) else max(each)


def _kurtosis_of(event: Event) -> float | None:
    """A time history event's kurtosis; None for a spectrum."""
    if not event.is_history:
        return None
    value = float(channel_kurtosis(event.data, [event.record])[0][1])
    if not math.isfinite(value):
        raise ValueError(f'event {event.name!r} has no kurtosis to judge')
    return value


def held_reason(event: Event, *,
                kurtosis_threshold: float = KURTOSIS_THRESHOLD) -> str | None:
    """Why `event` does not belong in a Gaussian test, in words, or None:
    it is marked for replication or kurtosis control, or its kurtosis is
    over the threshold, which is at most `KURTOSIS_CEILING`."""
    threshold = _threshold(kurtosis_threshold)
    if event.route is not None:
        return f'it is marked for {event.route.replace("_", " ")}'
    kurtosis = _kurtosis_of(event)
    if kurtosis is not None and kurtosis > threshold:
        return (f'its kurtosis of {kurtosis:.3g} is over {threshold:g}, so a '
                'Gaussian test does not stand for it')
    return None


def _read(event: Event, fn: np.ndarray, b: float, q: float,
          progress: Callable[[int, int], None] | None) -> tuple[
              ResponseSpectra, np.ndarray]:
    """An event's spectra over its exposure, and its damage index."""
    try:
        if event.is_history:
            spectra = history_spectra(
                event.data, event.record, b=b, q=q, duration=event.exposure,
                frequencies=fn, progress=progress)
            return spectra, _index_of(spectra.fds, fn, b)
        spectra = psd_spectra(
            event.data, event.record, b=b, q=q, duration=event.exposure,
            frequencies=fn, progress=progress)
    except ValueError as wrong:
        raise ValueError(f'event {event.name!r}: {wrong}') from None
    density = np.nan_to_num(np.real(record_at(event.data, event.record, fn)),
                            nan=0.0)
    return spectra, damage_index(density, fn, event.exposure, b=b, q=q)


def mission_spectra(profile: Profile, *, b: float, q: float,
                    frequencies: ArrayLike,
                    proxy: str = 'relative_displacement',
                    kurtosis_threshold: float = KURTOSIS_THRESHOLD,
                    acceptances: Mapping[str, Acceptance] | None = None,
                    progress: Callable[[int, int], None] | None = None
                    ) -> MissionSpectra:
    """The damage and extreme response of a mission profile.

    Parameters
    ----------
    profile : Event, Series or Alternatives
        The mission.
    b, q : float
        The fatigue exponent and the resonators' amplification; neither
        has a default.
    frequencies : array-like
        The natural frequencies every event is read at, Hz
        (`srs.octave_frequencies` makes a set).
    proxy : str, default 'relative_displacement'
        One of `PROXIES`: what `damage` and `extreme` are given in. It
        changes no comparison and no synthesis.
    kurtosis_threshold : float, default `KURTOSIS_THRESHOLD`
        The kurtosis above which a time history is held out. The default
        is this project's own. It is at most `KURTOSIS_CEILING`.
    acceptances : mapping of event name to Acceptance, optional
        Who accepted folding in an event over the threshold.
    progress : callable, optional
        Told (done, total) through each event in turn.

    Raises
    ------
    ValueError
        For two events of one name, a threshold over
        `KURTOSIS_CEILING`, an acceptance for an event that is absent,
        marked for a route or not over the threshold, and as
        `fatigue.fatigue_spectra` raises, naming the event.
    """
    b, q = checked_b(b), checked_q(q)
    fn = np.unique(np.atleast_1d(np.asarray(frequencies, dtype=float)))
    if not (fn.size and np.all(np.isfinite(fn)) and fn[0] > 0.0):
        raise ValueError('natural frequencies must be given, positive and '
                         'finite')
    _proxy_scale(fn, proxy)
    threshold = _threshold(kurtosis_threshold)
    events = list(_events(profile))
    names = [each.name for each in events]
    twice = sorted({name for name in names if names.count(name) > 1})
    if twice:
        raise ValueError(f'more than one event is named {", ".join(twice)}')
    given = {name: _accepted(each)
             for name, each in (acceptances or {}).items()}
    unknown = sorted(set(given) - set(names))
    if unknown:
        raise ValueError('an acceptance names an event the profile does not '
                         f'hold: {", ".join(unknown)}')
    readings = []
    for event in events:
        held = held_reason(event, kurtosis_threshold=threshold)
        acceptance = given.get(event.name)
        if acceptance is not None:
            if event.route is not None:
                raise ValueError(
                    f'event {event.name!r} is marked for '
                    f'{event.route.replace("_", " ")} and accepted into a '
                    'Gaussian test; take the mark off to fold it in')
            if held is None:
                raise ValueError(f'event {event.name!r} is not held out, so '
                                 'there is nothing to accept')
            held = None
        spectra, index = _read(event, fn, b, q, progress)
        readings.append(EventReading(event, spectra, index,
                                     _kurtosis_of(event), held, acceptance))
    folded = [each for each in readings if each.held is None]
    return MissionSpectra(
        profile=profile, frequency=fn, b=b, q=q, proxy=proxy,
        events=tuple(readings),
        fds=_joined(profile, {each.event.name: each.spectra.fds
                              for each in folded}, True),
        ers=_joined(profile, {each.event.name: each.spectra.ers
                              for each in folded}, False),
        index=_joined(profile, {each.event.name: each.index
                                for each in folded}, True),
        duration=_exposure(profile, {each.event.name for each in folded}),
        kurtosis_threshold=threshold)


@dataclass(frozen=True)
class ClosedFormGap:
    """One time history read both ways."""

    kurtosis: float
    #: the rainflow count of the record
    counted: ResponseSpectra
    #: the closed form on the record's own spectrum
    closed: ResponseSpectra

    @property
    def frequency(self) -> np.ndarray:
        """The natural frequencies, Hz."""
        return self.counted.frequency

    @property
    def damage_db(self) -> np.ndarray:
        """The closed form's damage over the count's, 10 log10; below
        zero where the closed form misses damage."""
        return 10.0 * np.log10(self.closed.fds / self.counted.fds)

    @property
    def level_db(self) -> np.ndarray:
        """The same as a change of level on the ASD: 2 / b of it."""
        return self.damage_db * 2.0 / self.counted.b

    @property
    def ers_db(self) -> np.ndarray:
        """The closed form's extreme response over the record's largest,
        20 log10."""
        return 20.0 * np.log10(self.closed.ers / self.counted.ers)

    @property
    def worst(self) -> dict[str, float]:
        """Where the two damages are furthest apart: the frequency, and
        the difference there in damage and in level."""
        at = int(np.argmax(np.abs(self.damage_db)))
        return {'frequency': float(self.frequency[at]),
                'damage_db': float(self.damage_db[at]),
                'level_db': float(self.level_db[at])}


def closed_form_gap(event: Event, *, b: float, q: float,
                    frequencies: ArrayLike,
                    averaging: Averaging | None = None) -> ClosedFormGap:
    """How far the Gaussian closed form is from the rainflow count of an
    event given as a time history.

    The record, leveled to its mean as the count levels it, is averaged
    into a spectrum with `averaging` (its own settings when omitted) and
    both are read over the event's exposure. Lines wider than a
    resonator's band fn / Q smear a peak in the spectrum, and that
    difference is then the averaging's and not the event's; give frames
    long enough for the lowest natural frequency.
    """
    if not event.is_history:
        raise ValueError(f'event {event.name!r} is a spectrum; the two '
                         'readings are compared on a time history')
    fn = np.unique(np.atleast_1d(np.asarray(frequencies, dtype=float)))
    counted, _index = _read(event, fn, b, q, None)
    leveled = copy.copy(event.data)
    leveled.ordinate = (event.data.ordinate
                        - event.data.ordinate.mean(axis=1, keepdims=True))
    closed = psd_spectra(leveled.compute_psds(averaging), event.record, b=b,
                         q=q, duration=event.exposure, frequencies=fn)
    kurtosis = _kurtosis_of(event)
    assert kurtosis is not None
    return ClosedFormGap(kurtosis, counted, closed)


@dataclass(frozen=True)
class ResponsePrice:
    """A test's extreme response against the highest of any service
    event, one value per natural frequency."""

    #: the natural frequencies, Hz
    frequency: np.ndarray
    #: the test's extreme response
    test: np.ndarray
    #: the highest of any service event, held-out events included, since
    #: the article sees those in service too
    service: np.ndarray
    #: the highest of the events folded into the damage; NaN if none
    folded: np.ndarray
    #: which service event is highest at each natural frequency
    event: tuple[str, ...]
    #: the seconds of record behind each service event given as a time
    #: history, by name. Its response is that record's own peak, not
    #: scaled to the event's exposure
    recorded: Mapping[str, float] = field(default_factory=dict)

    @property
    def excess_db(self) -> np.ndarray:
        """The test over service in decibels, 20 log10."""
        with np.errstate(divide='ignore', invalid='ignore'):
            return 20.0 * np.log10(self.test / self.service)

    @property
    def folded_excess_db(self) -> np.ndarray:
        """The same over the folded events alone, which a held-out event's
        peaks do not hide."""
        with np.errstate(divide='ignore', invalid='ignore'):
            return 20.0 * np.log10(self.test / self.folded)

    @property
    def largest_db(self) -> float:
        """The largest excess; below zero when the test stays under
        service at every natural frequency read."""
        return float(np.nanmax(self.excess_db))

    @property
    def at(self) -> int:
        """The index of the largest excess."""
        return int(np.nanargmax(self.excess_db))

    @property
    def largest_frequency(self) -> float:
        """The natural frequency of the largest excess, Hz."""
        return float(self.frequency[self.at])


def response_price(mission: MissionSpectra, test: ResponseSpectra
                   ) -> ResponsePrice:
    """Set a test's extreme response against a mission's.

    Raises ValueError when the two are read at different natural
    frequencies, b or Q, or no natural frequency has both responses.
    """
    if (test.q != mission.q or test.b != mission.b
            or test.frequency.shape != mission.frequency.shape
            or not np.allclose(test.frequency, mission.frequency, rtol=1e-9,
                               atol=0.0)):
        raise ValueError('the test and the mission are read at different '
                         'natural frequencies, Q or b')
    every = np.stack([each.spectra.ers for each in mission.events])
    service = np.fmax.reduce(every)
    top = np.argmax(np.where(np.isfinite(every), every, -np.inf), axis=0)
    names = [each.event.name for each in mission.events]
    price = ResponsePrice(
        mission.frequency, test.ers, service,
        np.full(service.shape, np.nan) if mission.ers is None else mission.ers,
        tuple(names[k] for k in top),
        {each.event.name: (each.event.data.ordinate.shape[1]
                           / each.event.data.sample_rate)
         for each in mission.events if each.event.is_history})
    if not np.isfinite(price.excess_db).any():
        raise ValueError('no natural frequency has an extreme response in '
                         'both the test and service; the durations are too '
                         'short for one')
    return price


def response_finding(price: ResponsePrice, allowed_db: float
                     ) -> SpecifyFinding | None:
    """What to decide when the test's extreme response is over service by
    more than `allowed_db`, or None when it is not.

    No published limit on the excess was found, so the amount allowed is
    the caller's and has no default.
    """
    allowed = float(allowed_db)
    if not math.isfinite(allowed):
        raise ValueError(f'the allowed excess {allowed_db!r} dB is not finite')
    excess = price.excess_db
    over = np.isfinite(excess) & (excess > allowed)
    if not over.any():
        return None
    held = price.frequency[over]
    name = price.event[price.at]
    unscaled = '' if name not in price.recorded else (
        f' The highest there is the peak of {name}, read from '
        f'{price.recorded[name]:.4g} s of record and not scaled to the time '
        'it stands for, so some of the excess can be the short record.')
    return SpecifyFinding.of(
        'extreme_response_over_service',
        bands=((float(held[0]), float(held[-1])),),
        measured=price.largest_db, unit='dB',
        measure='over the highest response in service', limit=allowed,
        effect=(
            f'The test reaches a response {price.largest_db:.2f} dB above the '
            f'highest in service at {price.largest_frequency:.4g} Hz, so it '
            'can fail the structure in a way service would not.' + unscaled),
        details={'frequency': price.largest_frequency,
                 'count': int(over.sum()), 'of': int(excess.size),
                 'event': name})


def _dof(readings: Sequence[EventReading]) -> str:
    """The one DOF the folded events share, or '' when they differ."""
    dofs = {each.event.data.response_dof[each.event.record]
            for each in readings}
    return dofs.pop() if len(dofs) == 1 else ''


def _reach(mission: MissionSpectra) -> tuple[np.ndarray, float | None]:
    """The natural frequencies a synthesis is carried on to, past both
    ends of the mission's by the longer of `REACH_OCTAVES`, and the
    frequency that stopped it short, None when nothing did. The steps are
    the band's own at each end, none longer than a third of an octave.
    Where a folded spectrum begins or ends is among them, so a level is
    written up to there."""
    fn, reach = mission.frequency, 2.0 ** max(REACH_OCTAVES)
    top = min((each.event.data.sample_rate / fatigue.SAMPLES_PER_CYCLE
               for each in mission.folded if each.event.is_history),
              default=math.inf)
    high = min(fn[-1] * reach, max(top, fn[-1]))

    def steps(first: float, second: float, last: float) -> np.ndarray:
        step = min(max(second / first, first / second), 2.0 ** (1.0 / 3.0))
        count = max(math.ceil(abs(math.log(last / first)) / math.log(step)
                              - 1e-9), 0)
        return np.geomspace(first, last, count + 1)[1:]

    edges = [edge * (1.0 + inward) for each in mission.folded
             if not each.event.is_history
             for edge, inward in zip(
                 fatigue.held_band(each.event.data, each.event.record),
                 (1e-9, -1e-9), strict=True)]
    points = np.concatenate([
        steps(fn[0], fn[min(1, fn.size - 1)] if fn.size > 1 else 2.0 * fn[0],
              fn[0] / reach),
        steps(fn[-1], fn[-2] if fn.size > 1 else 2.0 * fn[-1], high),
        [edge for edge in edges if fn[0] / reach < edge < high]])
    return _apart(points, fn), (high if high < fn[-1] * reach * (1.0 - 1e-9)
                                else None)


def _apart(points: ArrayLike, taken: np.ndarray) -> np.ndarray:
    """`points`, each once, without the ones that are in `taken`."""
    points = np.unique(np.asarray(points, dtype=float))
    near = np.abs(np.log(points[:, None] / taken[None, :])) < 1e-6
    return points[~near.any(axis=1)]


def _between(mission: MissionSpectra) -> np.ndarray:
    """Natural frequencies between the mission's own, for finding what
    falls between them: no further apart than a resonator's band fn / Q,
    one at least in every gap, and one at the highest line each folded
    spectrum has there."""
    fn = mission.frequency
    points: list[float] = []
    for low, high in pairwise(fn):
        parts = max(math.ceil(math.log(high / low) * mission.q), 2)
        points += list(np.geomspace(low, high, parts + 1)[1:-1])
        for each in mission.folded:
            if each.event.is_history:
                continue
            f = np.asarray(each.event.data.abscissa, dtype=float)
            inside = np.nonzero((f > low) & (f < high))[0]
            if inside.size:
                level = np.real(each.event.data.ordinate[each.event.record])
                points.append(float(f[inside[np.argmax(level[inside])]]))
    return _apart(points, fn)


def _level_db(got: np.ndarray, wanted: np.ndarray, b: float) -> np.ndarray:
    """A damage over the one wanted, as decibels of level on the ASD."""
    with np.errstate(divide='ignore', invalid='ignore'):
        return 20.0 / b * np.log10(got / wanted)


@dataclass(frozen=True)
class SynthesizedTest:
    """A test spectrum written from a mission's damage, read back."""

    #: the test spectrum, breakpoints at the natural frequencies, no
    #: limits, marked simulated when any event is. It stops at the first
    #: and the last, where a resonator is then driven over part of its band
    asd: Specification
    #: the same spectrum carried on past both ends (`REACH_OCTAVES`), which
    #: does the damage at the ends too
    extended: Specification
    mission: MissionSpectra
    #: one of `FORMS`
    form: str
    #: the test's seconds
    duration: float
    #: the user's own factor on the damage target
    user_damage_factor: float
    #: the damage asked for, factor included, in pseudo-acceleration
    target: np.ndarray
    #: the test's own damage and extreme response
    test: ResponseSpectra
    price: ResponsePrice
    #: how far `extended` is from the target at each natural frequency, as
    #: decibels of level on the ASD
    extended_error_db: np.ndarray
    #: the most that the last octave of the reach changes that, dB: an
    #: estimate of what stopping there still leaves out
    edge_error_db: float
    #: natural frequencies between the mission's own, Hz
    between_frequency: np.ndarray
    #: how far `extended` is from the mission's damage at each, dB of level
    between_error_db: np.ndarray
    #: the test over the highest service ASD, the largest at any of its
    #: breakpoints; infinite where service has no level
    asd_ratio: float
    #: its overall rms over that of the loudest event, over its own band
    rms_ratio: float
    #: who accepted a level over the caps, when it is over
    acceptance: Acceptance | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def frequency(self) -> np.ndarray:
        """The natural frequencies, Hz."""
        return self.mission.frequency

    @property
    def damage_error_db(self) -> np.ndarray:
        """The test's damage over the target, 10 log10."""
        return 10.0 * np.log10(self.test.fds / self.target)

    @property
    def level_error_db(self) -> np.ndarray:
        """The same as a change of level on the ASD: 2 / b of it."""
        return self.damage_error_db * 2.0 / self.mission.b


def synthesize(mission: MissionSpectra, duration: float, *,
               form: str = 'closed_form', user_damage_factor: float = 1.0,
               dof: str | None = None, acceptance: Acceptance | None = None,
               progress: Callable[[int, int], None] | None = None
               ) -> SynthesizedTest:
    """The test spectrum that does a mission's damage in `duration`
    seconds, with its round trip and its price.

    The mission is read again past both ends of its band and between its
    natural frequencies. The first gives `extended`, the spectrum that
    does the damage at the ends of the band too; the second finds a peak
    that falls between. Every shortfall over `LEVEL_TOLERANCE_DB` is in
    the notes.

    The test is held to the caps of the simple rule, 4 on the ASD at each
    of its breakpoints and 2 on the overall rms, over the highest service
    level of the events folded in, as they were before any compression. A
    time history's level is that of the steady spectrum doing its damage
    in its own exposure. The part carried on past the band is not
    refused; its notes say where it is over.

    Parameters
    ----------
    mission : MissionSpectra
        From `mission_spectra`; its held-out events are not in the
        damage.
    duration : float
        The test's seconds.
    form : str, default 'closed_form'
        One of `FORMS`; the module's text says where they differ.
    user_damage_factor : float, default 1
        The user's own factor on the damage target. It is not the
        uncertainty factor or the test factor of the mission synthesis
        literature, which are not implemented.
    dof : str, optional
        Where the test is written; the folded events' one DOF when
        omitted, and blank when they differ.
    acceptance : Acceptance, optional
        Who accepted a level over the caps, or one where service has
        none.
    progress : callable, optional
        Told (done, total) as each event is read again.

    Raises
    ------
    ValueError
        When every event is held out, for a level over the caps with no
        acceptance, or fewer than two natural
        frequencies have a level.
    """
    if form not in FORMS:
        raise ValueError(f'form {form!r} is not one of {", ".join(FORMS)}')
    seconds = checked_duration(duration)
    factor = _positive('the damage factor', user_damage_factor)
    acceptance = _accepted(acceptance)
    if mission.fds is None or mission.index is None:
        raise ValueError('every event is held out for replication or kurtosis '
                         'control, so there is no damage to write a Gaussian '
                         'test from')
    fn, b, q = mission.frequency, mission.b, mission.q

    def inverted(fds: np.ndarray, index: np.ndarray, at: np.ndarray
                 ) -> np.ndarray:
        if form == 'damage_index':
            return index_density(factor * index, at, seconds, b=b, q=q)
        displacement = fds * _proxy_scale(at, 'relative_displacement') ** b
        return closed_form_density(factor * displacement, at, seconds, b=b,
                                   q=q)

    levels = inverted(mission.fds, mission.index, fn)
    some = np.isfinite(levels) & (levels > 0.0)
    if some.sum() < 2:
        raise ValueError('fewer than two natural frequencies have a level; a '
                         'spectrum needs two breakpoints')
    notes = []
    if not some.all():
        notes.append(f'{int((~some).sum())} natural frequencies hold no '
                     'density in any event and are left out of the spectrum')
    if mission.held_out:
        notes.append('held out of the damage: ' + ', '.join(
            each.event.name for each in mission.held_out))
    notes += mission.kurtosis_notes
    at = _dof(mission.folded) if dof is None else dof
    first = mission.folded[0].event
    comment = (f'damage of {len(mission.folded)} events in {seconds:g} s, '
               f'b = {b:g}, Q = {q:g}, {form}')

    def written(frequency: np.ndarray, level: np.ndarray, said: str
                ) -> Specification:
        held = np.isfinite(level) & (level > 0.0)
        return _specification(frequency[held], level[held], at, said,
                              mission.source,
                              first.data.ordinate_unit[first.record])

    asd = written(fn, levels, comment)
    past, stopped = _reach(mission)
    between = _between(mission)
    more = np.unique(np.concatenate([past, between]))
    read = {each.event.name: _read(each.event, more, b, q, progress)
            for each in mission.folded}
    more_fds = _joined(mission.profile, {name: spectra.fds for
                                         name, (spectra, _i) in read.items()},
                       True)
    more_index = _joined(mission.profile, {name: index for
                                           name, (_s, index) in read.items()},
                         True)
    whole = np.concatenate([fn, past])
    order = np.argsort(whole)
    service: tuple[Service, ...] = ()
    for each in mission.folded:
        if not each.event.is_history:
            service += each.event.service
            continue
        index = np.concatenate([each.index, read[each.event.name][1][
            np.searchsorted(more, past)]])
        # over its own exposure the inversion gives the event's own level
        own = _specification(
            whole[order], index_density(index, whole, each.event.exposure,
                                        b=b, q=q)[order], at,
            f'{each.event.name}: the steady spectrum of its damage',
            each.event.data.source, None)
        service += (Service(each.event.name, each.event.exposure, own),)
    ratio, where, level, rms = _over_service(asd, service, fn[some])
    over = _judged(ratio, rms, (f' at {where:.4g} Hz' if level > 0.0 else
                                f', with no service level at {where:.4g} Hz'),
                   acceptance)
    if over is not None:
        notes.append(over)
    below = 20.0 * math.log10(rms)
    longer = seconds > mission.duration * (1.0 + 1e-9)
    if below < -LEVEL_TOLERANCE_DB or (longer and below < 0.0):
        notes.append(_quieter(-below, seconds, mission.duration))
    asd.stands_for = service
    asd.margins = tuple(dict.fromkeys(
        each for reading in mission.folded
        for each in _margins(reading.event.data)))
    test = psd_spectra(asd, b=b, q=q, duration=seconds, frequencies=fn)
    beyond = np.concatenate([levels, inverted(more_fds, more_index, more)[
        np.searchsorted(more, past)]])[order]
    whole = whole[order]
    extended = written(whole, beyond,
                       f'{comment}, carried on past {fn[0]:g} and '
                       f'{fn[-1]:g} Hz')
    _carried(extended, asd)
    out = _apart(extended.abscissa, fn)
    if out.size:
        beyond_ratio, where, level, _rms = _over_service(extended, service,
                                                         out)
        if beyond_ratio > CAP['asd'] * (1.0 + 1e-9):
            notes.append(
                'carried on past the band the test has '
                + (f'{beyond_ratio:.3g} times the service ASD' if level > 0.0
                   else 'a level where service has none') +
                f' at {where:.4g} Hz')
    checked = np.concatenate([fn, between])
    target = np.concatenate([mission.fds, more_fds[
        np.searchsorted(more, between)]]) * factor
    order = np.argsort(checked)
    got = np.empty(checked.size)
    got[order] = psd_spectra(extended, b=b, q=q, duration=seconds,
                             frequencies=checked[order]).fds
    errors = _level_db(got, target, b)
    near = 2.0 ** min(REACH_OCTAVES) * (1.0 + 1e-9)
    close = (whole >= fn[0] / near) & (whole <= fn[-1] * near)
    shorter = psd_spectra(written(whole[close], beyond[close], comment), b=b,
                          q=q, duration=seconds, frequencies=fn)
    edge = float(np.nanmax(np.abs(
        _level_db(shorter.fds, target[:fn.size], b) - errors[:fn.size])))
    notes += _shortfalls(fn, _level_db(test.fds, target[:fn.size], b),
                         errors[:fn.size], between, errors[fn.size:],
                         extended, edge, stopped)
    return SynthesizedTest(
        asd=asd, extended=extended, mission=mission, form=form,
        duration=seconds, user_damage_factor=factor,
        target=factor * mission.fds, test=test,
        price=response_price(mission, test),
        extended_error_db=errors[:fn.size], edge_error_db=edge,
        between_frequency=between, between_error_db=errors[fn.size:],
        asd_ratio=ratio, rms_ratio=rms,
        acceptance=None if over is None else acceptance, notes=tuple(notes))


def _quieter(decibels: float, seconds: float, service: float) -> str:
    """What the notes say of a test under the level of service."""
    said = f'the test is {decibels:.2f} dB below service in level'
    if seconds > service:
        said += (f', because it runs longer: {seconds:.4g} s for '
                 f'{service:.4g} s')
    return (f'{said}. What depends on level and not on time, a rattle or a '
            'yield, is tested less than service does')


def _shortfalls(fn: np.ndarray, own: np.ndarray, carried: np.ndarray,
                between: np.ndarray, missed: np.ndarray,
                extended: Specification, edge: float, stopped: float | None
                ) -> list[str]:
    """What a test's notes say of the damage it does not do: at its
    natural frequencies as written and carried on, and between them."""

    def worst(error: np.ndarray) -> int | None:
        low = np.where(np.isfinite(error), error, np.inf)
        k = int(np.argmin(low)) if low.size else 0
        return k if low.size and low[k] < -LEVEL_TOLERANCE_DB else None

    said = []
    span = f'{extended.abscissa[0]:.4g} to {extended.abscissa[-1]:.4g} Hz'
    k = worst(own)
    if k is not None:
        count = int((own < -LEVEL_TOLERANCE_DB).sum())
        said.append(
            f'the test spectrum stops at {fn[0]:.4g} and {fn[-1]:.4g} Hz and '
            f'does less than the damage asked for at {count} of {fn.size} '
            f'natural frequencies, {-own[k]:.2f} dB low in level at '
            f'{fn[k]:.4g} Hz. The same spectrum carried on over {span} is '
            'given with it')
    k = worst(carried)
    if k is not None:
        said.append(f'Carried on, it is still {-carried[k]:.2f} dB low in '
                    f'level at {fn[k]:.4g} Hz')
    k = worst(missed)
    if k is not None:
        said.append(
            f'between the natural frequencies it is {-missed[k]:.2f} dB low in '
            f'level at {between[k]:.4g} Hz: the mission has a peak or an edge '
            'there that is narrower than their spacing. Read the mission on '
            'closer natural frequencies')
    said.append(
        f'carrying the spectrum on two octaves past its ends in place of one '
        f'changes its damage by up to {edge:.2g} dB of level, which is about '
        'what the ends still leave out')
    if stopped is not None:
        said.append(f'it is carried on no higher than {stopped:.4g} Hz, a '
                    'twentieth of the lowest sample rate of the records '
                    'folded in')
    return said


def _specification(frequency: ArrayLike, levels: ArrayLike, dof: str,
                   comment: str, source: str | None,
                   unit: str | None) -> Specification:
    """A target at breakpoints, with no limits, labeled with `source`."""
    from .data import Specification

    made = Specification(frequency, np.atleast_2d(levels), response_dof=[dof],
                         ordinate_dim=[DENSITY], ordinate_unit=[unit],
                         comment=[comment])
    made.source = source
    return made


def _one_record(asd: Any, record: int) -> None:
    """Raise unless `record` of `asd` is a density a step here can move."""
    refused = spectrum_refusal(asd, record)
    if refused is None and getattr(asd, 'narrowbands', ()):
        refused = ('the specification carries narrow bands over its floor; '
                   'move the floor and its bands where they are written')
    if refused is not None:
        raise ValueError(refused)


def raised(asd: Psd, decibels: float, record: int = 0, *,
           comment: str = '') -> Psd:
    """One record of `asd` with every level moved by `decibels`, read
    between its points as it was. A specification's limits are not
    carried: they belong to the level they were written for."""
    from .data import Psd

    _one_record(asd, record)
    moved = float(decibels)
    if not math.isfinite(moved):
        raise ValueError(f'a change of {decibels!r} dB is not finite')
    levels = np.real(asd.ordinate[record]) * 10.0 ** (moved / 10.0)
    said = comment or f'{moved:+.2f} dB'
    if asd.interpolation == 'log_log':
        return _carried(
            _specification(asd.abscissa, levels, asd.response_dof[record],
                           said, asd.source, asd.ordinate_unit[record]), asd)
    made = Psd(asd.abscissa, levels[None],
               response_dof=[asd.response_dof[record]],
               ordinate_dim=[DENSITY],
               ordinate_unit=[asd.ordinate_unit[record]], comment=[said],
               bandwidth=asd.bandwidth)
    made.source = asd.source
    return _carried(made, asd)


@dataclass(frozen=True)
class Compression:
    """A test shortened by the simple rule, inside the caps or accepted
    over them."""

    #: the trade, with b the exponent on the rms
    trade: TimeCompression
    #: one of `CONVENTIONS`
    convention: str
    #: the exponent as it was given, in that convention
    exponent: float
    #: service seconds
    service_duration: float
    #: test seconds
    test_duration: float
    #: who accepted a level over the caps, when it is over
    acceptance: Acceptance | None = None
    #: the seconds of service before any compression
    original_duration: float = math.nan
    #: what earlier compressions had already added to the ASD, dB
    earlier_db: float = 0.0
    notes: tuple[str, ...] = ()

    @property
    def level_db(self) -> float:
        """What the test adds to the ASD, dB."""
        return self.trade.decibels

    @property
    def total_db(self) -> float:
        """What this and every earlier compression add to it, dB."""
        return self.earlier_db + self.trade.decibels


def compress(service_duration: float | Compression, *, exponent: float, convention: str,
             test_duration: float | None = None,
             level_db: float | None = None,
             acceptance: Acceptance | None = None) -> Compression:
    """Trade time for level at one exponent, inside the caps.

    Parameters
    ----------
    service_duration : float or Compression
        The seconds the test stands for. A `Compression` shortens its
        test again, and the two together are held to the caps.
    exponent : float
        The fatigue exponent; no default.
    convention : str
        What `exponent` is the power of, one of `CONVENTIONS`; no
        default, because the same number means twice the exponent in one
        as in the other.
    test_duration, level_db : float
        One of the two: the test's seconds, from which the level follows,
        or the decibels added, from which the time follows. Decibels are
        the same number on the rms and on the ASD.
    acceptance : Acceptance, optional
        Who accepted a level over 2 on the rms (4 on the ASD).

    Raises
    ------
    ValueError
        For a level over the caps with no acceptance, saying the shortest
        test they allow, and for both or neither of `test_duration` and
        `level_db`.
    """
    if isinstance(service_duration, Compression):
        service = service_duration.test_duration
        original = service_duration.original_duration
        earlier = service_duration.total_db
    else:
        service = original = checked_duration(service_duration)
        earlier = 0.0
    return _compressed(service, original, earlier, exponent, convention,
                       test_duration, level_db, acceptance)


def _compressed(service: float, original: float, earlier: float,
                exponent: float, convention: str, test_duration: float | None,
                level_db: float | None, acceptance: Acceptance | None
                ) -> Compression:
    """`compress`, with `earlier` dB already on the ASD of a test that
    stands for `original` seconds."""
    if convention not in CONVENTIONS:
        raise ValueError(f'convention {convention!r} is not one of '
                         f'{", ".join(CONVENTIONS)}')
    if exponent is None:
        checked_b(None)
    given = _positive('the fatigue exponent', exponent)
    b = checked_b(given if convention == 'rms_exponent' else 2.0 * given)
    acceptance = _accepted(acceptance)
    if (test_duration is None) == (level_db is None):
        raise ValueError('give the test duration or the level change, one of '
                         'the two')
    if level_db is None:
        seconds = checked_duration(test_duration)
        factor = exaggeration(service / seconds, b)
    else:
        if not math.isfinite(float(level_db)):
            raise ValueError(f'a level change of {level_db!r} dB is not finite')
        factor = 10.0 ** (float(level_db) / 10.0)
        seconds = service / fatigue.compression_ratio(factor, b)
    trade = TimeCompression(b, service / seconds, factor)
    whole = 10.0 ** (earlier / 10.0) * factor
    over = _judged(
        whole, math.sqrt(whole),
        ' with the compressions before it' if earlier else '', acceptance,
        '' if earlier else
        f'they allow {trade.at_cap:.4g} to 1, a test of '
        f'{service / trade.at_cap:.4g} s, or ')
    notes = [] if over is None else [over]
    total = 10.0 * math.log10(whole)
    if earlier:
        notes.append(f'compressed more than once: {total:+.2f} dB in all over '
                     f'the {original:.4g} s of service it first stood for')
    if total < -1e-9:
        notes.append(_quieter(-total, seconds, original))
    return Compression(trade, convention, given, service, seconds,
                       None if over is None else acceptance, original,
                       earlier, tuple(notes))


@dataclass(frozen=True)
class CompressedEvent:
    """An event's spectrum shortened by the simple rule, with its price."""

    asd: Psd
    compression: Compression
    test: ResponseSpectra
    price: ResponsePrice
    notes: tuple[str, ...] = ()


def compress_event(event: Event, *, exponent: float, convention: str,
                   q: float, frequencies: ArrayLike,
                   test_duration: float | None = None,
                   level_db: float | None = None,
                   acceptance: Acceptance | None = None,
                   kurtosis_threshold: float = KURTOSIS_THRESHOLD
                   ) -> CompressedEvent:
    """Shorten one steady, Gaussian event by the simple rule (`compress`),
    and price the result.

    An event marked for replication or kurtosis control, or whose
    kurtosis is over the threshold, is refused whatever is accepted. A
    time history has no level to raise and is refused too: give the event
    its spectrum, or use `synthesize`.

    An event whose spectrum was itself compressed or synthesized here is
    held to the caps against the service it first stood for
    (`Event.service`), not against its own level.
    """
    held = held_reason(event, kurtosis_threshold=kurtosis_threshold)
    if held is not None:
        raise ValueError(f'event {event.name!r} cannot be compressed: {held}. '
                         'Replication and kurtosis control run in real time')
    if event.is_history:
        raise ValueError(f'event {event.name!r} is a time history; the rule '
                         'raises a spectrum. Give the event its spectrum, '
                         'declared steady and Gaussian, or synthesize the '
                         'test from its damage')
    service, notes, earlier = event.service, [], 0.0
    original = event.exposure
    if _stands_for(event.data):
        given = np.asarray(event.data.abscissa, dtype=float)
        ratio, where, level, rms = _over_service(event.data, service, given)
        if not level > 0.0:
            raise ValueError(
                f'event {event.name!r} was compressed or synthesized already, '
                f'and has a level at {where:.4g} Hz where the service it '
                'stands for has none, so a second compression cannot be held '
                'to a cap')
        earlier = 10.0 * math.log10(max(ratio, rms ** 2))
        original = sum(each.duration for each in service)
        notes.append('the extreme response is set against the event given, '
                     'which already stands for '
                     + ', '.join(each.name for each in service))
    done = _compressed(event.exposure, original, earlier, exponent,
                       convention, test_duration, level_db, acceptance)
    b = done.trade.b
    mission = mission_spectra(event, b=b, q=q, frequencies=frequencies)
    said = done.trade.describe()
    if _stands_for(event.data):
        # the trade's own verdict on the cap knows only this step
        said = (f'{said.split(";")[0]}; {done.total_db:+.2f} dB in all over '
                'the service it first stood for')
    asd = raised(event.data, done.level_db, event.record,
                 comment=f'{event.name}: {said}')
    asd.stands_for = service
    test = psd_spectra(asd, b=b, q=q, duration=done.test_duration,
                       frequencies=mission.frequency)
    return CompressedEvent(asd, done, test, response_price(mission, test),
                           (*done.notes, *notes))


@dataclass(frozen=True)
class Margin:
    """Decibels added for a test's purpose, and where they come from."""

    name: str
    #: the test's purpose
    purpose: str
    #: what is added to the environment, dB
    decibels: float
    #: the document the value is from
    reference: str
    #: the document family; two families' values are never merged
    family: str = ''
    #: the seconds per axis the same document asks for; information, never
    #: applied by the margin
    axis_seconds: float | None = None


_NASA = ('NASA-STD-7001C (2026), Table 1; the same margin in GSFC-STD-7000B '
         '(2021), Table 2.2-2')
_SMC = ('SMC-S-016 (2014), Table 6.3-3; the same margins for MIL-STD-1540C as '
        'NASA-HDBK-7005 (2001) tabulates it')

#: margins on a random vibration environment by test purpose
MARGINS: dict[str, Margin] = {each.name: each for each in (
    Margin('nasa_acceptance', 'acceptance', 0.0, _NASA, 'NASA-STD-7001', 60.0),
    Margin('nasa_protoflight', 'protoflight', 3.0, _NASA, 'NASA-STD-7001',
           60.0),
    Margin('nasa_qualification', 'qualification', 3.0, _NASA, 'NASA-STD-7001',
           120.0),
    Margin('smc_acceptance', 'acceptance', 0.0, _SMC, 'SMC-S-016', 60.0),
    Margin('smc_protoqualification', 'protoqualification', 3.0, _SMC,
           'SMC-S-016', 120.0),
    Margin('smc_qualification', 'qualification', 6.0, _SMC, 'SMC-S-016',
           180.0),
)}


#: the name of a margin that is the user's own value and no preset
FREE = 'free'


def margin(value: str | float | Margin,
           acceptance: Acceptance | None = None) -> Margin:
    """A preset by its name in `MARGINS`, a `Margin`, or a value of the
    user's own in decibels. A margin adds, so one below zero is refused
    without an acceptance, whose name is then in its reference."""
    acceptance = _accepted(acceptance)
    if isinstance(value, str):
        if value not in MARGINS:
            raise ValueError(f'margin {value!r} is not one of '
                             f'{", ".join(MARGINS)}')
        return MARGINS[value]
    chosen = value if isinstance(value, Margin) else Margin(
        FREE, 'chosen by the user', float(value),
        "no reference: the user's own value")
    number = float(chosen.decibels)
    if not math.isfinite(number) or (number < 0.0 and acceptance is None):
        raise ValueError(f'a margin of {number:g} dB is not zero or more; one '
                         'below zero takes an acceptance naming who accepted')
    if number < 0.0:
        assert acceptance is not None
        return replace(chosen, reference=(f'{chosen.reference}; below zero, '
                                          f'accepted by {_who(acceptance)}'))
    return chosen


def one_preset(held: Sequence[Margin], chosen: Margin) -> None:
    """Raise when `chosen` would be a second preset beside those `held`:
    each document's margin is the whole of what it asks for, so two are
    never added. A value of the user's own goes on top of a preset."""
    presets = [each.name for each in held if each.name != FREE]
    if presets and chosen.name != FREE:
        raise ValueError(
            f'it already carries {presets[0]}, and margins from two documents, '
            f'or two of one, are not added; {chosen.name} goes on the '
            'spectrum before any margin')


def with_margin(asd: Psd, value: str | float | Margin, record: int = 0, *,
                acceptance: Acceptance | None = None) -> Psd:
    """One record of `asd` with a margin added (`margin`), and nothing
    else changed. The comment lists every margin on it. A second preset on
    one that carries a preset is refused (`one_preset`)."""
    chosen = margin(value, acceptance)
    one_preset(_margins(asd), chosen)
    held = (*_margins(asd), chosen)
    made = raised(asd, chosen.decibels, record, comment='; '.join(
        f'{each.decibels:+g} dB margin, {each.name} ({each.reference})'
        for each in held))
    made.margins = held
    return made


@dataclass(frozen=True)
class Floor:
    """A minimum spectrum and the document it is printed in."""

    name: str
    #: breakpoints, Hz
    frequency: tuple[float, ...]
    #: levels at them, g^2/Hz, power law between
    level: tuple[float, ...]
    #: what it is written for: read before using it
    applies_to: str
    reference: str

    @property
    def grms(self) -> float:
        """Its overall level, g rms."""
        return float(running_rms(self.frequency, self.level)[-1])


#: minimum workmanship spectra; none is applied unless asked for
FLOORS: dict[str, Floor] = {each.name: each for each in (
    Floor('nasa_component', (20.0, 80.0, 500.0, 2000.0),
          (0.01, 0.04, 0.04, 0.01), 'components under 50 kg',
          'NASA-STD-7001C (2026), minimum workmanship'),
    Floor('gsfc_heavy_component', (20.0, 2000.0), (0.01, 0.01),
          'components over 182 kg',
          'GSFC-STD-7000B (2021), Table 2.4-4'),
    Floor('smc_unit_acceptance', (20.0, 150.0, 800.0, 2000.0),
          (0.0053, 0.04, 0.04, 0.00644), 'units, acceptance',
          'SMC-S-016 (2014), Figure 6.3.5-1'),
)}


@dataclass(frozen=True)
class Floored:
    """A profile raised to a floor, and where the floor governs."""

    asd: Psd
    floor: Floor
    #: the bands, Hz, where the floor is above the profile
    governs: tuple[tuple[float, float], ...]


def with_floor(asd: Psd, floor: str | Floor, record: int = 0) -> Floored:
    """The higher of a profile and a minimum spectrum at every frequency.

    Between breakpoints both are power laws, so their maximum is one too,
    with a breakpoint added wherever they cross. Where the floor runs
    beyond the profile's band the floor is the test there. A profile on
    lines is read at its lines, and refused when they do not span the
    floor.
    """
    _one_record(asd, record)
    if isinstance(floor, str):
        if floor not in FLOORS:
            raise ValueError(f'floor {floor!r} is not one of '
                             f'{", ".join(FLOORS)}')
        floor = FLOORS[floor]
    ff = np.asarray(floor.frequency, dtype=float)
    fl = np.asarray(floor.level, dtype=float) * _G ** 2
    x = np.asarray(asd.abscissa, dtype=float)
    y = np.real(asd.ordinate[record]).astype(float)
    said = f'not below {floor.name} ({floor.reference})'
    if asd.interpolation != 'log_log':
        left, right = asd.bin_bounds()
        if left.min() > ff[0] or right.max() < ff[-1]:
            raise ValueError(
                f'the profile\'s lines run {x[0]:g} to {x[-1]:g} Hz and the '
                f'floor {ff[0]:g} to {ff[-1]:g} Hz; write the profile on '
                'breakpoints, or on lines that span the floor')
        low = np.nan_to_num(log_interpolate(x, ff, fl), nan=0.0)
        over = low > y
        made = raised(asd, 0.0, record, comment=said)  # carries the rest
        made.ordinate = np.maximum(y, low)[None]
        return Floored(made, floor, _runs(left, right, over))
    good = np.isfinite(y) & (y > 0.0) & (x > 0.0)
    held = np.nonzero(good)[0]
    if held.size != held[-1] - held[0] + 1:
        raise ValueError('the profile has breakpoints with no level inside '
                         'its band, a gap a floor cannot be laid across')
    x, y = x[good], y[good]
    steps = [edge for ends in (x, ff)
             for edge in (ends[0] * (1.0 - _STEP), ends[-1] * (1.0 + _STEP))]
    points = np.concatenate([x, ff, steps])
    points = np.unique(points[(points >= min(x[0], ff[0]))
                              & (points <= max(x[-1], ff[-1]))])

    def both(at: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return (np.nan_to_num(log_interpolate(at, x, y), nan=0.0),
                np.nan_to_num(log_interpolate(at, ff, fl), nan=0.0))

    ours, low = both(points)
    crossings = []
    for k in range(points.size - 1):
        ends = np.array([ours[k], ours[k + 1], low[k], low[k + 1]])
        if not np.all(ends > 0.0):
            continue
        before = math.log(ends[0] / ends[2])
        after = math.log(ends[1] / ends[3])
        if before * after < 0.0:
            share = before / (before - after)
            crossings.append(points[k]
                             * (points[k + 1] / points[k]) ** share)
    points = np.unique(np.concatenate([points, crossings]))
    ours, low = both(points)
    made = _carried(_specification(points, np.maximum(ours, low),
                                   asd.response_dof[record], said, asd.source,
                                   asd.ordinate_unit[record]), asd)
    # each segment is governed by one of the two throughout, so its middle
    # says which
    middle = np.sqrt(points[:-1] * points[1:])
    ours, low = both(middle)
    over = low > ours * (1.0 + 1e-9)
    return Floored(made, floor, _runs(points[:-1], points[1:], over))


def _runs(left: np.ndarray, right: np.ndarray, over: np.ndarray
          ) -> tuple[tuple[float, float], ...]:
    """The bands made of neighboring cells where `over` is true."""
    out: list[tuple[float, float]] = []
    k = 0
    while k < over.size:
        if over[k]:
            start = k
            while k + 1 < over.size and over[k + 1]:
                k += 1
            out.append((float(left[start]), float(right[k])))
        k += 1
    return tuple(out)


def ladder(environment: Psd, profile: Psd | None = None,
           margined: Psd | None = None, shortened: Psd | None = None,
           record: int = 0) -> list[dict[str, Any]]:
    """The levels a specification was built through, in order: the
    environment's limit, the shaped profile, after margin, after
    duration.

    One dict per step given: 'step', 'rms' (m/s^2) and 'grms' over the
    step's whole band, 'low' and 'high' of that band in Hz, 'step_db' the
    change in overall rms from the step before (None for the first) and
    'total_db' from the environment. A step left out is not listed, so a
    list with no margin row had no margin step. `record` is read in a step
    that holds several; the steps here write one record each.
    """
    steps = (('environment limit', environment), ('shaped profile', profile),
             ('after margin', margined), ('after duration', shortened))
    rows: list[dict[str, Any]] = []
    for name, asd in steps:
        if asd is None:
            if name == 'environment limit':
                raise ValueError('the ladder starts at the environment limit')
            continue
        at = record if getattr(asd, 'num_records', 0) != 1 else 0
        refused = spectrum_refusal(asd, at)
        if refused is not None:
            raise ValueError(f'{name}: {refused}')
        rms = math.sqrt(asd.area(at))
        low, high = fatigue.held_band(asd, at)
        rows.append({
            'step': name, 'rms': rms, 'grms': rms / _G, 'low': low,
            'high': high,
            'step_db': (20.0 * math.log10(rms / rows[-1]['rms'])
                        if rows else None),
            'total_db': (20.0 * math.log10(rms / rows[0]['rms'])
                         if rows else 0.0)})
    return rows
