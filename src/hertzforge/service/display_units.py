"""The display unit system: the views the service sends, drawn in SI by
every operation, put into the units the connection has chosen.

A view says its units as text (`waterfalls.unit_text`, SI's label for a
dimension), so the dimension is found again from that text (`dimension_of`)
over the dimensions the core names, their squares and densities per hertz,
and the ratios and products of two (an FRF, a CPSD). A value is then taken
out of SI by the system's own transform (`UnitSystem.transform`: SI =
value * scale + offset) and labeled by it. Text the map does not hold, and
anything without a unit, is left as it is.

A sentence holds its numbers where nothing can find them again, so the
operation writes it in the system to begin with: the server runs it under
`running_in`, and it asks `words_system` or `words_in`.

Converted: a `spectrum`'s axes, its series (and a stepped series' edges)
and regions; a `reading`'s rows; a `waterfall`'s axes, values and stage marks; a
`table`'s columns headed "<name> [<SI unit>]", each number in them; a column
typed into (`edit`) too when each of its cells is one number, its `to_si`
taking a value typed back to SI, and otherwise it stays in SI. A `shape3d`'s coordinates are put in the system's
length unit, and a
measured motion's values in their own; its shapes are a picture and stay as
they are, unless they are sent at their true values (`true_shape`), which are put in
the system's unit, and a click that places a point (`pick`) says how to take its
coordinates back to SI. A geometry whose units are undefined is drawn in
its file's own numbers. A `matrix` whose `value_label` ends in "[<SI unit>]" (a scalogram's
level) has its values, its color range and that unit converted; any other carries its own words.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from contextvars import ContextVar
from functools import cache
from typing import Any

import numpy as np

from hertzforge.core import names_said
from hertzforge.core.ranges import digits, quantities_said

from .descriptors import Resolved

#: the system every view is computed in: nothing to convert
DEFAULT = 'm-kg-N-s'

#: the system the operation running now writes its sentences in
_WORDS: ContextVar[str] = ContextVar('display_units_words', default=DEFAULT)


def _start() -> str:
    from hertzforge.units import DEFAULT_SYSTEM

    return DEFAULT_SYSTEM.name


#: the system a connection starts in: the default
START = _start()


def systems() -> list[str]:
    """The unit systems a connection may choose, the core's, by name."""
    from hertzforge.units import SYSTEMS

    return list(SYSTEMS)


@cache
def _dimensions() -> dict[str, str]:
    """{SI label: dimension} over every dimension a view's unit can be:
    the core's simple dimensions first, so a label two share keeps the
    simple one, then their squares and densities, then the ratios and
    products of two."""
    import hertzforge as hz
    from hertzforge.units import _DIMENSIONALITY

    simple = [d for d in _DIMENSIONALITY if d != 'dimensionless']
    candidates = list(simple)
    candidates += [f'{d}**2' for d in simple] + [f'{d}**2/frequency' for d in simple]
    candidates += ['length**3']
    candidates += [f'{d}/frequency' for d in simple]
    candidates += [f'{a}/{b}' for a in simple for b in simple if a != b]
    candidates += [f'{a}*{b}/frequency' for a in simple for b in simple if a != b]
    out: dict[str, str] = {}
    for dimension in candidates:
        label = _label(hz.SI, dimension)
        if label and label not in out:
            out[label] = dimension
    return out


def _label(system: Any, dimension: str) -> str | None:
    """`system`'s label for `dimension`, or None for a combination the core
    does not label."""
    try:
        return system.label_text(dimension)
    except Exception:  # noqa: BLE001 - any refusal means the same: no label
        return None


def dimension_of(unit: str | None) -> str | None:
    """The dimension whose SI label is `unit`, or None."""
    return None if not unit else _dimensions().get(unit)


def _system(name: str) -> Any:
    from hertzforge.units import as_read

    return as_read(name)


def running_in(name: str, call: Callable[..., Any], *args: Any) -> Any:
    """`call(*args)` with its sentences in the system `name`. Called on the
    thread `call` runs on, so nothing depends on a context being carried
    across to a worker."""
    token = _WORDS.set(name)
    try:
        return call(*args)
    finally:
        _WORDS.reset(token)


def words_system() -> Any:
    """The `UnitSystem` an operation's sentences are written in; SI, as its
    numbers are, outside `running_in`."""
    return _system(_WORDS.get())


