"""Quantities in a report's text, kept in SI until its page is drawn. The units a project is shown
in belong to whoever is looking at it, so a text that has a level in it holds ``{{si:4.0:force}}``,
and the page has `0.8992 lbf` or `4 N` there, as the screen has the same number
(`report.resolve_references`)."""

from __future__ import annotations

import math
import re
from typing import Self

from ..core import names_said
from ..core.ranges import figures, quantities_said
from ..units import SI, SYSTEMS, UnitSystem, as_read, dimension_of, to_si

_HELD = re.compile(r'\{\{si:([^:{}]+):([^:{}]+?)(?::(value|unit))?(?::(full))?\}\}')
#: the figures a number is printed to
FIGURES = 4


class InSI(float):
    """A number in SI of a dimension, as a cell of a table holds it."""

    dimension: str

    def __new__(cls, value: float, dimension: str) -> Self:
        out = super().__new__(cls, value)
        out.dimension = dimension
        return out

    def __str__(self) -> str:
        return held(self, self.dimension, 'value') if math.isfinite(self) else ''


class Level(InSI):
    """A level a person signs for: with the zeros that end its figures (`core.ranges.figures`)."""

    def __str__(self) -> str:
        return held(self, self.dimension, 'value', full=True) if math.isfinite(self) else ''


class Figures(float):
    """A level with no known unit, as a cell of a table holds it."""

    def __str__(self) -> str:
        return figures(self) if math.isfinite(self) else ''


class UnitOf(str):
    """The unit a dimension is shown in, as a cell of a table holds it."""


def held(value: float, dimension: str, part: str = '', full: bool = False) -> str:
    """A value in SI as a text holds it: with its unit, or only its `part`, the 'value' or the
    'unit'; `full` with the zeros that end its figures. A text without that mark says what it
    always did, so a report issued with one is the same report."""
    return (f'{{{{si:{float(value)!r}:{dimension}{f":{part}" if part else ""}'
            f'{":full" if full else ""}}}}}')


def unit(dimension: str) -> UnitOf:
    """The unit a dimension is shown in, as a text holds it."""
    return UnitOf(held(0.0, dimension, 'unit'))


def in_units(text: str, us: UnitSystem, count: int = FIGURES) -> str:
    """A text with each quantity it holds in a unit system, to `count` significant figures. A mass is
    in pounds in a system of inches or feet, as a person reads one (`units.as_read`)."""
    def said(found: re.Match[str]) -> str:
        value, dimension, part, full = found.groups()
        system = as_read(us.name) if dimension == 'mass' and us.name in SYSTEMS else us
        try:
            words = system.label_text(dimension)
            size = float(system.from_si(float(value), dimension))
            number = figures(size, count) if full else f'{size:.{FIGURES}g}' \
                if count == FIGURES else f'{float(figures(size, count)):g}'
        except (KeyError, ValueError):          # no quantity: a text a person wrote
            return found.group(0)
        return {'value': number, 'unit': words}.get(part, f'{number} {words}'.strip())

    return _HELD.sub(said, text)


#: a unit a recorded sentence has a reading in, the longest spelling first
_UNIT = (r'\((?:m/s\*\*2|m/s\^2|m/s²)\)(?:\*\*2|\^2|²)/Hz|g(?:\*\*2|\^2|²)/Hz|'
         r'm/s\*\*2|m/s\^2|m/s²|in/s|mm/s|m/s|mm|m|g|N|Pa')
_SIZE = r'[-−]?\d[\d,]*(?:\.\d+)?(?:e[-+]?\d+)?'
_READING = re.compile(rf'(?<![\w.,/:])({_SIZE})(?: to ({_SIZE}))? ({_UNIT})(?![\w/^*²])')
#: a quantity said in another unit and in SI beside it, which a page says once
_TWICE = re.compile(rf'{_SIZE} (?:in/s|in|ft/s|ft|g|lbf|lb) \(({_SIZE} (?:{_UNIT}))\)')
#: what a person or a document wrote is left as it is: a name, and a quantity already held
_AS_WRITTEN = re.compile(r'(`[^`]*`|\{\{[^{}]*\}\})')


def _reading(found: re.Match[str]) -> str:
    low, high, unit = found.groups()
    of = 'acceleration**2/frequency' if unit.endswith('/Hz') else dimension_of(unit)
    if of is None:
        return found.group(0)

    # a density is no single quantity, so there is none to check its unit against
    tag = None if unit.endswith('/Hz') else of

    def each(number: str, part: str = '') -> str:
        plain = number.replace(',', '').replace('−', '-')
        # the zeros that end its figures were written to be read
        return held(float(to_si(float(plain), unit, tag)), of, part,
                    full='.' in plain and figures(float(plain)) == plain)

    return each(low) if high is None else f'{each(low, "value")} to {each(high)}'


def readings(text: str) -> str:
    """A sentence a step or a finding recorded, with each reading it has in a unit held in SI, so
    that the page has it in the units it is shown in, to four figures. A record keeps its sentences
    as they were written, whatever units its reader chose, and a name in one stays as it was
    given (`names_said.kept`)."""
    return names_said.outside(text, _readings)


def _readings(text: str) -> str:
    parts = _AS_WRITTEN.split(text)
    parts[::2] = [_READING.sub(_reading, _TWICE.sub(r'\1', each)) for each in parts[::2]]
    # and what is left of the units a step writes in
    return ''.join(quantities_said(each, lambda number, _unit, dimension: held(
        float(number), dimension)) if k % 2 == 0 else each for k, each in enumerate(parts))


def length(text: str) -> int:
    """The characters a text takes on the page, its units at their longest."""
    return len(in_units(text, SI))


def peak(value: float, quantity: str) -> str:
    """The largest displacement, velocity or acceleration of a sine, held as its peak: a
    displacement is said peak to peak, as test documents and every form of the program have it."""
    if quantity != 'displacement':
        return f'{held(value, quantity, full=True)} peak'
    return f'{held(2.0 * value, "length", full=True)} peak to peak'
