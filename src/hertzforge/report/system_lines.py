"""The block of a specification sheet that says how a component's levels came from data of the system it
is in, for a specification that rests on a map (`core.system_data`). What the project did not hold when
the specification was issued is said to be not stated."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ..core import component_map as cm
from ..core import expansion_allowance as ea
from ..core.component import STOOD_SAID
from ..core.component_test import above_said
from ..core.data import HARDWARE, SIM
from ..core.system_data import simulated, stood_counts
from ..core.wording import count_of, few_said
from . import derivation_body as body
from .markdown import exactly

HEADING = 'From System Data'
OF_AXIS = 'Left Out by Testing One Axis at a Time'
NOT_STATED = 'Not stated'
#: the most names a line has; it counts the rest
NAMED = 6
#: what an object a map was made from is to it, where its role is not already the word
_ROLES = {'shapes': 'mode shapes', 'frfs': 'FRFs', 'lab': 'lab test', 'check': 'gauges left out of',
          'record': 'field record'}


def _band(each: Mapping[str, Any]) -> str:
    route = cm.ROUTES[each['route']]
    shapes = f', {cm.SHAPES_OF.get(each["shapes"], cm.SHAPES_OF[""])},' if each.get('shapes') is not None \
        else f', {cm.OF_SIMULATED},' if each.get('simulated') else ''
    return f'{route}{shapes} {cm.span_said(each["low"], each["high"])}'


def _then(parts: Iterable[str]) -> str:
    """Parts of one line, the first with its capital and the others without."""
    held = list(parts)
    return '; '.join([*held[:1], *(each[:1].lower() + each[1:] for each in held[1:])])


def _records(records: Sequence[Mapping[str, Any]]) -> str:
    if not records:
        return NOT_STATED
    made, unknown = simulated(records)
    said = [str(len(records)), 'all simulated' if made == len(records) else
            f'{made} simulated' if made else 'none said to be simulated' if unknown else 'none simulated']
    if unknown:
        said.append(f'{unknown} of no stated origin')
    return ', '.join(said)


def _marked(each: Mapping[str, Any]) -> str:
    return ', simulated' if each.get('simulated') else ''


def _made_from(held: Mapping[str, Any]) -> str:
    names = [f'{exactly(each["name"])} ({_ROLES.get(each["as"], each["as"])}{_marked(each)})'
             for each in held['made_from']]
    return ', '.join([few_said(names, NAMED) or NOT_STATED,
                      *([count_of(held['modes'], 'mode')] if held['modes'] else [])])


def _decibels(low: float, high: float) -> str:
    ends = dict.fromkeys(f'{each:.1f}' for each in (low, high))
    return f'{" to ".join(ends)} dB'


def _checked(held: Mapping[str, Any]) -> str:
    said = []
    for each in held['checks']:
        after = ', on the data the map was fitted to' if each['own_data'] else \
            ', which the map was chosen by' if each['chosen_on_it'] else ''
        median = '' if each['medians_db'] is None else f'{_decibels(*each["medians_db"])} median by band, '
        said.append(f'Against {exactly(each["with"])}{_marked(each)} at {count_of(each["points"], "point")}'
                    f'{after}: {median}{each["worst_db"]:.1f} dB worst '
                    f'({body.prose(each["worst_point"])})')
    return _then(said) or 'Not against a lab test at the component'


def _in_place(records: Sequence[Mapping[str, Any]], maps: Sequence[Mapping[str, Any]]) -> str:
    """What stood in the component's place in the field and in what each map rests on."""
    counts = stood_counts(records)
    field = ', '.join(STOOD_SAID[each] + (f' in {count}' if len(counts) > 1 else '')
                      for each, count in counts) or 'not stated'
    out = [f'{field[0].upper()}{field[1:]} (field records)']
    for each in {each['name']: each for held in maps for each in held['basis']}.values():
        stood = ' and '.join(STOOD_SAID[one] for one in each['stood'])
        out.append(f'{stood} ({exactly(each["name"])}, {each["what"]})')
    return '; '.join(out)


def allowance_said(each: Mapping[str, Any]) -> str:
    """An allowance for the error of a map, who chose it and its basis."""
    by = each['by']
    who = 'an agent' if by['by'] == 'agent' else 'a person'
    return (f'{ea.said(each["bands"])}, by {who}' + (f' ({exactly(by["name"])})' if by.get('name') else '')
            + (f': {body.prose(each["basis"])}' if each['basis'] else ''))


def origin_said(label: str | None) -> str:
    """Whether a record is simulated, in words."""
    return {SIM: 'simulated', HARDWARE: 'measured'}.get(label or '', 'not stated')


