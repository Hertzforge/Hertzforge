"""The one way a range is printed, and the digits a frequency or a level is.

`f'{low_to_high(20.0, 2000.0):g} Hz'` is *20 to 2000 Hz*. Where both ends print the same at the
precision asked for, the range is that one value: *0.09*, not *0.09 to 0.09*.

`digits` is the rule for a number in words: four significant figures, every figure before the
decimal point kept, and never an exponent where a frequency would have none. `hertz` is a
frequency or a band with its unit, and `lasting` a duration in the unit it is best read in, with
its seconds beside it by `lasting_whole`. `figures` keeps the zeros that end a level.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from . import names_said

#: the significant figures of a number in words. This project's own: a level is known to about
#: a tenth of a decibel, 1 % of an rms, and a line to a part in a thousand at best
FIGURES = 4

#: a band of a spectrum is named where a repair moved it by more than this many decibels, against
#: the same record without the frames repaired. This project's own, and no standard's
BAND_DIFFERS_DB = 1.0

#: a phase error between two channels over this many degrees at the highest frequency is reported,
#: and a skew that is not known to it is not determined. This project's own, and no standard's
PHASE_LIMIT_DEG = 5.0

#: the phases between two channels may stand this many degrees from one delay's, beyond noise,
#: before there is no one delay between them. Phases that follow none stand 52 from it, read to a
#: half turn. This project's own, and no standard's
SKEW_SCATTER_DEG = 20.0


def assumed_past(held: Sequence[Mapping[str, Any]], covers: Sequence[float]) -> str:
    """That a tolerance over the frequencies `covers` is about a level with no data behind it where
    the ends of its limit were `held` flat, each with its `end`, 'first' or 'last', and the
    `level_from_hz` it was held from."""
    ends = {each['end']: each['level_from_hz'] for each in held}
    low, high = float(covers[0]), float(covers[-1])
    return (f'Assumed: the tolerance covers {low_to_high(digits(low), digits(high))} Hz, and the '
            f'limit was measured from {digits(ends.get("first", low))} to '
            f'{digits(ends.get("last", high))} Hz. Past that it is about a level held flat, with '
            'no data behind it')


def digits(value: float, toward: int = 0) -> str:
    """A frequency or a level to `FIGURES` significant figures: *1903*, *52.97*, *25600*.

    `toward` is 1 for the figure at or above the value and -1 for the one at or below it, for an
    end of a band that a person types back and that has to stay inside."""
    value = float(value)
    if not math.isfinite(value) or value == 0.0 or not 1e-4 <= abs(value) < 1e9:
        return f'{value:.{FIGURES}g}'
    places = max(FIGURES - 1 - math.floor(math.log10(abs(value))), 0)
    said = f'{value:.{places}f}'
    if toward * (float(said) - value) < 0.0:
        said = f'{float(said) + toward * 10.0 ** -places:.{places}f}'
    return said.rstrip('0').rstrip('.') if '.' in said else said


def as_shown(value: float, *own: float) -> float:
    """`value`, or the first of `own` that is shown as it is (`digits`): an end of a band that a
    person types back as they read it is that end, though it has more figures than they saw."""
    return next((float(each) for each in own if digits(each) == digits(value)), float(value))


def figures(value: float, count: int = FIGURES) -> str:
    """A level to `count` significant figures, each of them written: *0.01350*, *0.1250*, *30.00*.
    A page a person signs shows how well a level is stated, which `digits` leaves out. One under
    0.0001 is in powers of ten, *9.859e-05*, so that none is longer than a sheet's column."""
    value = float(value)
    if value == 0.0 or not math.isfinite(value):
        return f'{value:g}'
    held = f'{value:.{count - 1}e}'
    power = int(held.partition('e')[2])
    return f'{float(held):.{max(count - 1 - power, 0)}f}' if -4 <= power < 8 else held


def hertz(low: float, high: float | None = None, outward: int = 0) -> str:
    """A frequency with its unit, or the two ends of a band: *1903 Hz*, *20 to 2000 Hz*.

    A band a person types an end of is rounded so that what is typed does what was meant:
    `outward` is 1 for a band to stay beside, whose ends as said hold all of it, and -1 for one to
    stay inside, which holds both ends as said."""
    if high is None:
        return f'{digits(low)} Hz'
    ends = (-outward, outward) if low < high else (0, 0)
    return f'{low_to_high(digits(low, ends[0]), digits(high, ends[1]))} Hz'


