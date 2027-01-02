"""How a specification was derived, step by step: the record that makes it
traceable.

A `DerivationRecord` (schema `hertzforge-derivation/1`) is an ordered list
of steps. Each says the stage it belongs to (`STAGES`), the operation by
name, its parameters, who chose each one (`CHOOSERS`), the names and
content hashes of what it read, and those of what it produced. The record
knows no operation: any name and any parameters JSON can hold are kept as
they were given, so a step is recorded the same way whatever made it. Beside
an object's hash a step keeps its fingerprint (`core.fingerprint`), sums that
every value goes into, so it can be compared within a tolerance where the
hash, which moves with the last bit of any value, says only that something
differs.

A record is open while steps are added. Issuing it (`issue`) gives it a
revision, a name and a date, and freezes it: every method that would
change it then refuses, and its SHA-256, taken over its canonical JSON,
is kept with it so a change made any other way shows (`intact`). A change
to an issued derivation is a new record (`revise`), issued as the next
revision.

The seal is a hash and not a signature. It shows a record changed by
accident or in passing; whoever can write the file can change a record and
hash it again, and the hash an environment lists with it. So an intact
record does not prove who issued it, or that the approvals it holds were
given: that rests on where the file was kept.

`replay` runs the recorded operations again, on copies, and says for each
whether it gave what was recorded: to the bit, within a tolerance, not, or
that the record does not hold enough to say.
`StageCache` keeps results by what they
were made from, so a replay with a changed input runs only the steps that
input reaches (`DerivationRecord.invalidated`).
"""

from __future__ import annotations

import contextlib
import copy
import difflib
import hashlib
import itertools
import json
import re
import uuid
from collections import OrderedDict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from types import MappingProxyType
from typing import Any, NamedTuple

from ..units import UNKNOWN
from .brought_in import refuse_waiting, standing, waits
from .canonical import canonical, checked_choice, choice, digest, now, plain
from .canonical import text as _text
from .data import SIM
from .environment import (
    CHANGED,
    KIND_LABELS,
    MISSING,
    UNIT_NOT_STATED,
    Environment,
    before_origin,
    content_hash,
    event_hash,
    holds_data,
    nothing_changes,
    source_hash,
)
from .fingerprint import (
    DIFFERS,
    IDENTICAL,
    TOLERANCE,
    UNCONFIRMED,
    WITHIN,
    check_tolerance,
    compare,
)
from .lazy_copy import lazy_copy
from .person_name import named as _signer
from .person_name import same_name
from .progress import Cancelled
from .ranges import digits, lasting
from .remembered import Remembered
from .screen_cautions import FEWER_PEAKS, PEAKS_PLAYED, cautioned
from .specify_findings import (
    SEVERITIES,
    FindingName,
    SpecifyFinding,
    as_one,
    first_few,
    key_of,
    severity_of,
    ways_out,
)
from .wording import Needs, at_revision, count_of, unmarked

#: the record's schema
SCHEMA = 'hertzforge-derivation/1'

#: the stages of a derivation, in the order they are usually worked
STAGES = ('sources', 'screen', 'reduce', 'combine', 'shape', 'margin_duration', 'check_issue')

#: the params that say something of each source on a line of its own, 'Name: number'
STATED_BY_NAME = ('weights', 'adders')
#: those that name an event or a channel of a record, a line each (`_renamed_event`)
STATED_BY_EVENT = ('reject', 'restore', 'salvage')
#: those that name events of the service life, a line each
NAMES_LIFE = ('events',)

#: what an object read by a param of this name is to the derivation, where it is not a source of
#: the event: it is recorded and reported with its hash, and nothing the event says of its
#: sources, no count and no statistic, is of it
ROLES = {'low_level': 'laboratory low-level run, used for cross terms only'}
#: and what is read to tailor by, which the param alone says: no source either, and its own step
#: records it by its hash as it always did
TAILORED_BY = {'policy': 'tailoring policy', 'article_model': 'article model'}
#: how a step done again clears a finding of these kinds, where doing it the same way does not
CLEARED_BY = {
    'outside_policy': ' inside the policy',
    'gaps_filled': ' without the line',
    'ends_held': ' over a band the data cover',
    'model_not_current': ', once Update Model Checks has taken a check that reads current',
    'model_band': ' with an article model that holds these lines'}

#: what doing the step again, with any value, only says once more
SAID_ONLY = {'end_bands_left_out': 'Nothing to do: the data do not fill those bands'}

#: what a replay says of a step beside the four verdicts of a comparison
#: (`IDENTICAL`, `WITHIN`, `UNCONFIRMED` and `DIFFERS`, the worst of its
#: outputs'): it ran and there was nothing recorded to compare; it raised; or it
#: was not run (no such operation, or an input it needs is missing or was not
#: made)
NOT_COMPARED, FAILED, NOT_RUN = 'not_compared', 'failed', 'not_run'
#: and that somebody recorded it by hand for work the package does not do, or does not know how
#: to do again from what the step says: neither that it holds nor that it does not
BY_HAND = 'by_hand'
#: and that it was not run because what it read is as the derivation itself
#: later left it: a step changed the object in place, and what it was before
#: is not in the project
IN_PLACE = 'changed_in_place'
#: of an issued record: what it rests on was changed after it was issued
SOURCES_CHANGED = 'sources_changed'
#: what an approval is of where an agent recorded a step and chose no value of it
WHOLE_STEP = 'the step itself'


def software() -> str:
    """The version of Hertzforge a step is made with."""
    from .. import __version__

    return __version__


def _object_entries(entries: Iterable[Any], what: str) -> list[dict[str, Any]]:
    out = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            entry = dict(zip(('name', 'sha256'), entry, strict=True))
        if not entry.get('name') or not entry.get('sha256') \
                or not set(entry) <= {'name', 'sha256', 'param', 'label', 'class', 'inherited',
                                      'predicted', 'fingerprint', 'of', 'role', 'then'}:
            raise ValueError(f'what a step {what} is given by its name and its sha256')
        out.append({key: plain(value) if key in ('fingerprint', 'of')
                    else bool(value) if key in ('inherited', 'predicted') else _text(value)
                    for key, value in entry.items() if value is not None})
    return out


def _names_object(value: Any, name: str) -> bool:
    """Whether a parameter names an object: its name, on a line of its own
    or in a list (what `_renamed_param` follows)."""
    if isinstance(value, str):
        return any(name in (line, line.strip()) for line in value.split('\n'))
    return isinstance(value, list) and any(_names_object(each, name) for each in value)


def _now_called(entry: dict[str, Any], new: str) -> None:
    """Give an object a step lists its new name, and keep the one it had when
    the step ran (`then`): a step writes the names it reads in the comment of
    what it makes, which is content and stays as it was written."""
    then = entry.setdefault('then', entry['name'])
    entry['name'] = new
    if new == then:
        del entry['then']


def _as_it_ran(record: DerivationRecord, k: int) -> tuple[DerivationRecord, dict[str, str]]:
    """An open record to step `k` with its objects under the names they had
    when that step ran, and {name now: name then} of those that have another."""
    step = record._steps[k]
    called = {entry['name']: entry['then'] for entry in (
        *step['reads'], *step['produced'], *step.get('linked', ())) if 'then' in entry}
    if not called:
        return record, called
    stood = copy.copy(record)
    stood._steps = copy.deepcopy(record._steps[:k + 1])
    stood._acceptances, stood._history = copy.deepcopy(record._acceptances), []
    # through names nothing has, so two that swapped do not meet
    for i, name in enumerate(called):
        stood.rename_source(name, f'\0{i}')
    for i, then in enumerate(called.values()):
        stood.rename_source(f'\0{i}', then)
    return stood, called


def _quality_entries(entries: Iterable[Any], read: Mapping[str, str]) -> list[dict[str, Any]]:
    out = []
    for entry in entries:
        held = plain(entry)
        if isinstance(held, dict) and held.get('findings'):
            # read back as it will be listed, so one that cannot be is refused here
            held['findings'] = [
                SpecifyFinding.from_dict(each).read_together(read.values()).as_dict()
                for each in held['findings']]
        if not isinstance(held, dict) or held.get('record') not in read:
            raise ValueError('a quality entry is a mapping that names, as its `record`, an object '
                             'the step read')
        for key in ('share_used', 'share_valid'):
            share = held.get(key)
            if share is not None and (isinstance(share, bool) or not isinstance(share, (int, float))
                                      or not 0.0 <= share <= 1.0):
                raise ValueError(f'{key} is a share from 0 to 1, not {share!r}')
        out.append(held)
    return out


def _preset_entries(entries: Iterable[Any]) -> list[dict[str, Any]]:
    out = []
    for entry in entries:
        held = plain(entry)
        if not isinstance(held, dict) or not set(held) <= {'name', 'reference', 'sets'} \
                or not str(held.get('name') or '').strip() \
                or not isinstance(held.get('reference'), str) \
                or not isinstance(held.get('sets', {}), dict):
            raise ValueError('a preset is a mapping of its `name`, its `reference` (blank for one '
                             'with no published source) and what it `sets`')
        out.append(held)
    return out


def next_revision(revision: str | None) -> str:
    """The revision after `revision`: A after None, B after A, AA after Z."""
    if not revision:
        return 'A'
    letters = [ord(letter) - ord('A') for letter in revision]
    if not all(0 <= letter < 26 for letter in letters):
        raise ValueError(f'a revision is capital letters, not {revision!r}')
    at = len(letters) - 1
    while at >= 0 and letters[at] == 25:
        letters[at] = 0
        at -= 1
    if at < 0:
        letters.insert(0, 0)
    else:
        letters[at] += 1
    return ''.join(chr(letter + ord('A')) for letter in letters)


def _renamed_param(value: Any, old: str, new: str) -> Any:
    """A parameter that names objects, with one renamed: a name, names on
    lines of their own, or a list of names and (name, record) pairs."""
    if isinstance(value, str):
        return '\n'.join(new if line.strip() == old else line for line in value.split('\n'))
    if isinstance(value, list):
        return [_renamed_param(each, old, new) for each in value]
    return value


def _renamed_event(line: str, old: str, new: str, known: Collection[str]) -> str:
    """A line that names an event or a channel of a record, 'name event 1,
    channel' or 'name, channel', with the record renamed; one of a longer
    name in `known` is left."""
    said = line.strip()
    of = max((name for name in {old, *known} if said == name
              or said.startswith((f'{name} event ', f'{name}, '))), key=len, default=None)
    return new + said[len(old):] if of == old else line


def line_names(line: str, name: str, known: Collection[str]) -> bool:
    """Whether a line that names an event or a channel of a record, as `_renamed_event` reads it,
    names this record."""
    return _renamed_event(line, name, '\0', known).startswith('\0')


def _renamed_text(said: str, old: str, new: str, known: Collection[str]) -> str:
    """Words that name an object, with it renamed: `old` where it stands
    whole, and not where it is part of a longer name in `known`."""
    return _names(name for name in {old, *known} if old in name).sub(
        lambda found: new if found.group() == old else found.group(), said)


def _names(names: Iterable[str]) -> re.Pattern[str]:
    """Any of these names in words, where it stands whole, the longest first."""
    held = sorted(filter(None, names), key=len, reverse=True)
    return re.compile(r'(?<!\w)(?:' + '|'.join(map(re.escape, held)) + r')(?!\w)' if held
                      else r'(?!)')


def named_content(objects: Mapping[str, Any], finding: str) -> list[str]:
    """The hashes of the objects a finding names in its words, as they are
    now."""
    return sorted({content_hash(objects[name]) for name in _names(objects).findall(finding)})


def _changed_outside(objects: Mapping[str, Any], record: DerivationRecord
                     ) -> list[tuple[str, int, int, str, str]]:
    """(object, step that made it, step that read it, hash read, finding) of
    each object a step read that was not what the derivation had last made
    under that name. What was read is in what came of it, so no later step
    takes this back, and it is told by content: the name may be the same.

    An operation's product is what the derivation made; a change recorded by
    hand is told here once a step reads what it left, in this derivation or
    in another that reads its product."""
    out: dict[tuple[str, Any, str], tuple[str, int, int, str, str]] = {}

    def told(name: str, k: int, j: int, sha256: str, of: str = '') -> None:
        out.setdefault((name, (of, k), sha256), (name, k, j, sha256, _of(
            'changed_outside',
            f'{name} was changed outside the derivation after step {k + 1}{of} made it, and '
            f'step {j + 1} read it so ({sha256[:8]})', name, k + 1, of, j + 1, sha256)))

    left: dict[str, tuple[int, str]] = {}
    before = record._gone()                 # what a step gave before it was done again
    for j, step in enumerate(record.steps):
        made = {entry['name'] for entry in step['produced']}
        for entry in step['reads']:
            name, sha256 = entry['name'], entry['sha256']
            if name in left and left[name][1] != sha256 and (name, sha256) not in before \
                    and not (step.get('by_hand') and name in made):
                told(name, left[name][0], j, sha256)
        for entry in step['produced']:
            if not (step.get('by_hand') and entry['name'] in left) \
                    or entry['name'] in marked_by_hand(step):
                left[entry['name']] = j, entry['sha256']
    # one another derivation made, read here as a hand left it there
    for called, other in objects.items():
        if other is record or not isinstance(other, DerivationRecord):
            continue
        theirs: dict[str, tuple[int, str]] = {}
        by_hand: dict[str, tuple[int, str]] = {}
        for k, step in enumerate(other.steps):
            for entry in step['produced']:
                if not step.get('by_hand') or entry['name'] in marked_by_hand(step):
                    theirs[entry['name']] = k, entry['sha256']
                elif entry['name'] in theirs \
                        and theirs[entry['name']][1] != entry['sha256']:
                    by_hand[entry['sha256']] = theirs[entry['name']]
        for sha256 in [held for _k, held in theirs.values()]:
            by_hand.pop(sha256, None)
        for j, step in enumerate(record.steps):
            for entry in step['reads']:
                if entry['sha256'] in by_hand and entry['name'] not in left:
                    told(entry['name'], by_hand[entry['sha256']][0], j, entry['sha256'],
                         f' of {called}')
    return list(out.values())


def _read_changed(steps: Sequence[Mapping[str, Any]], finding: str) -> set[str]:
    """The hash of what a finding of `_changed_outside` was read as; empty
    for any other finding."""
    return {entry['sha256'] for step in steps for entry in step['reads']
            if finding.startswith(f'{entry["name"]} was changed outside the derivation ')
            and finding.endswith(f'({entry["sha256"][:8]})')}


def _finding_name(step: Mapping[str, Any], found: SpecifyFinding) -> str:
    """What a finding a step recorded is accepted by."""
    from .screen_record import named

    return (named(found, found.record_name)
            if step['operation'] == 'project.reduce_data' else found.name)


def _content_of(step: Mapping[str, Any], record: str, finding: str) -> tuple[str, ...]:
    """The hashes a finding of a step is of: what the step read that it names,
    else the record it was found in."""
    reads = {entry['name']: entry['sha256'] for entry in step['reads']}
    said = _names(reads).findall(finding) or [record]
    return tuple(sorted({reads[name] for name in said}))


def _found_in(step: Mapping[str, Any]) -> Iterable[tuple[str, tuple[str, ...]]]:
    """(name, hashes) of each finding a step recorded."""
    for entry in step.get('quality', ()):
        for held in entry.get('findings') or ():
            name = _finding_name(step, SpecifyFinding.from_dict(
                {**held, 'record_name': held.get('record_name') or entry['record']}))
            yield name, _content_of(step, entry['record'], name)


def accepts(acceptance: Mapping[str, Any], finding: str, content: Iterable[str]) -> bool:
    """Whether an acceptance is of this finding, by its key, which no wording
    is in (`FindingName`), and by the hashes of what it was found in. One
    without a key is of the words it has: it was recorded before there were
    keys, or its finding has none that tells it from another. One that keeps
    no hashes is of a finding that has a digest of what it is about."""
    key, held = getattr(finding, 'key', ''), acceptance.get('key', '')
    same = key == held if key and held else (
        acceptance['finding'] in (finding, getattr(finding, 'former', '') or finding))
    return same and ('of' not in acceptance or set(content) <= set(acceptance['of']))


def one_finding(one: Mapping[str, Any], other: Mapping[str, Any]) -> bool:
    """Whether two acceptances are of one finding, by its key or, for one without, its words."""
    return one['finding'] == other['finding'] or (
        bool(one.get('key')) and one.get('key') == other.get('key'))


def _of(kind: str, words: str, *facts: Any) -> FindingName:
    """The name of a finding of the record itself: its words, and its key of the facts it is about,
    which are the names, the hashes, the steps and the values it was worded from."""
    return FindingName(words, key_of(kind, *facts))


def _told_apart(found: Sequence[OpenFinding]) -> list[OpenFinding]:
    """These findings, without the key where two that differ share it: a step recorded before
    findings kept their facts can hold two that only their words tell apart, and accepting one
    must not accept the other."""
    said: dict[str, set[str]] = {}
    for each in found:
        said.setdefault(getattr(each.finding, 'key', ''), set()).add(each.finding)
    return [each if len(said[getattr(each.finding, 'key', '')]) == 1 else
            each._replace(finding=str(each.finding)) for each in found]


def _renamed_quality(entry: dict[str, Any], old: str, new: str, known: Collection[str]
                     ) -> dict[str, str]:
    """Follow a rename through what a step's quality entry says of its
    record, in place; {name: name now} of its findings, which are accepted by
    name."""
    from .screen_record import named

    def follow(said: str) -> str:
        return _renamed_text(said, old, new, known)

    def follow_all(facts: Any) -> Any:
        if isinstance(facts, Mapping):
            return {name: follow_all(each) for name, each in facts.items()}
        if isinstance(facts, list):
            return [follow_all(each) for each in facts]
        return follow(facts) if isinstance(facts, str) else facts

    out = {}
    for k, held in enumerate(entry.get('findings') or ()):
        found = SpecifyFinding.from_dict(
            {**held, 'record_name': held.get('record_name') or entry['record']})
        moved = {**held, 'record_name': follow(held.get('record_name', '')),
                 'effect': follow(held.get('effect', ''))}
        if (held.get('details') or {}).get('facts'):
            moved['details'] = {**held['details'], 'facts': follow_all(held['details']['facts'])}
        if (held.get('details') or {}).get('sheet'):
            moved['details'] = {**moved['details'], 'sheet': follow(held['details']['sheet'])}
        after = SpecifyFinding.from_dict(
            {**moved, 'record_name': moved['record_name'] or follow(entry['record'])})
        entry['findings'][k] = moved
        out[found.name] = after.name
        out[named(found, found.record_name)] = named(after, after.record_name)
        out[found.key] = after.key
    for key in ('left_out', 'used'):
        if isinstance(entry.get(key), list):
            entry[key] = [follow(each) if isinstance(each, str) else each for each in entry[key]]
    for each in entry.get('covers') or ():
        each['of'], each['condition'] = follow(each['of']), follow(each['condition'])
    return out


def _rename_in(step: dict[str, Any], old: str, new: str, known: Collection[str]) -> None:
    """Have a step read, make and say `new` where it did `old`, in place; what its quality says
    in words is `_renamed_quality`'s."""
    for entry in (*step['reads'], *step['produced']):
        if old in entry.get('of', ()):
            entry['of'] = [new if each == old else each for each in entry['of']]
        if entry['name'] == old:
            _now_called(entry, new)
            for held in entry.get('param', '').split('\n'):
                if held in step['params']:
                    step['params'][held] = _renamed_param(step['params'][held], old, new)
            for held in STATED_BY_NAME:
                if isinstance(step['params'].get(held), str):
                    step['params'][held] = '\n'.join(
                        new + line.strip()[len(old):]
                        if line.strip()[len(old):].lstrip().startswith(':')
                        and line.strip().startswith(old) else line
                        for line in step['params'][held].split('\n'))
            for held in STATED_BY_EVENT:
                if isinstance(step['params'].get(held), str):
                    step['params'][held] = '\n'.join(
                        _renamed_event(line, old, new, known)
                        for line in step['params'][held].split('\n'))
    for entry in step.get('linked', ()):
        if entry['name'] == old:
            _now_called(entry, new)
    for entry in step.get('quality', ()):
        if entry['record'] == old:
            entry['record'] = new
    used = step.get('environment', {}).get('sources', {})
    if old in used:
        used[new] = used.pop(old)
    listed = step.get('environment', {}).get('listed')
    if listed and old in listed:
        step['environment']['listed'] = [new if each == old else each for each in listed]


def _form() -> dict[str, Any]:
    """The form of a record in a file (`io.strict_json.of_form`)."""
    from ..io.strict_json import ANY, COUNT, FLAG, NUMBER, TEXT, Maybe

    group = {'*': ANY}
    named = {'name': TEXT, 'sha256': TEXT}
    finding = {'kind': TEXT, 'record?': COUNT, 'channel?': Maybe(COUNT), 'times?': [[NUMBER]],
               'bands?': [[NUMBER]], 'measured?': Maybe(NUMBER), 'limit?': Maybe(NUMBER),
               'actions?': [TEXT], 'person_only?': FLAG, 'details?': group,
               **{f'{name}?': TEXT for name in (
                   'record_name', 'channel_name', 'unit', 'measure', 'effect', 'default_action',
                   'severity')}}
    step = {'stage': TEXT, 'operation': TEXT, 'params': group, 'chosen': {'*': {'by': TEXT}},
            'reads': [named], 'produced': [named], 'note?': TEXT, 'references?': [TEXT],
            'at?': TEXT, 'software?': TEXT, 'environment?': Maybe(group),
            'quality?': [{'record': TEXT, 'findings?': Maybe([finding])}],
            'presets?': [group], 'by_hand?': FLAG, 'recorded_by?': Maybe({'by': TEXT}),
            'linked?': Maybe([named])}
    acceptance = {'finding': TEXT, 'by': TEXT, 'text': TEXT, 'at': TEXT, 'of?': [TEXT],
                  'carried_from?': Maybe(TEXT), 'key?': TEXT}
    undone = {'what': TEXT, 'by': {'by': TEXT}, 'at': TEXT, 'number?': COUNT, 'step?': step,
              'instead?': [[TEXT]], 'place?': COUNT, 'count?': COUNT, 'back?': COUNT,
              'act?': COUNT, 'order?': [COUNT], 'acceptance?': acceptance, 'text?': TEXT}
    line = {'text': TEXT, 'known_difference': FLAG, 'by': {'by': TEXT}, 'at': TEXT,
            'carried_from?': TEXT}
    undone['line?'] = line
    return {'environment?': TEXT, 'event?': TEXT, 'event_held?': Maybe(group),
            'revision?': Maybe(TEXT), 'supersedes?': Maybe(group),
            'specification?': Maybe(named), 'issued?': Maybe({'by': TEXT, 'at': TEXT, 'at_station?': TEXT}),
            'created?': TEXT, 'software?': TEXT, 'steps?': [step],
            'acceptances?': [acceptance], 'history?': [undone], 'sheet_lines?': [line]}


#: the hashes of records read last (`DerivationRecord.sha256`). This project's own
_RECORD_HASHES = Remembered(2048)


