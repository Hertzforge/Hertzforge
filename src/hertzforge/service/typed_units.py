"""A typed value and its unit: read as written, or in the unit the param names, and said back.

A number of a param that is a physical quantity may be typed with its unit ("100 m/s^2",
"0.25 in", "600 N"), whatever the project displays. One typed bare is read as the param says
(`reads`): a `length` or a `quantity` in the connection's display unit of it (`units.system`),
any other in the unit the param states. A unit of another kind is refused by name.

Each value of a Specify operation is said back as it was understood, with SI beside it where the
display unit is another ("Acceleration: 100 g (980.7 m/s²)"): in the answer of a preview and of a
run (`echo`), and in the note of the step it is recorded in (`noted`). What is said back is read
from what the step holds (`recorded`), a value kept from an earlier step among it (`kept`), and not
from what was sent."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from contextvars import ContextVar
from typing import Any

from hertzforge.core.environment import issued_object
from hertzforge.core.ranges import digits, lasting

from . import display_units
from .descriptors import Operation, Param, Resolved
from .protocol import bad_request, refused

_NUMBER = r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'
_WRITTEN = re.compile(rf'^\s*({_NUMBER})\s*([^\d\s.].*?)\s*$')
#: a power written as a digit alone after a letter, the 2 of m/s2
_POWER = re.compile(r'(?<=[A-Za-z])([2-4])(?![\w.])')
#: units no scale takes to SI, taken only as the param's own
_OWN = ('dB', '%', 'octaves')
#: what a text of several values in decibels says of itself
IN_DB = 'a bare number is in dB; or type it, "3 dB, 2 dB"'
#: what a coordinate typed bare is in
BARE_PLACE = ('bare coordinates are in the project\'s display unit of length, in unless '
              '`units.system` has set another; or type the unit, "0, -73, 38.1 mm"')
#: decibels written after a number, those of a slope by the octave
_DECIBELS = re.compile(rf'({_NUMBER})\s*dB(?:\s*(?:per\s+|/\s*)oct(?:aves?)?)?(?![A-Za-z²/])',
                       re.IGNORECASE)
#: the dimension of a param's own unit, where a unit may be typed in its place
_FIXED = {'s': 'time', 'Hz': 'frequency', 'm/s': 'velocity', 'm': 'length', 'N': 'force',
          'kg': 'mass', 'm/s²': 'acceleration', 'deg': 'angle'}
#: what stands between groups of three digits: a comma, a space of any width, an apostrophe
_MARK = '[,\'\u2019 \u00a0\u2009\u202f]'
#: a number typed alone with one between its digits
_MARKED = re.compile(rf'^\s*([-+]?\d+(?:{_MARK}\d+)+)(?![\d:])')
#: one in a text of 'name: number' pairs, where no other pair begins after it
_MARKED_PAIR = re.compile(
    rf':\s*([-+]?\d{{1,3}}(?:{_MARK}\d{{3}})+)(?![\w:])(?![^,;\n]*:)')
#: one in a list, where a comma may as well part two numbers: no number starts with two zeros
_MARKED_LIST = re.compile(
    rf'(?<![\w.])([-+]?\d{{1,3}}(?:{_MARK}\d{{3}})*{_MARK}0\d\d)(?![\w.:])')
#: the form an own floor is typed in
FLOOR_FORM = ('"Hz: level" for each breakpoint, a line each or apart by semicolons, such as '
              '"20: 0.01; 2000: 0.01"')
#: how many values of a text are said back before it is cut
_SHOWN = 8
#: what the operation running now read, {param: (its value, the words)}
_READ: ContextVar[Mapping[str, tuple[Any, str]]] = ContextVar('typed_units_read')
#: the request being run, for what it was run with (`recorded`, `kept`)
_RUNNING: ContextVar[Typed | None] = ContextVar('typed_units_running', default=None)


# ---- units ------------------------------------------------------------------------------------


def _scale(unit: str, like: str, what: str) -> float:
    """What takes a value in `unit` to SI, where it is a unit of the same kind as `like`."""
    from hertzforge.units import UnitError, normalize_unit, si_transform, unit_registry

    # as one types it: m/s2 is m/s^2
    unit = _POWER.sub(r'^\1', unit)
    try:
        kinds = [unit_registry().Quantity(1.0, normalize_unit(each)).dimensionality
                 for each in (unit, like)]
        scale, offset = si_transform(unit)
    except (UnitError, ValueError, TypeError, AttributeError, SyntaxError):
        raise bad_request(f'{what}: {unit!r} is not a unit known here; type the number alone or '
                          f'with a unit such as {like}') from None
    except Exception as error:  # noqa: BLE001 - the unit parser has errors of its own
        raise bad_request(f'{what}: {unit!r} is not a unit known here ({error})') from None
    if kinds[0] != kinds[1] or offset:
        raise bad_request(f'{what}: {unit!r} is not a unit of it; give one such as {like}')
    return float(scale)


def _own(written: str, unit: str) -> bool:
    """Whether what is written is a unit no scale takes to SI, "db" and "octave" with it."""
    return unit in _OWN and written.lower() in (unit.lower(), unit.removesuffix('s'))


def _unmarked(text: str, what: str, marked: re.Pattern[str] = _MARKED) -> None:
    """Refuse a number with a mark between its digits: 1,000 is a thousand to one person and one
    to another."""
    found = marked.search(text)
    if found is None:
        return
    number = found.group(1)
    first, *rest = re.split(_MARK, number)
    decimal = f', or {float(f"{first}.{rest[0]}")!r} if a decimal comma was meant' \
        if len(rest) == 1 else ''
    raise bad_request(
        f'{what}: {number!r} has a mark between its digits. A comma is a decimal mark in half the '
        f'world, so what was meant is not guessed: write {first}{"".join(rest)} without a '
        f'separator{decimal}')


def entries(text: str, what: str, form: str, by_number: bool = False) -> list[tuple[str, str]]:
    """The 'name: number' entries of a text, a line each or in one line between semicolons. One
    that is not of the `form` is refused with it, two of them apart by a comma among those;
    `by_number` where the name is a number, which has no colon in it."""
    out = []
    for line in filter(None, (each.strip() for each in text.split('\n' if '\n' in text else ';'))):
        name, colon, number = line.rpartition(':')
        two = re.search(rf':\s*{_NUMBER}[^,:]*,', name) or by_number and ':' in name
        if not two and colon:
            _unmarked(number, f'{what}, {name.strip()}')
        if not colon or not name.strip() or two or ',' in number:
            raise bad_request(f'{what} is typed as {form}; {line!r} is not that')
        out.append((name.strip(), number.strip()))
    return out


def _split(text: str) -> tuple[float, str] | None:
    """A number and the unit written after it; None for anything else."""
    try:
        float(text)
        return None
    except ValueError:
        found = _WRITTEN.match(text)
    return None if found is None else (float(found.group(1)), found.group(2))


def quantity(text: str, unit: str, what: str) -> float:
    """A number in `unit`, typed bare or with a unit of the same kind; `unit` is '' for one that
    takes none. Anything else is refused, with what it is of and the text."""
    _unmarked(text, what)
    held = _split(text)
    try:
        number, written = (float(text), unit) if held is None else held
    except ValueError:
        number, written = math.nan, unit
    if not math.isfinite(number):
        raise bad_request(f'{what}: {text.strip()!r} is not a number'
                          + (f', in {unit} or with its unit' if unit else ''))
    if written == unit or _own(written, unit):
        return number
    if not unit or unit in _OWN:
        raise bad_request(f'{what}: {text.strip()!r} is not a number '
                          + (f'in {unit}' if unit else 'without a unit'))
    what = f'{what}: {text.strip()!r}'
    return number * _scale(written, unit, what) / _scale(unit, unit, what)


def _figures(value: float) -> str:
    return digits(value)


def _as_typed(text: str, unit: str) -> str:
    """A number as it was typed, with its unit; with `unit`, the one it is read in, where it was
    typed bare. A text so held is what was typed to whoever opens a form with it, and is read the
    same whatever the project displays by then."""
    text = text.strip()
    return text if _split(text) is not None or not unit else f'{text} {unit}'


def short_label(label: str) -> str:
    """A label without what it says of 0 and of blank, and without its example."""
    return re.split(r',? \(?(?:0|blank)\b| \(|, as "', label)[0].rstrip(',')


def in_words(value: float, dimension: str, system: str) -> str:
    """A value in SI in the display unit, with SI beside it where that is another."""
    from hertzforge.units import SI, as_read

    shown = as_read(system)
    words = f'{_figures(float(shown.from_si(value, dimension)))} {shown.label_text(dimension)}'
    si = SI.label_text(dimension)
    return words if shown.label_text(dimension) == si else f'{words} ({_figures(value)} {si})'


# ---- what a param says of itself --------------------------------------------------------------


def reads(param: Param) -> str:
    """The unit a bare number of `param` is in, in words, and that another may be written;
    '' for a param that is no physical quantity."""
    if param.reads and (param.dimension is None or param.reads.startswith('bare ')):
        # its own words say what a bare number is in
        return param.reads
    if is_fraction(param):
        return 'a share of one, 0.95, or a percentage, "95 %" or 95'
    dimension = param.dimension
    if dimension is not None:
        from hertzforge.units import as_read

        start = as_read(display_units.START).label_text(dimension)
        also = f'; or type the unit, "100 {param.unit}"' if param.type == 'number' else (
            f'; {param.reads}' if param.reads else '')
        return (f'a bare number is in the project\'s display unit of {dimension}, {start} unless '
                f'`units.system` has set another{also}')
    if param.type == 'number' and param.unit in _FIXED:
        return f'a bare number is in {param.unit}, whatever the project displays'
    if param.type == 'number' and param.unit in _OWN:
        return f'a bare number is in {param.unit}; or type it, "3 {param.unit}"'
    if param.unit == 'dB':
        return IN_DB
    return ''


# ---- texts of several values -------------------------------------------------------------------


def _exactly(number: float) -> str:
    """A number as an operation reads it back to the last digit, a whole one with no ".0": the
    record lists what was read."""
    return repr(float(number)).removesuffix('.0')


def _plainly(number: str) -> str:
    """A number as a person reads it, from the text an operation reads; other text as it is."""
    try:
        return digits(float(number))
    except ValueError:
        return number


def per_hertz(unit: str) -> str:
    """The unit of a spectral density of a quantity in `unit`: g²/Hz, (m/s²)²/Hz."""
    return f'{unit}²/Hz' if unit.isalpha() else f'({unit})²/Hz'


def _pieces(text: str, wanted: Callable[[str], str | None], what: str) -> tuple[str, list[str]]:
    """'name: number unit' pairs with each number in its own unit (`wanted` of the name), and
    each said back."""
    out, said = [], []
    for piece in text.replace('\n', ',').replace(';', ',').split(','):
        left, colon, right = piece.rpartition(':')
        own = wanted(left.strip()) if colon else None
        held = _split(right)
        if own is None:
            out.append(piece)
            continue
        if held is not None:
            number = held[0] * _scale(held[1], own, f'{what}, {left.strip()}') \
                / _scale(own, own, what)
            right = f' {number!r}'
        out.append(f'{left}:{right}')
        said.append(f'{left.strip()}: {_plainly(right.strip())} {own}')
    return ', '.join(each.strip() for each in out), said


def _profile(text: str, unit: str, what: str) -> tuple[str, list[str]]:
    """One level, or "Hz: level" breakpoints, each number with its unit or in hertz and `unit`."""
    out, said = [], []
    for piece in re.split(r'[;\n]', text):
        if not piece.strip():
            continue
        at, colon, level = piece.rpartition(':')
        value = quantity(level, unit, f'The level of {what}')
        if colon:
            line = quantity(at, 'Hz', f'The level of {what}')
            out.append(f'{_exactly(line)}: {_exactly(value)}')
            said.append(f'{line:g} Hz: {value:g} {unit}')
        else:
            out.append(_exactly(value))
            said.append(f'{value:g} {unit}')
    return '; '.join(out), said


def decibels(text: str, what: str) -> str:
    """A text of numbers in decibels with the unit written after any of them taken off; one in
    another unit is refused."""
    bare = _DECIBELS.sub(r'\1', text)
    for each in re.split(r'[,;\n]', bare):
        if _split(each) is not None:
            raise bad_request(f'{what}: {each.strip()!r} is not a number in dB')
    return bare


def event_times(text: str) -> list[tuple[str, float | None]]:
    """(event, its time in seconds, or None where none is typed) of "Cruise: 10 min; Climb: 60".
    What stands after a colon is a time or is refused: it is never part of the name."""
    out: list[tuple[str, float | None]] = []
    for piece in text.split(';' if ';' in text else ','):
        event, colon, time = piece.partition(':')
        out.append((event.strip(), quantity(time, 's', f'Events, the time of {event.strip()}')
                    if colon else None))
    return out


def _each(text: str, apart: str, say: Callable[[str, str], str]) -> list[str]:
    """What each 'name: value' of a text is said back as; what is no pair is the operation's to
    refuse."""
    pairs = [each.rpartition(':') for each in re.split(apart, text) if ':' in each]
    return [say(left.strip(), right.strip()) for left, _colon, right in pairs]


def _point(text: str, display: str, defined: bool, what: str = 'Reference point'
           ) -> tuple[str, list[str]]:
    """'x, y, z' in meters: each with its unit, one unit after the last for all three, or none
    and in the display unit."""
    parts = [each for each in re.split(r'[,\s]+(?=[-+.\d])', text.strip()) if each]
    held = [_split(each) for each in parts]
    units = [None if each is None else each[1] for each in held]
    if not any(units):
        return text, []
    if units[-1] and not any(units[:-1]):
        units = [units[-1]] * len(units)
    if not all(units):
        raise bad_request(f'{what}: write a unit on every coordinate, one after the last '
                          'for all of them, or none')
    if not defined:
        raise refused(f'{what}: the units of the geometry are not defined, so a coordinate '
                      'cannot be taken to them; define them, or type its own numbers')
    try:
        numbers = [float(each) if one is None else one[0]
                   for each, one in zip(parts, held, strict=True)]
    except ValueError:
        return text, []
    values = [number * _scale(unit, display, what)
              for number, unit in zip(numbers, units, strict=True)]
    return ', '.join(map(repr, values)), []


def point_lines(text: str) -> list[tuple[str, str]]:
    """(name, the rest) of each point of a text, a line each; '' for one with no name."""
    lines = [each.strip() for each in re.split(r'[\n;]', text) if each.strip()]
    return [(name.strip(), rest.strip()) for name, _colon, rest in
            (each.rpartition(':') for each in lines)]


def _points(text: str, system: str, what: str) -> tuple[str, list[str]]:
    """Points a line each, 'name: node' or 'name: x, y, z': every place in meters, a bare one from
    the display unit."""
    from hertzforge.units import SYSTEMS

    display, out, said = SYSTEMS[system].label_text('length'), [], []
    for name, rest in point_lines(text):
        numbers, _none = _point(rest, display, True, what)
        try:
            held = [float(each) for each in re.split(r'[,\s]+', numbers) if each]
        except ValueError:
            held = []                            # the operation refuses it, in its own words
        if len(held) == 3:
            if numbers == rest:
                held = [each * _scale(display, display, what) for each in held]
            numbers = ', '.join(map(repr, held))
            words = ', '.join(f'{axis} {in_words(each, "length", system)}'
                              for axis, each in zip('XYZ', held, strict=True))
        else:
            words = f'node {rest}'
        out.append(f'{name}: {numbers}' if name else numbers)
        said.append(f'{name}: {words}' if name else words)
    return '\n'.join(out), said


def _changes(text: str, system: str) -> tuple[str, list[str]]:
    """'100 in/s', or '1Z+ 100 in/s, 2Z+ -1', each with its unit (`_as_typed`)."""
    from hertzforge.units import as_read

    out, said = [], []
    for piece in text.replace('\n', ',').split(','):
        if not piece.strip():
            continue
        name, number = '', piece.strip()
        if not re.match(rf'{_NUMBER}(\s|$)', number) or re.match(rf'\S+\s+{_NUMBER}', number):
            name, _space, number = number.partition(' ')
        value = _shown(number, 'velocity', system, 'Velocity change')
        unit = as_read(system).label_text('velocity')
        out.append(f'{name} {_as_typed(number, unit)}'.strip())
        said.append(f'{name} {in_words(value, "velocity", system)}'.strip())
    return ', '.join(out), said


def _rests(text: str, system: str) -> tuple[str, list[str]]:
    """'Drop: 0.2 g' entries, each with its unit, as `_changes`."""
    from hertzforge.units import as_read

    typed = entries(text, 'Level at rest', '"Event: level"')
    out = [(event, _shown(number, 'acceleration', system, f'Level at rest, {event}'))
           for event, number in typed]
    unit = as_read(system).label_text('acceleration')
    return ('; '.join(f'{event}: {_as_typed(number, unit)}' for event, number in typed),
            [f'{event}: {in_words(value, "acceleration", system)}' for event, value in out])


def _shown(text: str, dimension: str, system: str, what: str) -> float:
    """A number of a text in SI, typed with its unit or bare in the display unit."""
    from hertzforge.units import as_read

    unit = as_read(system).label_text(dimension)
    return quantity(text, unit, what) * _scale(unit, unit, what)


def rows_of(text: str, densities: Sequence[str], shown: Sequence[str] = (),
            slopes: bool = False, typed: bool = False) -> list[list[tuple[str, str]]]:
    """The 'Hz, level' lines of a text, each number as (itself, its unit), a level in the density
    of its channel. One typed bare is in hertz and in the unit its channel is `shown` in, the
    density where that is not given. By `slopes`, every line after the first holds decibels per
    octave. What is no number is left for the operation to refuse. `typed` gives each as it was
    typed with its unit in it, and no unit beside it."""
    out: list[list[tuple[str, str]]] = []
    for line in filter(None, (each.strip() for each in re.split(r'[\n;]+', text))):
        cells = [each.strip() for each in line.split(',') if each.strip()]
        if len(cells) == 1 and _split(cells[0]) is None:
            cells = cells[0].split()             # bare numbers may be apart by spaces alone
        each_own, row = len(cells) == len(densities) + 1, []
        if len(cells) > 1 and not each_own and len(set(densities)) > 1 and not (slopes and out):
            raise bad_request('Breakpoints: the channels hold different quantities, so type a '
                              'level for each of them')
        for k, cell in enumerate(cells):
            if k and slopes and out:
                row.append((decibels(cell, 'Breakpoints'), 'dB per octave'))
                continue
            at = k - 1 if each_own else 0
            unit, read = (densities[at], shown[at] if shown else densities[at]) if k \
                else ('Hz', 'Hz')
            held = _split(cell)
            try:
                number, written = (float(cell), read) if held is None else held
            except ValueError:
                row.append((cell, ''))
                continue
            if typed:
                row.append((_as_typed(cell, read), ''))
                continue
            row.append((_exactly(number if written == unit else
                                 number * _scale(written, unit, 'Breakpoints')), unit))
        out.append(row)
    return out


def _row_said(row: Sequence[tuple[str, str]]) -> str:
    return f'{_plainly(row[0][0])} Hz: ' + ', '.join(
        f'{_plainly(number)} {unit}'.strip() for number, unit in row[1:])


# ---- one request ------------------------------------------------------------------------------


def is_fraction(param: Param) -> bool:
    """Whether a param is a share of one, which people write as a percentage too."""
    return (param.type == 'number' and param.unit is None and param.min is not None
            and param.min >= 0.5 and param.max is not None and param.max < 1.0)


def _fraction(param: Param, value: Any) -> tuple[float, str] | None:
    """A share of one from 0.95, "95 %" or 95, and how it was read where it was not as it is;
    None for what is left to the other rules."""
    text = str(value).strip() if isinstance(value, (str, int, float)) \
        and not isinstance(value, bool) else ''
    percent = text.endswith('%')
    try:
        number = float(text.removesuffix('%'))
    except ValueError:
        return None
    if percent or 1.0 < number <= 100.0:
        return number / 100.0, f'{text if percent else f"{number:g}"} read as {number:g} %'
    return number, ''


class Typed:
    """The params of one request, their written units read: `given` is what the operation
    resolves, `into_si` puts the values it resolved into SI, and `read` is then what each was
    understood as."""

    def __init__(self, op: Operation, given: Any, project: Any, system: str) -> None:
        self.op, self.project, self.system = op, project, system
        self.given: Any = given
        self.read: dict[str, tuple[Any, str]] = {}
        #: values typed with a unit, in SI; and what a unit of no stated kind turned out to be
        self._exact: dict[str, float] = {}
        self._kinds: dict[str, str] = {}
        #: the fractions typed as a percentage, and how each was read
        self.fractions: dict[str, tuple[Any, str]] = {}
        #: the values as they were resolved, those the step holds, and the step each kept one is of
        self.resolved: Resolved | None = None
        self.held: dict[str, Any] | None = None
        self.kept: dict[str, int] = {}
        self._geometry: Any = None
        if not isinstance(given, Mapping):
            return
        self.given = dict(given)
        for param in op.params:
            value = given.get(param.name)
            if (param.kinds or param.verb) and isinstance(value, str) and value not in project:
                # the name a specification is issued by leads to the revision in force
                self.given[param.name] = issued_object(project, value)
            if is_fraction(param) and (read := _fraction(param, value)) is not None:
                self.given[param.name], said = read
                if said:
                    self.fractions[param.name] = read
            elif param.type == 'number' and isinstance(value, str):
                self.given[param.name] = self._number(param, value)
            if param.name in ('full_scale', 'drive_limit') and param.type == 'number' and (
                    not isinstance(value, str) or _split(value) is None):
                self._bare(param, self.given.get(param.name))

    def _number(self, param: Param, text: str) -> Any:
        from hertzforge.units import as_read

        held, what = _split(text), f'param "{param.name}" ({param.label})'
        _unmarked(text, what)
        if held is None:
            try:
                return float(text)
            except ValueError:
                raise bad_request(f'{what} must be a number, with its unit or without, not '
                                  f'{text!r}') from None
        number, unit = held
        dimension = 'length' if param.length else param.quantity
        if param.name == 'full_scale' and self._of_another(unit):
            self._exact[param.name] = number * _scale(unit, self._record_unit('source') or unit,
                                                      what)
            return self._exact[param.name]
        if dimension is not None:
            self._exact[param.name] = number * _scale(
                unit, as_read(self.system).label_text(dimension), what)
            return float(as_read(self.system).from_si(self._exact[param.name], dimension))
        if param.name == 'drive_limit':
            return self._drive(number, unit, what)
        if param.unit in _FIXED:
            return number * _scale(unit, param.unit, what) / _scale(param.unit, param.unit, what)
        if _own(unit, param.unit or ''):
            return number
        raise bad_request(f'{what} takes a number' + (
            f' in {param.unit}' if param.unit else ' without a unit') + f', not {text!r}')

    def _of_another(self, unit: str = '') -> bool:
        """Whether the record of the request is of another quantity than acceleration, by what it
        says of itself or, where it says nothing, by the `unit` typed."""
        from hertzforge.units import SI, dimension_of

        if not self.given.get('source') or self.given['source'] not in self.project:
            return False
        own = self._record_unit('source')
        return own != SI.label_text('acceleration') if own else bool(unit) and dimension_of(
            unit) not in (None, 'acceleration')

    def _bare(self, param: Param, value: Any) -> None:
        """Refuse a number typed bare where the unit beside the field is not the one it would be
        read in: the range of a record that holds no acceleration, and the limit of a drive that
        is a force where forces are shown in another unit than the newton."""
        from hertzforge.units import SI, as_read

        if isinstance(value, bool) or not isinstance(value, (int, float)) or not value:
            return
        shown, what = as_read(self.system), f'param "{param.name}" ({param.label})'
        if param.name == 'full_scale' and param.quantity and self._of_another():
            raise bad_request(f'{what}: the record is not an acceleration, so type the range with '
                              f'its unit, such as {value:g} {self._record_unit("source")}')
        if param.name == 'drive_limit' and self._drives() == {'force'} \
                and shown.label_text('force') != SI.label_text('force'):
            raise bad_request(f'{what}: the drive of the FRF is a force, so type the limit with '
                              f'its unit: {value:g} {shown.label_text("force")} or {value:g} '
                              f'{SI.label_text("force")}')

    def _drives(self) -> set[str]:
        """What the drives of the request's FRF are, by their kind."""
        frf = self.project.get(self.given.get('frf') or self.given.get('frfs') or '')
        return {str(each).split('/')[1] for each in getattr(frf, 'ordinate_dim', ())
                if '/' in str(each)}

    def _drive(self, number: float, unit: str, what: str) -> float:
        """A drive limit in the unit of the FRF's own drive."""
        from hertzforge.units import SI, dimension_of

        drives = self._drives()
        kind = next(iter(drives)) if len(drives) == 1 else dimension_of(unit)
        if kind not in ('voltage', 'force', 'acceleration', 'current'):
            raise bad_request(f'{what}: {unit!r} is not a unit of a drive; give V, or N')
        self._kinds['drive_limit'] = kind
        return number * _scale(unit, SI.label_text(kind), what)

    def _record_unit(self, name: str) -> str | None:
        """The SI unit of what an object of the request holds; None where it says none."""
        from hertzforge.units import SI, UNKNOWN

        held = self.project.get(self.given.get(name) or '') if isinstance(
            self.given.get(name, ''), str) else None
        dims = {str(each) for each in getattr(held, 'ordinate_dim', ())}
        if len(dims) != 1 or dims & {UNKNOWN}:
            return None
        return SI.label_text(dims.pop())

    def into_si(self, values: Resolved, geometry: Any) -> Resolved:
        """The resolved params in SI, as `display_units.typed_lengths` takes them there, with
        each unit written honored; the geometry's own numbers, where its units are not defined,
        are its lengths and nothing else."""
        from hertzforge.units import as_read

        out = values.with_values(values)
        for name in ('known_change', 'rest_levels', 'ceilings', 'limits', 'breakpoints', 'value', 'events',
                     'adders', 'levels', 'classes', 'warning', 'abort', 'slopes',
                     *(p.name for p in self.op.params if p.name.startswith('level_'))):
            self._text(name, out)
        point = None
        defined = geometry is None or geometry.units_defined
        for name in ('interface_points', 'response_points'):
            if isinstance(out.get(name), str) and out[name].strip():
                called = next(each.called for each in self.op.params if each.name == name)
                out[name], said = _points(out[name], self.system, called)
                self._heard(name, out[name], said)
        if isinstance(out.get('reference_point'), str):
            point, _said = _point(out['reference_point'],
                                  as_read(self.system).label_text('length'), defined)
            point = None if point == out['reference_point'] else point
        if any(param.length or param.quantity for param in self.op.params):
            out = display_units.typed_lengths(self.op.params, out, self.system, geometry)
        out.update({name: value for name, value in self._exact.items() if name in out})
        if point is not None:
            out['reference_point'] = point
        self._say(out, geometry)
        self.read.update(self.fractions)
        self.resolved, self._geometry = out, geometry
        return out

    def ran_with(self) -> dict[str, tuple[Any, str]]:
        """What each value was understood as, read back from what the step holds: one the operation
        changed is said as it ran, and one kept from an earlier step with that step."""
        if self.held is None or self.resolved is None:
            return self.read
        held = self.held
        changed = {name for name, value in self.resolved.items()
                   if name in held and held[name] != value}
        if not changed and not self.kept:
            return self.read
        from .ops_environment import value_words

        before, self.read = self.read, {}
        self._say(Resolved({**self.resolved, **held}, self.resolved.given | set(self.kept)),
                  self._geometry)
        now, self.read = self.read, before
        out: dict[str, tuple[Any, str]] = {}
        for param in self.op.params:
            name = param.name
            if name not in changed and name not in self.kept:
                if name in before:
                    out[name] = before[name]
                continue
            if name not in self.kept and name not in before:
                continue                         # filled in by the operation, and not typed
            words = now[name][1] if name in now else value_words(param, held[name])
            if name in self.kept:
                words = f'{words}, kept from step {self.kept[name]}'
            out[name] = (held[name], words)
        return out

    def _text(self, name: str, out: dict[str, Any]) -> None:
        """A text of values in the units its param names, and what it was read as."""
        text = out.get(name)
        if not isinstance(text, str) or not text.strip():
            return
        said: list[str] = []
        param = next((each for each in self.op.params if each.name == name and reads(each)), None)
        if param is not None and name != 'levels':
            for marked in (_MARKED_PAIR, _MARKED_LIST):
                _unmarked(text, short_label(param.label), marked)
        # a list of names, or of values by position, may be called the same and has no `reads`
        named = any(param.name == name and param.reads for param in self.op.params)
        if name == 'known_change':
            out[name], said = _changes(text, self.system)
        elif name == 'rest_levels':
            out[name], said = _rests(text, self.system)
        elif name == 'ceilings':
            turned = 'g/m' if out.get('rotations') == 'sensor' else 'rad/s²'
            out[name], said = _pieces(text, lambda motion: (
                f'({turned})²/Hz' if motion.upper().startswith('R') else 'g²/Hz'), 'Ceilings')
        elif name.startswith('level_') and named:
            unit = 'g²/Hz' if not name.startswith('level_r') else (
                '(g/m)²/Hz' if out.get('rotations') == 'sensor' else '(rad/s²)²/Hz')
            if text.strip().lower() not in ('zero', 'data', 'from the data'):
                out[name], said = _profile(text, unit, name.removeprefix('level_').upper())
        elif name == 'events' and named:
            times = event_times(text)
            out[name] = '; '.join(event if time is None else f'{event}: {time!r}'
                                  for event, time in times)
            # each one is said: a time that was not read as one shows here
            self.read[name] = (out[name], '; '.join(
                f'{event}: ' + ('no time typed' if time is None else lasting(time))
                for event, time in times))
        elif any(param.name == name and reads(param) == IN_DB for param in self.op.params):
            label = next(short_label(param.label) for param in self.op.params if param.name == name)
            out[name] = decibels(text, label)
            per = ' per octave' if name == 'slopes' else ''
            said = [f'{each.strip()} dB{per}' for each in re.split(r'[,;\n]', out[name])
                    if each.strip() and name in out.given]
        elif name == 'adders' and named:
            said = _each(text, r'[;\n]', lambda source, adder: (
                f'{source}: {quantity(adder, "dB", f"Uncertainty, {source}"):g} dB'))
        elif name == 'levels' and named and self.op.id == 'project.workmanship_floor':
            # by the frequency of each breakpoint, in the unit picked beside it
            unit = {'g2': 'g²/Hz', 'si': '(m/s²)²/Hz'}.get(str(out.get('unit')), '')
            said = [f'{quantity(at, "Hz", "The floor"):g} Hz: '
                    f'{quantity(level, unit, f"The floor, {at}"):g} {unit}' for at, level in
                    entries(text, 'The floor', FLOOR_FORM, by_number=True)] if unit else []
        elif name == 'levels' and named:
            _unmarked(text, 'Levels', _MARKED_PAIR)
            said = _each(text, r'[,;\n]', lambda level, time: (
                f'{quantity(level, "dB", "Levels"):g} dB: '
                f'{lasting(quantity(time, "s", f"Levels, the time at {level}"))}'))
        elif name == 'classes' and named:
            said = _each(text, r'[;\n]', lambda tone, word: (
                f'{quantity(tone, "Hz", "Classes"):g} Hz: {word}'))
        elif name == 'limits' and 'article_model' in out:
            gauges = self._gauges(out)
            out[name], said = _pieces(text, lambda gauge: gauges.get(gauge), 'Response limits')
        elif name == 'breakpoints' and self.op.id.endswith('_specification'):
            densities = self._densities(out)
            asked = (text, densities, [self._shown_as(each) for each in densities],
                     out.get('entry') == 'slopes')
            rows = [row for row in rows_of(*asked) if row]
            # each number with its unit, so that a form opened with it reads it as it was
            out[name] = '\n'.join(', '.join(number for number, _none in row)
                                  for row in rows_of(*asked, typed=True) if row)
            said = [_row_said(row) for row in rows]
        elif name == 'value' and self.op.id == 'project.set_breakpoint':
            column = str(out.get('column', '')).strip()
            if column.endswith('slope'):
                out[name] = decibels(text, 'Value')
                said = [f'{_plainly(out[name].strip())} dB per octave']
            elif column == 'frequency':
                out[name] = _exactly(quantity(text, 'Hz', 'Value'))
                said = [f'{_plainly(out[name])} Hz']
            else:
                density = self._density(out, column)
                shown = self._shown_as(density)
                value = quantity(text, shown, 'Value')
                out[name] = _as_typed(text, shown)
                in_si = _figures(value * _scale(shown, density, 'Value'))
                said = [f'{_plainly(repr(value))} {shown}' + (
                    '' if shown == density else f' ({in_si} {density})')]
        self._heard(name, out[name], said)

    def _heard(self, name: str, value: Any, said: Sequence[str]) -> None:
        """Keep what each value of a text was read as."""
        if said:
            more = f'; and {len(said) - _SHOWN} more' if len(said) > _SHOWN else ''
            self.read[name] = (value, '; '.join(said[:_SHOWN]) + more)

    def _densities(self, out: Mapping[str, Any]) -> list[str]:
        """The SI density of each channel of the specification an operation edits or makes; an
        acceleration's where nothing says."""
        from .ops_sheets import densities

        return densities(self.project, out) or ['(m/s²)²/Hz']

    def _density(self, out: Mapping[str, Any], channel: str) -> str:
        """The SI density of one channel of a specification."""
        from hertzforge.units import SI, UNKNOWN

        spec = self.project.get(out.get('specification') or '')
        for dof, dim in zip(getattr(spec, 'response_dof', ()), getattr(spec, 'ordinate_dim', ()),
                            strict=False):
            if str(dof) == channel and str(dim) != UNKNOWN:
                return str(SI.label_text(str(dim)))
        return self._record_unit('specification') or '(m/s²)²/Hz'

    def _shown_as(self, density: str) -> str:
        """The unit a level held in `density` is shown in."""
        from hertzforge.units import as_read

        dimension = display_units.dimension_of(density)
        return density if dimension is None else str(as_read(self.system).label_text(dimension))

    def _gauges(self, out: Mapping[str, Any]) -> dict[str, str]:
        """The unit of a limit at each gauge of the article model: its own squared per hertz."""
        from hertzforge.core.article_model import dof_of

        model = self.project.get(out.get('article_model') or '')
        return {dof_of(row): per_hertz(row['units']) for row in getattr(model, 'gauges', ())}

    def _say(self, out: Resolved, geometry: Any) -> None:
        """What each value in force was understood as."""
        from hertzforge.units import SI

        own = geometry is not None and not geometry.units_defined
        for param in self.op.params:
            value = out.get(param.name)
            if param.name == self.op.commits:
                continue                        # the button that applies the form, and no field of it
            if param.name == 'reference_point' and isinstance(value, str) and value.strip():
                try:
                    point = [float(each) for each in value.replace(',', ' ').split()]
                except ValueError:
                    continue
                self.read[param.name] = (value, (
                    ', '.join(f'{axis} {_figures(each)}' for axis, each in
                              zip('XYZ', point, strict=False)) + ' in the numbers of the '
                                                                 'geometry, whose '
                    'units are not defined') if own else ', '.join(
                        f'{axis} {in_words(each, "length", self.system)}'
                        for axis, each in zip('XYZ', point, strict=False)))
            if param.name == 'keep' and param.type == 'boolean':
                continue                         # Preview and Apply, and no field of the form
            if param.type == 'boolean' and param.name in out.given and value is not None:
                self.read[param.name] = (value, 'Yes' if value else 'No')
                continue
            if param.type not in ('number', 'integer') or value is None or (
                    not value and param.name not in out.given):
                continue
            if not value and param.default == 0.0:
                # what 0 stands for is in the label: "From (0: the lowest the events hold)"
                stands = re.search(r'\b0(?: for|:)? (?!to \d)(.+?)\)?$', param.label)
                self.read[param.name] = (value, f'0, {stands[1]}' if stands else '0')
                continue
            dimension = 'length' if param.length else param.quantity
            if dimension is not None:
                if param.name == 'full_scale' and self._of_another():
                    self.read[param.name] = (
                        value, f'{_figures(value)} {self._record_unit("source")}')
                    continue
                self.read[param.name] = (value, f'{_figures(value)} in the geometry\'s own '
                                         'numbers' if own and param.length
                                         else in_words(value, dimension, self.system))
            elif param.name == 'drive_limit':
                kind = self._kinds.get(param.name)
                self.read[param.name] = (value, f'{_figures(value)} ' + (
                    'in the SI unit of the drive' if kind is None else SI.label_text(kind)))
            elif param.unit in _FIXED:
                self.read[param.name] = (value, lasting(value) if param.unit == 's' else
                                         f'{_figures(value)} {param.unit}')
            elif param.name in out.given:
                # an exponent, a factor, a margin: said back too, as whoever typed it checks it here
                self.read[param.name] = (value, f'{_figures(value)} {param.unit or ""}'.rstrip())