def shown() -> dict[str, Any]:
    """The system the project is displayed in, as data: its name, and the unit a bare number of
    each quantity a form asks for is read in."""
    system = words_system()
    return {'system': _WORDS.get(), 'bare_numbers_in': {
        each: system.label_text(each)
        for each in ('acceleration', 'velocity', 'length', 'force', 'mass')}}


def words_in(dimension: str) -> tuple[str, float]:
    """(label, scale) for writing a value in SI of `dimension` in a
    sentence: the system's label, and what takes the value into it."""
    system = words_system()
    return _label(system, dimension) or '', 1.0 / float(system.transform(dimension)[0])


_POWER = re.compile(r'\((.+)\)\^([\d.]+)')


def _change(unit: str | None, system: Any) -> tuple[float, float, str] | None:
    """(scale, offset, new label) taking a value in SI `unit` into
    `system`, or None when the unit is not one the map knows or does not
    change. The damage of a fatigue spectrum, '(m/s²)^6', is a level to the power it names."""
    power = _POWER.fullmatch(unit or '')
    if power is not None and (of := _change(power[1], system)) is not None and not of[1]:
        return of[0] ** float(power[2]), 0.0, f'({of[2]})^{power[2]}'
    dimension = dimension_of(unit)
    if dimension is None:
        return None
    scale, offset = system.transform(dimension)
    label = system.label_text(dimension)
    if scale == 1.0 and offset == 0.0 and label == unit:
        return None
    return float(scale), float(offset), label


def _values(values: Any, change: tuple[float, float, str]) -> Any:
    scale, offset, _label = change
    array = np.asarray(values)
    return ((array - offset) / scale).astype(array.dtype, copy=False)


def _axis(view: dict, key: str, system: Any) -> tuple[float, float, str] | None:
    """The change of a view's axis, its unit renamed. The view is given an axis of its own: the
    one it came with may be a module's, drawn with by every plot after this one, or another
    view's of the same answer, and renamed there its values would be left as they are."""
    change = _change(view[key].get('unit'), system)
    if change is not None:
        view[key] = {**view[key], 'unit': change[2]}
    return change


#: a table column's heading that states its unit: "X [m]"
HEADING = re.compile(r'^(.*) \[(.+)\]$')


def _cell(text: str, change: tuple[float, float, str]) -> str:
    try:
        number = float(text)
    except ValueError:
        return text
    return f'{float(_values(number, change)):.6g}'


def _number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


def _table(view: dict, system: Any) -> None:
    for under in view.get('nested') or ():
        # the table under an opened row is a table like any other
        if under is not None:
            _table(under, system)
    edit = view.get('edit') or {}
    edited = edit.get('columns') or []
    for k, heading in enumerate(view['columns']):
        found = HEADING.match(heading)
        if not found:
            continue
        change = _change(found.group(2), system)
        if change is None:
            continue
        key = edited[k] if k < len(edited) else None
        if key:
            # typed into: shown in the system when every cell is one number, and what is
            # typed taken back to SI by `to_si` (SI = value * scale + offset)
            if any(row[k].strip() and not _number(row[k]) for row in view['rows']):
                continue
            edit.setdefault('to_si', {})[key] = [change[0], change[1]]
        view['columns'][k] = f'{found.group(1)} [{change[2]}]'
        for row in view['rows']:
            row[k] = _cell(row[k], change)


def length_of(name: str) -> dict[str, Any]:
    """What the shell labels and converts a typed length by in the system `name`."""
    system = _system(name)
    return {'unit': system.label_text('length'), 'to_si': float(system.transform('length')[0])}


#: a number in a text of lengths; a piece's id before its colon ('3: 0.01') is not one
_TYPED = re.compile(r'(\d+\s*:)|([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)')


def quantities_of(name: str, quantities: set[str]) -> dict[str, dict[str, Any]]:
    """What the shell labels and converts a typed number of each of `quantities` (a param's
    `quantity`, 'force/length') by in the system `name`."""
    system = _system(name)
    return {q: {'unit': system.label_text(q), 'to_si': float(system.transform(q)[0])}
            for q in sorted(quantities)}


