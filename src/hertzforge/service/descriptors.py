"""Operation descriptors: the typed form of the schema's `operation`.

The shell builds an operation's panel from its descriptor, so the
descriptor is also where a request's params are checked: `resolve` fills
defaults and refuses a value the panel could not have sent, naming the
param and what it accepts.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from hertzforge.core.wording import count_of

from .protocol import ProtocolError, bad_request, of_param, refused
from .verbs import modules_of

ParamType = Literal['number', 'integer', 'enum', 'boolean', 'string']
#: the module an operation belongs to: the shell's rail entry that offers it. Geometry
#: holds the finite element work too (meshing, properties, solving for modes): it was
#: a module of its own, Model, until 2026-11-10.
#: The analysis modules split the work by
#: what is being studied (Brandon, 2026-11-04), so a user doing a sine test
#: is not offered shock tools; an operation every module needs (Plot
#: Records, Export, the averaging settings) says `everywhere`.
Workspace = Literal['acquire', 'simulate', 'signals', 'sysid', 'random', 'shock', 'transient',
                    'sine', 'modal', 'geometry', 'specify', 'report']
ViewKind = Literal['spectrum', 'reading', 'shape3d', 'waterfall', 'matrix', 'heatmap', 'table',
                   'bars', 'scatter']

#: marks a param with no default: the request must give it
REQUIRED = object()


@dataclass(frozen=True)
class Option:
    """One choice of an enum param: the value sent back, the label shown, and what a person reads
    of it before choosing it, such as the clause of a standard it is from."""

    value: str | int | float
    label: str
    help: str = ''
    #: what the choice assumes, what it needs and when to use it, for the few where a person
    #: compares the choices in a table before taking one
    compared: tuple[str, str, str] | None = None

    def to_json(self) -> dict[str, Any]:
        """The option as the descriptor's `options` list carries it; `help` where it has any."""
        return {'value': self.value, 'label': self.label,
                **({'help': self.help} if self.help else {}),
                **(dict(zip(('assumes', 'needs', 'use_when'), self.compared, strict=True))
                   if self.compared else {})}


@dataclass(frozen=True)
class Column:
    """One value of a line of a `multiline` text: its title, the unit a bare number is in, and
    whether it may be left blank."""

    label: str
    unit: str | None = None
    optional: bool = False

    def to_json(self) -> dict[str, Any]:
        """The column as the descriptor's `columns` list carries it."""
        return {'label': self.label, **({'unit': self.unit} if self.unit else {}),
                **({'optional': True} if self.optional else {})}


#: the units of a param that a count of samples is worked out from, and the most one with no limit
#: of its own takes: over any time there is, and small enough that a rate times a time is still a
#: number. What such a size takes in memory is refused where it is worked out. A frequency that
#: is no rate is left to the operation, which says what band it is outside
_SIZES = ('s', 'samples')
MOST_OF_A_SIZE = 1e15