class DerivationRecord:
    """The steps that made a specification, and who chose what.

    Parameters
    ----------
    environment : str, optional
        The `Environment` it derives for, by its name in the project.
    event : str, optional
        The event of it.

    Attributes
    ----------
    environment, event : str
        As given.
    event_held : dict or None
        The event as the environment held it when the record was issued, its
        duration, occurrences and sources, so a later edit of the
        environment does not change what the record says.
    revision : str or None
        None until issued.
    supersedes : dict or None
        For a revision after the first, the `specification`, `revision`
        and `sha256` of the record it was started from, and, where that
        record was not as issued, `intact`, `found` and `revised_by`
        (`revise`).
    specification : dict or None
        The `name` and `sha256` of the specification issued.
    issued : dict or None
        `by` and `at`, and `at_station` where the person at the station gave
        another name than `by`.
    created : str
        When it was started, in UTC.
    software : str
        The Hertzforge version it was started with; each step has its own.
    aliases : dict
        What a frozen record's objects are called now, by the name
        recorded. Not part of the record: a rename in the project leaves
        its hash alone.
    event_names : dict of str to str
        The same of the events of its environment that it names.
    """

    _MEMBERS = ('environment', 'event', 'event_held', 'revision', 'supersedes',
                'specification', 'issued', 'created', 'software')

    def __init__(self, environment: str = '', event: str = '') -> None:
        self.environment: str = _text(environment)
        self.event: str = _text(event)
        self.event_held: dict[str, Any] | None = None
        self.revision: str | None = None
        self.supersedes: dict[str, Any] | None = None
        self.specification: dict[str, Any] | None = None
        self.issued: dict[str, Any] | None = None
        self.created: str = now()
        self.software: str = software()
        self.aliases: dict[str, str] = {}
        self.event_names: dict[str, str] = {}
        self._steps: list[dict[str, Any]] = []
        self._acceptances: list[dict[str, Any]] = []
        self._history: list[dict[str, Any]] = []
        self._sheet_lines: list[dict[str, Any]] = []
        self._seal: str | None = None
        #: how it came by import (`core.brought_in`), not part of what it says; None for one made here
        self.brought: dict[str, Any] | None = None
        # which derivation this is while it is open, kept by its copies and never written: two
        # begun in one second under one name are two (`asked_for`)
        self._mark: str = uuid.uuid4().hex

    # ---- reading -----------------------------------------------------------

    @property
    def steps(self) -> list[dict[str, Any]]:
        """The steps, in order, as copies: each with `stage`, `operation`,
        `params`, `chosen` (param to who chose it), `reads`, `produced`,
        `note`, `references`, `at` and `software`, and, where it was given
        them, `quality`, `presets`, `environment`, `by_hand` and
        `recorded_by` (`append_step`)."""
        return lazy_copy(self._steps)

    @property
    def acceptances(self) -> list[dict[str, Any]]:
        """What was accepted, as copies: each with `finding`, `by`, `text`,
        `at` and, for one of a certain content, `of`, its hashes, with
        `carried_from`, the revision it was given in, where that is an
        earlier one. One an import brought is not among them while it waits
        for a person to confirm it (`core.brought_in`)."""
        return lazy_copy(standing(self, self._acceptances))

    @property
    def sheet_lines(self) -> list[dict[str, Any]]:
        """The lines a person or an agent added to the sheet's Assumptions and Known Differences
        (`add_sheet_line`), oldest first, as copies: each with `text`, `known_difference`, `by`
        (who, as a choice has it), `at` and, for one of an earlier revision, `carried_from`."""
        return lazy_copy(self._sheet_lines)

    @property
    def history(self) -> list[dict[str, Any]]:
        """What stood in the record and does not any more, oldest first, as
        copies. Each has `what`, one of `UNDONE`, `by` and `at`; a step that
        was taken out or done again has `step`, as it was, its `number` then,
        from 1, and `instead`, what each of its products was replaced with:
        [name, hash, name, hash]. One done again has the `place` the new one
        took, the `count` of steps there were then and, where steps that rest
        on it were moved after it, their `order`: where each stood before,
        from 1. The entries of one act have the first of them as `act`
        (`as_one_act`). One undone has in `back` the entry, from 1, that was
        taken back, and no `step` where that one was only taken out. An
        acceptance withdrawn has `acceptance`
        and the `text` of why, and a line taken back off the sheet's list `line`."""
        return lazy_copy(self._history)

    @property
    def frozen(self) -> bool:
        """Whether it was issued, and so can no longer change."""
        return self._seal is not None

    @property
    def seal(self) -> str | None:
        """The SHA-256 it was issued with; None for an open record."""
        return self._seal

    @property
    def sha256(self) -> str:
        """The SHA-256 of the record's canonical JSON as it is now."""
        held = self._held()
        return _RECORD_HASHES.of(held, lambda: digest(held))

    @property
    def intact(self) -> bool:
        """Whether an issued record is still what was issued: its hash is
        the one taken then. True for an open one. It shows a change, and
        does not prove who issued the record."""
        return self._seal is None or self._seal == self.sha256

    def as_dict(self) -> dict[str, Any]:
        """The record as plain data: what its hash is taken over."""
        return copy.deepcopy(self._held())

    def _held(self) -> dict[str, Any]:
        """`as_dict`, not copied: to read and not to change."""
        return {'schema': SCHEMA, **{name: getattr(self, name) for name in self._MEMBERS},
                'steps': self._steps, 'acceptances': self._acceptances,
                # said only where there is some, so a record without hashes as it did
                **({'history': self._history} if self._history else {}),
                **({'sheet_lines': self._sheet_lines} if self._sheet_lines else {})}

    def to_json(self) -> str:
        """The record's canonical JSON (`from_json` reads it)."""
        return canonical(self.as_dict()).decode('utf-8')

    @classmethod
    def from_json(cls, written: str | bytes, seal: str | None = None) -> DerivationRecord:
        """A record from its JSON.

        Parameters
        ----------
        written : str or bytes
            What `to_json` gives.
        seal : str, optional
            The SHA-256 it was issued with. An issued record read without
            one is sealed with the hash it has, so nothing can be said of a
            change made before; `intact` compares the two otherwise.

        Returns
        -------
        DerivationRecord
            Frozen when it was issued.
        """
        from ..io.strict_json import of_form, parsed

        held = parsed(written, 'the derivation')
        if not isinstance(held, dict) or held.get('schema') != SCHEMA:
            said = held.get('schema') if isinstance(held, dict) else None
            raise ValueError(f'this is not a {SCHEMA} record'
                             + (f'; it says {said!r}' if said else ''))
        try:
            of_form(held, _form())
        except ValueError as error:
            raise ValueError(f'the derivation cannot be taken: {error}') from None
        if any('stands' in each or 'steps' in each or each['what'] == 'done_again'
               and not {'place', 'count'} <= set(each) for each in held.get('history', ())):
            # which step was done last, and what stood before it, is not told from these alike
            raise ValueError('the derivation was written by a development build of Hertzforge, '
                             'between two forms of its history, and cannot be opened by this one')
        out = cls()
        for name in cls._MEMBERS:
            setattr(out, name, held.get(name))
        out._steps = list(held.get('steps', ()))
        out._acceptances = list(held.get('acceptances', ()))
        out._history = list(held.get('history', ()))
        out._sheet_lines = list(held.get('sheet_lines', ()))
        if out.issued is not None:
            out._seal = out.sha256 if seal is None else seal
        return out

    def unapproved(self) -> list[tuple[int, str]]:
        """(step, param) of every value an agent chose that no person has
        approved and that no signed policy is the basis of, steps from 0;
        `WHOLE_STEP` for the param of a step an agent recorded and chose no
        value of."""
        out = []
        for k, step in enumerate(self._steps):
            by_agent = [name for name, chosen in step['chosen'].items()
                        if chosen['by'] == 'agent']
            out += [(k, name) for name in by_agent
                    if not (step['chosen'][name].get('approved_by') and not waits(self)
                            or step['chosen'][name].get('policy'))]
            if not by_agent and _agent_s(step) and (
                    waits(self) or not step['recorded_by'].get('approved_by')):
                out.append((k, WHOLE_STEP))
        return out

    def names(self) -> list[str]:
        """Every object a step read or produced, by the name recorded."""
        return list(dict.fromkeys(entry['name'] for step in self._steps
                                  for entry in (*step['reads'], *step['produced'])))

    def names_together(self) -> list[list[str]]:
        """The objects it names, as they are called now, which have to stay
        as many as they are."""
        return [[self.aliases.get(name, name) for name in
                 dict.fromkeys([*self.names(), *self._linked()])]]

    def _linked(self) -> list[str]:
        """The objects its steps could look up, by the name recorded."""
        return [entry['name'] for step in self._steps for entry in step.get('linked', ())]

    def rests_on(self) -> set[str]:
        """Every object it is of, by the name each has now: its environment, its
        specification, and what each step read, made or could look up."""
        names = {entry['name'] for step in self._steps
                 for entry in (*step['reads'], *step['produced'], *step.get('linked', ()))}
        names |= {self.environment}
        if self.specification is not None:
            names.add(self.specification['name'])
        return {self.aliases.get(name, name) for name in names}

    def inputs(self) -> dict[str, str]:
        """{name: hash} of what the derivation starts from: every object a
        step read that no step before it produced."""
        made: set[str] = set()
        out: dict[str, str] = {}
        for step in self._steps:
            for entry in step['reads']:
                if entry['name'] not in made:
                    out.setdefault(entry['name'], entry['sha256'])
            made |= {entry['name'] for entry in step['produced']}
        return out

    def fingerprint(self, name: str, sha256: str) -> dict[str, Any] | None:
        """The fingerprint recorded of the object of that name and hash; None
        when the record has none."""
        return copy.deepcopy(self._fingerprint(name, sha256))

    def _fingerprint(self, name: str, sha256: str) -> dict[str, Any] | None:
        """`fingerprint`, not copied: to read and not to change."""
        return next((entry['fingerprint'] for step in self._steps
                     for entry in (*step['reads'], *step['produced'])
                     if entry['name'] == name and entry['sha256'] == sha256
                     and entry.get('fingerprint')), None)

    def sines_with(self, name: str) -> list[dict[str, str]]:
        """The sine specifications that go with what a step made under
        `name`, by the name and hash recorded: those its own step made
        beside it, or else read, or else those of the specifications that
        step read. A spectrum is no specification: tones taken off it are
        nothing's until a step lays them back. A step that takes tones and
        was given none has none. More than one when what it was made from
        has different ones."""
        def fields(entry: Mapping[str, Any]) -> Mapping[str, Any]:
            return (self._fingerprint(entry['name'], entry['sha256']) or {}).get('fields', {})

        def sines(entries: Iterable[Mapping[str, Any]]) -> list[dict[str, str]]:
            return [{'name': each['name'], 'sha256': each['sha256']} for each in entries
                    if any(place.startswith('sine_specification') for place in fields(each))]

        def of(wanted: str, before: int) -> list[dict[str, str]]:
            k = _made_by(self._steps, before, wanted)
            if k is None:
                return []
            step = self._steps[k]
            if wanted in {each['name'] for each in sines(step['produced'])}:
                return []                           # a sine specification itself
            found = sines(step['produced']) or sines(step['reads'])
            if not found and 'tones' not in step['params']:
                found = [each for entry in step['reads'] if fields(entry).get(
                    'data@data_class', {}).get('text') == 'Specification'
                    for each in of(entry['name'], k)]
            return list({(each['name'], each['sha256']): each for each in found}.values())

        return of(name, len(self._steps))

    def current_inputs(self, objects: Mapping[str, Any]) -> dict[str, str | None]:
        """{name: hash} of `inputs` as `objects` (a project) holds them now;
        None for one that is gone."""
        out: dict[str, str | None] = {}
        for name in self.inputs():
            obj = objects.get(self.aliases.get(name, name))
            out[name] = None if obj is None else content_hash(obj)
        return out

    def changed_in_place(self, hashes: Mapping[str, str | None]) -> dict[str, int]:
        """{name: step} of the inputs that are now, by `hashes`
        (`current_inputs`), as the derivation's own last step to make each
        left it, and not as they were first read: the project is as the
        derivation left it, and what it started from is not there."""
        made = {entry['name']: (k, entry['sha256']) for k, step in enumerate(self._steps)
                if not step.get('by_hand') for entry in step['produced']}
        return {name: made[name][0] for name, sha256 in self.inputs().items()
                if name in made and hashes.get(name) == made[name][1] != sha256}

    def invalidated(self, hashes: Mapping[str, str | None],
                    also: Collection[int] = ()) -> list[int]:
        """The steps, from 0, a changed input reaches: each that read an
        object whose hash in `hashes` (by the name recorded; None for one
        that is gone) is not the one recorded, and each that read what such
        a step produced. An object `hashes` leaves out is unchanged. The
        steps `also` counts are reached whatever they read."""
        dirty: set[str] = set()
        clean: set[str] = set()
        out = []
        for k, step in enumerate(self._steps):
            reached = k in also or any(
                entry['name'] in dirty
                or (entry['name'] not in clean and entry['name'] in hashes
                    and hashes[entry['name']] != entry['sha256'])
                for entry in step['reads'])
            made = {entry['name'] for entry in step['produced']}
            if reached:
                out.append(k)
                dirty |= made
                clean -= made
            elif not step.get('by_hand'):        # which makes nothing good again
                clean |= made
                dirty -= made
        return out

    # ---- writing -----------------------------------------------------------

    def _open(self) -> None:
        if self.frozen:
            raise ValueError(f'revision {self.revision} was issued and does not change; '
                             'start the next revision from it')

    def append_step(self, stage: str, operation: str, params: Mapping[str, Any],
                    chosen: Mapping[str, Any], reads: Iterable[Any] = (),
                    produced: Iterable[Any] = (), note: str = '',
                    references: Iterable[str] = (), quality: Iterable[Any] = (),
                    presets: Iterable[Any] = (),
                    environment: Mapping[str, Any] | None = None,
                    linked: Iterable[Any] | None = None, by_hand: bool = False,
                    recorded_by: Any = None) -> int:
        """Add a step.

        Parameters
        ----------
        stage : str
            One of `STAGES`. Any order: a derivation goes back as well.
        operation : str
            The operation's name. No list of names is kept here.
        params : mapping
            Its parameters, which JSON can hold.
        chosen : mapping
            For every parameter, who chose its value: one of `CHOOSERS`, or
            what `choice` gives. A parameter left out is refused.
        reads, produced : iterable
            The objects it read and made: (name, sha256) pairs, or mappings
            of `name`, `sha256` and, for one read, `param`, the parameter
            that names it (found among `params` when left out; on lines of
            their own when several do), `label`, its measured-or-simulated label,
            `class`, `inherited` and `predicted`, what the environment says
            of it as a source, each left out where that is not known, `role`,
            what it is where it is no source of the event (`ROLES`, by its
            param), and
            `fingerprint`, what `core.fingerprint.take` gives of it, without
            which a replay compares by hash alone. One the record has
            already, of the same name and hash, is not kept twice.
        note : str, optional
            What a reader should know of the step.
        references : iterable of str, optional
            The standards and papers the step rests on, each with the
            edition read.
        quality : iterable of mapping, optional
            What the records it read were worth to it, a mapping for each
            channel or group of them: `record`, the object read, and any of
            `channels`, `share_used` and `share_valid` (from 0 to 1, of the
            time analyzed), `frames`, `frames_unmasked`,
            `equivalent_frames`, `repairs` (a mapping each: `kind`,
            `channel`, `samples` and whatever else says what was changed),
            `bands_not_valid` ({channel: [[low, high], ...]} in Hz),
            `notes` and `findings` (a mapping each, as
            `core.specify_findings.SpecifyFinding.as_dict` gives it; one
            that blocks an issue waits for a person until it is accepted by
            its name, `open_findings`). Anything else in one is kept, and a
            report prints it by its key.
        presets : iterable of mapping, optional
            The named presets it used, a mapping each: `name`, `reference`
            (what it was read from, or blank for one with no published
            source) and `sets`, the parameters it set.
        environment : mapping, optional
            What it used of the environment, by hash, as
            `core.environment.Environment.used` gives it.
        linked : iterable, optional
            The objects it could look up from those it read without being
            told of them (`Project.reached_from`), each by its name and
            hash. Left out, the record does not say.
        by_hand : bool, default False
            Whether somebody wrote the step down for work no operation
            recorded itself. It stands in for no operation's own step: what
            one of those found, or left behind, is open until it is run
            again or a person accepts it.
        recorded_by : str or mapping, optional
            Who recorded it, or ran the operation, as `chosen` says who chose
            a value. An agent's step waits for a person's approval even where
            the agent chose no value of it (`unapproved`).

        Returns
        -------
        int
            The step's number, from 0.
        """
        self._open()
        if stage not in STAGES:
            raise ValueError(f'a stage is one of {", ".join(STAGES)}, not {stage!r}')
        if not str(operation or '').strip():
            raise Needs('a step names its operation', 'operation')
        if by_hand and recorded_by is None:
            raise ValueError('a step recorded by hand says who recorded it')
        held = plain(params)
        missing = [name for name in held if name not in chosen]
        if missing:
            raise ValueError(f'who chose {", ".join(missing)}? every parameter says')
        extra = [name for name in chosen if name not in held]
        if extra:
            raise ValueError(f'{operation} was given no parameter {", ".join(extra)}')
        entries = {'reads': _object_entries(reads, 'read'),
                   'produced': _object_entries(produced, 'produced')}
        for entry in (*entries['reads'], *entries['produced']):
            if self._fingerprint(entry['name'], entry['sha256']) is not None:
                entry.pop('fingerprint', None)
        for entry in entries['reads']:
            named = [param for param, value in held.items()
                     if _names_object(value, entry['name'])]
            if named:
                entry.setdefault('param', '\n'.join(named))
            if entry.get('param') in ROLES:
                entry['role'] = ROLES[entry['param']]
        used = None if environment is None else {
            'event': _text(environment['event']),
            'sources': {_text(name): _text(sha256)
                        for name, sha256 in environment.get('sources', {}).items()},
            **({'listed': [_text(name) for name in environment['listed']]}
               if 'listed' in environment else {})}
        # only in a step that has them: a record without says nothing of either
        said = {'quality': _quality_entries(quality, {each['name']: each['sha256']
                                                     for each in entries['reads']}),
                'presets': _preset_entries(presets)}
        self._steps.append({
            'stage': stage, 'operation': _text(operation), 'params': held,
            'chosen': {name: checked_choice(chosen[name]) for name in held}, **entries,
            'note': _text(note or ''), 'references': [_text(each) for each in references],
            **{key: value for key, value in said.items() if value},
            **({} if environment is None else {'environment': used}),
            **({} if linked is None else {'linked': _object_entries(linked, 'looks up')}),
            **({'by_hand': True} if by_hand else {}),
            **({} if recorded_by is None else {'recorded_by': checked_choice(recorded_by)}),
            'at': now(), 'software': software()})
        return len(self._steps) - 1

    def replace_step(self, number: int, by: Any) -> int:
        """Have the last step stand in place of step `number`, which it did
        again: that one goes to the `history`, and the new one takes its
        place, or the first after what it read was made. A step that read
        what the old one made reads what the new one made where the two hold
        the same, and comes after it; where they differ it is stale
        (`what_stands`).

        Parameters
        ----------
        number : int
            The step done again, from 0.
        by : str or mapping
            Who did it again, as `append_step` takes who chose a value.

        Returns
        -------
        int
            Where the new step stands, from 0.
        """
        self._open()
        if not 0 <= number < len(self._steps) - 1:
            raise ValueError(f'the record has no step {number + 1} before its last to replace')
        made, old = self._steps.pop(), self._steps.pop(number)
        after = [k for k, step in enumerate(self._steps) for entry in step['produced']
                 if entry['name'] in {each['name'] for each in made['reads']}
                 and any(each['name'] == entry['name'] and each['sha256'] == entry['sha256']
                         for each in made['reads'])]
        at = max([number, *(k + 1 for k in after)])
        self._steps.insert(at, made)
        self._history.append({
            'what': 'done_again', 'number': number + 1, 'by': checked_choice(by), 'at': now(),
            'step': old, 'instead': _instead(old, made, self.replaced)})
        self._follow(self._history[-1]['instead'])
        order = self._after(at, number, old)
        if order is not None:
            self._steps = [self._steps[k] for k in order]
            at = order.index(at)
            self._history[-1]['order'] = [k + 1 for k in order]
        # the place it took and how many steps there were say later in what order the steps were
        # done (`before_last`): a time is to the second
        self._history[-1].update(place=at + 1, count=len(self._steps))
        self._keep_fingerprints()
        return at

    def _keep_fingerprints(self) -> None:
        """Have the first step of each object hold its fingerprint and no other (`append_step`), when
        steps have come, gone or moved: the step that had it may be the one that went, and is then
        in the history."""
        of: dict[str, dict[str, Any]] = {}
        for step in (*(each['step'] for each in self._history if 'step' in each), *self._steps):
            for entry in (*step['reads'], *step['produced']):
                if entry.get('fingerprint'):        # by what it holds, whatever it was called
                    of[entry['sha256']] = entry['fingerprint']
        held = set()
        for step in self._steps:
            for entry in (*step['reads'], *step['produced']):
                what = entry['name'], entry['sha256']
                entry.pop('fingerprint', None)
                if what not in held and entry['sha256'] in of:
                    entry['fingerprint'] = copy.deepcopy(of[entry['sha256']])
                held.add(what)

    def _follow(self, instead: Iterable[Sequence[str]]) -> None:
        """Have every step that read a product read the one in its place, where that has another
        name and holds the same: a thing is what it holds and how it was made, not what it is
        called. One that changes it where it stands is left, and is stale."""
        gone = self._gone()
        for old, was, new, now_is in instead:
            if old == new or was != now_is or (old, was) not in gone:
                continue
            known, said = {*self.names(), *self._linked(), self.environment, old}, {}
            for step in self._steps:
                if any(entry['name'] == old for entry in step['produced']) or not any(
                        (entry['name'], entry['sha256']) == (old, was) for entry in step['reads']):
                    continue
                for entry in step.get('quality', ()):
                    said |= _renamed_quality(entry, old, new, known)
                _rename_in(step, old, new, known)
            for each in self._acceptances:
                for part in ('finding', 'key'):
                    if part in each:
                        each[part] = said.get(each[part], each[part])

    def _after(self, at: int, first: int, old: Mapping[str, Any]) -> list[int] | None:
        """The order in which the steps from `first` that rest on what step `at` made, or on what
        the one it did again (`old`) made and are to be done again from it, come after it, as
        places from 0; None where they do already, or where it rests on one of them or a step
        between makes over what one made."""
        made = {(entry['name'], entry['sha256'])
                for step in (self._steps[at], old) for entry in step['produced']}
        behind = _rests_on(self._steps[:at], [e['name'] for e in self._steps[at]['reads']])
        moved: list[int] = []
        theirs: set[str] = set()
        for k in range(first, at):
            step = self._steps[k]
            if any((entry['name'], entry['sha256']) in made or entry['name'] in theirs
                   for entry in step['reads']):
                moved.append(k)
                theirs |= {entry['name'] for entry in step['produced']}
        between = {entry['name'] for k in range(first, at) if k not in moved
                   for entry in self._steps[k]['produced']}
        if not moved or behind & set(moved) or between & theirs:
            return None
        return [*(k for k in range(at) if k not in moved), at, *moved,
                *range(at + 1, len(self._steps))]

    def as_one_act(self, start: int, one_press: bool = False) -> None:
        """Say that what the `history` holds from entry `start`, from 0, was
        one act of a person, which bringing a derivation up to date is
        however many steps it runs: it is undone as one (`put_back`).
        `one_press` is one press of another operation, which is undone a step
        at a time where it is not held as one any more (`apart`)."""
        self._open()
        if not 0 <= start < len(self._history):
            raise ValueError(f'the history has {len(self._history)} entries, and none from '
                             f'{start + 1}')
        for each in self._history[start:]:
            each['act'] = start
            if one_press:
                each['one_press'] = True

    def apart(self, start: int) -> None:
        """Have what one press did from entry `start` of the `history` be
        undone a step at a time again (`as_one_act`): each step can still be
        made again from the record, where nothing holds what there was."""
        self._open()
        for each in self._history[start:]:
            if each.get('act') == start:
                del each['act']
                each.pop('one_press', None)

    def before_last(self) -> BeforeLast:
        """The step done last, and what there was before it.

        Told from the places steps took and left (`history`) and not from what
        they made: two steps can leave an object alike, and a step done again
        stands before ones done earlier than it.

        Raises
        ------
        ValueError
            For a record with no step.
        """
        if not self._steps:
            raise ValueError('the record has no step')
        try:
            return self._before_last()
        except (IndexError, KeyError):
            raise ValueError('the history of the record does not agree with its steps, so it '
                             'does not say which was done last') from None

    def _before_last(self) -> BeforeLast:
        here: list[_Done] = []
        gone: dict[int, _Done] = {}                 # what stood where each entry says it did
        count = 0

        def appended(size: int) -> None:
            nonlocal count
            while len(here) < size:
                count += 1
                here.append(_Done(count, None))

        for j, each in enumerate(self._history):
            if 'number' not in each:
                continue
            at = each['number'] - 1
            back = each['back'] - 1 if 'back' in each else None
            if each['what'] == 'done_again':
                # the last there was then is the one that did it again
                appended(each.get('count', each['number']) + 1)
                made = here.pop()
                gone[j] = here.pop(at)
                place, order = each.get('place', each['number']) - 1, each.get('order')
                here.insert(place if order is None else order[place] - 1, _Done(made.when, j))
                if order is not None:
                    here[:] = [here[k - 1] for k in order]
            elif back is not None and self._history[back]['what'] != 'done_again':
                here.insert(at, gone[back])
            else:
                appended(each['number'])
                if back is not None:
                    here[:], at = _unordered(here, at, self._history[back].get('order'))
                gone[j] = here.pop(at)
                if back is not None:
                    here.insert(self._history[back]['number'] - 1, gone[back])
        appended(len(self._steps))
        last = max(range(len(here)), key=lambda k: here[k].when)
        again = here[last].again
        stood = [(done.when, self._steps[k]) for k, done in enumerate(here) if k != last]
        act = None
        if again is not None:
            stood.append((gone[again].when, self._history[again]['step']))
            # one act while nothing else was done to the steps since
            since = next(each for each in reversed(self._history) if 'number' in each)
            if 'act' in since and since['act'] == self._history[again].get('act'):
                act = since['act']
        left = {entry['name']: entry['sha256'] for _when, step in sorted(
            stood, key=lambda each: each[0]) for entry in step['produced']}
        return BeforeLast(last, again, left, act)

    def put_back(self, by: Any) -> None:
        """Have the step that the last one did again stand where it stood, as
        it was, or every step of the act that one was of (`as_one_act`), with
        those the act took out. The ones that did them again go to the
        `history`, which says in `back` which of its entries was taken back.

        Parameters
        ----------
        by : str or mapping
            Who does, as `append_step` takes who chose a value.
        """
        self._open()
        number, again, _left, act = self.before_last()
        if again is None:
            raise ValueError('the last step did none again')
        who, at = checked_choice(by), now()
        for j in [again] if act is None else reversed(
                [j for j in range(act, len(self._history)) if 'step' in self._history[j]]):
            was = self._history[j]
            old, place = copy.deepcopy(was['step']), was['number'] - 1
            if was['what'] != 'done_again':
                self._steps.insert(place, old)
                self._history.append({'what': 'undone', 'number': place + 1, 'by': who, 'at': at,
                                      'back': j + 1})
                continue
            stands = number if act is None else was['place'] - 1
            self._steps, stood = _unordered(self._steps, stands, was.get('order'))
            made = self._steps.pop(stood)
            self._steps.insert(place, old)
            instead = _instead(made, old, self.replaced)
            self._history.append({'what': 'undone', 'number': stands + 1, 'by': who, 'at': at,
                                  'step': made, 'instead': instead, 'back': j + 1})
            self._follow(instead)
        self._keep_fingerprints()

    def take_out(self, numbers: Iterable[int], by: Any, what: str = 'taken_out') -> None:
        """Take steps out of an open record. What was there is kept in the
        `history`, and a step that read what one of them made is stale.

        Parameters
        ----------
        numbers : iterable of int
            The steps, from 0.
        by : str or mapping
            Who takes them out, as `append_step` takes who chose a value.
        what : str, default 'taken_out'
            One of `UNDONE`.
        """
        self._open()
        numbers = sorted(set(numbers))
        if not numbers or numbers[0] < 0 or numbers[-1] >= len(self._steps):
            raise ValueError(f'the record has steps 1 to {len(self._steps)}')
        if what not in UNDONE:
            raise ValueError(f'a step is one of {", ".join(UNDONE)}, not {what!r}')
        who, at = checked_choice(by), now()
        for k in reversed(numbers):
            self._history.append({'what': what, 'number': k + 1, 'by': who, 'at': at,
                                  'step': self._steps.pop(k), 'instead': []})
        self._keep_fingerprints()

    def put_in_again(self, by: Any) -> None:
        """Have the step that was taken out last stand again where it stood,
        as it was. The `history` keeps that it was out, and says in `back`
        which of its entries was taken back.

        Parameters
        ----------
        by : str or mapping
            Who does, as `append_step` takes who chose a value.
        """
        self._open()
        back = next((j for j in reversed(range(len(self._history)))
                     if 'number' in self._history[j]), None)
        if back is None or self._history[back]['what'] != 'taken_out':
            raise ValueError('taking a step out was not the last thing done to the steps')
        was = self._history[back]
        self._steps.insert(was['number'] - 1, copy.deepcopy(was['step']))
        self._history.append({'what': 'undone', 'number': was['number'], 'by': checked_choice(by),
                              'at': now(), 'back': back + 1})
        self._keep_fingerprints()

    def withdraw(self, finding: str, by: str, text: str = '', accepted_by: str = '') -> str:
        """Take back what one person accepted of the finding named. Both acts
        stay in the record: what was accepted, by whom, and who withdrew it
        (`history`). A finding more than one person accepted stays accepted
        until none of them is left.

        Parameters
        ----------
        finding : str
            The finding, by the name it was accepted by, by its Id or by its words as they are
            shown.
        by : str
            The person who withdraws it.
        text : str, optional
            Why, in their own words.
        accepted_by : str, optional
            Whose acceptance it is. Left out, the only one there is, or the
            one of who withdraws.

        Returns
        -------
        str
            Whose acceptance was withdrawn.
        """
        self._open()
        by = _signer(by, 'a withdrawal names the person who makes it')
        finding = _text(finding).strip()
        alike = [held for held in self._acceptances if held['finding'] == finding] or [
            held for held in self._acceptances if finding in (
                unmarked(held['finding']),
                finding_id(FindingName(held['finding'], held.get('key', ''))))]
        if not alike:
            raise Needs(f'nobody has accepted {unmarked(finding)!r} here', 'finding')
        if not all(one_finding(held, alike[-1]) for held in alike):
            raise Needs(f'more than one acceptance reads {finding!r}: withdraw the one that is '
                        'meant by its Id', 'finding')
        given = [held for held in self._acceptances if one_finding(held, alike[-1])]
        there = list(dict.fromkeys(held['by'] for held in given))
        whose = _text(accepted_by or '').strip() or (there[0] if len(there) == 1 else by)
        whose = next((each for each in there if same_name(each, whose)), '')
        if not whose:
            raise Needs(f'{unmarked(finding)!r} is accepted by {" and by ".join(there)}: say '
                        'whose acceptance is withdrawn', 'accepted_by')
        # what one person said of it at more than one content is one word to take back
        for held in given:
            if same_name(held['by'], whose):
                self._acceptances.remove(held)
                self._withdrawn(held, by, text)
        return whose

    def _withdrawn(self, acceptance: dict[str, Any], by: str, text: str) -> None:
        self._history.append({'what': 'withdrawn', 'by': choice('person', by), 'at': now(),
                              'text': _text(text or ''), 'acceptance': acceptance})

    def add_sheet_line(self, text: str, by: str | Mapping[str, Any],
                       known_difference: bool = False) -> None:
        """Add a line to what the specification sheet lists under Assumptions and Known Differences
        (`core.assumptions`), beside those the findings say themselves. It settles no finding and
        holds no issue; the sheet marks it as added, with who added it.

        Parameters
        ----------
        text : str
            The line, a sentence. It is kept as one line.
        by : str or mapping
            The person who adds it, by name, or an agent, as `choice` gives it.
        known_difference : bool, default False
            Whether it is of a difference that is known, and not an assumption.
        """
        self._open()
        who = self._adds(by, 'a line added to the sheet names the person who adds it')
        said = ' '.join(_text(text).split())
        if not said:
            raise Needs('a line added to the sheet is a sentence, and this one is empty', 'text')
        if any(each['text'] == said for each in self._sheet_lines):
            raise Needs(f'the list has that line already: {said}', 'text')
        self._sheet_lines.append({'text': said, 'known_difference': bool(known_difference),
                                  'by': who, 'at': now()})

    def take_back_sheet_line(self, line: int | str, by: str | Mapping[str, Any]) -> str:
        """Take a line that was added off the sheet's list. Both acts stay in the record
        (`history`). An agent takes back only what an agent added.

        Parameters
        ----------
        line : int or str
            Its number among those added, from 1, or its words.
        by : str or mapping
            Who takes it back, as `add_sheet_line` has it.

        Returns
        -------
        str
            Its words.
        """
        self._open()
        who = self._adds(by, 'taking a line back names the person who does it')
        at = self._line_at(line)
        if who['by'] == 'agent' and self._sheet_lines[at]['by']['by'] != 'agent':
            raise Needs('a person added that line, and an agent takes back only what an agent '
                        'added', 'line')
        held = self._sheet_lines.pop(at)
        self._history.append({'what': 'line_taken_back', 'by': who, 'at': now(), 'line': held})
        return str(held['text'])

    def _line_at(self, line: int | str) -> int:
        """Which of the lines that were added is meant, by its words or its number from 1."""
        if not self._sheet_lines:
            raise Needs('no line was added to the list, so there is none to take back. What the '
                        'findings say themselves stays on it', 'line')
        said = ' '.join(_text(str(line)).split())
        at = next((k for k, each in enumerate(self._sheet_lines) if each['text'] == said), None)
        if at is None and said.isdecimal() and 1 <= int(said) <= len(self._sheet_lines):
            at = int(said) - 1
        if at is None:
            raise Needs(f'{count_of(len(self._sheet_lines), "line", verb="were")} added, numbered '
                        f'from 1, and none is {said!r}', 'line')
        return at

    @staticmethod
    def _adds(by: str | Mapping[str, Any], missing: str) -> dict[str, Any]:
        """Who adds a line or takes one back: a person by name, or an agent."""
        if isinstance(by, Mapping) and by.get('by') == 'agent':
            return checked_choice(by)
        name = by.get('name') if isinstance(by, Mapping) else by
        return choice('person', _signer(name or '', missing))

    def replaced(self, name: str, sha256: str) -> tuple[str, str] | None:
        """What stands for a product of a step that is not in the record any
        more: the name and hash of what it was replaced with, however often;
        None for one taken out with nothing in its place. A step that left
        what it read as it was did not make it (`_gone`), so doing that step
        again, or taking that back, says nothing of what stands for it."""
        now_is: tuple[str, str] | None = (name, sha256)
        for each in self._history:
            step = each.get('step', {})
            made = [(entry['name'], entry['sha256']) for entry in step.get('produced', ())
                    if not _left_as_read(step, entry)]
            if now_is in made:
                now_is = next(((new, new_is) for old, was, new, new_is in each['instead']
                               if (old, was) == now_is), None)
        return now_is

    def _gone(self) -> dict[tuple[str, str], Mapping[str, Any]]:
        """{(name, hash): the step} of each product only steps no longer in the record made. A step
        that leaves what it read as it was, such as one that states a time, did not make it."""
        standing = _made_in(self._steps)
        return {key: step for key, step in _made_in(
            each.get('step', {}) for each in self._history).items() if key not in standing}

    def accept(self, finding: str, by: str, text: str = '', of: Iterable[str] = (),
               found_in: Iterable[str] = ()) -> None:
        """Record that the person `by` accepts the finding named, in their
        own words when `text` gives them.

        What is accepted is the finding of the content it was found in: the
        hashes of what the steps read that have it and those it is open with
        (`OpenFinding.of`), given as `found_in`, or, for one that has none of
        either, those given as `of` (`named_content`). Kept with it as `of`,
        so it does not carry to another object that takes the name.

        One person's acceptance of it is one, however often it is given: given
        again it changes nothing, and with other words it takes the place of
        the first, which the `history` keeps."""
        self._open()
        missing = 'an acceptance names the finding and the person who accepts it'
        by = _signer(by, missing)
        if not str(finding or '').strip():
            raise Needs(missing, 'finding')
        key = told = getattr(finding, 'key', '')
        finding = _text(finding).strip()
        key = key or next((getattr(name, 'key', '') for name in (
            *(name for step in self._steps for name, _of in _found_in(step)),
            *_ASKED.get(self._mark, ())) if name == finding), '')
        held = sorted({sha256 for step in self._steps for name, content in _found_in(step)
                       if name == finding for sha256 in content} | set(map(_text, found_in))
                      or _read_changed(self._steps, finding) or map(_text, of))
        given = {'finding': finding, 'by': by, 'text': _text(text or ''), 'at': now(),
                 **({'of': held} if held else {}), **({'key': key} if key else {})}
        # by its key only where it came with one: two findings that share it come without
        before = next((each for each in self._acceptances
                       if one_finding(each, {'finding': finding, 'key': told})
                       and same_name(each['by'], by) and each.get('of', []) == held
                       and (not key or each.get('key', key) == key)), None)
        if before is not None:
            if given['text'] in ('', before['text']):
                return
            self._acceptances.remove(before)
            self._withdrawn(before, by, 'accepted again in other words')
        self._acceptances.append(given)

    def approve(self, by: str) -> int:
        """Record that the person `by` approves every value an agent chose
        that nobody has approved yet; how many there were."""
        self._open()
        by = _signer(by, 'an approval names the person who gives it')
        waiting = self.unapproved()
        for k, name in waiting:
            step = self._steps[k]
            (step['recorded_by'] if name == WHOLE_STEP and name not in step['chosen']
             else step['chosen'][name])['approved_by'] = by
        return len(waiting)

    def issue(self, by: str, specification: str, sha256: str,
              revision: str | None = None,
              event_held: Mapping[str, Any] | None = None,
              findings: Iterable[Mapping[str, Any]] | None = None,
              earlier: Mapping[str, Any] | None = None,
              tailoring: Mapping[str, Any] | None = None,
              chain: Iterable[Mapping[str, Any]] | None = None,
              at_station: str = '',
              assumptions: Iterable[Mapping[str, Any]] | None = None,
              system_data: Iterable[Mapping[str, Any]] | None = None) -> str:
        """Freeze the record as an issued revision.

        Parameters
        ----------
        by : str
            The person who issues it.
        specification : str
            The specification issued, by name; a step has to have produced
            it.
        sha256 : str
            Its content hash now, which has to be the one the last step to
            produce it recorded: a specification edited since was not
            derived by this record.
        revision : str, optional
            The revision; the one after the record superseded, or A.
        event_held : mapping, optional
            The environment's event as it is now, kept in the record.
        findings : iterable of mapping, optional
            Everything open or accepted at the issue (`findings_at_issue`),
            kept as `issued['findings']`: what was true then, which the
            objects cannot say once they change. A record without them was
            issued by a version that kept none.
        earlier : mapping, optional
            For a specification that is not an end of its chain
            (`ends_of_chain`), what was made after it, kept as
            `issued['earlier']`: it was issued by choice.
        tailoring : mapping, optional
            For one tailored to an article, what `core.tailored.tailoring_of`
            says of it, kept as `issued['tailoring']`.
        chain : iterable of mapping, optional
            Every other derivation the specification rests on
            (`core.derivation_inputs.chain_of`), kept as `issued['chain']`;
            absent where it rests on none.
        at_station : str, optional
            The name the person at the station gave there, kept as
            `issued['at_station']` only where it is another than `by`.
        assumptions : iterable of mapping, optional
            Each sentence the specification sheet lists under Assumptions and
            Known Differences (`core.assumptions.at_issue`), kept as
            `issued['assumptions']`; absent where there is none.
        system_data : iterable of mapping, optional
            What a component's specification came from the system by
            (`core.system_data.at_issue`), kept as `issued['system_data']`;
            absent where it rests on no map.

        Returns
        -------
        str
            The revision issued.
        """
        self._open()
        by = _signer(by, 'an issue names the person who makes it')
        made = [entry['sha256'] for step in self._steps for entry in step['produced']
                if entry['name'] == specification]
        if not made:
            raise ValueError(f'no step of the derivation produced {specification!r}')
        if made[-1] != sha256:
            raise ValueError(f'{specification!r} has changed since the step that produced it; '
                             'record the change as a step, or derive it again')
        waiting = self.unapproved()
        if waiting:
            said = ', '.join(f'{name} in step {k + 1}' for k, name in waiting)
            raise ValueError(f'an agent chose {said}, and no person has approved it')
        revision = revision or next_revision((self.supersedes or {}).get('revision'))
        next_revision(revision)                             # refuses what is not letters
        self.event_held = None if event_held is None else plain(event_held)
        self.revision = revision
        self.specification = {'name': _text(specification), 'sha256': str(sha256)}
        station = _text(at_station).strip()
        self.issued = {'by': by, 'at': now(),
                       **({'at_station': station} if station and not same_name(station, by) else {}),
                       **({} if findings is None else {'findings': plain(list(findings))}),
                       **({} if earlier is None else {'earlier': plain(earlier)}),
                       **({} if tailoring is None else {'tailoring': plain(tailoring)}),
                       **({'chain': plain(list(chain))} if chain else {}),
                       **({'assumptions': plain(list(assumptions))} if assumptions else {}),
                       **({'system_data': plain(list(system_data))} if system_data else {})}
        self._seal = self.sha256
        return revision

    def revise(self, keep: int | Iterable[int] = 0, by: Any = None,
               listed: str | None = None) -> DerivationRecord:
        """An open record for the revision after this issued one.

        A record that is not the one issued is revised only by someone who
        is named, and the new record says so: its `supersedes` then has
        `intact`, false, `found`, the hash the record has now, and
        `revised_by`.

        Parameters
        ----------
        keep : int or iterable of int, default 0
            How many of its steps, from the first, the new record starts
            with, or which of them, from 0; the rest are done again, and where
            they were picked, the new record's `history` has those left out
            and what rests on one is stale. An acceptance that keeps the
            content of what it is of comes along, naming in `carried_from`
            the revision it was given in: it holds while that content is
            what it was. One that keeps none is of its revision alone.
        by : str or mapping, optional
            Who revises it, as `append_step` takes who chose a value, with
            a name. Needed when the record is not as it was issued.
        listed : str, optional
            The SHA-256 its environment lists it with; the one it was
            issued with when omitted.

        Returns
        -------
        DerivationRecord
        """
        if not self.frozen:
            raise ValueError('only an issued derivation is revised; an open one is still '
                             'being made')
        refuse_waiting('the derivation', self)
        picked = not isinstance(keep, int)
        kept = sorted(set(keep)) if picked else list(range(keep))  # type: ignore[arg-type]
        if (kept and not 0 <= kept[0] <= kept[-1] < len(self._steps)) or not picked and keep < 0:
            wrong = keep if not picked else next(
                k + 1 for k in kept if not 0 <= k < len(self._steps))
            raise ValueError(f'the record has {count_of(len(self._steps), "step")}, so it cannot '
                             f'keep {wrong}')
        listed = self._seal if listed is None else listed
        found = self.sha256
        said: dict[str, Any] = {}
        if found != listed or not self.intact:
            who = None if by is None else checked_choice(by)
            if who is None or not who.get('name'):
                raise ValueError('the record is not as it was issued, so a revision of it names '
                                 'who starts it')
            said = {'intact': False, 'found': found, 'revised_by': who}
        out = DerivationRecord(self.aliases.get(self.environment, self.environment), self.event)
        out._steps = copy.deepcopy(self._steps)
        if picked and len(kept) < len(out._steps):
            out.take_out(set(range(len(out._steps))) - set(kept), by or 'person', 'not_kept')
        else:
            out._steps = out._steps[:len(kept)]
        out._acceptances = [{'carried_from': self.revision, **copy.deepcopy(each)}
                            for each in self._acceptances if each.get('of')]
        out._sheet_lines = [{'carried_from': self.revision, **copy.deepcopy(each)}
                            for each in self._sheet_lines]
        for old, new in self.aliases.items():
            out.rename_source(old, new)
        # through names nothing has, so two that swapped do not meet
        for k, old in enumerate(self.event_names):
            out.rename_event(old, f'\0{k}')
        for k, new in enumerate(self.event_names.values()):
            out.rename_event(f'\0{k}', new)
        assert self.specification is not None
        out.supersedes = {'specification': self.specification['name'],
                          'revision': self.revision, 'sha256': listed, **said}
        return out

    # ---- the project's part ------------------------------------------------

    def rename_source(self, old: str, new: str) -> None:
        """Follow an object renamed in the project (`project.retarget`): an
        open record takes the new name, in what was accepted by name as in
        its steps, and an issued one keeps the name it recorded and
        remembers what it is called now (`aliases`)."""
        if old == new:
            return
        if self.frozen:
            followed = [name for name, now_called in self.aliases.items() if now_called == old]
            known = {*self.names(), *self._linked(), self.environment}
            if old in known and old not in self.aliases:
                followed.append(old)
            for name in followed:
                self.aliases[name] = new
            return
        known = {*self.names(), *self._linked(), self.environment, old}
        said: dict[str, str] = {}
        # a step of the history too: undoing the one that did it again puts it back
        steps = [*self._steps, *(each['step'] for each in self._history if 'step' in each)]
        for step in steps:
            for entry in step.get('quality', ()):
                said |= _renamed_quality(entry, old, new, known)
        for each in self._acceptances:
            for part in ('finding', 'key'):
                if part in each:
                    each[part] = said.get(each[part]) or _renamed_text(each[part], old, new, known)
        for each in self._history:
            for pair in each.get('instead', ()):
                pair[:] = [new if name == old and k in (0, 2) else name
                           for k, name in enumerate(pair)]
        if self.environment == old:
            self.environment = new
        for step in steps:
            _rename_in(step, old, new, known)

    def event_now(self, name: str) -> str:
        """What an event the record names is called now."""
        return self.event_names.get(name, name)

    def _events(self) -> set[str]:
        """The events it names: its own, and those of the life a step used."""
        return {self.event, *(entry['event']['name'] for step in self._steps
                              for entry in step.get('quality', ())
                              if isinstance(entry.get('event'), Mapping)
                              and 'name' in entry['event'])}

    def rename_event(self, old: str, new: str) -> None:
        """Follow an event renamed in the environment (`Project.edit_event`),
        as `rename_source` follows an object: an open record takes the new
        name, and an issued one remembers it (`event_names`)."""
        if old == new:
            return
        if self.frozen:
            followed = [name for name, called in self.event_names.items() if called == old]
            if old in self._events() and old not in self.event_names:
                followed.append(old)
            for name in followed:
                self.event_names[name] = new
            return
        known = {*self.names(), *self._linked(), self.environment}
        said: dict[str, str] = {}
        for step in (*self._steps, *(each['step'] for each in self._history if 'step' in each)):
            for held in NAMES_LIFE:
                if isinstance(step['params'].get(held), str):
                    step['params'][held] = '\n'.join(
                        new if line.strip() == old else line
                        for line in step['params'][held].split('\n'))
            for entry in step.get('quality', ()):
                if entry.get('of_event') == old:
                    entry['of_event'] = new
                used = entry.get('event')
                if isinstance(used, Mapping) and used.get('name') == old:
                    said |= _renamed_quality(entry, old, new, known)
                    used['name'] = new
        for each in self._acceptances:
            # an object of the same name is not the event
            for part in ('finding', 'key'):
                if part in each:
                    each[part] = said.get(each[part]) or (
                        each[part] if old in known else
                        _renamed_text(each[part], old, new, known))
        if self.event == old:
            self.event = new

    def describe(self) -> str:
        """A few words on it: its revision or that it is open, and its steps."""
        count = len(self._steps)
        state = (f'revision {self.revision}' if self.frozen else 'open')
        if not self.intact:
            state += ', changed since it was issued'
        return f'{state}, {count_of(count, "step")}'

    def __repr__(self) -> str:
        return f'DerivationRecord({self.describe()})'

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, DerivationRecord):
            return NotImplemented
        return (self.as_dict(), self._seal) == (other.as_dict(), other._seal)

    __hash__ = None                                      # type: ignore[assignment]


