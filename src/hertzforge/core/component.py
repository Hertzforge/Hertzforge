"""What is being specified, and where on the system it was measured.

A component's own test is written from data taken on the system it is mounted to. Two plain
objects say what that data is of:

- a `Component` is what the specification is for: the points it is mounted at, the point its
  motions are referred to, the points its own response is read at, its mass where that is known,
  and, for each data set, what stood in its place when the data was taken. A subsystem is one too:
  nothing here depends on the size of it.
- a `Region` is a named set of channels: the gauges on the box, or those on the mounting face. It
  names them as a matrix does ('12X+'), so the same region is read from any source that has them.

What stood in the component's place decides what the data says of it: a level measured with a mass
simulator there is not the level with the component there. It is stated for each data set, by
whoever knows, and one nobody stated is `NOT_STATED`. It is never filled in.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, NamedTuple

import numpy as np

from .canonical import checked_choice, digest, now, plain, text
from .specify_findings import first_few
from .wording import Needs, count_of

COMPONENT_FORMAT = 'hertzforge-component/1'
REGION_FORMAT = 'hertzforge-region/1'

#: what can have stood in the component's place, as it is held and as it is said
STOOD = {'component': 'the component itself',
         'same_design': 'another unit of the same design',
         'mass_simulator': 'a mass simulator',
         'nothing': 'nothing'}
#: what is answered of a data set nobody stated it of
NOT_STATED = 'not_stated'
#: every answer, in words
STOOD_SAID = {**STOOD, NOT_STATED: 'not stated'}

#: how a reference point nobody typed is said
MIDDLE = 'the center of the interface points'

_COMPONENT_MEMBERS = ('format', 'title', 'notes', 'interface', 'reference', 'responses',
                      'mass_kg', 'stood')
_REGION_MEMBERS = ('format', 'channels', 'notes')


def _known(held: Mapping[str, Any], keys: Iterable[str], what: str) -> None:
    """Refuse an object with a member this reader has no meaning for."""
    unknown = sorted(set(held) - set(keys))
    if unknown:
        raise ValueError(f'{what} also states {", ".join(map(repr, unknown))}, which this version '
                         'of Hertzforge does not know: open it in the version that wrote it')


def _read(held: Mapping[str, Any], form_name: str, form: Mapping[str, Any],
          members: Iterable[str], what: str) -> None:
    """Hold what a file says to its form, whole or not at all."""
    from ..io.strict_json import holdable, of_form

    if not isinstance(held, Mapping) or held.get('format') != form_name:
        said = held.get('format') if isinstance(held, Mapping) else held
        raise ValueError(f'{what} is of the form {form_name}, not {said!r}')
    holdable(held)
    _known(held, members, what)
    of_form(held, form)


def _place(value: Any, what: str) -> list[float]:
    """Three finite coordinates."""
    try:
        xyz = [float(each) for each in value]
    except (TypeError, ValueError):
        raise ValueError(f'{what} is x, y and z in meters, not {value!r}') from None
    if len(xyz) != 3 or not all(map(math.isfinite, xyz)):
        raise ValueError(f'{what} is x, y and z in meters, not {value!r}')
    return xyz


def _points(given: Iterable[Mapping[str, Any]], what: str, param: str) -> list[dict[str, Any]]:
    """Points as they are held: each a `label` and either a `node` of a `geometry` or `xyz`."""
    out: list[dict[str, Any]] = []
    for each in given:
        node, geometry, xyz = each.get('node'), text(each.get('geometry') or ''), each.get('xyz')
        if (node is None) == (xyz is None):
            raise Needs(f'{what} is a node of a geometry, or x, y and z', param)
        if node is not None:
            if not geometry:
                raise Needs(f'{what} at node {node} needs the geometry the node is of', 'geometry')
            point = {'label': '', 'geometry': geometry, 'node': int(node)}
        else:
            point = {'label': '', 'xyz': _place(xyz, what)}
        point['label'] = text(each.get('label') or '').strip() or (
            f'Node {int(node)}' if node is not None else f'Point {len(out) + 1}')
        if any(point['label'] == other['label'] for other in out):
            raise Needs(f'two of the points are called {point["label"]!r}: name each once', param)
        out.append(point)
    return out


class Component:
    """What a specification is written for; the module text says what each part is.

    Parameters
    ----------
    title, notes : str, optional
        What it is called in words, and free text.
    interface, responses : iterable of mapping, optional
        The points it is mounted at, and those its own response is read at. Each has a `label` and
        either a `node` with the name of its `geometry`, or `xyz` in meters.
    reference : sequence of float, optional
        The point its motions are referred to, x, y and z in meters. Not typed when omitted: it is
        then the center of the interface points (`reference_point`).
    mass_kg : float, optional
        Its mass; not known when omitted.
    """

    def __init__(self, title: str = '', notes: str = '',
                 interface: Iterable[Mapping[str, Any]] = (),
                 reference: Sequence[float] | None = None,
                 responses: Iterable[Mapping[str, Any]] = (),
                 mass_kg: float | None = None) -> None:
        self.title: str = text(title or '').strip()
        self.notes: str = text(notes or '')
        self.interface: list[dict[str, Any]] = _points(interface, 'an interface point',
                                                       'interface_points')
        self.reference: list[float] | None = None if reference is None else _place(
            reference, 'the reference point')
        self.responses: list[dict[str, Any]] = _points(responses, 'a response point',
                                                       'response_points')
        if mass_kg is not None:
            mass_kg = float(mass_kg)
            if not (math.isfinite(mass_kg) and mass_kg > 0.0):
                raise Needs(f'a mass is a number above 0, not {mass_kg:g}; leave it out where it '
                            'is not known', 'mass')
        self.mass_kg: float | None = mass_kg
        #: what was stated, one for each data set: `environment`, `event`, `source`, `sha256` (the
        #: content the environment held the source by; '' where it was not at hand), `stood`,
        #: `chosen`, who said so and when, and `mass_kg` of a mass simulator where it was given
        self.stood: list[dict[str, Any]] = []
        #: how it came by import (`core.brought_in`), not part of what it says
        self.brought: dict[str, Any] | None = None

    # ---- what stood in its place ------------------------------------------

    def _of(self, environment: str, event: str, source: str) -> dict[str, Any] | None:
        return next((each for each in self.stood if (each['environment'], each['event'],
                                                     each['source']) == (environment, event, source)),
                    None)

    def state_stood(self, environment: str, event: str, source: str, stood: str,
                    sha256: str = '', by: Any = 'person', mass_kg: float | None = None) -> None:
        """Say what stood in the component's place in one data set, a source of an event of an
        environment. Said again of the same data set, it takes the place of what was said.

        Parameters
        ----------
        environment, event, source : str
            The data set, as the environment names it.
        stood : str
            One of `STOOD`.
        sha256 : str, optional
            The content hash the environment holds the source by.
        by : str or mapping, default 'person'
            Who says so (`core.canonical.checked_choice`).
        mass_kg : float, optional
            The mass of a mass simulator, where it is known.
        """
        if stood not in STOOD:
            raise Needs(f'what stood in the component\'s place is one of {", ".join(STOOD)}, not '
                        f'{stood!r}', 'stood')
        if mass_kg is not None and not (math.isfinite(mass_kg) and mass_kg > 0.0):
            raise Needs(f'a mass is a number above 0, not {mass_kg:g}; leave it out where it is not '
                        'known', 'stand_in_mass')
        said = {'environment': text(environment), 'event': text(event), 'source': text(source),
                'sha256': text(sha256), 'stood': stood,
                'chosen': {**checked_choice(by), 'at': now()},
                **({'mass_kg': float(mass_kg)} if mass_kg is not None and stood == 'mass_simulator'
                   else {})}
        held = self._of(environment, event, source)
        if held is None:
            self.stood.append(said)
        else:
            held.clear()
            held.update(said)

    def stood_in(self, environment: str, event: str, source: str) -> str:
        """What stood in the component's place in a data set: one of `STOOD`, or `NOT_STATED`."""
        held = self._of(environment, event, source)
        return NOT_STATED if held is None else str(held['stood'])

    # ---- its points ---------------------------------------------------------

    def reference_words(self) -> str:
        """The reference point in words: where it was typed, or that it was not and what is
        taken."""
        if self.reference is not None:
            return ', '.join(f'{axis} {each:g} m' for axis, each in
                             zip('XYZ', self.reference, strict=True))
        return f'Not typed: {MIDDLE}' if self.interface else \
            'Not typed, and there are no interface points to take the center of'

    def reference_point(self, objects: Mapping[str, Any]) -> np.ndarray:
        """The reference point as x, y and z: the one typed, or the center of the interface points,
        those at a node placed by its geometry in `objects`."""
        if self.reference is not None:
            return np.array(self.reference)
        if not self.interface:
            raise Needs('the component has no reference point and no interface points to take the '
                        'center of', 'reference_point')
        return np.mean([place_of(each, objects) for each in self.interface], axis=0)

    # ---- the project's side -------------------------------------------------

    def rename_source(self, old: str, new: str) -> None:
        """Follow an object renamed in the project (`project.retarget`): an environment, a source
        or the geometry of a point."""
        for each in self.stood:
            for key in ('environment', 'source'):
                if each[key] == old:
                    each[key] = new
        for point in (*self.interface, *self.responses):
            if point.get('geometry') == old:
                point['geometry'] = new

    def rename_event(self, environment: str, old: str, new: str) -> None:
        """Follow an event renamed in its environment."""
        for each in self.stood:
            if (each['environment'], each['event']) == (environment, old):
                each['event'] = new

    def as_dict(self) -> dict[str, Any]:
        """The component as a file holds it."""
        return copy.deepcopy({
            'format': COMPONENT_FORMAT, 'title': self.title, 'notes': self.notes,
            'interface': self.interface, 'reference': self.reference,
            'responses': self.responses, 'mass_kg': self.mass_kg, 'stood': self.stood})

    @classmethod
    def from_dict(cls, held: Mapping[str, Any]) -> Component:
        """The component a file holds; ValueError, in words, for one this version cannot hold."""
        from ..io.refusals import form_words
        from ..io.strict_json import ABOVE_ZERO, COUNT, NUMBER, TEXT, Maybe

        point = {'label': TEXT, 'geometry?': TEXT, 'node?': COUNT, 'xyz?': [NUMBER]}
        try:
            _read(held, COMPONENT_FORMAT, {
                'title': TEXT, 'notes': TEXT, 'interface': [point], 'reference': Maybe([NUMBER]),
                'responses': [point], 'mass_kg': Maybe(ABOVE_ZERO),
                'stood': [{'environment': TEXT, 'event': TEXT, 'source': TEXT, 'sha256': TEXT,
                           'stood': TEXT, 'chosen': {'by': TEXT}, 'mass_kg?': ABOVE_ZERO}]},
                _COMPONENT_MEMBERS, 'the component')
            for each in (*held['interface'], *held['responses']):
                _known(each, ('label', 'geometry', 'node', 'xyz'), 'a point of the component')
            out = cls(held['title'], held['notes'], held['interface'], held['reference'],
                      held['responses'], held['mass_kg'])
            for each in held['stood']:
                _known(each, ('environment', 'event', 'source', 'sha256', 'stood', 'chosen', 'mass_kg'),
                       'what stood in the component\'s place')
                if each['stood'] not in STOOD:
                    raise ValueError(f'what stood in the component\'s place is one of '
                                     f'{", ".join(STOOD)}, not {each["stood"]!r}')
                out.stood.append(plain(each))
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as error:
            raise ValueError(form_words(error, 'the component')) from None
        return out

    @property
    def sha256(self) -> str:
        """The SHA-256 of what it says."""
        return digest(self.as_dict())

    def describe(self) -> str:
        """A few words on it: its title, its points and its mass."""
        said = [count_of(len(self.interface), 'interface point'),
                *([count_of(len(self.responses), 'response point')] if self.responses else ()),
                'mass not known' if self.mass_kg is None else f'{self.mass_kg:g} kg']
        return ': '.join(filter(None, (self.title, ', '.join(said))))

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return f'Component({self.describe()})'

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Component) and self.as_dict() == other.as_dict()


