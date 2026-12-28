"""The channel table a several-shaker seed fills: a control row for each control its specification
names, matched to the station's inputs by name.

The rows are the control service's (`Channel Table` in `schema/PROTOCOL.md`). Nothing is sent to
it here: the shell shows the table that would result, and the operator takes it."""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from typing import Any

from ..core.wording import count_of
from ..units import dimension_of

#: the modules with several controls
MODULES = ('mimo_random', 'mimo_sine', 'mimo_shock', 'mimo_mixed', 'mimo_twr')

#: a new input's values, as the control service has them (`New row`)
NEW_ROW = {'enabled': True, 'physical': None, 'interface': 'single_ended', 'iepe_bias_v': None,
           'sensitivity_mv_per_eu': 100.0, 'range_max': 100.0, 'polarity': 'positive',
           'control_group': None,
           'abort': {'accel_g': None, 'velocity_ips': None, 'displacement_mil': None}}

#: where a row's node and direction come from: the channel table on screen has no field for them
BROUGHT = 'bring in a channel table that gives each input its node and direction'

_DOF = re.compile(r'^(\d+)([A-Z][A-Za-z]*[+-]?)$')


def controls_of(obj: Any) -> list[str]:
    """The channels a specification asks for a level at, in its own order: the autospectra of a
    matrix, the channels of anything else.

    Raises
    ------
    ValueError
        For a channel listed more than once, signed or not: no row could be both.
    """
    from ..core.data import Specification, autospectrum

    dofs = [str(each) for each in obj.response_dof]
    if isinstance(obj, Specification):
        dofs = [dof for k, dof in enumerate(dofs) if autospectrum(obj, k)]
    if len({_signed(dof) for dof in dofs}) != len(dofs):
        raise ValueError('a control channel is listed more than once')
    return dofs


def in_table_order(table: Mapping[str, Any]) -> list[str]:
    """The controls of `filled`'s answer in the order its rows hold them, which is the order every
    several-shaker screen reads its controls off the channel table in. One on no row is last."""
    at = {row['index']: k for k, row in enumerate(table['rows'])}
    return [each['control'] for each in sorted(
        table['controls'], key=lambda each: at.get(each['channel'], len(at)))]


def _plain(text: Any) -> str:
    return ' '.join(str(text or '').casefold().split())


def _names_of(project: Any, dof: str) -> set[str]:
    """What a DOF is called: itself, and what the project's channel tables call it."""
    from ..core.channel_table import ChannelTable

    names = {_plain(dof)}
    for table in project.values():
        if isinstance(table, ChannelTable):
            for k in range(table.num_channels):
                if _dof_of(table['node'][k], table['direction'][k]) == _signed(dof):
                    names.add(_plain(table['comment'][k]))
    return names - {''}


def _signed(dof: str) -> str:
    """A DOF as a row states one: with its sign, `+` where none is written."""
    text = dof.strip().upper()
    return text if text[-1:] in ('+', '-') else f'{text}+'


def _dof_of(node: Any, direction: Any) -> str:
    """A row's DOF, `12X+`; empty where it states no node or no direction."""
    text, way = str('' if node is None else node).strip(), str(direction or '').strip().upper()
    if not text or not way:
        return ''
    return f'{text}{way}' if way[-1] in '+-' else f'{text}{way}+'