def typed_lengths(params: Any, values: dict[str, Any], name: str, geometry: Any) -> dict[str, Any]:
    """`values` with each `length` param taken from the system `name` to meters, and each
    `quantity` param to SI. An undefined geometry's lengths are its own numbers, and pass as
    they are, and nothing else is read otherwise for it; with no geometry (None) they are taken
    as the system's. A `quantity` the request left out is its default, which is in SI."""
    if name == DEFAULT:
        return values
    system = _system(name)
    scale = float(system.transform('length')[0])
    own = geometry is not None and not geometry.units_defined

    def scaled(found: re.Match) -> str:
        return found.group(1) or repr(float(found.group(2)) * scale)

    typed = values.given if isinstance(values, Resolved) else set(values)
    out = values.with_values(values) if isinstance(values, Resolved) else dict(values)
    for param in params:
        if param.length and not own:
            held = out[param.name]
            out[param.name] = _TYPED.sub(scaled, held) if isinstance(held, str) else held * scale
        elif param.quantity and param.name in typed and not isinstance(out[param.name], str):
            out[param.name] = out[param.name] * float(system.transform(param.quantity)[0])
    return out


#: a length said in words: '0.2 m', not '0.2 m²' or '1e+06 N/m'
_SAID = re.compile(r'(?<![\w.])(-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?) m\b')
#: a stiffness said in words: '1e+06 N/m'
_SAID_STIFFNESS = re.compile(r'(?<![\w.])(-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?) N/m\b')


def lengths_in_words(text: str, name: str) -> str:
    """`text` with each length said in meters, and each stiffness in N/m, said in the system
    `name`, to four figures; a stiffness is said at its full precision, and rounded once here. A
    name in it stays as it was given (`names_said.kept`)."""
    return names_said.outside(text, lambda said: _lengths_in_words(said, name))


def _lengths_in_words(text: str, name: str) -> str:
    stiffness = quantities_of(name, {'force/length'})['force/length']
    if name != DEFAULT:
        length = length_of(name)
        text = _SAID.sub(
            lambda found: f'{float(found.group(1)) / length["to_si"]:.4g} {length["unit"]}', text)
    return _SAID_STIFFNESS.sub(
        lambda found: f'{float(found.group(1)) / stiffness["to_si"]:.4g} {stiffness["unit"]}', text)


def quantities_in_words(text: str, name: str) -> str:
    """`text` with each acceleration, velocity, length, force and mass said in SI said in the
    system `name`, to four figures, so that a sentence has the unit of the table beside it."""
    system = _system(name)

    def shown(value: str, unit: str, dimension: str) -> str:
        label, scale = _label(system, dimension), float(system.transform(dimension)[0])
        # a number in the unit it is shown in already is left as it was written
        return f'{value} {unit}' if scale == 1.0 or label is None \
            else f'{digits(float(value) / scale)} {label}'
    return quantities_said(text, shown)


def as_shown(text: str) -> str:
    """`quantities_in_words` in the system the running operation's sentences are in."""
    return quantities_in_words(text, _WORDS.get())


def reasons_in(answer: Any, name: str) -> Any:
    """What a Suggest answers, or several of them, with each `reason` in the system `name`."""
    if isinstance(answer, dict):
        return {key: quantities_in_words(each, name) if key == 'reason' and isinstance(each, str)
                else reasons_in(each, name) for key, each in answer.items()}
    return [reasons_in(each, name) for each in answer] if isinstance(answer, list) else answer


def _words_of(views: list[dict], said: Callable[[str], str]) -> None:
    """Put the words of readings and tables through `said`, in place."""
    for view in views:
        if view.get('view') == 'reading':
            for row in view['rows']:
                if isinstance(row['value'], str) and row.get('unit') is None:
                    row['value'] = said(row['value'])
        elif view.get('view') == 'table':
            _words_of([under for under in view.get('nested') or () if under], said)
            # a value a form opens with again is its own, beside the words that show it
            kept = {k for k, heading in enumerate(view['columns'])
                    if 'Param' in view['columns'] and heading != 'Shown'}
            view['rows'] = [[said(cell) if isinstance(cell, str) and k not in kept else cell
                             for k, cell in enumerate(row)] for row in view['rows']]


#: the columns whose digits past the fourth are read: a time on a record's clock is a place in it,
#: and a tone, in a table that classes them, is told from the next record's by hundredths of a hertz
EXACT, EXACT_OF_TONES = re.compile(r'\[s\]$'), re.compile(r'\[(?:s|Hz)\]$')
_DECIMAL = re.compile(r'-?\d+\.\d+(?:e[+-]?\d+)?')