@dataclass(frozen=True)
class Param:
    """One input of an operation's panel."""

    name: str
    label: str
    type: ParamType
    default: Any = REQUIRED
    unit: str | None = None
    min: float | None = None
    max: float | None = None
    step: float | None = None
    options: Sequence[Option] = ()
    #: an enum whose options are the open project's objects of some kinds
    #: ('objects:psd' or 'objects:psd|frf', by `projects.kind_of`), or
    #: the objects a core verb applies to ('verb:integrate', by
    #: `Project.verbs`, the table the verbs themselves are offered by)
    options_from: str | None = None
    #: set from the result's view rather than the panel, which does not
    #: show it (a waterfall's quantity, chosen among the groups it drew)
    in_view: bool = False
    #: an `objects:` param with default '' is optional: '' names no object,
    #: the shell offers it as "(none)", and the operation runs without one
    #: (`optional`)
    #: the setting of the object the operation's `source` param names that
    #: the param opens on, as '<group>.<field>' in the summary's
    #: `settings` ('averaging.frame_length'); the default when the object
    #: has none
    setting: str | None = None
    #: a length, or a text of them ('0, 0, 0.1', '3: 0.01'), typed in the connection's display
    #: system: the service takes it to meters before the operation runs. `unit` here, and '[m]'
    #: in the label, is what the operation computes in; `to_json` says the system's unit there
    length: bool = False
    #: a number of this dimension ('force/length' for a stiffness) typed in the connection's
    #: display system: the service takes it to SI before the operation runs. `to_json` says the
    #: system's unit for `unit`, and the unit here, SI, for the default (`default_unit`): left
    #: out, the param is that default whatever the connection displays
    quantity: str | None = None
    #: the unit a bare number or a text of them is read in, in words, where `unit`, `length`
    #: and `quantity` do not say it (`typed_units.reads`); how else a text with one of these is typed
    reads: str | None = None
    #: a request the panel asks for this field's value, with the form's values, when the
    #: button beside it is pressed (Mesh's element size, detected for the parts and the
    #: element type chosen): `{'value'}` comes back, in the display units
    suggest: str | None = None
    #: shown only while another param holds a value, as (its name, the value, any other
    #: value it is shown with): one of two ways to say a thing, the other's field out of
    #: sight (Solve Modes asks for a number of modes or a highest frequency, not both), or
    #: a setting some of the choices do not read (a low-pass filter has no low edge)
    shown_with: tuple[Any, ...] | None = None
    #: shown only while another param, by its name, holds something: what it says is of that
    shown_when_given: str = ''
    #: when a param whose default is blank must be given all the same, in words: what follows
    #: "Needed when", said beside the field before a run is refused for it
    required_when: str = ''
    #: an object param that takes only what an environment lists as issued
    issued: bool = False
    #: for an `issued` param, where what is issued of each other kind goes, as (what lists those,
    #: like `options_from`; a sentence): with nothing here to pick, the one that lists some is said
    issued_elsewhere: Sequence[tuple[str, str]] = ()
    #: the kinds of event it is asked for; empty: every kind. A form for another kind leaves it out
    event_kinds: Sequence[str] = ()
    #: a text of one thing a line, which the panel gives a field of several lines
    multiline: bool = False
    #: what a line of a `multiline` text holds, for a panel that asks for it in columns:
    #: 'name_value' is 'Name: value' to a line; 'json_object' is names and values that are
    #: sent as one JSON object
    structured: str | None = None
    #: for a `multiline` text whose line holds several values apart by semicolons: what each is,
    #: so that a panel asks for a line as a row of fields. The text sent is the same
    columns: Sequence[Column] = ()
    #: a list to pick the value from, '<param>.<key>': `key` of the summary of the object the
    #: param `<param>` names ('series.tests'). What is typed is still taken
    picks: str | None = None
    #: a list to add values from, written as `picks` is, for a text that holds several: one to a
    #: line where it is `multiline`, else with commas. What is typed is still taken
    offers: str | None = None
    #: another name a request may send it under: a screen that settles a finding sends who and why
    #: by one pair of names, whichever operation settles it
    also: str = ''
    #: what to do with an object that is not one of the choices, as a sentence: the end of the refusal
    not_taken: str = ''
    #: a text that names a file or folder on the service's machine, or several: an agent may name
    #: them only inside the data folder (`agent_paths`). Every such param says so, and no other is
    #: held to it for its name. It changes nothing a client is sent
    path: bool = False

    def __post_init__(self) -> None:
        source = self.options_from
        if source is not None and not (
                source.startswith('objects:') and all(self.kinds)
                or source.startswith('verb:') and self.verb):
            raise ValueError(f'options_from {source!r} is '
                             '"objects:<kind>|<kind>" or "verb:<verb>"')

    @property
    def optional(self) -> bool:
        """Whether this is an object param that may name none ('')."""
        return bool(self.options_from) and self.default == ''

    @property
    def blank_ok(self) -> bool:
        """Whether this is a number that may be left blank: the operation is told nothing (None),
        not to be told apart in a descriptor from a needed one, which has no default either."""
        return self.type in ('number', 'integer') and self.default is None

    def unasked(self, kind: str | None, value: Any) -> bool:
        """Whether no form of this kind of event asks for it, and the value is what a step records
        where nobody was asked. One that was given another value was set, and is listed."""
        return bool(kind and self.event_kinds and kind not in self.event_kinds
                    and value == self.default)

    @property
    def kinds(self) -> tuple[str, ...]:
        """The object kinds an `objects:` param takes; empty for any other."""
        source = self.options_from or ''
        return (tuple(source.removeprefix('objects:').split('|'))
                if source.startswith('objects:') else ())

    @property
    def verb(self) -> str:
        """The core verb a `verb:` param's objects must take; '' for any
        other."""
        source = self.options_from or ''
        return source.removeprefix('verb:') if source.startswith('verb:') else ''

    @property
    def called(self) -> str:
        """The field's name as a sentence says it: its label without what it says of a blank."""
        return self.label.split(',')[0].split(' (')[0]

    @property
    def dimension(self) -> str | None:
        """What a number typed in the connection's display system is of; None for any other."""
        return 'length' if self.length else self.quantity

    def to_json(self, system: str | None = None) -> dict[str, Any]:
        """The param as the schema's descriptor writes it, its unit the one a bare number is
        read in: the display `system`'s (the one a connection starts in) where it is typed in
        that. Fields left unset are omitted rather than sent as null, and so is a required
        param's default."""
        unit, label = self.unit, self.label
        if self.dimension is not None:
            from hertzforge.units import DEFAULT_SYSTEM, as_read

            shown = as_read(system or DEFAULT_SYSTEM.name).label_text(self.dimension)
            unit = None if unit is None else shown
            label = label.replace('[m]', f'[{shown}]')
        out: dict[str, Any] = {'name': self.name, 'label': label, 'type': self.type}
        if unit is not None:
            out['unit'] = unit
        if self.default is not REQUIRED and self.default is not None:
            out['default'] = self.default
            if self.quantity is not None:
                out['default_unit'] = self.unit
        for key in ('min', 'max', 'step'):
            value = getattr(self, key)
            if value is not None:
                out[key] = value
        if self.options:
            out['options'] = [option.to_json() for option in self.options]
        if self.options_from is not None:
            out['options_from'] = self.options_from
        if self.in_view:
            out['in_view'] = True
        if self.setting is not None:
            out['setting'] = self.setting
        if self.length:
            out['length'] = True
        if self.quantity is not None:
            out['quantity'] = self.quantity
        from .typed_units import reads

        if said := reads(self):
            out['reads'] = said
        if self.suggest is not None:
            out['suggest'] = self.suggest
        if self.shown_with is not None:
            out['shown_with'] = list(self.shown_with)
        if self.shown_when_given:
            out['shown_when_given'] = self.shown_when_given
        if self.blank_ok:
            out['blank_ok'] = True
        if self.required_when:
            out['required_when'] = self.required_when
        if self.issued:
            out['issued'] = True
        if self.issued_elsewhere:
            out['issued_elsewhere'] = [{'options_from': source, 'says': says}
                                       for source, says in self.issued_elsewhere]
        if self.event_kinds:
            out['event_kinds'] = list(self.event_kinds)
        if self.multiline or self.structured is not None:
            out['multiline'] = True
        if self.structured is not None:
            out['structured'] = self.structured
        if self.columns:
            out['columns'] = [column.to_json() for column in self.columns]
        if self.picks is not None:
            out['picks'] = self.picks
        if self.offers is not None:
            out['offers'] = self.offers
        return out

    def check(self, value: Any, choices: Sequence[Any] | None, called: str = '') -> Any:
        """`value` as this param's type, or a bad_request naming why not.
        `choices` are the allowed values of an `options_from` enum; `called` is what the refusal
        calls the param, its name and label when not said."""
        what = called or f'param "{self.name}" ({self.label})'
        if self.type in ('number', 'integer'):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise bad_request(f'{what} must be a number, not '
                                  f'{json_type(value)}')
            try:
                finite = math.isfinite(value)
            except OverflowError:           # a whole number of more digits than a float holds
                raise bad_request(f'{what} is too large: type a number below 1e308') from None
            if not finite:
                raise bad_request(f'{what} must be finite, not {value}')
            if self.type == 'integer':
                if float(value) != int(value):
                    raise bad_request(f'{what} must be a whole number, not '
                                      f'{value}')
                value = int(value)
            else:
                value = float(value)
            # held against the number typed, whatever the display unit it is in
            unit = _unit(self.unit) if self.dimension is None else ''
            if self.min is not None and value < self.min:
                raise bad_request(f'{what} is {value}; the least it takes is '
                                  f'{self.min:g}{unit}')
            if self.max is None and abs(value) > MOST_OF_A_SIZE and (
                    self.unit in _SIZES or self.unit == 'Hz' and 'rate' in self.name):
                raise bad_request(f'{what} is {value:.4g}; the most it takes is '
                                  f'{MOST_OF_A_SIZE:g}{unit}')
            if self.max is not None and value > self.max:
                raise bad_request(f'{what} is {value}; the most it takes is '
                                  f'{self.max:g}{unit}')
            return value
        if self.type == 'boolean':
            # a row of the action table fills its params as text: a boolean as 'true' or 'false'
            if value in ('true', 'false'):
                value = value == 'true'
            if not isinstance(value, bool):
                raise bad_request(f'{what} must be true or false, not '
                                  f'{json_type(value)}')
            return value
        if self.type == 'string':
            if not isinstance(value, str):
                raise bad_request(f'{what} must be a string, not '
                                  f'{json_type(value)}')
            return value
        allowed = (list(choices) if self.options_from is not None
                   else [option.value for option in self.options])
        if self.optional and value == '':
            return value
        if value not in allowed:
            reads, why = (), ''
            if self.verb:
                from .action_table import VERB_WHEN

                reads, why = VERB_WHEN.get(self.verb, ((), ''))
                why = f'. {why}' if why else ''
            why += f'. {self.not_taken}' if self.not_taken else ''
            if not allowed:
                raise bad_request(f'{what} is {value!r}, which is not one of the choices: '
                                  'the project has nothing it takes' + (
                                      f' ({" or ".join(takes).replace("_", " ")})'
                                      if (takes := self.kinds or reads) else '') + why)
            shown = ', '.join(repr(a) for a in allowed[:12])
            more = ', ...' if len(allowed) > 12 else ''
            raise bad_request(f'{what} is {value!r}, which is not one of the '
                              f'choices: {shown}{more}{why}')
        return value


