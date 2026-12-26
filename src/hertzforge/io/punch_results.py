"""Responses from a Nastran punch file (.pch): transients as time
histories, random response as spectral densities.

    found = hertzforge.import_file('random.pch', units='in/s**2')
    found = hertzforge.import_file('random.pch', result='psd')

`io.punch` reads the modes a punch file holds; this reads the grid point
responses punched by a transient or a random solution. The layout is one
vendor's published one, and files from other solvers were not available to
compare: 72 columns of data and an optional sequence number after them;
``$`` lines that name the output, its form and its subcase or random id;
then rows of a key, a point type and three translations, each followed by a
``-CONT-`` row of three rotations.

**Read**, under ``$REAL OUTPUT``:

- the outputs ``$DISPLACEMENTS``, ``$VELOCITY`` and ``$ACCELERATION``, and
  the densities ``$DISPLACEMENTS - PSD``, ``$VELOCITY - PSDF`` and
  ``$ACCELERATION - PSDF``;
- rows of grid points under ``$TIME = t`` or ``$FREQUENCY = f``;
- rows of times under ``$POINT ID = n`` with nothing after it, and rows of
  frequencies under ``$POINT ID = n IDENTIFIED BY FREQUENCY``.

Results at frequencies are densities where the header says so or where the
caller does with ``result='psd'``, and refused otherwise. Each
``$RANDOM ID`` is an object of its own.

**Refused**, with the header line quoted, because no published layout or
file has shown what the rows hold:

- any other header of a displacement, velocity or acceleration: an rms, a
  cumulative rms, an autocorrelation, ``(MODAL)`` results, a density
  worded another way;
- ``$POINT ID = n IDENTIFIED BY`` anything but ``FREQUENCY``, ``TIME``
  included;
- ``$POINT ID = n`` with nothing after it under a density or a
  ``$RANDOM ID``, whose rows are not at times;
- curves punched by ``XYPUNCH``;
- complex output, which is a frequency response.

**Every object is a model's prediction, not a measurement**: its `source`
is `SIM`, which everything derived from it keeps, and its comments begin
`PREDICTION`.

**Units.** A punch has none. `units` states the unit of the translations
(for a density, the unit that is squared: ``'in/s**2'``), or is a mapping by
quantity (``{'acceleration': 'in/s**2', 'angular_acceleration':
'rad/s**2'}``). What is not stated is left undeclared, labeled with its
quantity, and the import says so. A model in inches, pounds and
slinches does not accelerate in g unless its deck scaled it to.

Only grid points (``G``) are read. A scalar point has one value that
belongs to no direction, and is left out. Uneven output times, which a
solver that changes its step writes, are kept as given.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Any

import numpy as np

from .channel_records import clock, say
from .punch import _COMPONENTS
from .refusals import words
from .sniffing import text_head
from .stated_units import unit_problem

#: what a prediction's comments begin with
PREDICTION = 'model prediction'

_NUMBER = r'([-+]?[0-9.]+(?:[EDed][-+]?\d+)?)'
_POINT = re.compile(r'^\$POINT ID\s*=\s*(\d+)(?:\s+(\S.*))?$', re.IGNORECASE)
_STEP = re.compile(r'^\$(TIME|FREQUENCY)\s*=\s*' + _NUMBER, re.IGNORECASE)
_SUBCASE = re.compile(r'^\$SUBCASE ID\s*=\s*(\d+)', re.IGNORECASE)
_RANDOM = re.compile(r'^\$RANDOM ID\s*=\s*(\d+)', re.IGNORECASE)
_RESULT = re.compile(r'^\$(DISPLACEMENT|VELOCIT|ACCELERATION)', re.IGNORECASE)
#: the output headers read, and whether each is a density
_HEADERS = {'DISPLACEMENTS': False, 'VELOCITY': False, 'ACCELERATION': False,
            'DISPLACEMENTS - PSD': True, 'VELOCITY - PSDF': True,
            'ACCELERATION - PSDF': True}
#: a kind of random result named on a header line of its own
_KIND = re.compile(r'\bPSDF?\b|POWER SPECTRAL|\bC?RMS\b|\bAUTO|\bATOC\b|ZERO CROSSING',
                   re.IGNORECASE)
_TOUCHING = re.compile(r'^(\s*[-+.\dEDed]*\d)([A-Z])(?=\s)')
#: header lines that are not the name of an output
_OTHER = re.compile(r'^\$(TITLE|SUBTITLE|LABEL|ELEMENT TYPE)\b', re.IGNORECASE)
_FORM = re.compile(r'^\$([\w-]+(?: [\w-]+)*) OUTPUT\b', re.IGNORECASE)

#: each output's quantity, for a translation and for a rotation
_QUANTITIES = {'DISPLACEMENT': ('length', 'angle'),
               'VELOCIT': ('velocity', 'angular_velocity'),
               'ACCELERATION': ('acceleration', 'angular_acceleration')}
_WORDS = {'length': 'displacement'}


def sniff(path: str | os.PathLike) -> bool:
    """True for a `.pch` whose head has a grid's results by time or
    frequency, or a time's or a frequency's by grid."""
    if os.path.splitext(str(path))[1].lower() != '.pch':
        return False
    head = text_head(path)
    return head is not None and any(_POINT.match(line[:72].rstrip()) or _STEP.match(line)
                                    for line in head.splitlines())


def _float(token: str, line: int) -> float:
    try:
        return float(token.upper().replace('D', 'E'))
    except ValueError:
        raise ValueError(f'line {line}: {token!r} is not a number') from None


def _refuse_unknown(says: str, keyed: str, by: str, random: int | None) -> None:
    """Refuse rows under headers no published layout or file has shown, with
    the header line quoted."""
    if says not in _HEADERS:
        raise ValueError(f"the header '${says}' is not one that is read; "
                         f'{", ".join("$" + header for header in _HEADERS)} are')
    if not by and keyed:
        raise ValueError(f'the header {keyed!r} does not name a key that is read; '
                         "'IDENTIFIED BY FREQUENCY', or nothing for times, does")
    if by == 'TIME' and (_HEADERS[says] or random is not None):
        under = f"'${says}'" + (f' with $RANDOM ID {random}' if random is not None else '')
        raise ValueError(f'the header {keyed!r} is under {under}, a random result, and does '
                         'not say its rows are at frequencies')


def _blocks(path: str) -> tuple[dict[tuple, dict[tuple[int, float], list[float]]], set[str]]:
    """({(subcase, random, output, by, says): {(grid, key): values}}, outputs
    left out). `by` is TIME or FREQUENCY, `says` the output's header line.
    `random` is the random id, or None, and `subcase` is None where a random
    result states none."""
    found: dict[tuple, dict[tuple[int, float], list[float]]] = {}
    left: set[str] = set()
    output, says, form, subcase = None, '', '', 1
    random: int | None = None
    stated = False      # whether this output's header gave a subcase
    point: int | None = None
    step: float | None = None
    by, keyed = '', ''
    row: list[float] | None = None
    with open(path, errors='replace') as f:
        for number, line in enumerate(f, start=1):
            line = line[:72].rstrip()
            if line.startswith('$'):
                row = None
                if match := _RESULT.match(line):
                    output, says = match.group(1).upper(), ' '.join(line[1:].upper().split())
                    point, step, by, keyed = None, None, '', ''
                    random, stated = None, False
                elif match := _SUBCASE.match(line):
                    subcase, stated = int(match.group(1)), True
                elif match := _RANDOM.match(line):
                    random = int(match.group(1))
                elif match := _POINT.match(line):
                    point, step, keyed = int(match.group(1)), None, line
                    # with nothing after the id the rows are at times
                    by = {'': 'TIME', 'IDENTIFIED BY FREQUENCY': 'FREQUENCY'}.get(
                        ' '.join((match.group(2) or '').upper().split()), '')
                elif match := _STEP.match(line):
                    step, by = _float(match.group(2), number), match.group(1).upper()
                    point, keyed = None, line
                elif match := _FORM.match(line):
                    form = match.group(1).upper()
                elif _OTHER.match(line):
                    pass
                elif output is not None and _KIND.search(line):
                    # not a layout that is known: refused when its rows come
                    says = f'{says} {line.strip()}'
                else:
                    # another output's name: its rows are not grid motion
                    output, point, step = None, None, None
                    left.add(line[1:].split('=')[0].strip())
                continue
            if output is None or not line.strip():
                continue
            keyless = point is None and step is None
            if not keyless and form and form != 'REAL':
                raise ValueError(f'line {number}: the results are {form.lower()} output, a '
                                 'frequency response, which is not read; a transient or a '
                                 'density is')
            try:
                _refuse_unknown(says, keyed, by, random)
            except ValueError as error:
                raise ValueError(f'line {number}: {words(error)}') from None
            if keyless:
                left.add(f'{says} with no time or frequency')
                continue
            # a long key may fill its field up to the point type
            fields = _TOUCHING.sub(r'\1 \2', line).split()
            if fields[0] == '-CONT-':
                if row is not None:
                    row.extend(_float(token, number) for token in fields[1:])
                continue
            kind = fields[1].upper() if len(fields) > 1 else ''
            if kind.isalpha() and kind != 'G':
                # a scalar point, whose row may hold one value
                row = None
                continue
            if kind != 'G' or len(fields) < 5:
                raise ValueError(f'line {number}: a result row is a key, a point type and '
                                 f'three values, and this one has {len(fields)} fields')
            row = [_float(token, number) for token in fields[2:]]
            if point is not None:
                key = (point, _float(fields[0], number))
            elif fields[0].isdigit():
                key = (int(fields[0]), step)
            else:
                raise ValueError(f'line {number}: {fields[0]!r} is not a grid point')
            case = subcase if stated or random is None else None
            held = found.setdefault((case, random, output, by, says), {})
            if key in held:
                raise ValueError(f'line {number}: grid {key[0]} has a second result at '
                                 f'{key[1]:g}')
            held[key] = row
    return found, left


def _gathered(held: Mapping[tuple[int, float], list[float]]
              ) -> tuple[np.ndarray, list[str], np.ndarray, list[bool]]:
    """(abscissa, DOFs, values, which are rotations) of one output's rows."""
    grids = list(dict.fromkeys(grid for grid, _ in held))
    keys = sorted({key for _, key in held})
    widths = {len(row) for row in held.values()}
    if len(widths) != 1 or not widths <= {3, 6}:
        raise ValueError(f'its rows hold {" and ".join(map(str, sorted(widths)))} values; a '
                         'grid has 3, or 6 with its rotations')
    width = widths.pop()
    for grid in grids:
        for key in keys:
            if (grid, key) not in held:
                raise ValueError(f'grid {grid} has no result at {key:g}, where others do; '
                                 'the file is cut short or its points differ')
    values = np.array([[held[grid, key] for key in keys] for grid in grids])
    dofs = [f'{grid}{_COMPONENTS[k]}' for grid in grids for k in range(width)]
    return (np.asarray(keys), dofs,
            values.transpose(0, 2, 1).reshape(len(dofs), len(keys)),
            [k >= 3 for _ in grids for k in range(width)])