#: the workspaces whose operations say levels in sentences, which their modules write in SI
SAYS_LEVELS = ('specify', 'shock', 'sine')


def levels_in_words(views: list[dict], name: str) -> list[dict]:
    """The words of an answer in the system `name`, but for a table typed into; the views."""
    _words_of([view for view in views if not view.get('edit')],
              lambda text: quantities_in_words(text, name))
    for view in views:
        if view.get('view') == 'spectrum' and view.get('title'):
            view['title'] = quantities_in_words(view['title'], name)
    return views


def said_as_specify_says(views: list[dict], name: str) -> list[dict]:
    """The words of a Specify answer in the system `name`, whichever module wrote them, and each
    cell that is a number to four figures (`core.ranges.digits`); the views, for chaining. A
    column typed into, a value a form opens with again and a column of `EXACT` keep
    theirs. A column blank in every row is left out."""
    _words_of([view for view in views if view.get('edit')],
              lambda text: quantities_in_words(text, name))
    levels_in_words(views, name)
    for view in views:
        if view.get('view') != 'table' or 'Param' in view['columns'] or view.get('edit'):
            continue
        exact = EXACT_OF_TONES if 'Class' in view['columns'] else EXACT
        rounded = [k for k, heading in enumerate(view['columns']) if not exact.search(heading)]
        for row in view['rows']:
            for k in rounded:
                if k < len(row) and isinstance(row[k], str) and _DECIMAL.fullmatch(row[k]) \
                        and not names_said.is_name(row[k]):
                    row[k] = digits(float(row[k]))
    _leave_out_blank_columns(views)
    return views


#: the headings by which a screen finds a table it reads by its columns, and not a person: one
#: with all of any of these keeps every column it has, blank or not
READ_BY_HEADING = tuple(map(frozenset, (
    ('Stage', 'State', 'Operations'), ('Object', 'Of', 'Class', 'Step'),
    ('Acceptance', 'As it is read'), ('Stage', 'Finding', 'Default action'), ('Step', 'Stage', 'Done'),
    ('Step', 'Parameter', 'Chosen by'), ('Step', 'Fact', 'Shown'), ('Operation', 'Sources'),
    ('Step', 'Operation', 'Not by itself'), ('Was step', 'What became of it'),
    ('Param', 'Opens with', 'Said'), ('Source', 'Its name', 'The project\'s name'),
    ('Stage', 'Finding', 'Superseded by step'), ('Stage', 'Matters', 'Finding', 'What clears it'),
    ('Specification', 'Event', 'Revision', 'Now'), ('Event', 'Specified as', 'Status', 'Needs'),
    ('Stage', 'Done', 'Made', 'Because'), ('Stage', 'Finding', 'What clears it', 'Can be accepted'),
    ('Object', 'Revision', 'Now'), ('Step', 'Result', 'Why'))))


def _leave_out_blank_columns(views: list[dict]) -> None:
    """Take out of each table a person reads the columns with nothing in any row, in place. A table
    typed into, picked from or marked by its columns' places keeps them."""
    for view in views:
        if view.get('view') != 'table' or not view['rows'] \
                or any(view.get(each) for each in ('edit', 'select', 'marks')) \
                or any(each <= set(view['columns']) for each in READ_BY_HEADING):
            continue
        _leave_out_blank_columns([under for under in view.get('nested') or () if under])
        kept = [k for k in range(len(view['columns'])) if any(row[k] != '' for row in view['rows'])]
        view['columns'] = [view['columns'][k] for k in kept]
        view['rows'] = [[row[k] for k in kept] for row in view['rows']]


def say_lengths(views: list[dict], name: str) -> None:
    """The lengths in a reading's words and in a table's length cells, in the system `name`."""
    for view in views:
        if view.get('view') == 'reading':
            for row in view['rows']:
                if isinstance(row['value'], str):
                    row['value'] = lengths_in_words(row['value'], name)
        elif view.get('view') == 'table':
            spoken = [k for k, heading in enumerate(view['columns'])
                      if heading == 'Held']
            for row in view['rows']:
                for k in spoken:
                    row[k] = lengths_in_words(row[k], name)