class _Done(NamedTuple):
    """When a step was done, as a number that grows, and the entry of the history, from 0, of the
    step it did again."""

    when: int
    again: int | None


class BeforeLast(NamedTuple):
    """What `DerivationRecord.before_last` gives.

    Attributes
    ----------
    number : int
        The step done last, from 0.
    again : int or None
        The entry of the record's `history`, from 0, that holds the step it
        did again; None for one that did none again.
    left : dict
        {name: hash} of what the steps done before it had made, each as the
        last of them left it.
    act : int or None
        The first entry of the act it was of (`DerivationRecord.as_one_act`),
        from 0, while nothing was done to the steps since; None otherwise.
    """

    number: int
    again: int | None
    left: dict[str, str]
    act: int | None = None


def _unordered(held: Sequence[Any], at: int, order: Sequence[int] | None) -> tuple[list[Any], int]:
    """What stands for each step, and where the one at `at` does, as they stood before those that
    rest on it were moved after it (`order`); as they are where a step was taken out since."""
    if order is None or len(order) != len(held):
        return list(held), at
    return [one for _k, one in sorted(zip(order, held, strict=True), key=lambda each: each[0])], \
        order[at] - 1


def same_step(one: Mapping[str, Any], other: Mapping[str, Any]) -> bool:
    """Whether two copies of a step are of one, whichever of its objects a fingerprint is kept
    with: that goes to another step when the record's steps move."""
    def said(step: Mapping[str, Any]) -> dict[str, Any]:
        return {**step, **{key: [{of: value for of, value in entry.items() if of != 'fingerprint'}
                                 for entry in step[key]] for key in ('reads', 'produced')}}

    return one is other or said(one) == said(other)


def _instead(old: Mapping[str, Any], made: Mapping[str, Any],
             stands: Callable[[str, str], tuple[str, str] | None]) -> list[list[str]]:
    """What stands for each product of a step in those of the step that did it again: that of the
    same name; or the one made of the same things, by what `stands` for each now, though they and
    it have other names since; or, where both made as many, the one in its place."""
    def by_origin(step: Mapping[str, Any], but: Collection[str]) -> dict[tuple, list[int]]:
        read = {entry['name']: entry['sha256'] for entry in step['reads']}
        out: dict[tuple, list[int]] = {}
        for k, entry in enumerate(step['produced']):
            if entry['name'] not in but:
                out.setdefault(tuple(sorted(
                    (stands(name, read.get(name, '')) or (name,))[0]
                    for name in made_from(step, k))), []).append(k)
        return out

    now_made = {entry['name']: entry for entry in made['produced']}
    alike = len(old['produced']) == len(made['produced'])
    was_made = {entry['name'] for entry in old['produced']}
    theirs, ours = by_origin(old, now_made), by_origin(made, was_made)
    same = {k: j for of, held in theirs.items() if len(held) == len(ours.get(of, ()))
            for k, j in zip(held, ours[of], strict=True)}
    out = []
    for k, entry in enumerate(old['produced']):
        new = now_made.get(entry['name']) or (
            made['produced'][same[k]] if k in same else None)
        if new is None and alike and made['produced'][k]['name'] not in was_made:
            new = made['produced'][k]           # one of a name of its own stands for no other
        if new is not None:
            out.append([entry['name'], entry['sha256'], new['name'], new['sha256']])
    return out


def _agent_s(step: Mapping[str, Any]) -> bool:
    """Whether an agent recorded a step or ran its operation, alone or inside a policy a person
    signed."""
    return step.get('recorded_by', {}).get('by') == 'agent' or any(
        chosen['by'] == 'agent' and 'policy' in chosen for chosen in step['chosen'].values())


#: what became of a step, an acceptance or a line added to the sheet's list that is in a record's
#: history and not in the record
UNDONE = {'done_again': 'Done again', 'taken_out': 'Taken out', 'undone': 'Undone',
          'not_kept': 'Not kept for this revision', 'withdrawn': 'Withdrawn',
          'line_taken_back': 'Taken back off the sheet'}


def finding_id(finding: str) -> str:
    """What identifies a finding of a derivation in twelve characters: a digest of its key, which
    no two that are open share (`_told_apart`), or of its words where it has none."""
    return hashlib.sha256((getattr(finding, 'key', '') or finding).encode()).hexdigest()[:12]


class OpenFinding(NamedTuple):
    """Something of a derivation that is still open.

    Attributes
    ----------
    stage : str
        The stage it is at.
    finding : str
        What was found, in words: the name it is accepted by.
    action : str
        What clears it, beside a person's accepting it (`clearing` says that too).
    accepts : bool
        Whether a person accepting it by name settles it.
    severity : str
        One of `core.specify_findings.SEVERITIES`.
    step : int or None
        The step it was found by or is about, from 0; None for one that is
        about no one step.
    effect : str
        What it would do to the result; '' when `finding` says it.
    of : tuple of str
        The hashes of what it was found in: what a step read, or the levels
        it is said of. Empty for one that is of no content.
    kind : str
        What it is a finding of: a kind of `core.specify_findings`, or for
        what is found of the record itself one of `RECORD_KINDS`.
    steps : tuple of int
        Every step it is about, from 0: each that raised it, and each its words say waits,
        `step` the first of them where it has one.
    cleared_at : str
        The stage whose step clears it, where that is one still to come and
        not the step it was found at; '' for any other.
    said : str
        `finding` as it is shown, with the unit of what it is held against;
        '' where they are the same.
    about : str
        The source of the event it is about, or for a check not made the specification, by
        name; '' for any other.
    issued_as : str
        The revision that was issued with it open, for a finding of an issued
        record; '' for any other. It is settled in the next revision.
    sheet : str
        Its sentence for the specification sheet's Assumptions and Known Differences
        (`core.assumptions`), the finding's `details['sheet']`; '' for one that has none, and for
        one of another derivation, which is told from there.
    known_difference : bool
        Whether that sentence is of a difference that is known, and not of an assumption.

    Notes
    -----
    A finding is identified by its words: what, where, how much. They are what
    a person accepts it by, and `open_findings` gives one derivation no two
    with the same words, so `id`, a digest of them, is one finding's too. It
    stays as it is while the finding does.
    """

    stage: str
    finding: str
    action: str
    accepts: bool
    severity: str = 'blocks'
    step: int | None = None
    effect: str = ''
    of: tuple[str, ...] = ()
    kind: str = ''
    steps: tuple[int, ...] = ()
    cleared_at: str = ''
    said: str = ''
    about: str = ''
    issued_as: str = ''
    sheet: str = ''
    known_difference: bool = False

    @property
    def id(self) -> str:
        """What identifies it in its derivation (`finding_id`)."""
        return finding_id(self.finding)

    @property
    def words(self) -> str:
        """The finding as it is read: `said`, without the digest its name may end in."""
        return unmarked(self.said or self.finding)

    @property
    def clearing(self) -> str:
        """`action`, and that a person can accept it where one can and `action` does not say so."""
        said = not self.accepts or self.kind in ('source_changed', 'step_stale', 'steps_stale') \
            or 'accept' in self.action
        return self.action if said else f'{self.action}, or accept it as it is'

    @property
    def why_not(self) -> str:
        """Why nobody can accept it, in words (`WHY_NOT_ACCEPTED`); '' for one a person can."""
        if self.issued_as:
            return (f'Revision {self.issued_as} was issued with it open. An issued record does '
                    'not change.')
        return '' if self.accepts else WHY_NOT_ACCEPTED[self.kind]


#: what `open_findings` finds of a record, its life and its objects, beside what the steps found,
#: each with why nobody can accept it, as a person reads it; '' for one that a person can always
#: accept by name, which says that they looked and the result stands. What a step found of the data
#: or of its own result (`core.specify_findings.KINDS`) is a matter of judgment, and a person can
#: accept every kind of it
WHY_NOT_ACCEPTED: dict[str, str] = {
    'environment_missing': 'A revision is listed in its environment, and this one is not in the '
                           'project.',
    'event_missing': 'A revision is issued for its event, and the environment has no such event.',
    'source_missing': '', 'source_changed': '', 'kept_source_read': '', 'origin_not_stated': '',
    'agent_chose': 'What an agent chose is approved, by the person who issues it, and not '
                   'accepted.',
    'input_changed': '', 'link_changed': '', 'life_changed': '',
    # what was added since is read, or is no source of the specification
    'source_added': 'The step ran before it was there. Bring the steps up to date, which reads it, '
                    'or take the source out of the event.',
    'source_unread': 'It was not there to be read when the derivation ran. Do a step again '
                     'with it, or take it out of the event.',
    'source_beside': '',
    'mark_outside': 'Nothing can be read of a shock past the end of its record. Mark it where it '
                    'is, or remove the step.',
    # where a step recorded by hand says the change, a person can accept it
    'product_changed': 'No step says what changed it, so the record would not say how it was '
                       'made.',
    'changed_outside': '',
    'screened_since': 'The step used a record as it was before it was screened again. Only doing '
                      'the step again makes it agree with the record.',
    'step_stale': 'The step used what this derivation has since replaced. Only doing the step '
                  'again makes it agree with the rest.',
    'input_taken_out': '',
    'terms_unspent': '',
    # a model whose check is out of date can be accepted; one that was refreshed cannot
    'model_changed': 'The model it was tailored to was replaced by a later one.',
    'revision_since': '',
    # a notch or a limit of a person's that what is to be issued does not hold (`persons_notches`)
    'person_set_undone': '',
    # and one set in another derivation from the same data
    'person_set_elsewhere': '',
    'record_changed': 'The record is not what was issued.',
    'input_blocked': 'It is open in the derivation this one reads, and is settled there.',
    'product_missing': '', 'no_test_time': '', 'no_floor': '', 'no_shock_count': '',
    'no_check': '', 'check_time': '',
    # behind a component's environment (`core.component_environment.since_mapped`)
    'mapped_since': '',
    'unit_not_stated': 'A level in no known unit cannot be run.',
    # several of these as one (`service.stale_together`), of which one or more cannot be accepted
    'steps_stale': 'At least one of these steps used what was replaced. Only doing it again makes '
                   'it agree with the rest.',
}
RECORD_KINDS = tuple(WHY_NOT_ACCEPTED)

#: the operations that state what a test needs beside its levels
SET_DURATION, NUMBER_OF_SHOCKS = 'project.set_test_duration', 'project.set_number_of_shocks'
#: the operation that states the alarm and the abort, and changes no level
SET_TOLERANCE = 'project.set_tolerance'
#: the operations that hold a specification against what a station can do
CHECKS = ('project.check_feasibility', 'project.tailor_feasibility')
#: the params of a step that are a time on test
_TEST_TIMES = ('test_duration', 'test_seconds', 'seconds')
#: what a check says, in its quality, of the seconds it read the largest peaks over
PEAKS_OVER = 'peaks_over_s'


def time_on_test(record: DerivationRecord, name: str) -> float | None:
    """The seconds on test the last of the steps `name` was made by set; None where none did."""
    was = {now: then for then, now in record.aliases.items()}.get(name, name)
    for k in sorted(_rests_on(record.steps, was), reverse=True):
        step = record.steps[k]
        for key in _TEST_TIMES:
            if step['params'].get(key):
                return float(step['params'][key])
        # or what follows from what it set: a sweep's rate and number, a waveform's length
        for entry in step.get('quality') or ():
            if entry.get('test_seconds'):
                return float(entry['test_seconds'])
    return None


#: the steps an action says to do again
_AGAIN = re.compile(r'\b([Dd]o) steps? (\d+(?:(?:, | and )\d+)*) again')


def _and_step(said: re.Match[str], number: int) -> str:
    """An action's words for the steps to do again, with one more of them."""
    numbers = [*re.findall(r'\d+', said[2]), str(number)]
    return f'{said[1]} steps {", ".join(numbers[:-1])} and {numbers[-1]} again'


def _once(found: Iterable[OpenFinding]) -> list[OpenFinding]:
    """Each finding once: those of the same words are one fact that several steps came upon, or
    one step twice. It has the worst severity of them, waits for each of the steps, and is of
    all they found it in."""
    worst = {severity: k for k, severity in enumerate(SEVERITIES)}
    out: dict[str, OpenFinding] = {}
    for each in found:
        steps = each.steps or (() if each.step is None else (each.step,))
        held = out.get(each.finding)
        if held is None:
            out[each.finding] = each._replace(steps=steps)
            continue
        action = held.action
        for k in steps:
            if k not in held.steps:
                action = _AGAIN.sub(lambda said, k=k: _and_step(said, k + 1), action, count=1)
        out[each.finding] = held._replace(
            action=action, accepts=held.accepts and each.accepts,
            severity=min(held.severity, each.severity, key=worst.__getitem__),
            step=each.step if held.step is None else held.step,
            effect=' '.join(dict.fromkeys(filter(None, (held.effect, each.effect)))),
            of=tuple(dict.fromkeys((*held.of, *each.of))),
            steps=tuple(dict.fromkeys((*held.steps, *steps))))
    return list(out.values())


def _found_in_data(objects: Mapping[str, Any], steps: Sequence[Mapping[str, Any]]
                   ) -> list[OpenFinding]:
    """What the screened records a derivation made hold unsettled. Accepting
    one by name leaves the data as they are, and settles it also where a
    reduction of the record recorded it (`_found_by_steps`). Each is of the
    record as it is, so one accepted is open again once that is another; what
    was only decided of its findings does not make it another. One of the
    quality of the data is a caution with its sentence for the sheet
    (`core.screen_cautions`), one whose default is in force too: what that
    took out of the record is to be said."""
    from .screen_record import in_default, named
    from .screen_record import waiting as unsettled

    out = []
    read = _read_alike(steps)
    for name, k, screen in screened_now(objects, steps):
        out += [OpenFinding('screen', named(finding, name),
                            f'{proposed}. It is finding {number} of {name}'
                            if proposed and 'name_another_pair' in finding.actions else
                            f'{proposed}, with Apply Action, finding {number} of {name}' if proposed
                            else f'Look at finding {number} of {name}', True,
                            severity_of(finding.kind, finding.person_only), step=k,
                            of=(read(content_hash(objects[name])),),
                            said=finding.in_words(named(finding, name)), kind=finding.kind,
                            **_for_sheet(cautioned(replace(finding, record_name=name))))
                for number, finding, proposed in (*unsettled(screen), *in_default(screen))]
    return list(dict.fromkeys(out))


def screened_now(objects: Mapping[str, Any], steps: Sequence[Mapping[str, Any]]
                 ) -> list[tuple[str, int, Mapping[str, Any]]]:
    """Each screened record the steps made that stands, with the step that made it, from 0, and its
    screen."""
    from .screen_record import screen_of

    made = {entry['name']: k for k, step in enumerate(steps) if step['stage'] == 'screen'
            for entry in step['produced']}
    # the last screen of a record stands in for one it was not made over
    last = {tuple(entry['name'] for entry in step['reads']): step for step in steps
            if step['operation'] == 'project.screen_data' and not step.get('by_hand')}
    old = {entry['name'] for step in steps if step['operation'] == 'project.screen_data'
           and not step.get('by_hand')
           and step is not last[tuple(entry['name'] for entry in step['reads'])]
           for entry in step['produced']}
    current = {entry['name'] for step in last.values() for entry in step['produced']}
    screens = [(name, k, screen_of(objects.get(name)) if name in objects else None)
               for name, k in made.items() if name not in old - current]
    return [(name, k, screen) for name, k, screen in screens if screen is not None]


def _read_alike(steps: Sequence[Mapping[str, Any]]) -> Callable[[str], str]:
    """What gives, of the hash of a screened record, the hash of the first one that reads the same:
    what was decided of a finding is in the record's content, and may change nothing read of it."""
    alike = {step['produced'][0]['sha256']: entry['reads_as'] for step in steps
             if step['stage'] == 'screen' and len(step['produced']) == 1
             for entry in step.get('quality') or () if 'reads_as' in entry}

    def read(sha256: str) -> str:
        seen = {sha256}
        while (sha256 := alike.get(sha256, sha256)) not in seen:
            seen.add(sha256)
        return sha256

    return read


def _over_older_data(steps: Sequence[Mapping[str, Any]]
                     ) -> tuple[dict[int, set[str]], dict[str, str]]:
    """{step: names} of the steps past Screen that read a record a later Screen step changed,
    and {name: hash} of every record as Screen last left it."""
    now = {entry['name']: entry['sha256'] for step in steps if step['stage'] == 'screen'
           for entry in step['produced']}
    read = _read_alike(steps)
    made = {(entry['name'], entry['sha256']) for step in steps for entry in step['produced']}
    out = {k: {entry['name'] for entry in step['reads']
               if read(now.get(entry['name'], entry['sha256'])) != read(entry['sha256'])
               # a hand worked on the record itself, before Screen did
               and not (step.get('by_hand') and (entry['name'], entry['sha256']) not in made)}
           for k, step in enumerate(steps) if step['stage'] != 'screen'}
    return {k: names for k, names in out.items() if names}, now


#: the operations at Combine that each give a limit a derivation goes on from: one of them run
#: again over more or fewer of the same records gives that limit again
_LIMITS = frozenset({
    'project.combine_sources', 'project.derive_specification', 'project.field_limit',
    'project.limit_shocks', 'project.limit_sines', 'project.derive_reference_matrix', 'project.derive_limit_rebuild',
    'project.reference_from_levels'})


#: the operations that mark the shocks of a record on a copy of it: a record has the marks of the
#: last of them, whichever it was
MARKING = frozenset({'project.propose_shocks', 'project.propose_shocks_of_several'})


def marked_by_hand(step: Mapping[str, Any]) -> dict[str, list[list[float]]]:
    """{object: its shocks, each by its start and duration} of what a step recorded by hand made by
    marking the shocks of it where it stands, and in no other way. Such a step says all it did, so
    unlike another by hand it leaves what a step of an operation would."""
    made = {entry['name'] for entry in step['produced']} if step.get('by_hand') else ()
    return {entry['record']: entry['marks'] for entry in step.get('quality') or ()
            if 'marks' in entry and entry['record'] in made}


def marks_of(steps: Sequence[Mapping[str, Any]]) -> list[tuple[int, str, str, str]]:
    """(step, record read, the record itself, the marked copy) of each record a step marked, in
    order: a screened copy is the record it is of."""
    came = _screened_of(steps)
    return [(k, of[0], came.get(of[0], of[0]), entry['name']) for k, step in enumerate(steps)
            if step['operation'] in MARKING and not step.get('by_hand')
            for i, entry in enumerate(step['produced']) if len(of := made_from(step, i)) == 1]


def marks_replaced(steps: Sequence[Mapping[str, Any]]) -> dict[int, dict[str, int]]:
    """{step: {record it read: the last step that marked that record since}}."""
    marks = marks_of(steps)
    last = {record: k for k, _read, record, _copy in marks}
    out: dict[int, dict[str, int]] = {}
    for k, read, record, _copy in marks:
        if last[record] > k:
            out.setdefault(k, {})[read] = last[record]
    return out


def _marked_since(steps: Sequence[Mapping[str, Any]]) -> dict[tuple[int, str], int]:
    """{(step, record it read): the last step that marked that record since}, also where the step
    itself marked nothing on it."""
    came = _screened_of(steps)
    last = {record: k for k, _read, record, _copy in marks_of(steps)}
    return {(k, name): later for k, step in enumerate(steps)
            if step['operation'] in MARKING and not step.get('by_hand')
            for name in (each['name'] for each in step['reads'])
            if (later := last.get(came.get(name, name), -1)) > k}


def marked_again(steps: Sequence[Mapping[str, Any]]) -> set[int]:
    """The steps every mark of which a later step replaced: nothing of them is left to do again."""
    return {k for k, of in marks_replaced(steps).items() if len(of) == len(steps[k]['produced'])}


#: what a step reads beside the data it works on, by the parameter that names it: two steps that
#: share nothing else are two pieces of work, and not one done again
_BESIDE = frozenset({'article_model', 'component', 'frfs', 'geometry', 'item', 'map', 'policy',
                     'region', 'shapes', 'structure'})
#: the operations past Screen and Reduce that work on each record by itself, as those stages do
_EACH_RECORD = frozenset({'project.lift_tones'})


class _Version(NamedTuple):
    """An object as a step left it: the step, None for what no step made, and its operation
    (`_lineages`)."""

    step: int | None
    name: str
    sha256: str
    operation: str = ''
    by_hand: bool = False
    #: whether a step of the derivation made it, one done again since too
    ours: bool = False


def _same_product(objects: Mapping[str, Any], first: str, second: str) -> bool:
    """Whether two products of the same work are of the same thing: not where they are kinds of
    object that share nothing, or are of channels that have none in common."""
    one, two = objects.get(first), objects.get(second)
    if one is None or two is None:
        return True
    if not (isinstance(one, type(two)) or isinstance(two, type(one))):
        return False
    dofs = [{str(dof) for dof in getattr(each, 'response_dof', ())} for each in (one, two)]
    return not all(dofs) or bool(dofs[0] & dofs[1])


def _by_first_names(objects: Mapping[str, Any], record: DerivationRecord) -> dict[str, Any]:
    """The objects by the names the steps of a record have for them."""
    was = {now: then for then, now in record.aliases.items()}
    return {was.get(name, name): obj for name, obj in objects.items()}


def _work_of(step: Mapping[str, Any]) -> str:
    """What work a step does: its operation, and '' for work done by hand, which is of no kind. Two
    operations are two pieces of work, though each gives a limit: a specification derived at once
    and a combined limit stand beside each other."""
    if step.get('by_hand') or not step['operation'].startswith('project.'):
        return ''
    return step['operation']


def _beside(entry: Mapping[str, Any]) -> bool:
    """Whether a step read an object only beside its data (`_BESIDE`)."""
    params = set(entry.get('param', '').split('\n')) - {''}
    return bool(params) and params <= _BESIDE


def _done_over(step: Mapping[str, Any], data: Collection[int], before: Collection[int],
               versions: Sequence[Sequence[_Version]]) -> bool:
    """Whether a step whose data are the lines `data` of `versions` does again the work done on
    `before`: over more of them, over fewer, or, but where each record is worked on by itself, over
    others in their place. Others that this derivation made itself are in no one's place: a margin
    on each of two profiles is two pieces of work."""
    if set(data) & set(before):
        return True
    return bool(data) and bool(before) and not (
        step['stage'] in ('screen', 'reduce') or step['operation'] in _EACH_RECORD
        or all(versions[line][0].ours for line in data))


