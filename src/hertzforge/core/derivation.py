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

import copy
import difflib
import json
from collections import OrderedDict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextvars import ContextVar
from typing import Any, NamedTuple

from .canonical import canonical, checked_choice, digest, now, plain
from .canonical import text as _text
from .environment import CHANGED, MISSING, content_hash, event_hash, source_hash
from .fingerprint import (
    DIFFERS,
    IDENTICAL,
    TOLERANCE,
    UNCONFIRMED,
    WITHIN,
    check_tolerance,
    compare,
)
from .specify_findings import ACTIONS, SEVERITIES, SpecifyFinding

#: the record's schema
SCHEMA = 'hertzforge-derivation/1'

#: the stages of a derivation, in the order they are usually worked
STAGES = ('sources', 'screen', 'reduce', 'combine', 'shape', 'margin_duration', 'check_issue')

#: what a replay says of a step beside the four verdicts of a comparison
#: (`IDENTICAL`, `WITHIN`, `UNCONFIRMED` and `DIFFERS`, the worst of its
#: outputs'): it ran and there was nothing recorded to compare; it raised; or it
#: was not run (no such operation, or an input it needs is missing or was not
#: made)
NOT_COMPARED, FAILED, NOT_RUN = 'not_compared', 'failed', 'not_run'
#: and that it was not run because what it read is as the derivation itself
#: later left it: a step changed the object in place, and what it was before
#: is not in the project
IN_PLACE = 'changed_in_place'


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
                                      'predicted', 'fingerprint'}:
            raise ValueError(f'what a step {what} is given by its name and its sha256')
        out.append({key: plain(value) if key == 'fingerprint'
                    else bool(value) if key in ('inherited', 'predicted') else _text(value)
                    for key, value in entry.items() if value is not None})
    return out


def _names_object(value: Any, name: str) -> bool:
    """Whether a parameter names an object: its name, on a line of its own
    or in a list (what `_renamed_param` follows)."""
    if isinstance(value, str):
        return name in value.split('\n')
    return isinstance(value, list) and any(_names_object(each, name) for each in value)