def filled(project: Any, controls: Sequence[str], units: str,
           station: Sequence[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """The table with a control row for each of `controls`.

    A control takes the station's one input at its DOF (the row's `node` and `direction`), else
    the one input that states no DOF and whose description is the control's DOF or what a channel
    table of the project calls it, whose row is given the control's node and direction. An input of
    another quantity than `units` is neither. An input described as one DOF whose node and
    direction are another's says two things, and is matched to neither: each control it could be is
    given none, with the rows named. So is a control whose DOF is on a row that is switched off
    while inputs that are on have the row's name and state no DOF: a row is switched on only where
    it is the one the control can be, and the summary says so. A control
    no input matches is given a new row, on no input. One that several match is given none, since
    another row there would settle nothing, and those inputs keep their roles. An input that was
    a control the specification does not name becomes a monitor. Drives and references keep
    their rows.

    Parameters
    ----------
    project : Project
        The open project, whose channel tables name the DOFs.
    controls : sequence of str
        The specification's channels, in the order the module holds them.
    units : str
        The unit of a new row.
    station : sequence of mapping, optional
        The control service's rows now; none where the table was not sent.

    Returns
    -------
    dict
        `rows`, the whole table to send to `channels.set`; `controls`, for each control in order
        `{control, channel, matched}` (`channel` its row's index, None where several inputs match;
        `matched` `dof`, `name` or None); `unmatched`, for each control not matched to one input
        of the station `{control, channel, why, how}`;
        `turned_monitor`, the indexes of inputs that were controls; `compared`, whether a
        station's table was given; and `summary`, a sentence.
    """
    rows = [copy.deepcopy(dict(each)) for each in station or ()]
    inputs = [k for k, row in enumerate(rows) if row.get('role') in ('control', 'monitor')]
    stated = {k: _dof_of(rows[k].get('node'), rows[k].get('direction')) for k in inputs}
    # the DOF a row's description is, where it is one: a row renamed keeps its node and direction
    words = {k: _signed(str(rows[k].get('description') or '')) for k in inputs}
    called_at = {k: words[k] if _DOF.match(words[k]) else '' for k in inputs}
    asked = dimension_of(units)
    alike = [k for k in inputs
             if dimension_of(str(rows[k].get('units') or '')) in (asked, None) or asked is None]

    def said(places: Sequence[int]) -> str:
        *most, last = [str(rows[k]['index']) for k in places] or ['']
        return f'channels {", ".join(most)} and {last}' if most else f'channel {last}'

    def one_of(dof: str) -> tuple[list[int], str | None, str]:
        """The inputs a control may be, how they match, and why not one of them where not one."""
        here = [k for k in alike if stated[k] == _signed(dof)]
        named = [k for k in alike if called_at[k] == _signed(dof)]
        two_ways = [k for k in sorted({*here, *named})
                    if stated[k] and called_at[k] not in ('', stated[k])]
        if two_ways:
            both = f'{said(named)} are both called {dof}: ' if len(named) == 2 else (
                f'{said(named)} are all called {dof}: ' if len(named) > 2 else '')
            if not here:
                both = f'no input is at {dof}: {both}'
            return sorted({*here, *named}), None, both + ', and '.join(
                f'{said([k])} is called {rows[k]["description"].strip()} but its node and '
                f'direction are {stated[k]}' for k in two_ways)
        if here and not any(rows[k].get('enabled', True) for k in here):
            names = {_plain(rows[k].get('description')) for k in here} | _names_of(project, dof)
            live = [k for k in alike if not stated[k] and rows[k].get('enabled', True)
                    and _plain(rows[k].get('description')) in names - {''}]
            if live:
                # the node is on a row that is off and the name on rows that are on
                off, are = said(here), 'are' if len(live) > 1 else 'is'
                called = ' and '.join(dict.fromkeys(
                    str(rows[k]['description']).strip() for k in live))
                advice[dof] = (
                    f'Switch {off} on if it is the input at {dof}; if it is not, remove {off} from '
                    f'the channel table, or {BROUGHT}. Then take the seed again')
                return [*here, *live], None, (
                    f'{off}, at {dof}, {"are" if len(here) > 1 else "is"} switched off, and '
                    f'{said(live)}, which {are} on, {are} called {called} too')
        if here:
            return here, 'dof', f'{len(here)} inputs are at {dof}, {said(here)}'
        called = [k for k in alike if not stated[k]
                  and _plain(rows[k].get('description')) in _names_of(project, dof)]
        if called:
            return called, 'name', (f'{len(called)} inputs are called what {dof} is, '
                                    f'{said(called)}')
        if station is None:
            return [], None, 'no station table was compared'
        why = f'no input is at {dof} or is called it'
        other = [k for k in inputs if k not in alike and stated[k] == _signed(dof)]
        turned = _signed(dof)[:-1] + ('-' if _signed(dof)[-1] == '+' else '+')
        back = [k for k in alike if stated[k] == turned]
        if other:
            why += f': {said(other)} is at {dof} but measures {rows[other[0]].get("units")}'
        elif back:
            why += f': {said(back)} is at {turned}, the opposite direction'
        return [], None, why

    advice: dict[str, str] = {}
    found = {dof: one_of(dof) for dof in controls}
    # an input two controls could be is neither's
    claims = [k for places, _how, _why in found.values() for k in places]
    taken = {places[0]: dof for dof, (places, how, _why) in found.items()
             if how and len(places) == 1 and claims.count(places[0]) == 1}
    unsettled = set(claims) - set(taken)
    turned, switched = [], []
    for k in inputs:
        if k in taken:
            if not rows[k].get('enabled', True):
                switched.append(k)
            rows[k]['role'], rows[k]['enabled'] = 'control', True
        elif k not in unsettled:
            if rows[k]['role'] == 'control':
                turned.append(rows[k]['index'])
            rows[k]['role'] = 'monitor'
    index = max((int(row['index']) for row in rows), default=0)
    listed: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []
    for dof, (places, how, why) in found.items():
        if len(places) == 1 and places[0] in taken:
            if how == 'name' and (place := _DOF.match(_signed(dof))):
                # what the control is stays with it into the run, its record and its report
                rows[places[0]].update(node=int(place[1]), direction=place[2])
            listed.append({'control': dof, 'channel': rows[places[0]]['index'], 'matched': how})
            continue
        if places:
            listed.append({'control': dof, 'channel': None, 'matched': None})
            unmatched.append({'control': dof, 'channel': None, 'why': (
                why if len(places) > 1 or how is None else
                f'{said(places)} is called what another control is too'), 'how': advice.get(dof) or (
                f'Make the description and the node and direction of {said(places)} agree: type '
                f'the description in the channel table, or {BROUGHT}, and take the seed again')
                if how is None else (
                f'{"Remove" if how == "dof" else "Rename or remove"} the inputs that are not {dof} in '
                f'the channel table, or {BROUGHT}, and take the seed again')})
            continue
        index += 1
        place = _DOF.match(dof)
        rows.append({'index': index, 'description': dof, 'role': 'control', 'units': units,
                     **copy.deepcopy(NEW_ROW),
                     **({'node': int(place[1]), 'direction': place[2]} if place else {})})
        listed.append({'control': dof, 'channel': index, 'matched': None})
        unmatched.append({'control': dof, 'channel': index, 'why': why, 'how': (
            f'Choose the input for channel {index}, check its sensitivity and range, which are a '
            'new row\'s, and type its abort limits, which a new row has none of; or type '
            f'{dof} as the description of the input there, or {BROUGHT}, and take the seed again')})
    n, off = len(controls), len(unmatched)
    new = sum(each['channel'] is not None for each in unmatched)
    summary = (f'{n - off} of {count_of(n, "control")} matched to the station\'s inputs'
               + (f'; {new} on new rows with no input yet' if new else '')
               + (f'; {off - new} that several inputs match' if off > new else '')
               + (f'; {said(switched)}, which {"were" if len(switched) > 1 else "was"} off, '
                  'switched on' if switched else '')
               + (f'; {len(turned)} other control{"s" * (len(turned) > 1)} made '
                  f'monitor{"s" if len(turned) > 1 else ""}' if turned else ''))
    return {'rows': rows, 'controls': listed, 'unmatched': unmatched, 'turned_monitor': turned,
            'compared': station is not None, 'summary': summary}


__all__ = ['MODULES', 'NEW_ROW', 'controls_of', 'filled', 'in_table_order']
