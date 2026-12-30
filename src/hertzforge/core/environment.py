"""A service life, held in a project: the events an article sees, the data
that describes each one, and the specifications issued from them.

An `Environment` is a list of events. Each has a name, a kind (`KINDS`),
how long it lasts each time, how many times it happens in the life, where
on the article it applies, and its sources: the project's own objects,
referred to by name. A source keeps what a specification's reader has to
know of it: its class (`CLASSES`), whether its values are simulated or
measured, whether they are inherited or predicted, the SHA-256 of its
content when it was added, the weight and uncertainty adder a
combination gives it, and, where it is stated, the unit it was measured
on. They are read from the object once, when it is added,
and every step that reads it takes them from here, so a comment edited later
or an object removed changes nothing already recorded.

The specifications issued from the environment are listed with it, each
with its revisions; `core.derivation` records how each was derived.

A component's environment is made from a system's (`service.ops_specify_derive_component`):
it `rests_on` that one, a component and the map between them, each of its events is linked to
its `original` there, and a source that came through the map says of which record it is. One for
a single axis of the interface (`service.ops_specify_single_axis`) rests on the component's the
same way, and says which `axis` it is of and how that was taken.
Nothing here computes: the environment is saved in the project file as
the `environment` kind (`docs/hforge-format.md`).
"""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from .brought_in import waits
from .canonical import checked_choice, digest, now, text
from .data import HARDWARE, SIM, autospectrum
from .person_name import named
from .remembered import Remembered
from .wording import Needs, count_of, day_said, kind_said

#: the kinds of event, and what each is specified as
KINDS = {'random': 'a power spectral density',
         'random_and_tones': 'tones beside a power spectral density floor',
         'sine': 'a sine amplitude against frequency, swept',
         'shock': 'a shock response spectrum',
         'replication': 'a time history to replicate'}

#: what each kind is called
KIND_LABELS = {'random': 'Random', 'random_and_tones': 'Random and tones', 'sine': 'Swept sine',
               'shock': 'Shock', 'replication': 'Replication'}

#: what makes the specification of a kind of event whose steps before the last make none
_WITH = {'replication': ' (Replication Reference, at Check and issue, makes it)'}
#: the types of object each kind of event is specified by
_MADE_OF = {
    'random': ('Specification',),
    'random_and_tones': ('Specification', 'SineSweepSpecification'),
    'sine': ('SineSweepSpecification',),
    'shock': ('ShockSpecification', 'TransientSpecification'),
    'replication': ('TransientSpecification',),
}

#: an event of each kind, in a sentence
_EVENT_SAID = {'random': 'a random event', 'random_and_tones': 'an event of random and tones',
               'sine': 'a swept sine event', 'shock': 'a shock event',
               'replication': 'an event to be replicated'}

#: the classes of source: measured in service, measured on a test article in
#: a laboratory, computed by a model, or taken from a table or an earlier
#: profile
CLASSES = ('field', 'lab', 'model', 'table')
#: what a source's origin can be stated as, and the label of an object that says the same
ORIGINS = {'measured': HARDWARE, 'simulated': SIM}

#: how the comment of a table nobody here measured begins, and that of a
#: result a model gave
INHERITED, PREDICTED = 'inherited table', 'model prediction'

#: what follows that mark in the comment of anything expanded or mapped through mode shapes
EXPANDED = 'expanded through '

#: what follows it, a band at a time, in the comment of anything a map to a component gave
#: (`core.component_map`): the route that reached the band
REACHED = 'reached by '

#: how each route's words begin: most were reached by something, a map of FRFs carries the motion
#: through it, and a lab test's own gauges stand in for the field's
ROUTE_MARKS = (REACHED, 'carried through ', 'lab gauges standing in')

#: what `Environment.source_states` says of a source
UNCHANGED, CHANGED, MISSING = 'unchanged', 'changed', 'missing'


#: what a source holds as the unit of its values where nobody knows it
UNIT_NOT_STATED = 'not stated'


def _text(value: Any, what: str, param: str = 'name') -> str:
    said = text(value or '').strip()
    if not said:
        raise Needs(f'{what} needs a name', param)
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


#: the content hashes read last. This project's own
HASHES = Remembered(8192)

#: what was read once while nothing changes: {(what, id): (the object, what it gave)}
_READ: ContextVar[dict[tuple[str, int], tuple[Any, Any]] | None] = ContextVar('read', default=None)


@contextmanager
def nothing_changes(read: dict[tuple[str, int], tuple[Any, Any]] | None = None) -> Iterator[None]:
    """While it is open, `content_hash` reads each object once. Only for a question that
    changes nothing it asks of: a change made inside is not seen. A record of gigabytes is
    otherwise read each time its hash is asked for, only to find it as it was. `read` is what was
    read by the questions before it, for one who knows that nothing changed since; what this one
    reads is put there."""
    if _READ.get() is not None:
        yield
        return
    token = _READ.set({} if read is None else read)
    try:
        yield
    finally:
        _READ.reset(token)