def form(method: str, given: Any, project: Any, system: str) -> Any:
    """The form a Suggest button sends, its numbers read as `Typed` reads those of the operation
    the form is of: a unit written is honored, one of another kind is refused by the field's
    name, and a bare number is in the display unit. A field left blank is left out. The form as it
    came for a method no field suggests by."""
    from .server import OPERATIONS

    if not isinstance(given, Mapping):
        return given
    asking = [op for op in OPERATIONS if any(param.suggest == method for param in op.params)]
    if not asking:
        return given
    op = max(asking, key=lambda each: len({param.name for param in each.params} & set(given)))
    numbers = [param for param in op.params if param.type in ('number', 'integer')
               and not param.length]
    held = {name: value for name, value in given.items()
            if not (isinstance(value, str) and not value.strip()
                    and any(param.name == name for param in numbers))}
    typed = Typed(op, held, project, system)
    values = display_units.typed_lengths(
        [param for param in numbers if param.name in typed.given], dict(typed.given), system, None)
    values.update(typed._exact)
    return values


def recorded(op_id: str, held: Mapping[str, Any]) -> None:
    """Take what the step of the running request holds, which is what it is said to have run with;
    a step another operation makes inside it is not its own."""
    typed = _RUNNING.get()
    if typed is not None and typed.op.id == op_id:
        typed.held = dict(held)


