"""A service life, held in a project: the events an article sees, the data
that describes each one, and the specifications issued from them.

An `Environment` is a list of events. Each has a name, a kind (`KINDS`),
how long it lasts each time, how many times it happens in the life, where
on the article it applies, and its sources: the project's own objects,
referred to by name. A source keeps what a specification's reader has to
know of it: its class (`CLASSES`), whether its values are simulated or
measured, whether they are inherited or predicted, the SHA-256 of its
content when it was added, and the weight and uncertainty adder a
combination gives it. They are read from the object once, when it is added,
and every step that reads it takes them from here, so a comment edited later
or an object removed changes nothing already recorded.

The specifications issued from the environment are listed with it, each
with its revisions; `core.derivation` records how each was derived.
Nothing here computes: the environment is saved in the project file as
the `environment` kind (`docs/hforge-format.md`).
"""

from __future__ import annotations

import copy
import math
from collections.abc import Iterable, Mapping
from typing import Any

from .canonical import checked_choice, digest, now, text

#: the kinds of event, and what each is specified as
KINDS = {'random': 'an autospectral density',
         'random_and_tones': 'tones beside an autospectral density floor',
         'shock': 'a shock response spectrum',
         'replication': 'a time history to replicate'}

#: the types of object each kind of event is specified by
_MADE_OF = {
    'random': ('Specification',),
    'random_and_tones': ('Specification', 'SineSweepSpecification'),
    'shock': ('ShockSpecification', 'TransientSpecification'),
    'replication': ('TransientSpecification',),
}

#: the classes of source: measured in service, measured on a test article in
#: a laboratory, computed by a model, or taken from a table or an earlier
#: profile
CLASSES = ('field', 'lab', 'model', 'table')

#: how the comment of a table nobody here measured begins, and that of a
#: result a model gave
INHERITED, PREDICTED = 'inherited table', 'model prediction'

#: what `Environment.source_states` says of a source
UNCHANGED, CHANGED, MISSING = 'unchanged', 'changed', 'missing'


def _text(value: Any, what: str) -> str:
    said = text(value or '').strip()
    if not said:
        raise ValueError(f'{what} needs a name')
    return said


def _number(value: Any, what: str, *, zero: bool = True) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f'{what} is a number, not {value!r}') from None
    if not math.isfinite(number) or number < 0 or (number == 0 and not zero):
        raise ValueError(f'{what} is a finite number '
                         f'{"of at least" if zero else "above"} 0, not {value!r}')
    return number


def _count(value: Any) -> int:
    number = _number(value, 'the number of occurrences', zero=False)
    if number != int(number):
        raise ValueError(f'an event happens a whole number of times, not {value!r}')
    return int(number)


def _event_kind(kind: Any) -> str:
    if kind not in KINDS:
        raise ValueError(f'an event is one of {", ".join(KINDS)}, not {kind!r}')
    return str(kind)


def content_hash(obj: Any) -> str:
    """The SHA-256 of an object's content: of everything saving it would
    write, its name in the project left out (`io.seeds.checksum`, the
    digest a test seeded from the object records).

    Parameters
    ----------
    obj : object
        Any object a project holds.

    Returns
    -------
    str
        The digest, as hex, the same before and after a save.
    """
    from ..io.seeds import checksum

    return checksum(obj)


def marks_of(*objects: Any) -> dict[str, bool]:
    """Whether the comment of any of `objects` says its values are an
    `inherited` table's or `predicted` by a model."""
    said = []
    for obj in objects:
        comment = getattr(obj, 'comment', None) or ()
        said += [comment] if isinstance(comment, str) else [str(each) for each in comment]
    return {'inherited': any(each.startswith(INHERITED) for each in said),
            'predicted': any(each.startswith(PREDICTED) for each in said)}