def _shape(view: dict, system: Any) -> None:
    change = _change(view.get('unit'), system)
    if change is not None:
        view['nodes'] = _values(view['nodes'], change)
        view['unit'] = change[2]
        arrows = view.get('arrows')
        if arrows is not None:
            # the arrows over the model, in its coordinates
            arrows['tails'] = np.asarray(_values(arrows['tails'], change), dtype=np.float32)
            arrows['length'] = float(arrows['length'] / change[0])
            if arrows.get('lengths') is not None:
                arrows['lengths'] = np.asarray(arrows['lengths'] / change[0], dtype=np.float32)
        bodies = view.get('bodies')
        if bodies is not None:
            bodies['nodes'] = np.asarray(_values(bodies['nodes'], change), dtype=np.float32)
        for layer in view.get('points', ()):
            # free points over the model, in its coordinates
            layer['xyz'] = np.asarray(_values(layer['xyz'], change), dtype=np.float32)
        for layer in view.get('segments', ()):
            # free line segments over the model, in its coordinates
            layer['xyz'] = np.asarray(_values(layer['xyz'], change), dtype=np.float32)
        for frame in view.get('frames', ()):
            frame['origin'] = [float((v - change[1]) / change[0]) for v in frame['origin']]
            frame['length'] = float(frame['length'] / change[0])
        gizmo = view.get('gizmo')
        if gizmo is not None:
            gizmo['origin'] = [float((v - change[1]) / change[0]) for v in gizmo['origin']]
            if not gizmo['slide'].get('in_display'):
                gizmo['to_si'] = change[0]
        pick = view.get('pick')
        if pick is not None and pick.get('target') == 'point' and not pick.get('in_display'):
            pick['to_si'] = [change[0], change[1]]
    true = view.get('true_shape')
    if true is not None:
        # shapes at their true values, in the system's unit: a length per force in its length
        # per its force, so a magnification of 1 still draws them as they are over the nodes
        change = _change(true.get('unit'), system)
        if change is not None:
            for mode in view.get('modes', ()):
                mode['shape'] = np.asarray(_values(mode['shape'], change), dtype=np.float32)
                if 'shape_imag' in mode:
                    mode['shape_imag'] = np.asarray(_values(mode['shape_imag'], change),
                                                    dtype=np.float32)
            true['unit'] = change[2]
    motion = view.get('motion')
    if motion is not None:
        values = _change(motion.get('value_unit'), system)
        if values is not None:
            motion['values'] = _values(motion['values'], values)
            motion['peak'] = abs(float(_values(motion['peak'], values)))
            motion['value_unit'] = values[2]
    if 'element_values' in view:
        _element_values(view['element_values'], system, MOTION if motion is not None else None)
    if 'element_map' in view:
        _element_map(view['element_map'], system)


#: what a clip's modal coordinates are in, in SI, when elements are colored by them
MOTION = 'm'


def _element_values(held: dict, system: Any, motion_unit: str | None = None) -> None:
    # each element's stress tensors and the top of their color scale, in the system's
    # pressure; strain has no unit
    values = _change(held.get('unit'), system)
    if values is not None:
        held['shapes'] = np.asarray(_values(held['shapes'], values), dtype=np.float32)
        if 'shapes_imag' in held:
            held['shapes_imag'] = np.asarray(_values(held['shapes_imag'], values),
                                             dtype=np.float32)
        held['max'] = [abs(float(_values(m, values))) for m in held['max']]
        held['unit'] = values[2]
    lengths = _change(motion_unit, system)
    if lengths is not None:
        # the shell sums each element's tensors times the modal coordinates, which are in
        # the system's length: the tensors take the length's scale back, so the sum is the
        # same stress
        held['shapes'] = (np.asarray(held['shapes']) * lengths[0]).astype(np.float32)


def _element_map(held: dict, system: Any) -> None:
    # a stress in the system's pressure; a ratio is in dB in every one
    change = _change(held.get('unit'), system)
    if change is not None:
        held['values'] = np.asarray(_values(held['values'], change), dtype=np.float32)
        held['max'] = abs(float(_values(held['max'], change)))
        held['unit'] = change[2]


def element_map_in(view: dict, name: str) -> dict:
    """`element_values_in` for a view's `element_map`."""
    if name != DEFAULT:
        _element_map(view['element_map'], _system(name))
    return view


