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

`replay` runs the recorded operations again, on copies, and says for each
whether it gave what was recorded: to the bit, within a tolerance, not, or
that the record does not hold enough to say.
`StageCache` keeps results by what they
were made from, so a replay with a changed input runs only the steps that
input reaches (`DerivationRecord.invalidated`).
"""

from __future__ import annotations

import copy
import difflib
import hashlib
import json
import math
from collections import OrderedDict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import numpy as np

from .environment import content_hash
from .fingerprint import (
    DIFFERS,
    IDENTICAL,
    TOLERANCE,
    UNCONFIRMED,
    WITHIN,
    check_tolerance,
    compare,
)

#: the record's schema
SCHEMA = 'hertzforge-derivation/1'

#: the stages of a derivation, in the order they are usually worked
STAGES = ('sources', 'screen', 'reduce', 'combine', 'shape', 'margin_duration', 'check_issue')

#: who can have chosen a parameter's value
CHOOSERS = ('person', 'default', 'agent')

#: what a replay says of a step beside the four verdicts of a comparison
#: (`IDENTICAL`, `WITHIN`, `UNCONFIRMED` and `DIFFERS`, the worst of its
#: outputs'): it ran
#: and there was nothing recorded to compare; it raised; or it was not run (no
#: such operation, or an input it needs is missing or was not made)
NOT_COMPARED, FAILED, NOT_RUN = 'not_compared', 'failed', 'not_run'


def now() -> str:
    """The time, in UTC, as a record states it."""
    return datetime.now(UTC).isoformat(timespec='seconds')


def software() -> str:
    """The version of Hertzforge a step is made with."""
    from .. import __version__

    return __version__


def plain(value: Any) -> Any:
    """`value` as JSON holds it: numpy numbers and arrays as Python's,
    tuples as lists. TypeError for what JSON cannot hold, and ValueError for
    a number that is not finite, since no two readers agree on writing one."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, np.generic):
        return plain(value.item())
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f'a derivation record holds finite numbers, not {value}')
        return value
    if isinstance(value, np.ndarray):
        return plain(value.tolist())
    if isinstance(value, Mapping):
        if not all(isinstance(key, str) for key in value):
            raise TypeError('a derivation record\'s mappings are keyed by text')
        return {key: plain(each) for key, each in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(each) for each in value]
    raise TypeError(f'a derivation record cannot hold a {type(value).__name__}')


def canonical(value: Any) -> bytes:
    """`value` as canonical JSON: keys sorted, no spaces, UTF-8."""
    return json.dumps(plain(value), sort_keys=True, separators=(',', ':'),
                      ensure_ascii=False, allow_nan=False).encode('utf-8')


def digest(value: Any) -> str:
    """The SHA-256 of `value`'s canonical JSON, as hex."""
    return hashlib.sha256(canonical(value)).hexdigest()


def choice(by: str, name: str | None = None, approved_by: str | None = None) -> dict[str, Any]:
    """Who chose a parameter's value, checked.

    Parameters
    ----------
    by : str
        One of `CHOOSERS`.
    name : str, optional
        The person's or the agent's name.
    approved_by : str, optional
        For an agent's choice, the person who approved it.

    Returns
    -------
    dict
        `by`, with `name` and `approved_by` when there are any.
    """
    if by not in CHOOSERS:
        raise ValueError(f'a value is chosen by one of {", ".join(CHOOSERS)}, not {by!r}')
    if approved_by and by != 'agent':
        raise ValueError(f'only an agent\'s choice is approved, not a {by}\'s')
    if name and by == 'default':
        raise ValueError('nobody chose a default, so it names nobody')
    return {'by': by, **({'name': str(name)} if name else {}),
            **({'approved_by': str(approved_by)} if approved_by else {})}


