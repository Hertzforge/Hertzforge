"""What a sine sweep lets a resonance build, and how closely a test holds its frequency, from the
sweep alone.

A specification states a rate and not the damping of the test article. So the question is turned
round: at this rate, how sharp a resonance still comes within `STEADY_SHARE` of the height it would
reach if the sweep stood still on it? A sharper one is not tested to the level the specification
means. `highest_q` answers at one frequency and `lowest_frequency` answers the reverse, for a Q
somebody knows.

The measure is Davis's:

    eta = Q**2 K / (60 fn**2),    Q = 1 / (2 zeta),

with ``K`` the rate at the resonance in Hz a minute, so ``eta = Q**2 (df/dt) / fn**2`` with ``df/dt``
in Hz a second. The share of the steady height that a swept resonance reaches is a function of
``eta`` alone while the damping is light. The source states that for damping under 0.03 of critical
and gives the curve as a figure, from an integration; no number is read off it here.

The curve is worked out here instead. A light resonance answers a tone with a complex amplitude
that decays over ``tau = Q / (pi fn)`` seconds. With time counted in ``tau`` from the instant the
tone passes the resonance, and ``k = 2 eta / pi``, the amplitude as a share of the steady one is

    A(x) = integral from 0 to infinity of exp(-s) exp(1j k (x s - s**2 / 2)) ds
         = 0.5 sqrt(pi / a) erfcx((1 - 1j k x) / (2 sqrt(a))),    a = 1j k / 2,

and what is reached is its largest magnitude over ``x`` (`share_of`). 95 % is reached at an ``eta``
of about 0.83 (`light_eta`), and 0.9 gives 94 %. A resonance with more damping is not only a
function of ``eta``: under a Q of `LIGHT_Q` the share is read from a simulation of the one-mass
system driven at its base through the sweep (`core.sweep_rate.simulate_sweep`), which agrees with
the closed form above it (pinned in the tests).

Assumed: one linear resonance alone, its base driven, from rest long before; a rate that does not
change while the resonance is passed, which on a logarithmic sweep is the rate at the resonance;
and a level that does not change there either. A test that is controlled at the resonance, or two
resonances close together, is neither.

References
----------
1. Davis, R. B., Durham, R. C., and Brown, A. M. (2010). "The Response of a Mechanical Oscillator
   Due to Swept and Dithered Excitation." NASA Marshall Space Flight Center, NASA Technical
   Reports Server 20100021009 (free to read). Equation 10 for ``eta``, and the limit of 0.03 on
   the damping.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np

from .ranges import digits
from .sine import LINEAR, LOG
from .sweep_rate import simulate_sweep

#: the share of its steady height a resonance is asked to reach. The mobility standards ask for a
#: response within 5 % of the true one; taking it for a test is this project's own choice
STEADY_SHARE = 0.95
#: the Q above which the closed form for light damping stands for the simulation: a damping of
#: 0.005 of critical, well inside the 0.03 the source gives. This project's own
LIGHT_Q = 100.0

#: the control tick a Sine test starts with, in seconds, and the shortest and longest it takes: the
#: frequency is set anew once a tick and held between (`sds-control`'s sine configuration)
TICK_S, SHORTEST_TICK_S, LONGEST_TICK_S = 0.010, 0.002, 1.0

_LAWS = {'log': LOG, 'linear': LINEAR}


def hertz_per_second(frequency: float, rate: float, law: str) -> float:
    """How fast the frequency moves as the sweep passes `frequency`: `rate` itself on a linear
    sweep, in Hz/s, and ``f ln(2) rate / 60`` on a logarithmic one, in oct/min."""
    return float(rate if law == 'linear' else frequency * np.log(2.0) * rate / 60.0)


def eta_of(frequency: float, q: float, rate: float, law: str) -> float:
    """``Q**2 (df/dt) / f**2``: how fast the sweep is for a resonance there (reference 1, Eq. 10)."""
    return q ** 2 * hertz_per_second(frequency, rate, law) / frequency ** 2


def share_of(eta: float) -> float:
    """The share of its steady height a lightly damped resonance reaches at this `eta`."""
    from scipy.special import wofz

    if eta < 1e-4:
        return 1.0
    k = 2.0 * eta / np.pi
    a = 0.5j * k

    def height(x: np.ndarray) -> np.ndarray:
        # erfcx(z) = wofz(i z)
        return np.abs(0.5 * np.sqrt(np.pi / a) * wofz(1j * (1.0 - 1j * k * x) / (2.0 * np.sqrt(a))))

    # the peak comes after the resonance, by no more than a few decay times or a few half-widths
    x = np.linspace(0.0, 4.0 + 4.0 / np.sqrt(k), 2001)
    top = int(np.argmax(height(x)))
    fine = np.linspace(x[max(top - 1, 0)], x[min(top + 1, x.size - 1)], 201)
    return float(height(fine).max())


@lru_cache(maxsize=8)
def light_eta(share: float = STEADY_SHARE) -> float:
    """The `eta` at which a lightly damped resonance reaches `share`."""
    from scipy.optimize import brentq

    return float(brentq(lambda eta: share_of(eta) - share, 1e-3, 100.0, xtol=1e-6))


def reached(frequency: float, q: float, rate: float, law: str, *, descending: bool = False) -> float:
    """The share of its steady height a resonance of this Q reaches as the sweep passes it."""
    if not np.isfinite(q) or q <= 0.5:
        raise ValueError(f'a Q of {q:g} is no resonance; one is over 0.5')
    if q >= LIGHT_Q:
        return share_of(eta_of(frequency, q, rate, law))
    return float(simulate_sweep(frequency, q, -rate if descending else rate, _LAWS[law]).peak_share)


def highest_q(frequency: float, rate: float, law: str, *, descending: bool = False,
              share: float = STEADY_SHARE) -> float | None:
    """The highest Q at which a resonance at `frequency` still reaches `share` of its steady
    height; None when even one that hardly resonates (a Q of 1) does not.

    ``Q = f sqrt(eta / (df/dt))`` with the `eta` of `share`, for light damping; under a Q of
    `LIGHT_Q` found by simulation, since there the share depends on the Q as well."""
    q = frequency * np.sqrt(light_eta(share) / hertz_per_second(frequency, rate, law))
    if q >= LIGHT_Q:
        return float(q)
    low, high = 1.0, LIGHT_Q
    while high / low > 1.002:
        middle = float(np.sqrt(low * high))
        enough = reached(frequency, middle, rate, law, descending=descending) >= share
        low, high = (middle, high) if enough else (low, middle)
    return low if low > 1.0 else None


def lowest_frequency(q: float, rate: float, law: str, *, descending: bool = False,
                     share: float = STEADY_SHARE) -> float:
    """The frequency from which up a resonance of this Q reaches `share` of its steady height. A
    resonance gets more of its own cycles the higher it is, on either law."""
    eta = light_eta(share)
    if q < LIGHT_Q:
        # the share depends on the rate and the frequency through eta and the Q alone
        def enough(tried: float) -> bool:
            f = _at_eta(q, tried, rate, law)
            return reached(f, q, rate, law, descending=descending) >= share

        low, high = 0.01, 10.0
        while high / low > 1.002:
            middle = float(np.sqrt(low * high))
            low, high = (middle, high) if enough(middle) else (low, middle)
        eta = low
    return _at_eta(q, eta, rate, law)


def _at_eta(q: float, eta: float, rate: float, law: str) -> float:
    if law == 'linear':
        return float(q * np.sqrt(rate / eta))
    return float(q ** 2 * np.log(2.0) * rate / 60.0 / eta)


# ---- frequency ------------------------------------------------------------------------------


def frequency_step(frequency: float, rate: float, law: str, tick_s: float = TICK_S) -> float:
    """How far the frequency moves in one control tick, in Hz. A test sets it once a tick, so
    between two it is off the sweep by up to this."""
    if law == 'linear':
        return float(rate * tick_s)
    return float(frequency * np.expm1(np.log(2.0) * rate * tick_s / 60.0))


def allowed_hz(frequency: float, percent: float, hertz: float = 0.0) -> float:
    """What a tolerance of `percent` of the frequency, or `hertz` where that is wider, allows."""
    return max(frequency * percent / 100.0, hertz)


def longest_tick(band: tuple[float, float], rate: float, law: str, percent: float,
                 hertz: float = 0.0) -> float:
    """The longest control tick, in seconds, whose step stays within the tolerance all over the
    band. The tightest place is an end, or where the two ways of stating the tolerance meet."""
    low, high = band
    places = [low, high]
    if percent and hertz and low < 100.0 * hertz / percent < high:
        places.append(100.0 * hertz / percent)
    return min(allowed_hz(f, percent, hertz) / rate if law == 'linear' else
               60.0 * float(np.log2(1.0 + allowed_hz(f, percent, hertz) / f)) / rate
               for f in places)


def frequency_said(percent: float | None, hertz: float | None) -> str:
    """A tolerance on frequency in words."""
    return ', or '.join(([f'±{percent:g} %'] if percent else [])
                        + ([f'±{digits(hertz)} Hz'] if hertz else [])) \
        + ' where that is wider' * bool(percent and hertz)