def _quality_entries(entries: Iterable[Any], read: Collection[str]) -> list[dict[str, Any]]:
    out = []
    for entry in entries:
        held = plain(entry)
        if isinstance(held, dict) and held.get('findings'):
            # read back as it will be listed, so one that cannot be is refused here
            held['findings'] = [SpecifyFinding.from_dict(each).as_dict()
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
        and `sha256` of the record it was started from, and, where that
        record was not as issued, `intact`, `found` and `revised_by`
        (`revise`).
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
        self._steps: list[dict[str, Any]] = []
        self._acceptances: list[dict[str, Any]] = []
        self._seal: str | None = None

    # ---- reading -----------------------------------------------------------

    @property
    def steps(self) -> list[dict[str, Any]]:
        """The steps, in order, as copies: each with `stage`, `operation`,
        `params`, `chosen` (param to who chose it), `reads`, `produced`,
        `note`, `references`, `at` and `software`, and, where it was given
        them, `quality`, `presets` and `environment` (`append_step`)."""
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
        the one taken then. True for an open one. It shows a change, and
        does not prove who issued the record."""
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
        held = json.loads(written)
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

    def names_together(self) -> list[list[str]]:
        """The objects it names, as they are called now, which have to stay
        as many as they are."""
        return [[self.aliases.get(name, name) for name in
                 dict.fromkeys([*self.names(), *self._linked()])]]

    def _linked(self) -> list[str]:
        """The objects its steps could look up, by the name recorded."""
        return [entry['name'] for step in self._steps for entry in step.get('linked', ())]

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

    def changed_in_place(self, hashes: Mapping[str, str | None]) -> dict[str, int]:
        """{name: step} of the inputs that are now, by `hashes`
        (`current_inputs`), as the derivation's own last step to make each
        left it, and not as they were first read: the project is as the
        derivation left it, and what it started from is not there."""
        made = {entry['name']: (k, entry['sha256']) for k, step in enumerate(self._steps)
                for entry in step['produced']}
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
                    presets: Iterable[Any] = (),
                    environment: Mapping[str, Any] | None = None,
                    linked: Iterable[Any] | None = None) -> int:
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
            of it as a source, each left out where that is not known, and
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
        for entry in entries['reads']:
            named = [param for param, value in held.items()
                     if _names_object(value, entry['name'])]
            if named:
                entry.setdefault('param', '\n'.join(named))
        used = None if environment is None else {
            'event': _text(environment['event']),
            'sources': {_text(name): _text(sha256)
                        for name, sha256 in environment.get('sources', {}).items()}}
        # only in a step that has them: a record without says nothing of either
        said = {'quality': _quality_entries(quality, {each['name'] for each in entries['reads']}),
                'presets': _preset_entries(presets)}
        self._steps.append({
            'stage': stage, 'operation': _text(operation), 'params': held,
            'chosen': {name: checked_choice(chosen[name]) for name in held}, **entries,
            'note': _text(note or ''), 'references': [_text(each) for each in references],
            **{key: value for key, value in said.items() if value},
            **({} if environment is None else {'environment': used}),
            **({} if linked is None else {'linked': _object_entries(linked, 'looks up')}),
            'at': now(), 'software': software()})
        return len(self._steps) - 1

    def accept(self, finding: str, by: str, text: str = '') -> None:
        """Record that the person `by` accepts the finding named, in their
        own words when `text` gives them."""
        self._open()
        if not str(finding or '').strip() or not str(by or '').strip():
            raise ValueError('an acceptance names the finding and the person who accepts it')
        self._acceptances.append({'finding': _text(finding).strip(), 'by': _text(by).strip(),
                                  'text': _text(text or ''), 'at': now()})

    def approve(self, by: str) -> int:
        """Record that the person `by` approves every value an agent chose
        that nobody has approved yet; how many there were."""
        self._open()
        if not str(by or '').strip():
            raise ValueError('an approval names the person who gives it')
        by = _text(by).strip()
        waiting = self.unapproved()
        for k, name in waiting:
            self._steps[k]['chosen'][name]['approved_by'] = by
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
        by = _text(by).strip()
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
        self.issued = {'by': by, 'at': now()}
        self._seal = self.sha256
        return revision

    def revise(self, keep: int = 0, by: Any = None,
               listed: str | None = None) -> DerivationRecord:
        """An open record for the revision after this issued one.

        A record that is not the one issued is revised only by someone who
        is named, and the new record says so: its `supersedes` then has
        `intact`, false, `found`, the hash the record has now, and
        `revised_by`.

        Parameters
        ----------
        keep : int, default 0
            How many of its steps, from the first, the new record starts
            with; the rest are done again. What was accepted is not carried:
            an acceptance is of the revision it was given for.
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
        if not 0 <= keep <= len(self._steps):
            raise ValueError(f'the record has {len(self._steps)} steps, so it cannot keep {keep}')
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
        out._steps = copy.deepcopy(self._steps[:keep])
        for old, new in self.aliases.items():
            out.rename_source(old, new)
        assert self.specification is not None
        out.supersedes = {'specification': self.specification['name'],
                          'revision': self.revision, 'sha256': listed, **said}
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
            known = {*self.names(), *self._linked(), self.environment}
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
                    for held in entry.get('param', '').split('\n'):
                        if held in step['params']:
                            step['params'][held] = _renamed_param(step['params'][held], old, new)
            for entry in step.get('linked', ()):
                if entry['name'] == old:
                    entry['name'] = new
            for entry in step.get('quality', ()):
                if entry['record'] == old:
                    entry['record'] = new
            used = step.get('environment', {}).get('sources', {})
            if old in used:
                used[new] = used.pop(old)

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


class OpenFinding(NamedTuple):
    """Something of a derivation that is still open.

    Attributes
    ----------
    stage : str
        The stage it is at.
    finding : str
        What was found, in words: the name it is accepted by.
    action : str
        What clears it.
    accepts : bool
        Whether a person accepting it by name settles it.
    severity : str
        One of `core.specify_findings.SEVERITIES`.
    step : int or None
        The step it was found by or is about, from 0; None for one that is
        about no one step.
    effect : str
        What it would do to the result; '' when `finding` says it.
    """

    stage: str
    finding: str
    action: str
    accepts: bool
    severity: str = 'blocks'
    step: int | None = None
    effect: str = ''


def _found_in_data(objects: Mapping[str, Any], steps: Sequence[Mapping[str, Any]]
                   ) -> list[OpenFinding]:
    """What the screened records a derivation made hold unsettled. Accepting
    one by name leaves the data as they are, and settles it also where a
    reduction of the record recorded it (`_found_by_steps`)."""
    from .screen_record import named, screen_of
    from .screen_record import waiting as unsettled

    out = []
    made = {entry['name']: k for k, step in enumerate(steps) if step['stage'] == 'screen'
            for entry in step['produced']}
    # the last screen of a record stands in for one it was not made over
    last = {tuple(entry['name'] for entry in step['reads']): step for step in steps
            if step['operation'] == 'project.screen_data'}
    old = {entry['name'] for step in steps if step['operation'] == 'project.screen_data'
           and step is not last[tuple(entry['name'] for entry in step['reads'])]
           for entry in step['produced']}
    current = {entry['name'] for step in last.values() for entry in step['produced']}
    for name, k in made.items():
        screen = screen_of(objects.get(name)) if name in objects else None
        if screen is None or name in old - current:
            continue
        out += [OpenFinding('screen', named(finding, name),
                            f'{proposed} Apply Action, finding {number} of {name}.', True, step=k)
                for number, finding, proposed in unsettled(screen)]
    return list(dict.fromkeys(out))


def _over_older_data(steps: Sequence[Mapping[str, Any]]
                     ) -> tuple[dict[int, set[str]], dict[str, str]]:
    """{step: names} of the steps past Screen that read a record a later Screen step changed,
    and {name: hash} of every record as Screen last left it."""
    now = {entry['name']: entry['sha256'] for step in steps if step['stage'] == 'screen'
           for entry in step['produced']}
    out = {k: {entry['name'] for entry in step['reads']
               if now.get(entry['name'], entry['sha256']) != entry['sha256']}
           for k, step in enumerate(steps) if step['stage'] != 'screen'}
    return {k: names for k, names in out.items() if names}, now


def _life_changed(steps: Sequence[Mapping[str, Any]], environment: Any, own: str
                  ) -> list[tuple[int, str]]:
    """(step, what is said) for each event of a life, other than the
    derivation's `own`, whose duration or count is not what a step used: an
    `event` in the step's quality."""
    now_held = {event['name']: event for event in environment.events}
    out = []
    for k, step in enumerate(steps):
        for entry in step.get('quality', ()):
            used = entry.get('event')
            if not isinstance(used, Mapping) or used.get('name') == own:
                continue
            event = now_held.get(used.get('name'))
            now_is = (None if event is None else
                      (float(event['duration_s']), float(event['occurrences'])))
            if now_is != (float(used['duration_s']), float(used['occurrences'])):
                out.append((k, f'The event {used["name"]} was changed after step {k + 1} used it ('
                            + ('not listed now' if now_is is None else
                               f'{now_is[0]:g} s, {now_is[1]:g} times now') + ')'))
    return out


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
    stands in for nothing."""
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
                    for later in steps[k + 1:] for made in later['produced']):
                continue
            out.setdefault((name, found), []).append(k)
    return out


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
        of = f'{found.record_name}, {found.channel_name}'
        if of in out and of not in used:
            return out[of]
        return covers.get((read(step, entry['record']), of, found.title))

    return settled


def _found_by_steps(record: DerivationRecord, stale: Collection[int],
                    specification: str | None) -> list[OpenFinding]:
    """The findings the steps recorded of the records they read; not those of
    a step run again since on the same records, whose own findings stand, nor
    a blocking one that leaving its record out, or accepting its use, settled
    (`settled_in_use`). One a reduction repeats from a screened record has the
    name it has there, so accepting it once settles both."""
    from .screen_record import named

    out = []
    steps, settled = record.steps, settled_in_use(record, specification)
    for k, step in enumerate(steps):
        if k in stale:
            continue
        for entry in step.get('quality', ()):
            for held in entry.get('findings') or ():
                found = SpecifyFinding.from_dict(
                    {**held, 'record_name': held.get('record_name') or entry['record']})
                if found.severity == 'blocks' and settled(step, entry, found):
                    continue
                ways = [ACTIONS[each].rstrip('.') for each in
                        (found.default_action, *found.actions) if each != 'review']
                name = (named(found, found.record_name)
                        if step['operation'] == 'project.reduce_data' else found.name)
                out.append(OpenFinding(
                    step['stage'], name,
                    f'Do step {k + 1} again' + (f' ({"; or ".join(ways)})' if ways else ''),
                    True, found.severity, k, '' if found.measured is None else found.effect))
    return out


def _made_by(steps: Sequence[Mapping[str, Any]], before: int, name: str) -> int | None:
    """The last step before `before` that produced `name`."""
    return next((k for k in range(before - 1, -1, -1)
                 if any(entry['name'] == name for entry in steps[k]['produced'])), None)


def _rests_on(steps: Sequence[Mapping[str, Any]], specification: str | None) -> set[int]:
    """The steps an object rests on: the last to make it, and every one that
    made what those read. Empty for one no step made."""
    out: set[int] = set()
    waiting = [] if specification is None else [_made_by(steps, len(steps), specification)]
    while waiting:
        k = waiting.pop()
        if k is not None and k not in out:
            out.add(k)
            waiting += [_made_by(steps, k, entry['name']) for entry in steps[k]['reads']]
    return out


def _done_again(steps: Sequence[Mapping[str, Any]], rests: Collection[int]) -> set[int]:
    """The steps whose findings no longer stand: the same operation was run
    again at the same stage on the same records, or on the screened copies
    of them, and nothing that stands was made from what they gave."""
    came = {there['name']: here['name'] for step in steps
            if step['operation'] == 'project.screen_data'
            for here, there in zip(step['reads'], step['produced'], strict=False)}

    def key(step: Mapping[str, Any]) -> tuple:
        return (step['stage'], step['operation'],
                tuple(sorted(came.get(entry['name'], entry['name']) for entry in step['reads'])))

    last = {key(step): k for k, step in enumerate(steps)}
    stands: set[int] = set(rests)
    for k in range(len(steps) - 1, -1, -1):
        if last[key(steps[k])] == k or k in stands:
            stands.add(k)
            stands |= {made for entry in steps[k]['reads']
                       if (made := _made_by(steps, k, entry['name'])) is not None}
    return set(range(len(steps))) - stands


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
    since a step ran is not a change to what it used.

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
        What is to be issued; what the last step made when omitted, as an
        issue takes it. A step it rests on is not stood in for by a
        later run of the same operation, which made something else.

    Returns
    -------
    list of OpenFinding
        One accepted in the record is not among them. An issued record has
        none, unless it was changed after it was issued.
    """
    if record is not None and record.frozen:
        return [] if record.intact else [OpenFinding(
            'check_issue', 'The record was changed after it was issued',
            'Start the next revision from it, by name', False)]
    out: list[OpenFinding] = []

    def say(stage: str, finding: str, action: str, accepts: bool,
            step: int | None = None) -> None:
        out.append(OpenFinding(stage, finding, action, accepts, step=step))

    def current(name: str) -> str:
        return content_hash(objects[name])[:8]

    if record is not None and environment is None:
        say('sources', f'The environment {record.environment} is not in the project',
            'Put it back, or start the derivation again', True)
    elif record is not None and event is None:
        say('sources', f'{record.environment} has no event {record.event} now',
            'Add the event again, or start the derivation again', True)
    if environment is not None and event is not None:
        for (_event, name), state in environment.source_states(objects, event['name']).items():
            if state == MISSING:
                say('sources', f'{name} is not in the project', 'Remove the source', True)
            elif state == CHANGED:
                say('sources', f'{name} changed since it was added ({current(name)})',
                    'Remove the source and add it as it is now', True)
    waiting = ([] if environment is None or event is None
               else environment.unapproved(event['name']))
    if waiting:
        say('sources', 'An agent chose ' + ', '.join(
            f'{value} of {of}' for of, value in waiting),
            'Look at each, and approve them to issue', False)
    if record is None:
        return out
    steps = record.steps
    if specification is None and steps and len(steps[-1]['produced']) == 1:
        specification = steps[-1]['produced'][0]['name']
    rests = _rests_on(steps, specification)

    def left(stale: Collection[int]) -> list[int]:
        """Those of these steps that no later run stands in for."""
        return sorted(set(stale) - (_stand_ins(steps, stale, objects) - rests))

    hashes = record.current_inputs(objects)
    for name in record.changed_in_place(hashes):
        del hashes[name]
    for k in left(record.invalidated(hashes)):
        say(steps[k]['stage'], (f'Step {k + 1} rests on what has changed since ('
                                f'{digest(hashes)[:8]})'), 'Do the step again', True, k)

    def used_by(waits: list[int]) -> str:
        return f'step{"s" * (len(waits) != 1)} {", ".join(str(k + 1) for k in waits)}'

    for (name, sha256), touched in _links_changed(objects, steps).items():
        waits = left(record.invalidated({}, touched))
        if waits:
            say(steps[waits[0]]['stage'],
                (f'{name}, linked to what was read, '
                 f'{"is gone" if sha256 is None else "changed"} since {used_by(waits)} used it '
                 f'({"not in the project" if sha256 is None else sha256[:8]})'),
                'Do the step again', True, waits[0])
    if event is not None:
        listed = {source['object']: source_hash(source) for source in event['sources']}
        now_hash = event_hash(event)
        used = {k: step['environment'] for k, step in enumerate(steps) if 'environment' in step}
        changes = [(f'The event {event["name"]}', now_hash,
                    [k for k, each in used.items() if each['event'] != now_hash])]
        changes += [(f'What the event says of {name}', listed.get(name),
                     [k for k, each in used.items()
                      if name in each['sources'] and each['sources'][name] != listed.get(name)])
                    for name in dict.fromkeys(name for each in used.values()
                                              for name in each['sources'])]
        for what, sha256, touched in changes:
            waits = left(record.invalidated({}, touched)) if touched else []
            if waits:
                say(steps[waits[0]]['stage'],
                    (f'{what} was changed after {used_by(waits)} '
                     f'used it ({"not listed now" if sha256 is None else sha256[:8]})'),
                    'Do the step again', True, waits[0])
    if environment is not None:
        # mission and damage: the other events of the life a step used
        for k, said in _life_changed(steps, environment, record.event):
            if left([k]):
                say(steps[k]['stage'], said, 'Do the step again', True, k)
    latest = {entry['name']: (k, entry['sha256']) for k, step in enumerate(steps)
              for entry in step['produced']}
    for name, (k, recorded) in latest.items():
        if name in objects and content_hash(objects[name]) != recorded:
            say(steps[k]['stage'], (f'{name} changed since step {k + 1} made it '
                                    f'({current(name)})'),
                'Record the change as a step, or do the step again', False, k)
    # what the screened records hold (`core.screen_record`), and what the steps found: a
    # reduction repeats what its record holds, which is said once, where it is settled
    in_data = _found_in_data(objects, steps)
    listed = {each.finding for each in in_data}
    out += in_data + [each for each in _found_by_steps(record, _done_again(steps, rests), specification)
                      if each.finding not in listed]
    direct, now = _over_older_data(steps)
    if direct:
        again = {k for k in direct if any(
            (later['stage'], later['operation']) == (steps[k]['stage'], steps[k]['operation'])
            and direct[k] <= {entry['name'] for entry in later['reads']}
            for at, later in enumerate(steps) if at > k and at not in direct)}
        worked = {name for each in direct.values() for name in each}
        names = ', '.join(sorted(worked))
        worked = {(name, now[name]) for name in worked}
        for k in sorted({*direct, *left(record.invalidated({}, sorted(direct)))} - again):
            say(steps[k]['stage'], (f'Step {k + 1} rests on {names} as it was before it '
                                    f'was worked on at Screen ({digest(sorted(worked))[:8]})'),
                'Do the step again', True, k)
    # end of the Screen and Reduce findings
    if record.supersedes is not None and environment is not None:
        entry = next((each for each in environment.specifications
                      if any(revision['record_sha256'] == record.supersedes['sha256']
                             for revision in each['revisions'])), None)
        last = None if entry is None else entry['revisions'][-1]
        if last is not None and last['record_sha256'] != record.supersedes['sha256']:
            say('check_issue', (f'Revision {last["revision"]} was issued after revision '
                                f'{record.supersedes["revision"]}, which this one starts from'),
                (f'Start again from revision {last["revision"]}, or see that what it '
                 'changed is here'), True)
    accepted = {each['finding'] for each in record.acceptances}
    out = [each for each in out if not (each.accepts and each.finding in accepted)]
    asked = record.unapproved()
    if asked:
        # accepting it by name would not do: issuing asks for the approval all the same
        say('check_issue', 'An agent chose ' + ', '.join(
            f'{param} in step {k + 1}' for k, param in asked),
            'Look at each, and approve them to issue', False)
    order = {stage: k for k, stage in enumerate(STAGES)}
    worst = {severity: k for k, severity in enumerate(SEVERITIES)}
    return sorted(dict.fromkeys(out), key=lambda each: (order[each.stage], worst[each.severity]))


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


def being_replayed() -> Replaying | None:
    """The record and the step being run again on a copy, None outside a
    replay. A replay runs an operation outside its derivation, so one that
    needs what its record holds (what a person accepted, what the step used
    of the environment) asks here. Only `replay` sets it."""
    return _REPLAYED.get()


def acceptance_of(record: DerivationRecord | None, finding: str) -> dict[str, Any] | None:
    """The first acceptance of `finding`, by its name, in a record; None when
    nobody accepted it. Without a record, that of the one being replayed: an
    operation that goes past a rule only on a recorded acceptance asks here,
    so it does the same when it is run again. The first stands, so a later
    one does not change what a step gave."""
    if record is None:
        replayed = being_replayed()
        if replayed is None:
            return None
        record = replayed.record
    return next((each for each in record.acceptances if each['finding'] == finding), None)


def _run_again(record: DerivationRecord, k: int, run: Callable[[Any, str, dict[str, Any]], Any],
               scratch: Any, step: Mapping[str, Any]) -> None:
    held = _REPLAYED.set(Replaying(record, k))
    try:
        run(scratch, step['operation'], copy.deepcopy(step['params']))
    finally:
        _REPLAYED.reset(held)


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
        `name`, `now_called` (its name in the project, which a rename
        since an issue changed), `recorded` and `found` hashes (None when
        it is gone),
        `matches`, and what `core.fingerprint.compare` says (`verdict`,
        `difference`, `tolerance`, `where`, `added`, `by`), its `by` 'hash'
        where the hash settled it. `steps`: per step, `step` (from 0),
        `stage`, `operation`, `status` (`IDENTICAL`, `WITHIN`,
        `UNCONFIRMED`, `DIFFERS`, `NOT_COMPARED`, `FAILED`, `NOT_RUN`,
        `IN_PLACE`), `why`, `cached` and
        `produced`, each with `name`, `recorded`, `found` and the same
        comparison, and `linked`: what it could look up from what it read
        that is not as recorded (`name`, and the hashes `recorded` and
        `found`, None where there was or is none; empty also for a record
        that does not say). A step whose input a later step changed in
        place is not run, and is `IN_PLACE`. `objects`: what the steps made, by the name recorded.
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
    for k, step in enumerate(record.steps):
        said: dict[str, Any] = {'step': k, 'stage': step['stage'],
                                'operation': step['operation'], 'status': NOT_RUN, 'why': '',
                                'cached': False, 'produced': [], 'linked': [],
                                'person_only': False}
        steps.append(said)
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
                said['why'] += ''.join(
                    f'; {each["name"]}, linked to what it read, '
                    + ('was not there then' if each['recorded'] is None else
                       'is not there now' if each['found'] is None else 'changed since')
                    for each in said['linked'])
            if cache is not None and made is None and alone and all(                    each['found'] is not None for each in said['produced']):
                names = [e['name'] for e in step['produced']]
                cache.put(key, [(name, scratch[name]) for name in names],
                          ({name: scratch.object_group_of(name) or [] for name in names},
                           {name: scratch.provenance[name] for name in names
                            if name in scratch.provenance}))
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