def _unit(unit: str | None) -> str:
    return f' {unit}' if unit else ''


def json_type(value: Any) -> str:
    """How a JSON value's type reads in an error message."""
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'a boolean'
    if isinstance(value, (int, float)):
        return f'the number {value}'
    if isinstance(value, str):
        return f'the string {value!r}'
    if isinstance(value, list):
        return 'a list'
    if isinstance(value, dict):
        return 'an object'
    return type(value).__name__


class Resolved(dict):
    """An operation's params ready to run, by name, and which of them the request sent
    (`given`). The rest are what the operation takes when it is told nothing, and a request that
    sends a param its default's own value has still chosen it (`ops_environment.chosen_by`)."""

    def __init__(self, values: Mapping[str, Any], given: Collection[str] = ()) -> None:
        super().__init__(values)
        self.given: frozenset[str] = frozenset(given)

    def with_values(self, values: Mapping[str, Any]) -> Resolved:
        """Other values of the same request's params, the same of them sent."""
        return Resolved(values, self.given)

    def unsent(self, name: str, value: Any = '') -> Resolved:
        """The same with one param the operation filled in, which whoever asked did not choose."""
        return Resolved({**self, name: value}, self.given - {name})

    def unsent_all(self, names: Collection[str]) -> Resolved:
        """The same with several params whoever asked did not choose, as they stand."""
        return Resolved(self, self.given - set(names))