def _lineages(objects: Mapping[str, Any], steps: Sequence[Mapping[str, Any]],
              gone: Collection[tuple[str, str]] = ()
              ) -> tuple[list[list[_Version]], list[dict[str, tuple[int, _Version]]]]:
    """Every object of a derivation by what it was made of and how, never by its name: the
    versions of each, oldest first, and for each step {name read: (which of those, the version)}.

    What two steps made is one object in two versions when they did the same work, at one stage by
    one operation, on versions of the same objects: a limit at one statistic and then at another.
    It is too where the second did that work over more of those objects, fewer or others in their
    place (`_done_over`), but for an earlier point of the same chain, which may replace the products
    of several steps: the lines of each are then one, and those it took up are left empty. Two
    operations never make versions of one object. What the product itself was made from is not
    replaced by it. A screened copy is a version of the record it is of, and an object changed in
    place one of itself. `objects` are by the names the steps have (`_by_first_names`), and `gone`
    what steps not in the record any more made (`DerivationRecord._gone`)."""
    versions: list[list[_Version]] = []
    works: dict[tuple[Any, ...], list[int]] = {}
    #: of each product of an operation: its stage, its work, the step, the data, and its line
    worked: list[tuple[str, str, int, set[int], int]] = []
    #: the lines each line was made from, all the way back
    under: dict[int, set[int]] = {}
    held: dict[tuple[str, str], tuple[int, _Version]] = {}
    left: dict[str, tuple[int, _Version, bool]] = {}
    read_by: list[dict[str, tuple[int, _Version]]] = []

    def new(version: _Version) -> int:
        versions.append([version])
        return len(versions) - 1

    def one_of(which: int, other: int) -> int:
        """Two lines made one, the first of them."""
        def now(line: int) -> int:
            return which if line == other else line

        versions[which] = sorted(versions[which] + versions[other],
                                 key=lambda each: -1 if each.step is None else each.step)
        versions[other] = []
        for held_ in (held, *read_by):
            held_.update({key: (now(line), version) for key, (line, version) in held_.items()})
        left.update({key: (now(line), *rest) for key, (line, *rest) in left.items()})
        worked[:] = [(*each, set(map(now, data)), now(line)) for *each, data, line in worked]
        under[which] = under.pop(which, set()) | under.pop(other, set())
        under.update({line: set(map(now, of)) for line, of in under.items()})
        again = {(stage, frozenset(map(now, of)), nth): list(dict.fromkeys(map(now, lines)))
                 for (stage, of, nth), lines in works.items()}
        works.clear()
        works.update(again)
        return which

    def earlier(data: set[int], others: set[int]) -> bool:
        """Whether work on `data` is a way of its own from an earlier point of the chain that led
        to `others`: from a profile where the other was from the profile with its margin. Neither
        replaces the other, and which to issue is asked."""
        return data.isdisjoint(others) and data <= set().union(
            *(under.get(line, set()) for line in others))

    def read_of(entry: Mapping[str, Any]) -> tuple[int, _Version]:
        name, sha256 = entry['name'], entry['sha256']
        if (name, sha256) not in held:
            # as a hand left it, or as the project had it: still what goes by that name here
            version = _Version(None, name, sha256, ours=(name, sha256) in gone)
            held[name, sha256] = (left[name][0] if name in left else new(version)), version
        found = held[name, sha256]
        left.setdefault(name, (*found, False))
        return found

    for k, step in enumerate(steps):
        read = {entry['name']: read_of(entry) for entry in step['reads']}
        read_by.append(read)
        by_hand, of_name = bool(step.get('by_hand')), {}
        beside = {entry['name'] for entry in step['reads'] if _beside(entry)}
        kind, mine = _work_of(step), set()
        for i, made in enumerate(step['produced']):
            name, of = made['name'], [each for each in made_from(step, i) if each in read]
            if len(of) > 1 and step['stage'] == 'screen' \
                    and len(step['reads']) == len(step['produced']):
                of = [step['reads'][i]['name']]              # a copy of each, in their order
            behind = {read[each][0] for each in of}
            of_name[tuple(of)] = nth = of_name.get(tuple(of), -1) + 1
            version = _Version(k, name, made['sha256'], step['operation'], by_hand, True)
            which = None
            if name in read:
                which = read[name][0]                        # changed in place
            elif step['stage'] == 'screen' and len(behind) == 1:
                (one,) = behind
                # over the last copy, or in place of one the same operation made
                if versions[one][-1] == read[of[0]][1] or any(
                        each.operation == version.operation
                        or {each.operation, version.operation} <= MARKING
                        for each in versions[one]):
                    which = one
            work = (step['stage'], frozenset(behind), nth)
            if which is None and behind:
                # a step that worked on a thing in place left its own work on it: what is made from
                # that is another thing
                which = next((each for each in works.get(work, ()) if each not in behind and (
                    by_hand or versions[each][-1].by_hand or step['operation'] in {
                        there.operation for there in versions[each]})
                    and _same_product(objects, versions[each][-1].name, name)), None)
            data = {read[each][0] for each in of if each not in beside}
            before = set().union(behind, *(under.get(each, ()) for each in behind))
            if which is None and kind:
                # one line of each step this does again: the first of the same thing there
                found: dict[int, int] = {}
                for stage, work_, at, others, line in worked:
                    if (stage, work_) == (step['stage'], kind) and at != k and at not in found \
                            and line not in before and line not in mine \
                            and _done_over(step, data, others, versions) \
                            and not earlier(data, others) \
                            and _same_product(objects, versions[line][-1].name, name):
                        found[at] = line
                for line in dict.fromkeys(found.values()):
                    which = line if which is None else one_of(which, line)
            if which is None:
                which = new(version)
            else:
                versions[which].append(version)
            mine.add(which)
            under.setdefault(which, set()).update(before - {which})
            if which not in works.setdefault(work, []):
                works[work].append(which)
            if kind:
                worked.append((step['stage'], kind, k, data, which))
            held[name, made['sha256']] = which, version
            if not by_hand or name not in left or left[name][2]:
                left[name] = which, version, by_hand
    return versions, read_by


def _levels_alike(line: Sequence[_Version], read: _Version, steps: Sequence[Mapping[str, Any]],
                  gone: Mapping[tuple[str, str], Mapping[str, Any]]) -> bool:
    """Whether every version of a line since the one a step read is a tolerance set on it, which
    leaves its levels alone. One that a step since replaced had made stands in no line
    (`_lineages`): it is the version that step read where the step set a tolerance, and otherwise
    other work, with nothing to say that its levels are these."""
    at, seen = (read.name, read.sha256), set()
    while at not in (held := [(each.name, each.sha256) for each in line]):
        step = gone.get(at)
        if step is None or step['operation'] != SET_TOLERANCE or at in seen:
            return False
        seen.add(at)
        at = next(((each['name'], each['sha256']) for each in step['reads']
                   if each['name'] == at[0]), ('', ''))
    return all(after.step is not None and steps[after.step]['operation'] == SET_TOLERANCE
               for after in line[len(held) - held[::-1].index(at):])


def _is_limit(step: Mapping[str, Any]) -> bool:
    return step['stage'] == 'combine' and step['operation'] in _LIMITS


def superseded_inputs(objects: Mapping[str, Any], record: DerivationRecord
                      ) -> dict[int, list[tuple[str, str, int, str, str]]]:
    """What each step rests on that the same derivation has made again: a product of a step here
    is stale while the last version of anything it was made from is another one.

    An object is told by what it was made of and how, and its versions by their content, so
    neither a new name nor one taken again hides that a limit, say, was done again (`_lineages`).
    A step that read the last version too used both, and one done again with the same result
    replaces nothing.

    Parameters
    ----------
    objects : mapping
        The project.
    record : DerivationRecord

    Returns
    -------
    dict of int to list
        For each step, from 0, that read something since replaced: the name and hash it read, the
        step that replaced it, and the name and hash that made. A step that only rests on what
        one of these made is reached through it (`DerivationRecord.invalidated`).
    """
    return _superseded(_by_first_names(objects, record), record._steps, gone=record._gone())[0]


def _superseded(objects: Mapping[str, Any], steps: Sequence[Mapping[str, Any]],
                lines: tuple[list[list[_Version]], list[dict[str, tuple[int, _Version]]]] | None
                = None, gone: Mapping[tuple[str, str], Mapping[str, Any]] = MappingProxyType({})
                ) -> tuple[dict[int, list[tuple[str, str, int, str, str]]], set[int]]:
    """`superseded_inputs`, and the steps that were done again themselves: a later one made
    everything they made, or, where they made nothing, ran the same on versions of the same."""
    versions, read_by = _lineages(objects, steps, gone) if lines is None else lines
    out: dict[int, list[tuple[str, str, int, str, str]]] = {}
    for k, (step, read) in enumerate(zip(steps, read_by, strict=True)):
        if step['stage'] == 'screen':
            continue                          # the last copy of a record is told of by itself
        for name, (which, version) in read.items():
            line = versions[which]
            last = line[-1]
            if any(after.step == k and before.sha256 == version.sha256
                   for before, after in itertools.pairwise(line)):
                continue                      # it changed the object in place, and is of its line
            if step.get('by_hand') and version.step is None:
                continue                      # a hand worked on the record itself, not a copy
            if step['operation'] in CHECKS and _levels_alike(line, version, steps, gone):
                continue                      # a check of levels, which a tolerance leaves alone
            if last.step is None or last.sha256 == version.sha256 \
                    or any(other == (which, last) for other in read.values()):
                continue
            out.setdefault(k, []).append((name, version.sha256, last.step, last.name,
                                          last.sha256))
    made: dict[int, list[bool]] = {}
    for held in versions:
        for version in held:
            if version.step is not None:
                made.setdefault(version.step, []).append(version is not held[-1])
    again = {k for k, replaced in made.items() if all(replaced)}
    # one that is stale, and whose work was done later on what is not, has nothing left to do again,
    # though the later one went a way of its own; what was made from it stays stale
    data_of = [{read[entry['name']][0] for entry in step['reads'] if not _beside(entry)}
               for step, read in zip(steps, read_by, strict=True)]
    again |= {k for k in out if k in made and _work_of(steps[k]) and any(
        j in made and j not in out and steps[j]['stage'] == steps[k]['stage']
        and _work_of(steps[j]) == _work_of(steps[k])
        and _done_over(steps[j], data_of[j], data_of[k], versions) for j in range(k + 1, len(steps)))}
    since: list[tuple[str, str, set[int]]] = []
    for k in range(len(steps) - 1, -1, -1):
        if k in made:
            continue
        step, work = steps[k], (steps[k]['stage'], steps[k]['operation'])
        data = {read_by[k][entry['name']][0] for entry in step['reads'] if not _beside(entry)}
        if any((stage, operation) == work and (
                later == data or _done_over(step, later, data, versions))
               for stage, operation, later in since):
            again.add(k)
        since.append((*work, data))
    return out, again


#: how a thing a step rests on stands now (`what_stands`)
STANDS, SUPERSEDED, REPLACED, SINCE_CHANGED, TAKEN_OUT, SCREENED_SINCE, GONE, LEFT = (
    'stands', 'superseded', 'replaced', 'since_changed', 'taken_out', 'screened_since', 'gone',
    'left')


class Rest(NamedTuple):
    """One thing a step rests on, and whether it still stands.

    Attributes
    ----------
    name, sha256 : str
        What the step read, as it recorded it.
    state : str
        `STANDS`; `SUPERSEDED`, a later step made what takes its place; `REPLACED`, its own step
        was done again and gave something else; `SINCE_CHANGED`, it is the replaced product as a
        step changed it afterwards; `TAKEN_OUT`, its step was; `SCREENED_SINCE`, Screen worked on
        the record again under its name; `GONE`, a step made it and it is not in the project;
        `LEFT`, it is a source that was taken out of the event since, or was made of such alone.
    now : (str, str) or None
        The name and hash of what stands in its place, which is itself while it stands; None
        where nothing does.
    by : int or None
        The step, from 0, that made what stands; None for what no step here made.
    of : tuple of str
        Of one that `LEFT`, the sources that were taken out of the event.
    """

    name: str
    sha256: str
    state: str
    now: tuple[str, str] | None
    by: int | None
    of: tuple[str, ...] = ()


def _left_the_event(objects: Mapping[str, Any], record: DerivationRecord
                    ) -> tuple[Callable[[Mapping[str, Any], str], bool],
                               dict[tuple[str, str], tuple[str, ...]]]:
    """Whether what a step read was a source of the event then and is none now, and {(name, hash):
    the sources} of each product, of a step in the record or in its history, that was made of
    nothing but such ones. One the event never listed while a step read it left nothing: whoever
    read it chose to."""
    life = objects.get(record.aliases.get(record.environment, record.environment))
    event = None if record.frozen else next(
        (each for each in getattr(life, 'events', ()) if each['name'] == record.event), None)
    listed = None if event is None else {source['object'] for source in event['sources']}

    every = [*(each['step'] for each in record._history if 'step' in each), *record._steps]
    once = {name for step in every for name in step.get('environment', {}).get('sources', ())}

    def gone(step: Mapping[str, Any], name: str) -> bool:
        return (listed is not None and name in once
                and any(entry['name'] == name for entry in step['reads'])
                and record.aliases.get(name, name) not in listed and name not in listed)

    if listed is None:
        return gone, {}

    def made_of_gone(stands_for: Collection[tuple[str, str]] | None
                     ) -> dict[tuple[str, str], tuple[str, ...]]:
        """The products made of nothing else; not those of what has another in its place that is
        not one of `stands_for`, on which their steps are done again."""
        products: dict[tuple[str, str], tuple[str, ...]] = {}

        def of_read(step: Mapping[str, Any], name: str, sha256: str) -> tuple[str, ...]:
            if gone(step, name):
                return (name,)
            now_is = None if stands_for is None else record.replaced(name, sha256)
            return () if now_is is not None and now_is != (name, sha256) \
                and now_is not in stands_for else products.get((name, sha256), ())

        more = True
        while more:
            more = False
            for step in every:
                read = {entry['name']: entry['sha256'] for entry in step['reads']}
                for k, entry in enumerate(step['produced']):
                    key = entry['name'], entry['sha256']
                    if key in products or _left_as_read(step, entry):
                        continue
                    of = [of_read(step, name, read.get(name, '')) for name in made_from(step, k)]
                    if of and all(of):
                        products[key] = tuple(dict.fromkeys(name for each in of for name in each))
                        more = True
        return products

    products = made_of_gone(None)
    if products:
        products = made_of_gone(products)
    return gone, products


def sources_left(objects: Mapping[str, Any], record: DerivationRecord, step: Mapping[str, Any]
                 ) -> list[str]:
    """The sources a step read that were taken out of the event since."""
    gone, _products = _left_the_event(objects, record)
    return [name for name in dict.fromkeys(entry['name'] for entry in step['reads'])
            if gone(step, name)]


#: the classes of source that are data of the event itself: what a form that reads sources opens
#: with ticked. A table or a prediction is added to a step by a person
MEASURED = ('field', 'lab')
#: the stages whose steps read the sources, or what was made of each of them
_READS_SOURCES = ('sources', 'screen', 'reduce', 'combine')


def _marks_outside(objects: Mapping[str, Any], record: DerivationRecord) -> list[OpenFinding]:
    """A finding for each shock a person marked by hand that is not inside its record as that is
    now: it is the person's, so it is neither moved nor dropped, and nothing can be made of it."""
    out = []
    for k, step in enumerate(record._steps):
        held = next((each for each in step.get('quality') or () if 'marks' in each), None) \
            if step.get('by_hand') else None
        name = '' if held is None else record.aliases.get(held['record'], held['record'])
        clock = getattr(objects.get(name), 'abscissa', None)
        if held is None or clock is None or not len(clock):
            continue
        first, lasts = float(clock[0]), float(clock[-1] - clock[0])
        for start, duration in held['marks']:
            if start + duration > lasts * (1 + 1e-9):
                span = f'{digits(first + start)} to {digits(first + start + duration)} s'
                out.append(OpenFinding(
                    step['stage'], _of('mark_outside', f'The shock marked by hand on {name} at '
                                       f'{span} is not inside the record, which ends at '
                                       f'{digits(first + lasts)} s now', name, span),
                    f'Mark it where it is on {name} now, which does step {k + 1} again, or remove '
                    'the step', False, 'blocks', k, about=name, kind='mark_outside', steps=(k,)))
    return out


def _own_data(event: Mapping[str, Any]) -> list[str]:
    """The sources of an event that its steps are to read: what was measured, or all of them where
    nothing was."""
    return [each['object'] for each in event['sources'] if each['class'] in MEASURED] \
        or [each['object'] for each in event['sources']]


def sources_added(objects: Mapping[str, Any], record: DerivationRecord,
                  event: Mapping[str, Any] | None) -> dict[int, list[str]]:
    """{step, from 0: the sources} added to the event after each step that reads several of its
    sources, or what was made of them, ran: it would have read them. A step recorded before a step
    said what the event listed then says nothing of it, and one that reads one thing alone is
    another source's no more than it was."""
    if record.frozen or event is None:
        return {}
    steps, wanted = record._steps, _own_data(event)
    made: set[str] = set()                      # what was made of a source, by name
    fits: set[str] = set()                      # the sources a step before took, or could have
    out: dict[int, list[str]] = {}
    for k, step in enumerate(steps):
        used = step.get('environment', {})
        read = {entry['name'] for entry in step['reads']}
        of_sources = read & (set(used.get('sources', ())) | made)
        if of_sources and step['stage'] in _READS_SOURCES:
            made |= {entry['name'] for entry in step['produced']}
        if not of_sources or step.get('by_hand') or step['stage'] not in _READS_SOURCES \
                or not {'source', 'more'} <= set(step['params']) or 'listed' not in used:
            continue
        kinds = {type(objects[called]).__name__ for each in of_sources
                 if (called := record.aliases.get(each, each)) in objects}
        fits.update(name for name in wanted if name in objects
                    and type(objects[name]).__name__ in kinds)
        since = [name for name in wanted if name in fits and name not in used['listed']
                 and name not in read]
        if since:
            out[k] = since
    return out


def sources_unread(objects: Mapping[str, Any], record: DerivationRecord,
                   event: Mapping[str, Any], specification: str) -> list[str]:
    """The sources an event lists that nothing on the way to a specification read, here or in a
    derivation it goes on from."""
    steps = record._steps
    of = (specification, *(each['name'] for each in record.sines_with(specification)))
    read = _all_behind(objects, {
        record.aliases.get(entry['name'], entry['name'])
        for k in _rests_on(steps, of) for entry in steps[k]['reads']})
    return [each['object'] for each in event['sources']
            if each['object'] not in read and each['object'] in objects]


def _came_after(record: DerivationRecord) -> Callable[[str], bool]:
    """Whether a source was added to the event after a step of the derivation that reads sources ran,
    also one done again since: no choice of that step's left it out. One the event had by then was
    there to be read, and leaving it out was somebody's choice."""
    ran = [step for step in (*record._steps, *(each['step'] for each in record._history
                                               if 'step' in each))
           if step['stage'] in _READS_SOURCES and not step.get('by_hand')
           and step.get('environment', {}).get('sources') and 'listed' in step['environment']]
    return lambda name: any(name not in step['environment']['listed'] for step in ran)


def _listed_and_not_read(objects: Mapping[str, Any], record: DerivationRecord,
                         event: Mapping[str, Any], specification: str,
                         told: Collection[str]) -> list[OpenFinding]:
    """A finding for each source added to an event after the derivation ran that a specification does
    not rest on (`_came_after`), but for those `told` already. What was measured holds the issue: a
    sheet that counts one record and an event that lists two cannot both be read. A table or a
    prediction beside it is a look, since the sheet says by itself that it was not read, and so is
    any source of one that rests on none of them, such as one typed or imported."""
    of, steps, out = _own_data(event), record._steps, []
    came_after = _came_after(record)
    reads = next((k for k, step in enumerate(steps) if step.get('environment', {}).get('sources')),
                 None)
    again = '' if reads is None else f'Do step {reads + 1} again with it, or '
    said_of = {each['object']: source_hash(each) for each in event['sources']}
    unread = sources_unread(objects, record, event, specification)
    counts = any(name not in unread for name in of)
    for name in unread:
        if name in told or not came_after(name):
            continue
        must = counts and name in of
        out.append(OpenFinding(
            'sources', _of('source_unread' if must else 'source_beside',
                           f'{name} was added after the derivation ran and is not in this '
                           'specification: no step on the way to it read it', name, said_of[name]),
            (again + 'remove it from the event with Remove Source').replace('remove', 'Remove', not again),
            not must, 'blocks' if must else 'look', about=name,
            kind='source_unread' if must else 'source_beside'))
    return out


def nothing_left(step: Mapping[str, Any], rests: Iterable[Rest]) -> bool:
    """Whether all the data a step read left the event (`LEFT`), so that there is nothing to do it
    again on."""
    beside = {entry['name'] for entry in step['reads'] if _beside(entry)}
    data = [each for each in rests if each.name not in beside]
    return bool(data) and all(each.state == LEFT for each in data)


def what_stands(objects: Mapping[str, Any], record: DerivationRecord) -> list[list[Rest]]:
    """For each step of a derivation, what it rests on and whether each of those things still
    stands: the one answer that a stale step, an open finding, Bring Up to Date, Remove Step, Undo
    and an issue all read.

    A thing is the object, told by the step that made it or the source it is, with its content as
    the check that it is unchanged. So a step done again under another name with the same result
    leaves what rests on it standing (`DerivationRecord.replace_step`), and a name taken again by
    something else does not pass for what had it.

    Parameters
    ----------
    objects : mapping
        The project.
    record : DerivationRecord

    Returns
    -------
    list of list of Rest
        Per step, in the order it read them.
    """
    steps, was_made = record._steps, record._gone()
    by_first_names = _by_first_names(objects, record)
    versions, read_by = _lineages(by_first_names, steps, was_made)
    later, _again = _superseded(by_first_names, steps, (versions, read_by), was_made)
    screened, as_screened = _over_older_data(steps)
    remade = {entry['name'] for each in record._history
              for entry in each.get('step', {}).get('produced', ())}
    maker = {(entry['name'], entry['sha256']): k for k, step in enumerate(steps)
             for entry in step['produced']}
    line_of = {(each.name, each.sha256): line for line in versions for each in line}

    def last_of(stands: tuple[str, str], k: int) -> tuple[str, str]:
        """The last version of the thing a step before `k` left, or any step but `k` itself where
        none before it did: what was made of it after `k` is no input of that step's."""
        line = [each for each in line_of.get(stands, ())
                if each.step != k and (each.step is not None or (each.name, each.sha256) == stands)]
        if maker.get(stands, -1) < k:
            line = [each for each in line if each.step is None or each.step < k] or line
        return (line[-1].name, line[-1].sha256) if line else stands

    gone_from, made_of_gone = _left_the_event(objects, record)

    out: list[list[Rest]] = []
    last: dict[str, str] = {}
    #: what the steps before made: a step that leaves its input as it was does not make its own
    before: dict[tuple[str, str], int] = {}
    for k, step in enumerate(steps):
        rows = {name: row for name, *row in later.get(k, ())}
        rests: list[Rest] = []
        for name, sha256 in dict.fromkeys((entry['name'], entry['sha256'])
                                          for entry in step['reads']):
            read = name, sha256
            state, now_is, by = STANDS, read, before.get(read, maker.get(read))
            called = record.aliases.get(name, name)
            if name in rows and not (name == rows[name][2]
                                     and steps[rows[name][1]]['stage'] == 'screen'):
                _read, by, now_called, digits = rows[name]
                state, now_is = SUPERSEDED, (now_called, digits)
                stands = record.replaced(name, sha256) if by == k else None
                if stands is not None:      # changed in place by the step itself, and made again
                    now_is, by = stands, maker.get(stands, by)
            elif (name, sha256) in was_made:
                stands = record.replaced(name, sha256)
                if stands is None:
                    state, now_is, by = TAKEN_OUT, None, None
                elif stands[1] != sha256 or step['stage'] != 'screen':
                    now_is = last_of(stands, k)
                    state, by = REPLACED, maker.get(now_is)
            elif name in remade and last.get(name, sha256) != sha256:
                state, now_is = SINCE_CHANGED, (name, last[name])
                by = maker.get(now_is)
            elif name in screened.get(k, ()):
                state, now_is = SCREENED_SINCE, (name, as_screened[name])
                by = maker.get(now_is)
            elif by is not None and by < k and called not in objects:
                state, now_is = GONE, None
            of = (name,) if gone_from(step, name) else made_of_gone.get(read, ()) \
                if now_is is None or now_is in made_of_gone else ()
            if of:
                state, now_is = LEFT, None
            rests.append(Rest(name, sha256, state, now_is, by, of))
        out.append(rests)
        last.update({entry['name']: entry['sha256'] for entry in step['produced']})
        before.update({(entry['name'], entry['sha256']): k for entry in step['produced']})
    return out


def resting_on(objects: Mapping[str, Any], record: DerivationRecord, first: Collection[int],
               stands: Sequence[Sequence[Rest]] | None = None) -> list[int]:
    """These steps, from 0, and every other that rests on what one of them made, or on what is to
    be made again in its place: what runs when they are done again."""
    stands = what_stands(objects, record) if stands is None else stands
    makers = _makers(record._steps)
    out, more = set(first), True
    while more:
        more = False
        for k, rests in enumerate(stands):
            if k not in out and any(
                    each.by in out and each.by != k
                    or _last_maker(record._steps, makers, k, each.name) in out for each in rests):
                out.add(k)
                more = True
    return sorted(out)


def _left_aside(steps: Sequence[Mapping[str, Any]], k: int, rests: Collection[int]) -> bool:
    """Whether step `k` is of a chain beside the one that `rests` names: that one has a step of the
    same operation, on something else."""
    return any(steps[j]['operation'] == steps[k]['operation']
               and steps[j]['stage'] == steps[k]['stage'] for j in rests)


def _stale_steps(objects: Mapping[str, Any], record: DerivationRecord,
                 rests: Collection[int]) -> list[OpenFinding]:
    """A finding for each step that rests on what does not stand any more (`what_stands`): what
    the derivation has since made again, which nobody can accept, whoever accepted it in an
    earlier version, since only doing the step again clears it; and what a step no longer in the
    record made. It names the step, what it read and what stands in its place. What Screen changed
    in place under one name is told where that is (`_screened_since`), and a product that is not in
    the project by `_products_deleted`."""
    steps, was_made = record._steps, record._gone()
    _later, again = _superseded(_by_first_names(objects, record), steps, gone=was_made)
    out, since = [], []

    def said_of(each: Rest) -> str:
        assert each.now is not None
        now_called, now_is = each.now
        if now_called == each.name and each.by is None:
            return f'{each.name} ({each.sha256[:8]}) as it was before it was made again ' \
                   f'({now_is[:8]})'
        if each.by is None:
            return f'{each.name} ({each.sha256[:8]}), which was replaced with {now_called} ' \
                   f'({now_is[:8]})'
        if now_called == each.name:
            return f'{each.name} ({each.sha256[:8]}) as it was before step {each.by + 1} made it ' \
                   f'again ({now_is[:8]})'
        return f'{each.name} ({each.sha256[:8]}), which step {each.by + 1} replaced with ' \
               f'{now_called} ({now_is[:8]})'

    for k, held in enumerate(what_stands(objects, record)):
        if k not in rests and (k in again or _left_aside(steps, k, rests)):
            continue                # its work was done later, or it is of a chain left aside
        superseded = [each for each in held if each.state == SUPERSEDED]
        if superseded:
            after = [j + 1 for j in record.invalidated({}, [k]) if j != k]
            out.append(OpenFinding(
                steps[k]['stage'], _of(
                    'step_stale', f'Step {k + 1} is stale: it rests on '
                    + ' and on '.join(map(said_of, superseded)), k + 1,
                    [(each.name, each.sha256, each.by, *(each.now or ())) for each in superseded]),
                f'Do step {k + 1} again from ' + ' and '.join(dict.fromkeys(
                    each.now[0] for each in superseded if each.now)), False, step=k,
                effect='' if not after else
                f'Step{"s" * (len(after) != 1)} {", ".join(map(str, after))} '
                f'rest{"s" * (len(after) == 1)} on what it made.', kind='step_stale'))
        said, clears, facts = [], [], []
        for each in held:
            if each.state == TAKEN_OUT:
                said.append(f'{each.name} ({each.sha256[:8]}), whose step was taken out')
                facts.append((each.name, each.sha256))
                clears.append(f'Do step {k + 1} again from something else, or take it out too')
            elif each.state == REPLACED and each.now is not None:
                said.append(said_of(each._replace(by=None)))
                facts.append((each.name, each.sha256, *each.now))
                clears.append(f'Do step {k + 1} again from {each.now[0]}')
            elif each.state == SINCE_CHANGED and each.now is not None:
                said.append(f'{each.name} ({each.sha256[:8]}), and it was made again since '
                            f'({each.now[1][:8]})')
                facts.append((each.name, each.sha256, each.now[1]))
                clears.append(f'Do step {k + 1} again')
            elif each.state == LEFT and (each.name, each.sha256) in was_made:
                said.append(f'{each.name} ({each.sha256[:8]}), made of '
                            f'{" and ".join(each.of)}, which left the event')
                facts.append((each.name, each.sha256, 'left'))
                clears.append(f'Do step {k + 1} again without {each.name}')
        if said:
            kind = 'input_taken_out' if any(each.state == TAKEN_OUT for each in held) \
                else 'step_stale'
            since.append(OpenFinding(steps[k]['stage'], _of(
                kind, f'Step {k + 1} is stale: it rests on ' + ' and on '.join(said), k + 1, facts),
                clears[0], True, step=k, kind=kind))
    return out + since


def _products_deleted(objects: Mapping[str, Any], record: DerivationRecord) -> list[OpenFinding]:
    """A finding for each product a later step read that is not in the project now: a deleted
    input is as changed as a replaced one, and what was made from it cannot be made again."""
    steps, made, readers = record._steps, {}, {}
    for k, step in enumerate(steps):
        for entry in step['reads']:
            name = record.aliases.get(entry['name'], entry['name'])
            if entry['name'] in made and name not in objects:
                readers.setdefault(entry['name'], []).append(k)
        made.update({entry['name']: k for entry in step['produced']})
    out = []
    for name, reading in readers.items():
        k, said = made[name], ', '.join(str(each + 1) for each in reading)
        out.append(OpenFinding(
            steps[reading[0]]['stage'], _of(
                'product_missing', f'{name}, which step {k + 1} made and step'
                f'{"s" * (len(reading) != 1)} {said} read, is not in the project',
                name, k + 1, reading),
            f'Do step {k + 1} again', True, step=reading[0], kind='product_missing',
            steps=tuple(reading)))
    return out


def _screened_since(objects: Mapping[str, Any], record: DerivationRecord,
                    rests: Collection[int]) -> list[OpenFinding]:
    """A finding for each step that rests on a record as it was before Screen worked on it again
    under its name (`_over_older_data`). Nobody can accept one, as for one that is stale."""
    steps = record._steps
    direct, now = _over_older_data(steps)
    if not direct:
        return []
    again = {k for k in direct if any(
        (later['stage'], later['operation']) == (steps[k]['stage'], steps[k]['operation'])
        and direct[k] <= {entry['name'] for entry in later['reads']}
        and (steps[k].get('by_hand') or not later.get('by_hand'))
        for at, later in enumerate(steps) if at > k and at not in direct)}
    worked = sorted({name for each in direct.values() for name in each})
    content = _content({now[name] for name in worked})
    after = record.invalidated({}, sorted(direct))
    left = set(after) - (_stand_ins(steps, after, objects) - set(rests))
    return [OpenFinding(
        steps[k]['stage'], _of(
            'screened_since', f'Step {k + 1} rests on {", ".join(worked)} as it was before it '
            f'was worked on at Screen ({content})', k + 1, worked, content),
        'Do the step again', False, step=k, kind='screened_since') for k in sorted({*direct, *left} - again)]


def _products_changed(objects: Mapping[str, Any], record: DerivationRecord,
                      outside: Sequence[tuple[str, int, int, str, str]]
                      ) -> list[tuple[str, OpenFinding]]:
    """What the derivation made that is not as its step left it, by name, with the finding of each:
    one that a step recorded by hand says can be accepted, any other cannot. `outside` is
    `_changed_outside`, which tells those a later step read so."""
    from .environment import content_hash

    steps, out = record.steps, []
    told = {(name, k, sha256) for name, k, _j, sha256, _finding in outside}
    # as an operation left it: one recorded by hand says a change, and does not make it good, but
    # for one that says the marks it put on a record
    latest = {entry['name']: (k, entry['sha256'])
              for by_hand in (True, False) for k, step in enumerate(steps)
              for entry in step['produced'] if by_hand == (
                  bool(step.get('by_hand')) and entry['name'] not in marked_by_hand(step))}
    # an earlier step done again made it anew, over what a later one had changed in place: that one
    # is stale, and nobody changed anything outside
    gone = record._gone()
    ours = {(entry['name'], entry['sha256']) for step in steps for entry in step['produced']
            if not step.get('by_hand')}
    for name, (k, recorded) in latest.items():
        if name not in objects or (found := content_hash(objects[name])) == recorded \
                or (name, k, found) in told:
            continue
        if (name, found) in ours and any((entry['name'], entry['sha256']) in gone
                                         for entry in steps[k]['reads'] if entry['name'] == name):
            continue
        stands = next((j for j in reversed(range(k)) if not steps[j].get('by_hand')
                       and any((entry['name'], entry['sha256']) == (name, found)
                               for entry in steps[j]['produced'])), None)
        said = next((j for j in range(len(steps) - 1, k, -1) if steps[j].get('by_hand')
                     and {'name': name, 'sha256': found}.items() <= next(
                         (each for each in steps[j]['produced'] if each['name'] == name),
                         {}).items()), None)
        words = f'{name} changed since step {k + 1} made it ({found[:8]})'
        does, facts, lost = 'Record the change as a step, or do the step again', [], (k,)
        if stands is not None:
            # every step that worked on it since is to be done again, and not the last alone
            lost = tuple(j for j in range(stands + 1, k + 1) if not steps[j].get('by_hand')
                         and any(entry['name'] == name for entry in steps[j]['produced']))
            numbers = ' and '.join(', '.join(str(j + 1) for j in lost).rsplit(', ', 1))
            which = f'step{"s" * (len(lost) > 1)} {numbers}'
            words = (f'{name} is as step {stands + 1} made it, without what {which} did to it '
                     f'({found[:8]})')
            does, facts = f'Do {which} again', ['as of', stands + 1]
        elif said is not None:
            words = f'{words}, as step {said + 1}, recorded by hand, says'
            does, facts = 'Do the step again', ['by hand', said + 1]
        out.append((name, OpenFinding(
            steps[k]['stage'], _of('product_changed', words, name, k + 1, found, *facts), does,
            stands is None and said is not None, step=k, steps=lost if len(lost) > 1 else (),
            kind='product_changed')))
    return out