def kept(steps: Mapping[str, int]) -> None:
    """Say of the running request that these params are what an earlier step holds, by its number."""
    typed = _RUNNING.get()
    if typed is not None:
        typed.kept.update(steps)


def is_specify(op: Operation) -> bool:
    """Whether what an operation read is said back: it is one of the Specify workspace."""
    return op.workspace == 'specify'


def echo(op: Operation, typed: Typed) -> list[dict[str, Any]]:
    """The reading that says what each value was understood as; none where there is none."""
    from . import views as v

    read = typed.ran_with() if is_specify(op) else {}
    if not read:
        return []
    labels = {param.name: short_label(param.label) for param in op.params}
    return [v.reading('Values as understood', [
        v.row(labels[name], words, None, 'info') for name, (_value, words) in read.items()])]


def saying(op: Operation, typed: Typed | None, call: Callable[..., Any],
           *args: Any) -> Any:
    """`call(*args)` with what was read at hand for the step it records."""
    read = {} if typed is None else typed.read
    labels = {param.name: short_label(param.label) for param in op.params}
    running = _RUNNING.set(typed if is_specify(op) else None)
    token = _READ.set({name: (value, f'{labels[name]}: {words}')
                       for name, (value, words) in read.items()} if is_specify(op) else {})
    try:
        return call(*args)
    finally:
        _READ.reset(token)
        _RUNNING.reset(running)


def noted(params: Mapping[str, Any]) -> str:
    """What the values of a step were understood as, for its note; '' where nothing was read
    from a request. A value the operation changed since is not said."""
    said = [words for name, (value, words) in _READ.get({}).items() if params.get(name) == value]
    return f'Values as understood: {", ".join(said)}.' if said else ''