def _checked_choice(held: Any) -> dict[str, Any]:
    if isinstance(held, str):
        return choice(held)
    if not isinstance(held, Mapping) or not {'by'} <= set(held) <= {'by', 'name', 'approved_by'}:
        raise ValueError('who chose a value is one of '
                         f'{", ".join(CHOOSERS)}, or a mapping of by, name and approved_by')
    return choice(**held)


def _object_entries(entries: Iterable[Any], what: str) -> list[dict[str, Any]]:
    out = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            entry = dict(zip(('name', 'sha256'), entry, strict=True))
        if not entry.get('name') or not entry.get('sha256') \
                or not set(entry) <= {'name', 'sha256', 'param', 'label', 'fingerprint'}:
            raise ValueError(f'what a step {what} is given by its name and its sha256')
        out.append({key: plain(value) if key == 'fingerprint' else str(value)
                    for key, value in entry.items() if value is not None})
    return out


def _quality_entries(entries: Iterable[Any], read: Collection[str]) -> list[dict[str, Any]]:
    out = []
    for entry in entries:
        held = plain(entry)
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
        return '\n'.join(new if line == old else line for line in value.split('\n'))
    if isinstance(value, list):
        return [_renamed_param(each, old, new) for each in value]
    return value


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
        and `sha256` of the record it was started from.
    specification : dict or None
        The `name` and `sha256` of the specification issued.
    issued : dict or None
        `by` and `at`.
    created : str
        When it was started, in UTC.
    software : str
        The Hertzforge version it was started with; each step has its own.
    aliases : dict
        What a frozen record's objects are called now, by the name
        recorded. Not part of the record: a rename in the project leaves
        its hash alone.
    """

    _MEMBERS = ('environment', 'event', 'event_held', 'revision', 'supersedes',
                'specification', 'issued', 'created', 'software')

    def __init__(self, environment: str = '', event: str = '') -> None:
        self.environment: str = str(environment)
        self.event: str = str(event)
        self.event_held: dict[str, Any] | None = None
        self.revision: str | None = None
        self.supersedes: dict[str, Any] | None = None
        self.specification: dict[str, Any] | None = None
        self.issued: dict[str, Any] | None = None
        self.created: str = now()
        self.software: str = software()
        self.aliases: dict[str, str] = {}
        self._steps: list[dict[str, Any]] = []
        self._acceptances: list[dict[str, Any]] = []
        self._seal: str | None = None

    # ---- reading -----------------------------------------------------------

    @property
    def steps(self) -> list[dict[str, Any]]:
        """The steps, in order, as copies: each with `stage`, `operation`,
        `params`, `chosen` (param to who chose it), `reads`, `produced`,
        `note`, `references`, `at` and `software`, and, where it was given
        them, `quality` and `presets` (`append_step`)."""
        return copy.deepcopy(self._steps)

    @property
    def acceptances(self) -> list[dict[str, Any]]:
        """What was accepted, as copies: each with `finding`, `by`, `text`
        and `at`."""
        return copy.deepcopy(self._acceptances)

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
        return digest(self.as_dict())

    @property
    def intact(self) -> bool:
        """Whether an issued record is still what was issued: its hash is
        the one taken then. True for an open one."""
        return self._seal is None or self._seal == self.sha256

    def as_dict(self) -> dict[str, Any]:
        """The record as plain data: what its hash is taken over."""
        return copy.deepcopy({
            'schema': SCHEMA, **{name: getattr(self, name) for name in self._MEMBERS},
            'steps': self._steps, 'acceptances': self._acceptances})

    def to_json(self) -> str:
        """The record's canonical JSON (`from_json` reads it)."""
        return canonical(self.as_dict()).decode('utf-8')

    @classmethod
    def from_json(cls, text: str | bytes, seal: str | None = None) -> DerivationRecord:
        """A record from its JSON.

        Parameters
        ----------
        text : str or bytes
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
        held = json.loads(text)
        if not isinstance(held, dict) or held.get('schema') != SCHEMA:
            said = held.get('schema') if isinstance(held, dict) else None
            raise ValueError(f'this is not a {SCHEMA} record'
                             + (f'; it says {said!r}' if said else ''))
        out = cls()
        for name in cls._MEMBERS:
            setattr(out, name, held.get(name))
        out._steps = list(held.get('steps', ()))
        out._acceptances = list(held.get('acceptances', ()))
        if out.issued is not None:
            out._seal = out.sha256 if seal is None else seal
        return out

    def unapproved(self) -> list[tuple[int, str]]:
        """(step, param) of every value an agent chose that no person has
        approved, steps from 0."""
        return [(k, name) for k, step in enumerate(self._steps)
                for name, chosen in step['chosen'].items()
                if chosen['by'] == 'agent' and not chosen.get('approved_by')]

    def names(self) -> list[str]:
        """Every object a step read or produced, by the name recorded."""
        return list(dict.fromkeys(entry['name'] for step in self._steps
                                  for entry in (*step['reads'], *step['produced'])))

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
        return next((copy.deepcopy(entry['fingerprint']) for step in self._steps
                     for entry in (*step['reads'], *step['produced'])
                     if entry['name'] == name and entry['sha256'] == sha256
                     and entry.get('fingerprint')), None)

    def current_inputs(self, objects: Mapping[str, Any]) -> dict[str, str | None]:
        """{name: hash} of `inputs` as `objects` (a project) holds them now;
        None for one that is gone."""
        out: dict[str, str | None] = {}
        for name in self.inputs():
            obj = objects.get(self.aliases.get(name, name))
            out[name] = None if obj is None else content_hash(obj)
        return out

    def invalidated(self, hashes: Mapping[str, str | None]) -> list[int]:
        """The steps, from 0, a changed input reaches: each that read an
        object whose hash in `hashes` (by the name recorded; None for one
        that is gone) is not the one recorded, and each that read what such
        a step produced. An object `hashes` leaves out is unchanged."""
        dirty: set[str] = set()
        clean: set[str] = set()
        out = []
        for k, step in enumerate(self._steps):
            reached = any(
                entry['name'] in dirty
                or (entry['name'] not in clean and entry['name'] in hashes
                    and hashes[entry['name']] != entry['sha256'])
                for entry in step['reads'])
            made = {entry['name'] for entry in step['produced']}
            if reached:
                out.append(k)
                dirty |= made
                clean -= made
            else:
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
                    presets: Iterable[Any] = ()) -> int:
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
            that names it, `label`, its measured-or-simulated label, and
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
            `bands_not_valid` ({channel: [[low, high], ...]} in Hz) and
            `notes`. Anything else in one is kept and not printed.
        presets : iterable of mapping, optional
            The named presets it used, a mapping each: `name`, `reference`
            (what it was read from, or blank for one with no published
            source) and `sets`, the parameters it set.

        Returns
        -------
        int
            The step's number, from 0.
        """
        self._open()
        if stage not in STAGES:
            raise ValueError(f'a stage is one of {", ".join(STAGES)}, not {stage!r}')
        if not str(operation or '').strip():
            raise ValueError('a step names its operation')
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
            if self.fingerprint(entry['name'], entry['sha256']) is not None:
                entry.pop('fingerprint', None)
        # only in a step that has them: a record without says nothing of either
        said = {'quality': _quality_entries(quality, {each['name'] for each in entries['reads']}),
                'presets': _preset_entries(presets)}
        self._steps.append({
            'stage': stage, 'operation': str(operation), 'params': held,
            'chosen': {name: _checked_choice(chosen[name]) for name in held}, **entries,
            'note': str(note or ''), 'references': [str(each) for each in references],
            **{key: value for key, value in said.items() if value},
            'at': now(), 'software': software()})
        return len(self._steps) - 1

    def accept(self, finding: str, by: str, text: str = '') -> None:
        """Record that the person `by` accepts the finding named, in their
        own words when `text` gives them."""
        self._open()
        if not str(finding or '').strip() or not str(by or '').strip():
            raise ValueError('an acceptance names the finding and the person who accepts it')
        self._acceptances.append({'finding': str(finding).strip(), 'by': str(by).strip(),
                                  'text': str(text or ''), 'at': now()})

    def approve(self, by: str) -> int:
        """Record that the person `by` approves every value an agent chose
        that nobody has approved yet; how many there were."""
        self._open()
        if not str(by or '').strip():
            raise ValueError('an approval names the person who gives it')
        waiting = self.unapproved()
        for k, name in waiting:
            self._steps[k]['chosen'][name]['approved_by'] = str(by).strip()
        return len(waiting)

    def issue(self, by: str, specification: str, sha256: str,
              revision: str | None = None,
              event_held: Mapping[str, Any] | None = None) -> str:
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

        Returns
        -------
        str
            The revision issued.
        """
        self._open()
        if not str(by or '').strip():
            raise ValueError('an issue names the person who makes it')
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
        self.specification = {'name': str(specification), 'sha256': str(sha256)}
        self.issued = {'by': str(by).strip(), 'at': now()}
        self._seal = self.sha256
        return revision

    def revise(self, keep: int = 0) -> DerivationRecord:
        """An open record for the revision after this issued one.

        Parameters
        ----------
        keep : int, default 0
            How many of its steps, from the first, the new record starts
            with; the rest are done again. What was accepted is not carried:
            an acceptance is of the revision it was given for.

        Returns
        -------
        DerivationRecord
        """
        if not self.frozen:
            raise ValueError('only an issued derivation is revised; an open one is still '
                             'being made')
        if not 0 <= keep <= len(self._steps):
            raise ValueError(f'the record has {len(self._steps)} steps, so it cannot keep {keep}')
        out = DerivationRecord(self.aliases.get(self.environment, self.environment), self.event)
        out._steps = copy.deepcopy(self._steps[:keep])
        for old, new in self.aliases.items():
            out.rename_source(old, new)
        assert self.specification is not None
        out.supersedes = {'specification': self.specification['name'],
                          'revision': self.revision, 'sha256': self._seal}
        return out

    # ---- the project's part ------------------------------------------------

    def rename_source(self, old: str, new: str) -> None:
        """Follow an object renamed in the project (`project.retarget`): an
        open record takes the new name, an issued one keeps the name it
        recorded and remembers what it is called now (`aliases`)."""
        if old == new:
            return
        if self.frozen:
            followed = [name for name, now_called in self.aliases.items() if now_called == old]
            known = {*self.names(), self.environment}
            if old in known and old not in self.aliases:
                followed.append(old)
            for name in followed:
                self.aliases[name] = new
            return
        if self.environment == old:
            self.environment = new
        for step in self._steps:
            for entry in (*step['reads'], *step['produced']):
                if entry['name'] == old:
                    entry['name'] = new
                    held = entry.get('param')
                    if held in step['params']:
                        step['params'][held] = _renamed_param(step['params'][held], old, new)
            for entry in step.get('quality', ()):
                if entry['record'] == old:
                    entry['record'] = new

    def describe(self) -> str:
        """A few words on it: its revision or that it is open, and its steps."""
        count = len(self._steps)
        state = (f'revision {self.revision}' if self.frozen else 'open')
        if not self.intact:
            state += ', changed since it was issued'
        return f'{state}, {count} step{"s" * (count != 1)}'

    def __repr__(self) -> str:
        return f'DerivationRecord({self.describe()})'

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, DerivationRecord):
            return NotImplemented
        return (self.as_dict(), self._seal) == (other.as_dict(), other._seal)

    __hash__ = None                                      # type: ignore[assignment]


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
    parameters, the content of what it read and the software version. A step
    asked for again with all four the same is not run again.

    Parameters
    ----------
    most : int, default 64
        How many steps' results are held; the one used longest ago goes
        first. The number is this project's own.
    """

    def __init__(self, most: int = 64) -> None:
        self.most: int = int(most)
        self.hits: int = 0
        self._held: OrderedDict[str, list[tuple[str, Any]]] = OrderedDict()

    @staticmethod
    def key(step: Mapping[str, Any], hashes: Mapping[str, str]) -> str:
        """The key of a step run on objects with these hashes, by name."""
        return digest({'operation': step['operation'], 'params': step['params'],
                       'reads': [[e['name'], hashes[e['name']]] for e in step['reads']],
                       'software': software()})

    def get(self, key: str) -> list[tuple[str, Any]] | None:
        """Copies of what the step made, as (name, object), or None."""
        if key not in self._held:
            return None
        self._held.move_to_end(key)
        self.hits += 1
        return copy.deepcopy(self._held[key])

    def put(self, key: str, made: Sequence[tuple[str, Any]]) -> None:
        """Keep copies of what a step made."""
        self._held[key] = copy.deepcopy(list(made))
        self._held.move_to_end(key)
        while len(self._held) > self.most:
            self._held.popitem(last=False)