def stale_product(objects: Mapping[str, Any], record: DerivationRecord, name: str) -> list[str]:
    """The findings, in words, for which an object a derivation made is not to be used: a step it
    rests on is stale (`superseded_inputs`), or it or what those steps read is not as its step left
    it (`_products_changed`), which nobody can accept. Empty for one that is not stale, and for what
    an issued record issued, whose issue asked."""
    if name in _issued_by(record):
        return []
    rests = _rests_on(record._steps, name)
    used = {record.aliases.get(each, each) for each in (
        name, *(entry['name'] for k in rests for entry in record._steps[k]['reads']))}
    return [each.words for each in (*_screened_since(objects, record, rests),
                                      *(
                                          found for found in _stale_steps(objects, record, rests)
                                          if not found.accepts))
            if each.step in rests] + [
        each.words for called, each in _products_changed(
            objects, record, _changed_outside(objects, record) if rests else ())
        if each.step in rests and not each.accepts and called in used]


def _issued_by(record: DerivationRecord) -> set[str]:
    """The specification a record issued and the sines that go with it, as its steps name them."""
    made = record.specification if record.frozen else None
    return set() if made is None else {
        made['name'], *(each['name'] for each in record.sines_with(made['name']))}


def stale_in(objects: Mapping[str, Any], name: str, *, _seen: tuple[str, ...] = ()) -> list[str]:
    """`stale_product` of an object by the name it has now, whatever derivation made it: what
    everything that takes a specification out of a project asks first. One that a derivation
    issued stays what was issued while the next revision goes on from it; any other is of the
    last derivation that made it. One no derivation made is a copy where it holds what one did,
    and is as stale as what it is a copy of. What was made of one outside a derivation, or is a
    copy of one edited since, is as stale as that (`core.made_from`)."""
    made = []
    for record in objects.values():
        if not isinstance(record, DerivationRecord):
            continue
        was = {now: then for then, now in record.aliases.items()}.get(name, name)
        if was in _issued_by(record):
            return []
        if any(entry['name'] == was for step in record._steps for entry in step['produced']):
            made.append((record, was))
    if not made and getattr(objects, 'issued_as', lambda _name: None)(name) is not None:
        return []                               # its derivation has left the project
    from .made_from import links_of, stale_links

    if made:
        record, was = made[-1]
        # what no step made and the project keeps the origin of: a stale one edited, and read here
        outside = {record.aliases.get(entry['name'], entry['name'])
                   for k in _rests_on(record._steps, was) for entry in record._steps[k]['reads']}
        return stale_product(objects, record, was) or [
            f'It rests on {each}. {said}' for each in sorted(outside)
            for said in stale_links(objects, links_of(objects, each))]
    return (_drawn_from_stale(objects, name, (*_seen, name)) or _stale_copy(objects, name)
            or stale_links(objects, links_of(objects, name)))


def _drawn_from_stale(objects: Mapping[str, Any], name: str, seen: tuple[str, ...]) -> list[str]:
    """`stale_in` of an object made outside a derivation, such as a signal generated from a
    specification or one moved to other DOFs: what that says of the one the project keeps it was
    made from (`Project.provenance`)."""
    drawn = getattr(objects, 'provenance', {}).get(name) or {}
    source = drawn.get('source')
    if source not in objects or source in seen:
        return []
    done, again = (('generated', 'generate') if drawn.get('verb') == 'generate_signal'
                   else ('made', 'make'))
    return [f'It was {done} from {source}: {each}; {again} it again from what takes the place '
            f'of {source}' for each in stale_in(objects, source, _seen=seen)]


def _stale_copy(objects: Mapping[str, Any], name: str) -> list[str]:
    """`stale_in` of an object no derivation made: what the last derivation to make one with its
    content says of that; empty where none did, or issued it."""
    from .environment import content_hash

    found: dict[str, list[str]] = {}
    for record in objects.values():
        if isinstance(record, DerivationRecord):
            issued = _issued_by(record)
            for each in (each for step in record._steps for each in step['produced']):
                if each['name'] in issued:
                    found[each['sha256']] = []
                elif each['sha256'] not in found or found[each['sha256']]:
                    found[each['sha256']] = stale_product(objects, record, each['name'])
    # an object is read whole to be hashed, so only where there is something to find
    return found.get(content_hash(objects[name]), []) if any(found.values()) else []


def put_right(stale: Sequence[str]) -> str:
    """What makes an object current again, for one that is stale in these words (`stale_in`)."""
    from .made_from import REMOVED

    return ('Derive it again' if stale and all(each.endswith(REMOVED) for each in stale)
            else 'Run Bring Up to Date, or do the step again')


def refuse_stale(objects: Mapping[str, Any], name: str) -> None:
    """Raise ValueError, in the words of the findings, for an object that rests on what its
    derivation has made again or something else has changed (`stale_in`), or that is issued only by the word of an import
    that waits for a person (`core.brought_in`)."""
    for called, held in objects.items():
        if isinstance(held, DerivationRecord) and waits(held) and name in {
                held.aliases.get(each, each) for each in _issued_by(held)}:
            refuse_waiting(called, held)
        if isinstance(held, Environment) and waits(held) and any(
                name == each['specification'] for entry in held.specifications
                for each in entry['revisions']):
            refuse_waiting(called, held)
    stale = stale_in(objects, name)
    if stale:
        raise ValueError(f'{name} is not to be used. {"; ".join(stale)}. {put_right(stale)}: '
                         'nobody can accept this')


class End(NamedTuple):
    """A product of a derivation that an issue could take.

    Attributes
    ----------
    name : str
        What it is called now.
    step : int
        The step that made it, from 0.
    after : tuple of (str, int)
        What was made after it in its place, by name now and step: from it, or
        by its step done again. Empty for an end of a chain.
    """

    name: str
    step: int
    after: tuple[tuple[str, int], ...] = ()


def products(objects: Mapping[str, Any], record: DerivationRecord,
             kinds: type | tuple[type, ...]) -> list[End]:
    """Every object of these kinds that a step made and the project holds, in the order made, each
    with what the derivation went on to: the products that rest on it, and the version that
    replaced it when its step was done again (`_lineages`, by which a step is stale too). The sines
    a floor is issued with are part of the floor."""
    steps = record._steps
    makers = _makers(steps)
    made = {name: _last_maker(steps, makers, len(steps), name) for name in makers}
    called = {name: record.aliases.get(name, name) for name in made}
    held = {name: k for name, k in made.items()
            if k is not None and isinstance(objects.get(called[name]), kinds)}
    beside = {each['name'] for name in held for each in record.sines_with(name)}
    held = {name: k for name, k in held.items() if name not in beside}

    def behind(name: str, k: int) -> set[tuple[str, int]]:
        out: set[tuple[str, int]] = set()
        waiting = [(name, k)]
        while waiting:
            of, at = waiting.pop()
            i = [entry['name'] for entry in steps[at]['produced']].index(of)
            said = set(made_from(steps[at], i)) & {each['name'] for each in steps[at]['reads']} \
                or {each['name'] for each in steps[at]['reads'] if not each.get('role')}
            for entry in steps[at]['reads']:
                each = entry['name']
                maker = _maker_of(steps, makers, at, entry) if each in said else None
                if maker is not None and (each, maker) not in out:
                    out.add((each, maker))
                    waiting.append((each, maker))
        return out

    after: dict[str, list[tuple[str, int]]] = {name: [] for name in held}
    for name, k in held.items():
        for other, _at in behind(name, k):
            if other in held and other != name:
                after[other].append((called[name], k))
    for line in filter(None, _lineages(_by_first_names(objects, record), steps, record._gone())[0]):
        last = line[-1]
        for version in line[:-1]:
            if last.name in held and version.name in held and version.name != last.name \
                    and version.step == held[version.name] and last.step == held[last.name]:
                after[version.name].append((called[last.name], held[last.name]))
    return sorted((End(called[name], k, tuple(sorted(set(after[name]), key=lambda each: each[1])))
                   for name, k in held.items()), key=lambda each: each.step)


def ends_of_chain(objects: Mapping[str, Any], record: DerivationRecord,
                  kinds: type | tuple[type, ...]) -> list[End]:
    """The products (`products`) nothing was made after: what an issue takes when there is one and
    none is named."""
    return [each for each in products(objects, record, kinds) if not each.after]


class _Stand(dict):
    """The objects of a project with one record in place of another, and what the findings ask of a
    project beside them."""

    def __init__(self, objects: Mapping[str, Any], record: Any, stand: Any) -> None:
        super().__init__((name, stand if obj is record else obj) for name, obj in objects.items())
        self.provenance: Mapping[str, Any] = getattr(objects, 'provenance', {})
        if hasattr(objects, 'names_behind'):
            self.names_behind: Callable[[str], list[str]] = objects.names_behind


def standing_at_issue(objects: Mapping[str, Any], record: DerivationRecord, environment: Any,
                      event: Mapping[str, Any] | None, specification: str
                      ) -> list[tuple[OpenFinding, dict[str, Any] | None]]:
    """Each finding of what an open record made that is open now, with None, and each a person
    accepted, with the acceptance."""
    left = {each.finding for each in open_findings(objects, record, environment, event,
                                                   specification)}
    bare = copy.deepcopy(record)
    bare._acceptances = []
    out: list[tuple[OpenFinding, dict[str, Any] | None]] = []
    for each in open_findings(_Stand(objects, record, bare), bare, environment, event,
                              specification):
        given = None if each.finding in left else next(
            (held for held in reversed(record.acceptances)
             if accepts(held, each.finding, each.of)), None)
        if each.finding in left or given is not None:
            out.append((each, given))
    return out