@dataclass(frozen=True)
class Operation:
    """An operation's descriptor, plus the function that runs it.

    `run(project, params)` receives the connection's `Project` and the
    resolved params and returns the result's list of views.
    """

    id: str
    title: str
    workspace: Workspace
    summary: str
    params: Sequence[Param]
    outputs: Sequence[ViewKind]
    run: Callable[[Any, dict[str, Any]], list[dict[str, Any]]] = field(
        repr=False, compare=False)
    #: a project operation that changes an object in place (marks shocks
    #: on a history), so the project has unsaved changes even when no
    #: object was added or removed
    edits: bool = False
    #: for an operation that answers with a view until told to go ahead: whether these params
    #: change anything, so looking at the view leaves the project unmodified
    edits_when: Callable[[dict[str, Any]], bool] | None = field(default=None, repr=False,
                                                                compare=False)
    #: offered in every analysis module, not only its own: an act any
    #: study needs (Plot Records, Export, a table's cell edit)
    everywhere: bool = False
    #: the form can show this while it is typed: `op.run` with `preview` runs it on
    #: copies of the objects it takes, so nothing in the project changes
    previews: bool = False
    #: with `previews`: its preview changes nothing in the project (it edits only when
    #: `edits_when` says so, which a preview never asks), so the preview runs on the project
    #: itself. A copy of a long time history for every change typed would take seconds
    previews_in_place: bool = False
    #: with `previews`: puts on the copy, given (project, copy, params), what the operation
    #: reads beside the objects its params pick: the sources an object was made from, and
    #: those named on the lines of a text
    preview_reads: Callable[[Any, Any, dict[str, Any]], None] | None = field(
        default=None, repr=False, compare=False)
    #: the boolean param that says go ahead, for an operation that shows what it would do
    #: until told to (Mesh Solids, Merge Coincident Nodes): the form does not ask it, and sets
    #: it false for its Preview button and true for Apply (Brandon, 2026-11-11)
    commits: str | None = None
    #: for an operation that `commits`: the form runs its preview as soon as it opens and has
    #: no Preview button, only Apply, when the preview is quick and asks nothing (Fit Sensors)
    opens_previewed: bool = False
    #: its readings and refusals say lengths in words, '0.2 m', which go to the display system
    says_lengths: bool = False
    #: for an operation that can take minutes on a long record or a large matrix: what costs
    #: less, in a sentence, and the params with the values that ask for it, if any do
    cheaper: tuple[str, Mapping[str, Any]] | None = field(default=None, compare=False)

    def to_json(self, system: str | None = None) -> dict[str, Any]:
        """The descriptor `catalog.list` sends for this operation, its units
        those of the display `system`; `run` stays behind."""
        out = {'id': self.id, 'title': self.title,
               'workspace': self.workspace, 'summary': self.summary,
               'params': [param.to_json(system) for param in self.params],
               'outputs': list(self.outputs)}
        out['modules'] = list(modules_of(self))
        if self.previews:
            out['previews'] = True
        if self.commits:
            out['commits'] = self.commits
        if self.opens_previewed:
            out['opens_previewed'] = True
        if self.cheaper is not None:
            out['cheaper'] = {'said': self.cheaper[0], 'params': dict(self.cheaper[1])}
        return out

    def resolve(self, given: Any, objects: Mapping[str, str] | None = None,
                verbs: Mapping[str, Collection[str]] | None = None
                ) -> Resolved:
        """The params to run with, and which were given: each given value
        checked, each missing one its default. An `options_from` param with no default takes the
        first of its choices: the names in `objects` (name to kind, the
        project's order) of the kinds it takes, or the names in `verbs`
        (name to the verbs that apply to it) its verb applies to. With no `verbs`
        said an object of a kind the verb reads is taken, and the operation
        refuses the ones it cannot use."""
        if not isinstance(given, Mapping):
            raise bad_request(f'op.run "params" must be an object, not '
                              f'{json_type(given)}')
        #: a derivation's forms are read by people who never see a param's name
        in_words = self.workspace == 'specify'
        known = {param.name: param for param in self.params}
        renamed = {param.also: param.name for param in self.params if param.also}
        given = {name if name in known or renamed.get(name, name) in given else
                 renamed.get(name, name): value for name, value in given.items()}
        unknown = sorted(set(given) - set(known))
        if unknown:
            raise bad_request(
                f'{self.title} was sent {count_of(len(unknown), "setting")} it does not have'
                if in_words else
                f'{self.id} has no param named {", ".join(map(repr, unknown))}'
                f'; it takes {", ".join(map(repr, known)) or "none"}',
                {**of_param(*unknown), 'takes': list(known)})
        if verbs is None and any(param.verb for param in self.params):
            from .action_table import VERB_WHEN

            read = {param.verb: VERB_WHEN.get(param.verb, ((), ''))[0] for param in self.params}
            verbs = {name: [verb for verb, kinds in read.items() if kind in kinds]
                     for name, kind in (objects or {}).items()}
        # a step records a number left blank as null, and is run again with what it recorded
        given = {name: value for name, value in given.items()
                 if value is not None or not known[name].blank_ok}
        out = {}
        for param in self.params:
            choices = ([name for name, kind in (objects or {}).items()
                        if kind in param.kinds] if param.kinds
                       else [name for name, applies in (verbs or {}).items()
                             if param.verb in applies] if param.verb
                       else None)
            if param.name in given:
                try:
                    out[param.name] = param.check(
                        given[param.name], choices, param.called if in_words else '')
                except ProtocolError as error:
                    error.detail = {**of_param(param.name), **(error.detail or {})}
                    raise
            elif param.default is not REQUIRED:
                out[param.name] = param.default
            elif choices:
                out[param.name] = choices[0]
            elif param.kinds:
                kinds = ' or '.join(kind.replace('_', ' ') for kind in param.kinds)
                raise refused(f'{self.title} needs a {kinds} ({param.label}), '
                              'and the project has none', detail=of_param(param.name))
            elif param.verb:
                raise refused(f'{self.title} applies to none of the project\'s '
                              f'objects ({param.label})', detail=of_param(param.name))
            else:
                raise bad_request(f'{self.title} needs {param.called}' if in_words else
                                  f'{self.id} needs param "{param.name}" ({param.label})',
                                  of_param(param.name))
        return Resolved(out, given)


#: the channels picked in the tree, sent to an operation that acts on one channel so that
#: it acts on each of them; a form does not ask for it (`parsing.each_picked`)
TREE_PICKS = Param('picked', 'Channels picked in the tree', 'string', default='')