def _chosen(by: Any, values: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Who chose each of these values, and when: `by` is one choice for all
    of them (`core.canonical.checked_choice`), or a mapping of a choice to
    each, a person's where it has none."""
    each = by if isinstance(by, Mapping) and 'by' not in by else None
    at = now()
    return {value: {**checked_choice(by if each is None else each.get(value, 'person')),
                    'at': at} for value in values}


def event_hash(event: Mapping[str, Any]) -> str:
    """The SHA-256 of what an event says to a step: its kind, duration,
    occurrences and location. Its name, its sources and who chose what are
    left out."""
    return digest({key: event.get(key)
                   for key in ('kind', 'duration_s', 'occurrences', 'location')})


def source_hash(source: Mapping[str, Any]) -> str:
    """The SHA-256 of what an event says of a source: everything but its
    name in the project and who chose what."""
    return digest({key: source.get(key) for key in (
        'class', 'label', 'inherited', 'predicted', 'sha256', 'weight', 'uncertainty_db')})


class Environment:
    """A service life: its events, their sources, and what was issued.

    Parameters
    ----------
    title : str, optional
        What the environment is called in words, for a report.
    notes : str, optional
        Free text.

    Attributes
    ----------
    events : list of dict
        In the order added, each with `name`, `kind`, `duration_s` (one
        occurrence, in seconds), `occurrences`, `location` ('' for none),
        `sources` and `chosen`, who gave each of those values and when
        ({value: `by`, `name`, `approved_by`, `at`}; absent in one added
        before it was kept). Each source has `object` (its name in the
        project), `class`, `label` ('SIM', 'HARDWARE' or None when not
        known), `inherited` and `predicted` (absent in one added before
        they were kept), `sha256`, `weight`, `uncertainty_db` and
        `chosen`, of its class, weight and adder.
    specifications : list of dict
        What was issued, each with `name`, `event` and `revisions`; each
        revision with `revision` (A, B, ...), the names of the
        `specification` and its `record`, the SHA-256 of both, `by` and
        `at`.
    """

    def __init__(self, title: str = '', notes: str = '') -> None:
        self.title: str = text(title or '')
        self.notes: str = text(notes or '')
        self.events: list[dict[str, Any]] = []
        self.specifications: list[dict[str, Any]] = []

    # ---- events ------------------------------------------------------------

    def event(self, name: str) -> dict[str, Any]:
        """The event called `name`; ValueError naming the events there are
        when none is."""
        for event in self.events:
            if event['name'] == name:
                return event
        held = ', '.join(repr(event['name']) for event in self.events) or 'none'
        raise ValueError(f'the environment has no event {name!r}; its events: {held}')

    def add_event(self, name: str, kind: str, duration_s: float, occurrences: int = 1,
                  location: str = '', by: Any = 'person') -> str:
        """Add an event to the life.

        Parameters
        ----------
        name : str
            What it is called, unique in the environment.
        kind : str
            One of `KINDS`.
        duration_s : float
            How long it lasts each time, in seconds.
        occurrences : int, default 1
            How many times it happens in the life.
        location : str, optional
            Where on the article it applies: a location or a zone.
        by : str or mapping, default 'person'
            Who chose the values: 'person', 'agent' or 'default', a mapping
            of `by`, `name` and `approved_by`, or one of those for each
            value by its name.

        Returns
        -------
        str
            The event's name.
        """
        name = _text(name, 'an event')
        if any(event['name'] == name for event in self.events):
            raise ValueError(f'the environment already has an event {name!r}')
        chosen = _chosen(by, ('kind', 'duration_s', 'occurrences', 'location'))
        self.events.append({
            'name': name, 'kind': _event_kind(kind),
            'duration_s': _number(duration_s, "an event's duration in seconds", zero=False),
            'occurrences': _count(occurrences), 'location': text(location or '').strip(),
            'sources': [], 'chosen': chosen})
        return name

    def edit_event(self, name: str, *, new_name: str | None = None, kind: str | None = None,
                   duration_s: float | None = None, occurrences: int | None = None,
                   location: str | None = None, by: Any = 'person') -> str:
        """Change an event; what is not given stays as it is, and who chose
        it too: `by` is who changes the rest, as `add_event` takes it.
        Returns its name. A specification issued from the event follows a
        new name."""
        event = self.event(name)
        # everything is checked before anything is changed
        change: dict[str, Any] = {}
        if new_name is not None:
            change['name'] = _text(new_name, 'an event')
            if any(other['name'] == change['name'] for other in self.events
                   if other is not event):
                raise ValueError(f'the environment already has an event {change["name"]!r}')
        if kind is not None:
            change['kind'] = _event_kind(kind)
        if duration_s is not None:
            change['duration_s'] = _number(duration_s, "an event's duration in seconds",
                                           zero=False)
        if occurrences is not None:
            change['occurrences'] = _count(occurrences)
        if location is not None:
            change['location'] = text(location).strip()
        chosen = _chosen(by, (key for key in change if key != 'name'))
        event.update(change)
        if chosen:
            event['chosen'] = {**event.get('chosen', {}), **chosen}
        for issued in self.specifications:
            if issued['event'] == name:
                issued['event'] = event['name']
        return event['name']

    def remove_event(self, name: str) -> None:
        """Take an event out. An event a specification was issued from stays:
        the issued revision says it was derived from it."""
        event = self.event(name)
        issued = [each['name'] for each in self.specifications if each['event'] == name]
        if issued:
            raise ValueError(f'{issued[0]!r} was issued from the event {name!r}, so it stays')
        self.events.remove(event)

    # ---- sources -----------------------------------------------------------

    def add_source(self, event: str, name: str, obj: Any, source_class: str,
                   weight: float = 1.0, uncertainty_db: float = 0.0,
                   made_from: Iterable[Any] = (), by: Any = 'person') -> dict[str, Any]:
        """Name an object of the project as a source of an event.

        Its measured-or-simulated label, its content hash and whether it is
        inherited or predicted are read from the object, never typed. A
        source of the class 'table' is inherited and one of the class
        'model' predicted, whatever its comment says.

        Parameters
        ----------
        event : str
            The event it describes.
        name : str
            The object's name in the project.
        obj : object
            The object itself.
        source_class : str
            One of `CLASSES`.
        weight : float, default 1
            Its weight in a combination that weighs its sources. The
            default, every source alike, is this project's own.
        uncertainty_db : float, default 0
            Decibels a combination adds to it for what is not known of it.
            The default, none, is this project's own.
        made_from : iterable, optional
            The objects it was computed from, whose comments count as its
            own does.
        by : str or mapping, default 'person'
            Who chose its class, weight and adder, as `add_event` takes it.

        Returns
        -------
        dict
            The source as the environment holds it.
        """
        held = self.event(event)
        if source_class not in CLASSES:
            raise ValueError(f'a source is one of {", ".join(CLASSES)}, not {source_class!r}')
        if any(source['object'] == name for source in held['sources']):
            raise ValueError(f'{name!r} is already a source of {event!r}')
        marks = marks_of(obj, *made_from)
        source = {'object': _text(name, 'a source'), 'class': source_class,
                  'label': getattr(obj, 'source', None),
                  'inherited': source_class == 'table' or marks['inherited'],
                  'predicted': source_class == 'model' or marks['predicted'],
                  'sha256': content_hash(obj),
                  'weight': _number(weight, "a source's weight"),
                  'uncertainty_db': _number(uncertainty_db,
                                            "a source's uncertainty adder in dB"),
                  'chosen': _chosen(by, ('class', 'weight', 'uncertainty_db'))}
        held['sources'].append(source)
        return source

    def remove_source(self, event: str, name: str) -> None:
        """Take a source out of an event; the object stays in the project."""
        held = self.event(event)
        kept = [source for source in held['sources'] if source['object'] != name]
        if len(kept) == len(held['sources']):
            raise ValueError(f'{name!r} is not a source of {event!r}')
        held['sources'] = kept

    def source_states(self, objects: Mapping[str, Any], event: str | None = None
                      ) -> dict[tuple[str, str], str]:
        """{(event, object): `UNCHANGED`, `CHANGED` or `MISSING`} for each
        source: whether the object in `objects` (a project) still has the
        content it was added with. Of one event when `event` is given."""
        hashes: dict[str, str] = {}
        out = {}
        for each in self.events if event is None else [self.event(event)]:
            for source in each['sources']:
                name = source['object']
                if name not in objects:
                    out[each['name'], name] = MISSING
                    continue
                if name not in hashes:
                    hashes[name] = content_hash(objects[name])
                out[each['name'], name] = (UNCHANGED if hashes[name] == source['sha256']
                                           else CHANGED)
        return out

    def source_of(self, event: str, name: str, sha256: str) -> dict[str, Any] | None:
        """The source of an event that is the object of this name and this
        content; None when it lists none. One of the name whose content has
        changed since it was added is not the one it lists."""
        return next((source for each in self.events if each['name'] == event
                     for source in each['sources']
                     if source['object'] == name and source['sha256'] == sha256), None)

    def used(self, event: str, reads: Iterable[Mapping[str, Any]]) -> dict[str, Any] | None:
        """What a step that reads these objects (each a `name` and a
        `sha256`) uses of an event, by hash: `event` (`event_hash`) and
        `sources`, {name: `source_hash`} of those it lists. None when there
        is no such event."""
        held = next((each for each in self.events if each['name'] == event), None)
        if held is None:
            return None
        sources = {read['name']: self.source_of(event, read['name'], read['sha256'])
                   for read in reads}
        return {'event': event_hash(held),
                'sources': {name: source_hash(source) for name, source in sources.items()
                            if source is not None}}

    def _choices(self, event: str) -> list[tuple[str, str, dict[str, Any]]]:
        held = self.event(event)
        return [(of, value, chosen) for of, each in (
            (event, held), *((source['object'], source) for source in held['sources']))
            for value, chosen in each.get('chosen', {}).items()]

    def unapproved(self, event: str) -> list[tuple[str, str]]:
        """(the event's or the source's name, value) of every value of an
        event and its sources that an agent chose and no person has
        approved."""
        return [(of, value) for of, value, chosen in self._choices(event)
                if chosen['by'] == 'agent' and not chosen.get('approved_by')]

    def approve(self, event: str, by: str) -> int:
        """Record that the person `by` approves every value of an event and
        its sources that an agent chose and nobody has approved yet; how
        many there were."""
        if not str(by or '').strip():
            raise ValueError('an approval names the person who gives it')
        by, waiting = text(by).strip(), set(self.unapproved(event))
        for of, value, chosen in self._choices(event):
            if (of, value) in waiting:
                chosen['approved_by'] = by
        return len(waiting)

    # ---- what is issued ----------------------------------------------------

    def entry_of(self, supersedes: Mapping[str, Any] | None) -> dict[str, Any] | None:
        """The issued specification a record's `supersedes` is a revision of,
        found by that revision's record hash; None for a first revision."""
        if supersedes is None:
            return None
        for issued in self.specifications:
            if any(revision['record_sha256'] == supersedes['sha256']
                   for revision in issued['revisions']):
                return issued
        raise ValueError(f'revision {supersedes["revision"]} of '
                         f'{supersedes["specification"]!r} is not listed in this environment')

    def issued_state(self, revision: Mapping[str, Any], objects: Mapping[str, Any]
                     ) -> list[str]:
        """What is not as it was when a revision was issued, in words: of
        its specification, and of its derivation, whose hash is held to the
        one listed here and not only to its own. Empty when both are as
        issued."""
        out = []
        made = objects.get(revision['specification'])
        if made is None:
            out.append('Gone')
        elif content_hash(made) != revision['sha256']:
            out.append('Changed since')
        record = objects.get(revision['record'])
        if record is None:
            out.append('Its derivation is gone')
        elif getattr(record, 'seal', None) is None:
            out.append('Its derivation is not the one issued')
        elif not record.intact:
            out.append('Its derivation was changed after it was issued')
        elif record.sha256 != revision['record_sha256']:
            out.append('Its derivation is not the one issued')
        return out

    def revision_of(self, record: str) -> dict[str, Any] | None:
        """The issued revision whose derivation is called `record`; None
        when none is."""
        return next((revision for issued in self.specifications
                     for revision in issued['revisions'] if revision['record'] == record), None)

    def list_issued(self, record: Any, name: str, entry: dict[str, Any] | None = None) -> None:
        """List an issued `DerivationRecord`, called `name` in the project:
        as the next revision of `entry` (`entry_of`), or as a specification
        of its own."""
        if not record.frozen:
            raise ValueError('only an issued derivation is listed')
        if self.revision_of(name) is not None:
            raise ValueError(f'a revision already issued has a derivation called {name!r}; '
                             'rename this one')
        made = record.specification
        if entry is None:
            entry = {'name': made['name'], 'event': record.event, 'revisions': []}
            self.specifications.append(entry)
        entry['revisions'].append({
            'revision': record.revision, 'specification': made['name'],
            'sha256': made['sha256'], 'record': name, 'record_sha256': record.sha256,
            'by': record.issued['by'], 'at': record.issued['at']})

    def plan(self, objects: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        """What the environment will issue, an event at a time.

        Parameters
        ----------
        objects : mapping, optional
            The project, to read its derivations from. Without it the
            status goes by what is issued alone.

        Returns
        -------
        list of dict
            Per event: `event`, `kind`, `form` (what it is specified as),
            `total_s` (its duration times its occurrences), `sources` (how
            many), `issued` (each specification issued from it, with its
            latest revision), `open` (the derivations not issued yet, by
            name), `status` in words, and `needs`, what is missing before
            the next revision is issued ('' for nothing).
        """
        from .derivation import DerivationRecord, next_revision

        out = []
        own = next((name for name, obj in (objects or {}).items() if obj is self), None)
        for event in self.events:
            issued = [(each['name'], each['revisions'][-1]['revision'])
                      for each in self.specifications if each['event'] == event['name']]
            open_ = {name: obj for name, obj in (objects or {}).items()
                     if isinstance(obj, DerivationRecord) and not obj.frozen
                     and obj.environment == own and obj.event == event['name']}
            status = [f'{name} issued as revision {revision}' for name, revision in issued]
            status += [('Revision ' + (next_revision(record.supersedes['revision'])
                                       if record.supersedes else 'A') + f' in work in {name}')
                       for name, record in open_.items()]
            out.append({
                'event': event['name'], 'kind': event['kind'], 'form': KINDS[event['kind']],
                'total_s': event['duration_s'] * event['occurrences'],
                'sources': len(event['sources']), 'issued': issued, 'open': list(open_),
                'status': '; '.join(status) or 'Not started',
                'needs': '; '.join(self._needs(objects or {}, event, issued, open_))})
        return out

    def _needs(self, objects: Mapping[str, Any], event: Mapping[str, Any],
               issued: Iterable[tuple[str, str]], open_: Mapping[str, Any]) -> list[str]:
        """What an event waits for before its next issue, in words."""
        from .derivation import findings

        if not event['sources']:
            return ['it has no sources']
        out = []
        if objects and not issued and not open_:
            out.append('start a derivation')
        for name, record in open_.items():
            waiting = len(findings(objects, record, self, event))
            if not record.steps:
                out.append(f'derive it in {name}')
            elif waiting:
                out.append(f'settle {waiting} finding{"s" * (waiting != 1)} in {name}')
            else:
                out.append(f'issue {name}')
        for each in self.specifications:
            if each['event'] == event['name']:
                made = objects.get(each['revisions'][-1]['specification'])
                kind = type(made).__name__
                if made is not None and kind not in _MADE_OF[event['kind']]:
                    out.append(f'{each["name"]} is a {kind}, which {event["kind"]} events are '
                               'not specified as')
        return out

    def superseded_by(self, revision: Mapping[str, Any]) -> str | None:
        """The latest revision of the same specification, when it is not
        this one."""
        for each in self.specifications:
            if any(held['record_sha256'] == revision['record_sha256']
                   for held in each['revisions']):
                last = each['revisions'][-1]
                return None if last['record_sha256'] == revision['record_sha256'] \
                    else last['revision']
        return None

    # ---- the project's part ------------------------------------------------

    def rename_source(self, old: str, new: str) -> None:
        """Follow an object renamed in the project (`project.retarget`)."""
        for event in self.events:
            for source in event['sources']:
                if source['object'] == old:
                    source['object'] = new
        for issued in self.specifications:
            if issued['name'] == old:
                issued['name'] = new
            for revision in issued['revisions']:
                for key in ('specification', 'record'):
                    if revision[key] == old:
                        revision[key] = new

    def names_together(self) -> list[list[str]]:
        """The objects it names, a list for each place where two have to
        stay two: an event's sources, and what was issued."""
        return [*([source['object'] for source in event['sources']] for event in self.events),
                [revision[key] for issued in self.specifications
                 for revision in issued['revisions'] for key in ('specification', 'record')]]

    def describe(self) -> str:
        """A few words on it: how many events, sources and specifications."""
        counts = [(len(self.events), 'event'),
                  (sum(len(event['sources']) for event in self.events), 'source'),
                  (len(self.specifications), 'specification')]
        return ', '.join(f'{n} {word}{"s" * (n != 1)}' for n, word in counts if n)

    def as_dict(self) -> dict[str, Any]:
        """The environment as plain data, as the project file holds it."""
        return copy.deepcopy({'title': self.title, 'notes': self.notes, 'events': self.events,
                              'specifications': self.specifications})

    @classmethod
    def from_dict(cls, held: Mapping[str, Any]) -> Environment:
        """An environment from what `as_dict` gives."""
        out = cls(held.get('title', ''), held.get('notes', ''))
        out.events = copy.deepcopy(list(held.get('events', ())))
        out.specifications = copy.deepcopy(list(held.get('specifications', ())))
        return out

    def __repr__(self) -> str:
        return f'Environment({self.describe() or "empty"})'

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Environment):
            return NotImplemented
        return self.as_dict() == other.as_dict()

    __hash__ = None                                      # type: ignore[assignment]