def acceptance_kept(given: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """What an issue keeps of an acceptance: who, when, why, and the revision it came from."""
    return None if given is None else {
        key: given[key] for key in ('by', 'at', 'text', 'carried_from') if key in given}


def findings_at_issue(objects: Mapping[str, Any], record: DerivationRecord, environment: Any,
                      event: Mapping[str, Any] | None, specification: str, approved_by: str = '',
                      standing: Iterable[tuple[OpenFinding, dict[str, Any] | None]] | None = None
                      ) -> list[dict[str, Any]]:
    """Everything an issue knows of: each finding open now, and each a person accepted.
    `standing` is `standing_at_issue` of the same, where the caller has it.

    Returns
    -------
    list of dict
        `id` (`finding_id`), `key` (`FindingName`, for one that has it), `kind`, `stage`, `step` (from 0, or None), `steps` (every step that
        raised it), `finding` (its words), `said` (those words with their units), `effect`, `action`, `severity`, and `accepted`: None while it is open, or `by`, `at` and
        `text`, why in their words, with `carried_from` for one of an earlier revision. What an
        agent chose and `approved_by` approves with the issue has that name as `approved_by`.
    """
    if standing is None:
        standing = standing_at_issue(objects, record, environment, event, specification)
    out = []
    for each, given in standing:
        out.append({
            'id': each.id, 'kind': each.kind, 'stage': each.stage,
            'step': each.step, 'steps': list(each.steps), 'finding': str(each.finding),
            **({'key': key} if (key := getattr(each.finding, 'key', '')) else {}),
            'said': each.words, 'effect': each.effect,
            'action': each.action, 'severity': each.severity,
            'accepted': acceptance_kept(given),
            **({'approved_by': approved_by} if approved_by and each.kind == 'agent_chose'
               else {})})
    return out


def findings_since_issue(objects: Mapping[str, Any], record: DerivationRecord
                         ) -> dict[str, list[str]] | None:
    """What the findings of an issued record are now against those it was issued with: `new`, those
    found now and not then, and `gone`, those of then not found now, each in words with the names
    of now. None for a record that is open or keeps none."""
    if record.issued is None or record.specification is None or 'findings' not in record.issued:
        return None
    stand = copy.deepcopy(record)
    stand.revision = stand.issued = stand.specification = stand.event_held = stand._seal = None
    renames = {old: new for old, new in record.aliases.items() if old != new}
    stand.aliases, stand.event_names = {}, {}
    said = [copy.deepcopy(each) for each in record.issued['findings']
            if 'approved_by' not in each]
    stand._acceptances += [{'finding': each['finding'], 'by': '', 'text': '',
                            **({'key': each['key']} if 'key' in each else {})} for each in said]
    first = len(record._acceptances)
    # through names nothing has, so two that swapped do not meet
    for k, old in enumerate(renames):
        stand.rename_source(old, f'\0{k}')
    for k, new in enumerate(renames.values()):
        stand.rename_source(f'\0{k}', new)
    events = {old: new for old, new in record.event_names.items() if old != new}
    for k, old in enumerate(events):
        stand.rename_event(old, f'\0{k}')
    for k, new in enumerate(events.values()):
        stand.rename_event(f'\0{k}', new)
    then = stand._acceptances[first:]
    stand._acceptances = []
    life = objects.get(stand.environment)
    event = None if life is None else next(
        (each for each in life.events if each['name'] == stand.event), None)
    found = [each.finding for each in open_findings(
        _Stand(objects, record, stand), stand, life, event,
        record.aliases.get(record.specification['name'], record.specification['name']))
        if each.kind not in ('agent_chose', 'revision_since', 'person_set_undone')]
    return {'new': [each for each in found if not any(accepts(held, each, ()) for held in then)],
            'gone': [held['finding'] for held in then
                     if not any(accepts(held, each, ()) for each in found)]}


def sources_hash(event: Mapping[str, Any]) -> str:
    """The SHA-256 of what an event says of all its sources together."""
    return digest(sorted(source_hash(source) for source in event['sources']))


def _life_changed(steps: Sequence[Mapping[str, Any]], environment: Any, own: str,
                  names: Mapping[str, str] | None = None) -> list[tuple[int, str, str]]:
    """(step, event, what is said) for each event of a life, other than the
    derivation's `own`, whose duration or count is not what a step used, or
    which says something else of its sources: an `event` in the step's
    quality. `names` has what an event is called now (`event_names`)."""
    now_held = {event['name']: event for event in environment.events}
    out = []
    for k, step in enumerate(steps):
        for entry in step.get('quality', ()):
            used = entry.get('event')
            if not isinstance(used, Mapping) or used.get('name') == own:
                continue
            called = (names or {}).get(used['name'], used['name'])
            event = now_held.get(called)
            now_is = (None if event is None else
                      (float(event['duration_s']), float(event['occurrences'])))
            if now_is != (float(used['duration_s']), float(used['occurrences'])):
                out.append((k, called, _of(
                    'life_changed', f'The event {called} was changed after step {k + 1} used it ('
                    + ('not listed now' if now_is is None else
                       f'{lasting(now_is[0])}, {now_is[1]:g} times now') + ')',
                    'event', called, k + 1, now_is)))
            elif event is not None and used.get('sources', sources_hash(event)) not in (
                    sources_hash(event), sources_hash({'sources': [
                        before_origin(each) for each in event['sources']]})):
                out.append((k, called, _of(
                    'life_changed', f'What the event {called} says of its sources was changed after '
                    f'step {k + 1} used it ({sources_hash(event)[:8]})',
                    'sources', called, k + 1, sources_hash(event))))
    return out


def event_of(record: DerivationRecord, environment: Any) -> str:
    """What the event a record is of is called now: an issued record keeps the name it had, and
    the list of what was issued follows a rename."""
    if not record.frozen:
        return record.event
    own = record.sha256
    return next((issued['event'] for issued in environment.specifications
                 if any(each['record_sha256'] == own for each in issued['revisions'])),
                record.event_now(record.event))


#: what an event says for itself, in the words a change of it is told in
_SAYS = (('kind', 'its kind'), ('duration_s', 'its duration in seconds'),
         ('occurrences', 'its occurrences'), ('location', 'its location'))


def life_since(record: DerivationRecord, environment: Any) -> list[str]:
    """What of a service life an issued record rests on is not as it was when it was issued, in
    words that name the event: what its own event says and its sources, by content so that a
    rename is no change, and any other event a step used. Empty for a record not issued, for one a
    later revision stands in place of, and once a change is undone."""
    held = record.event_held
    if not record.frozen or held is None or environment.superseded_by(
            {'record_sha256': record.sha256}) is not None:
        return []
    called = event_of(record, environment)
    event = next((each for each in environment.events if each['name'] == called), None)
    if event is None:
        return [f'the event {called} is not listed now']
    then, now = ([KIND_LABELS.get(of.get(key), 'blank').lower() if key == 'kind' else of.get(key) or 'blank'
                  for key, _said in _SAYS] for of in (held, event))
    apart = [f'{said} went from {before} to {after}'
             for (_key, said), before, after in zip(_SAYS, then, now, strict=True)
             if before != after]
    # who measured or simulated one was not read by a step: `origin_since` says it
    then, now = ([(record.aliases.get(each['object'], each['object']),
                   source_hash(before_origin(each))) for each in of['sources']]
                 for of in (held, event))
    for each in list(then):
        same = next((other for other in now if other == each), None) or next(
            (other for other in now if other[1] == each[1] and other not in then), None)
        if same is not None:
            then.remove(each)
            now.remove(same)
    names = dict(now)
    apart += [f'what it says of {name} was changed' if name in names else
              f'{name} is no longer a source' for name, _hash in then]
    apart += [f'{name} is a source now' for name in names if name not in dict(then)]
    # each step that used an event found the same of it: once, with no step and no digits, which
    # tell one finding from another and a reader nothing
    others = dict.fromkeys(re.sub(r' \([0-9a-f]{8}\)$', '', re.sub(r' after step \d+ used it', '', said))
                           for _k, _name, said in _life_changed(
                               record.steps, environment, record.event, record.event_names))
    return ([f'the event {called}: {", ".join(apart)}'] if apart else []) + [
        said[0].lower() + said[1:] for said in others]


def origin_since(record: Any, objects: Mapping[str, Any]) -> list[str]:
    """In words, each source whose origin was stated, or stated otherwise, since a record was issued.
    No step read it, so nothing is to be done again; but the sheet of the revision says what was
    said at the issue. Empty for one not issued, or that another took the place of."""
    life = objects.get(record.aliases.get(record.environment, record.environment)) \
        if isinstance(record, DerivationRecord) and record.frozen else None
    if life is None or record.event_held is None \
            or life.superseded_by({'record_sha256': record.sha256}) is not None:
        return []
    called = event_of(record, life)
    event = next((each for each in life.events if each['name'] == called), None)
    now = {each['object']: each for each in ([] if event is None else event['sources'])}
    out = []
    for held in record.event_held['sources']:
        name = record.aliases.get(held['object'], held['object'])
        source = now.get(name)
        if source is not None and source_hash(source) != source_hash(held) \
                and source_hash(before_origin(source)) == source_hash(before_origin(held)):
            out.append(f'The origin of {name} was changed since issue. No step is to be done again; '
                       f'revision {record.revision} and its sheet keep what was said at the issue, '
                       'and a new revision is needed to say otherwise')
    return out


def resting(project: Any) -> dict[str, str]:
    """{name: the issue, in words} of each object an issued revision rests on, the first of them."""
    return {name: of[0] for name, of in issues_resting(project).items()}


def issues_resting(project: Any) -> dict[str, list[str]]:
    """{name: each issue, in words} of each object an issued revision rests on."""
    out: dict[str, list[str]] = {}
    for held, record in project.items():
        if isinstance(record, DerivationRecord) and record.specification is not None:
            of = f'{at_revision(record.specification["name"], record.revision)}, issued from {held}'
            for each in record.rests_on():
                if of not in (held_by := out.setdefault(each, [])):
                    held_by.append(of)
    return out


def since_issue(record: DerivationRecord, objects: Mapping[str, Any]) -> list[str]:
    """What an issued record rests on that is not as it was when it was issued, in words that name
    it: the objects its steps read, made or could look up, and its service life (`life_since`).
    What a person accepted as changed before the issue is as it was. What was issued itself is
    told by `Environment.issued_state`. Empty as `life_since` is."""
    life = objects.get(record.aliases.get(record.environment, record.environment))
    if not record.frozen or life is None or life.superseded_by(
            {'record_sha256': record.sha256}) is not None:
        return []

    def accepted(digits: str) -> bool:
        return any(f'({digits})' in each['finding'] for each in record.acceptances)

    def now(name: str) -> str | None:
        called = record.aliases.get(name, name)
        return content_hash(objects[called]) if called in objects else None

    hashes, steps = record.current_inputs(objects), record.steps
    for name in record.changed_in_place(hashes):
        del hashes[name]
    then = record.inputs()
    apart: dict[str, list[str]] = {}
    for name, found in hashes.items():
        if found != then[name] and not (found and accepted(found[:8])):
            apart.setdefault('is not in the project' if found is None else 'was changed',
                             []).append(record.aliases.get(name, name))
    if apart and accepted(_content(hashes.values())):
        apart = {}
    issued = record.specification['name'] if record.specification else ''
    own = {issued, *(each['name'] for each in record.sines_with(issued))}
    made = {entry['name']: entry['sha256'] for step in steps for entry in step['produced']}
    for name, sha256 in made.items():
        found = now(name)
        # one taken away is no edit: what came of it is in the record
        if name not in own and found not in (None, sha256) and not accepted(found[:8]):
            apart.setdefault('made on the way to it, was changed', []).append(
                record.aliases.get(name, name))
    linked = {entry['name']: entry['sha256'] for step in steps for entry in step.get('linked', ())}
    for name, sha256 in linked.items():
        if name in made or name in then:
            continue
        found = now(name)
        if found != sha256 and not accepted('not in the project' if found is None else found[:8]):
            apart.setdefault('linked to what it read, ' + (
                'is not there now' if found is None else 'was changed'), []).append(
                    record.aliases.get(name, name))
    return [_of_all(names, what) for what, names in apart.items()] + life_since(record, life)


def _of_all(names: Sequence[str], what: str) -> str:
    """One thing that is so of several objects, in one line: "A, B and C were changed"."""
    if len(names) > 1:
        what = re.sub(r'\bis not\b', 'are not', what).replace('was changed', 'were changed')
    most = 6
    listed = f'{", ".join(names[:most])} and {len(names) - most} more' if len(names) > most + 1 \
        else ' and '.join(filter(None, [', '.join(names[:-1]), names[-1]]))
    return f'{listed}, {what}' if ', ' in what else f'{listed} {what}'


def since_said(since: Sequence[str]) -> list[str]:
    """What `since_issue` found, as the one line a list of issued revisions has room for; empty
    for none."""
    return [f'Its inputs changed since issue: {"; ".join(since)}'] if since else []


def _content(hashes: Iterable[str | None]) -> str:
    """Eight digits of what these objects hold, whatever they are called, so
    what was accepted of them stands when one is renamed."""
    return digest(sorted(each or '' for each in hashes))[:8]


def findings(objects: Mapping[str, Any], record: DerivationRecord | None,
             environment: Any = None, event: Mapping[str, Any] | None = None,
             specification: str | None = None) -> list[tuple[str, str, str, bool]]:
    """What waits for a person in a derivation, in the order of the stages:
    those of `open_findings` that block an issue. A record is not issued
    while one waits (`Project.issue_derivation`).

    Parameters
    ----------
    objects, record, environment, event, specification
        As `open_findings` takes them.

    Returns
    -------
    list of (str, str, str, bool)
        The stage, the finding, what is done about it unless a person says
        otherwise, and whether accepting it by name settles it. One
        accepted in the record no longer waits.
    """
    return [each[:4] for each in open_findings(objects, record, environment, event,
                                                 specification)
            if each.severity == 'blocks']


def _stand_ins(steps: Sequence[Mapping[str, Any]], stale: Collection[int],
               objects: Mapping[str, Any]) -> set[int]:
    """Those of the stale steps a later step stands in for: the same
    operation run again at the same stage, on what the stale one read, on
    what a stand-in made in its place, or, when nothing it read is in the
    project any more, on anything. Run on another record it is other work, and
    stands in for nothing, and one recorded by hand stands in for no
    operation's."""
    instead: dict[str, set[str]] = {}
    out = set()
    for k in sorted(stale):
        step = steps[k]
        read = {entry['name'] for entry in step['reads']}
        wanted = read | {name for each in read for name in instead.get(each, ())}
        free = not any(name in objects for name in read)
        again = [j for j in range(k + 1, len(steps)) if j not in stale
                 and steps[j]['stage'] == step['stage']
                 and steps[j]['operation'] == step['operation']
                 and (step.get('by_hand') or not steps[j].get('by_hand'))
                 and (free or wanted & {entry['name'] for entry in steps[j]['reads']})]
        if again:
            out.add(k)
            made = {entry['name'] for j in again for entry in steps[j]['produced']}
            for entry in step['produced']:
                instead.setdefault(entry['name'], set()).update(made)
    return out


def _links_changed(objects: Mapping[str, Any], steps: Sequence[Mapping[str, Any]]
                   ) -> dict[tuple[str, str | None], list[int]]:
    """{(name, hash now): steps} of what a step could look up from what it
    read (its `linked`: a geometry, a channel table, a shape set) and is not now
    as it was then; None for one that is gone. One a later step of the
    derivation left as it is now has not changed since."""
    now_there: dict[str, str | None] = {}
    out: dict[tuple[str, str | None], list[int]] = {}
    for k, step in enumerate(steps):
        for entry in step.get('linked', ()):
            name = entry['name']
            if name not in now_there:
                now_there[name] = content_hash(objects[name]) if name in objects else None
            found = now_there[name]
            if found == entry['sha256'] or any(
                    made['name'] == name and made['sha256'] == found
                    for later in steps[k + 1:] if not later.get('by_hand')
                    for made in later['produced']):
                continue
            out.setdefault((name, found), []).append(k)
    return out


def _replicated(steps: Sequence[Mapping[str, Any]], specification: str | None) -> bool:
    """Whether the last step that made `specification` plays a record as it was measured."""
    made = next((step for step in reversed(steps) if any(
        entry['name'] == specification for entry in step['produced'])), None)
    return made is not None and made['operation'] in (
        'project.replication_reference', 'project.replicate_shock')


def settled_in_use(record: DerivationRecord, specification: str | None = None
                   ) -> Callable[[Mapping[str, Any], Mapping[str, Any], SpecifyFinding],
                                 dict[str, Any] | None]:
    """What says how a finding on one channel of a record was settled by what
    the steps a specification rests on did with it, as their quality has it.

    `left_out` lists the 'record, channel' that somebody left out, which
    settles every finding on it unless another of those steps has it among
    its `used`. `covers` is a mapping for each one used although rejected:
    `of`, the 'record, channel'; `condition`, what a person accepted to use
    it; and `titles`, the kinds of finding that names. It holds for the
    content the step read, and only while the acceptance is in the record.

    Parameters
    ----------
    record : DerivationRecord
    specification : str, optional
        The specification; every step is read when omitted.

    Returns
    -------
    callable
        Of a step, one of its quality entries and a finding of that: a
        mapping of `how` ('left out' or 'restored'), `at`, and `by`, who
        left it out as the step has it (`choice`) or the person who
        accepted; None for one nothing settled.
    """
    steps = record.steps
    read_of = _rests_on(steps, specification) or range(len(steps))
    accepted = {each['finding']: each for each in reversed(record.acceptances)}
    out: dict[str, dict[str, Any]] = {}
    used: set[str] = set()
    covers: dict[tuple[str, str, str], dict[str, Any]] = {}

    def read(step: Mapping[str, Any], name: str) -> str:
        return next(each['sha256'] for each in step['reads'] if each['name'] == name)

    for k, step in enumerate(steps):
        for entry in step.get('quality', ()) if k in read_of else ():
            who = step['chosen'].get('reject') or {'by': 'default'}
            # one left out by default is still a person's to look at
            for each in entry.get('left_out', ()) if who['by'] != 'default' else ():
                out[each] = {'how': 'left out', 'at': step['at'], 'by': who}
            used |= set(entry['used']) if 'left_out' in entry else set()
            for each in entry.get('covers', ()):
                held = accepted.get(each['condition'])
                for title in each['titles'] if held else ():
                    covers[read(step, entry['record']), each['of'], title] = {
                        'how': 'restored', 'at': held['at'], 'by': held['by']}

    def settled(step: Mapping[str, Any], entry: Mapping[str, Any], found: SpecifyFinding
                ) -> dict[str, Any] | None:
        of = ', '.join(filter(None, (found.record_name, found.channel_name)))
        if of in out and of not in used:
            return out[of]
        return covers.get((read(step, entry['record']), of, found.title))

    return settled


def _repaired_since(steps: Sequence[Mapping[str, Any]], k: int, record: str | None,
                    found: SpecifyFinding) -> bool:
    """Whether what step `k` found in repairing a screened record is history: the record was
    screened again since, which made the copy anew, or a later repair of the same channel counted
    the lines already in it (`core.screening.lines_drawn`)."""
    if steps[k]['operation'] != 'project.apply_finding_action':
        return False
    for later in steps[k + 1:]:
        if later.get('by_hand') or record not in {each['name'] for each in later['produced']}:
            continue
        if later['operation'] == 'project.screen_data':
            return True
        if later['operation'] == steps[k]['operation'] and any(
                held['kind'] == found.kind == 'gaps_filled' and held['channel'] == found.channel
                for entry in later.get('quality', ()) for held in entry.get('findings') or ()):
            return True
    return False


def _drew(steps: Sequence[Mapping[str, Any]], k: int, held: Mapping[str, Any]) -> int | None:
    """The step that can clear what step `k` recorded: itself, but for a slope one that drew the
    levels, as a tolerance moves none. None where a step that this one's levels come from has the
    same slope, which says it there. One of other levels, or with no slope stated, is its own."""
    if held.get('kind') != 'profile_slope':
        return k

    def slope(each: Mapping[str, Any]) -> tuple[Any, ...]:
        return (each.get('kind'), each.get('channel_name'), each.get('measured'), [
            [f'{value:.6g}' for value in (*band, slope)] for band, slope in zip(
                each.get('bands') or (), (each.get('facts') or {}).get('slopes') or (),
                strict=False)])

    behind = _rests_on(steps[:k], [entry['name'] for entry in steps[k]['reads']])
    if any(slope(each) == slope(held) for j in behind for entry in steps[j].get('quality', ())
           for each in entry.get('findings') or ()):
        return None
    if steps[k]['operation'] != SET_TOLERANCE:
        return k
    read = {entry['name'] for entry in steps[k]['reads']}
    return next((j for j in range(k - 1, -1, -1) if steps[j]['operation'] != SET_TOLERANCE
                 and read & {entry['name'] for entry in steps[j]['produced']}), k)


def _found_by_steps(record: DerivationRecord, stale: Collection[int],
                    specification: str | None) -> list[OpenFinding]:
    """The findings the steps recorded of the records they read; not those of
    a step run again since on the same records, whose own findings stand, nor
    one that a person's leaving its record out, or accepting its use, settled
    (`settled_in_use`). One a reduction repeats from a screened record has the
    name it has there, so accepting it once settles both."""
    out: list[OpenFinding] = []
    mapped: list[tuple[SpecifyFinding, OpenFinding]] = []
    steps, settled = record.steps, settled_in_use(record, specification)
    # what was found of a record marked again since, but by an agent alone after a person
    replaced = {(k, name) for (k, name), later in _marked_since(steps).items()
                if _agent_s(steps[k]) or not _agent_s(steps[later])}
    for k, step in enumerate(steps):
        if k in stale:
            continue
        for entry in step.get('quality', ()):
            if (k, entry.get('record')) in replaced:
                continue
            for held in entry.get('findings') or ():
                found = SpecifyFinding.from_dict(
                    {**held, 'record_name': held.get('record_name') or entry['record']})
                if _repaired_since(steps, k, entry.get('record'), found) or settled(step, entry, found):
                    continue
                at = _drew(steps, k, held)
                if at is None or at in stale:
                    continue
                name = _finding_name(step, found)
                one = OpenFinding(
                    step['stage'], name,
                    SAID_ONLY.get(found.kind) or as_one(
                        ways_out(found), f'do step {at + 1} again{CLEARED_BY.get(found.kind, "")}'),
                    True, found.severity, at, '' if found.measured is None else found.effect,
                    _content_of(step, entry['record'], name), kind=found.kind,
                    said=found.in_words(name), **_for_sheet(found))
                if found.kind == 'rests_on_mapping':
                    mapped.append((found, one))
                else:
                    out.append(one)
    return out + _mapped_once(record, mapped)


def _mapped_once(record: DerivationRecord, mapped: Sequence[tuple[SpecifyFinding, OpenFinding]]
                 ) -> list[OpenFinding]:
    """That a derivation rests on mapped records, said once with the records counted, where its steps
    found it of several things they read. It is of the first of them and not of what was made of
    those, so a step after them does not make it another finding."""
    left = [(found, one) for found, one in mapped if not any(
        accepts(held, one.finding, one.of) for held in record.acceptances)]
    if len({one.finding for _found, one in left}) < 2:
        return [one for _found, one in left]
    named = {found.record_name for found, _one in left}
    came: dict[str, set[str]] = {}                  # which of those each thing the steps made is made of
    for step in record.steps:
        for k, each in enumerate(step['produced']):
            came[each['name']] = {name for read in made_from(step, k)
                                  for name in (*came.get(read, ()), read) if name in named}
    first = [each for each in left
             if not came.get(each[0].record_name, set()) - {each[0].record_name}] or left
    names = list(dict.fromkeys(found.record_name for found, _one in first))
    of = tuple(sorted({each for _found, one in first for each in one.of}))
    after = ' and what is made of ' + ('it' if len(names) == 1 else 'them') if len(first) < len(
        left) else ''
    effects = ' '.join(dict.fromkeys(found.effect for found, _one in first))
    if len(names) > 1:
        effects = effects.replace('It was ', 'Each was ')
    return [first[0][1]._replace(
        finding=_of('rests_on_mapping', f'Rests on a mapping, {count_of(len(names), "record")}: '
                    f'{first_few(names)}{after}. {effects}'.rstrip('.'), 'records', of), of=of, said='',
        action='Add gauges where the test is controlled and map the records again')]


def _for_sheet(found: SpecifyFinding) -> dict[str, Any]:
    """What a finding says of itself for a specification sheet, as members of an `OpenFinding`."""
    return {'sheet': str(found.details.get('sheet') or ''),
            'known_difference': bool(found.details.get('known_difference'))}


def _said_from(step: Mapping[str, Any], k: int) -> list[str] | None:
    """What a step says the `k`th object it produced was made from: `of` with
    the object, or `made` in the quality of a record it read; None where it
    does not say."""
    of = step['produced'][k].get('of')
    if of is None:
        of = [entry['record'] for entry in step.get('quality', ())
              if k in entry.get('made', ())] or None
    return None if of is None else list(dict.fromkeys(of))


def made_from(step: Mapping[str, Any], k: int) -> list[str]:
    """What the `k`th object a recorded step produced was made from: what the
    step says (`_said_from`), or everything it read where it does not."""
    of = _said_from(step, k)
    return list(dict.fromkeys(entry['name'] for entry in step['reads'])) if of is None else of


def carried_sources(objects: Any, record: DerivationRecord, event: Mapping[str, Any]
                    ) -> dict[str, dict[str, Any]]:
    """What an event says of each object a derivation works on, by name: the
    sources it lists, and whatever the steps made of them, which has the
    class, the weight, the uncertainty adder and the unit of the source it was made of.

    Of several sources a product has every class and the largest adder, the
    `units` of all of them where every one states its own, and the weight
    and the adder of each source said differently of as `apart`. A step that
    applied a weight or an adder says so in its quality (`applied`), and what
    it made carries none, so nothing is applied twice. An object that is no
    longer what a step left is not listed.

    Parameters
    ----------
    objects : mapping
        The project.
    record : DerivationRecord
    event : mapping
        The event, as `Environment.event` gives it.
    """
    listed = {source['object']: source for source in event['sources']}
    # an issued record keeps the names it recorded, and this is by what each is called now
    called = {} if not record.frozen else record.aliases
    held: dict[str, tuple[dict[str, Any], str | None]] = {
        name: (dict(source), None) for name, source in listed.items()}
    for step in record._steps:
        spent = {entry['record'] for entry in step.get('quality', ()) if 'applied' in entry}
        told: dict[str, dict[str, Any]] = {}
        for read in step['reads']:
            if read.get('role'):
                continue
            now = called.get(read['name'], read['name'])
            said, sha256 = held.get(now, (None, None))
            if said is not None and sha256 in (None, read['sha256']):
                told[now] = said if read['name'] not in spent else {
                    **{key: value for key, value in said.items() if key != 'apart'},
                    'weight': 1.0, 'uncertainty_db': 0.0}
        for k, made in enumerate(step['produced']):
            name = called.get(made['name'], made['name'])
            if name in listed or (step.get('by_hand') and name in held
                                  and made['name'] not in marked_by_hand(step)):
                continue                     # a step recorded by hand spends nothing
            of = _said_from(step, k)
            of = None if of is None else [called.get(each, each) for each in of]
            if of is None and step['stage'] in ('screen', 'reduce'):
                # one product for each record read, which the project knows it was made of
                source = (getattr(objects, 'provenance', {}).get(name) or {}).get('source')
                of = [source] if source in told else None
            words = {each: told[each] for each in (told if of is None else of) if each in told}
            if words:
                held[name] = _together(words), made['sha256']
            else:
                held.pop(name, None)
    return {name: said for name, (said, sha256) in held.items()
            if sha256 is None or (name in objects and content_hash(objects[name]) == sha256)}


def _not_stated(objects: Any, record: DerivationRecord, event: Mapping[str, Any],
                specification: str) -> list[OpenFinding]:
    """What a laboratory could not run a specification without, and no step on the way to it
    states: its time on test, its floor beside tones, its number of shocks."""
    from .environment import _MADE_OF

    kind, called = event['kind'], record.aliases.get(specification, specification)
    made = type(objects.get(called)).__name__
    if kind not in ('random', 'random_and_tones', 'shock') or made not in _MADE_OF[kind]:
        return []
    steps = record.steps
    behind = [steps[k] for k in _rests_on(steps, specification)]
    out = []

    def look(finding: str, action: str, of: str) -> None:
        out.append(OpenFinding('check_issue', _of(of, finding, specification), action, True,
                               'look', kind=of))

    if kind == 'shock':
        if not any(step['operation'] == NUMBER_OF_SHOCKS or any(
                entry.get('shocks_to_run') for entry in step.get('quality') or ())
                   for step in behind):
            look(f'No number of shocks is stated for {specification}',
                 'State it with Set Number of Shocks at Margin and Duration', 'no_shock_count')
        return out
    if not any(step['params'].get(name) for step in behind for name in _TEST_TIMES):
        look(f'No time on test is set for {specification}',
             'Set it with Set Test Duration at Margin and Duration', 'no_test_time')
    if kind == 'random_and_tones' and made == 'SineSweepSpecification':
        look(f'{specification} has tones and no floor, and the event is specified as tones '
             'beside a floor',
             'Make the floor and add the tones to it with Add Tones to Floor', 'no_floor')
    return out


def _unchecked(objects: Any, record: DerivationRecord, event: Mapping[str, Any],
               specification: str) -> list[OpenFinding]:
    """That no step held a specification to be issued against what a station can do. Of another
    derivation's issue it says nothing: a check is of what is run. It is of the levels it stands
    beside, by their hash: accepted of those, it is open again once they change, as a check made
    of them would be out of date."""
    from .environment import _MADE_OF

    called = record.aliases.get(specification, specification)
    if type(objects.get(called)).__name__ not in _MADE_OF[event['kind']] or any(
            step['operation'] in CHECKS and called in {
                record.aliases.get(entry['name'], entry['name']) for entry in step['reads']}
            for step in record.steps):
        return []
    levels = content_hash(objects[called])
    return [OpenFinding(
        'check_issue',
        _of('no_check', f'No check was made of {specification}', specification, levels),
        'Make it with Check Feasibility at Check and issue, or accept it by name', True,
        effect='Nothing says whether a station can run it: its peak acceleration, velocity, '
               'travel and force were held against no limit.', of=(levels,), kind='no_check',
        about=called)]


def _checked_over(objects: Any, record: DerivationRecord, specification: str
                  ) -> list[OpenFinding]:
    """Each check that read the peaks of a specification over another time than its test runs: the
    largest peak grows with the time, which the levels do not say. One of other levels is stale
    for that."""
    called = record.aliases.get(specification, specification)
    lasts = None if called not in objects else time_on_test(record, called)
    if lasts is None:
        return []
    levels, out = content_hash(objects[called]), []
    for k, step in enumerate(record.steps):
        over = next((entry[PEAKS_OVER] for entry in step.get('quality') or ()
                     if PEAKS_OVER in entry), None)
        if step['operation'] not in CHECKS or over is None \
                or abs(over - lasts) <= 1e-9 * lasts or not any(
                    record.aliases.get(entry['name'], entry['name']) == called
                    and entry['sha256'] == levels for entry in step['reads']):
            continue
        blank = ', with Duration left blank' if step['params'].get('duration') else ''
        out.append(OpenFinding(
            'check_issue',
            _of('check_time', f'Step {k + 1} is out of date: it read the peaks of {specification} '
                f'over {lasting(over)}, and the test runs {lasting(lasts)}', step['operation'],
                specification, levels, over, lasts),
            f'Do step {k + 1} again{blank}, or accept it by name', True, step=k, steps=(k,),
            effect='The largest peak expected grows with the time, so what it says of the station '
                   'is of another test.', of=(levels,), kind='check_time'))
    return out


def _terms_unspent(objects: Any, record: DerivationRecord, event: Mapping[str, Any],
                   specification: str) -> list[OpenFinding]:
    """What the event states of the sources of a specification that no step on
    the way to it applied: an uncertainty adder, or unequal weights."""
    made = _made_by(record.steps, len(record.steps), specification)
    said = carried_sources(objects, record, event).get(specification)
    if made is None or said is None:
        return []
    left = []
    if said['uncertainty_db']:
        left.append(f'{said["uncertainty_db"]:g} dB of uncertainty')
    weights = {name: weight for name, (weight, _adder) in said.get('apart', {}).items()}
    if len(set(weights.values())) > 1:
        left += [f'weight {value:g} of {name}' for name, value in weights.items()]
    if not left:
        return []
    # what the levels are without it was accepted, so it is of them
    levels = content_hash(objects[specification])
    return [OpenFinding(
        record.steps[made]['stage'],
        _of('terms_unspent',
            f'The event states what no step applied to {specification}: {", ".join(left)}',
            specification, said['uncertainty_db'], list(weights.items()), levels),
        'Combine the sources again with it, or accept it by name', True, step=made,
        of=(levels,), cleared_at='combine', kind='terms_unspent')]


def units_of(said: Mapping[str, Any]) -> set[str]:
    """The units, articles or vehicles, an object was measured on, from what
    `carried_sources` says of it; empty where a source behind it states none."""
    return set(said.get('units') or filter(None, [said.get('unit')]))


def _together(words: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
    """What is said of an object made of these, from what is said of each."""
    said = next(iter(words.values()))
    if len(words) == 1:
        return said
    every = list(words.values())
    kinds = dict.fromkeys(kind for each in every for kind in each['class'].split(', '))
    alike = {(each['weight'], each['uncertainty_db']) for each in every}
    apart = {name: held for each in every for name, held in each.get('apart', {}).items()}
    if len(alike) > 1:
        apart = {name: [each['weight'], each['uncertainty_db']]
                 for name, each in words.items() if 'apart' not in each} | apart
    units = [units_of(each) for each in every]
    return {**{key: value for key, value in said.items() if key not in ('unit', 'units')},
            **({'units': sorted(set().union(*units))} if all(units) else {}),
            'class': ', '.join(kinds),
            'weight': max(each['weight'] for each in every),
            'uncertainty_db': max(each['uncertainty_db'] for each in every),
            'inherited': any(each.get('inherited') for each in every),
            'predicted': any(each.get('predicted') for each in every),
            **({'apart': apart} if apart else {})}


def _made_by(steps: Sequence[Mapping[str, Any]], before: int, name: str) -> int | None:
    """The last step before `before` that produced `name`: an operation's
    own, and one recorded by hand only for what no operation made."""
    return _last_maker(steps, _makers(steps), before, name)


def _makers(steps: Sequence[Mapping[str, Any]]) -> dict[str, list[int]]:
    """{name: the steps that produced it, in order}, for what asks of many names (`_last_maker`)."""
    out: dict[str, list[int]] = {}
    for k, step in enumerate(steps):
        for name in dict.fromkeys(entry['name'] for entry in step['produced']):
            out.setdefault(name, []).append(k)
    return out


def _last_maker(steps: Sequence[Mapping[str, Any]], makers: Mapping[str, Sequence[int]],
                before: int, name: str) -> int | None:
    """`_made_by`, from what `_makers` gave."""
    made = [k for k in reversed(makers.get(name, ())) if k < before]
    return next((k for k in made if not steps[k].get('by_hand')), made[0] if made else None)


def _maker_of(steps: Sequence[Mapping[str, Any]], makers: Mapping[str, Sequence[int]], k: int,
              entry: Mapping[str, Any]) -> int | None:
    """The step that made what step `k` read, an entry of its `reads`: the last before it to make
    that name or, where none did, a later one that made exactly this. A step taken out and done
    again stands after the ones that read its product. One that came to it from what `k` made, as
    an edit taken back does, did not make what `k` read."""
    name = entry['name']
    before = _last_maker(steps, makers, k, name)
    if before is not None:
        return before
    return next((j for j in makers.get(name, ()) if j > k
                 and (name, entry['sha256']) in _made_in([steps[j]])
                 and k not in _rests_on(steps[:j], [each['name'] for each in steps[j]['reads']])),
                None)


def _rests_on(steps: Sequence[Mapping[str, Any]], specification: str | Iterable[str] | None,
              as_sources: bool = False) -> set[int]:
    """The steps an object, or any of several, rests on: the last to make it, and every one that
    made what those read; `as_sources`, but for what they read in a role of
    its own (`ROLES`). Empty for one no step made."""
    out: set[int] = set()
    makers = _makers(steps)
    waiting = [_last_maker(steps, makers, len(steps), each) for each in (
        () if specification is None else (specification,) if isinstance(specification, str)
        else specification)]
    while waiting:
        k = waiting.pop()
        if k is not None and k not in out:
            out.add(k)
            waiting += [_maker_of(steps, makers, k, entry) for entry in steps[k]['reads']
                        if not (as_sources and entry.get('role'))]
    return out


def simulated_in(record: DerivationRecord, event: Mapping[str, Any] | None = None,
                 through: str | None = None) -> list[str]:
    """The names of what a derivation read that is simulated: by its own label,
    or by a person's word on the sources of the event. `event` is the one of a
    record not issued yet, which keeps none itself; `through` leaves out the
    steps after the last to make that object. Where nothing read says so, what
    a step made that is labelled simulated is named."""
    steps = record.steps
    if through is not None:
        last = _made_by(steps, len(steps), through)
        steps = steps[:last + 1] if last is not None else []
    first = set(record.inputs().items())
    read = {entry['name'] for step in steps for entry in step['reads']}
    out = [entry['name'] for step in steps for entry in step['reads']
           if entry.get('label') == SIM and (entry['name'], entry['sha256']) in first]
    out += [source['object'] for source in (record.event_held or event or {}).get('sources', ())
            if source.get('label') == SIM and source['object'] in read]
    if not out:
        out = [entry['name'] for step in steps for entry in (*step['reads'], *step['produced'])
               if entry.get('label') == SIM]
    return list(dict.fromkeys(out))


def _all_behind(objects: Mapping[str, Any], names: Iterable[str]) -> set[str]:
    """These names and those of all they came from, in the project now: what
    each was computed from, and what the steps of a derivation read to make
    it."""
    behind = getattr(objects, 'names_behind', None)
    held = [(record.aliases, record.steps) for record in objects.values()
            if isinstance(record, DerivationRecord)]
    out: set[str] = set()
    waiting = list(names)
    while waiting:
        name = waiting.pop()
        if name in out:
            continue
        out.add(name)
        waiting += behind(name) if behind else ()
        for aliases, steps in held:
            for made in {entry['name'] for step in steps for entry in step['produced']
                         if aliases.get(entry['name'], entry['name']) == name}:
                waiting += [aliases.get(entry['name'], entry['name'])
                            for k in _rests_on(steps, made) for entry in steps[k]['reads']]
    return out


def rests_on_simulated(objects: Mapping[str, Any], *names: str) -> bool:
    """Whether any of the objects named rests on simulated data: the one answer
    for every place that asks.

    An object does where it is labelled so, or anything it was computed from
    or a step read to make it is; where a person stated so of it as a source of an event; and where a
    derivation that made it read what is simulated (`simulated_in`).

    Parameters
    ----------
    objects : mapping
        The project.
    *names : str
        The names the objects have in it now.
    """
    asked = _all_behind(objects, names)
    if any(getattr(objects.get(name), 'source', None) == SIM for name in asked):
        return True
    for held in list(objects.values()):
        if isinstance(held, Environment):
            if any(source.get('label') == SIM and source['object'] in asked
                   and source['object'] in objects
                   and content_hash(objects[source['object']]) == source['sha256']
                   for event in held.events for source in event['sources']):
                return True
        elif isinstance(held, DerivationRecord):
            life = objects.get(held.aliases.get(held.environment, held.environment))
            event = next((each for each in getattr(life, 'events', ())
                          if each['name'] == held.event), None)
            issued = (held.specification or {}).get('name')
            for made in {entry['name'] for step in held.steps for entry in step['produced']}:
                if held.aliases.get(made, made) in asked and simulated_in(
                        held, event, None if made == issued else made):
                    return True
    return False


def roles_of(record: DerivationRecord, specification: str) -> dict[str, str]:
    """{name: its role} of what a specification rests on only in a role of its
    own (`ROLES`), and of what the steps made that from: none is a source of
    the event."""
    steps = record.steps
    as_source = {entry['name'] for k in _rests_on(steps, specification, True)
                 for entry in steps[k]['reads'] if not entry.get('role')
                 and entry.get('param') not in TAILORED_BY}
    out: dict[str, str] = {entry['name']: TAILORED_BY[entry['param']] for step in steps
                           for entry in step['reads'] if entry.get('param') in TAILORED_BY
                           and entry['name'] not in as_source}
    for k in sorted(_rests_on(steps, specification)):
        for entry in steps[k]['reads']:
            if entry.get('role') and entry['name'] not in as_source:
                behind = {read['name'] for j in _rests_on(steps[:k], entry['name'])
                          for read in steps[j]['reads']}
                out |= dict.fromkeys(({entry['name']} | behind) - as_source, entry['role'])
    return out


#: the classes an event's source can be of: an FRF, a geometry or mode shapes read beside one
#: are not what a specification is derived from
_SOURCE_CLASSES = ('Psd', 'Srs', 'TimeHistory', 'SineLevel', 'SineLevelSet',
                   'SineSweepSpecification')
#: the params an operation reads a source by, for one that is no longer there to be asked its class
_SOURCE_PARAMS = ('source', 'more', 'data', 'records')


#: the operations that make every check of a shock on the record they read, and record it
_CHECK_AS_READ = ('project.reduce_shocks', 'project.limit_shocks')


def _own_and_below(objects: Mapping[str, Any], record: DerivationRecord) -> tuple[str, ...]:
    """The environment of a derivation and those it rests on, one under the other, by the names
    they have now: a component's rests on the system's, and one of its axes on the component's."""
    out = [record.aliases.get(record.environment, record.environment)]
    while (below := getattr(objects.get(out[-1]), 'rests_on', None)) \
            and below['environment'] not in out:
        out.append(below['environment'])
    return tuple(out)


def _listed_below(objects: Mapping[str, Any], record: DerivationRecord, environment: Any
                  ) -> list[Mapping[str, Any]]:
    """Every source an event of a derivation's environment lists, or one of the system's."""
    lives = [environment, *(objects.get(each) for each in _own_and_below(objects, record)[1:])]
    return [source for life in lives for event in getattr(life, 'events', ())
            for source in event['sources']]


def _first_reads(objects: Mapping[str, Any], record: DerivationRecord, specification: str,
                 seen: set[tuple[int, str]]) -> list[tuple[DerivationRecord, int, str]]:
    """(record, step, name) where each object a specification rests on, and no step made, is
    read: through the other derivations of the life that made one, since a test for a whole
    life reads their spectra."""
    if (id(record), specification) in seen:
        return []
    seen.add((id(record), specification))
    makers: dict[str, tuple[DerivationRecord, str]] = {}
    for each in objects.values():
        if isinstance(each, DerivationRecord) and each is not record \
                and each.aliases.get(each.environment, each.environment) in _own_and_below(
                    objects, record):
            for step in each._steps:
                for made in step['produced']:
                    makers.setdefault(made['sha256'], (each, made['name']))
    out = []
    # read in place, as everything here that is asked once for each source
    steps = record._steps
    makers_here = _makers(steps)
    gone, made_now = record._gone(), {name for name, _digits in _made_in(steps)}
    for k in sorted(_rests_on(steps, specification, True)):
        for entry in steps[k]['reads']:
            name = entry['name']
            if entry.get('role') or _maker_of(steps, makers_here, k, entry) is not None:
                continue
            if name in made_now and (name, entry['sha256']) in gone:
                # its step was taken out and done again with another result, after this one
                out += _first_reads(objects, record, name, seen)
            elif entry['sha256'] in makers:
                out += _first_reads(objects, *makers[entry['sha256']], seen)
            else:
                out.append((record, k, name))
    return out


def _looked_at(objects: Mapping[str, Any]) -> set[str]:
    """The names of the records a step of any derivation screened, or said nobody had."""
    records = [each for each in objects.values() if isinstance(each, DerivationRecord)]
    screened = {entry['name'] for each in records for step in each._steps
                if not step.get('by_hand')
                and (step['stage'] == 'screen' or step['operation'] in _CHECK_AS_READ)
                for entry in (*step['reads'], *step['produced'])}
    # a reduction says so itself of a record it was given
    return screened | {found.get('record_name') or entry['record'] for each in records
                       for step in each._steps for entry in step.get('quality', ())
                       for found in entry.get('findings') or () if found['kind'] == 'not_screened'}


def _nobody_screened(name: str) -> SpecifyFinding:
    return SpecifyFinding.of(
        'not_screened', record_name=name,
        effect='Nobody looked for faults in it: a spike or a clipped stretch in it is '
               'in the specification.')


def unscreened_sources(objects: Mapping[str, Any], event: Mapping[str, Any] | None,
                       record: DerivationRecord | None = None) -> list[str]:
    """The time histories an event lists that nobody screened, in any derivation or on import, and
    that nobody accepted as they are in `record`."""
    from .screen_record import screen_of

    screened = _looked_at(objects)
    return [name for name in dict.fromkeys(
                source['object'] for source in (() if event is None else event['sources']))
            if type(objects.get(name)).__name__ == 'TimeHistory' and name not in screened
            and screen_of(objects[name]) is None and not any(
                accepts(given, _nobody_screened(name).name, (content_hash(objects[name]),))
                for given in (() if record is None else record.acceptances))]


def _stands_of_a_source(objects: Mapping[str, Any], event: Mapping[str, Any] | None,
                        finding: str) -> bool:
    """Whether `finding` is that nobody screened a record the event lists, which is so before
    any step reads it."""
    from .screen_record import screen_of

    listed = [] if event is None else [source['object'] for source in event['sources']]
    unseen = [name for name in listed if type(objects.get(name)).__name__ == 'TimeHistory'
              and screen_of(objects[name]) is None and _nobody_screened(name).name == finding]
    return bool(set(unseen) - _looked_at(objects))


def _inputs_silent(objects: Mapping[str, Any], record: DerivationRecord, environment: Any,
                   specification: str) -> list[OpenFinding]:
    """What a step read beside the sources, a frequency response say, that does not say whether it
    was measured or simulated: the sheet says of it that simulated data is not ruled out. A
    source is asked its own at Sources, and to be listed first where it is not."""
    told = {source['object'] for source in _listed_below(objects, record, environment)}
    steps, silent = record._steps, {}
    makers = _makers(steps)
    for k in sorted(_rests_on(steps, specification, True)):
        for entry in steps[k]['reads']:
            name = record.aliases.get(entry['name'], entry['name'])
            if not entry.get('label') and name not in told and name in objects \
                    and holds_data(objects[name]) and (entry.get('role') or not {
                        each.__name__ for each in type(objects[name]).__mro__}
                        & set(_SOURCE_CLASSES)) \
                    and _maker_of(steps, makers, k, entry) is None:
                silent.setdefault(name, (k, entry['sha256']))
    return [OpenFinding(
        steps[k]['stage'], _of('origin_not_stated', f'Origin not stated: {name}', [name, sha256]),
        'Add it to the event as a source with its origin, measured or simulated', True, 'look',
        effect='Every page of its report says that simulated data is not ruled out.', step=k,
        of=(sha256,), about=name, kind='origin_not_stated')
        for name, (k, sha256) in silent.items()]


def _sources_unseen(objects: Mapping[str, Any], record: DerivationRecord, environment: Any,
                    specification: str) -> list[OpenFinding]:
    """What a specification rests on that nobody listed for the event, and what
    nobody screened. A source that is no time history is followed to the one
    the project knows it was computed from; one with none behind it, a table
    say, has nothing to screen, which is said and holds nothing. What is read in
    a role of its own (`ROLES`), a laboratory's low-level run, is no source: it
    is seen as what it is, and is asked neither to be listed nor to be screened."""
    from .screen_record import screen_of

    screened = _looked_at(objects)
    classes = {source['object']: source['class']
               for source in _listed_below(objects, record, environment)}
    listed = set(classes)
    provenance = getattr(objects, 'provenance', {})
    out: list[OpenFinding] = []
    for held, k, name in _first_reads(objects, record, specification, set()):
        now_called = held.aliases.get(name, name)
        data = objects.get(now_called)
        # one listed when the step used it and not since is told as a change to the event
        listed_then = held._steps[k].get('environment', {}).get('sources', ())
        if now_called not in objects:
            # taken out since, which another finding says: that nobody listed it is still so
            read = next(each for each in held._steps[k]['reads'] if each['name'] == name)
            if (name, read['sha256']) in held._gone():
                continue                     # what a step made that was taken out: it is stale
            if read.get('param') in _SOURCE_PARAMS and not any(
                    each in listed or each in listed_then for each in (name, now_called)):
                out += _not_listed(record, held, k, now_called, read['sha256'])
            continue
        if not {each.__name__ for each in type(data).__mro__} & set(_SOURCE_CLASSES):
            continue
        behind, passed = now_called, set()
        while type(objects.get(behind)).__name__ != 'TimeHistory' and behind not in passed:
            passed.add(behind)
            behind = (provenance.get(behind) or {}).get('source') or behind
        found = []
        if not any(each in listed or each in listed_then for each in (name, now_called)) \
                and (name, content_hash(data)) not in held._gone():
            out += _not_listed(record, held, k, now_called, content_hash(data))
        if type(objects.get(behind)).__name__ != 'TimeHistory':
            found.append(SpecifyFinding.of(
                'cannot_be_screened', record_name=now_called,
                # typed levels are no record anyone could have looked at
                severity='note' if classes.get(name) == 'table' else '',
                effect='It has no time history to look for faults in.'))
        elif behind not in screened and screen_of(objects[behind]) is None:
            found.append(_nobody_screened(behind))
        of = {'not_screened': content_hash(objects[behind])} if behind in objects else {}
        contents = {each.kind: (of[each.kind],) if each.kind in of else () for each in found}
        out += [OpenFinding(
            'screen', each.name,
            ('Screen it with Screen Data, and do the step again from the screened copy'
             if each.kind == 'not_screened' else 'Look at where it came from'), True, each.severity,
            k if held is record else None, each.effect, contents[each.kind], kind=each.kind,
            about=behind if each.kind == 'not_screened' else '', said=each.in_words(each.name))
            for each in found if not any(accepts(given, each.name, contents[each.kind])
                                         for given in held.acceptances)]
    return list(dict.fromkeys(out))


def _not_listed(record: DerivationRecord, held: DerivationRecord, step: int, name: str,
                sha256: str) -> list[OpenFinding]:
    """That a step of `held` read as a source what no event lists, by the content it read; none
    where a person accepted that."""
    found = SpecifyFinding.of(
        'not_listed', record_name=f'{name} [{sha256[:8]}]',
        effect='No event lists it and no step here made it, so what it is of is not recorded.')
    if any(accepts(given, found.name, (sha256,)) for given in held.acceptances):
        return []
    return [OpenFinding('sources', found.name, 'List it as a source of the event'
                        + (f', or do step {step + 1} again without it' if held is record else ''),
                        True,
                        found.severity, step if held is record else None, found.effect, (sha256,),
                        kind=found.kind, said=found.in_words(found.name))]


def _done_again(steps: Sequence[Mapping[str, Any]], rests: Collection[int]) -> set[int]:
    """The steps whose findings no longer stand: the same operation was run
    again at the same stage on the same records, or on the screened copies
    of them, and nothing that stands was made from what they gave."""
    key = _same_work(steps)
    last = {key(step): k for k, step in enumerate(steps)}
    stands: set[int] = set(rests)
    makers = _makers(steps)
    for k in range(len(steps) - 1, -1, -1):
        if last[key(steps[k])] == k or k in stands:
            stands.add(k)
            stands |= {made for entry in steps[k]['reads']
                       if (made := _last_maker(steps, makers, k, entry['name'])) is not None}
    return set(range(len(steps))) - stands


def _replaced_by(objects: Mapping[str, Any], steps: Sequence[Mapping[str, Any]],
                 rests: Collection[int]) -> dict[int, list[int]]:
    """{step: the later ones that replaced it}, of each step whose findings are history: it was
    done again (`_done_again`), or everything it made was made again by others and not from it
    (`_lineages`). None that what is to be issued rests on, and none that only a step recorded by
    hand came after."""
    key = _same_work(steps)
    out = {k: [j for j in range(k + 1, len(steps)) if key(steps[j]) == key(steps[k])]
           for k in _done_again(steps, rests)}
    versions, read_by = _lineages(objects, steps)
    later: dict[int, list[list[int]]] = {}
    for which, line in enumerate(versions):
        for at, version in enumerate(line):
            if version.step is None:
                continue
            # what came of it in its own place, as a margin on it does, does not replace it
            of_it, instead = {(version.name, version.sha256)}, []
            for after in line[at + 1:]:
                if after.step is None:
                    continue
                if any(each == which and (read.name, read.sha256) in of_it
                       for each, read in read_by[after.step].values()):
                    of_it.add((after.name, after.sha256))
                elif not after.by_hand or version.by_hand:
                    instead.append(after.step)
            stands = (line[-1].name, line[-1].sha256) in of_it
            later.setdefault(version.step, []).append([] if stands else instead)
    for k, each in later.items():
        if k not in out and k not in rests and steps[k]['stage'] != 'screen' and all(each):
            out[k] = sorted({j for those in each for j in those})
    return out


def _only_an_agent_since(steps: Sequence[Mapping[str, Any]],
                         replaced: Mapping[int, Collection[int]]) -> set[int]:
    """Those of the steps replaced (`_replaced_by`) that a person ran, and
    only an agent has since: what they found is a person's to clear."""
    return {k for k, later in replaced.items()
            if not _agent_s(steps[k]) and all(_agent_s(steps[j]) for j in later)}


def superseded_findings(objects: Mapping[str, Any], record: DerivationRecord,
                        specification: str | None = None) -> list[tuple[OpenFinding, int]]:
    """What steps found that later ones replaced (`_replaced_by`): history, which the record
    keeps, and not open. One that the step in its place found again is open, and not here.

    Returns
    -------
    list of (OpenFinding, int)
        Each with the last step that replaced the one that found it, from 0.
    """
    steps = record.steps
    if specification is None and steps and len(steps[-1]['produced']) == 1:
        specification = steps[-1]['produced'][0]['name']
    replaced = _replaced_by(objects, steps, _rests_on(steps, specification))
    theirs = _only_an_agent_since(steps, replaced)
    gone = {k: later for k, later in replaced.items() if k not in theirs}
    standing = {each.finding for each in _found_by_steps(record, set(gone), specification)}
    return [(each, max(gone[each.step])) for each in _once(
        _found_by_steps(record, set(range(len(steps))) - set(gone), specification))
        if each.finding not in standing]


def _screened_of(steps: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """{screened copy: the record it is of}."""
    return {there['name']: here['name'] for step in steps
            if step['operation'] == 'project.screen_data' and not step.get('by_hand')
            for here, there in zip(step['reads'], step['produced'], strict=False)}


def _made_in(steps: Iterable[Mapping[str, Any]]) -> dict[tuple[str, str], Mapping[str, Any]]:
    """{(name, hash): the last of these steps that made it}, of each product but one a step left
    as it read it."""
    return {(entry['name'], entry['sha256']): step for step in steps
            for entry in step.get('produced', ()) if not _left_as_read(step, entry)}


def _left_as_read(step: Mapping[str, Any], entry: Mapping[str, Any]) -> bool:
    """Whether a product of a step is what it read, unchanged."""
    return any((each['name'], each['sha256']) == (entry['name'], entry['sha256'])
               for each in step['reads'])


def _same_work(steps: Sequence[Mapping[str, Any]]) -> Callable[[Mapping[str, Any]], tuple]:
    """What tells the work of a step from another's: its stage, its operation
    and the records it read, a screened copy being the record it is of."""
    came = _screened_of(steps)

    def key(step: Mapping[str, Any]) -> tuple:
        return (step['stage'], step['operation'], bool(step.get('by_hand')),
                tuple(sorted(came.get(entry['name'], entry['name']) for entry in step['reads'])))

    return key


def _settled_in_data(objects: Mapping[str, Any], steps: Sequence[Mapping[str, Any]]) -> set[str]:
    """The names of the findings the screened records hold, settled or not: a
    reduction that repeats one leaves it to the record, where it is settled."""
    from .screen_record import finding_of, named, screen_of

    names = {entry['name'] for step in steps if step['stage'] == 'screen'
             for entry in step['produced'] if entry['name'] in objects}
    return {named(finding_of(each), name) for name in names
            for each in (screen_of(objects[name]) or {'findings': ()})['findings']}


def _chosen_said(step: Mapping[str, Any], name: str) -> str:
    """A value somebody chose by the label its form has and what was chosen: "Frame length 0.5 s".
    A long value, such as a table of levels, is not repeated."""
    from ..report import labels

    param, value = labels.param_of(step['operation'], name), step['params'].get(name)
    if param is None or value is None or value == '':
        return _in_words(name)
    said = labels.value_said(param, value)
    label = re.sub(r' (?:\(|\[).*', '', param.label)
    return label if len(said) > 60 or '\n' in said else f'{label} {said}'


def agent_chose_said(steps: Sequence[Mapping[str, Any]], chosen: Sequence[tuple[int, str]],
                     values: Sequence[tuple[str, str]] = ()) -> str:
    """What an agent chose, in words: the (step, param) of `steps`, and the (event or source, value)
    of an environment."""
    return 'An agent chose ' + '; '.join([
        *(f'in step {k + 1}: ' + ', '.join(_chosen_said(steps[k], param) for at, param in chosen if at == k)
          for k in dict.fromkeys(k for k, _param in chosen)),
        *([', '.join(f'{_in_words(value)} of {of}' for of, value in values)] if values else [])])


def _in_words(name: str) -> str:
    """The name of a value somebody chose as a person reads it, without the unit it ends in."""
    return re.sub(r'_(db|s|hz)$', '', name).replace('_', ' ')


def _changed_source(name: str, obj: Any) -> FindingName:
    """The finding that a source is not as it was added, of its content now."""
    sha256 = content_hash(obj)
    return _of('source_changed', f'{name} changed since it was added ({sha256[:8]})', name, sha256)


def _kept_as_recorded(record: DerivationRecord, finding: str) -> bool:
    return any(accepts(held, finding, ()) for held in record.acceptances)


def kept_as_recorded(objects: Mapping[str, Any], record: DerivationRecord, name: str) -> bool:
    """Whether a person answered that a source that changed since it was added is right as it was
    recorded, for the content it has now."""
    return name in objects and _kept_as_recorded(record, _changed_source(name, objects[name]))


def _issued_open(record: DerivationRecord) -> list[OpenFinding]:
    """What an issued record was issued with open, as it kept it (`findings_at_issue`); empty for
    one issued by a version that kept none."""
    return [OpenFinding(
        each['stage'], FindingName(each['finding'], each.get('key', '')), 'Start the next revision and settle it there', False,
        each['severity'], each['step'], each['effect'], kind=each['kind'],
        steps=tuple(each['steps']), said=each['said'], issued_as=str(record.revision))
        for each in (record.issued or {}).get('findings') or ()
        if each['accepted'] is None and not each.get('approved_by')]


@nothing_changes()
def open_findings(objects: Mapping[str, Any], record: DerivationRecord | None,
                  environment: Any = None, event: Mapping[str, Any] | None = None,
                  specification: str | None = None) -> list[OpenFinding]:
    """Everything still open in a derivation, in the order of the stages and,
    at each, the worst first: what changed since a step used it, what an
    agent chose, and what the steps found of the records they read.

    A finding on an object, an event or a source names its content, so
    accepting one change does not accept the next. A step whose inputs, or
    whose event or source, changed since it used them waits until the same
    operation is run again at its stage, and so does one whose linked
    geometry, channel table or shape set changed or is gone. An object linked
    since a step ran is not a change to what it used. A step is stale while it
    rests on what a later step of the derivation made again, a limit at another
    statistic say, whatever the two are called (`superseded_inputs`).

    Parameters
    ----------
    objects : mapping
        The project.
    record : DerivationRecord or None
        None for an event no derivation is started for.
    environment : Environment, optional
        The one the event is in; None when it is not in the project.
    event : dict, optional
        The event, as the environment has it now; None when it has none.
    specification : str, optional
        What is to be issued; when omitted, every one an issue could take
        (`ends_of_chain`) and what the last step made, so nothing stops an
        issue that is not listed. A step it rests on is not stood in for by
        a later run of the same operation, which made something else.

    Returns
    -------
    list of OpenFinding
        No two of the same words: what several steps found alike is one.
        One accepted in the record is not among them. An issued record has
        those it was issued with open, which nobody can accept any more, and
        one more if it was changed after it was issued.
    """
    if record is None or record.frozen or specification is not None:
        return _open_for(objects, record, environment, event, specification)
    out: dict[str, OpenFinding] = {}
    worst = list(SEVERITIES)
    for end in _asked_of(objects, record) or [None]:
        for each in _open_for(objects, record, environment, event, end):
            held = out.setdefault(finding_id(each.finding), each)
            if worst.index(each.severity) < worst.index(held.severity):
                out[finding_id(each.finding)] = each
    return _by_stage(out.values())


def _asked_of(objects: Mapping[str, Any], record: DerivationRecord) -> list[str]:
    """What the open findings of a derivation are of where none is named: what its last step made,
    where that is one thing, and every end of its chain an issue could take."""
    from ..project import _ISSUED_KINDS

    steps = record._steps
    called = {now: first for first, now in record.aliases.items()}
    could = {called.get(each.name, each.name): each
             for each in products(objects, record, _ISSUED_KINDS)}
    last = [steps[-1]['produced'][0]['name']] if steps and len(steps[-1]['produced']) == 1 else []
    # a step done again can be the last, and what was made of its product stand before it
    return list(dict.fromkeys([*(each for each in last if each not in could or not could[each].after),
                               *(name for name, each in could.items() if not each.after)]))


def _open_for(objects: Mapping[str, Any], record: DerivationRecord | None, environment: Any,
              event: Mapping[str, Any] | None, specification: str | None) -> list[OpenFinding]:
    """`open_findings` of one specification, or of none."""
    if record is not None and record.frozen:
        return _issued_open(record) + ([] if record.intact else [OpenFinding(
            'check_issue', _of('record_changed', 'The record was changed after it was issued'),
            'Start the next revision from it, by name', False, kind='record_changed')])
    out: list[OpenFinding] = []

    def say(stage: str, finding: str, action: str, accepts: bool,
            step: int | None = None, *, kind: str, facts: Sequence[Any] = (),
            steps: Iterable[int] = (), about: str = '', severity: str = 'blocks') -> None:
        out.append(OpenFinding(stage, _of(kind, finding, *facts), action, accepts, severity, step,
                               kind=kind, steps=tuple(steps), about=about))

    def current(name: str) -> str:
        return content_hash(objects[name])[:8]

    if record is not None and environment is None:
        say('sources', f'The environment {record.environment} is not in the project',
            'Put it back, or start the derivation again', False, kind='environment_missing',
            facts=[record.environment])
    elif record is not None and event is None:
        say('sources', f'{record.environment} has no event {record.event} now',
            'Add the event again, or start the derivation again', False, kind='event_missing',
            facts=[record.environment, record.event])
    gone: list[str] = []
    kept: list[str] = []
    if environment is not None and event is not None:
        for (_event, name), state in environment.source_states(objects, event['name']).items():
            if state == MISSING:
                gone.append(name)
                say('sources', f'{name} is not in the project',
                    'Import it again under that name, or remove the source from the event', True,
                    kind='source_missing', facts=[name], about=name)
            elif state == CHANGED:
                finding = _changed_source(name, objects[name])
                out.append(OpenFinding(
                    'sources', finding, 'Use the changed file, or keep the recorded one', True,
                    kind='source_changed', about=name))
                if record is None or not _kept_as_recorded(record, finding):
                    continue
                # a person kept the recorded one: what rests on it stands, whichever step it is
                kept.append(name)
                now_is = content_hash(objects[name])
                used = [k for k, step in enumerate(record.steps) if any(
                    entry['name'] == name and entry['sha256'] == now_is
                    for entry in step['reads'])]
                if used:
                    one = f'step{"s" * (len(used) != 1)} {", ".join(str(k + 1) for k in used)}'
                    say('sources', f'{name} was kept as it was recorded, and {one} read it as it '
                        f'is now ({current(name)})',
                        'Use the changed file, or import the recorded one again and do '
                        f'{one} again', True, used[0], kind='kept_source_read', steps=used,
                        facts=[name, now_is, [k + 1 for k in used]],
                        about=name, severity='look')
        for source in event['sources']:
            if source.get('data_unit') == UNIT_NOT_STATED and any(
                    dim == UNKNOWN for dim in getattr(objects.get(source['object']),
                                                      'ordinate_dim', None) or ()):
                say('sources', f'The unit of {source["object"]} is not stated, so no level made '
                    'from it is in a known unit',
                    'State its unit under Units, then remove the source and add it again', False,
                    kind='unit_not_stated', facts=[source['object']])
        silent = {source['object']: source['sha256'] for source in event['sources']
                  if not source.get('label') and holds_data(objects.get(source['object']))}
        if silent:
            out.append(OpenFinding(
                'sources', _of('origin_not_stated', f'Origin not stated: {", ".join(silent)}',
                               list(silent.items())),
                'State the origin of each source, measured or simulated, with Set Origin', True,
                'look', effect='Every page of its report says that simulated data is not ruled out.',
                of=tuple(silent.values()), kind='origin_not_stated'))
    waiting = ([] if environment is None or event is None
               else environment.unapproved(event['name']))
    if waiting:
        say('sources', agent_chose_said((), (), waiting),
            'Look at each, and approve them to issue', False, kind='agent_chose',
            facts=['event', waiting])
    if getattr(environment, 'rests_on', None) is not None and event is not None:
        from .component_environment import since_mapped

        since = since_mapped(objects, environment, event)
        again = 'Derive Single-Axis Specifications' if 'axis' in environment.rests_on \
            else 'Derive for a Component'
        if since:
            out.append(OpenFinding(
                'reduce', _of('mapped_since', 'What the records are mapped from is not as it was: '
                              + '; '.join(said for said, _content_of_it in since), since),
                f'Bring everything up to date with {again}', True, 'look',
                effect='What was mapped before is used as it was mapped.', kind='mapped_since',
                sheet='What the records were mapped from was not as it was when they were mapped, and '
                      'they were not mapped again: ' + '; '.join(said for said, _content in since) + '.'))
    if record is None:
        return out
    steps = record.steps
    rests = _rests_on(steps, specification)
    from .component_environment import MAPPINGS
    # what a component's environment mapped: what changed behind it is told once, above
    mapping = set() if getattr(environment, 'rests_on', None) is None else {
        k for k, step in enumerate(steps) if step['operation'] in MAPPINGS}

    def left(stale: Collection[int]) -> list[int]:
        """Those of these steps that no later run stands in for. One the specification rests on
        that was done again is not named beside a step after it that waits: that one is what is
        left to do."""
        again = _stand_ins(steps, stale, objects)
        waits = set(stale) - (again - rests) - marked_again(steps)
        return sorted(waits - {k for k in again & waits if any(
            j > k and k in _rests_on(steps[:j + 1], [entry['name'] for entry in steps[j]['produced']])
            for j in waits - again)})

    hashes = record.current_inputs(objects)
    for name in record.changed_in_place(hashes):
        del hashes[name]
    for name, _sha256 in record._gone().keys() & set(record.inputs().items()):
        hashes.pop(name, None)                      # told by `_stale_steps`
    for name in (*gone, *kept):
        hashes.pop(name, None)                      # told of the source itself
    for k in mapping:
        for entry in steps[k]['reads']:
            hashes.pop(entry['name'], None)         # told by `since_mapped`
    for k in left(record.invalidated(hashes)):
        say(steps[k]['stage'], (f'Step {k + 1} rests on what has changed since ('
                                f'{_content(hashes.values())})'), 'Do the step again', True, k,
            kind='input_changed', facts=[k + 1, _content(hashes.values())])

    out += [each for each in _products_deleted(objects, record)
            if left(each.steps or ())]

    def used_by(waits: list[int]) -> str:
        return f'step{"s" * (len(waits) != 1)} {", ".join(str(k + 1) for k in waits)}'

    for (name, sha256), touched in _links_changed(objects, steps).items():
        touched = [k for k in touched if k not in mapping]
        waits = left(record.invalidated({}, touched))
        if waits:
            say(steps[waits[0]]['stage'],
                (f'{name}, linked to what was read, '
                 f'{"is gone" if sha256 is None else "changed"} since {used_by(waits)} used it '
                 f'({"not in the project" if sha256 is None else sha256[:8]})'),
                'Do the step again', True, waits[0], kind='link_changed', steps=waits,
                facts=[name, sha256, [k + 1 for k in waits]])
    if event is not None:
        listed = {source['object']: source_hash(source) for source in event['sources']}
        unstated = {source['object']: source_hash(before_origin(source))
                    for source in event['sources']}
        now_hash = event_hash(event)
        used = {k: step['environment'] for k, step in enumerate(steps) if 'environment' in step}
        changes = [(('event', event['name']), f'The event {event["name"]}', now_hash,
                    # a mapping uses nothing the event says of itself
                    [k for k, each in used.items() if each['event'] != now_hash
                     and k not in mapping])]
        changes += [(('source', name), f'What the event says of {name}', listed.get(name),
                     [k for k, each in used.items()
                      if name in each['sources'] and each['sources'][name] not in (
                          listed.get(name), unstated.get(name))])
                    for name in dict.fromkeys(name for each in used.values()
                                              for name in each['sources'])]
        for of, what, sha256, touched in changes:
            waits = left(record.invalidated({}, touched)) if touched else []
            if waits:
                say(steps[waits[0]]['stage'],
                    (f'{what} was changed after {used_by(waits)} '
                     f'used it ({"not listed now" if sha256 is None else sha256[:8]})'),
                    'Do the step again', True, waits[0], kind='life_changed', steps=waits,
                    facts=[*of, sha256, [k + 1 for k in waits]])
        out += _marks_outside(objects, record)
        added: dict[str, list[int]] = {}
        for k, names in sources_added(objects, record, event).items():
            for name in names:
                added.setdefault(name, []).append(k)
        for name, touched in added.items():
            waits = left(record.invalidated({}, touched))
            if waits:
                last = max(touched)
                say(steps[waits[0]]['stage'],
                    (f'{name} was added after step {last + 1} ran and is not in this '
                     'specification'),
                    'Bring everything up to date, or remove the source from the event', False,
                    waits[0], kind='source_added', steps=waits, about=name,
                    facts=[name, last + 1])
            else:
                added[name] = []
        if specification is not None:
            out += _listed_and_not_read(objects, record, event, specification,
                                        [name for name, waits in added.items() if waits])
    if environment is not None:
        # mission and damage: the other events of the life a step used
        for k, _name, said in _life_changed(steps, environment, record.event):
            if left([k]):
                out.append(OpenFinding(steps[k]['stage'], said, 'Do the step again', True, step=k,
                                       kind='life_changed'))
    # what a step read that was changed outside: no later step or run stands in for it
    outside = _changed_outside(objects, record)
    out += [OpenFinding(steps[j]['stage'], finding,
                        'Look at the change, and accept it by name', True, step=j, of=(sha256,),
                        kind='changed_outside')
            for _name, _k, j, sha256, finding in outside]
    out += [each for _name, each in _products_changed(objects, record, outside)]
    # what the screened records hold (`core.screen_record`), and what the steps found: a
    # reduction repeats what its record holds, which is said once, where it is settled
    in_data = _found_in_data(objects, steps)
    listed = {each.finding for each in in_data}
    replaced = _replaced_by(objects, steps, rests)
    again = set(replaced)
    found_now = _found_by_steps(record, again, specification)
    listed |= {each.finding for each in found_now}
    # an agent that ran it again clears nothing a person's run found
    theirs = _only_an_agent_since(steps, replaced)
    if theirs:
        elsewhere = listed | _settled_in_data(objects, steps)
        found_now += [each for each in _found_by_steps(record, again - theirs, specification)
                      if each.step in theirs and each.finding not in elsewhere]
    held_in_data = {each.finding for each in in_data}
    out += in_data + [each for each in found_now if each.finding not in held_in_data]
    if event is not None and specification is not None:
        out += _terms_unspent(objects, record, event, specification)
        out += _not_stated(objects, record, event, specification)
        out += _unchecked(objects, record, event, specification)
        out += _checked_over(objects, record, specification)
        out += _inputs_silent(objects, record, environment, specification)
        told_already = set(out)
        out += [each for each in _sources_unseen(objects, record, environment, specification)
                if each not in told_already]
    if (event or {}).get('kind') == 'replication' or _replicated(steps, specification):
        # a record played as it was keeps its peaks: the finding is of a Gaussian test
        out = [each._replace(severity='note', effect=PEAKS_PLAYED,
                             sheet=each.sheet.replace(FEWER_PEAKS, PEAKS_PLAYED))
               if each.kind == 'kurtosis' else each for each in out]
    # what is open in another derivation whose products were read is open here
    from .derivation_inputs import from_inputs

    theirs_too, covered = from_inputs(objects, record, specification, out)
    out = [each for each in out if each.finding not in covered] + theirs_too
    out += _screened_since(objects, record, rests)
    # end of the Screen and Reduce findings
    out += _stale_steps(objects, record, rests)
    out += _model_since(steps, objects, specification)
    if event is not None and specification is not None:
        from .persons_notches import elsewhere, undone  # it reads this module

        out += undone(objects, record, specification) + elsewhere(objects, record, specification)
    if record.supersedes is not None and environment is not None:
        entry = next((each for each in environment.specifications
                      if any(revision['record_sha256'] == record.supersedes['sha256']
                             for revision in each['revisions'])), None)
        last = None if entry is None else entry['revisions'][-1]
        if last is not None and last['record_sha256'] != record.supersedes['sha256']:
            say('check_issue', (f'Revision {last["revision"]} was issued after revision '
                                f'{record.supersedes["revision"]}, which this one starts from'),
                (f'Start again from revision {last["revision"]}, or see that what it '
                 'changed is here'), True, kind='revision_since',
                facts=[last['revision'], record.supersedes['revision'], last['record_sha256']])
    from .expansion_allowance import of_record

    if any(each.kind == 'axis_tests_not_predicted' for each in out):
        from .component_test import compared

        if compared(objects, record):               # it was not known, and now it is
            out = [each for each in out if each.kind != 'axis_tests_not_predicted']
    error = of_record(objects, record)
    if error is not None:
        out.append(OpenFinding(
            'margin_duration', error.name, 'Add an allowance for the error of the map, or make the map '
            'again with another route', True, error.severity, effect=error.effect, kind=error.kind,
            **_for_sheet(error)))
    out = _told_apart(out)
    out = [each for each in out if not (each.accepts and any(
        accepts(held, each.finding, each.of) for held in record.acceptances))]
    asked = record.unapproved()
    if asked:
        # accepting it by name would not do: issuing asks for the approval all the same
        say('check_issue', agent_chose_said(steps, asked),
            'Look at each, and approve them to issue', False, kind='agent_chose',
            steps=dict.fromkeys(k for k, _param in asked),
            facts=['steps', [(param, k + 1) for k, param in asked]])
    return _by_stage(_once(out))


def _by_stage(found: Iterable[OpenFinding]) -> list[OpenFinding]:
    """Findings in the order of the stages and, at each, the worst first."""
    order = {stage: k for k, stage in enumerate(STAGES)}
    worst = {severity: k for k, severity in enumerate(SEVERITIES)}
    return sorted(found, key=lambda each: (order[each.stage], worst[each.severity]))


def diff(first: DerivationRecord, second: DerivationRecord) -> list[dict[str, Any]]:
    """What differs between two records' steps.

    Parameters
    ----------
    first, second : DerivationRecord

    Returns
    -------
    list of dict
        One per step that differs, in order: `change` ('added', 'removed'
        or 'changed'), `first` and `second` (the step's number in each,
        from 0, or None), `stage` and `operation`. A changed step also has
        `params` and `chosen`, {name: (first's, second's)} for each that
        differs (None where one has no such parameter), and `reads` and
        `produced`, true when the hashes there differ. When a step was made
        and by which version is not compared.
    """
    a, b = first._steps, second._steps
    pairs = difflib.SequenceMatcher(
        None, [(s['stage'], s['operation']) for s in a],
        [(s['stage'], s['operation']) for s in b], autojunk=False)
    out: list[dict[str, Any]] = []

    def entry(change: str, i: int | None, j: int | None, **more: Any) -> None:
        step = a[i] if i is not None else b[j]                       # type: ignore[index]
        out.append({'change': change, 'first': i, 'second': j, 'stage': step['stage'],
                    'operation': step['operation'], **more})

    def differing(one: Mapping[str, Any], two: Mapping[str, Any]) -> dict[str, tuple]:
        return {name: (one.get(name), two.get(name)) for name in [*one, *(
            name for name in two if name not in one)] if one.get(name) != two.get(name)
            or (name in one) != (name in two)}

    for tag, i0, i1, j0, j1 in pairs.get_opcodes():
        if tag != 'equal':
            for i in range(i0, i1):
                entry('removed', i, None)
            for j in range(j0, j1):
                entry('added', None, j)
            continue
        for i, j in zip(range(i0, i1), range(j0, j1), strict=True):
            params = differing(a[i]['params'], b[j]['params'])
            chosen = differing(a[i]['chosen'], b[j]['chosen'])
            reads, produced = (
                [e['sha256'] for e in a[i][key]] != [e['sha256'] for e in b[j][key]]
                for key in ('reads', 'produced'))
            if params or chosen or reads or produced:
                entry('changed', i, j, params=params, chosen=chosen, reads=reads,
                      produced=produced)
    return out


class StageCache:
    """Results of steps, by what they were made from: the operation, its
    parameters, the content of what it read and of what it could look up
    from that (`Project.reached_from`), the names it gives and the software
    version. A step asked for again with all of these the same is not run
    again.

    Parameters
    ----------
    most : int, default 64
        How many steps' results are held; the one used longest ago goes
        first. The number is this project's own.
    """

    def __init__(self, most: int = 64) -> None:
        self.most: int = int(most)
        self.hits: int = 0
        self._held: OrderedDict[str, tuple[list[tuple[str, Any]], Any]] = OrderedDict()

    @staticmethod
    def key(step: Mapping[str, Any], hashes: Mapping[str, str], beside: Any = None) -> str:
        """The key of a step run on objects with these hashes, by name;
        `beside` is whatever else its result rests on, as JSON holds it."""
        return digest({'operation': step['operation'], 'params': step['params'],
                       'reads': [[e['name'], hashes[e['name']]] for e in step['reads']],
                       'makes': [e['name'] for e in step['produced']], 'beside': beside,
                       'software': software()})

    def get(self, key: str) -> list[tuple[str, Any]] | None:
        """Copies of what the step made, as (name, object), or None."""
        if key not in self._held:
            return None
        self._held.move_to_end(key)
        self.hits += 1
        return copy.deepcopy(self._held[key][0])

    def beside(self, key: str) -> Any:
        """A copy of what `put` kept beside what the step made."""
        return copy.deepcopy(self._held[key][1])

    def put(self, key: str, made: Sequence[tuple[str, Any]], beside: Any = None) -> None:
        """Keep copies of what a step made, and of what goes `beside` it."""
        self._held[key] = copy.deepcopy((list(made), beside))
        self._held.move_to_end(key)
        while len(self._held) > self.most:
            self._held.popitem(last=False)


def _scratch(project: Any, record: DerivationRecord) -> tuple[Any, dict[str, str]]:
    """A project of copies of what the record starts from, under the names it
    recorded, and {name: hash} of them. Each goes in with copies of what an
    operation may look up from it (`Project.reached_from`), linked as they
    are, and how it was made."""
    from ..project import Project, retarget_record

    called = {now_called: name for name, now_called in record.aliases.items()}
    scratch = Project('replay')
    hashes: dict[str, str] = {}
    beside: dict[str, str] = {}
    for name in record.inputs():
        held = record.aliases.get(name, name)
        if held not in project:
            continue
        if name not in scratch:
            scratch[name] = copy.deepcopy(project[held])
        beside[held] = name
        hashes[name] = content_hash(scratch[name])
    starts = dict(beside)
    for held in starts:
        for other in project.reached_from(held):
            if other not in beside:
                beside[other] = scratch.add(called.get(other, other),
                                            copy.deepcopy(project[other]))
    for held in starts:
        together = [beside[other] for other in project.object_group_of(held) or ()
                    if other in beside]
        if len(together) > 1:
            scratch.link(*together)
    for held, name in starts.items():
        if held in project.provenance:
            made = copy.deepcopy(project.provenance[held])
            retarget_record(made, beside)
            scratch.provenance[name] = made
    # adding a geometry makes it the one everything is drawn on
    scratch.active_geometry = beside.get(project.active_geometry)
    return scratch, hashes


def made_before(project: Any, record: DerivationRecord, wanted: Iterable[tuple[str, str]],
                run: Callable[[Any, str, dict[str, Any]], Any]) -> dict[str, tuple[Any, str]]:
    """Objects as steps of a record once left them, {name: (a project that holds it, its name
    there)} for each (name, hash) `wanted`.

    Each is the one in the project where that is still it, and is made again otherwise by the step
    that made it, one of the history's included, from what that step read, which is found the
    same way.

    Raises
    ------
    ValueError
        For one that no step makes as it was.
    """
    from ..project import Project, retarget_record

    makers: dict[tuple[str, str], list[tuple[DerivationRecord, int]]] = {}
    earlier = [(each['step'], each.get('number', 1) - 1) for each in record._history
               if 'step' in each]
    for step, k in [*((step, k) for k, step in enumerate(record._steps)), *earlier]:
        stood = copy.copy(record)
        stood._steps = [*record._steps[:k], step]
        for entry in step['produced']:
            makers.setdefault((entry['name'], entry['sha256']), []).append(
                (stood, len(stood._steps) - 1))
    held: dict[tuple[str, str], tuple[Any, str]] = {}

    def found(key: tuple[str, str], through: frozenset[int]) -> tuple[Any, str]:
        if key in held:
            return held[key]
        name, sha256 = key
        called = record.aliases.get(name, name)
        if called in project and content_hash(project[called]) == sha256:
            held[key] = project, called
            return held[key]
        why = f'no step of the derivation made {name} as it was'
        for stood, k in makers.get(key, ()):
            step = stood._steps[k]
            reads = [(entry['name'], entry['sha256']) for entry in step['reads']]
            # one that left it as it found it did not make it
            if id(step) in through or key in reads:
                continue
            marks = marked_by_hand(step)
            if step.get('by_hand') and name not in marks:
                why = f'{name} was made by a step recorded by hand'
                continue
            try:
                scratch = made_from_reads(stood, k, reads, through | {id(step)}, marks)
            except Cancelled:
                raise
            except Exception as error:                       # noqa: BLE001 (said in the refusal)
                why = str(error) or type(error).__name__
                continue
            for entry in step['produced']:
                if entry['name'] in scratch \
                        and content_hash(scratch[entry['name']]) == entry['sha256']:
                    held[entry['name'], entry['sha256']] = scratch, entry['name']
            if key in held:
                return held[key]
            why = f'the step that made {name}, run again, makes something else'
        raise ValueError(why)

    def made_from_reads(stood: DerivationRecord, k: int, reads: Sequence[tuple[str, str]],
                        through: frozenset[int],
                        marks: Mapping[str, Sequence[Sequence[float]]]) -> Any:
        from .shocks import Shock

        step, scratch = stood._steps[k], Project('replay')
        brought: dict[str, tuple[Any, str]] = {key[0]: found(key, through) for key in reads}
        for entry in step.get('linked', ()):
            if entry['name'] not in brought:
                with contextlib.suppress(ValueError):        # looked up, and not needed to run
                    brought[entry['name']] = found((entry['name'], entry['sha256']), through)
        for name, (holder, called) in brought.items():
            scratch[name] = copy.deepcopy(holder[called])
        for name, (holder, called) in brought.items():
            names = {there: here for here, (other, there) in brought.items() if other is holder}
            together = [names[each] for each in holder.object_group_of(called) or ()
                        if each in names]
            if len(together) > 1:
                scratch.link(*together)
            if called in holder.provenance:
                made = copy.deepcopy(holder.provenance[called])
                retarget_record(made, names)
                scratch.provenance[name] = made
            if holder.active_geometry == called:
                scratch.active_geometry = name
            # one made again is linked to one that was not as the two are in the project
            beside = project.object_group_of(record.aliases.get(name, name)) or ()
            apart = [each for each, (other, _there) in brought.items() if other is not holder
                     and record.aliases.get(each, each) in beside]
            if apart:
                scratch.link(name, *apart)
        for name, held_ in marks.items():
            scratch[name].shocks = tuple(Shock(*each) for each in held_)
        if marks:
            return scratch
        ran, then = _as_it_ran(stood, k)
        _called(scratch, then)
        before = set(scratch)
        _run_again(ran, k, run, scratch, ran._steps[k])
        _name_as_recorded(scratch, ran._steps[k], before)
        _called(scratch, {was: now for now, was in then.items()})
        return scratch

    return {key[0]: found(key, frozenset()) for key in wanted}


def _put_as_left(project: Any, record: DerivationRecord, scratch: Any,
                 entry: Mapping[str, Any]) -> bool:
    """Put what a step recorded by hand left in the project a replay runs in, with what is linked
    to it, where the project still holds it as recorded; whether it does."""
    held = record.aliases.get(entry['name'], entry['name'])
    if held not in project or content_hash(project[held]) != entry['sha256']:
        return False
    called = {now_called: name for name, now_called in record.aliases.items()}
    if entry['name'] in scratch:
        scratch.remove(entry['name'])
    scratch[entry['name']] = copy.deepcopy(project[held])
    there = [each for other in project.object_group_of(held) or () if other != held
             and (each := called.get(other, other)) in scratch
             and content_hash(scratch[each]) == content_hash(project[other])]
    if there:
        scratch.link(entry['name'], *there)
    return True


def _only_by_hand(steps: Sequence[Mapping[str, Any]], by_hand: Collection[int], name: str,
                  found: str | None) -> bool:
    """Whether what the project holds as `name` is what one of the steps `by_hand` left of it, with
    no other step before that one having read it."""
    left = next((k for k in sorted(by_hand) if any(
        entry['name'] == name and entry['sha256'] == found for entry in steps[k]['produced'])),
        None)
    return left is not None and not any(
        entry['name'] == name for k, step in enumerate(steps[:left]) if k not in by_hand
        for entry in step['reads'])


def _looked_up(scratch: Any, step: Mapping[str, Any]) -> tuple[dict[str, str], list[Any]]:
    """What a step can look up in the project it runs in, {name: hash}, and
    how each object it is given was made: every object its reads lead to
    (`Project.reached_from`), and any other a parameter names."""
    given = [e['name'] for e in step['reads']]
    given += [name for name in scratch if name not in given
              and any(_names_object(value, name) for value in step['params'].values())]
    found = dict.fromkeys(each for name in given for each in scratch.reached_from(name))
    read = {e['name'] for e in step['reads']}
    hashes = {name: content_hash(scratch[name])
              for name in sorted({*found, *given} - read)}
    made = []
    for name in given:
        entry = scratch.provenance.get(name) or {}
        made.append([name, json.dumps([entry.get(key) for key in ('verb', 'source', 'params')],
                                      sort_keys=True, default=repr)])
    return hashes, [made, [scratch.object_group_of(name) for name in given],
                    scratch.active_geometry]


class Replaying(NamedTuple):
    """What a replay is running: a record, and the step it is at, from 0."""

    record: DerivationRecord
    step: int


#: what a replay is running now; None outside one
_REPLAYED: ContextVar[Replaying | None] = ContextVar('replayed', default=None)


#: what is told of each edit in place before it is made; None where nobody asked
_WATCHED: ContextVar[Callable[[Any, tuple[str, ...]], None] | None] = ContextVar(
    'edits_watched', default=None)


@contextmanager
def edits_watched(watch: Callable[[Any, tuple[str, ...]], None]) -> Iterator[None]:
    """Have `watch(project, names)` called before each edit in place made
    inside, which it stops by raising. A session that has to know what is
    changed outside a derivation sets it; a script has no such thing."""
    held = _WATCHED.set(watch)
    try:
        yield
    finally:
        _WATCHED.reset(held)


def about_to_edit(project: Any, *names: str) -> None:
    """Tell whoever watches (`edits_watched`) that these objects of `project`
    are about to be changed in place."""
    watch = _WATCHED.get()
    if watch is not None:
        watch(project, names)


def being_replayed() -> Replaying | None:
    """The record and the step being run again on a copy, None outside a
    replay. A replay runs an operation outside its derivation, so one that
    needs what its record holds (what a person accepted, what the step used
    of the environment) asks here. Only `replay` sets it."""
    return _REPLAYED.get()


def acceptance_of(record: DerivationRecord | None, finding: str,
                  objects: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    """The first acceptance of `finding`, by its name, in a record; None when
    nobody accepted it. Without a record, that of the one being replayed: an
    operation that goes past a rule only on a recorded acceptance asks here,
    so it does the same when it is run again. The first stands, so a later
    one does not change what a step gave. With `objects`, the project, one of
    another object that had the name is not taken."""
    if record is None:
        replayed = being_replayed()
        if replayed is None:
            return None
        record = replayed.record
    now_there = () if objects is None else named_content(objects, finding)
    found = next((each for each in record.acceptances
                  if accepts(each, finding, now_there)), None)
    if found is None:
        asked_for(record, finding)
    return found


#: the findings an operation asked a person's acceptance of before any step
#: could record them, by the derivation (`asked_for`), the last ones asked last
_ASKED: OrderedDict[str, dict[str, None]] = OrderedDict()
_ASKED_HELD = 64


def asked_for(record: DerivationRecord, finding: str) -> None:
    """Remember that an operation went looking for a person's acceptance of
    `finding` in a derivation and found none: it is raised from then on, though
    no step has it, since a refused step records nothing."""
    key = record._mark
    held = _ASKED.setdefault(key, {})
    held.pop(finding, None)
    held[finding] = None
    _ASKED.move_to_end(key)
    while len(_ASKED) > _ASKED_HELD:
        _ASKED.popitem(last=False)


def void_acceptances(record: DerivationRecord, objects: Mapping[str, Any] | None = None,
                     environment: Any = None, event: Mapping[str, Any] | None = None
                     ) -> list[dict[str, Any]]:
    """The acceptances of a record that do not hold, each with `why`: of an issued one, as it was
    issued, when the finding was open again or there was none of it; of one in work, those whose
    finding is there of other data than it was accepted of. One that came along from the
    revision before is held to the same: the finding is there of other data, or it was of what
    that revision would issue. Of a finding that is not there at all it is not said."""
    if record.frozen:
        from ..report.recorded import OPEN_FINDINGS

        if OPEN_FINDINGS not in (record.issued or {}):
            return []
        at_issue = record.issued[OPEN_FINDINGS]
        waiting = {_kind_of(each) for each in at_issue if not each.get('accepted')}
        there = {_kind_of(each) for each in at_issue}
        left = [given for given in record.acceptances if not any(
            each.get('accepted') and one_finding(given, each)
            and (given['by'], given['at']) == (each['accepted']['by'], each['accepted']['at'])
            for each in at_issue)]
        return [{**given, 'why': why} for given in left if (why := _carried_void(given, there)
                if given.get('carried_from') else DATA_CHANGED if _kind_of(given) in waiting
                or any(one_finding(given, each) for each in at_issue) else
                'the finding is not in what was issued')]
    if objects is None or not record.acceptances:
        return []
    bare = copy.copy(record)
    bare._acceptances = []
    found = open_findings(objects, bare, environment, event)
    left = _of_removed(record, event)
    kinds = {_kind_of({'finding': str(each.finding), 'key': getattr(each.finding, 'key', '')})
             for each in found}
    of_removed = {k: f'{said} was removed from the event' for k, given in enumerate(
        record.acceptances) if (said := ' and '.join(dict.fromkeys(
            source for name in _about(given) for source in left.get(name, ()))))}
    return [{**given, 'why': why} for k, given in enumerate(record.acceptances)
            if (why := of_removed.get(k)) or (why := _carried_void(given, kinds) if given.get('carried_from') else
                DATA_CHANGED if _kind_of(given) in kinds else '')
            and not any(accepts(given, each.finding, each.of) for each in found)]


def _about(given: Mapping[str, Any]) -> list[str]:
    """The names of the objects an acceptance is of, as its finding names them."""
    parts = str(given.get('key') or '').split(' | ')[1:4]
    return [name for part in parts for name in (part, *part.split(', ')) if name] or [
        str(given['finding']).partition(' (')[2].partition('): ')[0]]


def _of_removed(record: DerivationRecord, event: Mapping[str, Any] | None
                ) -> dict[str, list[str]]:
    """{object: the sources} of each source a step read that the event does not list now, and of
    each object made of such ones and of nothing else."""
    if event is None:
        return {}
    listed = {each['object'] for each in event['sources']}
    steps = [each['step'] for each in record._history if 'step' in each] + record._steps
    used = {name for step in steps for name in step.get('environment', {}).get('sources', ())}
    gone = {name for name in used if record.aliases.get(name, name) not in listed}
    behind = {name: {name} for name in used}
    more = bool(gone)
    while more:
        more = False
        for step in steps:
            for i, made in enumerate(step['produced']):
                of = set().union(*(behind.get(each, ()) for each in made_from(step, i)))
                if made['name'] not in used and not of <= behind.setdefault(made['name'], set()):
                    behind[made['name']] |= of
                    more = True
    return {record.aliases.get(name, name): sorted(record.aliases.get(each, each) for each in of)
            for name, of in behind.items() if of and of <= gone}


def _carried_void(given: Mapping[str, Any], there: Collection[tuple[str, str]]) -> str:
    """Why an acceptance of an earlier revision that settles nothing in this one does not hold,
    where the kinds of finding `there` are; '' where nothing says that it does not."""
    if _kind_of(given) in there:
        return DATA_CHANGED
    return f'it was of what revision {given["carried_from"]} issued' \
        if _kind_of(given)[0] in _OF_THE_ISSUE else ''


#: the kinds of finding there is one of to a derivation, of what it would issue
_OF_THE_ISSUE = ('no_check', 'check_time', 'terms_unspent')
#: why an acceptance does not hold: said after "No longer holds: "
DATA_CHANGED = 'the data changed'


def _kind_of(finding: Mapping[str, Any]) -> tuple[str, str]:
    """What a finding is and its channel, without its size and the name of its record, which a step
    done again gives another number."""
    key = str(finding.get('key') or '').split(' | ')
    if key[0] in _OF_THE_ISSUE:
        return key[0], ''
    return (key[0], key[3]) if len(key) > 4 else (str(finding['finding']).partition(' (')[0], '')


def is_raised(objects: Mapping[str, Any], record: DerivationRecord, finding: str,
              environment: Any = None, event: Mapping[str, Any] | None = None) -> bool:
    """Whether anything raised `finding` in a derivation: a step found it, it is
    open there whatever is issued, an operation asked for its acceptance, or
    somebody accepted it before. `environment` and `event` are as
    `open_findings` takes them."""
    if (finding in _ASKED.get(record._mark, ())
            or any(each['finding'] == finding for each in record._acceptances)
            or any(name == finding for step in record._steps for name, _of in _found_in(step))
            or any(finding == each[-1] for each in _changed_outside(objects, record))
            or _stands_of_a_source(objects, event, finding)):
        return True
    made = [None, *(each.name for each in products(objects, record, object))]
    if any(finding == each.finding for of in made
           for each in open_findings(objects, record, environment, event, of)):
        return True
    # one that what was accepted of a source answered with it: a list of both may be accepted in turn
    before = copy.copy(record)
    before._acceptances = []
    return any(finding == each.finding
               for each in open_findings(objects, before, environment, event))


def raised_as(objects: Mapping[str, Any], record: DerivationRecord, words: str,
              environment: Any = None, event: Mapping[str, Any] | None = None) -> list[str]:
    """The findings that read as `words` do, by the names they are accepted by: those open now,
    else the one an operation asked for last. Several where the words are of more than one."""
    asked = ' '.join(unmarked(words).split())

    def alike(finding: str) -> bool:
        return ' '.join(unmarked(finding).split()) == asked

    found = [each.finding for each in open_findings(objects, record, environment, event)
             if alike(each.finding) or alike(each.words)
             or alike(getattr(each.finding, 'former', ''))]
    return list(dict.fromkeys(found)) or [
        each for each in reversed(_ASKED.get(record._mark, ())) if alike(each)][:1]


def accepted_in(record: DerivationRecord, step: Mapping[str, Any], read: str,
                found: SpecifyFinding) -> dict[str, Any] | None:
    """The acceptance, in the record, of a finding a step recorded of the
    object `read`; None when nobody accepted it."""
    name = _finding_name(step, found)
    content = _content_of(step, read, name)
    return next((each for each in reversed(record.acceptances)
                 if accepts(each, name, content)), None)


def _run_again(record: DerivationRecord, k: int, run: Callable[[Any, str, dict[str, Any]], Any],
               scratch: Any, step: Mapping[str, Any]) -> None:
    held = _REPLAYED.set(Replaying(record, k))
    try:
        run(scratch, step['operation'], copy.deepcopy(step['params']))
    finally:
        _REPLAYED.reset(held)


def replay(project: Any, record: DerivationRecord,
           run: Callable[[Any, str, dict[str, Any]], Any] | None = None,
           cache: StageCache | None = None, tolerance: float = TOLERANCE,
           progress: Callable[[int, int], None] | None = None) -> dict[str, Any]:
    """Run a record's operations again and compare what each gives with what
    was recorded.

    The operations run on copies, so nothing in the project changes. An
    object with the hash recorded is the one recorded. One without is
    compared by its numbers (`core.fingerprint.compare`): with the object
    itself when the project still holds what was recorded, and otherwise
    with the fingerprint in the record. What a comment calls the objects a
    result was made from is not compared: a rename changes no result.

    Parameters
    ----------
    project : Project
        Where the record's inputs are looked up, by name.
    record : DerivationRecord
        Open or issued.
    run : callable, optional
        ``run(project, operation, params)``, which runs an operation by name
        on a project and raises KeyError for a name it does not know. The
        analysis service's own operations when omitted.
    cache : StageCache, optional
        Results to reuse and add to. A step found there is not run, which
        its entry says (`cached`); a replay that is to prove a record is
        run without one.
    tolerance : float, default 1e-9
        The largest relative difference that is still the same. This
        project's own (`core.fingerprint.TOLERANCE`).

    Returns
    -------
    dict
        `matches`: true when every step that recorded an output gave it, to
        the bit or within the tolerance, one that made nothing ran, and every
        input is as recorded in the same way; false also when no step ran, and
        when one could not be
        confirmed (`UNCONFIRMED`: a record that holds only a sample of the
        values, and the sample agrees). `identical`: true when all
        that was to the bit. `tolerance`, as given. `inputs`: per input,
        `name`, `now_called` (its name in the project, which a rename
        since an issue changed), `recorded` and `found` hashes (None when
        it is gone),
        `matches`, and what `core.fingerprint.compare` says (`verdict`,
        `difference`, `tolerance`, `where`, `added`, `by`), its `by` 'hash'
        where the hash settled it. `steps`: per step, `step` (from 0),
        `stage`, `operation`, `status` (`IDENTICAL`, `WITHIN`,
        `UNCONFIRMED`, `DIFFERS`, `NOT_COMPARED`, `FAILED`, `NOT_RUN`,
        `IN_PLACE`, `SOURCES_CHANGED`, `BY_HAND`), `why`, `cached` and
        `produced`, each with `name`, `recorded`, `found` and the same
        comparison, and `linked`: what it could look up from what it read
        that is not as recorded (`name`, and the hashes `recorded` and
        `found`, None where there was or is none; empty also for a record
        that does not say), and `life`: in words, what of the service life
        it used is not as recorded (its event, what the event says of its
        sources, another event of the life), which makes it `DIFFERS`
        whatever it gave. `sources_changed`: for an issued record, in words,
        what it rests on that is not as it was when it was issued: its event,
        what the event says of a source, an object it started from, or one
        linked to what it read. A step any of those reach is
        `SOURCES_CHANGED` where it would be `DIFFERS` or `FAILED`: what it
        gives now says nothing of the revision. `findings`: what is found of it now against what it
        was issued with (`findings_since_issue`), None where it keeps none; it is no part of
        `matches`, which is of results. A step whose input a later step changed in
        place is not run, and is `IN_PLACE`. One recorded by hand that says no operation and
        parameters to run is `BY_HAND`, which is no part of `matches`: the steps after it read
        what it left, where the project holds that as it was recorded, and are `UNCONFIRMED`
        where it does not. `by_hand`: how many were so. `objects`: what the steps made, by the name recorded.
        `software` and `recorded_software`, the versions now and then.
    """
    tolerance = check_tolerance(tolerance)
    cannot: Callable[[Any, str, Mapping[str, Any]], str] | None = None
    if run is None:
        from ..service.ops_environment import cannot_run as cannot
        from ..service.ops_environment import run_operation as run

    scratch, hashes = _scratch(project, record)

    def against(name: str, recorded: str, result: bool = False) -> dict[str, Any]:
        found = hashes.get(name)
        said = {'name': name, 'recorded': recorded, 'found': found}
        if found is None:
            return {**said, 'verdict': DIFFERS, 'difference': None, 'tolerance': tolerance,
                    'where': ['it is not there'], 'added': [], 'by': 'nothing'}
        if found == recorded:
            return {**said, 'verdict': IDENTICAL, 'difference': 0.0, 'tolerance': tolerance,
                    'where': [], 'added': [], 'by': 'hash'}
        held = project.get(record.aliases.get(name, name))
        if held is not None and content_hash(held) != recorded:
            held = None
        was = record.fingerprint(name, recorded)
        if result:
            was, held = _but_for_names(was, held, scratch[name], {*scratch, *hashes})
        return {**said, **compare(was, scratch[name], tolerance, held)}

    inputs = [{**against(name, recorded), 'now_called': record.aliases.get(name, name)}
              for name, recorded in record.inputs().items()]
    for each in inputs:
        each['matches'] = each['verdict'] in (IDENTICAL, WITHIN)
    in_place = record.changed_in_place(hashes)
    for each in inputs:
        if each['name'] in in_place:
            each['where'] = [f'step {in_place[each["name"]] + 1} changed it in place']
    objects: dict[str, Any] = {}
    steps: list[dict[str, Any]] = []
    held_back: dict[str, int] = {}              # what a step a person alone may run would make
    by_hand: set[int] = set()                   # the steps no operation does again
    lost: dict[str, int] = {}                   # what one of those left that is not here now
    for k, step in enumerate(record.steps):
        if progress is not None:
            progress(k, len(record.steps))
        said: dict[str, Any] = {'step': k, 'stage': step['stage'],
                                'operation': step['operation'], 'status': NOT_RUN, 'why': '',
                                'cached': False, 'produced': [], 'linked': [],
                                'person_only': False}
        steps.append(said)
        if step.get('by_hand') and cannot is not None and (
                why := cannot(scratch, step['operation'], step['params'])):
            by_hand.add(k)
            said.update(status=BY_HAND, why=why)
            for entry in step['produced']:
                name = entry['name']
                if _put_as_left(project, record, scratch, entry):
                    hashes[name] = entry['sha256']
                    objects[name] = scratch[name]
                    lost.pop(name, None)
                else:
                    hashes.pop(name, None)
                    lost[name] = k
            continue
        changed = [e['name'] for e in step['reads'] if in_place.get(e['name'], -1) >= k]
        if changed:
            said.update(status=IN_PLACE, why='; '.join(
                f'step {in_place[name] + 1} changed {name} in place, and what this step read is '
                'not in the project' for name in changed))
            _forget(hashes, step, in_place)
            continue
        gone = [entry['name'] for entry in step['reads'] if entry['name'] not in hashes]
        # what a step was to make is not there until it has made it: a step
        # that fails leaves nothing for a later one to read
        for entry in step['produced']:
            if entry['name'] not in {read['name'] for read in step['reads']}:
                hashes.pop(entry['name'], None)
        if gone and all(name in lost for name in gone):
            said.update(status=UNCONFIRMED, why='; '.join(
                f'it rests on {name} as step {lost[name] + 1}, recorded by hand, left it, which '
                'the project does not hold' for name in gone))
            lost.update({entry['name']: lost[gone[0]] for entry in step['produced']})
            continue
        if gone and all(name in held_back for name in gone):
            said.update(status=UNCONFIRMED, person_only=True, why='it rests on step '
                        f'{min(held_back[name] for name in gone) + 1}, which was not run')
            held_back.update({entry['name']: k for entry in step['produced']})
            continue
        if gone:
            said['why'] = f'{", ".join(map(repr, gone))} is not there to read'
            continue
        beside, how = _looked_up(scratch, step)
        said['linked'] = _links_apart(step, beside)
        # what the step kept of the service life it used is part of what its result rests on
        key = StageCache.key(step, hashes, [beside, how, step.get('quality')])
        made = cache.get(key) if cache is not None else None
        if made is not None:
            said['cached'] = True
            for name, obj in made:
                scratch[name] = obj
            together, provenance = cache.beside(key)
            for name, group in together.items():
                group = [each for each in group if each in scratch]
                if len(group) > 1:
                    scratch.link(*group)
            scratch.provenance.update(provenance)
        else:
            before = set(scratch)
            alone = True
            try:
                _run_again(record, k, run, scratch, step)
            except KeyError as error:
                if error.args[:1] != (step['operation'],):
                    said.update(status=FAILED, why=f'{error}')
                else:
                    said['why'] = f'no operation is called {step["operation"]!r} here'
                _forget(hashes, step)
                continue
            except Cancelled:                               # by whoever asked for the replay
                raise
            except Exception as error:                      # noqa: BLE001 (said, per step)
                said.update(status=FAILED, why=str(error) or type(error).__name__)
                _forget(hashes, step)
                if getattr(error, 'reason', None) == 'person_only':
                    # refused to whoever asks, which says nothing of what the step gives
                    said.update(status=UNCONFIRMED, person_only=True)
                    held_back.update({entry['name']: k for entry in step['produced']})
                continue
            _name_as_recorded(scratch, step, before)
            # one that made more than the record lists is run again: a later
            # step may look the rest up
            alone = set(scratch) - before <= {e['name'] for e in step['produced']}
        for entry in step['produced']:
            name = entry['name']
            found = content_hash(scratch[name]) if name in scratch else None
            if found is None:
                hashes.pop(name, None)
            else:
                hashes[name] = found
                objects[name] = scratch[name]
            said['produced'].append(against(name, entry['sha256'], True))
        if not step['produced']:
            said['status'] = NOT_COMPARED
        else:
            verdicts = {each['verdict'] for each in said['produced']}
            said['status'] = next(verdict for verdict in (DIFFERS, UNCONFIRMED, WITHIN, IDENTICAL)
                                  if verdict in verdicts)
            if said['status'] != IDENTICAL:
                said['why'] = '; '.join(_why(each) for each in said['produced']
                                        if each['verdict'] == said['status'])
                said['why'] += ''.join(
                    f'; {each["name"]}, linked to what it read, '
                    + ('was not there then' if each['recorded'] is None else
                       'is not there now' if each['found'] is None else 'changed since')
                    for each in said['linked'])
            if cache is not None and made is None and alone and all(
                    each['found'] is not None for each in said['produced']):
                names = [e['name'] for e in step['produced']]
                cache.put(key, [(name, scratch[name]) for name in names],
                          ({name: scratch.object_group_of(name) or [] for name in names},
                           {name: scratch.provenance[name] for name in names
                            if name in scratch.provenance}))
    for said, step in zip(steps, record.steps, strict=True):
        said['life'] = _life_apart(project, record, step)
        if said['life']:
            # the numbers it gave are in `produced`: what they were made for is not what it was
            if said['status'] in (IDENTICAL, WITHIN, UNCONFIRMED, NOT_COMPARED):
                said['status'] = DIFFERS
            said['why'] = '; '.join(filter(None, (*said['life'], said['why'])))
    since: list[str] = []
    if record.frozen:
        apart = {each['name']: each['found'] for each in inputs
                 if not each['matches'] and each['name'] not in in_place}
        since = list(dict.fromkeys(
            [(f'{record.aliases.get(name, name)} '
              + ('is not in the project' if found is None else 'was changed since'))
             for name, found in apart.items()]
            + [f'{record.aliases.get(name, name)}, linked to what it read, '
               + ('is not there now' if found is None else 'was changed since')
               for said in steps for name, found in _links_since(record, said).items()]
            + [each for said in steps for each in said['life']]))
        life = project.get(record.aliases.get(record.environment, record.environment))
        if life is not None and not any(said['life'] for said in steps):
            # such as a source it lists now and no step read
            since += life_since(record, life)
        touched = [k for k, said in enumerate(steps)
                   if said['life'] or _links_since(record, said)]
        for k in record.invalidated(apart, touched):
            if steps[k]['status'] in (DIFFERS, FAILED):
                steps[k]['status'] = SOURCES_CHANGED
    ran = [each for each in steps if each['status'] != BY_HAND]
    compared = [each for each in ran if each['status'] != NOT_COMPARED]
    # what only such a step read, and changed where it stood, has nothing left to be held to
    held_to = [each for each in inputs if each['matches']
               or not _only_by_hand(record.steps, by_hand, each['name'], each['found'])]
    return {'matches': (bool(ran) and all(each['status'] in (IDENTICAL, WITHIN)
                                          for each in compared)
                        and all(each['matches'] for each in held_to)),
            'identical': (bool(ran) and all(each['status'] == IDENTICAL for each in compared)
                          and all(each['verdict'] == IDENTICAL for each in held_to)),
            'by_hand': len(by_hand),
            'tolerance': tolerance, 'inputs': inputs, 'steps': steps, 'objects': objects,
            'sources_changed': since, 'findings': findings_since_issue(project, record),
            'software': software(), 'recorded_software': record.software}


def _comments(obj: Any) -> list[str]:
    said = getattr(obj, 'comment', None)
    return [said] if isinstance(said, str) else [str(each) for each in (() if said is None
                                                                        else said)]


def _same_but_for_names(was: Sequence[str], now_said: Sequence[str], names: Iterable[str]
                        ) -> bool:
    """Whether comments are the ones recorded but for what the objects they name are called."""
    known = _names(names)

    def like(said: str) -> str:
        parts, at = [], 0
        for found in known.finditer(said):
            parts += [re.escape(said[at:found.start()]), '.+?']
            at = found.end()
        return ''.join([*parts, re.escape(said[at:])])

    return len(was) == len(now_said) and all(
        then == now_is or re.fullmatch(like(now_is), then, re.DOTALL) is not None
        for then, now_is in zip(was, now_said, strict=True))


def _but_for_names(fingerprint: dict[str, Any] | None, held: Any, found: Any,
                   names: Iterable[str]) -> tuple[dict[str, Any] | None, Any]:
    """What was recorded of a result, its fingerprint and the object itself where that is held,
    to compare with what a replay gave: a comment says what a result came from by the name that
    had then, and a name is no result. One that says anything else otherwise is left to differ;
    one the fingerprint has only a digest of cannot say, and is left out."""
    said, names = _comments(found), tuple(names)
    if held is not None:
        if said and type(held) is type(found) and held.comment != found.comment \
                and _same_but_for_names(_comments(held), said, names):
            held = copy.deepcopy(held)
            held.comment = found.comment
        return fingerprint, held
    if fingerprint is None:
        return None, None

    def same(value: Mapping[str, Any]) -> bool:
        text = value.get('text')
        return text is None or _same_but_for_names(
            [text] if isinstance(text, str) else text, said, names)

    return {**fingerprint, 'fields': {
        place: value for place, value in fingerprint['fields'].items()
        if not (re.search(r'[/@]comment$', place) and same(value))}}, None


def _life_apart(project: Any, record: DerivationRecord, step: Mapping[str, Any]) -> list[str]:
    """What of the service life a step used is not what the environment says now,
    in words; none for a step that recorded none of it."""
    used = step.get('environment')
    if used is None:
        return []
    called = record.aliases.get(record.environment, record.environment)
    life = project.get(called)
    if life is None:
        return [f'the environment {called} is not there now']
    own = event_of(record, life)
    event = next((each for each in life.events if each['name'] == own), None)
    if event is None:
        return [f'{called} has no event {record.event} now']
    out = [] if event_hash(event) == used['event'] else [
        f'the event {record.event} was changed since']
    now_said = {source['object']: source_hash(source) for source in event['sources']}
    for name, recorded in used['sources'].items():
        found = now_said.get(record.aliases.get(name, name))
        if found != recorded:
            out.append(f'{name} is no longer a source of {record.event}' if found is None else
                       f'what {record.event} says of {name} was changed since')
    return out + [f'the event {name} was changed since'
                  for _k, name, _said in _life_changed([step], life, record.event,
                                                       record.event_names)]


#: how many of an object's differences a replay's words name; `where` has them all
_SAID = 3


def _why(said: Mapping[str, Any]) -> str:
    """A comparison in words."""
    if said['verdict'] == WITHIN:
        by = '' if said['by'] == 'values' else ', by the sums over all its values recorded'
        return (f'{said["name"]} is the same within {said["tolerance"]:.3g}: its largest '
                f'relative difference is {said["difference"]:.3g}{by}')
    if said['verdict'] == UNCONFIRMED:
        return f'{said["name"]} cannot be confirmed: {"; ".join(said["where"][:_SAID])}'
    more = len(said['where']) - _SAID
    return (f'{said["name"]} differs' + ('' if said['difference'] is None else
                                         f' by as much as {said["difference"]:.3g}, relative')
            + ': ' + '; '.join(said['where'][:_SAID]) + (f'; and {more} more' if more > 0 else ''))


def _forget(hashes: dict[str, str], step: Mapping[str, Any],
            but: Collection[str] = ()) -> None:
    """After a step that did not give its outputs, none of them is there to
    read, one it changes in place included; `but` those that are there as
    the derivation left them."""
    for entry in step['produced']:
        if entry['name'] not in but:
            hashes.pop(entry['name'], None)


def _links_apart(step: Mapping[str, Any], now_there: Mapping[str, str]) -> list[dict[str, Any]]:
    """What a step can look up now that is not what it could then."""
    if 'linked' not in step:
        return []
    then = {entry['name']: entry['sha256'] for entry in step['linked']}
    return [{'name': name, 'recorded': then.get(name), 'found': now_there.get(name)}
            for name in dict.fromkeys([*then, *now_there])
            if then.get(name) != now_there.get(name)]


def _links_since(record: DerivationRecord, said: Mapping[str, Any]) -> dict[str, str | None]:
    """{name: hash now} of what a replayed step looked up that was changed or taken away since,
    and that no step of the record made."""
    made = {entry['name'] for step in record.steps for entry in step['produced']}
    return {each['name']: each['found'] for each in said['linked']
            if each['recorded'] is not None and each['name'] not in made}


def _name_as_recorded(scratch: Any, step: Mapping[str, Any], before: set[str]) -> None:
    """Give what an operation just added the names the record has for it, in
    order: in the project it ran in, a name may have been taken."""
    wanted = [e['name'] for e in step['produced'] if e['name'] not in before]
    added = [name for name in scratch if name not in before]
    # through names longer than any there is, so two that swap do not meet
    apart = '~' * (1 + max(map(len, [*scratch, *wanted]), default=0))
    held = [scratch.rename(name, f'{apart}{k}') for k, name in enumerate(added[:len(wanted)])]
    for name, recorded in zip(held, wanted, strict=False):
        if recorded in scratch:
            scratch.remove(recorded)
        scratch.rename(name, recorded)


def _called(scratch: Any, names: Mapping[str, str]) -> None:
    """Rename the objects of a project a step is run in, all of them at once."""
    apart = '~' * (1 + max(map(len, [*scratch, *names.values()]), default=0))
    held = {scratch.rename(old, f'{apart}{k}'): new
            for k, (old, new) in enumerate(names.items()) if old in scratch}
    for old, new in held.items():
        scratch.rename(old, new)


def run_through(project: Any, record: DerivationRecord, product: str,
                instead: Callable[[Any], Any],
                run: Callable[[Any, str, dict[str, Any]], Any] | None = None) -> tuple[Any, list[str]]:
    """What a record's steps make as `product`, the name it recorded, when
    what they combine is put through `instead` first: the object, and the
    names of what was put through.

    The steps run on copies, each with the params it had. `instead` is given
    each object the steps before Combine left or the record started from, at
    the first step from Combine on that reads it, and returns what stands for
    it there, or None for the object itself.

    Raises
    ------
    ValueError
        For a product no step made, and for a step that cannot be run again.
    """
    if run is None:
        from ..service.ops_environment import run_operation as run

    held = record
    if being_replayed() is not None:                # a replay has everything as it was recorded
        held = copy.copy(record)
        held.aliases = {}
    steps = record.steps
    made_at = _made_by(steps, len(steps), product)
    if made_at is None:
        raise ValueError(f'no step of the derivation made {product}')
    scratch, _hashes = _scratch(project, held)
    settled: set[str] = set()                       # put through, or made from what was
    changed: list[str] = []
    for k, step in enumerate(steps[:made_at + 1]):
        late = STAGES.index(step['stage']) >= STAGES.index('combine')
        if late:
            for name in dict.fromkeys(entry['name'] for entry in step['reads']):
                if name in settled or name not in scratch:
                    continue
                settled.add(name)
                stands = instead(scratch[name])
                if stands is not None:
                    scratch[name] = stands
                    changed.append(name)
        before = set(scratch)
        try:
            _run_again(record, k, run, scratch, step)
        except Exception as error:
            raise ValueError(f'step {k + 1}, {step["operation"]}, could not be run again: '
                             f'{error}') from error
        _name_as_recorded(scratch, step, before)
        if late:
            settled.update(entry['name'] for entry in step['produced'])
    if product not in scratch:
        raise ValueError(f'the derivation run again made no {product}')
    return scratch[product], changed


def _model_since(steps: Sequence[Mapping[str, Any]], objects: Mapping[str, Any],
                 specification: str | None) -> list[OpenFinding]:
    """What became of the article model a specification was tailored to after
    the tailoring read it: a later model that names it as its parent, which
    only deriving again settles, and a check that found it other than
    current, which a person may accept for that check."""
    from .article_model import ArticleModel, refreshed_as

    made = next((k for k in reversed(range(len(steps)))
                 if any(entry['name'] == specification for entry in steps[k]['produced'])),
                len(steps))
    at = next((k for k in reversed(range(made))
               if steps[k]['operation'] == 'project.attach_article_model'), None)
    if at is None:
        return []
    held = next((entry for entry in steps[at].get('quality') or () if 'model_hash' in entry), None)
    if held is None:
        return []
    stage, read, out = steps[at]['stage'], held['model_hash'], []
    later = refreshed_as(objects, read)
    if later:
        out.append(OpenFinding(
            stage, _of('model_changed', f'It is derived from a superseded model: {read} was '
                       f'replaced by {", ".join(later)}', read, later),
            f'Tailor again to {later[-1]}', False, step=at, kind='model_changed'))
    for name, model in objects.items():
        if not isinstance(model, ArticleModel) or model.model_hash != read:
            continue
        check = model.last_check
        if check.seq != held['check'] and not check.current:
            out.append(OpenFinding(
                stage, _of('model_changed', f'{name}, {read}, was {check.describe()}, after the '
                           f'tailoring read it at check {held["check"]}', name, read,
                           held['check'], check.seq, check.verdict),
                'Measure the article again and tailor to that model',
                True, step=at, kind='model_changed'))
    return out