def read_once(what: str, obj: Any, read: Callable[[], Any]) -> Any:
    """`read()`, or what it gave before inside `nothing_changes`."""
    held = _READ.get()
    if held is None:
        return read()
    key = (what, id(obj))
    if key not in held:
        held[key] = (obj, read())           # the object kept, so its id is not another's
    return held[key][1]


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
        The digest, as hex, the same before and after a save. It is kept
        while the object holds what it held (`core.remembered`).
    """
    from ..io.seeds import checksum

    return read_once('hash', obj, lambda: HASHES.of(obj, lambda: checksum(obj)))


def holds_data(obj: Any) -> bool:
    """Whether an object can be measured or simulated at all: a geometry, a
    channel table, a tailoring policy, a component, a region and a map to a
    component hold no data."""
    return type(obj).__name__ not in ('Geometry', 'ChannelTable', 'TailoringPolicy', 'Component',
                                      'Region', 'ComponentMap')


def stated_label(name: str, obj: Any, origin: str = '') -> str | None:
    """The label of an object read as data: its own, or the one of the `origin`
    a person stated of it (`ORIGINS`), which cannot be another than it says
    itself; None where neither says."""
    label = getattr(obj, 'source', None)
    if not origin:
        return label
    if origin not in ORIGINS:
        raise ValueError(f'an origin is one of {", ".join(ORIGINS)}, not {origin!r}')
    if label and label != ORIGINS[origin]:
        raise ValueError(f'{name!r} says itself that it is not {origin}')
    return ORIGINS[origin]


def marks_of(*objects: Any) -> dict[str, bool]:
    """Whether the comment of any of `objects` says its values are an
    `inherited` table's or `predicted` by a model."""
    said = []
    for obj in objects:
        comment = getattr(obj, 'comment', None) or ()
        said += [comment] if isinstance(comment, str) else [str(each) for each in comment]
    return {'inherited': any(each.startswith(INHERITED) for each in said),
            'predicted': any(each.startswith(PREDICTED) for each in said)}


def rests_on_expansion(obj: Any) -> bool:
    """Whether the comment of `obj` says it is, or was made from, what was
    expanded through mode shapes: a history, a spectrum, a matrix or FRFs
    (`Project.expand`), or a field matrix mapped to other points, by shapes
    or by a map to a component."""
    return bool(_mapped_heads(obj))


def _mapped_heads(obj: Any) -> list[str]:
    """What the comments of `obj` say after the mark of a model's prediction,
    where that is how it was mapped."""
    comment = getattr(obj, 'comment', None) or ()
    said = [str(each).removeprefix(f'{PREDICTED}: ')
            for each in ([comment] if isinstance(comment, str) else comment)
            if str(each).startswith(f'{PREDICTED}: ')]
    return [each.partition(': ')[0] for each in said if each.startswith((EXPANDED, *ROUTE_MARKS))]


def how_mapped(*objects: Any) -> str:
    """How `objects` were mapped, in the words of their marks: 'expanded through mode shapes',
    whichever shapes those were, and the route of each band a map to a component reached; '' where
    none was mapped."""
    said: list[str] = []
    for obj in objects:
        for head in _mapped_heads(obj):
            for each in routes_said(head):
                said.append(each if each.startswith(ROUTE_MARKS) else f'{EXPANDED}mode shapes')
    return ', '.join(dict.fromkeys(said))


def by_a_map(how: str) -> bool:
    """Whether what `how_mapped` says is a map to a component, by any of its routes: the record is
    then a measured or simulated one carried to other points, some of them by no model at all, and is
    tagged as mapped with its routes beside it, not as a model's record."""
    return how.startswith(ROUTE_MARKS)


def of_a_model(how: str) -> bool | None:
    """Whether a map to a component, in the words of `how_mapped`, put a model's own numbers in the
    record: by a model's FRFs or a model's shapes in any band. None where the shapes of a band do
    not say whose they are. The other routes rest on measurement, on geometry or on what was
    stated, and carry what the record holds."""
    said = routes_said(how)
    if any(words in each for each in said for words in ("a model's FRFs", '(model shapes)')):
        return True
    return None if any('(shapes of no stated origin)' in each or each.startswith(EXPANDED)
                       for each in said) else False


def mapped_is(how: str) -> str:
    """What a record mapped as `how_mapped` says is: a model's prediction, or only mapped where no
    route of the map is by a model."""
    return ('mapped, and not measured there' if by_a_map(how) and of_a_model(how) is False
            else 'a model\'s prediction')