def lasting(seconds: float) -> str:
    """A duration in the largest unit it is a round number of, to `FIGURES` figures: *90 s*,
    *5 min*, *10 h*. One that is not round in minutes or hours is given in each it takes, so that
    nothing of it is lost: *1 h 1 min 40 s*. A time a person types back is given by `digits`."""
    seconds = float(seconds)
    if not math.isfinite(seconds) or abs(seconds) < 120.0:
        return f'{digits(seconds)} s'
    for size, unit in ((3600.0, 'h'), (60.0, 'min')):
        count = seconds / size
        if unit == 'min' and abs(count) >= 120.0:       # 10 h 20 min, and not 620 min
            break
        if abs(count) >= 1.0 and math.isclose(float(digits(count)) * size, seconds, rel_tol=1e-9):
            return f'{digits(count)} {unit}'
    whole = float(digits(seconds)) if abs(seconds) < 1e4 else round(seconds)
    hours, rest = divmod(whole, 3600.0)
    minutes, left = divmod(rest, 60.0)
    parts = ((hours, 'h'), (minutes, 'min'), (left, 's'))
    return ' '.join(f'{digits(count)} {unit}' for count, unit in parts if count)


def lasting_whole(seconds: float) -> str:
    """A duration as `lasting` has it and in seconds, which is how a controller takes it:
    *20 min (1,200 s)*. One that is said in seconds is said once."""
    said = lasting(seconds)
    whole = float(digits(seconds)) if abs(seconds) < 1e4 else round(seconds)
    return f'{said} ({whole:,.15g} s)' if re.search('[hn]', said) else said


@dataclass(frozen=True)
class low_to_high:  # written where a format takes a value, as a function is
    """The two ends of a range, each printed by the format given. `unit` stands after the first
    end too, for a text that repeats it: *0.1 s to 0.3 s*."""

    low: Any
    high: Any
    unit: str = ''

    def __format__(self, spec: str) -> str:
        low, high = format(self.low, spec), format(self.high, spec)
        return low if low == high else f'{low}{self.unit} to {high}'

    def __str__(self) -> str:
        return format(self, '')


#: what a sentence says in SI, by its unit, and the dimension it is of
SAID_IN_SI = {'(m/s²)²/Hz': 'acceleration**2/frequency', 'm/s²': 'acceleration', 'm/s^2': 'acceleration',
              'm/s**2': 'acceleration', 'm/s': 'velocity', 'm': 'length', 'N': 'force', 'kg': 'mass'}
#: a quantity said in words. One in brackets right after another, "0.2 in (0.00508 m)", is that one
#: in SI, and stays
_SAID_NUMBER = r'-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'
#: with it the numbers before it that share its unit: the other end of a range, "0.5 to 2 m/s²", and
#: a list after a colon, "20 Hz: 0.96, 1.06, 1.2 (m/s²)²/Hz". One after a word, "Flight 2, 5 m/s²",
#: is part of a name
_SAID_QUANTITY = re.compile(
    rf'(?<![\w.(])((?:(?<=: )(?:{_SAID_NUMBER}, )+(?:and )?|{_SAID_NUMBER} (?:to|and) )?)'
    rf'({_SAID_NUMBER}) ('
    + '|'.join(map(re.escape, sorted(SAID_IN_SI, key=len, reverse=True))) + r')(?![\w²^*/·])')


#: the range of what several findings read, "(0.5 to 2) m/s"
_SAID_SPAN = re.compile(
    rf'\(({_SAID_NUMBER}) to ({_SAID_NUMBER})\) ('
    + '|'.join(map(re.escape, sorted(SAID_IN_SI, key=len, reverse=True))) + r')(?![\w²^*/·])')


def quantities_said(text: str, shown: Callable[[str, str, str], str]) -> str:
    """A sentence with each quantity it says in SI put as `shown` puts it, given the number and
    the unit as written and the dimension they are of. A record keeps its sentences in SI, and
    what prints one says it in the units its reader chose. A name in it (`names_said.kept`) stays
    as it was given."""
    def put(found: re.Match[str]) -> str:
        before, number, unit = found.groups()
        last = shown(number, unit, SAID_IN_SI[unit])
        # the unit is said once, after the last of them
        after = last[len(last.partition(' ')[0]):]
        return re.sub(_SAID_NUMBER, lambda each: shown(
            each[0], unit, SAID_IN_SI[unit]).removesuffix(after), before) + last

    def span(found: re.Match[str]) -> str:
        low, high, unit = found.groups()
        low, high = (shown(each, unit, SAID_IN_SI[unit]) for each in (low, high))
        return f'({low.partition(" ")[0]} to {high.replace(" ", ") ", 1)}'

    return names_said.outside(
        text, lambda said: _SAID_QUANTITY.sub(put, _SAID_SPAN.sub(span, said)))