def element_values_in(view: dict, name: str) -> dict:
    """A `shape3d` view's `element_values` put into the system `name`, in place, and
    nothing else of it: a recording draws the model in meters and says its stress in the
    system chosen. Returned for chaining."""
    if name != DEFAULT:
        _element_values(view['element_values'], _system(name))
    return view


def element_colors_in(held: dict, motion_unit: str | None, name: str) -> dict:
    """`element_values` sent on their own (`show.element_values`) put into the system
    `name`, in place, for a drawing already in it. Returned for chaining."""
    if name != DEFAULT:
        _element_values(held, _system(name), motion_unit)
    return held


def pressure_to_si(value: float, name: str) -> float:
    """A stress typed in the system `name`, in pascals."""
    return float(value) * float(_system(name).transform('pressure')[0])


def stress_to_si(value: float, unit: str) -> float:
    """A stress in one of the display systems' pressure units, in pascals; ValueError naming
    those units for any other."""
    known = {_system(name).label_text('pressure'): _system(name).transform('pressure')[0]
             for name in systems()}
    if unit not in known:
        raise ValueError(f'a stress is in {", ".join(known)}; not {unit or "no unit"!r}')
    return float(value) * float(known[unit])


def convert(views: list[dict], name: str) -> list[dict]:
    """`views` put into the system `name`, in place; returned for chaining.
    SI leaves them untouched."""
    if name == DEFAULT:
        return views
    system = _system(name)
    for view in views:
        kind = view.get('view')
        if kind == 'spectrum':
            x = _axis(view, 'x', system)
            y = _axis(view, 'y', system)
            for line in view['series']:
                if x is not None:
                    line['x'] = _values(line['x'], x)
                    if 'edges' in line:
                        line['edges'] = _values(line['edges'], x)
                # a curve of a view whose curves have no unit in common carries its own
                own = _change(line['unit'], system) if 'unit' in line else y
                if own is not None:
                    line['y'] = _values(line['y'], own)
                    if 'unit' in line:
                        line['unit'] = own[2]
            if x is not None:
                for region in view.get('regions', []):
                    region['x0'] = float(_values(region['x0'], x))
                    region['x1'] = float(_values(region['x1'], x))
        elif kind == 'scatter':
            for axis in ('x', 'y'):
                change = _axis(view, axis, system)
                if change is not None:
                    view[f'{axis}_values'] = _values(view[f'{axis}_values'], change)
        elif kind == 'reading':
            for row in view['rows']:
                change = _change(row.get('unit'), system)
                # words are in the unit they were written in, and a label
                # moved without them would say a different number
                if change is None or isinstance(row['value'], str):
                    continue
                row['unit'] = change[2]
                row['value'] = float(_values(float(row['value']), change))
        elif kind == 'table':
            _table(view, system)
        elif kind == 'matrix':
            found = HEADING.match(view.get('value_label') or '')
            change = _change(found.group(2), system) if found else None
            if found and change is not None:
                view['value_label'] = f'{found.group(1)} [{change[2]}]'
                view['values'] = _values(view['values'], change)
                view['value_range'] = [float(_values(v, change)) for v in view['value_range']]
        elif kind == 'shape3d':
            _shape(view, system)
        elif kind == 'waterfall':
            x = _axis(view, 'x', system)
            z = _axis(view, 'z', system)
            if x is not None:
                view['x_values'] = _values(view['x_values'], x)
                view['x_range'] = [float(_values(v, x)) for v in view['x_range']]
            if x is not None:
                for region in view.get('regions', []):
                    region['x0'] = float(_values(region['x0'], x))
                    region['x1'] = float(_values(region['x1'], x))
            if z is not None:
                view['z_values'] = _values(view['z_values'], z)
                if 'z_range' in view:
                    view['z_range'] = [float(_values(v, z)) for v in view['z_range']]
            for zone in view.get('zones', []):
                if x is not None:
                    zone['x'] = _values(zone['x'], x)
                if z is not None:
                    for key in ('inner', 'outer'):
                        if key in zone:
                            zone[key] = _values(zone[key], z)
            for hit in view.get('exceed', []):
                if x is not None:
                    hit['x0'], hit['x1'] = _values(hit['x0'], x), _values(hit['x1'], x)
                if z is not None:
                    hit['z'] = _values(hit['z'], z)
            if x is not None and 'walls' in view:
                view['walls'] = [_values(wall, x) for wall in view['walls']]
    return views