def routes_said(how: str) -> list[str]:
    """The words of each route in what `how_mapped` or a mark says, one to a band."""
    return re.split(f', (?={"|".join(ROUTE_MARKS)})', how)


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
    name in the project and who chose what. Its unit is in it only where it
    is stated, so one that states none keeps the hash it always had."""
    return digest({**{key: source.get(key) for key in (
        'class', 'label', 'inherited', 'predicted', 'sha256', 'weight', 'uncertainty_db')},
        **({'unit': source['unit']} if source.get('unit') else {})})


def before_origin(source: Mapping[str, Any]) -> dict[str, Any]:
    """A source as it was before anybody stated its origin: a step that used it then used the same
    values, so stating one makes nothing out of date."""
    return {**source, 'label': None} if 'label' in source.get('chosen', ()) else dict(source)


#: how a list says a revision that nothing took the place of is not as it was issued
CHANGED_SINCE = 'changed since issue'


def issued_object(objects: Mapping[str, Any], said: str) -> str:
    """The object a person means by the name of an issued specification: the name it is listed by
    leads to the revision in force, and that name with a revision ("Ascent, revision A", or as
    `Environment.issues` labels it) to that one. An object's own name, and what names nothing
    issued, are given back as they are."""
    if said in objects:
        return said
    for life in objects.values():
        if isinstance(life, Environment):
            for each in life.issues(objects):
                # by its label as it is now, or as it was before what it rests on changed
                if said == each['specification'] and each['superseded_by'] is None or said in (
                        each['label'], each['label'].replace(CHANGED_SINCE, 'in force'), f'{each["specification"]}, revision {each["revision"]}'):
                    return each['object']
    return said


def issued_revisions(objects: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Every issued revision of a project by the name its object has now, each as
    `Environment.issues` says it: the one place a list, a form or a sentence takes the name given at
    issue and the revision from."""
    return {each['object']: each for life in objects.values() if isinstance(life, Environment)
            for each in life.issues(objects)}


def form_of(kind: str, made: Any = None) -> str:
    """What an event of a kind is specified as, in words; a density with cross terms among its
    records (`made`, what is made or issued for it) is a matrix."""
    said = KINDS[kind]
    if (type(made).__name__ == 'Specification'
            and not all(autospectrum(made, k) for k in range(made.num_records))):
        said = said.replace('a power spectral density', 'a spectral density matrix')
    if type(made).__name__ == 'TransientSpecification' and kind != 'replication':
        return 'a time history'
    return said


def _last_made(objects: Mapping[str, Any], records: Iterable[Any], event: Mapping[str, Any],
               issued: Iterable[Mapping[str, Any]]) -> Any:
    """The specification an event has now: the last its open derivations made, or else the last
    issued; None for neither."""
    names = [each['revisions'][-1]['specification'] for each in issued]
    names += [record.aliases.get(entry['name'], entry['name']) for record in records
              for step in record.steps for entry in step['produced']]
    return next((objects[name] for name in reversed(names)
                 if type(objects.get(name)).__name__ in _MADE_OF[event['kind']]), None)


def made_for(objects: Mapping[str, Any], record: Any, event: Mapping[str, Any]) -> bool:
    """Whether a step of a derivation made something its kind of event is
    specified as that is still in the project."""
    return any(type(objects.get(record.aliases.get(entry['name'], entry['name']))).__name__
               in _MADE_OF[event['kind']] for step in record.steps for entry in step['produced'])


