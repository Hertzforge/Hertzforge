"""One operation over several records at once, recorded as one step of the derivation."""

from __future__ import annotations

import re
from typing import Any

from hertzforge.core.derivation import being_replayed, marks_replaced
from hertzforge.core.specify_findings import first_few
from hertzforge.core.wording import count_of

from . import acting
from . import ops_specify_shock as shock
from . import views as v
from .descriptors import Operation, Param, Resolved
from .marked_sources import windows_said
from .ops_environment import INSIDE, step_of
from .protocol import ProtocolError, bad_request, of_param, refused
from .redo import asked_again
from .whole_steps import all_whole

_ONE = next(op for op in shock.OPERATIONS if op.id == shock.PROPOSE)
#: what a person says of one record alone: which it is, and which of its events by number
_OF_ONE = ('source', 'events', 'accept', 'derivation')


def _listed_before(project: Any, name: str, derivation: str) -> int:
    """The step a person listed this record's events in, where that is the last word on it, or 0."""
    last = shock._last_of(project, shock.FINDING, derivation, {name}) if derivation else None
    if last is None:
        return 0
    who = last[1]['chosen'].get('accept')
    return last[0] if who is not None and who['by'] == 'person' \
        and last[1]['params'].get('accept') == 'listed' else 0


def _lower(words: str) -> str:
    return words[:1].lower() + words[1:]


def propose_several(project: Any, params: Resolved) -> list[dict]:
    """`project.propose_shocks_of_several`: Propose Shocks on each record named, marking every
    event nothing is said against, as one step. A record with none to mark is said, and holds up
    no other. An agent leaves a record whose events a person listed as that person left it."""
    names = list(dict.fromkeys(filter(None, map(str.strip, params['records'].splitlines()))))
    if not names:
        raise bad_request('name the records, one to a line', of_param('records'))
    missing = [name for name in names if name not in project]
    if missing:
        raise refused(f'the project has no {", ".join(missing)}')
    why: dict[str, str] = {}
    if acting.agent() is not None and being_replayed() is None:
        why = {name: f'A person listed its events in step {number}, and they stand.'
               for name in names if (number := _listed_before(project, name,
                                                              params['derivation']))}
    number = asked_again()
    if number is not None:
        # this step brought up to date: the marks a later one replaced stay that one's
        since = marks_replaced(project[params['derivation']].steps).get(number, {})
        why |= {name: f'Its marks are those of step {since[name] + 1} now.'
                for name in names if name in since}
    read = [name for name in names if name not in why]
    looks: dict[str, shock._Looked] = {}
    chosen: dict[str, Any] = {}
    kept: list[str] = []
    if read:
        asked = params.with_values({**params, 'source': read[0], 'more': '\n'.join(read[1:]),
                                    'events': '', 'accept': 'clear'})
        asked, chosen, kept = shock._as_before(project, shock.SEVERAL, asked, shock.FIND[1:])
        params = params.with_values({**{key: asked[key] for key in params},
                                     'records': '\n'.join(read)})
        for name in read:
            try:
                looks[name] = shock._look(project, name, asked)
            except ProtocolError as error:
                # one no event can be looked for in is marked by a person or not at all
                why[name] = error.message if not project[name].shocks else 'nothing to mark'
                continue
            if not looks[name].taken:
                why[name] = looks[name].none_marked()
            elif not looks[name].new:
                why[name] = looks[name].none_new()
    if len(why) == len(names):
        raise refused('no event is marked in any of them: ' + '; '.join(
            f'{name}: {why[name]}' for name in names))
    marked = {name: f'Marked already, {windows_said(project[name])}' if project[name].shocks else ''
              for name in read}
    added: dict[str, str] = {}
    replaces: list[str] = []
    with step_of(project, shock.SEVERAL, params, 'screen', {'records': read}) as step:
        step.chosen = chosen
        said: list[str] = []
        for name in read:
            if name not in looks:
                step.quality.append({'record': name, 'notes': [marked[name] or
                                                               f'Not marked: {why[name]}']})
                said.append(f'{name}: ' + (_lower(marked[name]) or f'not marked, {why[name]}'))
                continue
            looked = looks[name]
            added[name], instead = shock._mark(project, step, looked, params['derivation'])
            replaces += instead
            said.append(f'{name}: ' + (_lower(marked[name]) or f'not marked, {why[name]}')
                        if name in why else '. '.join([
                f'{name}: {looked.counted()}by the rule: every one nothing is said against',
                *instead, *looked.before, *looked.marked()]))
        step.note = '. '.join(each.rstrip('.') for each in [
            *kept, *said, *(f'{name}: {why[name]}' for name in names if name not in read)])
        step.presets.append(shock.own_preset('Finding shocks', {
            each.name: params[each.name] for each in shock.FOUND_BY}))
    rows, events = [], []
    for name in names:
        looked = looks.get(name)
        rows.append([name, added.get(name) or '',
                     '' if looked is None else str(len(looked.found.events)),
                     '' if looked is None else str(len(looked.new)),
                     name in why and marked.get(name) or why.get(name, '')])
        events += [] if looked is None else [
            [name, str(k), f'{each.start:.4f}', f'{each.stop:.4f}', f'{each.peak:.4g}',
             each.channel, each.why, '. '.join(f.describe() for f in each.against) or 'Nothing',
             'Marked' if k in looked.new else 'Marked before' if k in looked.held
             else 'Not marked'] for k, each in enumerate(looked.found.events, 1)]
    since = "s from the record's start"
    views = [v.table(f'{len(names) - len(why)} of {count_of(len(names), "record")} marked',
                     ('Record', 'Marked copy', 'Events proposed', 'Marked', 'Not marked, and why'),
                     rows)]
    if events:
        views.append(v.table('Events proposed', (
            'Record', 'Event', f'Start [{since}]', f'End [{since}]',
            f'Peak [{shock.unit_text("acceleration")}]', 'Channel', 'Because', 'Against it',
            'State'), events))
    # one note is said once, with the records it is of
    notes: dict[str, list[str]] = {}
    for name, looked in looks.items():
        for note in looked.notes:
            said_of = re.sub(rf'^{re.escape(name)}(?!\w)', 'The record', note)
            notes.setdefault(re.sub(rf'(?<!\w){re.escape(name)}(?!\w)', 'the record', said_of),
                             []).append(name)
    if notes:
        views.append(v.table('Notes', ('Records', 'Note'), [
            [first_few(of, 'records'), note] for note, of in notes.items()]))
    return [*views, *shock._kept_view([*replaces, *kept])]


OPERATIONS = all_whole((
    Operation(
        id='project.propose_shocks_of_several', title='Propose Shocks in Several',
        workspace='specify',
        summary='Find the transients of several long records by one rule, in one step, and mark on a '
                'copy of each every one nothing is said against. A record with none to mark is '
                'said with why, and holds up no other. Go back to Propose Shocks for a record '
                'whose events you want to list yourself.',
        params=(Param('records', 'Records, one to a line', 'string', multiline=True),
                *(each for each in _ONE.params if each.name not in _OF_ONE), INSIDE),
        outputs=('table',), run=propose_several, edits=True),
))