def rows(held: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The lines of one entry of `core.system_data.at_issue`, by name. With several maps, each line of
    a map names it."""
    maps = held['maps']

    def of_maps(line: Any) -> str:
        said = [(each['name'], line(each)) for each in maps]
        return '; '.join(f'{exactly(name)}: {words}' if len(said) > 1 else words
                         for name, words in said if words)

    unchecked = of_maps(lambda each: _then(map(_band, each['not_checked'])))
    return [
        ('System and environment', f'{exactly(held["environment"])}, event {exactly(held["event"])}'),
        ('Component', exactly(held['component']) if held['component'] else NOT_STATED),
        ('Field records', _records(held['records'])),
        ('Reference gauges', of_maps(lambda each: (
            f'{few_said(each["gauges"], NAMED)}; {count_of(each["channels"], "channel")}'))),
        ('Routes by band', of_maps(lambda each: _then(map(_band, each['routes'])) or NOT_STATED)),
        ('Made from', of_maps(_made_from)),
        ('Checked', of_maps(_checked)),
        ('In the component\'s place', _in_place(held['records'], maps)),
        ('Expansion allowance',
         '; '.join(map(allowance_said, held['allowances'])) or 'None was added'),
        *([('Not checked', unchecked)] if unchecked else [])]


def axis_rows(held: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The lines of the `axis` of an entry, by name: which it is, how it was taken and the control that
    matches it, how the motion along the other axes is held, and the tests beside it."""
    crossed = {'limited': 'Limited to the mapped level',
               'free': 'Left free, and measured'}.get(held['cross_axis'])
    beside = ', '.join(f'{axis} in {exactly(name)}' for axis, name in held['beside'].items())
    return [
        ('Axis', held['axis']),
        ('Taken as', '; '.join(each['way'] for each in held['taken']) or NOT_STATED),
        ('Control that matches it', _then(f'{each["control"][:1].upper()}{each["control"][1:]}'
                                          for each in held['taken']) or NOT_STATED),
        *([('Motion along the other axes', crossed)] if crossed else []),
        ('Tests along the other axes', beside or 'None derived beside it')]


def _over(ends: Sequence[float]) -> str:
    return ' to '.join(dict.fromkeys(f'{each:+.1f}' for each in ends)) + ' dB'


def _compared(each: Mapping[str, Any]) -> str:
    """The response to the tests beside the one in service, where it was predicted."""
    several = len(each['tests']) > 1
    who = f'the largest of the {len(each["tests"])} tests' if several else 'the test'
    return (f'- As predicted from {body.prose(each["from"])}, the level {who} gives at '
            f'{few_said(map(body.prose, each["points"]), NAMED)} is {_over(each["largest_db"])} from that of '
            f'{exactly(each["field"])}, by band, and {"their" if several else "its"} damage, as a level, '
            f'{_over(each["damage_db"])}.' + ''.join(
                ' ' + above_said(f'{exactly(each["field"])} at '
                                 f'{few_said(map(body.prose, held["points"]), NAMED)}', held) + '.'
                for held in each['above']))


def axis_said(entries: Sequence[Mapping[str, Any]]) -> list[str]:
    """What is said of each axis under its heading, before the lines the findings say; none where no
    entry is of one axis. What is known of testing one axis at a time in simulation is always there."""
    held = [each['axis'] for each in entries if each.get('axis')]
    out: list[str] = []
    for each in held:
        out += [*_table(axis_rows(each)), *map(_compared, each['compared'])]
    return out + [f'- **Known difference.** {body.prose(each)}.' for each in known(entries)]


def known(entries: Iterable[Mapping[str, Any]]) -> list[str]:
    """What is known of testing one axis at a time from simulation, once."""
    return list(dict.fromkeys(said for each in entries if (said := (each.get('axis') or {}).get('known'))))


def _table(lines: Iterable[tuple[str, str]]) -> list[str]:
    return ['| Item | As recorded |', '| --- | --- |',
            *(f'| {name} | {line.replace("|", "\\|")} |' for name, line in lines), '']


def text(entries: Sequence[Mapping[str, Any]], missed: str = '') -> list[str]:
    """The block's lines of text under its heading, a table for each entry; none where there is none.
    `missed` ends the row of the checks: where a map was over what was allowed."""
    out: list[str] = []
    for each in entries:
        if len(entries) > 1:
            out += [f'Through {exactly(each["derivation"])}:' if each['derivation'] else
                    'Through its own derivation:', '']
        out += _table((name, line + missed if name == 'Checked' and any(
            held['checks'] for held in each['maps']) else line) for name, line in rows(each))
    return out


__all__ = ['HEADING', 'OF_AXIS', 'axis_rows', 'axis_said', 'known', 'rows', 'text']