def place_of(point: Mapping[str, Any], objects: Mapping[str, Any]) -> np.ndarray:
    """Where a point of a component is, x, y and z: as typed, or as its geometry in `objects`
    places its node."""
    if 'xyz' in point:
        return np.array(point['xyz'], dtype=float)
    geometry = objects.get(point['geometry'])
    if geometry is None:
        raise Needs(f'{point["label"]} is at node {point["node"]} of {point["geometry"]}, which is '
                    'not in the project', 'geometry')
    row = np.flatnonzero(np.asarray(geometry.node_id) == point['node'])
    if not row.size:
        raise Needs(f'{point["geometry"]} has no node {point["node"]}', 'interface_points')
    return np.asarray(geometry.node_xyz, dtype=float).reshape(-1, 3)[row[0]]


class Selected(NamedTuple):
    """What a region found in a source: the channels it `kept`, in the source's order, those of its
    own the source does not have (`missing`), and that in words (`said`, '' for none)."""

    kept: list[str]
    missing: list[str]
    said: str


class Region:
    """A named set of channels on the system.

    Parameters
    ----------
    channels : iterable of str
        The channels, each as a matrix names it ('12X+'). One given twice is held once.
    notes : str, optional
        Free text.
    """

    def __init__(self, channels: Iterable[str], notes: str = '') -> None:
        if isinstance(channels, str):
            raise ValueError(f'the channels are a list, not {channels!r}')  # noqa: TRY004
        self.channels: list[str] = list(dict.fromkeys(
            filter(None, (text(each).strip() for each in channels))))
        if not self.channels:
            raise Needs('a region names at least one channel', 'channels')
        self.notes: str = text(notes or '')
        #: how it came by import (`core.brought_in`); it holds no person's act, so None
        self.brought: dict[str, Any] | None = None

    def select(self, source: Any, name: str = 'the source') -> Selected:
        """The region's channels in a source.

        Parameters
        ----------
        source : object or iterable of str
            A matrix or another data object, or the names of its channels.
        name : str, optional
            What to call the source in words.

        Returns
        -------
        Selected
        """
        held = getattr(source, 'response_dof', source)
        there = list(dict.fromkeys(str(each) for each in held))
        wanted = set(self.channels)
        missing = [each for each in self.channels if each not in there]
        return Selected([each for each in there if each in wanted], missing, '' if not missing else
                        f'{name} does not have {first_few(missing, "channels")} of the region')

    def records_of(self, data: Any, name: str = 'the source') -> tuple[list[int], Selected]:
        """(the records of a data object between channels of the region, what `select` found): of a
        matrix, those whose response and reference are both in it."""
        found = self.select(data, name)
        kept = set(found.kept)
        response = [str(each) for each in data.response_dof]
        reference = [str(each) if each else own for each, own in
                     zip(getattr(data, 'reference_dof', None) or response, response, strict=True)]
        return [k for k, pair in enumerate(zip(response, reference, strict=True))
                if set(pair) <= kept], found

    def narrow(self, data: Any, name: str = 'the source') -> tuple[Any, Selected]:
        """(a copy of a data object with only the region's records, what `select` found). Refused
        where the source has none of the region's channels: there is nothing to give."""
        records, found = self.records_of(data, name)
        if not records:
            raise Needs(f'{name} has none of the channels of the region: it asks for '
                        f'{first_few(self.channels, "channels")}, and {name} has '
                        f'{first_few(list(dict.fromkeys(map(str, data.response_dof))), "channels")}',
                        'region')
        if len(records) == data.num_records:
            return data, found
        out = copy.deepcopy(data)
        out.delete_records(sorted(set(range(data.num_records)) - set(records)))
        return out, found

    def as_dict(self) -> dict[str, Any]:
        """The region as a file holds it."""
        return {'format': REGION_FORMAT, 'channels': list(self.channels), 'notes': self.notes}

    @classmethod
    def from_dict(cls, held: Mapping[str, Any]) -> Region:
        """The region a file holds; ValueError, in words, for one this version cannot hold."""
        from ..io.refusals import form_words
        from ..io.strict_json import TEXT

        try:
            _read(held, REGION_FORMAT, {'channels': [TEXT], 'notes': TEXT}, _REGION_MEMBERS,
                  'the region')
            return cls(held['channels'], held['notes'])
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as error:
            raise ValueError(form_words(error, 'the region')) from None

    @property
    def sha256(self) -> str:
        """The SHA-256 of what it says."""
        return digest(self.as_dict())

    def describe(self) -> str:
        """A few words on it: how many channels, and the first of them."""
        count, said = count_of(len(self.channels), 'channel'), first_few(self.channels, 'channels')
        # a long list says its count itself
        return said if said.startswith(f'{count}: ') else f'{count}: {said}'

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return f'Region({self.describe()})'

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Region) and self.as_dict() == other.as_dict()