def _scratch(project: Any, record: DerivationRecord) -> tuple[Any, dict[str, str]]:
    """A project of copies of what the record starts from, under the names it
    recorded, and {name: hash} of them. Each goes in with copies of the
    geometry and the channel table linked to it, which an operation may look
    for."""
    from ..project import Project
    from .channel_table import ChannelTable
    from .geometry import Geometry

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
    for held, name in list(beside.items()):
        for other in project.object_group_of(held) or ():
            if other != held and isinstance(project.get(other), (Geometry, ChannelTable)):
                if other not in beside:
                    beside[other] = scratch.add(other, copy.deepcopy(project[other]))
                scratch.link(beside[other], name)
    return scratch, hashes


def replay(project: Any, record: DerivationRecord,
           run: Callable[[Any, str, dict[str, Any]], Any] | None = None,
           cache: StageCache | None = None, tolerance: float = TOLERANCE) -> dict[str, Any]:
    """Run a record's operations again and compare what each gives with what
    was recorded.

    The operations run on copies, so nothing in the project changes. An
    object with the hash recorded is the one recorded. One without is
    compared by its numbers (`core.fingerprint.compare`): with the object
    itself when the project still holds what was recorded, and otherwise
    with the fingerprint in the record.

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
        the bit or within the tolerance, and every input is so as recorded;
        false also when no step was compared, and when one could not be
        confirmed (`UNCONFIRMED`: a record that holds only a sample of the
        values, and the sample agrees). `identical`: true when all
        that was to the bit. `tolerance`, as given. `inputs`: per input,
        `name`, `recorded` and `found` hashes (None when it is gone),
        `matches`, and what `core.fingerprint.compare` says (`verdict`,
        `difference`, `tolerance`, `where`, `added`, `by`), its `by` 'hash'
        where the hash settled it. `steps`: per step, `step` (from 0),
        `stage`, `operation`, `status` (`IDENTICAL`, `WITHIN`,
        `UNCONFIRMED`, `DIFFERS`, `NOT_COMPARED`, `FAILED`, `NOT_RUN`), `why`, `cached` and
        `produced`, each with `name`, `recorded`, `found` and the same
        comparison. `objects`: what the steps made, by the name recorded.
        `software` and `recorded_software`, the versions now and then.
    """
    tolerance = check_tolerance(tolerance)
    if run is None:
        from ..service.ops_environment import run_operation as run

    scratch, hashes = _scratch(project, record)

    def against(name: str, recorded: str) -> dict[str, Any]:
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
        return {**said, **compare(record.fingerprint(name, recorded), scratch[name], tolerance,
                                  held)}

    inputs = [against(name, recorded) for name, recorded in record.inputs().items()]
    for each in inputs:
        each['matches'] = each['verdict'] in (IDENTICAL, WITHIN)
    objects: dict[str, Any] = {}
    steps: list[dict[str, Any]] = []
    for k, step in enumerate(record.steps):
        said: dict[str, Any] = {'step': k, 'stage': step['stage'],
                                'operation': step['operation'], 'status': NOT_RUN, 'why': '',
                                'cached': False, 'produced': []}
        steps.append(said)
        gone = [entry['name'] for entry in step['reads'] if entry['name'] not in hashes]
        # what a step was to make is not there until it has made it: a step
        # that fails leaves nothing for a later one to read
        for entry in step['produced']:
            if entry['name'] not in {read['name'] for read in step['reads']}:
                hashes.pop(entry['name'], None)
        if gone:
            said['why'] = f'{", ".join(map(repr, gone))} is not there to read'
            continue
        key = StageCache.key(step, hashes)
        made = cache.get(key) if cache is not None else None
        if made is not None:
            said['cached'] = True
            for name, obj in made:
                scratch[name] = obj
        else:
            before = set(scratch)
            try:
                run(scratch, step['operation'], copy.deepcopy(step['params']))
            except KeyError as error:
                if error.args[:1] != (step['operation'],):
                    said.update(status=FAILED, why=f'{error}')
                else:
                    said['why'] = f'no operation is called {step["operation"]!r} here'
                _forget(hashes, step)
                continue
            except Exception as error:                      # noqa: BLE001 (said, per step)
                said.update(status=FAILED, why=str(error) or type(error).__name__)
                _forget(hashes, step)
                continue
            _name_as_recorded(scratch, step, before)
        for entry in step['produced']:
            name = entry['name']
            found = content_hash(scratch[name]) if name in scratch else None
            if found is None:
                hashes.pop(name, None)
            else:
                hashes[name] = found
                objects[name] = scratch[name]
            said['produced'].append(against(name, entry['sha256']))
        if not step['produced']:
            said['status'] = NOT_COMPARED
        else:
            verdicts = {each['verdict'] for each in said['produced']}
            said['status'] = next(verdict for verdict in (DIFFERS, UNCONFIRMED, WITHIN, IDENTICAL)
                                  if verdict in verdicts)
            if said['status'] != IDENTICAL:
                said['why'] = '; '.join(_why(each) for each in said['produced']
                                        if each['verdict'] == said['status'])
            if cache is not None and made is None and all(
                    each['found'] is not None for each in said['produced']):
                cache.put(key, [(e['name'], scratch[e['name']]) for e in step['produced']])
    compared = [each for each in steps if each['status'] != NOT_COMPARED]
    return {'matches': (bool(compared) and all(each['status'] in (IDENTICAL, WITHIN)
                                               for each in compared)
                        and all(each['matches'] for each in inputs)),
            'identical': (bool(compared) and all(each['status'] == IDENTICAL for each in compared)
                          and all(each['verdict'] == IDENTICAL for each in inputs)),
            'tolerance': tolerance, 'inputs': inputs, 'steps': steps, 'objects': objects,
            'software': software(), 'recorded_software': record.software}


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


def _forget(hashes: dict[str, str], step: Mapping[str, Any]) -> None:
    """After a step that did not give its outputs, none of them is there to
    read, one it changes in place included."""
    for entry in step['produced']:
        hashes.pop(entry['name'], None)


def _name_as_recorded(scratch: Any, step: Mapping[str, Any], before: set[str]) -> None:
    """Give what an operation just added the names the record has for it, in
    order: in the project it ran in, a name may have been taken."""
    wanted = [e['name'] for e in step['produced'] if e['name'] not in before]
    added = [name for name in scratch if name not in before]
    # through names nothing has, so two that swap do not meet
    held = [scratch.rename(name, f'\0{k}') for k, name in enumerate(added[:len(wanted)])]
    for name, recorded in zip(held, wanted, strict=False):
        if recorded in scratch:
            scratch.remove(recorded)
        scratch.rename(name, recorded)