def _form() -> dict[str, Any]:
    """The form of an environment in a file (`io.strict_json.of_form`)."""
    from ..io.strict_json import ABOVE_ZERO, FLAG, FROM_ZERO, TEXT, Maybe, Number

    chosen = Maybe({'*': {'by': TEXT}})
    source = {'object': TEXT, 'class': TEXT, 'label?': Maybe(TEXT), 'inherited?': Maybe(FLAG),
              'predicted?': Maybe(FLAG), 'sha256': TEXT, 'weight': FROM_ZERO,
              'uncertainty_db': FROM_ZERO, 'unit?': Maybe(TEXT), 'chosen?': chosen,
              'mapped?': {'record': TEXT, 'sha256': TEXT, 'matrix': TEXT, 'map': TEXT,
                          'reached': TEXT, 'of?': TEXT, 'taken': {'weight': FROM_ZERO,
                                                     'uncertainty_db': FROM_ZERO, 'unit': TEXT}}}
    named = {'name': TEXT, 'sha256': TEXT}
    event = {'name': TEXT, 'kind': TEXT, 'duration_s': ABOVE_ZERO,
             'occurrences': Number(least=1.0, whole=True), 'location': TEXT, 'sources': [source],
             'chosen?': chosen, 'original?': {'event': TEXT, 'sha256': TEXT}}
    revision = {'revision': TEXT, 'specification': TEXT, 'record': TEXT,
                'tones?': Maybe({'name': TEXT})}
    return {'title?': TEXT, 'notes?': TEXT, 'events?': [event],
            'rests_on?': {'environment': TEXT, 'component': named, 'map': named,
                          'axis?': {'axis': TEXT, 'way': TEXT, 'cross_axis': TEXT,
                                    'history_way?': TEXT, 'point?': TEXT,
                                    'chosen': {'*': {'by': TEXT}}}},
            'specifications?': [{'name': TEXT, 'event': TEXT, 'revisions': [revision]}]}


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
        they were kept), `sha256`, `weight`, `uncertainty_db`, `unit`
        (which article or vehicle it was measured on, absent where that is
        not stated) and `chosen`, of its class, weight, adder and unit.
        An event of a component's environment has `original` too (`link_event`),
        and a source that came through its map `mapped` (`map_source`).
    rests_on : dict or None
        Of a component's environment, what it was made from (`rest_on`), and of one for a single
        axis of its interface `axis` too.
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
        self.rests_on: dict[str, Any] | None = None
        #: how it came by import (`core.brought_in`), not part of what it says; None for one made here
        self.brought: dict[str, Any] | None = None

    # ---- events ------------------------------------------------------------

    def event(self, name: str) -> dict[str, Any]:
        """The event called `name`; ValueError naming the events there are
        when none is."""
        for event in self.events:
            if event['name'] == name:
                return event
        held = ', '.join(repr(event['name']) for event in self.events) or 'none'
        raise Needs(f'the environment has no event {name!r}; its events: {held}', 'event')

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
        name = _text(name, 'an event', 'event')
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
            change['name'] = _text(new_name, 'an event', 'new_name')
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
                   made_from: Iterable[Any] = (), by: Any = 'person',
                   unit: str = '', origin: str = '',
                   mapped: bool = False) -> dict[str, Any]:
        """Name an object of the project as a source of an event.

        Its measured-or-simulated label, its content hash and whether it is
        inherited or predicted are read from the object. Only a label the
        object does not have can be stated, as `origin`. A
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
            Its weight in a combination that weighs its sources, above 0:
            one that is not to count is not made a source. The
            default, every source alike, is this project's own.
        uncertainty_db : float, default 0
            Decibels a combination adds to it for what is not known of it.
            The default, none, is this project's own.
        made_from : iterable, optional
            The objects it was computed from, whose comments count as its
            own does.
        by : str or mapping, default 'person'
            Who chose its class, weight, adder and unit, as `add_event`
            takes it, and stated its origin (`label`).
        unit : str, optional
            Which unit, an article or a vehicle, it was measured on. Records
            of one unit are not independent of one another. Left out, the
            source does not say, and nothing is counted by it.
        origin : str, optional
            'measured' or 'simulated', for an object that does not say, as
            one read from most files does not. Left out, it is not stated.
        mapped : bool, default False
            Whether it is known to rest on an expansion through mode shapes
            that neither its comment nor those of `made_from` say.

        Returns
        -------
        dict
            The source as the environment holds it.
        """
        held = self.event(event)
        if source_class not in CLASSES:
            raise ValueError(f'a source is one of {", ".join(CLASSES)}, not {source_class!r}')
        if any(source['object'] == name for source in held['sources']):
            raise Needs(f'{name!r} is already a source of {event!r}', 'source')
        if _number(weight, "a source's weight") == 0.0:
            raise Needs(f'the weight of {name!r} is 0, and no combination takes a source of '
                        'no weight: type how much it counts beside the others, such as 0.5, '
                        'or leave it out of the event', 'weight')
        marks = marks_of(obj, *made_from)
        mapped = mapped or any(map(rests_on_expansion, (obj, *made_from)))
        if source_class in ('field', 'lab') and mapped:
            how = how_mapped(obj, *made_from) or f'{EXPANDED}mode shapes'
            made = 'expanded' if how.startswith(EXPANDED) else 'mapped'
            raise Needs(f'{name!r} was {how}, so it is a model\'s '
                        'prediction and no measurement: name it a source of the class '
                        f'\'model\', or name the record it was {made} from', 'source_class')
        unit = text(unit or '').strip()
        label = stated_label(name, obj, origin)
        who = _chosen(by, ('label',)) if label and not getattr(obj, 'source', None) else {}
        source = {'object': _text(name, 'a source', 'source'), 'class': source_class,
                  'label': label,
                  'inherited': source_class == 'table' or marks['inherited'],
                  'predicted': source_class == 'model' or marks['predicted'] or mapped,
                  'sha256': content_hash(obj),
                  'weight': _number(weight, "a source's weight"),
                  'uncertainty_db': _number(uncertainty_db,
                                            "a source's uncertainty adder in dB"),
                  **({'unit': unit} if unit else {}),
                  'chosen': _chosen(by, ('class', 'weight', 'uncertainty_db',
                                         *(('unit',) if unit else ())))}
        source['chosen'].update(who)
        held['sources'].append(source)
        return source

    def take_changed_source(self, event: str, name: str, obj: Any,
                            by: Any = 'person') -> dict[str, Any]:
        """Name a source as its object is now, where that changed since it was added.

        Its class, weight, adder and unit stay as they were chosen, and so does an origin that
        was stated, unless the object now says one itself. Its content hash and its marks are
        read again. Who took the change is kept as `content` of what was `chosen`.

        Parameters
        ----------
        event : str
        name : str
            The source, by its object's name.
        obj : object
            The object as it is now.
        by : str or mapping, default 'person'
            Who takes it, as `add_event` takes it.

        Returns
        -------
        dict
            The source as the environment holds it.
        """
        source = next((each for each in self.event(event)['sources'] if each['object'] == name),
                      None)
        if source is None:
            raise ValueError(f'{name!r} is not a source of {event!r}')
        sha256 = content_hash(obj)
        if sha256 == source['sha256']:
            raise ValueError(f'{name!r} has not changed since it was added to {event!r}')
        marks, own = marks_of(obj), getattr(obj, 'source', None)
        who = _chosen(by, ('content',))
        source.update(
            label=own or source.get('label'), sha256=sha256,
            inherited=source['class'] == 'table' or marks['inherited'],
            predicted=source['class'] == 'model' or marks['predicted'])
        source['chosen'].update(who)
        return source

    def put_back_source(self, event: str, was: Mapping[str, Any]) -> None:
        """Name a source as it was before its change was taken
        (`take_changed_source`): `was` is what the environment held of it."""
        source = self._source(event, was['object'])
        held = copy.deepcopy(dict(was))
        source.clear()
        source.update(held)

    def origin_of(self, event: str, name: str, origin: str, by: Any = 'person') -> None:
        """State the origin of a source after it was added, 'measured' or
        'simulated', for one whose object does not say it itself; who stated it is
        kept as `label` of what was `chosen`."""
        source = self._source(event, name)
        source['label'] = stated_label(name, None, _text(origin, 'an origin', 'origin'))
        source['chosen'].update(_chosen(by, ('label',)))

    def unit_of_values(self, event: str, name: str, unit: str, by: Any = 'person') -> None:
        """Record the unit a person or an agent stated for the values of a
        source whose object states none, or that nobody knows it
        (`UNIT_NOT_STATED`), which holds the issue."""
        source = self._source(event, name)
        source['data_unit'] = _text(unit, 'a unit', 'data_unit')
        source['chosen'].update(_chosen(by, ('data_unit',)))

    def channels_named(self, event: str, name: str, pairs: Mapping[str, str], sha256: str,
                       by: str) -> None:
        """Record that a person said which channels of a source are the
        project's under another spelling, `{its name: the project's}`, and
        the content the source has under those names."""
        source = self._source(event, name)
        source.setdefault('channels_named', []).append({
            'pairs': {text(mine): text(theirs) for mine, theirs in pairs.items()},
            'by': _text(by, 'whoever says two names are one channel', 'by'), 'at': now()})
        source['sha256'] = sha256

    def _source(self, event: str, name: str) -> dict[str, Any]:
        for source in self.event(event)['sources']:
            if source['object'] == name:
                return source
        raise Needs(f'{name!r} is not a source of {event!r}', 'name')

    def remove_source(self, event: str, name: str) -> None:
        """Take a source out of an event; the object stays in the project."""
        held = self.event(event)
        kept = [source for source in held['sources'] if source['object'] != name]
        if len(kept) == len(held['sources']):
            raise Needs(f'{name!r} is not a source of {event!r}', 'name')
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
        `sources`, {name: `source_hash`} of those it lists, with `listed`, the
        name of every source the event had then, so that one added since is
        told from one a step left out. None when there is no such event."""
        held = next((each for each in self.events if each['name'] == event), None)
        if held is None:
            return None
        sources = {read['name']: self.source_of(event, read['name'], read['sha256'])
                   for read in reads}
        return {'event': event_hash(held),
                'sources': {name: source_hash(source) for name, source in sources.items()
                            if source is not None},
                'listed': [source['object'] for source in held['sources']]}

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
                if chosen['by'] == 'agent' and (waits(self) or not chosen.get('approved_by'))]

    def approve(self, event: str, by: str) -> int:
        """Record that the person `by` approves every value of an event and
        its sources that an agent chose and nobody has approved yet; how
        many there were."""
        by = named(by, 'an approval names the person who gives it')
        waiting = set(self.unapproved(event))
        for of, value, chosen in self._choices(event):
            if (of, value) in waiting:
                chosen['approved_by'] = by
        return len(waiting)

    # ---- a component's environment ----------------------------------------

    def rest_on(self, environment: str, component: Mapping[str, str],
                component_map: Mapping[str, str], axis: Mapping[str, Any] | None = None) -> None:
        """Say that this is a component's environment: made from the system's `environment`, for
        a component and by a map, each a `name` and the `sha256` it had. One for a single axis
        of the interface is made from the component's `environment`, and `axis` says the `axis`,
        the `way` it was taken, how the motion along the others is held (`cross_axis`), the
        `history_way` and the `point` a waveform was taken by where there is one, and who chose
        each (`chosen`)."""
        self.rests_on = {'environment': _text(environment, 'an environment', 'environment'),
                         **{key: {'name': _text(each['name'], f'a {key}', key),
                                  'sha256': text(each['sha256'])}
                            for key, each in (('component', component), ('map', component_map))},
                         **({} if axis is None else {'axis': {
                             **{key: text(axis[key]) for key in ('axis', 'way', 'cross_axis')},
                             **{key: text(axis[key]) for key in ('history_way', 'point')
                                if key in axis},
                             'chosen': copy.deepcopy(dict(axis['chosen']))}})}

    def link_event(self, name: str, original: str, sha256: str) -> None:
        """Link an event to the one of the system's environment it stands for, by name and by
        `event_hash`, so a change of that one shows."""
        self.event(name)['original'] = {'event': _text(original, 'an event', 'event'),
                                        'sha256': text(sha256)}

    def map_source(self, event: str, name: str, record: str, matrix: str, component_map: str,
                   reached: str, taken: Mapping[str, Any], of: str = '') -> None:
        """Say that a source came through a map, or is one axis of what did.

        Parameters
        ----------
        event, name : str
            The source.
        record : str
            The source of the system's event it is of.
        matrix : str
            The matrix of that record the map read.
        component_map : str
            The map.
        reached : str
            Which route reached each band ('' where every one is direct).
        taken : mapping
            What the system's event says of `record`, as it was taken here: its `sha256`,
            `weight`, `uncertainty_db` and `unit`.
        of : str, optional
            Of one axis, the system's record its `record` was mapped from, by which it is known
            when that is mapped again under another name.
        """
        self._source(event, name)['mapped'] = {
            **({'of': text(of)} if of else {}),
            'record': text(record), 'sha256': text(taken['sha256']), 'matrix': text(matrix),
            'map': text(component_map), 'reached': text(reached),
            'taken': {'weight': float(taken['weight']),
                      'uncertainty_db': float(taken['uncertainty_db']),
                      'unit': text(taken.get('unit') or '')}}

    def weigh_source(self, event: str, name: str, weight: float, uncertainty_db: float,
                     unit: str = '', by: Any = 'person') -> None:
        """Give a source another weight, adder and unit; `by` as `add_event` takes it."""
        source = self._source(event, name)
        if _number(weight, "a source's weight") == 0.0:
            raise Needs(f'the weight of {name!r} is 0, and no combination takes a source of no '
                        'weight', 'weight')
        source.update(weight=float(weight), uncertainty_db=_number(
            uncertainty_db, "a source's uncertainty adder in dB"))
        source.pop('unit', None)
        if unit.strip():
            source['unit'] = text(unit).strip()
        source['chosen'].update(_chosen(by, ('weight', 'uncertainty_db',
                                             *(('unit',) if unit.strip() else ()))))

    def event_renamed_below(self, environment: str, old: str, new: str) -> None:
        """Follow an event of the environment this one rests on to its new name
        (`Project.edit_event`)."""
        if self.rests_on is not None and self.rests_on['environment'] == environment:
            for event in self.events:
                if (event.get('original') or {}).get('event') == old:
                    event['original']['event'] = new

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
        tones = self.issued_tones(revision, objects)
        if tones is not None:
            beside = objects.get(tones['name'])
            if beside is None:
                out.append(f'Its tones, {tones["name"]}, are gone')
            elif content_hash(beside) != tones['sha256']:
                out.append(f'Its tones, {tones["name"]}, changed since')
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

    def issued_tones(self, revision: Mapping[str, Any], objects: Mapping[str, Any]
                     ) -> dict[str, str] | None:
        """The sine specification a revision was issued with, `{name,
        sha256}`, by the name it has now; None for one issued with none. One
        listed before a revision named its tones is read from its
        derivation (`DerivationRecord.sines_with`)."""
        if 'tones' in revision:
            return revision['tones']
        record = objects.get(revision['record'])
        made = getattr(record, 'specification', None)
        if made is None:
            return None
        found = record.sines_with(made['name'])
        return {'name': record.aliases.get(found[0]['name'], found[0]['name']),
                'sha256': found[0]['sha256']} if len(found) == 1 else None

    def revision_of(self, record: str) -> dict[str, Any] | None:
        """The issued revision whose derivation is called `record`; None
        when none is."""
        return next((revision for issued in self.specifications
                     for revision in issued['revisions'] if revision['record'] == record), None)

    def name_is_free(self, record: str) -> None:
        """Refuse to issue a derivation called what one issued already is:
        a revision is listed by its derivation's name."""
        held = self.revision_of(record)
        if held is None:
            return
        from .derivation import next_revision

        of = next(each for each in self.specifications if held in each['revisions'])
        after = next_revision(of['revisions'][-1]['revision'])
        raise ValueError(
            f'{record!r} is also the name of the derivation that revision {held["revision"]} of '
            f'{of["name"]} was issued from. Issuing again makes revision {after} of '
            f'{of["name"]}: start a derivation as the next revision of the issued one (Start '
            f'Derivation, Next revision of) and issue that. To issue this one as a specification '
            'of its own, give the derivation another name with Rename first')

    def list_issued(self, record: Any, name: str, entry: dict[str, Any] | None = None,
                    tones: Mapping[str, str] | None = None, called: str = '') -> None:
        """List an issued `DerivationRecord`, called `name` in the project:
        as the next revision of `entry` (`entry_of`), or as a specification
        of its own. `tones` is the sine specification issued with it,
        `{name, sha256}`, and `called` the name a first revision is listed
        by, its object's when omitted."""
        if not record.frozen:
            raise ValueError('only an issued derivation is listed')
        self.name_is_free(name)
        made = record.specification
        if entry is None:
            entry = {'name': called or made['name'], 'event': record.event, 'revisions': []}
            self.specifications.append(entry)
        entry['revisions'].append({
            'revision': record.revision, 'specification': made['name'],
            'sha256': made['sha256'], 'record': name, 'record_sha256': record.sha256,
            'by': record.issued['by'], 'at': record.issued['at'],
            'tones': None if tones is None else dict(tones)})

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
        from .derivation import next_revision

        out = []
        for event in self.events:
            issued = [(each['name'], each['revisions'][-1]['revision'])
                      for each in self.specifications if each['event'] == event['name']]
            open_ = self._open(event, objects or {})
            status = [f'{name} issued as revision {revision}' for name, revision in issued]
            status += [('Revision ' + (next_revision(record.supersedes['revision'])
                                       if record.supersedes else 'A') + f' in work in {name}')
                       for name, record in open_.items()]
            out.append({
                'event': event['name'], 'kind': event['kind'],
                'form': self.form(event, objects or {}),
                'total_s': event['duration_s'] * event['occurrences'],
                'sources': len(event['sources']), 'issued': issued, 'open': list(open_),
                'status': '; '.join(status) or 'Not started',
                'needs': '; '.join(self._needs(objects or {}, event, issued, open_))})
        return out

    def _open(self, event: Mapping[str, Any], objects: Mapping[str, Any]) -> dict[str, Any]:
        """The derivations of an event that are not issued, by name."""
        from .derivation import DerivationRecord

        own = next((name for name, obj in objects.items() if obj is self), None)
        return {name: obj for name, obj in objects.items()
                if isinstance(obj, DerivationRecord) and not obj.frozen
                and obj.environment == own and obj.event == event['name']}

    def form(self, event: Mapping[str, Any], objects: Mapping[str, Any]) -> str:
        """What an event is specified as, in words, by what is made or issued for it."""
        issued = [each for each in self.specifications if each['event'] == event['name']]
        return form_of(event['kind'], _last_made(
            objects, self._open(event, objects).values(), event, issued))

    def _needs(self, objects: Mapping[str, Any], event: Mapping[str, Any],
               issued: Iterable[tuple[str, str]], open_: Mapping[str, Any]) -> list[str]:
        """What an event waits for before its next issue, in words."""
        from ..service.stale_together import together
        from .derivation import open_findings

        if not event['sources']:
            return ['it has no sources']
        out = []
        if objects and not issued and not open_:
            out.append('start a derivation')
        for name, record in open_.items():
            # as they are listed: several steps that wait to be run again are one
            waiting = sum(each.severity == 'blocks' for each in together(
                open_findings(objects, record, self, event))[0])
            if not record.steps:
                out.append(f'derive it in {name}' + _WITH.get(event['kind'], ''))
            elif waiting:
                out.append(f'settle {count_of(waiting, "finding")} in {name}')
            elif objects and not made_for(objects, record, event):
                out.append(f'go on in {name}: no step has made a specification yet'
                           + _WITH.get(event['kind'], ''))
            else:
                out.append(f'issue {name}')
        for each in self.specifications:
            if each['event'] == event['name']:
                made = objects.get(each['revisions'][-1]['specification'])
                if made is not None and type(made).__name__ not in _MADE_OF[event['kind']]:
                    out.append(f'{each["name"]} is {kind_said(made)}, which is not how '
                               f'{_EVENT_SAID[event["kind"]]} is specified')
        return out

    def issues(self, objects: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        """Every revision issued, in the order listed: `specification`, the
        name its revisions are listed by; `event`; `revision`; `object` and
        `derivation`, by the names they have now; `superseded_by`, the
        latest revision where that is another; `at`, when it was issued; and
        `label`, what a list to choose from says of it, "Ascent, revision B,
        2026-12-25, in force". With the project's `objects`, one that was
        changed since, itself or what it rests on, is said to be so and not
        to be in force. What a screen or a report says of a revision comes
        from here."""
        out = []
        for entry in self.specifications:
            for each in entry['revisions']:
                by = self.superseded_by(each)
                out.append({'specification': entry['name'], 'event': entry['event'],
                            'revision': each['revision'], 'object': each['specification'],
                            'derivation': each['record'], 'superseded_by': by, 'at': each['at'],
                            'label': f'{entry["name"]}, revision {each["revision"]}, '
                                     f'{day_said(each["at"])}, '
                                     + (f'superseded by {by}' if by is not None else
                                        CHANGED_SINCE if objects is not None
                                        and self._changed_since(each, objects) else 'in force')})
        return out

    def _changed_since(self, revision: Mapping[str, Any], objects: Mapping[str, Any]) -> bool:
        """Whether a revision, or what it rests on, is not as it was when it was issued."""
        from .derivation import DerivationRecord, since_issue

        record = objects.get(revision['record'])
        return bool(self.issued_state(revision, objects)
                    or isinstance(record, DerivationRecord) and since_issue(record, objects))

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
                for key in ('record', 'matrix', 'map', 'of') if 'mapped' in source else ():
                    if source['mapped'].get(key) == old:
                        source['mapped'][key] = new
        if self.rests_on is not None:
            if self.rests_on['environment'] == old:
                self.rests_on['environment'] = new
            for key in ('component', 'map'):
                if self.rests_on[key]['name'] == old:
                    self.rests_on[key]['name'] = new
        for issued in self.specifications:
            if issued['name'] == old:
                issued['name'] = new
            for revision in issued['revisions']:
                for key in ('specification', 'record'):
                    if revision[key] == old:
                        revision[key] = new
                if (revision.get('tones') or {}).get('name') == old:
                    revision['tones']['name'] = new

    def names_together(self) -> list[list[str]]:
        """The objects it names, a list for each place where two have to
        stay two: an event's sources, and what was issued."""
        return [*([source['object'] for source in event['sources']] for event in self.events),
                [revision[key] for issued in self.specifications
                 for revision in issued['revisions'] for key in ('specification', 'record')]
                + [revision['tones']['name'] for issued in self.specifications
                   for revision in issued['revisions'] if revision.get('tones')]]

    def describe(self) -> str:
        """A few words on it: its title, how many events, sources and specifications, and the
        environment it rests on."""
        counts = [(len(self.events), 'event'),
                  (sum(len(event['sources']) for event in self.events), 'source'),
                  (len(self.specifications), 'specification')]
        said = [f'{n} {word}{"s" * (n != 1)}' for n, word in counts if n]
        if self.rests_on is not None:
            along = f' along {self.rests_on["axis"]["axis"]}' if 'axis' in self.rests_on else ''
            said.append(f'rests on {self.rests_on["environment"]}{along}')
        return ': '.join(filter(None, (self.title.strip(), ', '.join(said))))

    def as_dict(self) -> dict[str, Any]:
        """The environment as plain data, as the project file holds it."""
        return copy.deepcopy({'title': self.title, 'notes': self.notes, 'events': self.events,
                              'specifications': self.specifications,
                              # said only where there is one, so any other keeps the hash it had
                              **({} if self.rests_on is None else {'rests_on': self.rests_on})})

    @classmethod
    def from_dict(cls, held: Mapping[str, Any]) -> Environment:
        """An environment from what `as_dict` gives. ValueError, in words, for
        one no step could use or no project save again."""
        from ..io.strict_json import holdable, of_form

        try:
            holdable(held)
            of_form(held, _form())
        except ValueError as error:
            raise ValueError(f'the environment cannot be taken: {error}') from None
        for what in ('events', 'specifications'):
            names = [each['name'] for each in held.get(what, ())]
            twice = next((name for k, name in enumerate(names) if name in names[:k]), None)
            if twice is not None:
                raise ValueError(f'the environment cannot be taken: two of its {what} are called '
                                 f'{twice!r}')
        for event in held.get('events', ()):
            _event_kind(event['kind'])
        out = cls(held.get('title', ''), held.get('notes', ''))
        out.events = copy.deepcopy(list(held.get('events', ())))
        out.specifications = copy.deepcopy(list(held.get('specifications', ())))
        out.rests_on = copy.deepcopy(held.get('rests_on'))
        return out

    def __repr__(self) -> str:
        return f'Environment({self.describe() or "empty"})'

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Environment):
            return NotImplemented
        return self.as_dict() == other.as_dict()

    __hash__ = None                                      # type: ignore[assignment]