def load(path: str | os.PathLike, result: str | None = None,
         units: str | Mapping[str, str] | None = None) -> Any:
    """The grid point responses in a punch file.

    Parameters
    ----------
    path : str or os.PathLike
        The `.pch`.
    result : {'psd'}, optional
        What results at frequencies are, where the file's header does not
        say: spectral densities.
    units : str or mapping, optional
        The translations' unit, or {quantity: unit}.

    Returns
    -------
    TimeHistory, Psd or dict
        The one object the file holds, or a dict of them, one for each
        output, subcase and random id.

    Raises
    ------
    ValueError
        For a header the module docstring lists as refused, results at
        frequencies that nothing says are densities, a grid with a time or
        frequency missing, a row that cannot be read (by line), a unit of
        another quantity, and a file with no grid point responses.
    """
    from ..core.data import SIM, Psd, Specification, TimeHistory

    path = str(path)
    base = os.path.basename(path)
    if result not in (None, 'psd'):
        raise ValueError(f"result is 'psd' or left out, not {result!r}")
    notes: list[str] = []
    out: dict[str, Any] = {}
    try:
        found, left = _blocks(path)
        if not found:
            raise ValueError('the punch file holds no displacement, velocity or '
                             'acceleration of a grid point by time or frequency'
                             + (f'; its headers are {", ".join(map(repr, sorted(left)))}'
                                if left else ''))
        known = {tag for output in found for tag in _QUANTITIES[output[2]]}
        translations = {_QUANTITIES[output[2]][0] for output in found}
        stated: dict[str, str] = {}
        if isinstance(units, str):
            if len(translations) > 1:
                raise ValueError(f'units: the file holds {" and ".join(sorted(translations))}; '
                                 'state a unit for each, by quantity')
            stated = {translations.copy().pop(): units}
        elif units:
            stated = {{'displacement': 'length'}.get(k, k): v for k, v in units.items()}
        for tag, unit in stated.items():
            if tag not in known:
                raise ValueError(f'units names {tag!r}, and the file holds '
                                 f'{", ".join(sorted(known))}')
            if reason := unit_problem(unit, tag):
                raise ValueError(f'units: {_WORDS.get(tag, tag)} is stated in {unit!r}, '
                                 f'which {reason}')
        bare: set[str] = set()
        for (subcase, random, output, by, says), held in found.items():
            quantity = _QUANTITIES[output]
            word = _WORDS.get(quantity[0], quantity[0])
            which = ', '.join([word, *([f'subcase {subcase}'] if subcase is not None else []),
                               *([f'random {random}'] if random is not None else [])])
            if by == 'FREQUENCY' and result != 'psd' and not _HEADERS[says]:
                raise ValueError(f"the {which} is by frequency under the header '${says}', "
                                 'which does not say it is a spectral density; if it is, '
                                 "give result='psd'")
            try:
                abscissa, dofs, values, turning = _gathered(held)
            except ValueError as error:
                raise ValueError(f'the {which}: {words(error)}') from None
            tags = [quantity[turned] for turned in turning]
            comment = f'{PREDICTION}: {which} of {base}'
            if by == 'TIME':
                # a time is printed to seven figures
                size = np.maximum(np.abs(abscissa), np.finfo(float).tiny)
                reach = 0.5 * 10.0 ** (np.floor(np.log10(size)) - 6)
                reach[abscissa == 0] = 0.0
                abscissa, more = clock(abscissa, f'the time of the {which}', reach=reach)
                notes += more
                data = TimeHistory(abscissa, values, response_dof=dofs,
                                   dimension_hint=tags, comment=comment)
                name = f'time_data - {which}'
            else:
                if len(abscissa) < 2 or abscissa[0] < 0:
                    raise ValueError(f'the {which} needs two frequencies or more, none '
                                     'negative')
                data = Psd(abscissa, values, response_dof=dofs, reference_dof=dofs,
                           dimension_hint=[f'{tag}**2/frequency' for tag in tags],
                           comment=comment)
                # a solution's frequencies crowd its modes: points on a
                # curve, where even lines are a density a line
                data.interpolation = Specification.reading_of(abscissa)
                name = f'psd - {which}'
            data.define_units({k: stated[tag] for k, tag in enumerate(tags)
                               if tag in stated})
            bare |= {tag for tag in tags if tag not in stated}
            data.source = SIM
            if name in out:
                raise ValueError(f'the {which} is in the file twice, under two headers')
            out[name] = data
    except ValueError as error:
        raise ValueError(f'{base}: {words(error)}') from None
    if left:
        notes.append(f'left out {", ".join(sorted(left))}: only the motion of grid points '
                     'is read')
    if bare:
        notes.append('a punch file states no units, and none was given for '
                     f'{", ".join(sorted(_WORDS.get(t, t).replace("_", " ") for t in bare))}; '
                     "left undeclared, holding the file's numbers")
    say(base, notes)
    return next(iter(out.values())) if len(out) == 1 else out
