"""The project: every object in a test, and how the objects are grouped.

The desktop app's window holds the same things a `Project` holds: the
named objects, the object groups, which group is the Basis, the project
type and the active geometry. A project built in the app and one built
in a script are therefore the same, and both save to the same `.hforge`
file. A script uses the app's own verbs (`add`, `link`, `set_basis`,
`rename`, `save`) instead of building dicts and lists by hand.

The functions near the end of this module run a whole workflow in one
call. `random_vibration_report`, for example, reads a Rattlesnake run
and writes an HTML report, and `random_vibration_run` builds the project
that report is made from.
"""

from __future__ import annotations

import base64
import contextlib
import copy
import functools
import inspect
import os
import re
import types
import uuid
import warnings
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any, ClassVar, Literal, NamedTuple

import numpy as np

from .core import made_from as origins_of
from .core import project_details, project_tests
from .core.article_model import ArticleModel
from .core.band_cover import MEAN_SQUARE as _FIELD_BAND_RULE
from .core.calibration import CalibrationCheck
from .core.canonical import text as file_text
from .core.channel_table import ChannelTable
from .core.component import Component, Region
from .core.component_map import ComponentMap
from .core.data import (
    SIM,
    DataArray,
    Frf,
    Psd,
    ShockSpecification,
    Specification,
    Spectrum,
    Srs,
    TimeComparison,
    TimeHistory,
    TransientSpecification,
    _CoherenceBase,
)
from .core.data_index import DataIndex, IndexEntry, Reference, file_state
from .core.data_index import digest as digest_file
from .core.data_index import now as _index_now
from .core.derivation import ROLES, DerivationRecord, about_to_edit, carried_sources
from .core.element_shapes import ElementShapeSet
from .core.element_stress import TOLERANCE_DB, ElementStress, StressComparison
from .core.environment import (
    EXPANDED,
    PREDICTED,
    Environment,
    content_hash,
    marks_of,
    rests_on_expansion,
)
from .core.field_limit import CONFIDENCE as _FIELD_CONFIDENCE
from .core.field_limit import COVERAGE as _FIELD_COVERAGE
from .core.field_limit import MAX_BREAKPOINTS as _FIELD_BREAKPOINTS
from .core.field_limit import OVERSHOOT_DB as _FIELD_OVERSHOOT
from .core.geometry import Geometry, View
from .core.matches import LOWEST_MAC, MatchedModes
from .core.photos import Photos
from .core.prediction import Predictions
from .core.report import Report, is_banded
from .core.run_log_extract import RunLogExtract
from .core.run_record import RunRecord
from .core.shapes import ShapeSet
from .core.shown_name import shown_name
from .core.sine import SineLevelSet, SineSweepSpecification
from .core.tailoring import TailoringPolicy
from .core.test_series import TestSeries
from .core.test_setup import TestSetup
from .core.validate import NotFound
from .core.wording import count_of
from .names import display_name
from .report.features import FeatureSelection
from .units import UNKNOWN

# An object group: the objects declared to belong together, and what the
# group is — 'Basis', or None for every other group. One field says it
# all: 'side' used to ride beside the role saying the same thing in a
# second vocabulary, and was folded in (Brandon, 2026-08-30); a 'FEM'
# role named the comparison pair until 2026-09-02, when it went too —
# a project knows its Basis, and everything else is other (Brandon).
ObjectGroup = dict[str, Any]

# How a test reads: the structure, its photos and instrumentation, the
# measurements in the order they get derived, then what was identified
# from them. The tree shows this order and so does a Project's repr.
#
# Subclasses inherit their parent's place, which is what puts a
# Specification beside the PSD it bounds and a TransientSpecification
# beside the time data — a target reads next to the measurement it is a
# target for, not off in a section of its own.
#
# Srs earns its own entry because it subclasses nothing here. Left out,
# it and ShockSpecification fell off the end and sorted *after* Report,
# so a shock project listed its report above the two things the report
# is about. `test_no_object_type_sorts_after_the_report` is the guard.
#
# The three single-signal spectra come before the two-signal pair: a
# spectrum, a density and a shock spectrum are each derived from one
# record, where an FRF and a coherence need a reference as well.
TYPE_ORDER = (Geometry, Photos, ChannelTable, TimeHistory, TimeComparison, Spectrum, Psd,
              Srs, SineSweepSpecification, SineLevelSet, Frf,
              _CoherenceBase, ShapeSet, ElementShapeSet, ElementStress, StressComparison,
              MatchedModes, Predictions,
              RunLogExtract, RunRecord, TestSetup, Environment, DerivationRecord,
              ArticleModel, TailoringPolicy, TestSeries, Component, Region,
              ComponentMap, Report)


def type_rank(obj: Any) -> int:
    """The position of an object's type in the order the tree lists types."""
    return next((rank for rank, cls in enumerate(TYPE_ORDER)
                 if isinstance(obj, cls)), len(TYPE_ORDER))


def describe(obj: Any) -> str:
    """A few words on what an object holds: its size, not its name.

    A count of zero is left out of the text. An object whose size cannot be
    read has none said, so one of an odd shape never costs the summary of all
    the others.
    """
    try:
        return _size_of(obj)
    except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError):
        return ''


def _size_of(obj: Any) -> str:
    """What `describe` says of an object."""
    if isinstance(obj, Geometry):
        counts = [(obj.num_nodes, 'node'),
                  (len(obj.elem_conn), 'element')]
        if len(obj.cs_id) > 1:
            counts.insert(1, (len(obj.cs_id), 'coordinate system'))
    elif isinstance(obj, ShapeSet):
        span = (f', {obj.frequency.min():.4g}-{obj.frequency.max():.4g} Hz'
                if obj.num_shapes else '')
        note = (' — unscaled: no drive point measured, modal masses '
                'are not physical'
                if getattr(obj, 'unscaled', False) else '')
        return f'{obj.num_shapes} modes{span}{note}'
    elif isinstance(obj, ElementShapeSet):
        counts = [(obj.num_shapes, 'mode'), (len(obj.elements), 'element'),
                  (obj.num_points, 'stress point')]
    elif isinstance(obj, (ElementStress, StressComparison)):
        return obj.describe()
    elif isinstance(obj, SineLevelSet):
        return (f'{len(obj.levels)} tone{"s" * (len(obj.levels) != 1)}, '
                f'{len(obj.response_dof)} channel'
                f'{"s" * (len(obj.response_dof) != 1)}')
    elif isinstance(obj, SineSweepSpecification):
        at = [value for tone in obj.tones if len(tone.frequency)
              for value in (tone.frequency.min(), tone.frequency.max())]
        span = f'{min(at):.4g}-{max(at):.4g} Hz, ' if at else ''
        return (f'{len(obj.tones)} tone{"s" * (len(obj.tones) != 1)}, '
                f'{span}{len(obj.response_dof)} control '
                f'channel{"s" * (len(obj.response_dof) != 1)}')
    elif isinstance(obj, TimeComparison):
        counts = [(len(obj.pairs), 'pair'), (len(obj.abscissa), 'sample')]
    elif isinstance(obj, DataArray):
        counts = [(obj.num_records, 'record'), (len(obj.abscissa), 'sample')]
    elif isinstance(obj, ChannelTable):
        counts = [(obj.num_channels, 'channel')]
    elif isinstance(obj, Photos):
        counts = [(obj.num_photos, 'photo')]
    elif isinstance(obj, MatchedModes):
        return (f'{obj.num_matches} matched pairs, '
                f'{obj.first} against {obj.second}')
    elif isinstance(obj, Predictions):
        counts = [(len(obj), 'channel')]
    elif isinstance(obj, RunLogExtract):
        count = len(obj.entries)
        return (f'test {obj.test}, {obj.kind}, {count} '
                f'entr{"y" if count == 1 else "ies"} to log entry #{obj.upto}')
    elif isinstance(obj, (RunRecord, TestSetup, Environment, DerivationRecord, ArticleModel,
                          TailoringPolicy, TestSeries, Component, Region, ComponentMap)):
        return obj.describe()
    elif isinstance(obj, Report):
        counts = [(obj.num_blocks, 'block')]
    else:
        return ''
    return ', '.join(f'{n} {word}{"s" * (n != 1)}'
                     for n, word in counts if n)


def holds(objects: Mapping[str, Any]) -> str:
    """What a file held, in words, from the objects read out of it: for
    each, its kind and size (`describe`), and for records the channels
    they span and a time history's sample rate. The data index prints
    this as the file's holdings, so a reader can ask for the file that
    holds a channel.
    """
    parts = []
    for obj in objects.values():
        words = [describe(obj)] if describe(obj) else []
        if isinstance(obj, DataArray) and obj.num_records:
            # the DOF each record measures, which is what a reader asks
            # for a file by (the quantity at a DOF is in the kind)
            dofs = list(dict.fromkeys(str(dof) for dof in obj.response_dof))
            words.append(f'channel {dofs[0]}' if len(dofs) == 1
                         else f'channels {dofs[0]} to {dofs[-1]}')
            if isinstance(obj, TimeHistory) and len(obj.abscissa) > 1:
                try:
                    words.append(f'{obj.sample_rate:.6g} Hz')
                except ValueError:
                    # no one rate to state; the file is indexed all the
                    # same, since what is in it is not the index's to judge
                    words.append('samples not evenly spaced')
        kind = display_name(type(obj).__name__)
        parts.append(f'{kind}: {", ".join(words)}' if words else kind)
    return '; '.join(parts)


def _imported_name(key: str, obj: Any) -> str:
    """The name an object a reader returned under `key` takes: what it is,
    the way the tree shows it ('frf' and 'Modal_frf' both read 'FRF'),
    and, for a key that says which one it is after a ' - ' (a UNV file's
    trace pair, 'time - 730Z- - ref 1013Z+'), that part kept, so a file's
    measurements are told apart by name rather than by a count."""
    kind = display_name(type(obj).__name__)
    _, dash, which = shown_name(key).partition(' - ')
    return f'{kind} - {which}' if dash and which else kind


def _named_for(path: str | os.PathLike, kind: str, alone: bool, before: bool) -> str:
    """What an object of the file at `path` is called for the file: its name without the suffix
    where the file holds nothing else. One of several is called what it is, which its group, named
    for the file, tells from another file's, with the file's name `before` that where asked."""
    stem = shown_name(os.path.splitext(os.path.basename(str(path)))[0])
    if alone:
        return stem or kind
    return f'{stem} {kind}'.strip() if before else kind


def _single_name(obj: Any) -> str:
    """The name the one object of a file takes: what it is, and for an
    article model the article it is of, so two models are told apart."""
    if isinstance(obj, ArticleModel) and obj.refusal is None:
        design = str(obj.header['identity']['design']['name']).strip()
        if design and '/' not in design:
            return f'{design} Model'
    return display_name(type(obj).__name__)


def holds_of_names(project: Mapping[str, Any], names: Sequence[str]) -> str:
    """`holds` for the objects of `project` called `names`; refuses an
    empty selection, since an index entry has to say what it holds."""
    if not names:
        raise ValueError('say what the file holds: give holds, or the '
                         'objects read from it')
    return holds({name: project[name] for name in names})


def remap_links(object_groups: Iterable[ObjectGroup],
                mapping: dict[str, str],
                roles_taken: Iterable[str] = ()) -> list[ObjectGroup]:
    """Object groups translated through a {old name: new name} mapping.

    When a project is imported into one that already holds objects,
    the names that clash are renamed, and the groups have to be renamed
    with them or the file's grouping is lost. A member missing from the
    mapping is dropped, and a group left with fewer than two members is
    dropped. A role in `roles_taken` stays with the group that already
    has it, because the Basis belongs to the project, not to the file.
    """
    taken, out = set(roles_taken), []
    for group in object_groups or ():
        members = [mapping[name] for name in group.get('members', ())
                   if name in mapping]
        if len(members) < 2:
            continue
        role = group.get('role')
        role = None if role in taken else role
        if role is not None:
            taken.add(role)
        out.append({'members': members, 'role': role,
                    **({'name': group['name']} if group.get('name') else {})})
    return out


class SingleObjectFile(ValueError):
    """A project file's format holding one object, which `Project.open`
    cannot open and `Project.import_file` can read."""


def retarget(obj: Any, mapping: dict[str, str]) -> None:
    """Point an object's references at renamed objects.

    Matched modes name their two shape sets, and a report's blocks name
    the objects they draw from. When one of those objects is renamed,
    the reference has to be changed with it, or the report figure has
    nothing to draw. The object is changed in place. The mapping is applied
    at once: with `X` renamed `X (2)` and `X (2)` renamed `X (3)`, each
    reference takes one step.
    """
    follow = getattr(obj, 'rename_source', None)
    if callable(follow):                            # MatchedModes
        # through names nothing has, so one renamed is not taken for another
        moved = [(old, f'\0{k}', new) for k, (old, new) in enumerate(mapping.items())
                 if old != new]
        for old, between, _new in moved:
            follow(old, between)
        for _old, between, new in moved:
            follow(between, new)
    # the type, not the attribute: a Geometry grew a `blocks` of its own
    # (its element groups, now `groups`), and duck-typing walked those instead — a
    # rename then died inside a Qt signal, where the traceback goes
    # nowhere and the rename simply does not happen
    if isinstance(obj, Report):
        for block in obj.blocks:
            for key in ('source', 'geometry', 'dofs_source', 'dofs_geometry', 'shapes',
                        'measured', 'floor', 'specification'):
                if block.get(key) in mapping:
                    block[key] = mapping[block[key]]
            if block.get('mode') != 'derived':
                continue
            # what a limit was taken from, and the content each was read with
            # (`report.derivation_figures.lines_block`)
            block['holds'] = {mapping.get(name, name): held
                              for name, held in (block.get('holds') or {}).items()}
            for panel in block.get('panels') or ():
                for pair in (*(panel.get('sources') or ()), panel.get('limit') or ()):
                    if pair and pair[0] in mapping:
                        pair[0] = mapping[pair[0]]


#: what a derivation issues: a requirement of any kind
_ISSUED_KINDS = (Specification, ShockSpecification, TransientSpecification,
                 SineSweepSpecification)

#: the recipe params that name other objects, by verb
_PARAMS_NAMING: dict[str, tuple[str, ...]] = {
    'transform': ('shapes',), 'expand': ('shapes',),
    'compute_modal_responses': ('shapes',),
    'extract_sine': ('specification',),
    'derive_specification': ('sources', 'weight', 'adder_db'),
    # shock operations of the Specify workspace (`service.ops_specify_shock`)
    'limit_shocks': ('sources', 'tables'), 'shape_shock': ('limit',),
    # swept sine (`service.ops_specify_sine`)
    'limit_sines': ('sources',), 'notch_sine': ('function',),
    'compare_time_histories': ('sources', 'pairs'),
    'plan_instrumentation': ('geometry',), 'transform_responses': ('table',),
    'element_shapes': ('geometry',), 'compute_element_stress': ('response',),
    'compare_element_stresses': ('field',)}


def _renamed(value: Any, mapping: Mapping[str, str]) -> Any:
    """A recipe's name, or a list of names and (name, record) pairs,
    with renamed objects' new names."""
    if isinstance(value, str):
        return mapping.get(value, value)
    if isinstance(value, (list, tuple)):
        return [_renamed(each, mapping) for each in value]
    return value


def _names_read(verb: str, params: Mapping[str, Any]) -> list[str]:
    """The objects a recipe's params name whose values are in its result."""
    def names(value: Any) -> list[str]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, (list, tuple)):
            return [name for each in value for name in names(each)]
        return []

    # a sweep specification says where the tones are looked for; the
    # levels found are the recording's own, so its label is not theirs
    found = [name for key in _PARAMS_NAMING.get(verb, ()) if key != 'specification'
             for name in names(params.get(key))]
    draft = params.get('draft')
    return found + (names(draft.get('sources')) if isinstance(draft, dict) else [])


def _detects_frames(history: Any) -> bool:
    """Whether a history's frames are found by the detector before a spectrum
    is read from it: one capture with no averaging set. Unset, it would be the
    whole record as one frame under a rectangle, a periodogram with two
    degrees of freedom at every line. Several captures are already their
    averages, and a target is read whole."""
    return (history.averaging is None
            and not isinstance(history, TransientSpecification)
            and max(history.records_per_channel.values(), default=0) <= 1)


def retarget_record(record: dict[str, Any], mapping: Mapping[str, str]) -> None:
    """Point a provenance record at renamed objects, in place."""
    if record.get('source') in mapping:
        record['source'] = mapping[record['source']]
    params = record.get('params') or {}
    for key in _PARAMS_NAMING.get(record.get('verb'), ()):
        if key in params:
            params[key] = _renamed(params[key], mapping)
    draft = params.get('draft')
    if isinstance(draft, dict) and draft.get('sources'):
        draft['sources'] = _renamed(draft['sources'], mapping)


# What each kind of object is called when it is reached by type
# rather than by name: (singular, plural, class). The singular gives
# you the one there is and says so when there are several; the plural
# is always a list. Both complete on tab.
KINDS: tuple[tuple[str, str, type], ...] = (
    ('geometry', 'geometries', Geometry),
    ('photos', 'photo_sets', Photos),
    ('channel_table', 'channel_tables', ChannelTable),
    ('time_history', 'time_histories', TimeHistory),
    ('transient_specification', 'transient_specifications',
     TransientSpecification),
    ('time_comparison', 'time_comparisons', TimeComparison),
    ('spectrum', 'spectra', Spectrum),
    ('specification', 'specifications', Specification),
    ('psd', 'psds', Psd),
    ('srs', 'srs_sets', Srs),
    ('shock_specification', 'shock_specifications', ShockSpecification),
    ('sine_sweep_specification', 'sine_sweep_specifications',
     SineSweepSpecification),
    ('sine_levels', 'sine_level_sets', SineLevelSet),
    ('frf', 'frfs', Frf),
    ('coherence', 'coherences', _CoherenceBase),
    ('shapes', 'shape_sets', ShapeSet),
    ('element_shapes', 'element_shape_sets', ElementShapeSet),
    ('element_stress', 'element_stresses', ElementStress),
    ('stress_comparison', 'stress_comparisons', StressComparison),
    ('matches', 'match_sets', MatchedModes),
    ('predictions', 'prediction_sets', Predictions),
    ('run_log_extract', 'run_log_extracts', RunLogExtract),
    ('run_record', 'run_records', RunRecord),
    ('test_setup', 'test_setups', TestSetup),
    ('environment', 'environments', Environment),
    ('derivation', 'derivations', DerivationRecord),
    ('article_model', 'article_models', ArticleModel),
    ('tailoring_policy', 'tailoring_policies', TailoringPolicy),
    ('test_series', 'all_test_series', TestSeries),
    ('component', 'components', Component),
    ('region', 'regions', Region),
    ('component_map', 'component_maps', ComponentMap),
    ('report', 'reports', Report),
)

_SINGULAR = {singular: (plural, cls) for singular, plural, cls in KINDS}
_PLURAL = {plural: cls for _singular, plural, cls in KINDS}

# A kind never answers with what a more specific kind would claim — the
# same rule the report's symbolic bindings live by, arrived at the same
# way. A TransientSpecification *is* a TimeHistory, so in a transient
# project `project.time_history` found two and refused, though there is
# exactly one thing anyone asking means; `project.psds` handed back the
# specification alongside the measured PSDs, and every caller filtered
# it back out by hand. The specification kinds have their own names —
# asking for the broad kind means the thing that is *only* that kind.
_NARROWER = {cls: tuple(other for _s, _p, other in KINDS
                        if other is not cls and issubclass(other, cls))
             for _singular, _plural, cls in KINDS}


class Selection:
    """Objects reached by type instead of by name.

        project.geometry            # anywhere in the project
        project.basis.frf           # in the Basis group
        project.basis.psds[0]       # one of several

    A name is whatever an importer or a user called the object, and
    importing a second geometry makes 'Geometry' ambiguous without
    renaming anything. A type does not change, and an editor can
    complete it.

    The singular gives the one object of that kind. When there are
    several it raises AttributeError listing their names, except that
    when exactly one of them is not on octave bands, that one is
    returned. The plural is always a list, so code written for one FRF
    still works when a second one is added. A kind leaves out objects
    of a narrower kind: `time_history` does not return a transient
    specification, and `psds` does not return a specification.
    """

    if TYPE_CHECKING:
        # Declarations, not assignments: they give an editor real
        # completion and real types for names __getattr__ serves at
        # run time. Without them every one of these would be `Any`,
        # and type checking would quietly stop at the dot.
        geometry: Geometry
        geometries: list[Geometry]
        photos: Photos
        photo_sets: list[Photos]
        channel_table: ChannelTable
        channel_tables: list[ChannelTable]
        time_history: TimeHistory
        time_histories: list[TimeHistory]
        transient_specification: TransientSpecification
        transient_specifications: list[TransientSpecification]
        time_comparison: TimeComparison
        time_comparisons: list[TimeComparison]
        shock_specification: ShockSpecification
        shock_specifications: list[ShockSpecification]
        sine_sweep_specification: SineSweepSpecification
        sine_sweep_specifications: list[SineSweepSpecification]
        sine_levels: SineLevelSet
        sine_level_sets: list[SineLevelSet]
        srs: Srs
        srs_sets: list[Srs]
        spectrum: Spectrum
        spectra: list[Spectrum]
        specification: Specification
        specifications: list[Specification]
        psd: Psd
        psds: list[Psd]
        frf: Frf
        frfs: list[Frf]
        coherence: _CoherenceBase
        coherences: list[_CoherenceBase]
        shapes: ShapeSet
        shape_sets: list[ShapeSet]
        element_shapes: ElementShapeSet
        element_shape_sets: list[ElementShapeSet]
        element_stress: ElementStress
        element_stresses: list[ElementStress]
        stress_comparison: StressComparison
        stress_comparisons: list[StressComparison]
        matches: MatchedModes
        match_sets: list[MatchedModes]
        predictions: Predictions
        prediction_sets: list[Predictions]
        run_log_extract: RunLogExtract
        run_log_extracts: list[RunLogExtract]
        run_record: RunRecord
        run_records: list[RunRecord]
        test_setup: TestSetup
        test_setups: list[TestSetup]
        environment: Environment
        environments: list[Environment]
        derivation: DerivationRecord
        derivations: list[DerivationRecord]
        article_model: ArticleModel
        article_models: list[ArticleModel]
        tailoring_policy: TailoringPolicy
        tailoring_policies: list[TailoringPolicy]
        test_series: TestSeries
        all_test_series: list[TestSeries]
        component: Component
        components: list[Component]
        region: Region
        regions: list[Region]
        component_map: ComponentMap
        component_maps: list[ComponentMap]
        report: Report
        reports: list[Report]

    def __init__(self, project: Project, names: Iterable[str] | None = None,
                 label: str = 'project') -> None:
        self._project = project
        # None scopes to the whole project, and keeps doing so as
        # objects arrive: nothing here is a snapshot
        self._scope = None if names is None else list(names)
        self._label = label

    @property
    def names(self) -> list[str]:
        """The names in scope, in the order the tree shows them."""
        order = self._project.ordered_names()
        if self._scope is None:
            return order
        wanted = set(self._scope)
        return [name for name in order if name in wanted]

    @property
    def objects(self) -> list[Any]:
        """The objects in scope, in the order the tree shows them."""
        return [self._project[name] for name in self.names]

    def of_type(self, cls: type) -> list[str]:
        """The names in scope holding objects of this class.

        Objects of a narrower kind are left out: a transient
        specification is not returned for `TimeHistory`.
        """
        narrower = _NARROWER.get(cls, ())
        return [name for name in self.names
                if isinstance(self._project[name], cls)
                and not isinstance(self._project[name], narrower)]

    def __getattr__(self, attribute: str) -> Any:
        # leading underscores are this object's own business, and
        # answering them here would recurse during copy or unpickling
        if attribute.startswith('_'):
            raise AttributeError(attribute)
        if attribute in _PLURAL:
            return [self._project[name]
                    for name in self.of_type(_PLURAL[attribute])]
        if attribute not in _SINGULAR:
            raise AttributeError(
                f'{attribute!r} is not a kind of object; '
                f'{self._label} holds {", ".join(self._kinds()) or "nothing"}')
        plural, cls = _SINGULAR[attribute]
        found = self.of_type(cls)
        if len(found) > 1:
            # a banded flavor answers only to a request that names it:
            # `.specification` beside the same requirement on octave
            # bands is the one on lines, as '@basis:Specification' is
            # in a report (core.report.resolve_binding) — the worked-up
            # random project holds both (2026-09-18)
            plain = [name for name in found
                     if not is_banded(self._project[name])]
            if len(plain) == 1:
                found = plain
        if len(found) == 1:
            return self._project[found[0]]
        if not found:
            raise AttributeError(
                f'no {attribute.replace("_", " ")} in {self._label}')
        listed = ', '.join(repr(name) for name in found)
        raise AttributeError(
            f'{len(found)} in {self._label} — {listed}. Use '
            f'.{plural}[i] to pick one, or the name directly.')

    def _kinds(self) -> list[str]:
        """The singular names that would resolve right now."""
        return [singular for singular, _plural, cls in KINDS
                if self.of_type(cls)]

    def __dir__(self) -> list[str]:
        # completion shows what this project actually holds, not every
        # kind hertzforge knows about
        present = {singular: plural for singular, plural, cls in KINDS
                   if self.of_type(cls)}
        return sorted({*super().__dir__(), *present, *present.values()})

    def __bool__(self) -> bool:
        return bool(self.names)

    def __len__(self) -> int:
        return len(self.names)

    def __iter__(self) -> Iterator[Any]:
        return iter(self.objects)

    def __contains__(self, item: Any) -> bool:
        return item in self.names or any(obj is item for obj in self.objects)

    def __repr__(self) -> str:
        if not self.names:
            return f'<{self._label}: empty>'
        width = max(len(name) for name in self.names)
        lines = [f'{self._label}:']
        for name in self.names:
            obj = self._project[name]
            lines.append(f'  {name:<{width}}  {type(obj).__name__:<13} '
                         f'{describe(obj)}'.rstrip())
        return '\n'.join(lines)


if TYPE_CHECKING:
    from .io.run_convert import HistoryOf


class _RunRead(NamedTuple):
    """What a run folder gave (`Project.add_run`): the file it was read from, its converted one or
    its `run.json`; the project read; the streams whose histories were left, as a run lists them;
    what tells each history the run has, by its name; and whether histories came in that take
    more than are brought in unasked."""

    path: str
    project: Project
    left: list[dict[str, Any]]
    histories: dict[str, HistoryOf]
    whole: bool = False


class Project(dict):
    """Every object in one test, by name, and how the objects are grouped.

    A Project is a dict from name to object, so `project['FRF']`,
    `list(project)` and `project.items()` give what the tree shows.

    The analysis service holds one of these for each open project, and
    the interface's actions call the verbs below. A project built in the app and one
    built in a script are the same object, and each opens in the other.

    Objects are usually reached by type rather than by name, as in
    `project.geometry`, `project.basis.frf` or `project.other.shapes`.
    The singular gives the one object of that kind and raises an error
    when several qualify; the plural is always a list.

    Attributes:
        object_groups: The groups objects have been linked into, each
            `{'members': [...], 'role': 'Basis' | None}` with an
            optional 'name'. Objects are grouped only by `link`, never
            by matching their names.
        project_type: The kind of test: 'Modal Test', 'Random
            Vibration', 'Transient', 'Shock', 'Sine Sweep', 'Random and
            Sine' or 'System ID'. It sets the report template and the
            empty slots the tree shows.
        active_geometry: The name of the geometry data is drawn on when
            nothing else is named.
        name: The project's name, used as the title of a saved `.hforge`
            and of a rendered report.
        details: The test article, the operator and the notes, each only
            where one was given (`set_details`).
        tests: The tests the project holds, each with its setup, its channel
            table and its runs in time order (`new_test`, `add_run`).
    """

    if TYPE_CHECKING:
        # the same declarations Selection carries, so `project.frf`
        # completes and types at the top level too
        geometry: Geometry
        geometries: list[Geometry]
        photos: Photos
        photo_sets: list[Photos]
        channel_table: ChannelTable
        channel_tables: list[ChannelTable]
        time_history: TimeHistory
        time_histories: list[TimeHistory]
        transient_specification: TransientSpecification
        transient_specifications: list[TransientSpecification]
        time_comparison: TimeComparison
        time_comparisons: list[TimeComparison]
        shock_specification: ShockSpecification
        shock_specifications: list[ShockSpecification]
        sine_sweep_specification: SineSweepSpecification
        sine_sweep_specifications: list[SineSweepSpecification]
        sine_levels: SineLevelSet
        sine_level_sets: list[SineLevelSet]
        srs: Srs
        srs_sets: list[Srs]
        spectrum: Spectrum
        spectra: list[Spectrum]
        specification: Specification
        specifications: list[Specification]
        psd: Psd
        psds: list[Psd]
        frf: Frf
        frfs: list[Frf]
        coherence: _CoherenceBase
        coherences: list[_CoherenceBase]
        shapes: ShapeSet
        shape_sets: list[ShapeSet]
        element_shapes: ElementShapeSet
        element_shape_sets: list[ElementShapeSet]
        element_stress: ElementStress
        element_stresses: list[ElementStress]
        stress_comparison: StressComparison
        stress_comparisons: list[StressComparison]
        matches: MatchedModes
        match_sets: list[MatchedModes]
        predictions: Predictions
        prediction_sets: list[Predictions]
        run_log_extract: RunLogExtract
        run_log_extracts: list[RunLogExtract]
        run_record: RunRecord
        run_records: list[RunRecord]
        test_setup: TestSetup
        test_setups: list[TestSetup]
        environment: Environment
        environments: list[Environment]
        derivation: DerivationRecord
        derivations: list[DerivationRecord]
        article_model: ArticleModel
        article_models: list[ArticleModel]
        tailoring_policy: TailoringPolicy
        tailoring_policies: list[TailoringPolicy]
        test_series: TestSeries
        all_test_series: list[TestSeries]
        component: Component
        components: list[Component]
        region: Region
        regions: list[Region]
        component_map: ComponentMap
        component_maps: list[ComponentMap]
        report: Report
        reports: list[Report]

    def __init__(self, name: str = 'Project',
                 objects: dict[str, Any] | None = None,
                 active_geometry: str | None = None,
                 project_type: str | None = None,
                 object_groups: Iterable[ObjectGroup] | None = None,
                 provenance: dict[str, dict[str, Any]] | None = None,
                 data_index: DataIndex | Iterable[Mapping[str, Any]]
                 | None = None,
                 projections: Iterable[Mapping[str, Any]] | None = None,
                 made_from: Mapping[str, list[dict[str, Any]]] | None = None,
                 details: Mapping[str, Any] | None = None,
                 tests: Iterable[Mapping[str, Any]] | None = None
                 ) -> None:
        super().__init__(objects or {})
        self.name: str = str(name)
        self.active_geometry: str | None = active_geometry
        self.project_type: str | None = project_type
        # [{'members': [...], 'role': 'Basis' | None}] — a loaded file
        # may still carry a 'side' key from before the two vocabularies
        # merged, or a 'FEM' role from before that role was retired;
        # both read as the Basis where they meant it and as nothing
        # otherwise, and are never stored again
        # ... and, since 2026-09-30, an optional 'name': what the group
        # is called, which an ESCDF activity needs and a tree can show
        self.object_groups: list[dict[str, Any]] = [
            {'members': list(group['members']),
             'role': 'Basis' if (group.get('role') == 'Basis'
                                 or group.get('side') == 'experimental'
                                 and not group.get('role')) else None,
             **({'name': str(group['name'])} if group.get('name') else {})}
            for group in (object_groups or [])]
        #: what the last Work Up could not compute, (slot, why)
        self.last_work_up_skipped: list[tuple[str, str]] = []
        self.last_work_up_refreshed: list[str] = []
        #: the roles the last link moved, (history, channel, was, now)
        #: — a front end says so rather than letting FRFs move silently
        self.last_role_changes: list = []
        #: how each derived object was computed — {name: {'verb',
        #: 'source', 'params', 'state'}} with 'state' the fingerprint
        #: of the analysis settings read at compute time. Staleness is
        #: the recorded state disagreeing with the source's current
        #: one; a mismatch is exactly the recompute the refresh badge
        #: offers (Brandon, 2026-08-23: explicit, never automatic —
        #: a report must not rewrite itself).
        self.provenance: dict[str, dict[str, Any]] = dict(provenance or {})
        #: the products of derivations that each object outside them was made from, by which it
        #: is stale when they are (`core.made_from`)
        self.made_from: dict[str, list[dict[str, Any]]] = copy.deepcopy(dict(made_from or {}))
        #: each solved set's residual flexibility columns, by force DOF, with the digest of
        #: the set and the geometry they were computed from: {set: (digest, {dof: column})}.
        #: Not saved; a column is computed again in the next session when it is asked for
        self._residuals: dict[str, tuple[str, dict[str, np.ndarray]]] = {}
        #: how the DOFs of each pair of shape sets on two geometries (or a shape set and a
        #: geometry it is not on) are mapped onto each other, set by DOF Mapping and read by
        #: every comparison of the pair, Reduce and Expand (`set_projection`): {(a, b):
        #: {'source': the set whose nodes are matched to the other's DOFs, 'distance': the
        #: node match distance or None}}, the pair's names sorted. A 'method' a file written
        #: before mappings had none still holds is not read: a mapping is its node pairs,
        #: whatever they are used for
        self.projections: dict[tuple[str, str], dict[str, Any]] = {
            tuple(sorted((str(held['first']), str(held['second'])))): {
                'source': str(held['source']),
                'distance': None if held.get('distance') is None else float(held['distance'])}
            for held in (projections or [])}
        #: every file the project rests on, by name, size and SHA-256:
        #: each file imported, and each document attached (`index_file`).
        #: One index, whatever adds to it; saved in the `.hforge`, and
        #: printed by the report feature `data_index`
        self.data_index: DataIndex = (
            data_index if isinstance(data_index, DataIndex)
            else DataIndex.from_records(data_index))
        #: the file this project was last opened from or saved to, or
        #: None: where a check of the data index looks for moved files,
        #: and the file whose checksum the report states
        self.file: str | None = None
        #: objects held by reference to another `.hforge` file rather
        #: than copied into this one, by name (`hold_by_reference`): a
        #: run imported from its own file is read from there, and a
        #: save writes where it is instead of a second copy
        self.references: dict[str, Reference] = {}
        #: references that did not resolve when the project was opened,
        #: by name: the file was not found, or has changed. The object
        #: is not in the project; a save keeps its reference as it was,
        #: and `remove` drops it
        self.unresolved: dict[str, Reference] = {}
        #: each referenced object's fingerprint when it was read
        #: (`io.native.fingerprint`), which a save compares to tell an
        #: object still the one in its file from one edited since
        self._reference_prints: dict[str, str] = {}
        #: each file this project was opened from or saved to, as it was
        #: then (`io.atomic.Held`), by its real path: a save over one that
        #: is no longer that is refused
        self._known_files: dict[str, Any] = {}
        #: the saves refused for that, until one is made
        self._changed_files: dict[str, Any] = {}
        #: what the last open or save found beside the file, in words
        self.file_notes: list[str] = []
        #: the unit system the project was shown in when it was last saved, by name (`shown_in`);
        #: None when not known. The values are SI whatever it says
        self.display_units: str | None = None
        #: the test article, the operator and the notes, by the names `core.project_details`
        #: gives them, each only where a person said it (`set_details`). One a later build
        #: wrote in the file is kept with them
        self.details: dict[str, Any] = {name: value for name, value in dict(details or {}).items()
                                        if value and name != project_details.ID}
        #: which project this is, by an id its file keeps with the details: a save, another name and
        #: a copy of the file are the same project. None where nothing has given it one; the
        #: analysis service does, to each project it makes or opens
        self.identity: str | None = project_details.id_in(details)
        #: the tests as they are kept (`core.project_tests`): what `tests` reads
        self._tests: list[dict[str, Any]] = project_tests.held(tests)
        #: what each file was agreed not to hold (`left_out_of`), by path: not asked twice
        self.agreed_left_out: dict[str, list[str]] = {}
        #: this sitting's acts, each a runnable line of Python — what
        #: the console shows and `session_script` exports (Brandon,
        #: 2026-08-30). In memory only, and deliberately so: the
        #: journal is a record of *this session*, where the `.hforge`
        #: file's provenance records tell the durable story. Guarded
        #: by `_journal_depth` so a verb calling other verbs — merge
        #: adds and links, refresh recomputes — records once, as the
        #: line the user could have typed.
        self.journal: list[str] = [
            f'project = hertzforge.Project({str(name)!r})']
        self._journal_depth: int = 0
        #: (what the last settling call was, the line it wrote): a
        #: settling `record_call` of the same call replaces that line
        self._settling: tuple[tuple, str] | None = None

    def __repr__(self) -> str:
        """The project tree, as the GUI shows it.

        Typing the name of a project at a prompt should answer the
        question the tree answers: what is in here, how does it group,
        and how big is each piece.
        """
        head = f'Project: {self.name}'
        if self.project_type:
            head += f'  [{self.project_type}]'
        article = project_details.article_said(self.details)
        said = [f'  {title}: {words}' for title, words in (
            ('Test article', article), ('Operator', self.details.get('operator')),
            ('Tests', ', '.join(f'{test["name"]} ({count_of(len(test["runs"]), "run")})'
                                for test in self.tests))) if words]
        head = '\n'.join([head, *said])
        if not self:
            return head + '\n  (empty)'
        width = max(len(name) for name in self)
        lines = [head]
        for group, members in self.grouped_names():
            if group is not None:
                role = group['role'] or 'linked'
                lines.append(f'  {role}')
            for name in members:
                obj = self[name]
                mark = ' *' if name == self.active_geometry else '  '
                lines.append(
                    f'{"    " if group is not None else "  "}'
                    f'{name:<{width}}{mark} {type(obj).__name__:<13} '
                    f'{describe(obj)}'.rstrip())
        if self.active_geometry:
            lines.append('  * the active geometry')
        return '\n'.join(lines)

    def grouped_names(self) -> list[tuple[ObjectGroup | None, list[str]]]:
        """[(group or None, [names])] in the order the tree shows them.

        The Basis group comes first, then the other object groups, then
        the unlinked objects under None. Within each, objects are in the
        tree's type order, and objects of one type are in the order they
        were added.
        """
        def ordered(names: Iterable[str]) -> list[str]:
            return sorted(names, key=lambda name: type_rank(self[name]))

        groups = sorted(self.object_groups, key=lambda g: g['role'] != 'Basis')
        out, linked = [], set()
        for group in groups:
            members = [name for name in group['members'] if name in self]
            if members:
                out.append((group, ordered(members)))
                linked |= set(members)
        loose = ordered(name for name in self if name not in linked)
        return out + ([(None, loose)] if loose else [])

    def ordered_names(self) -> list[str]:
        """Every name, flat, in the order the tree shows them."""
        return [name for _group, members in self.grouped_names()
                for name in members]

    # ---- objects -----------------------------------------------------------

    #: names whose objects are being made again: the next object added under one takes its place
    _remade: frozenset[str] = frozenset()
    #: whether the first object added takes that name whatever it is called: one that was renamed
    _remade_alone: bool = False
    #: by derivation, what the steps that were brought up to date last had made before, which no
    #: file holds (`service.ops_specify_redo`)
    _before_brought: Mapping[str, Any] = types.MappingProxyType({})
    #: what the name the program gives that object would have been with the values it was made
    #: with before; None where the name it has is kept whatever the program would call it
    _remade_was: Callable[[str], str] | None = None

    def add(self, name: str, obj: Any) -> str:
        """Add an object under a unique name and return the name used.

        A name that is already taken gets a numbered suffix, the same as
        importing a file twice in the app; nothing is overwritten. The
        first geometry added becomes the active geometry.

        Parameters
        ----------
        name : str
            What to call the object.
        obj : object
            Any object the project can hold.

        Returns
        -------
        str
            The name the object was added under, unique within the
            project.
        """
        unique = self._unique(name)
        if unique not in self:                          # a test may name one that went
            project_tests.forget(self._tests, {unique})
        self[unique] = obj
        self._remade = self._remade - {unique}          # the next of this name stands beside it
        # a recipe kept under a removed name is not this object's
        self.provenance.pop(unique, None)
        self.made_from.pop(unique, None)
        if self.active_geometry is None and isinstance(obj, Geometry):
            self.active_geometry = unique
        return unique

    def __setitem__(self, name: str, obj: Any) -> None:
        if name not in self:
            file_text(name)         # refused here, where it is given, and not when it is saved
        if name in self and self[name] is not obj and name not in self._remade:
            self.check_not_issued(name)
        super().__setitem__(name, obj)

    def issued_as(self, name: Any) -> tuple[str, str] | None:
        """The issue that made an object a specification that does not
        change. The tones a floor was issued with are issued with it.

        Parameters
        ----------
        name : str or object
            The object.

        Returns
        -------
        tuple of (str, str), or None
            The environment and the revision it was issued from; None for
            an object that no environment of the project lists.
        """
        name = self.name_of(name)
        issues = [(life, revision) for life, obj in self.items() if isinstance(obj, Environment)
                  for issued in obj.specifications for revision in issued['revisions']]
        found = next(((life, revision['revision']) for life, revision in issues
                      if revision['specification'] == name), None)
        if found is None and isinstance(self.get(name), SineSweepSpecification):
            found = next(((life, revision['revision']) for life, revision in issues
                          if (self[life].issued_tones(revision, self) or {}).get('name') == name),
                         None)
        return found

    def check_not_issued(self, *names: Any, removed: bool = False) -> None:
        """Refuse a change to an issued specification. Every verb that
        writes over an object or changes one in place asks this first; what
        an issued one needs changed is in the next revision of its
        derivation. Whoever watches the edits of a session
        (`core.derivation.edits_watched`) is told of the change here.

        Parameters
        ----------
        *names : str or object
            The objects about to be changed.
        removed : bool, default False
            Whether they are to be taken out of the project, which is no
            edit of them.

        Returns
        -------
        None

        Raises
        ------
        ValueError
            Naming the first of them that is issued.
        """
        for name in names:
            issued = self.issued_as(name)
            if issued is not None:
                raise ValueError(f'{self.name_of(name)!r} was issued from {issued[0]!r} as '
                                 f'revision {issued[1]} and does not change; start the next '
                                 'revision of its derivation, or work on a copy')
        if not removed:
            about_to_edit(self, *(self.name_of(name) for name in names))
            origins_of.about_to_change(self, [self.name_of(name) for name in names])

    def _working(self, name: str) -> Any:
        """The object a verb reads and may leave the settings it used on: a
        stand-in, which shares its values, for an issued specification and
        for what an issued revision rests on, so that the settings are not
        left on either."""
        from .core.derivation import resting

        return (self[name] if self.issued_as(name) is None and name not in resting(self)
                else copy.copy(self[name]))

    def _unique(self, name: str, taken: Collection[str] = ()) -> str:
        """`name` as it can be shown (`shown_name`), numbered when an object has it or it is in
        `taken`."""
        if self._remade_alone and len(self._remade) == 1:
            held = next(iter(self._remade))
            # one the program named after its values is named after the new ones
            if self._remade_was is None or self._remade_was(str(name)) != re.sub(
                    r' \(\d+\)$', '', held):
                return held
        name = shown_name(file_text(str(name))) or 'Unnamed'
        unique, n = name, 1
        while (unique in self and unique not in self._remade) or unique in self.unresolved \
                or unique in taken:
            n += 1
            unique = f'{name} ({n})'
        return unique

    def _named_missing(self) -> set[str]:
        """The names the environments and derivations hold for objects not in the project."""
        return {each for obj in self.values() if isinstance(obj, (Environment, DerivationRecord))
                for names in obj.names_together() for each in names} - set(self)

    def _both_named(self, old: str, new: str) -> str | None:
        """The environment or derivation that names both `old` and `new`,
        one of which is not in the project any more; None when none does.
        One object would then stand for two."""
        return next((name for name, obj in self.items()
                     if isinstance(obj, (Environment, DerivationRecord))
                     and any({old, new} <= set(names) for names in obj.names_together())), None)

    def duplicate(self, *names: Any) -> list[str]:
        """Copy objects and add the copies beside them, as Copy and Paste
        do in the tree. Returns the names added.

        Each copy is named '<name> copy', with a number added when that
        name is taken. A copy's arrays are its own, so editing one leaves
        the other unchanged. Links and provenance stay with the
        originals: a copy is in no object group and has no record of how
        it was computed. One of what a derivation made is stale when that is. A copied environment lists no specifications, since
        each belongs to the environment it was issued from.

        Parameters
        ----------
        *names : str or object
            The objects to copy, by name or as the objects.

        Returns
        -------
        list of str
            The names the copies were added under, in order.
        """

        added = []
        for name in names:
            name = self.name_of(name)
            copied = copy.deepcopy(self[name])
            if isinstance(copied, Environment):
                copied.specifications = []
            links = origins_of.origins(self, name)
            added.append(self.add(f'{name} copy', copied))
            origins_of.keep(self, added[-1], links)
        return added

    def import_file(self, path: str | os.PathLike, *, received: bool = False,
                    named_for_file: bool | Literal['each'] = False, **options: Any) -> list[str]:
        """Import a file into this project and return the names added.

        The file can be anything hertzforge reads: a geometry, a
        Rattlesnake run, a saved project, or a control run's folder,
        imported as the project file it converts to. A saved project brings its
        object groups, which follow the objects even when a name clash
        renamed them, and when this project is empty it also brings its
        name, type and active geometry. When a reader returns several
        objects, each is named by its type the way the tree shows it (a
        reader's key such as 'Modal_frf' becomes 'FRF'), and if one of
        them is a channel table they are all linked into one group named
        for the file ('run3.mat'). So are several time histories from one
        file, and a model's file that gives one geometry and the shapes or
        data on it (an Exodus file's mesh and modes), unless the link is
        refused (`link`), when they come in unlinked.

        A file that records what kind of test it was sets the project
        type. A controller's save records which environment ran, and
        importing it here sets the type the same way importing it in the
        app does.

        `options` are passed to the format's reader, for example an
        Exodus file's `steps='time'` and `nodes=[...]` or a geometry's
        `length_unit='m'`, so a script can give what the app asks for.

        Parameters
        ----------
        path : str or os.PathLike
            The file to read. The importer is chosen by content
            and extension.
        received : bool, default False
            The file is a copy whose original's location is not known,
            such as a file a browser sent by its contents: the data
            index records it by its name, size and SHA-256 with no
            location, and no object is held by reference to it.
        named_for_file : bool or 'each', default False
            Name what a data file holds for the file, as the app does: one
            object by the file's name without its suffix ('Run 3'), and one
            of several by what it is ('FRF'), or by both ('Run 3 FRF') where
            the project has an object of that name; 'each' names every one
            of several by both. A recorder's file, which holds time
            histories and their channel table and nothing else and is no
            controller's save, has the file's name on each: 'Run 3' for its one history, 'Run 3 Channel
            Table' for the table. A project's objects keep their names.
        **options
            Passed through to the importer.

        Returns
        -------
        list of str
            The names of every object added, in the order added.
        """
        return self._bring_in(path, received, named_for_file, options)

    def _bring_in(self, path: str | os.PathLike, received: bool = False,
                  named_for_file: bool | Literal['each'] = False,
                  options: Mapping[str, Any] | None = None, joining: bool = False,
                  given: Project | None = None) -> list[str]:
        """`import_file`'s work. `joining`, what the run's file holds joins this project, even an
        empty one, which stays what it is: its name, its type, its units and its details are its
        own. `given` is what was read from the file already."""
        from .io import import_file as read
        from .io import project_type_of, run_convert, run_folder, wav
        from .io.native import REFERENCE_FROM_BYTES, object_sizes

        options = options or {}
        converted = given is None and run_folder.folder_of(path) is not None
        if received and converted:
            raise ValueError(f'{os.path.basename(str(path))} is a control run\'s; a run '
                             'folder is opened or imported by its path')
        if converted:
            # a control run's folder is imported as the project file it
            # converts to, so a large stream is held by reference to it
            path = run_convert.converted(path)
        was_empty = not self and not joining
        result = read(str(path), **options) if given is None else given
        local = os.path.abspath(os.path.expanduser(str(path)))
        # a large object read from another .hforge stays there: the
        # project holds it by reference rather than as a second copy
        # a received copy is not the file: nothing is held by reference to it
        large = ({name: kind for name, (kind, size)
                  in object_sizes(local).items()
                  if size >= REFERENCE_FROM_BYTES}
                 if local.lower().endswith('.hforge') and not received else {})
        # the file's checksum before anything is added: a file that
        # cannot be hashed (gone since it was read) refuses the import
        # whole rather than leave objects the index cannot trace.
        # Opening a project into an empty one is opening it, not
        # importing a file it rests on; its own index comes with it,
        # unless objects are held by reference to it
        indexed = not (isinstance(result, Project) and was_empty) or bool(large)
        checksum = digest_file(local) if indexed else None
        state = file_state(local)

        def refer(name: str, inside: str) -> None:
            if inside in large:
                assert checksum is not None
                self.hold_by_reference(name, Reference(
                    local, inside, large[inside], checksum[0], checksum[1],
                    state[1]))
        if not joining:
            self.project_type = project_type_of(str(path)) or self.project_type
        there = frozenset(self)
        if isinstance(result, Project):
            # a name the file's environments and derivations hold for an object it does not
            # is not given to another, which would then stand for both
            missing = result._named_missing()
            mapping = {name: self.add(self._unique(name, missing), obj)
                       for name, obj in result.items()}
            self.data_index.adopt(result.data_index, mapping)
            if indexed:
                self._index_import(local, result, list(mapping.values()),
                                   checksum, received, called=list(mapping))
            for old, new in mapping.items():
                if old in result.references:
                    self.hold_by_reference(new, result.references[old])
                else:
                    refer(new, old)
            for name, reference in result.unresolved.items():
                if name not in self:
                    self.unresolved[name] = reference
            if any(old != new for old, new in mapping.items()):
                # a clash renamed something: the references the
                # imported objects carry follow it
                for obj in result.values():
                    retarget(obj, mapping)
            self._adopt_provenance(result.provenance, mapping)
            origins_of.brought(self, result.made_from, mapping)
            self.object_groups += remap_links(
                result.object_groups, mapping,
                {group['role'] for group in self.object_groups if group['role']})
            project_tests.adopted(self._tests, result._tests, mapping, {
                name for name in result.unresolved if name not in self})
            if was_empty:
                self.name = result.name or self.name
                self.display_units = result.display_units
                self.details = self.details or dict(result.details)
                self.project_type = result.project_type
                if result.active_geometry in mapping:
                    self.active_geometry = mapping[result.active_geometry]
            # a run converted just now has its loops' rows made here, as a
            # read run does; a project opened has them saved in it
            return list(mapping.values()) + (
                self._transformed_on_import(list(mapping.values())) if converted else [])
        if isinstance(result, dict):
            # a reader's keys are for code; the name is what the object
            # *is*, and the key stays available on the result
            taken = [obj for obj in result.values() if isinstance(obj, TimeHistory)]
            recording = bool(taken) and project_type_of(str(path)) is None and all(
                isinstance(obj, TimeHistory | ChannelTable) for obj in result.values())

            def named(kind: str, obj: Any) -> str:
                alone = len(result) == 1 or recording and len(taken) == 1 and obj is taken[0]
                return _named_for(path, kind, alone,
                                  named_for_file == 'each' or recording or kind in there)

            called = [named(_imported_name(key, obj), obj) if named_for_file
                      else _imported_name(key, obj) for key, obj in result.items()]
            added = [self.add(self._unique(name) if named_for_file else name, obj)
                     for name, obj in zip(called, result.values(), strict=True)]
            # a controller's run arrives as a channel table beside the
            # data it describes: one file, so one group (Brandon,
            # 2026-09-06 — linked, and otherwise two independent
            # objects: a coordinate corrected on one is not corrected on
            # the other)
            # named for the file, so several files imported alike can be
            # told apart in the tree; a received copy's name is the
            # original's
            # A file of several measurements, each its own time history
            # (a UNV file's trace pairs), is one set of them too: the group
            # is what a time comparison takes the file's histories by
            # A model's file that carries its mesh and the shapes or data on
            # it (Exodus, UNV) is one model, and is linked unless the file's
            # own objects do not fit its geometry; the compatibility check
            # then marks them as it marks any object that does not fit.
            histories = sum(isinstance(obj, TimeHistory) for obj in result.values())
            geometries = sum(isinstance(obj, Geometry) for obj in result.values())
            if len(added) > 1 and (histories > 1 or any(
                    isinstance(obj, ChannelTable) for obj in result.values())):
                self.link(*added, name=shown_name(os.path.basename(str(path))))
            elif len(added) > 1 and geometries == 1:
                with contextlib.suppress(ValueError):
                    self.link(*added, name=shown_name(os.path.basename(str(path))))
        else:
            held = self._held_already(result)
            if held is not None:
                return [held]
            named_file = named_for_file and not isinstance(result, ArticleModel)
            called = [_named_for(path, display_name(type(result).__name__), True, False)
                      if named_file else _single_name(result)]
            added = [self.add(self._unique(called[0]) if named_file else called[0], result)]
            if large:
                refer(added[0], '')
        self._index_import(local, result, added, checksum, received,
                           wav.full_scale_of(options.get('scale'), options.get('units'))
                           if wav.sniff(local) else '', called=called)
        # computed from the file's objects, not read from it, so the
        # index lists what the file holds and these follow it
        return added + self._transformed_on_import(added)

    def _held_already(self, read: Any) -> str | None:
        """For an article model the project already holds, its name: it is
        one measurement, and a second copy of it would say nothing new. One
        read with more of the surveys taken after its run gives them to the
        held one. None for anything else."""
        if not isinstance(read, ArticleModel):
            return None
        for name, obj in self.items():
            if not isinstance(obj, ArticleModel) or obj.model_hash != read.model_hash:
                continue
            if len(read.later_surveys) > len(obj.later_surveys):
                obj.later_surveys = read.later_surveys
                return name
            if obj == read:
                return name
        return None

    def _transformed_on_import(self, added: Sequence[str]) -> list[str]:
        """For a run read with its channel table, the rows of each
        environment's response transformation as a history of their own
        (`transform_responses`). A recording that lacks one of a loop's
        control channels (a subset of the channels read) cannot give
        that loop's rows, and they are left out rather than made up."""
        tables = [name for name in added if isinstance(self[name], ChannelTable)]
        histories = [name for name in added if isinstance(self[name], TimeHistory)]
        made = []
        for table in tables:
            for environment, loop in self[table].environments.items():
                if loop.response_transformation is None:
                    continue
                for history in histories:
                    try:
                        made.append(self.transform_responses(history, environment, table))
                    except ValueError:
                        continue
        return made

    def _adopt_provenance(self, records: Mapping[str, dict[str, Any]],
                          mapping: Mapping[str, str]) -> None:
        """Bring an imported project's recipes across under the names its
        objects took. A record naming something the import did not bring
        (a removed step) comes only when that name means nothing here, so
        it is never read as this project's object of the same name."""
        def free(name: str) -> bool:
            return (name in mapping or name not in self
                    and name not in self.unresolved
                    and name not in self.provenance)

        for name, record in records.items():
            if free(name) and free(record.get('source')):
                moved = copy.deepcopy(record)
                retarget_record(moved, mapping)
                self.provenance[mapping.get(name, name)] = moved

    def _index_import(self, path: str, result: Any, added: Sequence[str],
                      checksum: tuple[int, str], received: bool = False,
                      read_as: str = '', called: Sequence[str] = ()) -> IndexEntry:
        """Record an imported file in the data index: `result` is what
        the reader returned, `added` the names its objects took, and
        `checksum` the file's (size, SHA-256), taken before the objects
        were added; a `received` copy is recorded by its name, with no
        location, and `read_as` is the full scale a file of shares of
        one was read at. `called` is what the file calls each of `added`.
        The import's one implementation of the entry, for
        `import_file` and for the app's own import alike."""
        from .io import format_of

        if isinstance(result, Project):
            said = f'Hertzforge project: {len(result)} objects'
        else:
            said = holds(result if isinstance(result, dict)
                         else {'': result})
        return self.data_index.add(
            path, said or 'nothing Hertzforge reads',
            format=format_of(path), objects=added, checksum=checksum,
            location='' if received else None, read_as=read_as,
            in_file={name: inside for name, inside in zip(added, called, strict=False)
                     if name != inside or re.search(r' \(\d+\)$', inside)})

    def remove(self, *names: str) -> None:
        """Delete objects and take them out of every object group.

        A name not in the project is ignored. When the active geometry
        is removed, the first remaining geometry becomes the active one.

        An issued specification, the tones it was issued with and the
        environment that lists it go together or not at all: left alone it
        would no longer be known as issued. A derivation or a source that
        is removed is said to be gone wherever the issue is listed.

        Parameters
        ----------
        *names : str
            The objects to act on, by name.

        Returns
        -------
        None

        Raises
        ------
        ValueError
            For part of an issue. Nothing is removed.
        """
        self.check_no_issue_parted(names)
        origins_of.about_to_lose(self, names)
        # a file's entry goes with the last object read from it, unless
        # an object still here was derived from one of them: a PSD
        # kept after its time history was removed still rests on the
        # file. Asked before the removal, while the names still resolve
        gone = [name for name in names if name in self]
        staying = [name for name in self if name not in gone]
        self.data_index.forget_objects(gone, keep=lambda entry: any(
            self._descends_from(name, source) for name in staying
            for source in entry.objects))
        for name in names:
            self.pop(name, None)
            self.made_from.pop(name, None)
            self.references.pop(name, None)
            self.unresolved.pop(name, None)
            self._reference_prints.pop(name, None)
            if self.active_geometry == name:
                self.active_geometry = next(
                    (n for n, obj in self.items()
                     if isinstance(obj, Geometry)), None)
        self._prune_links()
        self._prune_provenance()
        project_tests.forget(self._tests, set(names))
        for pair in [pair for pair in self.projections if set(pair) & set(names)]:
            del self.projections[pair]

    def check_no_issue_parted(self, names: Collection[str]) -> None:
        """Refuse to remove part of an issue and leave the rest.

        Parameters
        ----------
        names : collection of str
            The objects that would be removed together.

        Returns
        -------
        None

        Raises
        ------
        ValueError
            For part of an issue: the message names what else to remove.
        """
        for life, held in self.items():
            if not isinstance(held, Environment):
                continue
            for issued in held.specifications:
                for revision in issued['revisions']:
                    tones = held.issued_tones(revision, self) or {}
                    parts = [each for each in (revision['specification'], tones.get('name'),
                                               life) if each in self]
                    staying = [each for each in parts if each not in names]
                    going = [each for each in parts if each in names]
                    if going and staying:
                        raise ValueError(
                            f'{going[0]!r} is of revision {revision["revision"]} of '
                            f'{issued["name"]!r}, issued from {life!r}, and stays with it; '
                            f'to remove it, remove {", ".join(map(repr, staying))} as well')

    def _prune_provenance(self) -> None:
        """Forget the recipe of every removed object that nothing left
        descends through. A later object of that name is not what the
        recipe made, and a refresh would overwrite it."""
        kept: set[str] = set()
        for name in [*self, *self.unresolved]:
            while name in self.provenance and name not in kept:
                kept.add(name)
                name = self.provenance[name].get('source')
        for name in set(self.provenance) - kept:
            del self.provenance[name]

    def rename(self, old: str, new: str) -> str:
        """Rename an object and change every reference to it.

        Object groups, matched-mode sets, report blocks, provenance
        records and the active geometry all refer to objects by name,
        and each is updated so that no report figure is left pointing
        at the old name. An unknown `old` raises KeyError; a `new` that
        is empty or already in use raises ValueError, as does one that an
        environment or a derivation that names `old` has for another
        object, no longer in the project.

        Parameters
        ----------
        old : str
            The current name.
        new : str
            The name to give it.

        Returns
        -------
        str
            The new name.
        """
        if old not in self:
            raise NotFound(f'no object named {old!r}')
        new = shown_name(file_text(new))
        if new in self or new in self.unresolved:
            raise ValueError(f'name {new!r} is already in use')
        if not new:
            raise ValueError('name cannot be empty')
        both = self._both_named(old, new)
        if both is not None:
            raise ValueError(f'{both!r} names both {old!r} and {new!r}, which is not in the '
                             'project now, so one object would stand for the two')
        # rebuilt rather than popped, so the order the tree shows holds
        items = [(new if name == old else name, obj)
                 for name, obj in self.items()]
        self.clear()
        self.update(items)
        if self.active_geometry == old:
            self.active_geometry = new
        for group in self.object_groups:
            group['members'] = [new if member == old else member
                                for member in group['members']]
        for obj in self.values():
            retarget(obj, {old: new})
        self.provenance.pop(new, None)
        if old in self.provenance:
            self.provenance[new] = self.provenance.pop(old)
        for record in self.provenance.values():
            retarget_record(record, {old: new})
        origins_of.renamed(self, old, new)
        self._before_brought = {new if name == old else name: held.renamed(old, new)
                                for name, held in self._before_brought.items()}
        self.data_index.rename_object(old, new)
        project_tests.renamed(self._tests, old, new)
        for pair, held in list(self.projections.items()):
            if old in pair:
                del self.projections[pair]
                self.projections[tuple(sorted(new if n == old else n for n in pair))] = {
                    **held, 'source': new if held['source'] == old else held['source']}
        if old in self.references:
            self.references[new] = self.references.pop(old)
            self._reference_prints[new] = self._reference_prints.pop(old)
        return new

    def hold_by_reference(self, name: str, reference: Reference) -> None:
        """Hold the object `name` by reference to the file it was read
        from, so a save writes the reference rather than a copy.

        The object as it is now is what the file holds. Edited later, it
        is saved whole instead, since a reference would lose the edit.

        Parameters
        ----------
        name : str
            The object, by its name in this project.
        reference : Reference
            The file it is in and its name there.

        Returns
        -------
        None

        Raises
        ------
        KeyError
            When the project has no object named `name`.
        """
        from .io.native import fingerprint

        if name not in self:
            raise NotFound(f'no object named {name!r}')
        self.references[name] = reference
        self._reference_prints[name] = fingerprint(self[name])

    def rename_dof(self, source: Any, old: str, new: str,
                   quantity: str | None = None, record: int | None = None) -> list[str]:
        """Correct a channel's coordinate on an object and on every object
        derived from it. In the app, double-click a row or reference
        column of the grid and type.

        Only the channel changes, not the point: correcting a force
        labeled at the wrong node leaves the accelerometer at that node
        where it is. Spectra computed from a time history carry its
        channels, so the correction is also applied to every object
        derived from the source, through any number of steps, instead of
        leaving each one to be fixed by hand or recomputed. A derived
        object that does not carry the channel is left alone. An object
        with no coordinates raises TypeError.

        Parameters
        ----------
        source : str or object
            The object whose grid row or column was edited.
        old : str
            The coordinate as it is, for example '101Z+'.
        new : str
            The coordinate to give it, normalized the same way as every
            coordinate.
        quantity : str, optional
            Which channel at `old`, for example 'acceleration' or
            'force'. Every channel at the coordinate when omitted.
        record : int, optional
            The one record to change, from 0, where two channels were given
            one coordinate by mistake. What was derived from the source is
            then left as it is: nothing there tells the two apart.

        Returns
        -------
        list of str
            The names of the objects changed, the source first.
        """
        if record is not None:
            return self._rename_one(source, int(record), old, new, quantity)
        # The channel, not the point (Brandon, 2026-09-06): the other
        # channel at that node is changed explicitly if it should be.
        return self.rename_dofs(source, [(old, new, quantity)])

    def _rename_one(self, source: Any, record: int, old: str, new: str,
                    quantity: str | None) -> list[str]:
        """Give one record of an object a coordinate, and no other."""
        from .core.data import channel_quantities
        from .core.validate import renamed_dof

        name = self.name_of(source)
        obj, old = self[name], str(old).strip()
        if not hasattr(obj, 'rename_dofs'):
            raise TypeError(f'{name} has no coordinates to rename')
        if obj.reference_dof is not None:
            raise ValueError('a record between two channels is not one channel; leave the record '
                             'out, and the channel is renamed wherever it is')
        if not 0 <= record < obj.num_records:
            raise ValueError(f'{name} has {obj.num_records} records, and no record {record + 1}')
        measured = [channel_quantities(obj.known_dim(i))[0] for i in range(obj.num_records)]
        if str(obj.response_dof[record]) != old or quantity not in (None, measured[record]):
            raise ValueError(f'record {record + 1} is {measured[record]} at '
                             f'{obj.response_dof[record]}, not {quantity or "a channel"} at {old}')
        new = renamed_dof(new)
        if new == old:
            return [name]
        for i, dof in enumerate(obj.response_dof):
            if i != record and str(dof) == new and measured[i] == measured[record]:
                raise ValueError(f'{new} already has a {measured[record]} record: two channels '
                                 'cannot share a coordinate and a quantity')
        self.check_not_issued(name)
        about_to_edit(self, name)
        roles, dim = getattr(obj, 'roles', None), obj.ordinate_dim[record]
        if roles and (old, dim) in roles:
            # stated of the coordinate the two had, so of each of them
            roles[(new, dim)] = roles[(old, dim)]
        obj.response_dof[record] = new
        return [name]

    def rename_dofs(self, source: Any, changes: Any, *, check: bool = False) -> list[str]:
        """Correct several channels' coordinates at once, on an object and
        on every object derived from it. In the app, copy the DOF labels
        of channels picked in the tree (Cmd-C) and paste them onto the
        channels of another object (Cmd-V).

        The changes are made together, as `DataArray.rename_dofs` makes
        them: channels may swap coordinates or shift by one, and only the
        result is checked. Each object derived from the source takes the
        changes for the channels it carries.

        Parameters
        ----------
        source : str or object
            The object whose channels are corrected.
        changes : sequence of (str, str, str or None)
            For each channel, the coordinate it has, the coordinate to give
            it, and its quantity (every quantity at the coordinate when
            None).
        check : bool
            Check the changes on the source and what derives from it
            without making them, so several sources can be checked before
            any is changed.

        Returns
        -------
        list of str
            The names of the objects changed, the source first; with
            `check`, the source alone.
        """
        from .core.validate import renamed_dof

        name = self.name_of(source)
        obj = self[name]
        if not hasattr(obj, 'rename_dofs'):
            raise TypeError(f'{name} has no coordinates to rename')
        changes = [(str(old).strip(), str(new), quantity) for old, new, quantity in changes]
        descended = [other for other in self.provenance
                     if other in self and self._descends_from(other, name)
                     and hasattr(self[other], 'rename_dofs')]
        # every object is checked before any is changed, so a refusal leaves the source and
        # what was derived from it agreeing; a derived object takes the changes for the
        # channels it carries, and a modal transformation carries none of the source's
        self.check_not_issued(name)
        # one issued keeps the coordinate it was issued with
        descended = [other for other in descended if self.issued_as(other) is None]
        about_to_edit(self, *descended)
        obj.rename_dofs(changes, check=True)
        for other in descended:
            try:
                self[other].rename_dofs(changes, partial=True, check=True)
            except ValueError as error:
                raise ValueError(f'{other}, derived from {name}: {error}') from None
        if check:
            return [name]
        obj.rename_dofs(changes)
        changed = [name]
        for other in descended:
            if self[other].rename_dofs(changes, partial=True):
                changed.append(other)
        # a stated role in a fingerprint names the channel by its old
        # coordinate, and correcting a coordinate changes no number
        normal = {(old, quantity): renamed_dof(new) for old, new, quantity in changes}

        def renamed(dof: str, kind: str) -> str:
            return normal.get((dof, kind), normal.get((dof, None), dof))
        for other in descended:
            state = self.provenance[other].get('state')
            if state and state[0] == 'averaging+roles':
                state[1]['roles'] = sorted([renamed(dof, kind), kind, role]
                                           for dof, kind, role in state[1]['roles'])
        return changed

    def _descends_from(self, name: str, ancestor: str) -> bool:
        """Whether `name` was derived, through any number of steps,
        from `ancestor`."""
        seen = set()
        while name in self.provenance and name not in seen:
            seen.add(name)
            name = self.provenance[name].get('source')
            if name == ancestor:
                return True
        return False

    # ---- links -------------------------------------------------------------

    def link(self, *names: str, role: str | None = None,
             name: str | None = None) -> list[str]:
        """Link objects into one group, merging any groups they are
        already in. Returns the group's members.

        A group holds at most one geometry, and its members are checked
        against it. A member that names nodes the geometry does not have
        is still linked, and the app marks its row red so the mismatch
        can be seen; a test often has drive points, control coordinates
        or virtual channels the model does not draw. A modal object with
        no shape set to be drawn against is refused with ValueError, as
        are fewer than two names and a second geometry.

        Parameters
        ----------
        *names : str
            The objects to link, by name.
        role : str, optional
            The role to give the group: 'Basis', or None. Left out, a
            group being merged into keeps the role it had.
        name : str, optional
            What to call the group. A named group is exported to the
            Engineering Sciences Common Data Format as an activity with
            that name. Left out, a group being merged into keeps the
            name it had.

        Returns
        -------
        list of str
            The group's members after linking.
        """
        # A group can be named (Brandon, 2026-09-30): an activity in the
        # Engineering Sciences Common Data Format has a name, and a named
        # group exports as one that keeps its identity.
        names = [str(name) for name in names]
        if len(names) < 2:
            raise ValueError('linking takes two or more objects')
        missing = [name for name in names if name not in self]
        if missing:
            raise NotFound(f'no object named {missing[0]!r}')
        # Existing members keep their places; only genuinely new names
        # append. The first version seeded `merged` with `names` and
        # prepended what each touched group already held — which moved
        # a member being re-linked to the back of its own group, and
        # the tree (which keeps arrival order within a type, read from
        # this list) showed a time history jumping down its group the
        # moment FRFs were computed from it (Brandon, 2026-08-29).
        merged, kept = [], []
        for group in self.object_groups:
            if any(name in group['members'] for name in names):
                merged += [name for name in group['members']
                           if name not in merged]
                role = role or group['role']
            else:
                kept.append(group)
        merged += [name for name in names if name not in merged]
        geometries = [name for name in merged
                      if isinstance(self.get(name), Geometry)]
        if len(geometries) > 1:
            raise ValueError('a link holds one geometry — '
                             f'{" and ".join(geometries)} cannot share')
        from .compatibility import blocks_a_link, check_object, modal_object

        # a modal member answers to a shape set in the group, whether
        # or not the group holds a geometry; everything else answers
        # to the geometry when there is one
        companions = {member: self[member] for member in merged}
        against = (self[geometries[0]], geometries[0]) if geometries else None
        for member in merged:
            if against is None and modal_object(self[member]) is None:
                continue
            issue = check_object(
                member, self[member],
                None if against is None else against[0],
                'the active geometry' if against is None else against[1],
                companions=companions)
            # a few points the geometry does not draw are a test's
            # virtual channels, not a different structure: the
            # indicator names them and the link stands
            if blocks_a_link(issue):
                raise ValueError(f'cannot link: {issue.message}')
        kept_name = name or next(
            (group.get('name') for group in self.object_groups
             if any(n in group['members'] for n in names) and group.get('name')),
            None)
        before = [dict(existing) for existing in self.object_groups]
        self.object_groups = kept + [{'members': merged, 'role': role,
                              **({'name': kept_name} if kept_name else {})}]
        # a channel table joining time data it describes brings its
        # roles; the history is the truth from then on
        try:
            self._sync_linked_roles(merged, [set(each['members']) for each in before])
        except Exception:                          # a change refused links nothing
            self.object_groups = before
            raise
        if role is not None:
            self.set_role(merged[0], role)
        return merged

    def unlink(self, *names: str) -> None:
        """Take objects out of their object groups. A group left with one
        member is dissolved unless it has a role.

        Parameters
        ----------
        *names : str
            The objects to act on, by name.

        Returns
        -------
        None
        """
        names = {str(name) for name in names}
        # the group's name kept with it: rebuilt as members and role
        # alone, every group lost its name, the untouched ones too
        # (2026-10-13, found by the docstring pass)
        self.object_groups = [
            {**group, 'members': kept}
            for group, kept in
            ((group, [member for member in group['members']
                      if member not in names])
             for group in self.object_groups)
            # A *named* group holds one object quite happily: the FEM
            # group of a modal test starts as a lone geometry, and
            # dissolving it is why the group could never be built up one
            # drag at a time.
            if len(kept) > 1 or (kept and group['role'])]

    def name_object_group(self, member: str, name: str | None) -> list[str]:
        """Name the object group an object belongs to, or remove its name.

        An object in no group raises KeyError.

        Parameters
        ----------
        member : str
            Any member of the group, by name.
        name : str or None
            The group's new name; None removes it.

        Returns
        -------
        list of str
            The group's members.
        """
        for group in self.object_groups:
            if member in group['members']:
                if name:
                    group['name'] = str(name)
                else:
                    group.pop('name', None)
                return list(group['members'])
        raise NotFound(f'{member!r} is in no object group')

    def object_group_of(self, name: Any) -> list[str] | None:
        """The members linked with `name`, or None.

        Parameters
        ----------
        name : str or object
            The object to look up.

        Returns
        -------
        list of str, or None
            The names sharing its object group, or None when it is in
            no group.
        """
        group = self._group(self.name_of(name))
        return None if group is None else list(group['members'])

    def role_of(self, name: Any) -> str | None:
        """'Basis' for an object in the Basis group, otherwise None.

        Parameters
        ----------
        name : str or object
            The object to look up.

        Returns
        -------
        str or None
            Its object group's role, or None if it has none.
        """
        group = self._group(self.name_of(name))
        return None if group is None else group['role']

    def placed(self) -> dict[str, list[str]]:
        """{role: [members]}: the objects in each group that has a role.

        Nothing is inferred here. An object that has not been placed is
        in no group with a role, and that is what makes the tree's gray
        slots meaningful: a slot is filled only by an object in its own
        group, so a modal test whose only geometry is the model's still
        shows a slot for the measured one.
        """
        out: dict[str, list[str]] = {}
        for group in self.object_groups:
            if group['role']:
                out.setdefault(group['role'],
                               []).extend(group['members'])
        return out

    def sides(self) -> dict[str, list[str]]:
        """{side: [object names]} for the project type's slots.

        The Basis is listed under its role. Every member of every other
        group is listed under `OTHER_SIDE`, because that side has no role
        of its own and is read from the groups instead. The tree's gray
        slots and `missing` are computed from this.

        Returns
        -------
        dict of str to list of str
        """
        from .core.report import OTHER_SIDE

        sides = dict(self.placed())
        others = [name for group in self.object_groups if group['role'] != 'Basis'
                  for name in group['members']]
        if others:
            sides[OTHER_SIDE] = others
        return sides

    def missing(self) -> list[tuple[str, type, str, int, bool, str | None]]:
        """The project type's empty slots, the ones the tree shows gray.

        Each is a tuple (label, class, icon key, ordinal, optional,
        side), as `project_expectations` gives them. A project with no
        type expects nothing. Until a Basis is set, every object counts
        toward every slot: the app places objects as they arrive, a
        script may never place them, and a script's project with
        everything in it and no groups should not show every slot empty.

        Returns
        -------
        list of tuple
        """
        from .core.report import missing_expectations

        if not self.project_type:
            return []
        sides = self.sides()
        return missing_expectations(self.project_type, dict(self.items()),
                                    sides if 'Basis' in sides else None)

    def object_group_with_role(self, role: str) -> ObjectGroup | None:
        """The object group carrying a role, or None.

        Parameters
        ----------
        role : str
            Which group to fetch. 'Basis' is the only role.

        Returns
        -------
        ObjectGroup or None
            That group, or None when no group has the role.
        """
        return next((group for group in self.object_groups
                     if group['role'] == role), None)

    def place(self, name: Any, role: str) -> list[str]:
        """Put one object into the Basis or the other group, creating the
        group if needed. Returns the group's members.

        Unlike `link`, this takes a single object. If a group needed two
        members before it could exist, a pair sorted into the wrong
        group could not be moved across one object at a time. A move
        that is refused leaves the groups as they were.

        Parameters
        ----------
        name : str or object
            The object being placed.
        role : str or None
            'Basis', or None for the other group: the one group that is
            not the Basis, created if there is none yet. When there are
            several groups besides the Basis there is no single other
            group, and this raises ValueError; use `unlink`, then `link`
            onto a member of the group meant.

        Returns
        -------
        list of str
            The group's members.
        """
        name = self.name_of(name)
        if role is None:
            others = [g for g in self.object_groups if g['role'] != 'Basis'
                      and name not in g['members']]
            mine = self._group(name)
            if mine is not None and mine['role'] != 'Basis':
                return list(mine['members'])
            if len(others) > 1:
                raise ValueError(
                    f'{len(others)} groups besides the Basis — drop '
                    'onto a member of the one meant')
            before = [dict(existing) for existing in self.object_groups]
            self.unlink(name)
            try:
                if not others:
                    self.object_groups = self.object_groups + [
                        {'members': [name], 'role': None}]
                    return [name]
                return self.link(*others[0]['members'], name)
            except Exception:
                self.object_groups = before
                raise
        group = self.object_group_with_role(role)
        if group is not None and name in group['members']:
            return list(group['members'])
        before = [dict(existing) for existing in self.object_groups]
        self.unlink(name)
        group = self.object_group_with_role(role)
        try:
            if group is None:
                self.object_groups = self.object_groups + [
                    {'members': [name], 'role': None}]
                self.set_role(name, role)
                return [name]
            return self.link(*group['members'], name, role=role)
        except Exception:
            self.object_groups = before
            raise

    def set_channel_role(self, source: Any, dof: str, quantity: str,
                         role: str) -> list[str]:
        """Give one channel the role reference, response or monitor, on a
        time history or a channel table and on whatever is linked with it.

        The time history's roles are the ones FRFs and multiple
        coherence use. A channel table linked with a history whose
        channels it describes shows the history's roles, so a change
        made on either is made on both. A channel table with no such
        history keeps its own roles. An unknown role or channel raises
        ValueError, and an object that is neither raises TypeError.

        Parameters
        ----------
        source : str or object
            The time history or channel table, by name or as the object.
        dof : str
            The channel's degree of freedom, for example '101Z+'.
        quantity : str
            What it measures, as a history's `ordinate_dim` or a
            table's channel type names it ('acceleration', 'force', or
            'length' for a displacement).
        role : str
            'reference', 'response' or 'monitor'.

        Returns
        -------
        list of str
            The objects whose roles changed.
        """
        # The history's role is the truth (Brandon, 2026-09-25: "the
        # channel table is just a pointer to the linked time data's
        # role").
        from .core.channel_table import ROLES

        if role not in ROLES:
            raise ValueError(f'{role!r} is not a role: ' + ', '.join(ROLES))
        name = self.name_of(source)
        obj = self[name]
        asked = (str(dof), str(quantity))
        if isinstance(obj, TimeHistory):
            targets = [(name, asked)]
        elif isinstance(obj, ChannelTable):
            rows = [row for row, own in enumerate(_table_identities(obj, None))
                    if own == asked]
            if not rows:
                raise ValueError(f'{name} has no channel {dof} ({quantity})')
            # the table row names a channel of each linked history —
            # through its channel type, or its DOF alone when the type
            # is blank and the DOF has one channel there
            targets = [(other, mapped[row]) for other, mapped
                       in self._role_partners(name) for row in rows
                       if mapped[row] is not None]
            if not targets:
                # no time data it describes: the table's own record
                for row in rows:
                    obj.set_cell('role', row, role)
                return [name]
        else:
            raise TypeError(f'{name!r} is neither time data nor a channel '
                            'table')
        for history_name, identity in targets:
            if identity not in self[history_name].channel_identities():
                raise ValueError(f'{history_name} has no channel {identity[0]} '
                                 f'({identity[1]})')
        self.check_not_issued(*(history_name for history_name, _identity in targets))
        changed = []
        for history_name, identity in targets:
            history = self[history_name]
            roles = history.channel_roles()
            roles[identity] = role
            history.roles = roles
            changed.append(history_name)
            changed += self._push_roles(history_name)
        return list(dict.fromkeys(changed))

    def transformed_rows(self, name: Any) -> list[tuple[str, str, list[str]]]:
        """Which of a data object's response DOFs are rows of a response
        transformation in its channel table.

        A transformed environment's specification and spectra are over
        the matrix's rows, which the controller's file names only by
        number, so they import as '1', '2', ... (`io.rattlesnake`). This
        ties such a row back to the matrix: the window's note on the
        object, and a script's.

        Parameters
        ----------
        name : str or object
            The data object.

        Returns
        -------
        list of (str, str, list of str)
            `(table name, environment, rows)` for each environment of
            the linked channel table (`channel_table_for`) whose
            response transformation has a row among the object's
            response DOFs, in the table's order. Empty when none has.
        """
        name = self.name_of(name)
        dofs = getattr(self.get(name), 'response_dof', None)
        found = self.channel_table_for(name)
        if dofs is None or found is None:
            return []
        table_name, table = found
        asked = set(dofs)
        out = []
        for env_name, environment in table.environments.items():
            matrix = environment.response_transformation
            if matrix is None:
                continue
            rows = [str(k + 1) for k in range(matrix.shape[0])]
            hit = [row for row in rows if row in asked]
            if hit:
                out.append((table_name, env_name, hit))
        return out

    def _role_partners(self, name: str) -> list[tuple[str, list]]:
        """The objects in `name`'s group on the other side of the
        history/table pairing, each with the table's rows mapped to the
        history's channels — only the compatible ones: a table none of
        whose rows names one of the history's channels describes some
        other recording, and is left alone."""
        group = self.object_group_of(name) or []
        obj = self[name]
        out = []
        for other in group:
            if other == name:
                continue
            partner = self[other]
            if isinstance(obj, TimeHistory) and isinstance(partner, ChannelTable):
                history, table = obj, partner
            elif isinstance(obj, ChannelTable) and isinstance(partner,
                                                                TimeHistory):
                history, table = partner, obj
            else:
                continue
            rows = _table_identities(table, history)
            if any(found is not None for found in rows):
                out.append((other, rows))
        return out

    def _push_roles(self, history_name: str) -> list[str]:
        """Show a history's roles on every compatible channel table
        linked with it; returns the tables changed."""
        roles = self[history_name].channel_roles()
        changed = []
        for table_name, rows in self._role_partners(history_name):
            table = self[table_name]
            current = table.roles()
            for row, identity in enumerate(rows):
                if identity is not None and current[row] != roles[identity]:
                    table.set_cell('role', row, roles[identity])
                    if table_name not in changed:
                        changed.append(table_name)
        return changed

    def _sync_linked_roles(self, members: Sequence[str],
                           together: Sequence[set[str]] = ()) -> list[tuple[str, tuple[str, str], str, str]]:
        """Linking is the moment a channel table starts describing time
        data, and it is treated as an import is (Brandon, 2026-09-25):
        every role the table *declares* is given to the history's channel
        it names; a channel the table leaves blank keeps the history's
        role. From then on the history's roles are the truth and the
        table shows them — so a table linked after the fact, with the
        monitors marked on it, is not overwritten by the roles the data
        already had.

        Returns the roles the link changed, (history, channel, was,
        now), so the front end can say so: a role moving silently would
        move FRFs silently.

        `together` are the groups as they were. A table and a history
        already in one have settled their roles, so linking a new object
        to them changes neither. All that will change is worked out, and
        asked for (`check_not_issued`), before any of it is written.
        """
        changes, given, shown = [], {}, {}
        for name in members:
            history = self.get(name)
            if not isinstance(history, TimeHistory) or self.issued_as(name) is not None:
                continue
            partners = self._role_partners(name)
            joined = [each for each in partners
                      if not any({name, each[0]} <= group for group in together)]
            roles = history.channel_roles()
            for table_name, rows in joined:
                stated = shown.get(table_name) or self[table_name].roles()
                moved = {identity: stated[row] for row, identity in enumerate(rows)
                         if identity is not None and stated[row]
                         and roles[identity] != stated[row]}
                changes += [(name, identity, roles[identity], role)
                            for identity, role in moved.items()]
                if moved:
                    # what only restates a default is not written
                    roles = given[name] = {**roles, **moved}
            for table_name, rows in partners if name in given else joined:
                current = shown.get(table_name) or self[table_name].roles()
                now = [old if identity is None else roles[identity]
                       for old, identity in zip(current, rows, strict=True)]
                if now != current:
                    shown[table_name] = now
        self.check_not_issued(*given, *shown)
        for name, roles in given.items():
            self[name].roles = roles
        for name, now in shown.items():
            table = self[name]
            for row, (was, role) in enumerate(zip(table.roles(), now, strict=True)):
                if was != role:
                    table.set_cell('role', row, role)
        self.last_role_changes = changes
        return changes

    def set_role(self, name: str, role: str | None) -> None:
        """Set the role of the group an object is in. The Basis is
        unique, so giving it to one group takes it from any other.

        An object in no group raises ValueError.

        Parameters
        ----------
        name : str
            The object whose group is being labeled.
        role : str or None
            The role, or None to clear it.

        Returns
        -------
        None
        """
        group = self._group(name)
        if group is None:
            raise ValueError(f'{name!r} is not in an object group')
        if role is not None:
            for other in self.object_groups:
                if other is not group and other['role'] == role:
                    other['role'] = None
        group['role'] = role

    def set_basis(self, *names: Any) -> list[str]:
        """Set the Basis for comparisons, the group the other objects are
        compared against.

        Comparisons are made in the Basis group's DOFs, its modes are
        the rows of the MAC, and its frequencies are the baseline for
        frequency error. One name marks that object's group as the
        Basis; several names are linked first.

        Parameters
        ----------
        *names : str or object
            The objects that form the basis set.

        Returns
        -------
        list of str
            The basis group's members.
        """
        names = tuple(self.name_of(name) for name in names)
        if len(names) > 1:
            self.link(*names, role='Basis')
        elif names:
            self.set_role(names[0], 'Basis')
        return self.basis.names

    @property
    def basis(self) -> Selection:
        """The Basis group, reached by type, as in `project.basis.frf`.

        It is empty, and false, when no group is the Basis, so
        `if project.basis:` works as it reads. Its member names are
        `project.basis.names`.
        """
        # [] not None: None is the whole project, and a project with
        # no Basis declared has an *empty* one, not every object in it
        members = next((group['members'] for group in self.object_groups
                        if group['role'] == 'Basis'), [])
        return Selection(self, members, 'the Basis group')

    @property
    def object_group_selections(self) -> list[Selection]:
        """Every object group, the Basis first, each reached by type."""
        return [Selection(self, group['members'],
                          f'the {group["role"] or "linked"} group')
                for group in sorted(self.object_groups,
                                    key=lambda g: g['role'] != 'Basis')]

    @property
    def other(self) -> Selection:
        """The one object group that is not the Basis, usually the model
        side of a correlation.

        Empty when there is none. Raises AttributeError when there are
        several; use `object_group_selections` then.
        """
        others = [group for group in self.object_groups if group['role'] != 'Basis']
        if len(others) == 1:
            return Selection(self, others[0]['members'], 'the other group')
        if not others:
            return Selection(self, [], 'the other group')
        raise AttributeError(
            f'{len(others)} groups besides the Basis — use .object_group_selections[i]')

    def __getattr__(self, attribute: str) -> Any:
        """Objects reached by type across the whole project.

        Only reached for names the class does not define, so a verb
        never has to compete with a kind of object.
        """
        if attribute.startswith('_'):
            raise AttributeError(attribute)
        # A property that raises AttributeError lands here too — Python
        # cannot tell "no such attribute" from "the attribute refused" —
        # and its own message is the useful one, so run it again and let
        # that error out rather than reporting a missing kind of object.
        descriptor = getattr(type(self), attribute, None)
        if isinstance(descriptor, property):
            return descriptor.fget(self)
        return getattr(Selection(self), attribute)

    def __dir__(self) -> list[str]:
        return sorted({*super().__dir__(), *dir(Selection(self))})

    def modal_basis(self, name: Any,
                    records: Sequence[int] | None = None) -> str | None:
        """The shape set an object's modal records are coordinates of,
        by name: the set whose shapes turn them into motion.

        Read from where the records came from. Modal responses computed
        from forces (`compute_modal_responses`) name their set in each
        comment; a transform's result names it in its provenance; an
        object derived from either (filtered, decimated, cropped) keeps
        its source's set. None when nothing says, when the records named
        come from two sets, or when the set is gone or has fewer modes
        than the records.

        Parameters
        ----------
        name : str or object
            The object, by name or as the object itself.
        records : sequence of int, optional
            Read only these records; every record at a modal DOF when
            omitted.

        Returns
        -------
        str or None
            The shape set's name.
        """
        from .core.validate import modal_coordinate

        name = self.name_of(name)
        data = self[name]
        if not isinstance(data, DataArray):
            return None
        picked = (range(data.num_records) if records is None else records)
        modal = [i for i in picked
                 if modal_coordinate(data.response_dof[i]) is not None]
        if not modal:
            return None
        named = set()
        for i in modal:
            label, _colon, rest = (data.comment[i] or '').partition(': ')
            if rest.startswith('modal ') and isinstance(self.get(label),
                                                        ShapeSet):
                named.add(label)
        if not named:
            # a transform's result, or something derived from one
            seen, step = set(), name
            while step not in seen and step in self.provenance:
                seen.add(step)
                entry = self.provenance[step]
                shapes = entry.get('params', {}).get('shapes')
                if entry.get('verb') in ('transform', 'compute_modal_responses') and shapes:
                    named.add(shapes)
                    break
                step = entry.get('source')
        if len(named) != 1:
            return None
        basis = named.pop()
        modes = self.get(basis)
        highest = max(modal_coordinate(data.response_dof[i]) for i in modal)
        if not isinstance(modes, ShapeSet) or modes.num_shapes < highest:
            return None
        return basis

    def geometry_for(self, name: Any) -> tuple[str, Geometry] | None:
        """(name, geometry) for the geometry an object is drawn on and
        checked against: the one in its group, otherwise the active one.

        Parameters
        ----------
        name : str or object
            The object whose geometry is wanted.

        Returns
        -------
        tuple of (str, Geometry), or None
            The geometry's name and the geometry itself, or None when
            there is no geometry in the object's group and no active
            geometry.
        """
        name = self.name_of(name)
        linked = self._linked_geometry(name)
        if linked is not None:
            return linked, self[linked]
        active = self.active_geometry
        if active is not None and active in self:
            return active, self[active]
        return None

    def sensors(self, name: Any) -> tuple[list, list[str]]:
        """The sensors a channel table places on its geometry, and notes on
        what could not be placed (`core.sensors.place`): the bodies the
        3-D view draws when Sensors is on.

        Parameters
        ----------
        name : str or object
            The channel table.

        Returns
        -------
        sensors : list of Sensor
            One per physical sensor: its node, model, catalog entry,
            center and frame.
        notes : list of str
            Rows left out and why, models drawn as generic bodies, and
            triax legs the table gets wrong.

        Raises
        ------
        TypeError
            If the object is not a channel table.
        ValueError
            If there is no geometry to place them on.
        """
        from .core.sensors import place

        name = self.name_of(name)
        table = self[name]
        if not isinstance(table, ChannelTable):
            raise TypeError(f'{name!r} is not a channel table')
        home = self.geometry_for(name)
        if home is None:
            raise ValueError(f'{name!r} has no geometry — link one')
        return place(table, home[1])

    def fit_sensors(self, name: Any) -> tuple[list, list[str]]:
        """The accelerometers a geometry's measured points locate
        (`core.scan_fit.fit_sensors`): a plane fitted to each face probed
        with a measuring arm, a cylinder to each round side, and from
        them each accelerometer's axes, where it is and how good the fit
        is. Nothing is changed.

        The features are the geometry's element groups of measured
        points (`io.point_files`), named ``<sensor>_<label>``. Renaming
        a group changes what its surface is taken for, and deleting a
        sensor's groups leaves it out.

        Parameters
        ----------
        name : str or object
            The geometry holding the measured points.

        Returns
        -------
        fits : list of SensorFit
            One per sensor, in the order the sensors first appear, with
            its frame, its anchor, the fitted surfaces and its flags.
            Lengths are in meters when the geometry's units are
            declared, and in its own numbers when they are not.
        notes : list of str
            The features left out and why, and that roughness was not
            judged when the geometry has no length unit.

        Raises
        ------
        TypeError
            If the object is not a geometry.
        ValueError
            If the geometry holds no measured points.
        """
        from .core.scan_fit import fit_sensors, measured_features

        name = self.name_of(name)
        geometry = self[name]
        if not isinstance(geometry, Geometry):
            raise TypeError(f'{name!r} is not a geometry')
        rows = measured_features(geometry)
        if not rows:
            raise ValueError(f'{name!r} holds no measured points to fit')
        defined = geometry.units_defined
        fits, notes = fit_sensors({label: geometry.node_xyz[held]
                                   for label, held in rows.items()},
                                  meters=1.0 if defined else None)
        if not defined:
            notes.append(f'{name} has no length unit, so the roughness of the surfaces '
                         'was not judged')
        return fits, notes

    def set_sensor(self, source: Any, sensor: Any, **chosen: Any) -> dict[str, Any]:
        """Choose what a measured accelerometer is made as: its node, its
        model, and its length and diameter. The choice is kept on the geometry holding
        the measured points and is what `create_sensors` makes it from.

        Parameters
        ----------
        source : str or object
            The geometry holding the measured points.
        sensor : str or int
            The sensor's name, the part of its features' names before
            the last underscore.
        **chosen
            Any of ``node`` (a whole number above 0), ``model`` (a
            catalog model, a size written as one such as
            ``'Block 17.5 mm'``, or any name), ``length`` (a cube's
            side, or a round body's length) and ``diameter`` (a round
            body's diameter), the last two in meters once the
            geometry's unit is declared and in its own numbers before.
            None takes a choice back, leaving it to the fit and the
            catalog. Naming a model takes back a length and a diameter
            typed before it, so the model's own are used.

        Returns
        -------
        dict
            What is now chosen for the sensor, named as it is typed.

        Raises
        ------
        TypeError
            If the source is not a geometry.
        ValueError
            If the geometry holds no measured points, the sensor is not
            among them, a choice is not one of the four, a diameter is
            given for a cube, or a value is not one its choice can hold.
        """
        from .core.scan_sensors import TYPED, kept_as_typed, typed_choice

        source = self.name_of(source)
        fits, _notes = self.fit_sensors(source)
        sensor = str(sensor).strip()
        kinds = {fit.sensor: fit.kind for fit in fits}
        if sensor not in kinds:
            raise ValueError(f'{source!r} has no sensor {sensor} among its measured points')
        stray = sorted(set(chosen) - set(TYPED))
        if stray:
            raise ValueError(f'a sensor\'s {stray[0]} is not chosen; its '
                             f'{", ".join(TYPED)} are')
        kind = kinds[sensor]
        kept = {typed_choice(kind, word) for word in chosen}
        held = dict(self[source].sensor_choices.get(sensor, {}))
        for word, value in chosen.items():
            key = typed_choice(kind, word)
            if value is None or (isinstance(value, str) and not value.strip()):
                held.pop(key, None)
            elif key == 'node':
                if int(value) != float(value) or int(value) < 1:
                    raise ValueError('a node is a whole number above 0')
                held[key] = int(value)
            elif key == 'model':
                held[key] = str(value).strip()
                for size in ('size', 'length'):
                    if size not in kept:
                        held.pop(size, None)
            else:
                if not float(value) > 0:
                    raise ValueError(f'a {word} is a length above 0')
                held[key] = float(value)
        if held:
            self[source].sensor_choices[sensor] = held
        else:
            self[source].sensor_choices.pop(sensor, None)
        return kept_as_typed(kind, held)

    def set_scan_set(self, source: Any, scan_set: str, sensor: Any = None,
                     surface: str | None = None) -> str:
        """Say which sensor a set of measured points belongs to, or which
        of its surfaces it is, where the name it was measured under is
        wrong. The set is renamed ``<sensor>_<label>``, which is all that
        says what it is.

        When the sensor already has a set for that surface, the two
        exchange: the other takes the sensor and surface this one had.
        That is the whole correction for two sets measured under each
        other's names.

        Parameters
        ----------
        source : str or object
            The geometry holding the measured points.
        scan_set : str
            The set's name, an element group of measured points.
        sensor : str or int, optional
            The sensor it belongs to; unchanged when omitted. A set not
            yet named for a sensor, given one and no surface, takes the
            first surface that sensor lacks: the top beside a cylinder
            with no flat face, else X+, Y+ or Z+.
        surface : str, optional
            What it is: 'X+', 'X-', 'Y+', 'Y-', 'Z+', 'Z-', 'Cylinder',
            'Uni-axial Top' or 'Uni-axial Bottom', or the label itself
            ('1', '-2', 'c', 'p', 'b'). Unchanged when omitted.

        Returns
        -------
        str
            The set's new name.

        Raises
        ------
        TypeError
            If the source is not a geometry.
        ValueError
            If the geometry has no such set of measured points, the
            surface is not one, a set not yet named for a sensor is
            given a surface and no sensor, or the set to exchange with
            has no sensor and surface to hand back.
        """
        from .core.scan_fit import label_of, measured_features, written_label

        source = self.name_of(source)
        geometry = self[source]
        if not isinstance(geometry, Geometry):
            raise TypeError(f'{source!r} is not a geometry')
        scan_set = str(scan_set)
        if scan_set not in measured_features(geometry):
            raise ValueError(f'{source!r} has no set of measured points named {scan_set!r}')
        was = written_label(scan_set)
        if was is None and sensor is None:
            raise ValueError(f'{scan_set} is not named for a sensor yet; give its sensor first')
        to_sensor = str(sensor).strip() if sensor is not None else was[0]   # type: ignore[index]
        if surface is not None:
            to_label = label_of(surface)
        elif was is not None:
            to_label = was[1]
        else:
            # a set with no name of its own takes the first surface its sensor lacks: the
            # top beside a cylinder with no flat face, else X+, Y+ or Z+
            held = {found[1] for name in geometry.group_name
                    if (found := written_label(str(name))) and found[0] == to_sensor}
            flat = held - {'c'}
            to_label = ('p' if 'c' in held and not flat
                        else next((label for label in ('1', '2', '3')
                                   if not {label, f'-{label}'} & held), '1'))
        if not to_sensor or '_' in to_sensor and not to_sensor.replace('_', ''):
            raise ValueError('a sensor needs a name')
        named = f'{to_sensor}_{to_label}'
        names = [str(name) for name in geometry.group_name]
        if named == scan_set:
            return named
        holder = next((k for k, name in enumerate(names)
                       if written_label(name) == (to_sensor, to_label)), None)
        if holder is not None:
            if was is None:
                raise ValueError(f'{names[holder]} is already sensor {to_sensor}\'s; rename it '
                                 f'first, since {scan_set} has no sensor and surface to hand '
                                 'back')
            geometry.group_name[holder] = scan_set
        geometry.group_name[names.index(scan_set)] = named
        return named

    def create_sensors(self, source: Any, name: str | None = None) -> dict[str, Any]:
        """Make a geometry and a channel table of the accelerometers a
        geometry's measured points locate (`fit_sensors`,
        `core.scan_sensors.assemble`).

        Each accelerometer is one node at the center of its body, with a
        coordinate system of its own whose axes are the accelerometer's.
        A tri-axial accelerometer gives channels X+, Y+ and Z+ whatever
        faces were measured; a uni-axial one gives the one axis its top
        was labelled with. The two objects are linked into one group.
        The measured points are left as they are, and the result is not
        made again when they change: call this again.

        The center is half the body's size back from each measured face.
        The node, model and size of each sensor are what `set_sensor`
        chose for it; where nothing was chosen the size is that of the
        smallest tri-axial catalog model the points fit in, else the
        measured one, which the notes say.

        Parameters
        ----------
        source : str or object
            The geometry holding the measured points. Its length unit
            must be declared.
        name : str, optional
            What the results are named after; the source's name when
            omitted.

        Returns
        -------
        dict
            The names added, under 'geometry' and 'channels', and under
            'notes' the sensors left out and the sizes that were assumed.

        Raises
        ------
        TypeError
            If the source is not a geometry.
        ValueError
            If it holds no measured points or has no length unit, or no
            accelerometer can be placed.
        """
        from .core.scan_sensors import assemble

        source = self.name_of(source)
        fits, notes = self.fit_sensors(source)
        scan = self[source]
        if not scan.units_defined:
            raise ValueError(f'{source!r} has no length unit; declare it before the '
                             'accelerometers are sized')
        known = {fit.sensor for fit in fits}
        choices = {sensor: choice for sensor, choice in scan.sensor_choices.items()
                   if sensor in known}
        geometry, table, _placed, said = assemble(fits, scan.length_unit, choices=choices)
        base = name or f'{source} Sensors'
        added: dict[str, Any] = {'geometry': self.add(f'{base} Geometry', geometry),
                                 'channels': self.add(f'{base} Channels', table)}
        self.link(added['geometry'], added['channels'])
        added['notes'] = [*notes, *said]
        return added

    def _motion_inputs(self, sources: Sequence[Any],
                       records: Mapping[str, Sequence[int]] | None
                       ) -> tuple[list[str], list[Any], list[Any], list[Any]]:
        """The names, histories, picked records and frames `motion_sensors`
        reads. A history of one capture with no averaging set is framed by
        the detector `compute_psds` uses, without storing it: whole and
        unwindowed, the lines of a resonance would leak into the low band
        the rigid motion is read in."""
        names = list(dict.fromkeys(self.name_of(each) for each in sources))
        if not names:
            raise ValueError('pick one or more time histories')
        others = [name for name in names if not isinstance(self[name], TimeHistory)]
        if others:
            raise TypeError(f'{others[0]} is not a time history')
        picked = {self.name_of(name): list(rows) for name, rows in (records or {}).items()}
        stray = [name for name in picked if name not in names]
        if stray:
            raise ValueError(f'records are picked under {stray[0]}, which is not one of the '
                             'histories read')
        histories = [self[name] for name in names]
        frames = [self.averaging_in_use(name) for name in names]
        return names, histories, [picked.get(name) for name in names], frames

    def motion_sensors(self, *sources: Any, band: tuple[float, float] | None = None,
                       records: Mapping[str, Sequence[int]] | None = None,
                       span: float | None = None, mirror: bool = False) -> Any:
        """Where the sensors of one or several time histories are and how
        they are turned, read from the rigid motion in their low band
        (`core.motion_geometry`). Nothing is added to the project.

        Below its first elastic mode a structure moves as a rigid body,
        and that motion is different at every sensor in a way that
        depends only on where the sensor is and which way it points. The
        channels of one node are taken as one sensor, its axes at right
        angles. All six rigid motions must be in the data; several
        histories of the same sensors, each from a test that shook the
        structure another way, are pooled.

        The motion cannot give the size, the frame, which of two mirror
        images the layout is, or where a sensor with one axis sits along
        that axis. With no sensor of three axes, every axis reversed at
        once fits as well (`Recovered.sense_open`). `span` gives the size.
        A geometry that holds some of the nodes gives the rest, and has no
        part here: `align_layout` moves the layout made of these
        sensors onto it. How far each position is expected to be off is in
        `Sensor.error`, and for a typical sensor in
        `Recovered.position_error`.

        Where six motions do not stand clear the sensors are placed on
        the six strongest all the same, and the result says so
        (`Recovered.unclear`): the directions rest on the strong motions
        and the positions on the weak, and `Recovered.relied` says
        whether those are the structure turning or the layout is a guess.
        `motion_orientations` reads the directions alone from tests that
        hardly turn the structure.

        Parameters
        ----------
        *sources : str or object
            One or more time histories holding the same channels.
        band : tuple of (float, float), optional
            The band the rigid motion is read in, Hz. When omitted, the
            lowest run of bands in which six motions stand clear of the
            seventh and stay the same six, or failing that the lowest
            the data moves in.
        records : mapping, optional
            The records to read of a history, {name: indices from zero};
            every record of a history it does not name.
        span : float, optional
            The distance between the two sensors of two axes or more that
            are farthest apart, in meters.
        mirror : bool, default False
            Take the other mirror image.

        Returns
        -------
        Recovered
            The sensors (`core.motion_geometry.Recovered`): each one's
            node, frame, position and misfit, with the band, the notes
            and what was left open.

        Raises
        ------
        TypeError
            If a source is not a time history.
        ValueError
            If the histories hold different channels, fewer than seven
            read a translation, a channel does not move, or `span` is not
            a length; the message says which.
        """
        from .core import motion_geometry

        _names, histories, picked, frames = self._motion_inputs(sources, records)
        recovered = motion_geometry.recover(histories, band, records=picked, averagings=frames)
        return motion_geometry.place(recovered, span=span, mirror=mirror,
                                     length_unit='m' if span is not None else None)

    def geometry_alignment(self, layout: Any, known: Any, *, tolerance: float = 0.02,
                           mirror: bool = False, slides: Mapping[int, float] | None = None) -> Any:
        """Where `align_layout` would put the sensors of a layout
        (`core.geometry_alignment.align`). Nothing in the project changes.

        Parameters
        ----------
        layout : str or object
            The geometry Infer Geometry made.
        known : str or object
            A geometry that holds some of its nodes, by number.
        tolerance : float, default 0.02
            How far a known node may be from where the others put it, as a
            part of the distance between the two farthest sensors.
        mirror : bool, default False
            Take the other mirror image, where the known nodes leave it
            open.
        slides : mapping, optional
            One-axis sensors moved along their own axes, {node: distance}
            in the positions' unit.

        Returns
        -------
        Aligned
            The sensors where they would be, which known nodes agreed on
            that, and how far the data puts each known sensor from its
            known position (`core.geometry_alignment.Aligned`).

        Raises
        ------
        TypeError, ValueError
            As `align_layout` raises them.
        """
        from .core import geometry_alignment

        names = [self.name_of(each) for each in (layout, known)]
        for name in names:
            if not isinstance(self[name], Geometry):
                raise TypeError(f'{name} is not a geometry')
        if names[0] == names[1]:
            raise ValueError('a layout is aligned to another geometry, not to itself')
        aligned = geometry_alignment.align(self[names[0]], self[names[1]], tolerance=tolerance,
                                           mirror=mirror)
        return geometry_alignment.slide(aligned, slides) if slides else aligned

    def align_layout(self, layout: Any, known: Any, *, tolerance: float = 0.02,
                     mirror: bool = False, slides: Mapping[int, float] | None = None) -> str:
        """Give a layout Infer Geometry made the size and the frame of a
        geometry that holds some of its nodes (Align Layout).

        The layout is moved as a whole: one turn, one shift and one size,
        fitted to the known nodes that agree on them. No signal is read,
        and the known positions are not taken to be right. A known node
        that does not agree with the others has no part in the move and is
        named, and its sensor stays where the data puts it. So does a
        known sensor whose known position is further from the data's than
        three times the error expected of it. Within that the data does
        not tell the two apart, and the sensor is given at its known
        position. The directions are the data's.

        The layout is changed in place, so it stays linked with its
        histories. What the data gave stays with it, and aligning it again
        starts from that. A layout given a span keeps its size.

        Parameters
        ----------
        layout : str or object
            A geometry `geometry_from_motion` made.
        known : str or object
            A geometry that holds some of its nodes, by number: three not
            in a line, or two it measures in the sensors' own coordinate
            systems.
        tolerance : float, default 0.02
            How far a known node may be from where the others put it, as a
            part of the distance between the two farthest sensors.
        mirror : bool, default False
            Take the other mirror image, where the known nodes leave it
            open.
        slides : mapping of int to float, optional
            How far to slide one-axis sensors along their own axes from
            where they were put, {node: distance}, in the known geometry's
            length unit: the data never says where along its axis such a
            sensor sits.

        Returns
        -------
        str
            The layout's name.

        Raises
        ------
        TypeError
            If either is not a geometry.
        ValueError
            If the layout was not made by Infer Geometry, the two share too
            few nodes, or a setting cannot be used; the message says which.
        """
        from .core import geometry_alignment

        aligned = self.geometry_alignment(layout, known, tolerance=tolerance, mirror=mirror,
                                          slides=slides)
        name = self.name_of(layout)
        geometry_alignment.moved_onto(self[name], aligned)
        return name

    def _known_geometry(self, known: Any) -> Geometry | None:
        """The geometry `known` names, or None for none."""
        held = None if known is None else self[self.name_of(known)]
        if held is not None and not isinstance(held, Geometry):
            raise TypeError(f'{self.name_of(known)} is not a geometry')
        return held

    @staticmethod
    def _known_nodes(held: Geometry, recovered: Any) -> tuple[dict[int, Any], dict[int, Any]]:
        """Where `held` has the nodes of the sensors in `recovered`, and
        the X, Y and Z it measures each in, as rows. One whose position
        it does not know (`Geometry.without_position`) has its axes alone."""
        nodes = {one.node for one in recovered.sensors}
        points = {int(node): xyz for node, xyz in zip(held.node_id, held.node_xyz, strict=True)
                  if int(node) in nodes}
        unplaced = held.without_position(nodes)
        # a node in a cylindrical or spherical system is measured along that system's
        # directions at the node (`Geometry.displacement_axes`), compared as any turned
        # system is
        directions = {node: [held.dof_direction(f'{node}{axis}+') for axis in 'XYZ']
                      for node in points}
        points = {node: xyz for node, xyz in points.items() if node not in unplaced}
        return points, {node: np.array(rows) for node, rows in directions.items()
                        if all(row is not None for row in rows)}

    def motion_orientations(self, *sources: Any, band: tuple[float, float] | None = None,
                            records: Mapping[str, Sequence[int]] | None = None,
                            known: Any = None) -> Any:
        """How the sensors of one or several time histories are turned,
        read from tests that move the structure along three axes and
        hardly turn it, as on a vibration table
        (`core.motion_geometry.recover_orientations`). Nothing is added to
        the project.

        A structure that only translates moves the same everywhere, so
        each channel reads the part of that motion along its own
        direction: the data says how each sensor is turned and nothing of
        where it is. The translations must be along three axes, in one
        test or in several of the same sensors read together.

        The directions are known up to one turn of them all, and with no
        sensor of three axes up to their mirror image. `known` settles
        both: the frame is fitted to the coordinate systems it measures
        its nodes in, each channel is given how far it reads from its
        direction there (`Recovered.off`), one further off than 15 degrees
        is said, and the sensors it holds are put at its nodes and
        measured in its coordinate systems.

        Parameters
        ----------
        *sources : str or object
            One or more time histories holding the same channels.
        band : tuple of (float, float), optional
            The band the motion is read in, Hz. When omitted, the lowest
            run of bands in which three motions stand clear of the fourth
            and stay the same three.
        records : mapping, optional
            The records to read of a history, {name: indices from zero};
            every record of a history it does not name.
        known : str or object, optional
            A geometry that holds the sensors' nodes, by number.

        Returns
        -------
        Recovered
            The sensors (`core.motion_geometry.Recovered`), turned and not
            placed: one has a position only where `known` gives it.

        Raises
        ------
        TypeError
            If a source is not a time history or `known` is not a
            geometry.
        ValueError
            If the histories hold different channels, fewer than seven
            read a translation, a channel does not move, `known` gives the
            directions of too few channels, or three translations do not
            stand clear by themselves (`core.motion_geometry.NotClear`).
        """
        from .core import motion_geometry

        _names, histories, picked, frames = self._motion_inputs(sources, records)
        held = self._known_geometry(known)
        recovered = motion_geometry.recover_orientations(histories, band, records=picked,
                                                         averagings=frames)
        if held is None:
            return recovered
        points, axes = self._known_nodes(held, recovered)
        return motion_geometry.hold(
            motion_geometry.turn(recovered, positions=points, frames=axes,
                                 length_unit=held.length_unit), _own_axes(axes))

    def geometry_from_motion(self, *sources: Any, band: tuple[float, float] | None = None,
                             records: Mapping[str, Sequence[int]] | None = None,
                             span: float | None = None, mirror: bool = False,
                             name: str | None = None) -> str:
        """Make a geometry of the sensors of one or several time
        histories, placed and turned by the rigid motion in their low
        band (Infer Geometry; `motion_sensors` reads them).

        Each sensor is one node, numbered as its DOFs name it, with a
        coordinate system of its own whose axes are the sensor's. The
        geometry is linked with the histories where their group has no
        geometry yet. Without `span` it has no length unit and its two
        farthest sensors are one apart. `align_layout` then sets it at
        the size and in the frame of a geometry that holds some of the
        nodes. It is not made again when the histories change: call this
        again.

        Parameters
        ----------
        *sources : str or object
            One or more time histories holding the same channels.
        band : tuple of (float, float), optional
            The band the rigid motion is read in, Hz; chosen when omitted.
        records : mapping, optional
            The records to read of a history, {name: indices from zero}.
        span : float, optional
            The distance between the two farthest sensors, in meters.
        mirror : bool, default False
            Take the other mirror image.
        name : str, optional
            What to call the geometry; the first history's name with
            " Sensors" when omitted.

        Returns
        -------
        str
            The name the geometry was added under, unique within the
            project. A name already taken gets a numbered suffix.

        Raises
        ------
        TypeError, ValueError
            As `motion_sensors` raises them.
        """
        names = list(dict.fromkeys(self.name_of(each) for each in sources))
        recovered = self.motion_sensors(*sources, band=band, records=records, span=span,
                                        mirror=mirror)
        return self._add_sensors(name or f'{names[0]} Sensors', names, recovered)

    def orientations_from_motion(self, *sources: Any,
                                 band: tuple[float, float] | None = None,
                                 records: Mapping[str, Sequence[int]] | None = None,
                                 known: Any = None,
                                 name: str | None = None) -> str:
        """Make a geometry of the sensors turned as tests that hardly turn
        the structure read them (Infer Orientations;
        `motion_orientations` reads them).

        Each sensor `known` holds is one node, at its position there, in
        the coordinate system `known` measures it in where that is
        cartesian and turned from the global axes, and else in one of its
        own along the axes the data gives it. The data says nothing of
        where a sensor is, so one `known` does not hold is at the origin,
        and with no `known` they all are. The geometry is linked with the
        histories where their group has no geometry yet.

        Parameters
        ----------
        *sources : str or object
            One or more time histories holding the same channels.
        band : tuple of (float, float), optional
            The band the motion is read in, Hz; chosen when omitted.
        records : mapping, optional
            The records to read of a history, {name: indices from zero}.
        known : str or object, optional
            A geometry that holds the sensors' nodes, or some of them.
        name : str, optional
            What to call the geometry; the first history's name with
            " Orientations" when omitted.

        Returns
        -------
        str
            The name the geometry was added under, unique within the
            project. A name already taken gets a numbered suffix.

        Raises
        ------
        TypeError, ValueError
            As `motion_orientations` raises them.
        """
        names = list(dict.fromkeys(self.name_of(each) for each in sources))
        recovered = self.motion_orientations(*sources, band=band, records=records, known=known)
        return self._add_sensors(name or f'{names[0]} Orientations', names, recovered)

    def _add_sensors(self, name: str, histories: Sequence[str], recovered: Any) -> str:
        """The sensors of `recovered` added as a geometry, linked with `histories`."""
        from .core import motion_geometry

        added = self.add(name, motion_geometry.assemble(recovered))
        try:
            self.link(*histories, added)
        except ValueError:
            # histories whose group already has a geometry keep it; the new one stands alone
            pass
        return added

    def rigid_body_check(self, source: Any, geometry: Any = None, *,
                         band: tuple[float | None, float | None] | None = None,
                         records: Sequence[int] | None = None) -> Any:
        """Check a time history against a geometry: each channel against
        the rigid motion the other channels give it
        (`core.rigid_check`). Nothing is added to the project.

        Below its first elastic mode a structure moves as a rigid body.
        The channels, filtered to a band below that mode, are fitted with
        the six rigid-body shapes of the geometry, and the fit is carried
        back out to each channel: from the channels to six motions and
        back. Each channel is scored against what the others give it, by
        TRAC and sTRAC. A sensor the geometry has in the wrong place or
        turned the wrong way scores a low TRAC. A channel that reads more
        or less than it should, as with a sensitivity entered wrong,
        keeps its TRAC and has an sTRAC away from one; one whose polarity
        is reversed has an sTRAC near minus one.

        A sensor's position shows only through the body's rotation, so a
        test that hardly turns the structure checks how the sensors are
        turned and what they read, and little of where they are
        (`RigidCheck.rotation`, and the notes).

        Parameters
        ----------
        source : str or object
            The time history, its channels' DOFs naming nodes of the
            geometry.
        geometry : str or object, optional
            The geometry to check. The one the history is drawn on when
            omitted (`geometry_for`).
        band : tuple of (float or None, float or None), optional
            The pass band the history is filtered to, Hz, an edge None
            for none; (None, None) reads the history as it stands. When
            omitted, the band the rigid motion stands clear in, as Infer
            Geometry chooses it (`core.motion_geometry.motion_bands`),
            read as a low-pass where its lower edge is too low for the
            filter to settle in the record.
        records : sequence of int, optional
            Which of the history's records to read, by index from zero.
            Every record when omitted.

        Returns
        -------
        RigidCheck
            Every channel's scores (`core.rigid_check.ChannelScore`), the
            comparison of each channel with its prediction, a
            `TimeComparison`, how much the structure turns, the
            channels' motions band by band that a band is chosen on, and
            the notes.

        Raises
        ------
        TypeError
            If the source is not a time history or the geometry is not a
            geometry.
        ValueError
            If no geometry is given and the history is on none, the
            channels are of more than one quantity, none is at a node of
            the geometry, they do not move in the band, the band does
            not fit the record, or too few are left to check one against
            the others; the message says which.
        """
        from .core.rigid_check import rigid_check

        name = self.name_of(source)
        history = self[name]
        if not isinstance(history, TimeHistory):
            raise TypeError(f'{name} is not a time history')
        if geometry is None:
            found = self.geometry_for(name)
            if found is None:
                raise ValueError(f'{name} is on no geometry: name the geometry to check it '
                                 'against')
            held = found[1]
        else:
            held = self[self.name_of(geometry)]
            if not isinstance(held, Geometry):
                raise TypeError(f'{self.name_of(geometry)} is not a geometry')
        return rigid_check(history, held, band, records=records)

    def channel_table_for(self, name: Any) -> tuple[str, ChannelTable] | None:
        """(name, table) for the channel table linked with an object:
        the one lookup the overload check and the shape values share.

        For a time history, the first table in its group with a row
        naming one of its channels: a table in the group that names
        none of them describes some other recording and is passed over,
        as the role pairing passes it over. For anything else (a shape
        set, whose values are read at a table's channels), the first
        table in its group. A table has none of its own.

        Parameters
        ----------
        name : str or object
            The object.

        Returns
        -------
        tuple of (str, ChannelTable), or None
            The table's name and the table, or None when no linked table
            fits.
        """
        # one lookup for both readers, so the overload check and the
        # shape values cannot find different tables for one object
        name = self.name_of(name)
        obj = self.get(name)
        if isinstance(obj, TimeHistory):
            for other, _rows in self._role_partners(name):
                return other, self[other]
            # transformed rows name no channel of a table: theirs is the
            # one whose matrix made them
            if self.transformed_from(name) is not None:
                table = self.provenance[name]['params'].get('table')
                if isinstance(self.get(table), ChannelTable):
                    return table, self[table]
            return None
        if obj is None or isinstance(obj, ChannelTable):
            return None
        for member in self.object_group_of(name) or []:
            if member != name and isinstance(self.get(member), ChannelTable):
                return member, self[member]
        return None

    def reached_from(self, name: Any) -> list[str]:
        """The other objects a verb given an object may look up without
        being told of them: the geometry, channel tables and shape sets
        linked to it, the active geometry when none is, the table its
        responses were transformed by, and the shapes its modal records are
        coordinates of. What a verb gives can rest on these, so a
        derivation records them and a replay compares them.

        Parameters
        ----------
        name : str or object
            The object.

        Returns
        -------
        list of str
            Their names, in the order found.
        """
        name = self.name_of(name)
        found = [member for member in self.object_group_of(name) or ()
                 if isinstance(self.get(member), (Geometry, ChannelTable, ShapeSet))]
        found += [each[0] for each in (self.geometry_for(name), self.channel_table_for(name))
                  if each is not None]
        basis = self.modal_basis(name)
        return [each for each in dict.fromkeys([*found, *([] if basis is None else [basis])])
                if each != name]

    def _group(self, name: str) -> ObjectGroup | None:
        return next((group for group in self.object_groups
                     if name in group['members']), None)

    def _prune_links(self) -> None:
        """Members that no longer exist go, and so do groups left with
        nothing in them.

        **An object belongs to one group**, and this is where that is
        made true. Everything downstream assumes it: `object_group_of` answers
        with the first match, a bracket is painted over a contiguous
        run of rows, and the tree orders its rows by walking the groups
        — an object named twice put its row in that order twice, ran
        the positions past the end of the tree, and `insertChild` past
        the end silently drops a child that has already been taken out.
        Seven rows vanished from a project that still held all
        forty-five of its objects.

        **The later group wins.** The order is the order things were
        declared in, and the last word is the most informed one: an
        imported file's own structure arrives after the guess the type
        rules made about its objects one at a time. A group emptied
        this way still goes if it carries no role.
        """
        seen: set[str] = set()
        groups = []
        for group in reversed(self.object_groups):
            kept = [member for member in group['members']
                    if member in self and member not in seen]
            seen.update(kept)
            groups.append({**group, 'members': kept})
        self.object_groups = [group for group in reversed(groups)
                      if len(group['members']) > 1
                      or (group['members'] and group['role'])]

    # ---- the workflow ------------------------------------------------------
    #
    # One verb per thing the GUI's buttons do. Each adds its result
    # under a name, links it to what it came from — a derived object
    # belongs with its source, and saying so is not a guess — and
    # returns the name, so a script reads as a sequence of steps.

    def verbs(self, source: Any = None) -> list[tuple[str, str]]:
        """The processing verbs that apply to an object, each with its
        one-line summary, so a script can find what can be done with it.

        The table of which verb applies to what is the same one the
        app's bar reads, so the two always agree. Each summary is the
        first paragraph of the verb's own docstring, so it also matches
        the API reference.

        Parameters
        ----------
        source : str or object, optional
            The object to ask about. A name is looked up in the project;
            an object is checked as it is, whether or not it has been
            added, so a result can be asked about before it is kept.
            Omitted, every processing verb is listed.

        Returns
        -------
        list of (str, str)
            ``(verb, summary)`` pairs, in the order the verbs are
            declared. Call a verb as ``getattr(project, verb)``.
        """
        # Brandon, 2026-08-31: a flat method list says nothing about
        # what `integrate` is *for*, so each verb comes with its reading.

        obj = self[source] if isinstance(source, str) else source
        out = []
        for verb, applies in _VERB_APPLIES:
            if obj is not None and not applies(self, obj):
                continue
            out.append((verb, _first_words(getattr(type(self), verb).__doc__)))
        return out

    def selection_verbs(self, *names: Any) -> list[tuple[str, str]]:
        """The processing verbs a selection can act on, each with its
        one-line summary. The action table reads it for a pair.

        For one object, these are its own verbs less the ones that need
        a second object (`transform` needs a shape set beside the
        record). For several objects, these are the verbs that apply to
        exactly that combination: a record and a shape set can be
        transformed or expanded, two shape sets on two geometries can be
        projected, and objects of one type can be merged. Verbs that
        apply to only one of the objects are not listed. The table is
        the same one `verbs` reads, so the bar and the API agree.

        Parameters
        ----------
        *names : str or object
            The selection, by name or as the objects themselves.

        Returns
        -------
        list of (str, str)
            ``(verb, summary)`` pairs, in the order the verbs are
            declared.
        """
        # Brandon, 2026-09-04: every act on the bar, none behind a menu.

        objects = [self[self.name_of(name)] for name in names]
        if not objects:
            return []
        if len(objects) == 1:
            return [(verb, summary) for verb, summary in self.verbs(objects[0])
                    if verb not in PARTNER_VERBS]
        out = []
        for verb, applies in _SELECTION_APPLIES:
            if applies(self, objects):
                out.append((verb, _first_words(getattr(type(self), verb).__doc__)))
        return out

    def compute_spectra(self, source: Any, *, records: Sequence[int] | None = None) -> str:
        """Compute the raw spectra of a time history (Compute Spectra):
        each capture whole, unwindowed and unscaled (a sine of amplitude A
        on a line reads A*N/2), averaged as a complex mean
        (`TimeHistory.compute_spectra`). The history's averaging is not read.

        Parameters
        ----------
        source : str or object
            The object to read, by name or as the object itself.
        records : sequence of int, optional
            Which of the source's records to read, by index from zero,
            such as the ones picked in the tree. Every record when
            omitted; a refresh reads the same ones.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        source = self.name_of(source)
        return self._derive(source, self._picked(self[source], records).compute_spectra(),
                            f'{source} Spectra',
                            recipe=('compute_spectra', self._with_records({}, records)))

    def _picked(self, data: Any, records: Sequence[int] | None) -> Any:
        """`data` as an action reads it: the records picked in it
        (`DataArray.kept`), every record when `records` is None. Raises
        ValueError for a record it does not have."""
        try:
            return data.kept(None if records is None else [int(i) for i in records])
        except IndexError as error:
            raise ValueError(str(error)) from None

    @staticmethod
    def _with_records(params: dict[str, Any], records: Sequence[int] | None) -> dict[str, Any]:
        """A recipe's params, with the records it read when some were picked, so a
        refresh reads the same ones."""
        return params if records is None else {**params, 'records': [int(i) for i in records]}

    def _framed(self, source: str) -> TimeHistory:
        """The history a density is computed from, its frames set first
        when it is one capture with none, by the detector `compute_frfs`
        and `compute_multiple_coherence` use, so a density does not depend
        on which of them ran first (`_detects_frames`)."""
        borrowed = self._borrow_averaging(source)
        history = self._working(source)
        if borrowed is not None:
            history.averaging = borrowed
        if _detects_frames(history):
            history.averaging = history.suggest_averaging()
        return history

    def compute_psds(self, source: Any, *, records: Sequence[int] | None = None) -> str:
        """Compute PSDs from a time history's averages (Compute PSDs). A
        history of one capture with no averaging set has its frames
        detected and stored on it (`_framed`).

        Parameters
        ----------
        source : str or object
            The object to read, by name or as the object itself.
        records : sequence of int, optional
            Which of the source's records to read, by index from zero,
            such as the ones picked in the tree. Every record when
            omitted; a refresh reads the same ones.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        source = self.name_of(source)
        return self._derive(source, self._picked(self._framed(source), records).compute_psds(),
                            f'{source} PSDs',
                            recipe=('compute_psds', self._with_records({}, records)))

    def transform_responses(self, source: Any, environment: str,
                            table: Any = None) -> str:
        """The rows a control loop's response transformation made of a
        recording, as a time history of their own
        (`ChannelTable.transformed_responses`).

        A Rattlesnake run that controlled a virtual response has its
        specification and spectra over the matrix's rows, numbered from
        1, and the import adds these rows for each such environment, so
        each specification is compared with the history that holds its
        own rows. They are kept apart from the hardware channels, and
        from another environment's rows, which are numbered from 1 too.
        The new history takes its source's averaging and keeps taking
        it (`follow_averaging`); an averaging set on it alone is
        refused, so its rows are framed as the channels they come from.

        Parameters
        ----------
        source : str or object
            The recording, holding every control channel of the loop.
        environment : str
            The loop, by the name the controller gave it.
        table : str or object, optional
            The channel table holding the loop; by default the one
            linked with the recording (`channel_table_for`).

        Returns
        -------
        str
            The name the history was added under: '<source> Transformed',
            or '<source> Transformed (<environment>)' when the table holds
            more than one loop with a response transformation.

        Raises
        ------
        ValueError
            If there is no channel table, the loop holds no response
            transformation, or the recording lacks a control channel.
        """
        source = self.name_of(source)
        if table is None:
            found = self.channel_table_for(source)
            if found is None:
                raise ValueError(f'{source!r} has no linked channel table')
            table = found[0]
        table = self.name_of(table)
        held = self[table]
        rows = held.transformed_responses(self[source], environment)
        transformed = [name for name, loop in held.environments.items()
                       if loop.response_transformation is not None]
        name = (f'{source} Transformed' if len(transformed) < 2
                else f'{source} Transformed ({environment})')
        return self._derive(source, rows, name, recipe=(
            'transform_responses', {'environment': environment, 'table': table}))

    def _borrow_averaging(self, name: str) -> Any:
        """Frame a history of transformed responses as its recording is:
        the recording's averaging, detected on the recording first when it
        is one capture with none, so the rows are never framed on their
        own. Anything else is left as it is. Returns the averaging, which
        what an issued revision rests on is not given to keep; None for a
        history of its own."""
        source = self.transformed_from(name)
        if source is None or source not in self:
            return None
        recording = self._working(source)
        if _detects_frames(recording):
            recording.averaging = recording.suggest_averaging()
        if recording is self[source] and self._working(name) is self[name]:
            self.follow_averaging(source)
        return recording.averaging

    def averaging_in_use(self, name: Any) -> Any:
        """The averaging a time history's spectra are computed with as it
        stands, without storing anything: its own when one is set, else, for
        one capture, the frames the detector finds, as Compute PSDs would
        store them (`suggest_averaging`), else each record whole as its own
        frame. A history of transformed responses is framed as its
        recording. What the Averaging form opens on.

        Parameters
        ----------
        name : str or object
            The time history, by name or as the object itself.

        Returns
        -------
        Averaging

        Raises
        ------
        TypeError
            If the object is not a time history.
        """
        from .core.averaging import Averaging

        name = self.name_of(name)
        source = self.transformed_from(name)
        if source is not None and source in self:
            return self.averaging_in_use(source)
        history = self[name]
        if not isinstance(history, TimeHistory):
            raise TypeError(f'{name} is not a time history')
        if history.averaging is not None:
            return history.averaging
        if _detects_frames(history):
            return history.suggest_averaging()
        return Averaging.for_records(len(history.abscissa))

    def transformed_from(self, name: Any) -> str | None:
        """The recording a history of transformed responses
        (`transform_responses`) was made from.

        Parameters
        ----------
        name : str or object
            The object.

        Returns
        -------
        str or None
            The recording's name, or None for any other object.
        """
        record = self.provenance.get(self.name_of(name)) or {}
        return record.get('source') if record.get('verb') == 'transform_responses' else None

    def recording_for(self, specification: Any, source: Any) -> str:
        """The history a specification is read against, among a
        recording and the histories of transformed responses made from
        it: the recording when it holds every channel the specification
        names, else the one transformed history that holds them all (a
        loop that controlled its transformation's rows).

        Parameters
        ----------
        specification : str or object
            The specification.
        source : str or object
            The recording.

        Returns
        -------
        str
            The history's name.

        Raises
        ------
        ValueError
            If neither the recording nor exactly one of its transformed
            histories holds every channel the specification names.
        """
        source = self.name_of(source)
        wanted = set(self[self.name_of(specification)].response_dof)
        if wanted <= set(self[source].response_dof):
            return source
        holding = [name for name in self.names if self.transformed_from(name) == source
                   and wanted <= set(self[name].response_dof)]
        if len(holding) > 1:
            # every loop numbers its rows from 1: the loop that ran this
            # kind of test is the one whose rows the specification is over
            kind = _specification_kind(self[self.name_of(specification)])
            holding = [name for name in holding
                       if self._loop_of(name).kind in ('', kind)] or holding
        if len(holding) != 1:
            named = ', '.join(sorted(wanted))
            raise ValueError(
                f'{source!r} has no record of {named}' if not holding else
                f'{len(holding)} histories made from {source!r} hold {named}: '
                f'{", ".join(repr(name) for name in holding)}')
        return holding[0]

    def _loop_of(self, name: str) -> Any:
        """The control loop (`Environment`) a transformed history's rows
        are the rows of."""
        params = self.provenance[name]['params']
        return self[params['table']].environments[params['environment']]

    def follow_averaging(self, source: Any) -> list[str]:
        """Give a recording's averaging to every history of transformed
        responses made from it (`transform_responses`), so they are
        framed as the channels they come from. The app does this after
        every averaging it stores on a recording. An averaging assigned
        by a script marks those histories stale until this is called or
        they are refreshed (`refresh`), which gives it to them too.

        Parameters
        ----------
        source : str or object
            The recording.

        Returns
        -------
        list of str
            The histories given it.
        """
        source = self.name_of(source)
        out = []
        for name in list(self.provenance):
            if name in self and self.transformed_from(name) == source \
                    and self.issued_as(name) is None:
                self[name].averaging = self[source].averaging
                self.provenance[name]['state'] = self._analysis_state(
                    source, 'transform_responses')
                out.append(name)
        return out

    def averaging_of(self, name: Any) -> Any:
        """The `Averaging` a computed spectrum was made with, from its
        provenance, or None when it records none (an imported spectrum).
        A spectrum computed from a record with no averaging set was each
        record whole under a rectangle, and that is what is returned. Compute
        Spectra reads no averaging, so its spectra record none.

        A spectrum does not carry its window, and a tone read off it
        needs one (`Psd.read_tone`): the window sets how far the tone leaks
        and how tall its spike stands. The provenance holds the
        averaging as it was when the spectrum was computed, which is the
        one that made it even if the record's own has moved since. An
        FRF and a coherence are read the same way: the transmissibility
        behind an FRF (`read_transmissibility`) is read from the frames
        the FRF was.

        Parameters
        ----------
        name : str or object
            The spectrum, by name or as the object itself.

        Returns
        -------
        Averaging or None
        """
        from .core.averaging import Averaging

        record = self.provenance.get(self.name_of(name), {})
        state = record.get('state')
        if (record.get('verb') not in ('compute_psds', 'compute_cpsds',
                                       'compute_frfs',
                                       'compute_multiple_coherence')
                or not state or state[0] not in ('averaging',
                                                 'averaging+roles')):
            return None
        settings = state[1]
        if state[0] == 'averaging+roles' and settings is not None:
            settings = settings.get('averaging')
        if not settings:
            # no averaging set: each record was its own frame, whole and
            # unwindowed (`TimeHistory._spectral_frame`)
            source = self.get(record.get('source'))
            spectrum = self.get(self.name_of(name))
            samples = (len(source.abscissa) if source is not None
                       else 2 * (len(spectrum.abscissa) - 1))
            return Averaging.for_records(samples)
        known = {key: settings[key] for key in (
            'frame_length', 'overlap', 'window', 'frames', 'start',
            'detrend', 'window_parameter') if key in settings}
        try:
            return Averaging(**known)
        except (TypeError, ValueError):
            return None

    def rms_source(self, name: Any) -> str | None:
        """The name of the time history a computed autospectrum was made
        from, from its provenance, or None when it records none (an
        imported spectrum) or that record is no longer in the project.

        Parameters
        ----------
        name : str or object
            The spectrum, by name or as the object itself.

        Returns
        -------
        str or None
        """
        from .core.data import TimeHistory

        record = self.provenance.get(self.name_of(name), {})
        source = record.get('source')
        if (record.get('verb') != 'compute_psds' or source not in self
                or not isinstance(self[source], TimeHistory)):
            return None
        return source

    def rms_check(self, spectrum: Any, record: int = 0, *,
                  history: Any = None,
                  threshold_db: float | None = None) -> Any:
        """Check one record of an autospectrum against the time history
        it came from (the rms check): the rms from the area under the
        spectrum beside the record's own rms, the gap in dB, and the
        verdict.

        A computed spectrum is checked against the record its
        provenance names, over the frames it was averaged with
        (`averaging_of`), so a record whose averaging has moved since
        is still read as the spectrum saw it. An imported spectrum, or
        one checked against another record, takes `history` and that
        record's own averaging. `Psd.rms_check` does the reading.

        Parameters
        ----------
        spectrum : str or object
            The autospectrum, by name or as the object itself.
        record : int, default 0
            Which record of the spectrum.
        history : str or object, optional
            The time history to check against; the one the spectrum
            was computed from when omitted.
        threshold_db : float, optional
            The gap, in dB either way, beyond which the two disagree;
            `core.rms_check.GAP_DB` when omitted.

        Returns
        -------
        RmsCheck

        Raises
        ------
        ValueError
            When no time history is given and the spectrum records
            none, or when `Psd.rms_check` refuses.
        """
        name = self.name_of(spectrum)
        source = self.rms_source(name)
        if history is None:
            if source is None:
                raise ValueError(
                    f'{name} records no time history it was computed '
                    'from; name the one to check it against')
            history = source
        history_name = self.name_of(history)
        averaging = (self.averaging_of(name) if history_name == source
                     else None)
        return self[name].rms_check(self[history_name], record,
                                    averaging=averaging,
                                    threshold_db=threshold_db)

    def caption_of(self, name: Any, records: int | Sequence[int] = 0, *,
                   specification: Any = None, per_octave: int | None = None,
                   unit_system: Any = None, tone: str | None = None) -> Any:
        """The caption a report plot of a measured record carries, read
        off the record and the project around it (`core.report_caption`):
        a spectrum's, a shock response spectrum's, a sine level's or a
        time history's (`report_caption.caption_kind`).

            print(project.caption_of('Time History PSDs', 2).text())

        A shock response spectrum's run is the time history it was
        computed from, with that run's sample rate and the filters
        applied in the project on the way to it; against a requirement
        each record is judged by the points rule in the polarity drawn
        and in each other polarity the project holds of the same events
        at the same Q and spacing. A sine level's run is the recording
        it was extracted from, its sweep is the tone as the requirement
        specifies it, and its distortion is the check the report's check
        blocks have already made of the tone (`check_blocks.kept`); the
        check rebuilds every tone and is not made for a caption. A time
        history is its own run.

        Every row comes from the project, none is typed. The run is the
        time history the spectrum was computed from, and the stretch of
        it averaged; the window, overlap and frames are the averaging
        the spectrum was made with (`averaging_of`). A banded spectrum
        reads these, and its line spacing and degrees of freedom, from
        the narrowband spectrum it was banded from. The channel number
        and comment come from a channel table that names the channel,
        the one linked with the spectrum or its run first, and the
        global axis from the geometry linked with them, or the Basis
        geometry. An imported spectrum has no run and no averaging the
        project knows of, so its run, window and frames read "not
        recorded" (a block label, where its records carry one, is the
        run): the name an import gave the object is not a run.

        `per_octave` is for a narrowband spectrum drawn on bands without
        being stored banded, as a report block that bands its data
        draws it: the caption is then of the spectrum on those bands,
        compared with the specification on the same bands, and the
        comparison's scale is resolved on the narrowband spectrum, as
        the report resolves it.

        Parameters
        ----------
        name : str or object
            The spectrum, by name or as the object itself.
        records : int or sequence of int, default 0
            The records the plot draws.
        specification : str or object, optional
            The requirement drawn with the spectrum, by name or as the
            object itself.
        per_octave : int, optional
            Bands per octave the spectrum is drawn on, for one banded
            only for the plot.
        unit_system : UnitSystem, optional
            The display units the rms values and ranges are written in.
        tone : str, optional
            For a sine level set, the tone drawn; its first when omitted.

        Returns
        -------
        RecordCaption, SrsCaption, SineCaption or TimeCaption

        Raises
        ------
        TypeError
            If the object is not a measured record a caption reads.
        """
        from .core.report_caption import caption_kind, record_caption

        name = self.name_of(name)
        spectrum = self[name]
        kind = caption_kind(spectrum)
        if kind is None:
            raise TypeError(f'{name!r} is not a measured record a caption '
                            'reads (a spectrum, a shock response spectrum, '
                            'a sine level or a time history)')
        if kind == 'srs':
            return self._srs_caption_of(name, records, specification)
        if kind == 'sine':
            return self._sine_caption_of(name, records, specification, tone)
        if kind == 'time':
            return self._time_caption_of(name, records, unit_system)
        # a banded spectrum is read through the narrowband one it was
        # banded from: the averaging, the run, the lines and the DOF
        # are all that spectrum's
        narrow_name, narrowband, stored_bands = name, None, None
        made = self.provenance.get(name, {})
        if made.get('verb') == 'compute_octave' \
                and isinstance(self.get(made.get('source')), Psd):
            narrow_name = made['source']
            narrowband = self[narrow_name]
            stored_bands = (made.get('params') or {}).get('per_octave')
        averaging = self.averaging_of(narrow_name)
        computed = self.provenance.get(narrow_name, {})
        history_name = (computed.get('source')
                        if computed.get('verb') in ('compute_psds',
                                                    'compute_cpsds')
                        else None)
        history = self.get(history_name) if history_name else None
        if not isinstance(history, TimeHistory):
            history_name, history = None, None
        # an imported spectrum names no run: the object's name is what
        # the import or a person called it, which may be the file's,
        # the channel's or anything else. A block label, where the
        # records carry one, is read by `record_caption`
        run = history_name
        sample_rate, origin = None, 0.0
        if history is not None and len(history.abscissa) > 1:
            sample_rate = history.sample_rate
            origin = float(history.abscissa[0])
        table, geometry = self._caption_surroundings(
            spectrum, records, (name, narrow_name, history_name))
        bound, requirement = self._caption_requirement(specification)
        scale_db = None
        drawn = spectrum
        if per_octave and not is_banded(spectrum):
            from .core.compliance import comparison_scale_db

            # the report's rule (`report._banded_pair`): bands compare
            # only with the same bands, so the specification is banded
            # with the data unless it is on bands already; and the scale
            # is the narrowband one, since detecting it again on the
            # banded copy can round to a different decibel
            if bound is not None:
                scale_db = comparison_scale_db(bound, spectrum)
                if not is_banded(bound):
                    bound = bound.to_octave(int(per_octave))
            drawn, narrowband = spectrum.to_octave(int(per_octave)), spectrum
            per_octave = int(per_octave)
        else:
            # stored banded, or narrowband and drawn so
            per_octave = stored_bands
        return record_caption(
            drawn, records, averaging=averaging, run=run,
            sample_rate=sample_rate, origin=origin, channel_table=table,
            geometry=geometry, narrowband=narrowband, per_octave=per_octave,
            specification=bound, requirement=requirement, scale_db=scale_db,
            unit_system=unit_system)

    def _field_members(self, sources: Any,
                       records: Sequence[int] | None) -> tuple[Any, list[str]]:
        """What `core.field_limit.gather` takes for `sources`, and the
        names of the objects it reads: one name or object (with
        `records`), a list of them (every record of each), or a list of
        (name, record) pairs."""
        if isinstance(sources, (list, tuple)):
            members, names = [], []
            for item in sources:
                if isinstance(item, (list, tuple)):
                    name = self.name_of(item[0])
                    members.append((self[name], int(item[1])))
                else:
                    name = self.name_of(item)
                    members.append(self[name])
                if name not in names:
                    names.append(name)
            return members, names
        name = self.name_of(sources)
        return self[name], [name]

    def field_limit(self, sources: Any, records: Sequence[int] | None = None,
                    *, statistic: str = 'tolerance',
                    coverage: float = _FIELD_COVERAGE,
                    confidence: float = _FIELD_CONFIDENCE,
                    k: float | None = None, sigma_db: float | None = None,
                    band: tuple[float, float] | None = None,
                    max_overshoot_db: float = _FIELD_OVERSHOOT,
                    rms: str = 'exceed',
                    max_breakpoints: int | None = _FIELD_BREAKPOINTS,
                    band_rule: str = _FIELD_BAND_RULE,
                    progress: Any = None,
                    weight: Any = None, adder_db: Any = None,
                    to_ends: bool = False) -> Any:
        """The statistical limit over a set of measured PSDs or SRSs and
        the straight-line envelope over it (`core.field_limit.derive`),
        without adding anything to the project.

        Parameters
        ----------
        sources : str, object, or list
            One PSD or SRS by name or as the object (its records are the
            set), a list of them (every record of each), or a list of
            (name, record) pairs.
        records : sequence of int, optional
            With one source, the records that make the set.
        statistic, coverage, confidence, k, sigma_db, band
            As `core.field_limit.derive` takes them, with its defaults.
        max_overshoot_db, rms, max_breakpoints, band_rule
            As `core.field_limit.fit_envelope` takes them, with its
            defaults; `max_breakpoints` None for no limit.
        progress : callable, optional
            Called with ``(done, total)``.
        weight, adder_db : mapping of str to float, optional
            By source, as `source_limit` takes them.
        to_ends : bool, default False
            Run a limit over banded PSDs to the ends of `band`
            (`core.field_limit.gather`).

        Returns
        -------
        EnvelopeFit
            The envelope, its `limit` the limit and `limit.fieldset` the
            set.
        """
        from .core import field_limit as fl

        if weight or adder_db:
            limit = self.source_limit(
                sources, records, statistic=statistic, coverage=coverage,
                confidence=confidence, k=k, sigma_db=sigma_db, band=band,
                weight=weight, adder_db=adder_db, to_ends=to_ends)
            return fl.fit_envelope(limit, max_overshoot_db, rms,
                                   max_breakpoints=max_breakpoints,
                                   band_rule=band_rule, progress=progress)
        members, _names = self._field_members(sources, records)
        return fl.derive(
            members, records, statistic=statistic, coverage=coverage,
            confidence=confidence, k=k, sigma_db=sigma_db,
            band=None if band is None else tuple(band),
            max_overshoot_db=max_overshoot_db, rms=rms,
            max_breakpoints=max_breakpoints, band_rule=band_rule,
            to_ends=to_ends, progress=progress)

    def source_limit(self, sources: Any, records: Sequence[int] | None = None,
                     *, statistic: str = 'tolerance',
                     coverage: float = _FIELD_COVERAGE,
                     confidence: float = _FIELD_CONFIDENCE,
                     k: float | None = None, sigma_db: float | None = None,
                     band: tuple[float, float] | None = None,
                     weight: Any = None, adder_db: Any = None,
                    to_ends: bool = False) -> Any:
        """The statistical limit alone over records of several sources, each
        with a weight and an uncertainty of its own
        (`core.profile_shape.sourced_limit`), without adding anything to the
        project.

        Parameters
        ----------
        sources, records, statistic, coverage, confidence, k, sigma_db, band
            As `field_limit` takes them.
        weight : mapping of str to float, optional
            A source's weight, by its name; one for a source not named.
        adder_db : mapping of str to float, optional
            Decibels of uncertainty added to a source's records, zero or
            more; none for a source not named.
        to_ends : bool, default False
            As `field_limit` takes it.

        Returns
        -------
        FieldLimit
            `core.field_limit.field_limit` exactly for equal weights and no
            uncertainty.
        """
        from .core import field_limit as fl
        from .core.profile_shape import sourced_limit

        members, names = self._field_members(sources, records)
        if not isinstance(members, list):
            count = members.num_records if records is None else len(records)
            per_record = names * count
        else:
            called = {id(self[name]): name for name in names}
            per_record = [called[id(each[0] if isinstance(each, tuple) else each)]
                          for each in members
                          for _ in range(1 if isinstance(each, tuple)
                                         else each.num_records)]
        return sourced_limit(
            fl.gather(members, records, band=None if band is None else tuple(band),
                      to_ends=to_ends),
            statistic, sources=per_record, coverage=coverage,
            confidence=confidence, k=k, sigma_db=sigma_db,
            weight=dict(weight or {}), adder_db=dict(adder_db or {}))

    def derive_specification(self, sources: Any,
                             records: Sequence[int] | None = None, *,
                             statistic: str = 'tolerance',
                             coverage: float = _FIELD_COVERAGE,
                             confidence: float = _FIELD_CONFIDENCE,
                             k: float | None = None,
                             sigma_db: float | None = None,
                             band: tuple[float, float] | None = None,
                             max_overshoot_db: float = _FIELD_OVERSHOOT,
                             rms: str = 'exceed',
                             max_breakpoints: int | None = _FIELD_BREAKPOINTS,
                             band_rule: str = _FIELD_BAND_RULE,
                             margin_db: float = 0.0,
                             dof: str | None = None,
                             name: str | None = None,
                             progress: Any = None,
                             weight: Any = None, adder_db: Any = None,
                    to_ends: bool = False) -> str:
        """Write the specification a set of measured PSDs or SRSs gives
        (Derive Specification): the limit over the set, the
        straight-line envelope over the limit, and `margin_db` added,
        as a `Specification` at the breakpoints for PSDs or a
        `ShockSpecification` for SRSs (`EnvelopeFit.specification`).

        Parameters
        ----------
        sources, records, statistic, coverage, confidence, k, sigma_db,
        band, max_overshoot_db, rms, max_breakpoints, band_rule
            As `field_limit` takes them.
        margin_db : float, default 0
            Decibels added to every breakpoint, on the set's convention
            (10 log10 for a PSD, 20 log10 for an SRS).
        dof : str, optional
            The DOF the specification is written at; the set's own when
            it has one.
        name : str, optional
            What to call it; the first source's name followed by
            'Derived Specification' when omitted.
        progress : callable, optional
            Called with ``(done, total)``.
        weight, adder_db : mapping of str to float, optional
            By source, as `source_limit` takes them.
        to_ends : bool, default False
            Run a limit over banded PSDs to the ends of `band`
            (`core.field_limit.gather`).

        Returns
        -------
        str
            The name it was added under, unique within the project (a
            name already taken gets a numbered suffix).
        """
        settings = {'statistic': statistic, 'coverage': coverage,
                    'confidence': confidence, 'k': k, 'sigma_db': sigma_db,
                    'band': None if band is None else list(band),
                    'max_overshoot_db': max_overshoot_db, 'rms': rms,
                    'max_breakpoints': max_breakpoints, 'band_rule': band_rule}
        # (name, value) pairs, so a renamed source is followed; said only
        # where there are any, so a recipe without them reads as it did
        settings.update({key: [[str(each), float(value)] for each, value
                               in dict(held).items()]
                         for key, held in (('weight', weight),
                                           ('adder_db', adder_db)) if held})
        if to_ends:
            settings['to_ends'] = True
        fit = self.field_limit(sources, records, progress=progress,
                               **settings)
        spec = fit.specification(margin_db=margin_db, dof=dof)
        _members, names = self._field_members(sources, records)
        listed = ([list(item) if isinstance(item, (list, tuple))
                   else self.name_of(item) for item in sources]
                  if isinstance(sources, (list, tuple)) else names[0])
        params = {'sources': listed,
                  'records': None if records is None else
                  [int(r) for r in records],
                  **settings, 'margin_db': float(margin_db), 'dof': dof}
        return self._derive(names[0], spec,
                            name or f'{names[0]} Derived Specification',
                            recipe=('derive_specification', params))

    def _caption_surroundings(self, data: Any, records: Any,
                              members: Sequence[str | None]) -> tuple[Any, Any]:
        """(channel table, geometry) for a caption of `records` of
        `data`. The table and the geometry linked with any of `members`
        (the record, what it was made from, its run) come first, since a
        project can hold two tests' tables; then any table that names a
        channel drawn, and the Basis geometry."""
        from .core.report import resolve_binding

        linked: list[str] = []
        for member in members:
            if member:
                linked.extend(self.object_group_of(member) or [])
        candidates = linked + [other for other in self.names
                               if other not in linked]
        wanted = ([int(records)] if np.ndim(records) == 0
                  else [int(record) for record in records])
        dofs = {str(data.response_dof[record]) for record in wanted
                if 0 <= record < data.num_records}
        table = next((self[other] for other in candidates
                      if isinstance(self[other], ChannelTable)
                      and dofs & set(self[other].dof_strings())), None)
        geometry = next((self[other] for other in linked
                         if isinstance(self[other], Geometry)), None)
        if geometry is None:
            basis = resolve_binding('@basis:Geometry', self, self.object_groups)
            geometry = self.get(basis) if basis else None
        return table, geometry

    def _caption_requirement(self, specification: Any) -> tuple[Any, Any]:
        """(requirement, its name in the project) for a caption, given
        by name or as the object; (None, None) for none."""
        if specification is None:
            return None, None
        bound = (self[specification] if isinstance(specification, str)
                 else specification)
        return bound, next((other for other, obj in self.items()
                            if obj is bound), None)

    def _made_from(self, name: str, verb: str) -> str | None:
        """The time history `name` was made from by `verb`, from its
        provenance, or None (an import, or a source since removed)."""
        made = self.provenance.get(name, {})
        source = made.get('source')
        if made.get('verb') == verb and isinstance(self.get(source),
                                                   TimeHistory):
            return source
        return None

    def _filters_on_the_way(self, run: str) -> tuple[str, ...]:
        """Each filter applied in the project on the way to `run`, the
        first applied first, in words: the setting recorded when the
        filtered record was made, its order and its zero-phase pass
        (`filter_data`)."""
        from .core.filters import Filtering

        out: list[str] = []
        seen: set[str] = set()
        current = run
        while current and current not in seen:
            seen.add(current)
            made = self.provenance.get(current) or {}
            if made.get('verb') == 'filter_data':
                state = made.get('state') or (None, None)
                try:
                    setting = Filtering(**state[1])
                except (TypeError, ValueError):
                    out.append('a filter whose setting is not recorded')
                else:
                    out.append(f'{setting.describe()}, order '
                               f'{setting.order}, zero phase')
            current = made.get('source')
        return tuple(reversed(out))

    def _srs_caption_of(self, name: str, records: Any,
                        specification: Any) -> Any:
        """`caption_of` for a shock response spectrum."""
        from .core.report_caption import caption_kind, srs_caption

        srs = self[name]
        run = self._made_from(name, 'compute_srs')
        history = self.get(run) if run else None
        sample_rate = None
        if history is not None and len(history.abscissa) > 1:
            try:
                sample_rate = history.sample_rate
            except ValueError:
                sample_rate = None      # not evenly sampled: no one rate
        made = self.provenance.get(name, {})
        # the other polarities of the same events: computed from the
        # same run over the same windows, at the same Q and spacing
        polarities: list[Any] = []
        if run is not None:
            for other, obj in self.items():
                theirs = self.provenance.get(other, {})
                if (other != name and caption_kind(obj) == 'srs'
                        and theirs.get('verb') == 'compute_srs'
                        and theirs.get('source') == run
                        and theirs.get('state') == made.get('state')
                        and obj.q == srs.q and obj.kind != srs.kind
                        and obj.num_records == srs.num_records
                        and np.array_equal(obj.abscissa, srs.abscissa)
                        and all(obj.kind != held.kind
                                for held in polarities)):
                    polarities.append(obj)
        order = ('maximax', 'positive', 'negative')
        polarities.sort(key=lambda obj: (order.index(obj.kind)
                                         if obj.kind in order else len(order)))
        table, geometry = self._caption_surroundings(srs, records,
                                                     (name, run))
        bound, requirement = self._caption_requirement(specification)
        return srs_caption(
            srs, records, run=run, sample_rate=sample_rate,
            filters=None if run is None else self._filters_on_the_way(run),
            channel_table=table, geometry=geometry, specification=bound,
            requirement=requirement, polarities=polarities)

    def _sine_caption_of(self, name: str, records: Any, specification: Any,
                         tone: str | None) -> Any:
        """`caption_of` for a sine level or a set of them."""
        from .core.report_caption import sine_caption
        from .core.sine import SineLevelSet
        from .report.check_blocks import Refusal, kept

        levels = self[name]
        run = self._made_from(name, 'extract_sine')
        bound, _requirement = self._caption_requirement(specification)
        if bound is None and run is not None:
            # the requirement the levels were extracted against
            spec_name = (self.provenance[name].get('params') or {}).get(
                'specification')
            bound = self.get(spec_name) if spec_name else None
        level = levels
        if isinstance(levels, SineLevelSet) and levels.levels:
            level = levels.tone(tone) if tone else levels.levels[0]
        table, geometry = (self._caption_surroundings(level, records,
                                                      (name, run))
                           if not isinstance(level, SineLevelSet)
                           else (None, None))
        # the distortion check already made of this tone over the run
        # the levels came from; a check of another recording is not
        # this level's
        distortion = None
        if (run is not None and bound is not None
                and not isinstance(level, SineLevelSet)):
            reading = kept('distortion',
                           {'source': self[run], 'specification': bound,
                            'measured': levels},
                           {'tone': level.tone})
            if reading is not None:
                distortion = (reading.reason if isinstance(reading, Refusal)
                              else reading)
        return sine_caption(levels, records, tone=tone, run=run,
                            channel_table=table, geometry=geometry,
                            specification=bound, distortion=distortion)

    def _time_caption_of(self, name: str, records: Any,
                         unit_system: Any) -> Any:
        """`caption_of` for a time history, which is its own run."""
        from .core.report_caption import time_caption

        history = self[name]
        table, geometry = self._caption_surroundings(history, records,
                                                     (name,))
        return time_caption(history, records, run=name, channel_table=table,
                            geometry=geometry, unit_system=unit_system)

    def compute_octave(self, source: Any, per_octave: int | None = None, *,
                       records: Sequence[int] | None = None) -> str:
        """Integrate a spectrum onto proportional octave bands (Compute
        Octave Bands). A specification's warning and abort limits are
        banded the same way.

        The total power is unchanged; it is only arranged in bands, the
        way such a spectrum is usually read.

        Parameters
        ----------
        source : str or object
            The object to read, by name or as the object itself.
        per_octave : int, optional
            Bands per octave. Defaults to `core.octave.PER_OCTAVE`, 6.
        records : sequence of int, optional
            Which of the source's records to read, by index from zero,
            such as the ones picked in the tree. Every record when
            omitted; a refresh reads the same ones.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        from .core.octave import PER_OCTAVE

        per_octave = PER_OCTAVE if per_octave is None else int(per_octave)
        source = self.name_of(source)
        return self._derive(
            source, self._picked(self[source], records).to_octave(per_octave),
            f'{source} 1/{per_octave} Octave',
            recipe=('compute_octave', self._with_records({'per_octave': per_octave}, records)))

    def make_realizable(self, source: Any, *, name: str | None = None,
                        tolerance: float | None = None,
                        keep_diagonal: bool = True,
                        records: Sequence[int] | None = None,
                        progress: Any = None) -> str:
        """Repair a cross-spectral matrix to the nearest realizable one
        (Make Realizable in the Realizability reading), and add the
        result beside it.

        At every line where the matrix is not Hermitian and positive
        semi-definite, so that no set of signals has it, the nearest
        matrix that is replaces it (`Psd.made_realizable`); the lines
        that pass are unchanged. Holding the diagonal, the default, the
        autospectra stay exactly as written and only the cross terms
        move. `Psd.realizability` on the source says what moved and by
        how much.

        Parameters
        ----------
        source : str or object
            The CSD or specification, by name or as the object itself.
        name : str, optional
            What to call the result. Defaults to the source's name
            followed by 'Realizable'.
        tolerance : float, optional
            How far below zero the smallest eigenvalue of the coherence
            matrix may lie, as a fraction of the largest;
            `core.matrix_checks.REALIZABLE_TOLERANCE` when omitted.
        keep_diagonal : bool, default True
            Hold the autospectra where they are.
        progress : callable, optional
            Called with ``(done, total)`` as the repair goes on. The
            app's progress bar uses it; a script can print it.
        records : sequence of int, optional
            Which of the source's records to read, by index from zero,
            such as the ones picked in the tree. Every record when
            omitted; a refresh reads the same ones.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.

        Raises
        ------
        ValueError
            If the object has no cross terms or its matrix is
            incomplete, if no line could be judged, or if it is
            realizable already, in which case there is nothing to
            repair.
        """
        from .core.matrix_checks import REALIZABLE_TOLERANCE, made_realizable

        tolerance = (REALIZABLE_TOLERANCE if tolerance is None
                     else float(tolerance))
        source = self.name_of(source)
        repaired, reading = made_realizable(
            self[source], records, tolerance=tolerance, keep_diagonal=keep_diagonal,
            progress=progress)
        if not reading.judged.any():
            raise ValueError(f'{source!r}: no line could be judged, so there '
                             'is nothing to repair; '
                             + '; '.join(reading.notes))
        if reading.realizable:
            raise ValueError(f'{source!r} is realizable at every line; '
                             'there is nothing to repair')
        return self._derive(
            source, repaired, name or f'{source} Realizable',
            recipe=('make_realizable', self._with_records(
                {'tolerance': tolerance, 'keep_diagonal': bool(keep_diagonal)}, records)))

    def compute_frfs(self, source: Any, method: str = 'Hv', *,
                     records: Sequence[int] | None = None) -> str:
        """Compute frequency response functions from a time history
        (Compute FRFs), one for each response and drive, over the
        frames a PSD uses.

        The three estimators differ only in where the noise is assumed
        to be. The method is put in the result's name, since two FRF
        sets from one history differ in nothing else a reader can see.

        If the history has no averaging set, the frames are detected the
        same way the coherence detects them, so the FRFs and the
        coherence come from the same frames. The detected averaging is
        stored on the history.

        Parameters
        ----------
        source : str or object
            The object to read, by name or as the object itself.
        method : str, default 'Hv'
            Which estimator: 'Hv', 'H1' or 'H2'.
        records : sequence of int, optional
            Which of the source's records to read, by index from zero,
            such as the ones picked in the tree. Every record when
            omitted; a refresh reads the same ones.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        source = self.name_of(source)
        borrowed = self._borrow_averaging(source)
        history = self._working(source)
        if borrowed is not None:
            history.averaging = borrowed
        if history.averaging is None:
            history.averaging = history.suggest_averaging()
        return self._derive(source, self._picked(history, records).compute_frfs(method=method),
                            f'{source} {method} FRFs',
                            recipe=('compute_frfs',
                                    self._with_records({'method': method}, records)))

    def reprocess_modal_test(self, source: Any, method: str = 'H1', *,
                             force: float | None = None,
                             exponential: float | None = None,
                             block: int | None = None,
                             captures: Sequence[int] | None = None,
                             shaker_window: str | None = None,
                             name: str | None = None) -> tuple[str, str]:
        """Estimate a Modal Test measurement's FRFs and coherence again from
        its frames, with the estimator, windows, block and frames chosen
        (`core.modal_test.reprocess`), into two new objects beside the
        frames; the run's own FRFs are left as they are.

        Parameters
        ----------
        source : str or object
            A measurement's frames (a converted Modal Test run's
            'Measurement k frames').
        method : str, default 'H1'
            'H1', 'H2' or 'Hv'.
        force : float, optional
            The force window's width as a fraction of the block, on the
            references.
        exponential : float, optional
            The exponential window's end value, on every channel.
        block : int, optional
            Samples of each frame to use, from its first.
        captures : sequence of int, optional
            Which frames, by capture number from 0; every frame when
            omitted.
        shaker_window : str, optional
            A window on every channel instead of the transient ones.
        name : str, optional
            What to call the FRFs; the coherence takes the same name with
            'coherence' in place of 'FRFs'. Defaults to the source's name
            followed by the estimator.

        Returns
        -------
        (str, str)
            The names the FRFs and the coherence were added under.

        Raises
        ------
        ValueError
            In the core's words, for what `core.modal_test.reprocess`
            refuses.
        """
        from .core.modal_test import reprocess

        source = self.name_of(source)
        frf, coherence = reprocess(self[source], method=method, force=force,
                                   exponential=exponential, block=block,
                                   captures=captures, shaker_window=shaker_window)
        base = name or f'{source} {method}'
        made = self._derive(source, frf, f'{base} FRFs' if name is None else base)
        said = (f'{base} coherence' if name is None
                else base.replace('FRFs', 'coherence') if 'FRFs' in base
                else f'{base} coherence')
        return made, self._derive(source, coherence, said)

    def read_transmissibility(self, name: Any, record: int = 0) -> Any:
        """The ASD-ratio transmissibility behind one record of an FRF,
        beside its H1, with H1's coherence and random error.

        The FRF must have been computed in this project from a time
        history (Compute FRFs), against one reference. The reading is
        made from that history, for the record's response and reference,
        with the averaging the FRF was computed with (`averaging_of`),
        so it is of the frames the FRF was. Its H1 is the H1 of that
        pair whichever estimator the FRF used; the ratio, the coherence
        and the error are what `TimeHistory.read_transmissibility` says.

        Parameters
        ----------
        name : str or object
            The FRF, by name or as the object itself.
        record : int, default 0
            Which record of the FRF.

        Returns
        -------
        TransmissibilityReading
            H1, the ASD ratio and the coherence at every line, in SI,
            with the frames and the averages.

        Raises
        ------
        ValueError
            If the object is not an FRF computed from a time history in
            this project, or it was computed against more than one
            reference, where a ratio of two autospectra would credit one
            input with what several caused.
        """
        from .core.data import channel_quantities

        name = self.name_of(name)
        frf = self[name]
        provenance = self.provenance.get(name, {})
        source = self.get(provenance.get('source'))
        if (not isinstance(frf, Frf)
                or provenance.get('verb') != 'compute_frfs'
                or not isinstance(source, TimeHistory)):
            raise ValueError(
                f'{name!r} is not an FRF computed from a time history in '
                'this project, so there are no autospectra behind it to '
                'divide')
        references = sorted({str(dof) for dof in frf.reference_dof})
        if len(references) != 1:
            raise ValueError(
                f'{name!r} was computed against {len(references)} '
                'references; the ASD ratio is one response over one '
                'input, and with several it would credit one with what '
                'all of them caused')
        record = int(record)
        response = str(frf.response_dof[record])
        reference = str(frf.reference_dof[record])
        dimension = str(frf.ordinate_dim[record])
        if '/' in dimension:
            # (DOF, quantity) pairs, so a drive point's accelerometer and
            # its force gauge are not taken one for the other
            out, into = channel_quantities(dimension)
            response_channel: Any = (response, out)
            reference_channel: Any = (reference, into)
        else:
            response_channel, reference_channel = response, reference
        return source.read_transmissibility(
            response_channel, reference_channel,
            averaging=self.averaging_of(name))

    def read_partial_coherence(self, name: Any, *,
                               progress: Any = None) -> Any:
        """Which drive explains each response, and whether the drives
        were independent: the partial, reference and virtual coherence
        (`core.partial_coherence`).

        `name` is a time history, read against its reference channels
        with its own averaging, or a multiple coherence computed in this
        project (Compute Multiple Coherence), read from its history with
        the averaging it was computed with (`averaging_of`), so the
        reading's multiple coherence is that object's.

        Parameters
        ----------
        name : str or object
            The time history or the multiple coherence, by name or as
            the object itself.
        progress : callable, optional
            Called with ``(0, core.progress.BUSY)`` as the work starts,
            which cannot count its own stages; the app's progress bar
            uses it.

        Returns
        -------
        PartialCoherence
            Every response against every reference, at every line.

        Raises
        ------
        ValueError
            If the object is neither, or the history has no reference or
            no response channels, or no more averages than references.
        """
        from .core.data import MultipleCoherence
        from .core.progress import Ticker

        Ticker(progress).busy()
        name = self.name_of(name)
        data = self[name]
        if isinstance(data, TimeHistory):
            return data.read_partial_coherence()
        provenance = self.provenance.get(name, {})
        source = self.get(provenance.get('source'))
        if (not isinstance(data, MultipleCoherence)
                or provenance.get('verb') != 'compute_multiple_coherence'
                or not isinstance(source, TimeHistory)):
            raise ValueError(
                f'{name!r} is neither a time history nor a multiple '
                'coherence computed from one in this project, so there are '
                'no spectra behind it to condition')
        return source.read_partial_coherence(
            averaging=self.averaging_of(name))

    def compute_multiple_coherence(self, source: Any, *,
                                   records: Sequence[int] | None = None) -> str:
        """Compute the multiple coherence from a time history (Compute
        Multiple Coherence): how much of each response the drives
        account for.

        It is averaged over frames. If the history has no averaging set,
        the frames are detected and stored on the history. Computed from
        the whole record as one frame, the drives would fit every
        response exactly and the coherence would be 1.0 at every line,
        which says nothing about the measurement.

        Parameters
        ----------
        source : str or object
            The object to read, by name or as the object itself.
        records : sequence of int, optional
            Which of the source's records to read, by index from zero,
            such as the ones picked in the tree. Every record when
            omitted; a refresh reads the same ones.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        source = self.name_of(source)
        borrowed = self._borrow_averaging(source)
        history = self._working(source)
        if borrowed is not None:
            history.averaging = borrowed
        if history.averaging is None:
            history.averaging = history.suggest_averaging()
        return self._derive(source, self._picked(history, records).compute_multiple_coherence(),
                            f'{source} Multiple Coherence',
                            recipe=('compute_multiple_coherence',
                                    self._with_records({}, records)))

    def compute_srs(self, source: Any, *,
                    per_octave: int | None = None,
                    q: float | None = None,
                    kind: str = 'maximax',
                    low: float | None = None,
                    high: float | None = None,
                    records: Sequence[int] | None = None) -> str:
        """Compute shock response spectra from a time history's shocks
        (Compute SRS), one curve per channel per event.

        The events are the ones marked on the history. They are detected,
        and marked on the history, only when it has no shocks marked and
        no averaging set and is not a transient specification. A record
        read as frames already says where its events are (in a transient
        run each playing is one frame), and a specification is one
        playing by definition. A record filtered in this project takes
        its events from the recording it was filtered from, which is
        where they are detected (`detect_shocks`), and its spectrum stops
        at the low-pass corner it came through (`srs_ceiling`).

        Parameters
        ----------
        source : str or object
            The object to read, by name or as the object itself.
        per_octave : int, optional
            Natural-frequency lines per octave. Defaults to 12.
        q : float, optional
            The oscillator amplification, Q = 1/(2ζ). Defaults to 10
            (5% damping), the usual value for shock tests.
        kind : str, default 'maximax'
            Which peak each oscillator reports: 'maximax' (largest
            magnitude of either sign), 'positive' or 'negative'.
        low, high : float, optional
            The natural-frequency band, in Hz, to reach a requirement's
            own. Default to the record's (`TimeHistory.srs_band`) and
            `srs_ceiling`.
        records : sequence of int, optional
            Which of the source's records to read, by index from zero,
            such as the ones picked in the tree. Every record when
            omitted; a refresh reads the same ones.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.

        Raises
        ------
        ValueError
            For a `low` under a quarter cycle of the shortest window, a
            `high` above the Nyquist frequency, or a `high` above a
            low-pass the record came through.
        """
        # Detection is the last resort. Set loose on a transient run, whose
        # playings are its averaging, the detector found thirty-one
        # events where there were six, and a target (one playing by
        # definition) was being cut into three.
        from .core.data import TransientSpecification

        source = self.name_of(source)
        history = self._working(source)
        if (not history.shocks and history.averaging is None
                and not isinstance(history, TransientSpecification)):
            from .core.shocks import suggest

            recording = self._recording_of(source)
            # on a filtered record the detector's floor sinks with the
            # noise taken out, and ordinary noise then clears it: 13
            # events where the plate's shock file holds 4
            if not recording.shocks and recording.averaging is None:
                recording.shocks = suggest(recording)
            history.shocks = recording.shocks
        self._check_srs_band(source, low, high)
        band = {key: float(value) for key, value in (('low', low), ('high', high))
                if value is not None}
        # the analysis choices are parameters of the act, recorded in
        # the recipe like integrate's drift corner — a refresh after
        # the windows move recomputes at the same Q, spacing and kind
        return self._derive(source,
                            self._picked(history, records).compute_srs(
                                per_octave=per_octave, q=q, kind=kind,
                                low=band.get('low'),
                                high=band.get('high', self.srs_ceiling(source))),
                            f'{source} SRS',
                            recipe=('compute_srs', self._with_records(
                                {'per_octave': per_octave, 'q': q, 'kind': kind, **band},
                                records)))

    def _check_srs_band(self, source: str, low: float | None,
                        high: float | None) -> None:
        """Refuse a band a record cannot be read over. An oscillator
        peaks a quarter cycle after a pulse, so a window holding a quarter
        cycle of the lowest line reads it true: a 26 ms window on a lone
        half-sine read 20 Hz as the whole record does, 10 Hz within 0.2 dB
        and 5 Hz 2 to 3 dB low."""
        history = self[source]
        if low is not None:
            shortest = 1.0 / history.srs_band()[0]
            floor = 1.0 / (4.0 * shortest)
            if low < floor:
                raise ValueError(
                    f'{source}\'s shortest window, {1e3 * shortest:.4g} ms, reads an SRS '
                    f'down to {floor:.4g} Hz; {low:g} Hz needs a window of at least '
                    f'{1e3 / (4.0 * low):.4g} ms')
        if high is not None:
            rate = history.sample_rate
            if high > rate / 2.0:
                raise ValueError(f'{high:g} Hz is above the Nyquist frequency of '
                                 f'{source}, {rate / 2.0:g} Hz')
            corner = self._low_pass_of(source)
            if corner is not None and high > corner:
                raise ValueError(
                    f'{source} is low-passed at {corner:g} Hz, and its SRS stops there; '
                    'read the band above it from the recording')

    def _recording_of(self, name: str) -> Any:
        """The record `name` was filtered from, through any number of
        filters; `name`'s own object when it was not filtered. To work with
        (`_working`)."""
        seen = set()
        while name not in seen:
            seen.add(name)
            made = self.provenance.get(name) or {}
            if made.get('verb') != 'filter_data' or made.get('source') not in self:
                break
            name = made['source']
        return self._working(name)

    def srs_ceiling(self, name: Any) -> float | None:
        """The highest natural frequency a record's SRS can be read to,
        in Hz, when a low-pass on its way sets it: the lowest corner of
        the filters applied in this project on the way to the record, as
        recorded when each was applied (`_filters_on_the_way` reads the
        same record). None when no low-pass did, or when the corner is
        above the top of the record's own band (`TimeHistory.srs_band`).

        The filter is zero phase, so it takes 6 dB at its corner, and a
        response above it is gone: a 1500 Hz ring read 22 dB low on a
        record low-passed at 1024 Hz, with no sign of it on the curve.

        Parameters
        ----------
        name : str or object
            The record.

        Returns
        -------
        float or None
        """
        name = self.name_of(name)
        corner = self._low_pass_of(name)
        return corner if corner is not None and corner < self[name].sample_rate / 5.0 else None

    def _low_pass_of(self, name: str) -> float | None:
        """The lowest low-pass corner on the way to a record, in Hz, or
        None when it came through none."""
        corners, seen = [], set()
        current = name
        while current and current not in seen:
            seen.add(current)
            made = self.provenance.get(current) or {}
            if made.get('verb') == 'filter_data':
                state = made.get('state') or (None, None)
                high = state[1].get('high') if isinstance(state[1], Mapping) else None
                if high is not None:
                    corners.append(float(high))
            current = made.get('source')
        return min(corners) if corners else None

    def detect_shocks(self, source: Any, *, records: Sequence[int] | None = None) -> int:
        """Find the events in a time history and mark them on it (Detect
        in the shock view). Returns how many were found.

        Any events already marked are replaced. Mark the events on the
        recording before filtering it: every object derived from the
        recording then carries them, because `core.filters` copies the
        marks onto what it makes. `compute_srs` detects events only when
        a record has none, so if the filtered record were the first to
        be detected, the recording itself would be left unmarked.

        Parameters
        ----------
        source : str or object
            The object to read, by name or as the object itself.
        records : sequence of int, optional
            Which of the source's records to read, by index from zero,
            such as the ones picked in the tree. Every record when
            omitted; a refresh reads the same ones.

        Returns
        -------
        int
            How many events were found and marked on the record.
        """
        # The verb the API was missing (Brandon, 2026-08-25): the shock
        # workflow filters first, and detection inside compute_srs then
        # happened on the filtered record and left the recording unmarked.
        source = self.name_of(source)
        from .core.shocks import find

        self.check_not_issued(source)
        history = self[source]
        # the events are the history's, found in the channels picked
        history.shocks = find(self._picked(history, records))
        return len(history.shocks or ())

    def filter_data(self, source: Any, *, records: Sequence[int] | None = None) -> str:
        """Filter a time history with its own filter settings (Apply
        Filter in the filter view), every channel at zero phase so the
        peaks stay where they are.

        The settings are the history's `filtering`, set in the filter
        view as a low-, high- or band-pass. When none is set, the
        suggested low-pass (a tenth of the sample rate, order 4) is
        stored on the history and used, the way `compute_frfs` uses a
        suggested averaging, so this works before the filter view has
        been opened.

        Parameters
        ----------
        source : str or object
            The object to read, by name or as the object itself.
        records : sequence of int, optional
            Which of the source's records to read, by index from zero,
            such as the ones picked in the tree. Every record when
            omitted; a refresh reads the same ones.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        source = self.name_of(source)
        history = self._working(source)
        if history.filtering is None:
            history.filtering = history.suggest_filtering()
        return self._derive(source, self._picked(history, records).filter(),
                            f'{source} Filtered',
                            recipe=('filter_data', self._with_records({}, records)))

    def resample(self, source: Any, rate: float, *, anti_alias: bool = True,
                 order: int | None = None,
                 records: Sequence[int] | None = None) -> str:
        """Take a time history to a lower sample rate (Apply Resample in
        the resample view) and add the result beside it.

        Every channel goes through the zero-phase anti-alias low-pass
        and then every q-th sample is kept (`TimeHistory.resample`,
        which says what the filter is). The resample view shows what
        the resampling does to a channel's spectrum before it is made.

        Parameters
        ----------
        source : str or object
            The time history, by name or as the object itself.
        rate : float
            The new sample rate, in Hz, a whole division of the
            record's.
        anti_alias : bool, default True
            Filter before decimating.
        order : int, optional
            The anti-alias filter's design order,
            `core.resample.ORDER` when omitted.
        records : sequence of int, optional
            Which of the source's records to read, by index from zero,
            such as the ones picked in the tree. Every record when
            omitted; a refresh reads the same ones.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        # The reading had no apply and no verb (2026-10-28): a script
        # could make the record but the app could not, and a record a
        # script made had no provenance. Processing is select, see, set,
        # apply (principle 13).
        source = self.name_of(source)
        history = self[source]
        made = self._picked(history, records).resample(float(rate), anti_alias=anti_alias,
                                                       order=order)
        return self._derive(source, made, f'{source} at {rate:g} Hz',
                            recipe=('resample', self._with_records({
                                'rate': float(rate),
                                'anti_alias': bool(anti_alias),
                                'order': order}, records)))

    def rescale(self, source: Any, factor: float | None = None, *,
                recorded_sensitivity: float | None = None,
                correct_sensitivity: float | None = None,
                records: Sequence[int] | None = None) -> str:
        """Multiply some or all of a time history's records by a factor
        (Apply in Rescale) and add the result beside it.

        The factor is given outright, or as the sensitivity the data was
        recorded with and the correct one, in the same units, for a
        record taken with the wrong sensitivity: the factor is then
        recorded over correct (`core.rescale.sensitivity_factor`). The
        records not picked are copied unchanged, and the result keeps
        the source's clock, channels, averaging and shock windows, so it
        stands in for the source in whatever was computed from it. The
        channel table is not changed; a sensitivity wrong there as well
        is corrected in the table.

        Parameters
        ----------
        source : str or object
            The time history, by name or as the object itself.
        factor : float, optional
            What the records are multiplied by; negative flips their
            sign.
        recorded_sensitivity, correct_sensitivity : float, optional
            The sensitivity the data was recorded with and the correct
            one, given together in place of `factor`.
        records : sequence of int, optional
            Which records, counting from zero; every record when omitted.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.

        Raises
        ------
        ValueError
            When neither or both of a factor and the two sensitivities
            are given, a sensitivity is not above zero, the factor is
            zero or not finite, or a record is not in the history.
        TypeError
            When the source is not a time history.
        """
        from .core.rescale import chosen_records

        # Brandon, 2026-11-12: data recorded with the wrong sensitivity
        # had no way to be corrected. A verb rather than a rescale on
        # editing the table's sensitivity, which can mean "recorded with
        # this" or "the next test uses this", and only the first should
        # touch the data.
        factor = _rescale_factor(factor, recorded_sensitivity, correct_sensitivity)
        source = self.name_of(source)
        history = self[source]
        if not isinstance(history, TimeHistory):
            raise TypeError(f'{source!r} is not a time history')
        made = history.rescale(factor, records)
        kept = None if records is None else chosen_records(history, records)
        return self._derive(source, made, f'{source} Rescaled',
                            recipe=('rescale', {'factor': factor, 'records': kept}))

    def filter_histories(self, *sources: Any, filtering: Any = None) -> list[str]:
        """Filter several time histories the same way (Apply Filter with
        several picked), each copy added as `filter_data` adds one, and
        the copies put in an object group of their own.

        Every history is filtered before any copy is added, so one that
        cannot be filtered (an edge above its Nyquist frequency, a sample
        that is not a number) adds nothing, and names the history. The
        sources' values are left as they were; the filter is stored on
        each as its `filtering`, which is what its copy refreshes from.

        The group is named for the sources' group with " Filtered" added
        (an imported file's histories share a group named for the file),
        or "Filtered" and a number when they share no named group. A
        filtered test set and a filtered model set are then two groups,
        which `time_history_sets` splits for a time comparison.

        Parameters
        ----------
        *sources : str or object
            Two or more time histories. Every record of each is filtered.
        filtering : Filtering, optional
            The filter, as `TimeHistory.filtering` holds it. The first
            history's own when omitted, or the suggested low-pass when it
            has none.

        Returns
        -------
        list of str
            The copies' names, in the order of the sources.

        Raises
        ------
        ValueError
            When fewer than two histories are given, one is not a time
            history, or one cannot be filtered.
        """
        names = self._batch_sources(sources)
        if filtering is None:
            first = self[names[0]]
            filtering = first.filtering or first.suggest_filtering()
        made = []
        for name in names:
            try:
                made.append(self[name].filter(filtering))
            except ValueError as error:
                raise ValueError(f'{name}: {error}') from None
        kept = [name for name in names if self.issued_as(name) is None
                and self[name].filtering != filtering]
        # the filter stated is set on each, which is an edit of it
        self.check_not_issued(*kept)
        for name in kept:
            self[name].filtering = filtering
        return self._add_batch(names, made, 'Filtered',
                               [('filter_data', {}) for _ in names])

    def rescale_histories(self, *sources: Any, factor: float | None = None,
                          recorded_sensitivity: float | None = None,
                          correct_sensitivity: float | None = None,
                          records: Mapping[str, Sequence[int]] | None = None) -> list[str]:
        """Rescale several time histories by one factor (Apply in Rescale
        with several picked), each copy added as `rescale` adds one, and
        the copies put in an object group of their own.

        Every history is rescaled before any copy is added, so one that
        cannot be (a record it does not have) adds nothing, and names the
        history. The sources are left as they were. The group is named as
        `filter_histories` names its own, with " Rescaled".

        Parameters
        ----------
        *sources : str or object
            Two or more time histories.
        factor : float, optional
            What the records are multiplied by; negative flips their sign.
        recorded_sensitivity, correct_sensitivity : float, optional
            The sensitivity the data was recorded with and the correct
            one, given together in place of `factor`.
        records : mapping of str to sequence of int, optional
            The records of each history to rescale, by name, counting
            from zero, such as the ones picked in the tree. A history not
            named, or every history when omitted, has all its records
            rescaled.

        Returns
        -------
        list of str
            The copies' names, in the order of the sources.

        Raises
        ------
        ValueError
            When fewer than two histories are given, one is not a time
            history, records are given for a history not among them, or
            the factor or a record is refused as `rescale` refuses it.
        """
        from .core.rescale import chosen_records

        factor = _rescale_factor(factor, recorded_sensitivity, correct_sensitivity)
        names = self._batch_sources(sources)
        picks = {self.name_of(name): list(each) for name, each in (records or {}).items()}
        strays = [name for name in picks if name not in names]
        if strays:
            raise ValueError(f'records are given for {strays[0]}, which is not being rescaled')
        made, recipes = [], []
        for name in names:
            history, chosen = self[name], picks.get(name)
            try:
                made.append(history.rescale(factor, chosen))
                kept = None if chosen is None else chosen_records(history, chosen)
            except ValueError as error:
                raise ValueError(f'{name}: {error}') from None
            recipes.append(('rescale', {'factor': factor, 'records': kept}))
        return self._add_batch(names, made, 'Rescaled', recipes)

    def _batch_sources(self, sources: Sequence[Any]) -> list[str]:
        """The names of the histories a batch runs on, each once, refused
        unless there are two or more and every one is a time history."""
        names = list(dict.fromkeys(self.name_of(each) for each in sources))
        if len(names) < 2:
            raise ValueError('pick two or more time histories; one is filtered or rescaled '
                             'on its own')
        others = [name for name in names if not isinstance(self[name], TimeHistory)]
        if others:
            raise ValueError(f'{others[0]} is not a time history')
        return names

    def _add_batch(self, names: list[str], made: list[Any], word: str,
                   recipes: list[tuple[str, dict[str, Any]]]) -> list[str]:
        """Each copy added under `<source> <word>` with its own recipe,
        so it refreshes from its own source, and the copies linked into a
        new group rather than their sources' (`_batch_group_name`)."""
        group = self._batch_group_name(names, word)
        added = [self._derive(name, obj, f'{name} {word}', recipe=recipe, link=False)
                 for name, obj, recipe in zip(names, made, recipes, strict=True)]
        self.link(*added, name=group)
        return added

    def _batch_group_name(self, sources: Sequence[Any], word: str) -> str:
        """The name of the group a batch's copies go into: the sources'
        group's name and `word` ("run_3.unv Filtered") when they all share
        one named group, otherwise `word` and the first number no group
        has taken ("Filtered 1"). A name already taken gets a numbered
        suffix, as an object's does ("run_3.unv Filtered (2)").

        Parameters
        ----------
        sources : sequence of str or object
            The histories the batch runs on.
        word : str
            What the batch did, "Filtered" or "Rescaled".

        Returns
        -------
        str
        """
        groups = [self._group(self.name_of(each)) for each in sources]
        shared = groups[0] if groups and all(g is groups[0] for g in groups) else None
        taken = {group.get('name') for group in self.object_groups}
        if shared and shared.get('name'):
            stem, number = f"{shared['name']} {word}", 1
            unique = stem
            while unique in taken:
                number += 1
                unique = f'{stem} ({number})'
            return unique
        number = 1
        while f'{word} {number}' in taken:
            number += 1
        return f'{word} {number}'

    def time_history_sets(self, *names: Any) -> tuple[list[str], list[str]]:
        """Time histories picked together, split into the two sets a time
        comparison compares: the histories of one object group against
        those of another, in the order of the groups' first members in
        the project, or two histories one against the other.

        An imported file's histories share a group named for the file, so
        the histories of two files picked together are two sets.

        Parameters
        ----------
        *names : str or object
            The histories picked: two, or every history of two groups.

        Returns
        -------
        (list of str, list of str)
            The first set's names and the second's, each in project order.

        Raises
        ------
        ValueError
            When fewer than two are given, one is not a time history, or
            more than two are given and they are not every one of two
            groups' histories.
        """
        picked = list(dict.fromkeys(self.name_of(each) for each in names))
        others = [name for name in picked if not isinstance(self[name], TimeHistory)]
        if others:
            raise ValueError(f'{others[0]} is not a time history')
        if len(picked) < 2:
            raise ValueError('pick two time histories, or the histories of two groups')
        if len(picked) == 2:
            return [picked[0]], [picked[1]]
        groups: dict[int, list[str]] = {}
        for name in picked:
            group = self._group(name)
            if group is None:
                raise ValueError(f'{name} is in no group: pick two time histories, or every '
                                 f'history of two groups')
            groups.setdefault(id(group), []).append(name)
        if len(groups) != 2:
            where = 'all in one group' if len(groups) == 1 else f'in {len(groups)} groups'
            raise ValueError(f'the histories picked are {where}: pick every history of two '
                             f'groups, the test\'s and the model\'s')
        order = list(self)
        sets = []
        for members in groups.values():
            group = self._group(members[0])
            held = [name for name in group['members']
                    if name in self and isinstance(self[name], TimeHistory)]
            missing = [name for name in held if name not in members]
            if missing:
                label = group.get('name') or members[0]
                raise ValueError(f'{missing[0]} of {label} is not picked: pick every history '
                                 f'of the two groups')
            sets.append(sorted(members, key=order.index))
        sets.sort(key=lambda each: order.index(each[0]))
        return sets[0], sets[1]

    def compare_time_histories(self, *sources: Any,
                               pairs: Sequence[Sequence[Any]] | None = None,
                               records: Mapping[str, Sequence[int]] | None = None,
                               start: float | None = None, stop: float | None = None,
                               name: str | None = None) -> str:
        """Pair two sets of time responses station by station on one
        clock, and add the result to be scored (TRAC / Overlay).

        The records are paired by DOF and quantity, or by hand, and put
        on the coarsest of their clocks with nothing fitted or filtered
        (`core.time_compare.compare`). The result is a `TimeComparison`
        derived from its sources: it is marked out of date when one of
        them changes, refreshes from the same pairs, and follows a
        source that is renamed.

        Parameters
        ----------
        *sources : str or object
            The time histories holding both sets, the test's first: its
            records are the first of each pair.
        pairs : sequence of [str, int, str, int], optional
            Pairs made by hand, [first name, record, second name,
            record], counting records from zero.
        records : mapping of str to sequence of int, optional
            The records of each source to pair, by source name, such as
            the ones picked in the tree; each source's response records
            when omitted.
        start, stop : float, optional
            The scoring window, in seconds; the whole shared clock when
            omitted.
        name : str, optional
            What to call it; 'Time Response Comparison' when omitted.

        Returns
        -------
        str
            The name it was added under, unique within the project.

        Raises
        ------
        ValueError
            When the records cannot be paired one way, share no stretch
            of time, or the window does not fit
            (`core.time_compare.match_records`, `compare`).
        """
        from .core.time_compare import compare

        names = list(dict.fromkeys(self.name_of(each) for each in sources))
        histories = {each: self[each] for each in names}
        made = compare(histories, pairs=pairs,
                       records=None if records is None else
                       {self.name_of(k): [int(i) for i in v] for k, v in records.items()},
                       start=start, stop=stop)
        params = {'sources': names, 'pairs': made.pairs,
                  'start': made.start, 'stop': made.stop}
        return self._derive(names[0], made, name or 'Time Response Comparison',
                            recipe=('compare_time_histories', params))

    def set_time_comparison_pairs(self, comparison: Any,
                                  pairs: Sequence[Sequence[Any]]) -> None:
        """Pair a time comparison's records anew (Edit Pairs), from the same
        sources, as [first name, record, second name, record] with records
        counted from zero. The scoring window is kept when it still lies
        inside the new shared clock, and is the whole clock otherwise. A
        refresh keeps the new pairs.

        Parameters
        ----------
        comparison : str or object
            The time comparison, by name or as the object itself.
        pairs : sequence of [str, int, str, int]
            The pairs, each naming two of its sources' records.

        Returns
        -------
        None

        Raises
        ------
        ValueError
            When a pair names a source the comparison does not have, or
            cannot be read one way (`core.time_compare.match_records`).
        TypeError
            When the object is not a time comparison.
        """
        from .core.time_compare import compare, window

        name = self.name_of(comparison)
        data = self[name]
        if not isinstance(data, TimeComparison):
            raise TypeError(f'{name!r} is not a time comparison')
        histories = {each: self[each] for each in data.sources}
        made = compare(histories, pairs=pairs)
        try:
            window(made, data.start, data.stop)
            made.start, made.stop = data.start, data.stop
        except ValueError:
            pass  # the old window does not fit the new clock: the whole clock is scored
        made.source = data.source
        self[name] = made
        record = self.provenance.get(name)
        if record is not None:
            record.setdefault('params', {}).update(pairs=made.pairs, start=made.start,
                                                   stop=made.stop)

    def set_time_comparison_window(self, comparison: Any, start: float,
                                   stop: float) -> None:
        """Keep a new scoring window on a time comparison (Save TRAC
        window), in seconds inside its shared clock. A refresh keeps it.

        Parameters
        ----------
        comparison : str or object
            The time comparison, by name or as the object itself.
        start, stop : float
            The window, in seconds.

        Returns
        -------
        None

        Raises
        ------
        ValueError
            When the window ends before it starts, reaches outside the
            shared clock or holds fewer than two samples.
        TypeError
            When the object is not a time comparison.
        """
        from .core.time_compare import window

        name = self.name_of(comparison)
        data = self[name]
        if not isinstance(data, TimeComparison):
            raise TypeError(f'{name!r} is not a time comparison')
        window(data, start, stop)
        self.check_not_issued(name)
        data.start, data.stop = float(start), float(stop)
        record = self.provenance.get(name)
        if record is not None:
            record.setdefault('params', {}).update(start=data.start, stop=data.stop)

    def truncate_data(self, source: Any, *, records: Sequence[int] | None = None) -> str:
        """Cut a time history to its truncation span (Apply on the
        Truncation form): every channel between start and stop, on the
        record's original clock.

        The span is the history's `truncation`, set on the Truncation
        form or by dragging the span on the history's plot. Unlike `filter_data`, there is no suggested value to fall
        back on, because the only neutral span is the whole record and
        keeping all of it changes nothing. With no span set this raises
        ValueError.

        Parameters
        ----------
        source : str or object
            The object to read, by name or as the object itself.
        records : sequence of int, optional
            Which of the source's records to read, by index from zero,
            such as the ones picked in the tree. Every record when
            omitted; a refresh reads the same ones.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        source = self.name_of(source)
        history = self[source]
        if history.truncation is None:
            raise ValueError('no span set: Truncation sets one')
        return self._derive(source, self._picked(history, records).truncate(),
                            f'{source} Truncated',
                            recipe=('truncate_data', self._with_records({}, records)))

    def integrate(self, source: Any, drift_corner: Any = ..., *,
                  records: Sequence[int] | None = None) -> str:
        """Integrate a time history once (Integrate): acceleration
        channels become velocity, and velocity channels become
        displacement.

        The whole record is integrated, never the shock windows alone;
        `core.filters` gives the reasons. The drift corner is stored in
        the result's provenance, so a refresh uses the same one.

        Parameters
        ----------
        source : str or object
            The object to read, by name or as the object itself.
        drift_corner : float or None, optional
            High-pass corner in Hz applied after integration, so that a
            sensor bias does not become a ramp. ``...``, the default,
            uses `core.filters.DRIFT_CORNER` (2 Hz). None applies no
            high-pass, so any drift is kept.
        records : sequence of int, optional
            Which of the source's records to read, by index from zero,
            such as the ones picked in the tree. Every record when
            omitted; a refresh reads the same ones.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        from .core.filters import DRIFT_CORNER

        corner = DRIFT_CORNER if drift_corner is ... else drift_corner
        source = self.name_of(source)
        result = self._picked(self[source], records).integrate(corner)
        return self._derive(source, result,
                            _motion_name(source, result, 'Integrated'),
                            recipe=('integrate',
                                    self._with_records({'drift_corner': corner}, records)))

    def differentiate(self, source: Any, *, records: Sequence[int] | None = None) -> str:
        """Differentiate a time history once (Differentiate):
        displacement channels become velocity, and velocity channels
        become acceleration.

        Parameters
        ----------
        source : str or object
            The object to read, by name or as the object itself.
        records : sequence of int, optional
            Which of the source's records to read, by index from zero,
            such as the ones picked in the tree. Every record when
            omitted; a refresh reads the same ones.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        source = self.name_of(source)
        result = self._picked(self[source], records).differentiate()
        return self._derive(source, result,
                            _motion_name(source, result, 'Differentiated'),
                            recipe=('differentiate', self._with_records({}, records)))

    def compute_cpsds(self, source: Any, *, records: Sequence[int] | None = None) -> str:
        """Compute the full cross-spectral matrix from a time history's
        averages (Compute CPSDs), every channel against every channel. A
        history of one capture with no averaging set has its frames
        detected and stored on it (`_framed`).

        Parameters
        ----------
        source : str or object
            The object to read, by name or as the object itself.
        records : sequence of int, optional
            Which of the source's records to read, by index from zero,
            such as the ones picked in the tree. Every record when
            omitted; a refresh reads the same ones.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        source = self.name_of(source)
        return self._derive(source, self._picked(self._framed(source), records).compute_cpsds(),
                            f'{source} CPSDs',
                            recipe=('compute_cpsds', self._with_records({}, records)))

    def transform(self, source: Any, shapes: Any, *,
                  records: Sequence[int] | None = None,
                  modes: Sequence[int] | None = None,
                  name: str | None = None) -> str:
        """Transform a record's channels through a shape set to modal
        coordinates (Transform to Modal Coordinates), one record per mode
        and quantity at `M1` … `Mn`.

        The motions are transformed as `q = Φ⁺u` and the forces as
        `Φᵀf`. It is a change of coordinates only: the set's
        frequencies, damping and masses are not used (for the response
        a mode makes to forces, see `compute_modal_responses`). Any shape
        set can be used; with the six rigid-body shapes of a
        geometry this is the virtual point transformation. The result is
        linked into the record's group when a shape set there has every
        mode it names, and is otherwise in no group. Its provenance
        names both the record and the shape set, and its
        `transform_report` says what was shared, what was dropped and
        what was left unexplained. A source that is not a data object,
        or `shapes` that is not a shape set, raises TypeError.

        Parameters
        ----------
        source : str or object
            The time history, by name or as the object itself.
        shapes : str or object
            The shape set to transform through, by name or as the object.
        records : sequence of int, optional
            Which of the record's channels to use, the ones picked in
            the tree. All of them when omitted.
        modes : sequence of int, optional
            Which of the set's modes to transform to, by index from
            zero, the ones picked in the tree. Every mode when omitted.
        name : str, optional
            What to call the result. Defaults to the record's name
            followed by 'Modal Coordinates'.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        from .core.transform import to_modal

        source, shapes = self.name_of(source), self.name_of(shapes)
        data, shape_set = self._transform_pair(source, shapes)
        picked = None if records is None else [int(i) for i in records]
        chosen = None if modes is None else sorted({int(k) for k in modes})
        result, report = to_modal(data, shape_set.kept(chosen), picked)
        result.transform_report = report
        params = {'shapes': shapes}
        if picked is not None:
            params['records'] = picked
        if chosen is not None:
            params['modes'] = chosen
        return self._derive(source, result,
                            name or f'{source} Modal Coordinates',
                            recipe=('transform', params))

    def expand(self, source: Any, shapes: Any, *,
               records: Sequence[int] | None = None,
               tolerance: float = 0.02,
               distance: float | None = None,
               name: str | None = None) -> str:
        """Expand modal responses through a shape set back to physical
        responses (Expand to Physical Responses): `u = Φq` at every DOF
        the shape set covers.

        Modal FRFs with a channel table in place of the set give the
        physical FRFs between the table's channels instead: each
        response and monitor channel against each reference channel,
        through the set the modal FRFs are of (`modal_basis`). The table
        gives the DOFs, not the quantity: modal displacement FRFs give
        displacement FRFs at every motion channel, accelerometers
        included, and modal acceleration FRFs give acceleration FRFs, so
        the quantity is chosen once, where the modal FRFs are made. A
        strain channel is a gauge on the model the set was solved on
        (`gauge_strains`), and its row is strain per force from modal FRFs
        of any quantity, turned as a displacement is. Modal FRFs that carry
        their set's residual flexibility (`synthesize_modal_frfs` with
        `residual`) add it to every FRF, read at the channels as the modes
        are (`residual_flexibility`): G in displacement, -omega^2 G in
        acceleration, and no strain channel is read with it. When the set and the table are each linked
        to a geometry and the geometries differ, the shapes are taken at
        the channels as Project onto Basis DOFs takes them, nearest node
        within `tolerance`; otherwise the set's own DOFs are read. A
        channel the shapes do not reach is dropped, and the result's
        `transform_report` names it. The result is linked into the
        table's group.

        The result is linked into the shape set's group, so it animates
        on that group's geometry. Expanding some of the modes gives
        their contribution alone, and the result's name lists them.

        Parameters
        ----------
        source : str or object
            The modal time history, by name or as the object itself.
        shapes : str or object
            The shape set it was transformed through, by name or as the
            object.
        records : sequence of int, optional
            Which modal records to expand, the modes picked in the
            tree. All of them when omitted.
        tolerance : float, default 0.02
            With a channel table on another geometry, how far the
            nearest node may be, as a fraction of the table's geometry's
            extent (as `project_onto_basis`).
        distance : float, optional
            The same as a distance (`project_onto_basis`); it takes the
            place of `tolerance` when given.
        name : str, optional
            What to call the result. Defaults to the record's name with
            'Modal Coordinates' replaced by 'Physical Responses', and the
            modes listed in parentheses when not all of them are used;
            at a channel table, the record's name and '@' the table's.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        from .core.transform import carried_modes, to_physical

        source, shapes = self.name_of(source), self.name_of(shapes)
        if isinstance(self[shapes], ChannelTable):
            return self._expand_at_table(source, shapes, records, tolerance,
                                         name, distance)
        data, shape_set = self._transform_pair(source, shapes)
        picked = None if records is None else [int(i) for i in records]
        self._room_to_expand(source, data, shapes, shape_set, picked)
        result, report = to_physical(data, shape_set, picked)
        self._said_expanded(source, shapes, result)
        result.transform_report = report
        params = {'shapes': shapes}
        if picked is not None:
            params['records'] = picked
        if name is None:
            name = _physical_name(source, result)
            carried = carried_modes(report, shape_set)
            if carried:
                name += f' ({", ".join(carried)})'
        # its DOFs are the set's, so it belongs where the set is —
        # with the geometry it animates on — and not with its modal
        # source, which no geometry group can hold
        added = self._derive(source, result, name,
                             recipe=('expand', params), link=False)
        with contextlib.suppress(ValueError):
            self.link(shapes, added)
        return added

    def _room_to_expand(self, source: str, data: DataArray, name: str, shapes: ShapeSet,
                        records: Sequence[int] | None) -> None:
        """Raise ValueError, before anything is allocated, for an expansion
        that would take more memory than one operation may."""
        from .core.memory import most_bytes, refuse_over

        dofs, lines = len(shapes.coordinate), len(data.abscissa)
        each = 16.0 if np.iscomplexobj(data.stored) else 8.0
        # held as it is computed and again as the rows of the result
        if isinstance(data, Psd):
            needed = 2.0 * 16.0 * lines * dofs ** 2
            most = (most_bytes() / (32.0 * lines)) ** 0.5
        else:
            kinds = len({data.known_dim(i) for i in (range(data.num_records)
                                                     if records is None else records)})
            needed = 2.0 * each * kinds * lines * dofs
            most = most_bytes() / (2.0 * each * kinds * lines)
        points = len({dof[:-2] for dof in shapes.coordinate})
        refuse_over(needed, f'Expanding {source} to the {count_of(points, "point")} of {name}, '
                            f'{count_of(dofs, "degree")} of freedom over '
                            f'{count_of(lines, "sample")},',
                    f'About {most:.0f} degrees of freedom fit. Choose fewer points: Project onto '
                    f'Basis DOFs makes a set of {name} at the points of a channel table or of '
                    'another set, and the responses expand through that')

    def _said_expanded(self, source: str, shapes: str, result: DataArray) -> None:
        """Mark what was expanded through a set as the prediction it is, and
        state its unit where the way there and back settles it."""

        result.comment = [f'{PREDICTED}: {EXPANDED}{shapes}: {each}' for each in result.comment]
        made = self.provenance.get(source) or {}
        behind = self.get(made.get('source') or '')
        # an FRF is per a reference, which the way back need not settle
        if (isinstance(result, Frf) or made.get('verb') != 'transform' or not isinstance(behind, DataArray)
                or (made.get('params') or {}).get('shapes') != shapes):
            return
        for i, hint in enumerate(result.dimension_hint):
            quantity = result.known_dim(i)
            if result.ordinate_dim[i] == UNKNOWN:
                if hint is None or self[shapes].mass_unit is not None:
                    continue
                # a set that states no mass unit leaves its modal coordinates
                # without one, and through the same set back it cancels
                result.ordinate_dim[i], result.dimension_hint[i] = quantity, None
            units = {unit for unit, dim in zip(behind.ordinate_unit, behind.ordinate_dim,
                                               strict=True) if dim == quantity}
            result.ordinate_unit[i] = (units.pop() if len(units) == 1
                                       else result.units_for(quantity)[0])

    def channel_frfs(self, source: Any, table: Any, *,
                     records: Sequence[int] | None = None,
                     tolerance: float = 0.02,
                     distance: float | None = None) -> Frf:
        """The physical FRFs `expand` makes from modal FRFs at a channel
        table's channels, without adding them to the project: what
        Expand to Physical Responses previews.

        Parameters
        ----------
        source : str or object
            The modal FRFs, by name or as the object itself.
        table : str or object
            The channel table.
        records : sequence of int, optional
            Which modal records; all of them when omitted.
        tolerance : float, default 0.02
            As `expand`.
        distance : float, optional
            As `expand`.

        Returns
        -------
        Frf
            The FRFs, their `transform_report` saying what was used,
            dropped and skipped, the set they came through and, when the
            shapes were projected, the projection's report.

        Raises
        ------
        TypeError, ValueError
            As `expand` with a channel table.
        """
        params: dict[str, Any] = {'table': self.name_of(table)}
        if records is not None:
            params['records'] = [int(i) for i in records]
        params['tolerance'] = float(tolerance)
        if distance is not None:
            params['distance'] = float(distance)
        return _at_channels(self, self.name_of(source), params)

    def _expand_at_table(self, source, table, records, tolerance, name, distance=None):
        """`expand` with a channel table: modal FRFs to physical FRFs
        between the table's channels."""
        params: dict[str, Any] = {'table': table}
        if records is not None:
            params['records'] = [int(i) for i in records]
        if tolerance != 0.02:
            params['tolerance'] = float(tolerance)
        if distance is not None:
            params['distance'] = float(distance)
        result = _at_channels(self, source, params)
        params['shapes'] = result.transform_report.basis
        added = self._derive(source, result, name or f'{source} @ {table}',
                             recipe=('expand', params), link=False)
        with contextlib.suppress(ValueError):
            self.link(table, added)
        return added

    def residual_flexibility(self, shapes: Any, forces: Sequence[str]) -> np.ndarray:
        """What the modes a solved shape set does not reach add to the
        response to a unit force: its residual flexibility, at every DOF of
        the set, one column per force.

            G_res = G_static - sum over the set's elastic modes of phi phi^T / (m omega^2)

        G_static is the static deflection of the model the set was solved
        on (`fem.Model.static_deflections`). A free model has no static
        answer to an unbalanced force, so the force is balanced by inertia
        and G_static is the sum over every elastic mode the model has; with
        a support it is the plain static deflection. Either way G_res is the
        sum over the modes above the set's last, the flexibility the set
        leaves out. Below those modes it barely changes with frequency: a
        displacement FRF gains G_res, an acceleration FRF -omega^2 G_res.

        The model is built from the geometry the set was solved on (Solve
        Modes), or for a set with no record of its solve the geometry it is
        linked to, as the geometry stands, and the set's modes are checked to
        be that model's modes first. The DOFs are matched by name, so a node
        the geometry gained or lost since the solve with no element on it,
        which leaves the model as it was, is no reason to refuse; one with
        elements on it is named in the refusal. A column is computed once per force DOF
        and kept while the set and the geometry are unchanged; the forces
        asked for at once share one factorization.

        Parameters
        ----------
        shapes : str or object
            The shape set, by name or as the object itself.
        forces : sequence of str
            Where each unit force acts, as DOFs of the set ('101Z+'). A
            force read negative ('101Z-') gives the negative column.

        Returns
        -------
        ndarray
            One column per force, rows in the order of the set's DOFs, in
            the set's length per force (m/N for a model in SI units).

        Raises
        ------
        ValueError
            If the set was not solved here on a geometry that is still in
            the project and is linked to no geometry with element group
            properties, if its modes are not the modes of that geometry's
            model as it stands (a changed material, thickness or mesh), or
            as `fem.Model.static_deflections`: a force on no DOF of the
            model, or a model whose factor will not fit in memory.
        """
        from .core.fem import Model

        name = self.name_of(shapes)
        modes = self[name]
        if not isinstance(modes, ShapeSet):
            raise TypeError(f'{name!r} is not a shape set')
        geometry = self._solved_on(name)
        digest = _model_digest(modes, self[geometry])
        held = self._residuals.get(name)
        if held is None or held[0] != digest:
            held = self._residuals[name] = (digest, {})
        columns = held[1]
        signs, unsigned = [], []
        for force in forces:
            force = str(force)
            if force[-1:] not in ('+', '-'):
                raise ValueError(f'the force {force!r} has no direction sign')
            signs.append(-1.0 if force.endswith('-') else 1.0)
            unsigned.append(force[:-1] + '+')
        missing = [dof for dof in dict.fromkeys(unsigned) if dof not in columns]
        if missing:
            where = {dof: k for k, dof in enumerate(modes.coordinate)}
            absent = [dof for dof in missing if dof not in where]
            if absent:
                raise ValueError(f'the force {absent[0]!r} is on no DOF of {name}')
            model = Model.from_geometry(self[geometry], name=geometry)
            rows = _check_solved_on(model, modes, name, geometry)
            # the static deflection in the set's order: a DOF the set has and the
            # model does not is a node nothing touched, which does not move
            static = np.zeros((len(modes.coordinate), len(missing)))
            held = rows >= 0
            static[rows[held]] = model.static_deflections(missing)[held]
            phi = np.real(np.asarray(modes.shape_matrix))
            elastic = np.asarray(modes.frequency) > 0.0
            phi = phi[elastic]
            weight = 1.0 / (np.asarray(modes.modal_mass)[elastic]
                            * (2.0 * np.pi * np.asarray(modes.frequency)[elastic]) ** 2)
            at = [where[dof] for dof in missing]
            kept = phi.T @ (phi[:, at] * weight[:, np.newaxis])
            for j, dof in enumerate(missing):
                columns[dof] = static[:, j] - kept[:, j]
        return np.column_stack([sign * columns[dof]
                                for sign, dof in zip(signs, unsigned, strict=True)])

    def has_residual(self, shapes: Any) -> bool:
        """Whether a shape set has a model behind it to take its residual
        flexibility from (`residual_flexibility`): it was solved here on a
        geometry still in the project, or is linked to a geometry with
        element group properties. Nothing is solved or checked; the tree
        reads it to offer a set's Residual item.

        Parameters
        ----------
        shapes : str or object
            The shape set, by name or as the object itself.

        Returns
        -------
        bool
            True when `residual_flexibility` can be asked of the set.
        """
        name = self.name_of(shapes)
        if not isinstance(self.get(name), ShapeSet) or isinstance(self[name], ElementShapeSet):
            return False
        try:
            self._solved_on(name)
        except ValueError:
            return False
        return True

    def modal_residual(self, modal: Any) -> str | None:
        """The shape set whose residual flexibility modal FRFs carry, by
        name: their set, when Synthesize Modal FRFs was asked to include it
        (`synthesize_modal_frfs` with `residual`). None otherwise, or when
        the set no longer has a model behind it.

        Parameters
        ----------
        modal : str or object
            The modal FRFs, by name or as the object itself.

        Returns
        -------
        str or None
            The name of the shape set whose residual they carry.
        """
        name = self.name_of(modal)
        entry = self.provenance.get(name) or {}
        if entry.get('verb') != 'synthesize_modal_frfs' or not entry['params'].get('residual'):
            return None
        source = entry.get('source')
        return source if source in self and self.has_residual(source) else None

    def _solved_on(self, name: str) -> str:
        """The geometry a shape set was solved on, by name; ValueError
        naming why when there is none to build its model from.

        Solve Modes records it. A set with no such record (from a file
        written before it was kept, or solved by script and added) is taken
        to be of the geometry it is linked to when that geometry has element
        group properties; whichever way the geometry is found, the set's
        modes are checked against its model before they are used."""
        entry = self.provenance.get(name) or {}
        if entry.get('verb') == 'solve_modes':
            geometry = entry.get('source')
            if geometry not in self or not isinstance(self[geometry], Geometry):
                raise ValueError(f'{name} was solved on {geometry!r}, which is no longer '
                                 'in the project')
            return geometry
        linked = self._linked_geometry(name)
        if linked is not None and self[linked].group_properties:
            return linked
        raise ValueError(
            f'{name} was not solved from a finite element model in this project '
            '(Solve Modes) and is not linked to a geometry with element group '
            'properties, so there is no model to take its residual from')

    def _residual_columns(self, shapes: str, table: str | None, references: Sequence[str], *,
                          tolerance: float = 0.02, distance: float | None = None
                          ) -> tuple[list[str], np.ndarray]:
        """(the references kept, the residual flexibility under a unit force at
        each, at every DOF of the set): the forces a channel table's
        reference channels put on the model the set was solved on.

        With no table, or a table on the set's own geometry, the forces act at
        the reference DOFs. On another geometry each reference channel's force
        acts at the model node its test node is matched to (as
        `channel_shapes` matches them), along the channel's direction; a
        reference with no matched node is left out, as the modes leave it.
        """
        from .deform import dof_directions

        modes = self[shapes]
        pair = None if table is None else self._table_geometries(shapes, table)
        if pair is None:
            return list(references), self.residual_flexibility(shapes, references)
        theirs, home = pair
        _projected_modes, report = self.channel_shapes(
            shapes, table, tolerance=tolerance, distance=distance)
        nearest = dict(report['pairs'])
        test, model = self[home], self[theirs]
        rows, directions, used = dof_directions(test, list(references))
        kept, loads = [], []
        for dof, row, direction in zip(np.asarray(references)[used], rows, directions,
                                       strict=True):
            node = nearest.get(int(test.node_id[row]))
            if node is None:
                continue
            axes = [f'{node}{axis}+' for axis in 'XYZ']
            _rows, along, moved = dof_directions(model, axes)
            kept.append(str(dof))
            loads.append([(axis, float(np.dot(direction, along[k])))
                          for k, axis in enumerate(np.asarray(axes)[moved])])
        wanted = list(dict.fromkeys(axis for load in loads for axis, _w in load))
        if not loads:
            return [], np.zeros((len(modes.coordinate), 0))
        unit = self.residual_flexibility(shapes, wanted)
        index = {axis: k for k, axis in enumerate(wanted)}
        return kept, np.column_stack([sum(weight * unit[:, index[axis]] for axis, weight in load)
                                      for load in loads])

    def _residual_at_table(self, shapes: str, table: str, references: Sequence[str], *,
                           tolerance: float = 0.02,
                           distance: float | None = None) -> ShapeSet:
        """The residual flexibility of a solved set as shapes read at a
        channel table: shape k is the response to a unit force at the k-th
        reference kept (its description), at the DOFs `channel_shapes` gives
        the modes, so modes and residual are read through one matching
        (`_residual_columns`)."""
        from .core.correlate import project_shapes

        modes = self[shapes]
        kept, columns = self._residual_columns(shapes, table, references,
                                               tolerance=tolerance, distance=distance)
        residual = ShapeSet(frequency=np.zeros(len(kept)), damping=np.zeros(len(kept)),
                            coordinate=list(modes.coordinate), shape_matrix=columns.T,
                            description=kept, mass_unit=modes.mass_unit)
        pair = self._table_geometries(shapes, table)
        if pair is None:
            return residual
        dofs = list(dict.fromkeys(d for d in self[table].dof_strings() if d))
        target = ShapeSet([], [], dofs, np.zeros((0, len(dofs))))
        projected, _report = project_shapes(residual, self[pair[0]], target, self[pair[1]],
                                            tolerance=tolerance, distance=distance)
        projected.description = kept
        return projected

    def _linked_geometry(self, name: str) -> str | None:
        """The geometry in an object's group, by name; None when it is linked
        to none (no fallback to the active geometry)."""
        for member in self.object_group_of(name) or ():
            if isinstance(self.get(member), Geometry):
                return member
        return None

    def _table_geometries(self, shapes: str, table: str) -> tuple[str, str] | None:
        """(the set's geometry, the table's) when each is linked to one and
        they differ, so the set is projected onto the table; else None."""
        theirs, home = self._linked_geometry(shapes), self._linked_geometry(table)
        if theirs is None or home is None or theirs == home:
            return None
        return theirs, home

    def channel_shapes(self, shapes: Any, table: Any, *,
                       tolerance: float = 0.02,
                       distance: float | None = None) -> tuple[ShapeSet, dict]:
        """A shape set at a channel table's DOFs, for the FRFs between
        its channels (`expand` with a table).

        When the set and the table are each linked to a geometry and the
        two differ, the shapes are projected onto the channels' DOFs,
        nearest node within `tolerance` (`core.correlate.project_shapes`,
        as `project_onto_basis`). Otherwise the set is returned as it is,
        to be read at its own DOFs.

        Parameters
        ----------
        shapes : str or object
            The shape set.
        table : str or object
            The channel table.
        tolerance : float, default 0.02
            How far the nearest node may be, as a fraction of the table's
            geometry's extent.
        distance : float, optional
            The same as a distance (`project_onto_basis`); it takes the
            place of `tolerance` when given.

        Returns
        -------
        tuple of (ShapeSet, dict)
            The set to read, and the projection's report ('matched',
            'total', 'worst', 'limit', 'dropped', 'pairs', 'unmatched'),
            empty when the set's own DOFs are read.
        """
        from .core.correlate import project_shapes

        shapes, table = self.name_of(shapes), self.name_of(table)
        set_obj, table_obj = self[shapes], self[table]
        pair = self._table_geometries(shapes, table)
        if pair is None:
            return set_obj, {}
        theirs, home = pair
        dofs = list(dict.fromkeys(d for d in table_obj.dof_strings() if d))
        target = ShapeSet([], [], dofs, np.zeros((0, len(dofs))))
        return project_shapes(set_obj, self[theirs], target, self[home],
                              tolerance=tolerance, distance=distance)

    def gauge_strains(self, shapes: Any, table: Any, *,
                      channels: Iterable[int] | None = None,
                      modes: Sequence[int] | None = None,
                      tolerance: float = 0.02,
                      distance: float | None = None) -> tuple[np.ndarray, list[str], dict]:
        """The strain each strain channel of a channel table reads in each
        mode of a shape set solved on a model of solids: a gauge at the
        channel's node, along its direction in the node's displacement
        frame (`core.element_shapes.gauge_strains`).

        When the set and the table are each linked to a geometry and the
        two differ, each channel's node is matched to the model's nearest
        node within `tolerance`, as Project onto Basis DOFs matches it
        (`core.correlate.project_shapes`), and the channel's direction is
        taken on the table's geometry. A channel with no node in reach is
        dropped and named in the report.

        Parameters
        ----------
        shapes : str or object
            The solved shape set, linked with its model.
        table : str or object
            The channel table; its channels of type strain are read.
        channels : iterable of int, optional
            Rows of the table (0-based) to read, of those measuring
            strain. Every strain channel when omitted.
        modes : sequence of int, optional
            The set's modes, by index from 0. Every mode when omitted.
        tolerance : float, default 0.02
            How far the nearest node may be, as a fraction of the
            table's geometry's extent (as `project_onto_basis`).
        distance : float, optional
            The same as a distance; it takes the place of `tolerance`.

        Returns
        -------
        tuple of (numpy.ndarray, list of str, dict)
            The strains (modes, channels read), per unit modal
            coordinate; each read channel's DOF; and a report: 'nodes',
            each read channel's model node, and 'dropped', the strain
            channels with no node in reach.
        """
        from .core.correlate import project_shapes
        from .core.element_shapes import gauge_strains
        from .deform import dof_directions

        shapes, table = self.name_of(shapes), self.name_of(table)
        modal, channels_obj = self[shapes], self[table]
        if not isinstance(modal, ShapeSet):
            raise TypeError(f'{shapes!r} is not a shape set')
        if not isinstance(channels_obj, ChannelTable):
            raise TypeError(f'{table!r} is not a channel table')
        dofs, kinds = channels_obj.dof_strings(), channels_obj.types()
        rows = (range(len(dofs)) if channels is None
                else list(dict.fromkeys(int(r) for r in channels)))
        outside = [r for r in rows if not 0 <= r < len(dofs)]
        if outside:
            raise ValueError(f'{table} has {len(dofs)} channels; rows {outside} are not '
                             'among them')
        wanted = [dofs[r] for r in rows if kinds[r] == 'strain' and dofs[r]]
        wanted = list(dict.fromkeys(wanted))
        if not wanted:
            raise ValueError(f'{table} has no strain channel with a node and direction'
                             if channels is None else
                             'none of the picked channels measures strain at a node and '
                             'direction')
        found = self.geometry_for(shapes)
        if found is None:
            raise ValueError(f'{shapes} has no geometry: link it with the model it was '
                             'solved on')
        model_name, model = found
        home = self.geometry_for(table)
        home_name, home_geometry = home if home is not None else found
        rows_at, directions, used = dof_directions(home_geometry, wanted)
        dropped = [dof for dof, ok in zip(wanted, used) if not ok]
        read = [dof for dof, ok in zip(wanted, used) if ok]
        node_of = {}
        if home_name == model_name:
            node_of = {dof: int(home_geometry.node_id[row]) for dof, row in zip(read, rows_at)}
        else:
            target = ShapeSet([], [], read, np.zeros((0, len(read))))
            _projected, report = project_shapes(modal, model, target, home_geometry,
                                                tolerance=tolerance, distance=distance)
            pairs = dict(report['pairs'])
            for dof, row in zip(read, rows_at):
                test = int(home_geometry.node_id[row])
                if test in pairs:
                    node_of[dof] = int(pairs[test])
        kept = [k for k, dof in enumerate(read) if dof in node_of]
        dropped += [read[k] for k in range(len(read)) if read[k] not in node_of]
        if not kept:
            raise ValueError(f'no strain channel of {table} has a node of {model_name} in '
                             'reach')
        values = gauge_strains(model, modal, [(node_of[read[k]], directions[k]) for k in kept],
                               modes=modes)
        names = [read[k] for k in kept]
        return values, names, {'nodes': [node_of[d] for d in names], 'dropped': dropped}

    def drive_points(self, table: Any) -> list[str]:
        """The DOFs a channel table says a force is applied at: its
        reference channels that measure force, in the table's order,
        each DOF once.

        Parameters
        ----------
        table : str or object
            The channel table.

        Returns
        -------
        list of str
            The DOFs, such as '101Z+'.
        """
        channels = self[self.name_of(table)]
        if not isinstance(channels, ChannelTable):
            raise TypeError(f'{self.name_of(table)!r} is not a channel table')
        return list(dict.fromkeys(
            dof for dof, role, kind in zip(channels.dof_strings(),
                                           channels.roles(), channels.types())
            if dof and role == 'reference' and kind == 'force'))

    def driven_modes(self, source: Any, drive: str | None = None, *,
                     table: Any = None,
                     records: Sequence[int] | None = None,
                     tolerance: float = 0.02,
                     distance: float | None = None) -> tuple[str, Any]:
        """Each modal coordinate's response to a unit force at one DOF,
        from modal FRFs and the shape set they are of (`modal_basis`):
        what the operating deflection shape of modal FRFs is made from
        (`deform.modal_ods_deflection`).

        Parameters
        ----------
        source : str or object
            The modal FRFs.
        drive : str, optional
            The DOF the force is at. Left out, the one force reference
            of `table`.
        table : str or object, optional
            A channel table. Its force reference is the drive when
            `drive` is left out, and when the table and the shape set
            are linked to different geometries the set is read at the
            drive as `channel_shapes` reads it, at the nearest node.
        records : sequence of int, optional
            Which modal records; all of them when omitted. Leaving the
            rigid-body modes' records out gives the elastic response.
        tolerance : float, default 0.02
            As `channel_shapes`.
        distance : float, optional
            As `channel_shapes`.

        Returns
        -------
        tuple of (str, DrivenModes)
            The shape set's name, and the modal coordinates per unit
            force (`core.modal_frf.DrivenModes`).

        Raises
        ------
        TypeError, ValueError
            If the source is not modal FRFs with a shape set behind
            them, neither a drive nor a table is given, the table has
            no force reference or more than one and no drive is named,
            or the set does not cover the drive.
        """
        from .core.modal_frf import driven_modes

        source = self.name_of(source)
        basis, at_drive, dof = self._drive(source, drive, table, records,
                                           tolerance, distance)
        return basis, driven_modes(self[source], at_drive, dof, records)

    def _drive(self, source, drive, table, records, tolerance, distance=None):
        """(the modal FRFs' shape set by name, the set to read at the
        drive, the drive DOF) for `driven_modes`."""
        if not isinstance(self[source], Frf):
            raise TypeError(f'{source!r} is not an FRF')
        basis = self.modal_basis(source, records)
        if basis is None:
            raise ValueError(f'nothing says which shape set {source!r} is of')
        at_drive = self[basis]
        if table is not None:
            table = self.name_of(table)
            if drive is None:
                points = self.drive_points(table)
                if not points:
                    raise ValueError(f'{table!r} has no reference channel '
                                     'measuring force')
                if len(points) > 1:
                    raise ValueError(f'{table!r} has {len(points)} force '
                                     f'references ({", ".join(points)}); '
                                     'name one as drive=')
                drive = points[0]
            at_drive, _projection = self.channel_shapes(
                basis, table, tolerance=tolerance, distance=distance)
        if drive is None:
            raise ValueError('give the DOF the force is at as drive=, or a '
                             'channel table with a force reference as table=')
        return basis, at_drive, drive

    def _transform_pair(self, source, shapes):
        from .core.sine import SineLevelSet
        from .core.transform import _cannot

        data, shape_set = self[source], self[shapes]
        if isinstance(data, SineLevelSet):
            raise TypeError(_cannot(data))
        if not isinstance(data, DataArray):
            raise TypeError(f'{source!r} is not a data object')
        if not isinstance(shape_set, ShapeSet):
            raise TypeError(f'{shapes!r} is not a shape set')
        return data, shape_set

    def author_specification(self, source: Any, draft: Any, *,
                             name: str | None = None,
                             replace: bool = False) -> str:
        """Write a specification from a sheet (Make Specification in the
        Specification reading) and add it beside the object the sheet
        was opened on.

        The sheet gives autospectra at breakpoints, each cross term as a
        coherence and phase, and the limit bands in decibels. It can be
        opened on a shape set (the specification is then at the set's
        modal coordinates, ready to expand through it), on a channel
        table (at its control channels) or on a specification. A pair
        the sheet does not state is left out of the result; nothing is
        assumed for it.

        With `replace`, the sheet is written into the specification it
        was opened from, under that specification's name, so its links
        and report slots still hold. A sheet that spans several
        specifications is written into each of them. A sheet holding
        every channel of a specification replaces it in the sheet's
        form, with the sheet's breakpoints or lines. A sheet holding some
        of the channels is merged back at the specification's own lines,
        and the other channels are unchanged. A sheet of every channel
        is merged back too when the specification holds cross terms that
        vary over frequency, which a sheet cannot state, and the sheet
        is still on the specification's own lines: those cross terms
        are kept as they were. Replacing an object that is not a
        specification raises TypeError.

        Parameters
        ----------
        source : str, object, or list of str
            The object the sheet was opened on, by name or as the
            object, or the specifications' names when the sheet spans
            several.
        draft : SpecificationDraft or dict
            What the author stated (`core.author`), or its dict form.
        name : str, optional
            What to call the result. Defaults to the source's name
            followed by 'Specification'.
        replace : bool, default False
            Write the sheet into `source` (a specification, or several)
            in place.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project (a name already taken gets a numbered suffix). With
            `replace`, the source's own name, or the first of them when
            there are several.
        """
        from .core.author import SpecificationDraft

        if isinstance(draft, dict):
            draft = SpecificationDraft.from_dict(draft)
        if replace:
            names = ([self.name_of(s) for s in source]
                     if isinstance(source, (list, tuple))
                     else [self.name_of(source)])
            for each in names:
                if not isinstance(self[each], Specification):
                    raise TypeError(f'{each!r} is not a specification to '
                                    'replace')
            self.check_not_issued(*names)
            spanning = len(set(draft.sources)) > 1 or (
                bool(draft.sources) and len(names) > 1)
            for each in names:
                own = draft.for_source(each) if spanning else draft
                if own.sources:
                    own = own._copy(sources=[])
                rewritten = _rewritten(self[each], own,
                                       f'edited as a sheet on {each}')
                self._carry_label(rewritten, [each])
                self[each] = rewritten
                self.provenance[each] = {
                    'verb': 'author_specification', 'source': each,
                    'params': {'draft': own.as_dict(), 'into': True},
                    'state': None}
            return names[0]
        source = self.name_of(source)
        result = draft.make(f'written on {source}')
        return self._derive(source, result,
                            name or f'{source} Specification',
                            recipe=('author_specification',
                                    {'draft': draft.as_dict()}))

    def scale_levels(self, name: Any, decibels: float,
                     channels: Sequence[str] | None = None,
                     into: str | None = None) -> str:
        """Raise or lower a specification of densities by decibels, in
        place or as a new one, its limits with it. Each cross term keeps its
        coherence and phase.

        What it was before the first of several changes is kept with how it
        was made, and each change is worked from that and from all the
        decibels since: a level raised 3 dB and lowered 3 dB is the level it
        was, to the bit. Any other edit in between starts anew.

        Parameters
        ----------
        name : str or object
            The specification.
        decibels : float
            The change, positive to raise.
        channels : sequence of str, optional
            Which channels; all of them when omitted. One it does not have
            raises ValueError.
        into : str, optional
            What to call a new specification with the levels changed; the one
            given is changed in place when omitted.

        Returns
        -------
        str
            The name of the one changed or made.
        """
        from .core.author import SpecificationDraft

        name = self.name_of(name)
        spec = self[name]
        if not isinstance(spec, Specification):
            raise TypeError(f'{name!r} is not a specification')
        if into is None:
            self.check_not_issued(name)
        autos = SpecificationDraft.from_specification(spec).channels
        chosen = list(autos if channels is None else channels)
        if unknown := set(chosen) - set(autos):
            raise ValueError(f'no channel {min(unknown)!r} in {name!r}')
        if into is not None:
            by = {each: float(decibels) for each in chosen}
            return self._derive(name, _scaled_levels(spec, _kept_levels(spec), by), into,
                                recipe=('author_specification', {'raised': by}))
        params = (self.provenance.get(name) or {}).get('params') or {}
        held = params.get('scaled')
        if held is None or held['gave'] != content_hash(spec):
            held = {'by_db': {}, 'from': _kept_levels(spec)}
        by = {each: held['by_db'].get(each, 0.0) + float(decibels) * (each in chosen)
              for each in autos}
        # the sum of 0.1, 0.2 and -0.3 is not quite none
        by = {each: 0.0 if abs(total) < 1e-9 else total for each, total in by.items()}
        out = _scaled_levels(spec, held['from'], by)
        self[name] = out
        self.provenance[name] = {
            'verb': 'author_specification', 'source': name, 'state': None,
            'params': {'draft': SpecificationDraft.from_specification(out).as_dict(),
                       'into': True, 'scaled': {
                           'by_db': by, 'from': held['from'], 'gave': content_hash(out)}}}
        return name

    def generate_rigid_body_modes(self, source: Any, *,
                                  point: Sequence[float] | None = None,
                                  mass: float | None = None,
                                  inertia: Sequence[float] | None = None,
                                  name: str | None = None) -> str:
        """Generate the six rigid-body mode shapes of a geometry (Generate
        Rigid Body Mode Shapes): three translations and three rotations
        about its reference point, as a shape set in the geometry's
        group.

        The reference point, and the mass and inertia that
        mass-normalize the shapes, are the geometry's `mass_properties`,
        set in the rigid-body view. When none are set, unit shapes about
        the centroid are used, which is the case the virtual point
        transformation needs most often. Those properties are then
        stored on the geometry, so the result's provenance records what
        was used. An object that is not a geometry raises TypeError.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        point : sequence of float, optional
            The reference point in meters, which replaces the geometry's
            `mass_properties`. Without it they stay as they are.
        mass : float, optional
            The mass in kg about `point`; with `inertia`, for
            mass-normalized shapes.
        inertia : sequence of float, optional
            The tensor's six terms about `point` in kg m^2
            (`core.rigid.INERTIA_TERMS`).
        name : str, optional
            What to call the result. Defaults to the geometry's name
            followed by 'Rigid Body Modes'.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        from .core.rigid import MassProperties, rigid_body_shapes

        source = self.name_of(source)
        geometry = self._working(source)
        if not isinstance(geometry, Geometry):
            raise TypeError(f'{source!r} is not a geometry')
        if point is not None:
            geometry.mass_properties = MassProperties(tuple(point), mass, inertia)
        elif mass is not None or inertia is not None:
            raise ValueError('mass and inertia are about a point: give the point too')
        if geometry.mass_properties is None:
            geometry.mass_properties = geometry.suggest_mass_properties()
        return self._derive(
            source, rigid_body_shapes(geometry, geometry.mass_properties),
            name or f'{source} Rigid Body Modes',
            recipe=('generate_rigid_body_modes', {}))

    def generate_signal(self, source: Any, kind: str = 'random', *,
                        name: str | None = None, progress: Any = None,
                        **settings: Any) -> str:
        """Generate a reference signal from a spectrum, a sine
        specification, a shock specification or a channel table
        (Generate Signal), as a time history in the source's group.

        A spectrum gives random, burst random or periodic random at its
        DOFs, drawn to it; a sine specification gives its tone; a shock
        specification gives a shock synthesized to its spectrum and
        checked against the shaker's shock ratings given
        (`core.shock_synthesis`); a channel table gives the random kinds
        at its reference channels, to a typed flat `band` and `level`,
        or an impulse or a classical pulse (`core.signals`). The
        settings are recorded with the result, and the random seed with
        them (one is drawn when none is given), so Recompute makes the
        same record again.

            project.generate_signal('Requirement', 'srs',
                                    sample_rate=20480.0, stroke=0.0508,
                                    velocity=1.78)

        Parameters
        ----------
        source : str or object
            The spectrum, sine specification, shock specification or
            channel table, by name or as the object itself.
        kind : str, default 'random'
            One of `core.signals.KINDS`: 'random', 'burst', 'periodic',
            'impulse', 'pulse', 'sine' or 'srs'.
        name : str, optional
            What to call the result. Defaults to the source's name and
            the kind.
        progress : callable, optional
            Called with ``(done, total)`` as an SRS synthesis iterates;
            the app's progress bar uses it.
        **settings
            The fields of `core.signals.SignalSettings`: `duration`,
            `sample_rate`, `frame_length`, `seed`, `correlated`, `dofs`,
            `bursts`, `burst`, `taper`, `periods`, `repeats`, `at`,
            `area`, `shape`, `peak`, `pulse_duration`, `edge`, `band`,
            `level`, `tone`, and for an SRS synthesis `half_cycles` and
            the shaker's `stroke`, `velocity`, `force`, `moving_mass` and
            `body_mass` in SI, and to hold an effective duration too
            `held_duration`, `duration_range` and `crest`.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.

        Raises
        ------
        TypeError
            If a setting is not one `SignalSettings` has.
        ValueError
            If the kind is not one the source makes, or as the signal's
            generator refuses (a band at or above the Nyquist frequency,
            units not declared, no reference channel, a shock spectrum
            no synthesis meets or no synthesis the shaker can hold).
        """
        from dataclasses import replace

        from .core.signals import KINDS, SignalSettings, generate

        source = self.name_of(source)
        if settings.get('dofs') is not None:
            settings['dofs'] = tuple(settings['dofs'])
        if settings.get('band') is not None:
            settings['band'] = tuple(float(v) for v in settings['band'])
        chosen = SignalSettings(kind=kind, **settings)
        if chosen.seed is None:
            # drawn here and kept, so the record can be made again
            chosen = replace(chosen, seed=int(
                np.random.SeedSequence().generate_state(1)[0]))
        made = generate(self[source], chosen, progress=progress)
        # drawn, not measured, whatever its spectrum was
        made.source = SIM
        return self._derive(source, made,
                            name or f'{source} {KINDS.get(kind, kind)}',
                            recipe=('generate_signal', chosen.to_dict()))

    def compute_modal_responses(self, source: Any, shapes: Any, *,
                                quantity: str = 'acceleration',
                                modes: Sequence[int] | None = None,
                                records: Sequence[int] | None = None,
                                name: str | None = None) -> str:
        """Compute how each mode of a shape set answers the forces in a
        time history or a force CPSD, as a new object (Compute Modal
        Responses).

        The history's force channels are made modal through the set
        (pᵣ = Σ φₖᵣ fₖ; channels already holding the set's modal forces
        are used as they are), and each mode's equation is solved
        exactly for a force linear between samples, from rest
        (`core.modal_response`). The result holds one record per mode,
        `M1` … `Mn`, each comment naming the set, on the history's time
        axis with its averaging and shock windows. It is linked into the
        history's group, and the history itself is not changed; `merge`
        puts the forces and the responses back in one object.

        A force CPSD is made modal the same way, S_pp = Φᵀ S_ff Φ, and
        each mode answers it through its own frequency response, giving
        the modal response CPSD with every picked mode against every
        other (`core.modal_response.modal_response_density`). The CPSD
        needs every cross term between the drives, as Transform does;
        terms stored as zero, drives that are uncorrelated, are terms.
        `expand` takes the result to the set's DOFs, where it is the
        response density the synthesized FRFs give.

        Parameters
        ----------
        source : str or object
            The time history or force CPSD, by name or as the object
            itself.
        shapes : str or object
            The shape set: real modes with frequency, damping and modal
            mass, by name or as the object itself.
        quantity : str, default 'acceleration'
            'displacement', 'velocity' or 'acceleration' of each modal
            coordinate.
        modes : sequence of int, optional
            Which modes, by index in the set from zero; all of them when
            omitted.
        records : sequence of int, optional
            Which of the source's records are the forces; every force
            record when omitted.
        name : str, optional
            What to call the result. Defaults to the source's name
            followed by 'Modal Responses'.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.

        Raises
        ------
        TypeError
            If `source` is neither a time history nor a CPSD, or
            `shapes` not a shape set.
        ValueError
            As `core.modal_response.modal_responses`: no force on a DOF
            the set covers, a complex set, a mode not in the set, uneven
            sampling, or a quantity it does not know; for a CPSD, also a
            missing cross term between the drives or a density on
            proportional bands.
        """
        # The responses were appended to the force history until Brandon
        # asked for an object of their own beside it, the way Transform
        # to Modal Coordinates leaves its result (2026-10-27): the
        # results stay organized, and Merge puts them back together.
        source = self.name_of(source)
        set_name = self.name_of(shapes)
        params: dict[str, Any] = {'shapes': set_name, 'quantity': quantity}
        if modes is not None:
            params['modes'] = sorted({int(k) for k in modes})
        if records is not None:
            params['records'] = [int(i) for i in records]
        return self._derive(source, _answered(self, source, params),
                            name or f'{source} Modal Responses',
                            recipe=('compute_modal_responses', params))

    def synthesize_modal_frfs(self, shapes: Any, *, sample_rate: float,
                              frame_length: int,
                              quantity: str = 'acceleration',
                              modes: Sequence[int] | None = None,
                              residual: bool = False,
                              name: str | None = None) -> str:
        """Synthesize each mode's own FRF from a shape set (Synthesize
        Modal FRFs), as a new object beside the set.

        Each record is one mode's modal coordinate per unit modal force,
        at `M1` ... `Mn` against itself, from the mode's frequency,
        damping and modal mass (`core.modal_frf`). The lines are those of
        a test's frame: every `sample_rate / frame_length` Hz from 0 Hz
        to the Nyquist frequency. Modes above the Nyquist frequency are
        kept. Expand to Physical Responses takes the result back to
        physical FRFs through the set, or at a channel table's channels.

        Parameters
        ----------
        shapes : str or object
            The shape set, by name or as the object itself.
        sample_rate : float
            The sample rate the lines follow from, in Hz.
        frame_length : int
            Samples in a frame.
        quantity : str, default 'acceleration'
            The response per modal force: 'displacement', 'velocity' or
            'acceleration'.
        modes : sequence of int, optional
            Which modes, by index in the set from zero; all of them when
            omitted.
        residual : bool, default False
            Carry the set's residual flexibility, what the modes its solve
            did not reach add (`residual_flexibility`): the result records
            it (`modal_residual`), and Expand to Physical Responses adds it
            where the forces are known. The records themselves are the
            modes' alone. The set needs a model behind it (`has_residual`).
        name : str, optional
            What to call the result. Defaults to the set's name followed
            by 'Modal FRFs'.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.

        Raises
        ------
        TypeError
            If `shapes` is not a shape set.
        ValueError
            As `core.modal_frf.synthesize_modal_frfs`: a complex set, a
            mode not in the set, a quantity it does not know, or a sample
            rate or frame length that gives no lines; or a residual asked of
            a set with no model behind it, naming why.
        """
        source = self.name_of(shapes)
        params: dict[str, Any] = {'sample_rate': float(sample_rate),
                                  'frame_length': int(frame_length),
                                  'quantity': quantity}
        if modes is not None:
            params['modes'] = sorted({int(k) for k in modes})
        if residual:
            if not isinstance(self[source], ShapeSet):
                raise TypeError(f'{source!r} is not a shape set')
            self._solved_on(source)
            params['residual'] = True
        return self._derive(source, _synthesized(self, source, params),
                            name or f'{source} Modal FRFs',
                            recipe=('synthesize_modal_frfs', params))

    def element_shapes(self, shapes: Any, *, groups: Sequence[Any] | None = None,
                       modes: Sequence[int] | None = None,
                       name: str | None = None) -> str:
        """Read a solved model's modes as strain at each solid element's
        centroid and rule points (Strain/Stress), as an element shape set
        beside the shape set.

        The model is the geometry in the shape set's group, its element
        groups carrying their materials. Each element is read through its
        own strain matrix (`core.element_shapes`): the six strain
        components, global axes, SI, per unit modal coordinate. The set
        keeps each element's elasticity beside its strain and gives the
        stress from the two when it is asked for. Only solids are read:
        bricks, wedges and tetrahedra.

        Parameters
        ----------
        shapes : str or object
            The solved shape set, by name or as the object itself.
        groups : sequence of int or str, optional
            The element groups to read, by id or name. Every group of
            solids when omitted.
        modes : sequence of int, optional
            Which modes, by index from zero; all of them when omitted.
        name : str, optional
            What to call the result. Defaults to the set's name followed
            by 'Strain/Stress'.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project.

        Raises
        ------
        TypeError
            If `shapes` is not a shape set.
        ValueError
            When the set has no geometry, or as
            `core.element_shapes.element_shapes`: a group that holds
            anything but solids, a set that does not reach the model's
            nodes, a mode not in the set, or a set too large to hold.
        """
        source = self.name_of(shapes)
        if not isinstance(self[source], ShapeSet):
            raise TypeError(f'{source!r} is not a shape set')
        found = self.geometry_for(source)
        if found is None:
            raise ValueError(f'{source} has no geometry: link it with the model it was '
                             'solved on')
        geometry_name, geometry = found
        params: dict[str, Any] = {'geometry': geometry_name}
        if groups is not None:
            params['groups'] = [self._group_of(geometry, g) for g in groups]
        if modes is not None:
            params['modes'] = [int(k) for k in modes]
        return self._derive(source, _read_in_elements(self, source, params),
                            name or f'{source} Strain/Stress',
                            recipe=('element_shapes', params))

    def modes_of_elements(self, shapes: Any) -> tuple[str | None, list[int]] | None:
        """The shape set an element shape set was read from, and which of its modes each of the
        element shape set's is.

        Parameters
        ----------
        shapes : str or object
            The element shape set, by name or as the object itself.

        Returns
        -------
        tuple of (str or None, list of int), or None
            The shape set's name, None when it is gone or its modes are no longer the ones read,
            and each mode's index in it, from zero. None when nothing says what the set was read
            from.

        Raises
        ------
        TypeError
            If `shapes` is not an element shape set.
        """
        name = self.name_of(shapes)
        held = self[name]
        if not isinstance(held, ElementShapeSet):
            raise TypeError(f'{name!r} is not an element shape set')
        record = self.provenance.get(name) or {}
        if record.get('verb') != 'element_shapes':
            return None
        chosen = (record.get('params') or {}).get('modes')
        picks = [int(k) for k in chosen] if chosen is not None else list(range(held.num_shapes))
        if len(picks) != held.num_shapes:
            return None
        source = record.get('source')
        modal = self.get(source)
        if (not isinstance(modal, ShapeSet) or max(picks, default=-1) >= modal.num_shapes
                or not np.allclose(modal.frequency[picks], held.frequency)):
            source = None
        return source, picks

    def read_element_stress(self, shapes: Any, response: Any, *,
                            band: Sequence[float] | None = None) -> ElementStress:
        """Read each element's rms von Mises stress under a random response, without adding it
        to the project: what `compute_element_stress` adds, with its refusals.

        Parameters
        ----------
        shapes : str or object
            The element shape set (`element_shapes`), by name or as the object itself.
        response : str or object
            The CPSD of the forces or of the modal displacements, by name or as the object itself.
        band : sequence of float, optional
            The band to sum over, (low, high) in Hz; every line when omitted.

        Returns
        -------
        ElementStress
            Each element's rms stress, in Pa.
        """
        from .core.element_stress import stress_of

        name, density_name = self.name_of(shapes), self.name_of(response)
        held, density = self[name], self[density_name]
        found = self.modes_of_elements(name)
        if not isinstance(density, Psd):
            raise TypeError(f'{density_name!r} is not a CPSD')
        if density.reference_dof is None:
            raise ValueError(f'{density_name} holds autospectra alone, and stress needs how the '
                             'forces or the modes move together: compute a CPSD')
        if found is None:
            raise ValueError(f'nothing says which modes {name} was read from: read the strain and '
                             'stress again from its shape set')
        source, modes = found
        basis = self.modal_basis(density_name)
        if basis is not None and basis != source:
            raise ValueError(f'{density_name} holds responses of the modes of {basis}, and {name} '
                             f'was read from {source or "a shape set that is gone"}: use the '
                             'CPSD of the forces, or responses of the modes it was read from')
        modal, said = (None, '') if source is None else self._modes_at_forces(source, density_name)
        made = stress_of(held, modes, density, modal,
                         None if band is None else (float(band[0]), float(band[1])),
                         comment=f'{name} under {density_name}{said}')
        self._carry_label(made, [name, density_name])
        return made

    def _modes_at_forces(self, shapes: str, density: str) -> tuple[ShapeSet, str]:
        """The shape set `shapes` at the DOFs `density` has forces at, and how they were matched.
        Forces on another geometry than the set's are matched by place (`project_shapes`): two
        geometries number their nodes apart, and node 201 of a test is not node 201 of its
        model."""
        from .core.correlate import project_shapes
        from .core.element_stress import drives_of

        modal, dofs = self[shapes], drives_of(self[density])
        homes = [self.geometry_for(each) for each in (shapes, density)]
        if not dofs or not any(homes):
            return modal, ''
        for each, home in zip((shapes, density), homes, strict=True):
            if home is None:
                raise ValueError(f'{each} has no geometry; link one to it, so the forces can be '
                                 'placed on the model')
        (_model, on), (theirs, at) = homes
        if on is at:
            return modal, ''
        target = ShapeSet([], [], dofs, np.zeros((0, len(dofs))))
        placed, report = project_shapes(modal, on, target, at)
        if report['dropped']:
            raise ValueError(f'{shapes} has no node near {", ".join(report["dropped"][:6])} of '
                             f'{theirs}, where {density} has forces')
        if report['worst'] < 1e-9:
            return placed, f', its forces placed by {theirs}'
        unit = ' m' if at.units_defined else ''
        return placed, (f', its forces placed by {theirs} at the nearest nodes, up to '
                        f'{report["worst"]:.2g}{unit} away')

    def compute_element_stress(self, shapes: Any, response: Any, *,
                               band: Sequence[float] | None = None,
                               name: str | None = None) -> str:
        """Compute each element's rms von Mises stress under a random response (RMS Stress), as
        a new object beside the element shape set.

        The modal displacements' covariance is their CPSD summed over the band, and an element's
        mean-square stress follows from it and the element's modal stresses, averaged over the
        element's volume (`core.element_stress`). The response is a CPSD of forces at DOFs of the
        shape set the strain was read from, or of its modal displacements
        (`compute_modal_responses` with ``quantity='displacement'``). Modes at 0 Hz strain nothing
        and are left out. Forces on another geometry than the shape set's, such as a test's,
        act at the model's nodes nearest theirs.

        Parameters
        ----------
        shapes : str or object
            The element shape set (`element_shapes`), by name or as the object itself.
        response : str or object
            The CPSD, with every cross term, by name or as the object itself.
        band : sequence of float, optional
            The band to sum over, (low, high) in Hz; every line when omitted.
        name : str, optional
            What to call the result. Defaults to the response's name followed by 'RMS Stress'.

        Returns
        -------
        str
            The name the result was added under, unique within the project.

        Raises
        ------
        TypeError
            If `shapes` is not an element shape set or `response` not a PSD.
        ValueError
            When the response is not a CPSD of forces or modal displacements, lacks a cross term,
            holds a value that is not a number, belongs to another shape set, has a force where
            the model has no node, or has no line in the band.
        """
        source, density = self.name_of(shapes), self.name_of(response)
        params: dict[str, Any] = {'response': density}
        if band is not None:
            params['band'] = [float(band[0]), float(band[1])]
        return self._derive(source, self.read_element_stress(source, density, band=band),
                            name or f'{density} RMS Stress',
                            recipe=('compute_element_stress', params))

    def read_stress_comparison(self, test: Any, field: Any, *,
                               tolerance_db: float = TOLERANCE_DB) -> StressComparison:
        """Compare two element stresses without adding the comparison to the project: what
        `compare_element_stresses` adds, with its refusals.

        Parameters
        ----------
        test, field : str or object
            The stress judged and the one it is judged against, by name or as the objects
            themselves.
        tolerance_db : float, default 3
            The ratio, up or down, that counts as agreement.

        Returns
        -------
        StressComparison
            The ratio on each element both hold, and its scores.
        """
        from .core.element_stress import compare

        names = [self.name_of(test), self.name_of(field)]
        for each in names:
            if not isinstance(self[each], ElementStress):
                raise TypeError(f'{each!r} is not an element stress')
        made = compare(self[names[0]], self[names[1]], tolerance_db)
        self._carry_label(made, names)
        return made

    def compare_element_stresses(self, test: Any, field: Any, *,
                                 tolerance_db: float = TOLERANCE_DB,
                                 name: str | None = None) -> str:
        """Compare two element stresses as a ratio in dB on each element, test over field
        (Compare Stress), as a new object beside the test's.

        The two may be read on two models that hold one component: an element of one is matched
        to the other's by its place and volume, not by its number. The RMS error, the mean and
        the share within the tolerance are weighted by the elements' volumes
        (`core.element_stress.compare`).

        Parameters
        ----------
        test, field : str or object
            The stress judged and the one it is judged against, by name or as the objects
            themselves.
        tolerance_db : float, default 3
            The ratio, up or down, that counts as agreement.
        name : str, optional
            What to call the result. Defaults to the two names, 'A over B'.

        Returns
        -------
        str
            The name the result was added under, unique within the project.

        Raises
        ------
        TypeError
            If either is not an element stress.
        ValueError
            When the two share no element, or the tolerance is not above 0 dB.
        """
        first, second = self.name_of(test), self.name_of(field)
        made = self.read_stress_comparison(first, second, tolerance_db=tolerance_db)
        return self._derive(first, made, name or f'{first} over {second}',
                            recipe=('compare_element_stresses',
                                    {'field': second, 'tolerance_db': float(tolerance_db)}))

    def merge_coincident_nodes(self, source: Any,
                               tolerance: float | None = None,
                               groups: Sequence[int] | None = None,
                               exclude: Sequence[int] | None = None) -> dict:
        """Merge each set of a geometry's coincident nodes into one node
        (Merge Coincident Nodes). Elements are reconnected to the lowest
        node id at each point, and the other nodes are removed.

        Plates are connected only where they share nodes, so this is
        what ties together planes meshed separately, along the lines
        where they meet.

        With `groups`, only the nodes used by those element groups'
        elements are merged. The app offers the merge only on element
        groups picked in the tree, never on the whole geometry, because
        merging every coincident node in a model ties together parts
        that were meant to stay separate. With `groups` left out, the
        whole geometry is merged.

        While an object linked with the geometry names a node the merge
        would remove, the merge raises ValueError, since that object's
        data would refer to a node that no longer exists. Merge first,
        then measure or solve. An object that is not a geometry raises
        TypeError.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        tolerance : float, optional
            How close two nodes must be to be merged, in meters (the
            geometry holds its coordinates in meters). Defaults to
            `Geometry.merge_tolerance`, a millionth of the diagonal of
            the geometry's extent.
        groups : sequence of int, optional
            The element groups whose nodes are merged, by id. Every node
            of the geometry when omitted.
        exclude : sequence of int, optional
            Nodes left out of the merge, by id: the places deselected in
            the app's pane before Merge was pressed.

        Returns
        -------
        dict
            'merged', the nodes removed, 'into', the nodes they became,
            'duplicates', the elements removed for filling a cell another
            already filled, and 'links', the line elements removed for
            joining nodes that became one (`Geometry.merge_collapses`).
        """
        # Brandon, 2026-10-11: the app merges only element groups picked
        # in the tree. With `groups` left out the whole geometry is
        # merged, as scripts and journals written before then expect.
        name = self.name_of(source)
        geometry = self[name]
        if not isinstance(geometry, Geometry):
            raise TypeError(f'{name!r} is not a geometry')
        if tolerance is None:
            tolerance = geometry.merge_tolerance()
        going = {node for spot in geometry.coincident_spots(
            tolerance, groups, exclude) for node in spot[1:]}
        self._refuse_linked(name, going, 'the merge would remove — merge')
        return geometry.merge_coincident_nodes(tolerance, groups, exclude)

    def _refuse_linked(self, name: str, nodes, what: str) -> None:
        """Refuse a change to geometry `name`'s `nodes` while an object
        linked with it names one: its data would point at a node that is
        gone, or somewhere it was not measured or solved. `what` finishes
        the sentence: what the change does to it, and what to do first."""
        for other in self.object_group_of(name) or []:
            if other == name:
                continue
            clash = sorted(_dof_nodes(self.get(other)) & set(nodes))
            if clash:
                raise ValueError(
                    f'{other} names node {clash[0]}, which {what} before '
                    'measuring or solving, or unlink it first')

    def align_meshes(self, source: Any, reach: float | None = None,
                     groups: Sequence[int] | None = None,
                     exclude: Sequence[int] | None = None) -> dict:
        """Move the coarser mesh's nodes onto the finer mesh's nodes where
        parts meshed separately meet or overlap (Align Meshes), so Merge
        Coincident Nodes can join them next.

        Each node of the coarser piece within `reach` of the finer
        piece's surface is moved onto its nearest node there
        (`Geometry.align_moves`). The app offers this on element groups
        picked in the tree, as it does the merge. While an object linked
        with the geometry names a node that would move, this raises
        ValueError, since that object's data was measured or solved
        where the node was.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        reach : float, optional
            How far a node may move, in meters (the geometry holds its
            coordinates in meters). Defaults to half the coarsest piece's
            spacing (`Geometry.align_reach`).
        groups : sequence of int, optional
            The element groups whose pieces are aligned, by id. Every
            element of the geometry when omitted.
        exclude : sequence of int, optional
            Nodes left out, by id: the moves deselected in the app's pane
            before Align was pressed, both nodes of each.

        Returns
        -------
        dict
            'moved', how many nodes moved; 'farthest', the longest move,
            in meters.
        """
        # Align Meshes added by Brandon, 2026-10-11.
        name = self.name_of(source)
        geometry = self[name]
        if not isinstance(geometry, Geometry):
            raise TypeError(f'{name!r} is not a geometry')
        if reach is None:
            reach = geometry.align_reach(groups) or 0.0
        moving = {a for a, _b in geometry.align_moves(reach, groups, exclude)}
        self._refuse_linked(name, moving, 'aligning would move — align')
        return geometry.align_meshes(reach, groups, exclude)

    def surface_of(self, source: Any, shapes: Any = None,
                   modes: Iterable[int] | None = None,
                   groups: Iterable[int] | None = None
                   ) -> tuple[Geometry, ShapeSet | None, dict]:
        """What `remove_internal_nodes` would add, without adding it: the
        geometry's surface (`core.surface.surface`), the shape set given
        at the surface's nodes, and a report.

        The nodes kept for data are those any object in the project names
        (a record's responses and references, a shape set's DOFs, a
        channel table's nodes), apart from the shape sets linked with the
        geometry and the one given, which are the model's own and name
        every node it has.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        shapes : str or object, optional
            A shape set on the geometry to cut to the surface's nodes.
            None for the geometry alone.
        modes : iterable of int, optional
            The set's modes to keep, by index from zero, such as the ones
            picked in the tree. Every mode when omitted.
        groups : iterable of int, optional
            The element groups whose internal nodes go, by id, such as the
            ones picked in the tree. Every group when omitted.

        Returns
        -------
        (Geometry, ShapeSet or None, dict)
            The surface; the shape set cut to it, or None; and the
            report: `core.surface.surface`'s counts, 'dofs' (the DOFs the
            set had and keeps, when one is given), and 'bytes' and
            'surface_bytes', about how much the geometry and the set take
            in a `.hforge` file and how much the surface and the cut set
            would.

        Raises
        ------
        TypeError
            If `source` is not a geometry or `shapes` not a shape set.
        ValueError
            If the geometry, or the groups given, have no solid elements
            (every node of them is on the outside already), a group is not
            the geometry's, or the set names a node the geometry does not
            have.
        """
        from .core.surface import stored_bytes, surface

        name = self.name_of(source)
        geometry = self[name]
        if not isinstance(geometry, Geometry):
            raise TypeError(f'{name!r} is not a geometry')
        set_name = None if shapes is None else self.name_of(shapes)
        if set_name is not None:
            if not isinstance(self[set_name], ShapeSet):
                raise TypeError(f'{set_name!r} is not a shape set')
            outside = sorted(_dof_nodes(self[set_name]) - set(geometry.node_id.tolist()))
            if outside:
                raise ValueError(f'{set_name} names node {outside[0]}, which {name} does not '
                                 'have: pick the geometry the set is on')
        own = {member for member in self.object_group_of(name) or ()
               if isinstance(self.get(member), ShapeSet)} | {set_name}
        data: set[int] = set()
        for other, obj in self.items():
            if other == name or other in own:
                continue
            data |= _dof_nodes(obj)
            frame = getattr(obj, 'frame', None)
            if frame is not None and 'node' in getattr(frame, 'columns', ()):
                data.update(int(n) for n in frame['node'].dropna())
        if groups is not None:
            groups = [int(g) for g in groups]
            missing = sorted(set(groups) - {int(g) for g in geometry.group_id})
            if missing:
                raise ValueError(f'{name} has no element group {missing[0]}')
        made, report = surface(geometry, keep=data, groups=groups)
        if not report['solids']:
            if groups is not None:
                listed = ', '.join(str(g) for g in groups)
                raise ValueError(f'element group{"s" if len(groups) > 1 else ""} {listed} of '
                                 f'{name} hold{"" if len(groups) > 1 else "s"} no solid '
                                 'elements: every node of them is on the outside already')
            raise ValueError(f'{name} has no solid elements: every node of it is on the '
                             'outside already')
        cut = (None if set_name is None
               else self[set_name].at_nodes(made.node_id.tolist()).kept(
                   None if modes is None else list(modes)))
        report['bytes'] = stored_bytes(geometry)
        report['surface_bytes'] = stored_bytes(made)
        if cut is not None:
            report['dofs'] = (self[set_name].num_dofs, cut.num_dofs)
            report['bytes'] += stored_bytes(self[set_name])
            report['surface_bytes'] += stored_bytes(cut)
        return made, cut, report

    def remove_internal_nodes(self, source: Any, shapes: Any = None,
                              modes: Iterable[int] | None = None,
                              groups: Iterable[int] | None = None,
                              name: str | None = None) -> dict:
        """Add a geometry's surface, its nodes inside each element group
        dropped and its solids replaced by their outer faces, and, when a
        shape set is given, that set at the surface's nodes (Remove
        Internal Nodes).

        A large finite element model of solids holds most of its nodes,
        and most of its shapes' values, inside its parts, where no test
        measures. The surface keeps every node on the outside of an
        element group it belongs to, the nodes no element uses, and the
        nodes data in the project names (`surface_of`), so it draws as
        the model did and a set cut to it compares with a test's as the
        model's did. Only what is given is reduced: the geometry, or the
        element groups of it named, and the one set named. The results are new objects, linked together
        when there are two; the geometry and the set are left as they
        were, to be deleted once the surface is checked, which is what
        makes the file smaller.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        shapes : str or object, optional
            A shape set on the geometry to cut to the surface's nodes.
        modes : iterable of int, optional
            The set's modes to keep, by index from zero, such as the ones
            picked in the tree. Every mode when omitted.
        groups : iterable of int, optional
            The element groups whose internal nodes go, by id, such as the
            ones picked in the tree. Every group when omitted.
        name : str, optional
            What to call the surface. Defaults to the geometry's name
            followed by ' surface'; the set is its own name followed by
            ' surface'.

        Returns
        -------
        dict
            `surface_of`'s report, with 'geometry', the surface's name,
            and 'shapes', the name the set was added under, or None.

        Raises
        ------
        TypeError
            If `source` is not a geometry or `shapes` not a shape set.
        ValueError
            As `surface_of` raises it.
        """
        source = self.name_of(source)
        made, cut, report = self.surface_of(source, shapes, modes, groups)
        added = self.add(name or f'{source} surface', made)
        added_set = None
        if cut is not None:
            added_set = self.add(f'{self.name_of(shapes)} surface', cut)
            self.link(added, added_set)
        return {**report, 'geometry': added, 'shapes': added_set}

    def new_geometry(self, name: str = 'Geometry', *,
                     unit: str = 'm') -> str:
        """Add an empty geometry to build a model in (the project's +
        button). Its parts are added as solids (`add_solid_plate`,
        `add_solid_block` and the rest) and meshed with `mesh_solids`,
        and links in the app's add mode.

        Parameters
        ----------
        name : str, default 'Geometry'
            What to call it.
        unit : str, default 'm'
            Its length unit. Coordinates are held in SI either way; the
            geometry records this as the unit it was built in.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        return self.add(name, Geometry(node_id=[], node_xyz=np.empty((0, 3)),
                                       length_unit=unit))

    def new_channel_table(self, name: str = 'Channel Table') -> str:
        """Add an empty channel table to fill in by hand (the project's
        New Channel Table). Channels are added with `add_channels`, and
        their cells are typed in the app or set with `set_cell`.

        Parameters
        ----------
        name : str, default 'Channel Table'
            What to call it.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        # Brandon, 2026-10-22: as an empty geometry can be made.
        return self.add(name, ChannelTable({column: [] for column
                                            in ChannelTable.CORE}))

    def add_channels(self, source: Any, count: int = 1) -> list[int]:
        """Add blank channels to a channel table, numbered on from its
        highest channel.

        Parameters
        ----------
        source : str or ChannelTable
            The channel table, by name or as the object itself.
        count : int, default 1
            How many channels to add.

        Returns
        -------
        list of int
            The new channels' numbers.

        Raises
        ------
        TypeError
            If the object is not a channel table.
        """
        name = self.name_of(source)
        table = self[name]
        if not isinstance(table, ChannelTable):
            raise TypeError(f'{name!r} is not a channel table')
        return table.add_channels(count)

    def delete_channels(self, source: Any, channels: Any) -> list[int]:
        """Delete channels from a channel table, by channel number, as
        Delete does on the table's rows or on its channels in the tree.

        Parameters
        ----------
        source : str or ChannelTable
            The channel table, by name or as the object itself.
        channels : int or sequence of int
            The numbers of the channels to delete, as the table's
            Channel column gives them.

        Returns
        -------
        list of int
            The numbers deleted, in order.

        Raises
        ------
        TypeError
            If the object is not a channel table.
        ValueError
            If no channel is named, a number is not one of the table's
            channels, or every channel would go: a channel table keeps
            one, and the table itself is removed instead.
        """
        name = self.name_of(source)
        table = self[name]
        if not isinstance(table, ChannelTable):
            raise TypeError(f'{name!r} is not a channel table')
        numbers = sorted({int(n) for n in np.atleast_1d(channels)})
        if not numbers:
            raise ValueError('name the channels to delete')
        held = {int(n): row for row, n in enumerate(table.frame['channel'])}
        missing = [n for n in numbers if n not in held]
        if missing:
            raise ValueError(f'{name} has no channel {", ".join(str(n) for n in missing)}')
        table.delete_channels([held[n] for n in numbers])
        return numbers

    def set_view(self, source: Any, view: View | None = None) -> None:
        """Set the view a geometry opens on in 3-D, in the app, the report
        and every exported figure.

        In the app, Set Default View captures the view on screen; from a
        script the view is given, for example a model built Y-up seen
        from the front and above. Everything drawn on the geometry (its
        shapes, an ODS, the DOF arrows) opens on this view too, and Reset
        View returns to it. The nodes are not rotated; only the viewing
        direction changes. An object that is not a geometry, or a `view`
        that is not a View, raises TypeError.

        Parameters
        ----------
        source : str or Geometry
            The geometry, by name or as the object itself.
        view : View, optional
            Where the eye is, seen from the model's center, and which way
            is up. None returns to the default isometric view (from
            +X+Y+Z, Z up).

        Returns
        -------
        None

        Examples
        --------
        >>> from hertzforge import View
        >>> project.set_view('BARC', View(eye=(1, 1, -1), up=(0, 1, 0)))  # doctest: +SKIP
        """
        # The nodes are not turned, only how the model is looked at
        # (Brandon, 2026-09-27).
        name = self.name_of(source)
        geometry = self[name]
        if not isinstance(geometry, Geometry):
            raise TypeError(f'{name!r} is not a geometry')
        if view is not None and not isinstance(view, View):
            raise TypeError('view must be a View, or None for the default')
        geometry.view = view

    def tie_elements(self, source: Any, elements: Any, to: Any,
                     group: str | None = None) -> dict:
        """Tie a patch of a geometry's elements rigidly to the part under
        it (Tie), as for a bolted joint modeled from the elements its
        washer covers.

        Each node of the patch is joined by a rigid, massless link to the
        nearest node of `to` (`mesh.tie`).

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        elements : sequence of int
            The patch, by element id.
        to : str, int or sequence of int
            An element group, by name or id, or a second patch, by
            element ids.
        group : str, optional
            The element group the links go into, made rigid if new.
            Defaults to the geometry's first rigid element group, or a
            new one named 'ties'.

        Returns
        -------
        dict
            'links', how many were added; 'shared', patch nodes the
            target already holds; 'group', where the links went.
        """
        from .core import mesh

        name = self.name_of(source)
        geometry = self[name]
        if not isinstance(geometry, Geometry):
            raise TypeError(f'{name!r} is not a geometry')
        to = to if isinstance(to, (str, int)) else [int(e) for e in to]
        return mesh.tie(geometry, [int(e) for e in elements], to, group)

    def merge_groups(self, source: Any, groups: Any) -> dict:
        """Merge a geometry's element groups into one (Merge Element
        Groups). The first group keeps its id, name and properties, and
        the other groups' elements move into it.

        The merge is refused unless the groups hold the same element
        types and have the same material and thickness or section
        (`Geometry.merge_refusal`).

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        groups : sequence of int
            The element groups, by id; the first is the one kept.

        Returns
        -------
        dict
            'into', the element group kept; 'groups', how many merged
            into it; 'elements', how many elements moved.
        """
        name = self.name_of(source)
        geometry = self[name]
        if not isinstance(geometry, Geometry):
            raise TypeError(f'{name!r} is not a geometry')
        return geometry.merge_groups([int(b) for b in groups])

    def _solid_geometry(self, source: Any) -> tuple[str, Geometry]:
        name = self.name_of(source)
        geometry = self[name]
        if not isinstance(geometry, Geometry):
            raise TypeError(f'{name!r} is not a geometry')
        return name, geometry

    @staticmethod
    def _solid_scale(geometry: Geometry, unit: str) -> float:
        """What turns lengths typed in `unit` into the geometry's own:
        meters once its units are defined, as given before."""
        from .units import si_transform

        return (si_transform(unit, 'length')[0]
                if geometry.length_unit is not None else 1.0)

    def add_solid_block(self, source: Any, center: Any, widths: Any,
                        angles: Any = (0.0, 0.0, 0.0), name: str = '', *,
                        corner: float = 0.0, unit: str = 'm') -> int:
        """Add a block to a geometry's solids (`core.solids`). A solid is
        a shape to build a part from and mesh later; it adds no elements.

        The block is `widths` across along its own axes, centered at
        `center` and rotated by `angles`.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        center, widths : array_like
            Three numbers each, in `unit`.
        angles : array_like, default (0, 0, 0)
            Degrees about the geometry's X, then Y, then Z axes.
        name : str, optional
            What to call it.
        corner : float, default 0
            The radius its four edges along its own Z are rounded to, in
            `unit`. A window cut with a rounded block leaves fillets.
        unit : str, default 'm'
            The unit the lengths are in. A geometry whose units are not
            defined takes them as given.

        Returns
        -------
        int
            The solid's id.
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        scale = self._solid_scale(geometry, unit)
        return solids.add_block(geometry, np.asarray(center, dtype=float) * scale,
                                np.asarray(widths, dtype=float) * scale,
                                angles, name, float(corner) * scale)

    def add_solid_cylinder(self, source: Any, center: Any, radius: float,
                           length: float, angles: Any = (0.0, 0.0, 0.0),
                           name: str = '', *, unit: str = 'm') -> int:
        """Add a cylinder to a geometry's solids (`core.solids`), of
        `radius` about its own axis and `length` along it, centered at
        `center`.

        With no `angles` its axis is the geometry's Z. A cylinder
        subtracted from a part (`combine_solids`) makes a hole.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        center : array_like
            Three numbers, in `unit`.
        radius, length : float
            In `unit`.
        angles : array_like, default (0, 0, 0)
            Degrees about the geometry's X, then Y, then Z axes.
        name : str, optional
            What to call it.
        unit : str, default 'm'
            The unit the lengths are in. A geometry whose units are not
            defined takes them as given.

        Returns
        -------
        int
            The solid's id.
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        scale = self._solid_scale(geometry, unit)
        return solids.add_cylinder(geometry,
                                   np.asarray(center, dtype=float) * scale,
                                   float(radius) * scale, float(length) * scale,
                                   angles, name)

    def add_solid_cone(self, source: Any, center: Any, base_radius: float,
                       top_radius: float, height: float, angles: Any = (0.0, 0.0, 0.0),
                       name: str = '', *, unit: str = 'm') -> int:
        """Add a cone to a geometry's solids (`core.solids.add_cone`): a
        frustum `height` along its own axis, `base_radius` at its base
        and `top_radius` at its top, either zero for a point, centered at
        `center`.

        With no `angles` its axis is the geometry's Z, its base below.
        Bricks are fitted to it, since no sweep makes a cone.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        center : array_like
            Three numbers, in `unit`.
        base_radius, top_radius, height : float
            In `unit`.
        angles : array_like, default (0, 0, 0)
            Degrees about the geometry's X, then Y, then Z axes.
        name : str, optional
            What to call it.
        unit : str, default 'm'
            The unit the lengths are in. A geometry whose units are not
            defined takes them as given.

        Returns
        -------
        int
            The solid's id.
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        scale = self._solid_scale(geometry, unit)
        return solids.add_cone(geometry, np.asarray(center, dtype=float) * scale,
                               float(base_radius) * scale, float(top_radius) * scale,
                               float(height) * scale, angles, name)

    def add_solid_sphere(self, source: Any, center: Any, radius: float, name: str = '', *,
                         unit: str = 'm') -> int:
        """Add a sphere to a geometry's solids (`core.solids.add_sphere`),
        `radius` about `center`. Bricks are fitted to it.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        center : array_like
            Three numbers, in `unit`.
        radius : float
            In `unit`.
        name : str, optional
            What to call it.
        unit : str, default 'm'
            The unit the lengths are in. A geometry whose units are not
            defined takes them as given.

        Returns
        -------
        int
            The solid's id.
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        scale = self._solid_scale(geometry, unit)
        return solids.add_sphere(geometry, np.asarray(center, dtype=float) * scale,
                                 float(radius) * scale, name)

    def add_solid_plate(self, source: Any, center: Any, widths: Any,
                        angles: Any = (0.0, 0.0, 0.0), name: str = '', *,
                        unit: str = 'm') -> int:
        """Add a plate to a geometry's solids (`core.solids.add_plate`): a
        flat rectangle `widths` across along its own X and Y, centered at
        `center`.

        With no `angles` it lies in the geometry's XY plane. A plate has
        no thickness of its own: it is meshed into plates (`mesh_solids`
        with shells), and their element group takes the thickness. A
        cylinder subtracted from it (`combine_solids`) makes a hole.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        center : array_like
            Three numbers, in `unit`.
        widths : array_like
            Two numbers, in `unit`: along its own X, then Y.
        angles : array_like, default (0, 0, 0)
            Degrees about the geometry's X, then Y, then Z axes.
        name : str, optional
            What to call it.
        unit : str, default 'm'
            The unit the lengths are in. A geometry whose units are not
            defined takes them as given.

        Returns
        -------
        int
            The solid's id.
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        scale = self._solid_scale(geometry, unit)
        return solids.add_plate(geometry, np.asarray(center, dtype=float) * scale,
                                np.ravel(np.asarray(widths, dtype=float))[:2] * scale,
                                angles, name)

    def add_solid_disk(self, source: Any, center: Any, radius: float,
                       angles: Any = (0.0, 0.0, 0.0), name: str = '', *,
                       unit: str = 'm') -> int:
        """Add a disk to a geometry's solids (`core.solids.add_disk`): a
        flat circle of `radius` in its own XY plane, centered at
        `center`.

        With no `angles` it lies in the geometry's XY plane. As a
        plate's, its thickness is set on the element group it is meshed
        into (`mesh_solids` with shells).

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        center : array_like
            Three numbers, in `unit`.
        radius : float
            In `unit`.
        angles : array_like, default (0, 0, 0)
            Degrees about the geometry's X, then Y, then Z axes.
        name : str, optional
            What to call it.
        unit : str, default 'm'
            The unit the lengths are in. A geometry whose units are not
            defined takes them as given.

        Returns
        -------
        int
            The solid's id.
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        scale = self._solid_scale(geometry, unit)
        return solids.add_disk(geometry, np.asarray(center, dtype=float) * scale,
                               float(radius) * scale, angles, name)

    def add_solid_section(self, source: Any, shape: str, center: Any,
                          dimensions: Any, length: float,
                          angles: Any = (0.0, 0.0, 0.0), name: str = '', *,
                          unit: str = 'm') -> int:
        """Add a structural section to a geometry's solids
        (`core.solids.add_section`): an I-beam, channel, tee, angle,
        rectangular tube or round tube, `length` along its own axis.

        It is sized by its own dimensions, which `edit_solid` can change
        later.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        shape : str
            One of `core.solids.SECTIONS`: 'I-beam', 'channel', 'tee',
            'angle', 'rectangular tube' or 'round tube'.
        center : array_like
            Three numbers, in `unit`: the center of the box it fills.
        dimensions : sequence of float
            In `unit`, in the order `SECTIONS[shape]` names them. For an
            I-beam these are the depth, flange width, flange thickness
            and web thickness, the same as the beam element's section.
        length : float
            In `unit`.
        angles : array_like, default (0, 0, 0)
            Degrees about the geometry's X, then Y, then Z axes. With
            none it runs along Z.
        name : str, optional
            What to call it.
        unit : str, default 'm'
            The unit the lengths are in. A geometry whose units are not
            defined takes them as given.

        Returns
        -------
        int
            The solid's id.
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        scale = self._solid_scale(geometry, unit)
        return solids.add_section(geometry, shape,
                                  np.asarray(center, dtype=float) * scale,
                                  np.asarray(dimensions, dtype=float) * scale,
                                  float(length) * scale, angles, name)

    def add_solid_hole(self, source: Any, center: Any, diameter: float,
                       depth: float | None = None, angles: Any = (0.0, 0.0, 0.0),
                       name: str = '', *, counterbore: Any = None,
                       unit: str = 'm') -> int:
        """Add a hole to a geometry's solids (`core.solids.add_hole`), to
        be subtracted from a part with `combine_solids`.

        The hole enters at `center` and runs `depth` along its own -Z,
        or through the part it is cut from when `depth` is None. A
        counterbore makes it wider at the entry.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        center : array_like
            Where it enters, three numbers in `unit`.
        diameter : float
            In `unit`.
        depth : float, optional
            In `unit`. None for a through hole.
        angles : array_like, default (0, 0, 0)
            Degrees about the geometry's X, then Y, then Z axes. With
            none it runs down Z.
        name : str, optional
            What to call it.
        counterbore : (float, float), optional
            Its diameter and depth, in `unit`.
        unit : str, default 'm'
            The unit the lengths are in. A geometry whose units are not
            defined takes them as given.

        Returns
        -------
        int
            The solid's id.
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        scale = self._solid_scale(geometry, unit)
        return solids.add_hole(
            geometry, np.asarray(center, dtype=float) * scale, float(diameter) * scale,
            None if depth is None else float(depth) * scale, angles, name,
            None if counterbore is None else
            tuple(float(v) * scale for v in counterbore))

    def _data_nodes(self) -> set[int]:
        """Every node some data in the project is measured or solved at:
        the nodes its DOFs name — records' responses and references,
        shapes' coordinates, the channel table's nodes."""
        found: set[int] = set()
        for obj in self.values():
            found |= _dof_nodes(obj)
            # a channel table's nodes: its frame's column, blanks left out
            frame = getattr(obj, 'frame', None)
            if frame is not None and 'node' in getattr(frame, 'columns', ()):
                found.update(int(n) for n in frame['node'].dropna())
        return found

    def delete_elements(self, source: Any, ids: Any) -> dict:
        """Delete a geometry's elements and the nodes only they used,
        except nodes where data in the project is measured or solved
        (`Geometry.delete_elements`).

        Deleting a meshed part's bricks removes its nodes, while deleting
        a test geometry's panels leaves its measurement points.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        ids : sequence of int
            The elements, by id.

        Returns
        -------
        dict
            'elements' and 'nodes', how many were deleted.
        """
        # Nodes data uses are kept (Brandon, 2026-10-12).
        _name, geometry = self._solid_geometry(source)
        return geometry.delete_elements([int(i) for i in ids], nodes=True,
                                        keep=sorted(self._data_nodes()))

    def delete_element_groups(self, source: Any, ids: Any) -> dict:
        """Delete a geometry's element groups with their elements and the
        nodes only they used, except nodes where data in the project is
        measured or solved (`Geometry.delete_groups`).

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        ids : sequence of int
            The element groups, by id.

        Returns
        -------
        dict
            'groups', 'elements' and 'nodes', how many were deleted.
        """
        _name, geometry = self._solid_geometry(source)
        return geometry.delete_groups([int(i) for i in ids],
                                      keep=sorted(self._data_nodes()))

    def edit_solid(self, source: Any, solid_id: int, *, center: Any = None,
                   widths: Any = None, angles: Any = None, radius: Any = None,
                   length: Any = None, corner: Any = None, counts: Any = None,
                   spacing: Any = None, dimensions: Any = None, name: Any = None,
                   top_radius: Any = None, unit: str = 'm') -> None:
        """Change a solid after it is made (`core.solids.edit`). Anything
        not given is kept.

        The values that can be changed are a block's center, widths,
        angles and corner; a cylinder's center, radius, length and
        angles; a cone's center, radius (at its base), top radius,
        length (its height) and angles; a sphere's center and radius; a
        plate's center, widths and angles; a disk's center, radius and
        angles; a section's center, dimensions, length and angles; a
        hole's center, dimensions and angles; a pattern's counts and
        spacing; and any solid's name. A boolean the solid is part of
        changes with it. A mesh made from it does not, until Mesh Solids
        meshes it again.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        solid_id : int
            Which solid.
        center, widths, angles, radius, length, corner, name : optional
            As `add_solid_block` and `add_solid_cylinder` take them,
            lengths in `unit`.
        counts, spacing : optional
            As `pattern_solids` takes them.
        top_radius : float, optional
            A cone's, in `unit`.
        dimensions : sequence of float, optional
            A section's, as `add_solid_section` takes them, or a hole's:
            its diameter, its depth (zero for a through hole) and its
            counterbore's diameter and depth (zeros for none), in `unit`.
        unit : str, default 'm'
            The unit the lengths are in. A geometry whose units are not
            defined takes them as given.

        Returns
        -------
        None
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        scale = self._solid_scale(geometry, unit)
        changes = {key: value for key, value in (
            ('center', center), ('widths', widths), ('angles', angles),
            ('radius', radius), ('length', length), ('corner', corner),
            ('counts', counts), ('spacing', spacing), ('dimensions', dimensions),
            ('top_radius', top_radius), ('name', name)) if value is not None}
        for key in ('center', 'widths', 'spacing', 'dimensions'):
            if key in changes:
                changes[key] = np.asarray(changes[key], dtype=float) * scale
        for key in ('radius', 'length', 'corner', 'top_radius'):
            if key in changes:
                changes[key] = float(changes[key]) * scale
        solids.edit(geometry, int(solid_id), **changes)

    def move_solids(self, source: Any, ids: Any, offset: Any = (0.0, 0.0, 0.0),
                    turn: Any = (0.0, 0.0, 0.0), *, unit: str = 'm') -> int:
        """Move whole solids (`core.solids.move`): a part and every solid
        it is made of, rotated by `turn` about the center of their extent
        and then translated by `offset`.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        ids : sequence of int
            The solids, by id.
        offset : array_like, default (0, 0, 0)
            The translation, in `unit`.
        turn : array_like, default (0, 0, 0)
            Degrees about the geometry's X, then Y, then Z axes.
        unit : str, default 'm'
            The unit the offset is in. A geometry whose units are not
            defined takes it as given.

        Returns
        -------
        int
            How many primitive solids moved (blocks, cylinders, sections
            and holes).
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        scale = self._solid_scale(geometry, unit)
        return solids.move(geometry, ids, np.asarray(offset, dtype=float) * scale,
                           turn)

    def combine_solids(self, source: Any, operation: str, ids: Any,
                       name: str = '') -> int:
        """Add a boolean of a geometry's solids: 'union', 'subtract' (the
        others subtracted from the first) or 'intersect'.

        The solids combined become part of the new solid, and only the
        new solid is listed as a part. A solid already part of another
        boolean is refused.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        operation : str
            'union', 'subtract' or 'intersect'.
        ids : sequence of int
            Two or more solids, by id, in order.
        name : str, optional
            What to call it. Defaults to the first solid's name.

        Returns
        -------
        int
            The new solid's id.
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        return solids.combine(geometry, operation, ids, name)

    def reorder_solids(self, source: Any, ids: Any, *,
                       within: int | None = None) -> None:
        """Put a geometry's solids in a new order (a drag in the tree):
        its parts, or with `within` one boolean's own solids. A
        subtraction cuts every solid after its first from the first, so
        the order decides what is cut (`core.solids.reorder`).

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        ids : sequence of int
            Every one of the solids being ordered, in the new order.
        within : int, optional
            The boolean or pattern whose solids these are; the parts
            when omitted.

        Returns
        -------
        None
            The geometry is changed in place.
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        solids.reorder(geometry, ids, within)

    def copy_solids(self, source: Any, ids: Any, *,
                    into: Any = None) -> list[int]:
        """Copy a geometry's solids, recipe and all, into the same
        geometry or another (Copy and Paste on solid rows). Returns the
        new top-level ids.

        A boolean or a pattern is copied with every solid it is made of
        (`core.solids.copy`), so the copy is edited on its own. A named
        solid's copy is '<name> copy'.

        Parameters
        ----------
        source : str or object
            The geometry the solids are in, by name or as the object.
        ids : sequence of int
            The solids, by id.
        into : str or object, optional
            The geometry the copies go into; the same one when omitted.
            Both geometries hold their coordinates the same way, with
            units defined or not, or the copy is refused.

        Returns
        -------
        list of int
            The new solids' ids, in the order of `ids`.
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        target = geometry if into is None else self._solid_geometry(into)[1]
        return solids.copy(geometry, ids, into=target)

    def pattern_solids(self, source: Any, ids: Any, counts: Any, spacing: Any,
                       *, unit: str = 'm') -> int:
        """Pattern a geometry's solids in rows, columns and layers
        (Pattern): `counts` along X, Y and Z, the originals included,
        `spacing` apart.

        The pattern is one solid made from the originals
        (`core.solids.pattern`), so changing an original changes every
        copy. Its counts and spacing are changed with `edit_solid`.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        ids : sequence of int
            The solids to copy, by id.
        counts : sequence of int
            How many along X, Y and Z.
        spacing : sequence of float
            How far apart along X, Y and Z, in `unit`.
        unit : str, default 'm'
            The unit the spacing is in. A geometry whose units are not
            defined takes it as given.

        Returns
        -------
        int
            The pattern's id.
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        scale = self._solid_scale(geometry, unit)
        return solids.pattern(geometry, ids, counts,
                              np.asarray(spacing, dtype=float) * scale)

    def mesh_solids(self, source: Any, ids: Any, size: float | None = None, *,
                    unit: str = 'm', apart: bool = False,
                    parts_apart: bool = False, elements: str = 'hexes',
                    progress: Any = None, sizes: Any = None) -> dict:
        """Mesh a geometry's solids into bricks, tetrahedra or shells
        (Mesh Solids). Each part becomes an element group named for it.

        With `elements` 'hexes', parts that are an extrusion along X, Y
        or Z are meshed on one grid cut at every flat face, with their
        holes rounded (`core.solids.extrusion_mesh`); a union that is
        no extrusion in pieces, each operand swept where it is one and
        fitted where it is not, at its own size, joined where the
        grids meet and tied at the seams where they do not; and any
        other shape on a grid fitted to it (`core.hexmesh.overlay_mesh`);
        `core.solids.brick_mesh` picks. With 'tetras', the parts are
        meshed into ten-node tetrahedra from their recipe's signed
        distance (`core.tetmesh.tet_mesh`). With 'quads' or 'triangles'
        they are meshed into shells (`core.shells.shell_mesh`): a plate
        or a disk, with what is cut from it, on its plane, and a solid
        with a volume on its outer surface, the surface of its bricks
        for quads and of its tetrahedra for triangles; the thickness is
        set on the element group. A plate or a disk is meshed into
        shells only. Parts
        meshed together share nodes where they touch. The solids are
        kept so they can be meshed again, and a part meshed again
        replaces its earlier mesh: the elements of the element group it
        was meshed into (`Geometry.group_solids`) are deleted, and the
        group, its name and its material are kept.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        ids : sequence of int
            The parts, by id: solids no other solid uses.
        size : float, optional
            The target element size, in `unit`. Defaults to half the
            thinnest feature (`core.solids.mesh_size`; a plate's or a
            disk's measured across its plane, `core.shells.mesh_size`).
        unit : str, default 'm'
            The unit the size is in. A geometry whose units are not
            defined takes it as given.
        apart : bool, default False
            Join the bricks only to nodes of their own element groups
            (`mesh.join`), so a part meshed beside an existing one keeps
            nodes of its own where they touch.
        parts_apart : bool, default False
            Give each part meshed here its own nodes where the parts
            touch each other. They are still on one grid, so their nodes
            coincide and can be merged later where bolts go. Bricks
            only.
        elements : {'hexes', 'tetras', 'quads', 'triangles'}, default 'hexes'
            The element type, as the tree names the families; 'bricks'
            and 'tets' are taken to mean the same. 'quads' and
            'triangles' are shells.
        progress : callable, optional
            Called with ``(done, total)`` as the mesh goes
            (`core.solids.extrusion_mesh`, `core.tetmesh.tet_mesh`). The
            app's progress bar uses it; a script can print it.
        sizes : mapping of int to float, optional
            A size per piece of a union meshed in pieces, by solid id,
            in `unit`; a piece without one takes `size`. Bricks only.

        Returns
        -------
        dict
            For bricks, what `brick_mesh` gives, 'method' included (in
            pieces, 'pieces' lists each piece's readings, 'seam_shared'
            the nodes shared at the seams, 'ties' the nodes joined there
            by rigid links and 'seams' the mated surfaces that join
            them); for tetrahedra, 'tets', 'nodes', 'steps', 'quality',
            'poor', 'slivers' and 'shortest' as `tet_mesh` gives them;
            for shells, what `shell_mesh` gives; and every way 'added', 'shared' and 'groups' as `mesh.join`
            gives them, 'replaced', how many elements of the parts'
            earlier mesh were replaced, 'mates_dropped', how many
            mated surfaces on that mesh went with it, and 'cleared',
            {group name: what was taken off it} for each group the
            solids went into that carried a section, a thickness or an
            orientation (solids take a material alone, which is kept).
        """
        from .core import mesh, shells, solids, tetmesh

        elements = {'bricks': 'hexes', 'tets': 'tetras'}.get(elements, elements)
        if elements not in ('hexes', 'tetras', 'quads', 'triangles'):
            raise ValueError("elements is 'hexes', 'tetras', 'quads' or 'triangles', "
                             f'not {elements!r}')
        _name, geometry = self._solid_geometry(source)
        ids = [int(i) for i in ids]
        shell = elements in ('quads', 'triangles')
        flat = [i for i in ids if solids.is_flat(geometry, i)]
        if flat and not shell:
            raise ValueError(f'{solids.piece_name(geometry, flat[0])} is flat: a plate '
                             'or a disk is meshed into shells, quads or triangles')
        held = ((shells.mesh_size if shell else solids.mesh_size)(geometry, ids)
                if size is None
                else float(size) * self._solid_scale(geometry, unit))
        scale = self._solid_scale(geometry, unit)
        if shell:
            part, made = shells.shell_mesh(geometry, ids, held,
                                           triangles=elements == 'triangles',
                                           progress=progress)
        elif elements == 'tetras':
            part, made = tetmesh.tet_mesh(geometry, ids, held, progress=progress)
        else:
            part, made = solids.brick_mesh(
                geometry, ids, held, parts_apart, progress=progress,
                sizes={int(k): float(v) * scale for k, v in (sizes or {}).items()})
        # meshed again, a part replaces its earlier mesh (Brandon,
        # 2026-10-12): the bricks of the element groups this mesh joins
        # by name go first, with the nodes only they used unless data
        # uses them. The groups stay, and their materials with them.
        # Left in, the new bricks that landed on old ones were left out
        # as already there, and a table meshed again without its legs
        # kept the legs' bricks. The rigid links on those bricks' nodes,
        # the seams' ties above all, go with them: left in, they would
        # hold the old nodes and point the new mesh at them
        remeshed = solids.groups_meshed_again(geometry, ids, part)
        replaced = [int(e) for e in solids.meshed_elements(geometry, remeshed)]
        # and the mated surfaces on them: their nodes are the old mesh's
        # (a union meshed in pieces brings its seams again, in `part`)
        from .core import mates

        dropped = mates.delete(geometry, mates.naming_groups(geometry, remeshed))
        if replaced:
            replaced += [int(e) for e in mesh.links_on(geometry, replaced)]
            geometry.delete_elements(replaced, nodes=True, keep=sorted(self._data_nodes()))
        found = mesh.join(geometry, part, apart=apart)
        cleared = _solids_take_a_material_alone(geometry, found['groups'])
        return {**made, 'added': found['added'], 'shared': found['shared'],
                'groups': found['groups'], 'replaced': len(replaced),
                'mates_dropped': dropped, 'cleared': cleared}

    def detect_mated_surfaces(self, source: Any, groups: Any = None,
                              tolerance: float | None = None, *,
                              unit: str = 'm') -> list[dict]:
        """The patches where element groups' surfaces mate
        (`core.mates.detect`): the nodes on one group's outer faces that
        lie on another's, within `tolerance`, one patch per connected
        piece. The finer side is the first, and follows.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        groups : sequence of int or str, optional
            The element groups, by id or name; every group of plates or
            solids when omitted.
        tolerance : float, optional
            How far a node may be from the other's faces, in `unit`;
            `core.mates.mate_tolerance` when omitted.
        unit : str, default 'm'
            The unit the tolerance is in.

        Returns
        -------
        list of dict
            Each patch's 'groups' (first side's and second side's ids),
            'nodes_a' and 'nodes_b'.
        """
        from .core import mates

        _name, geometry = self._solid_geometry(source)
        held = (None if tolerance is None
                else float(tolerance) * self._solid_scale(geometry, unit))
        ids = None if groups is None else [self._group_of(geometry, g) for g in groups]
        return mates.detect(geometry, ids, held)

    @staticmethod
    def _group_of(geometry: Geometry, group: Any) -> int:
        """An element group's id, from its id or its name."""
        if isinstance(group, str):
            names = list(geometry.group_name)
            if group not in names:
                raise ValueError(f'no element group {group!r}')
            return int(geometry.group_id[names.index(group)])
        return int(group)

    def add_mated_surfaces(self, source: Any, groups: Any, nodes_a: Any, nodes_b: Any, *,
                           normal_mode: str = 'rigid', shear_mode: str = 'rigid',
                           normal_stiffness: float = 0.0, shear_stiffness: float = 0.0,
                           name: str | None = None) -> int:
        """Join two element groups where their surfaces mate (Mate
        Surfaces): when a model is built, each of `nodes_a` is tied to the
        nearest of `nodes_b`, along the normal of the surface it lies on
        and in that surface's plane, each held rigidly, by a stiffness or
        not at all (`fem.Model.add_tie`). The set is kept on the geometry
        (`geometry.mates`), to be edited or deleted later.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        groups : (int or str, int or str)
            The first side's element group and the second's, by id or
            name.
        nodes_a, nodes_b : sequence of int
            The first side's nodes, which follow, and the second's.
        normal_mode, shear_mode : {'rigid', 'stiffness', 'free'}
            How the normal and the plane are held.
        normal_stiffness, shear_stiffness : float
            Each node's stiffness along the normal and in the plane, in
            N/m, where its mode is 'stiffness'.
        name : str, optional
            What to call the set; "first on second" when omitted.

        Returns
        -------
        int
            The set's id.
        """
        from .core import mates

        _name, geometry = self._solid_geometry(source)
        pair = tuple(self._group_of(geometry, g) for g in groups)
        return mates.add(geometry, pair, nodes_a, nodes_b, normal_mode, shear_mode,
                         normal_stiffness, shear_stiffness, name).id

    def mate_surfaces(self, source: Any, groups: Any = None, tolerance: float | None = None,
                      *, unit: str = 'm', normal_mode: str = 'rigid',
                      shear_mode: str = 'rigid', normal_stiffness: float = 0.0,
                      shear_stiffness: float = 0.0) -> list[int]:
        """Join every patch where the element groups' surfaces mate, as
        found (`detect_mated_surfaces`), one set each
        (`add_mated_surfaces`).

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        groups : sequence of int or str, optional
            The element groups; every group of plates or solids when
            omitted.
        tolerance : float, optional
            As `detect_mated_surfaces` takes it, in `unit`.
        unit : str, default 'm'
            The unit the tolerance is in.
        normal_mode, shear_mode, normal_stiffness, shear_stiffness
            As `add_mated_surfaces` takes them.

        Returns
        -------
        list of int
            The sets' ids. None found raises ValueError.
        """
        found = self.detect_mated_surfaces(source, groups, tolerance, unit=unit)
        if not found:
            raise ValueError('no surface of these element groups lies on another')
        return [self.add_mated_surfaces(source, patch['groups'], patch['nodes_a'],
                                        patch['nodes_b'], normal_mode=normal_mode,
                                        shear_mode=shear_mode,
                                        normal_stiffness=normal_stiffness,
                                        shear_stiffness=shear_stiffness)
                for patch in found]

    def edit_mated_surfaces(self, source: Any, mate_id: int, **fields: Any) -> None:
        """Change a set of mated surfaces: its `name`, `nodes_a`,
        `nodes_b`, `normal_mode`, `shear_mode`, `normal_stiffness` or
        `shear_stiffness`
        (`core.mates.change`), refused as `add_mated_surfaces` refuses.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        mate_id : int
            The set.
        **fields
            The fields to change, stiffnesses in N/m.

        Returns
        -------
        None
        """
        from .core import mates

        _name, geometry = self._solid_geometry(source)
        mates.change(geometry, mate_id, **fields)

    def delete_mated_surfaces(self, source: Any, ids: Any) -> int:
        """Delete sets of mated surfaces, by id; returns how many went.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        ids : sequence of int
            The sets.

        Returns
        -------
        int
        """
        from .core import mates

        _name, geometry = self._solid_geometry(source)
        return mates.delete(geometry, ids)

    def delete_solids(self, source: Any, ids: Any) -> int:
        """Delete a geometry's solids, each with every solid it is made
        of (`core.solids.delete`).

        A solid that a boolean still uses is refused unless the boolean
        is deleted with it.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        ids : sequence of int
            The solids, by id.

        Returns
        -------
        int
            How many solids were deleted, the ones inside included.
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        return solids.delete(geometry, ids)

    def separate_solids(self, source: Any, ids: Any) -> int:
        """Take a geometry's booleans and patterns apart (Take Apart).
        Each one is removed, and its operands are parts again
        (`core.solids.separate`).

        A primitive solid, or one that is still part of another, is
        refused.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        ids : sequence of int
            The booleans or patterns, by id.

        Returns
        -------
        int
            How many solids are parts again.
        """
        from .core import solids

        _name, geometry = self._solid_geometry(source)
        return solids.separate(geometry, ids)

    def solve_modes(self, source: Any, *,
                    maximum_frequency: float | None = None,
                    num_modes: int | None = None, damping: float = 0.0,
                    name: str | None = None, progress: Any = None) -> str:
        """Solve the normal modes of a geometry whose element groups have
        properties (Solve Modes). The shapes are added in the geometry's
        group.

        The finite element model is built from the geometry
        (`fem.Model.from_geometry`). Each element group has a material
        and a thickness or a section (`fem.GroupProperties`, set in the
        Element Groups table or on `geometry.group_properties`); each
        quad becomes a plate element, each triangle a triangular plate
        element and each two-node line a beam. Unless a group of points
        is ground, the model is solved free-free, so the six rigid-body
        modes come back at 0 Hz, followed by the elastic modes. A geometry
        with no element group properties raises ValueError. A model whose
        factor will not fit in the machine's memory is solved iteratively
        (`core.iterative_modes`), and each mode's comment then gives its
        residual. Those modes are not counted, so one between them could have
        been missed. A model that the iterative solve does not converge, or that
        will not fit for it either, raises ValueError naming the cause.

        Parameters
        ----------
        source : str or object
            The geometry, by name or as the object itself.
        maximum_frequency : float, optional
            Solve for every mode up to this frequency, in Hz.
        num_modes : int, optional
            Solve for this many modes instead, rigid-body modes included.
        damping : float, default 0.0
            The fraction of critical damping given to every mode. A
            finite element model has no damping of its own.
        name : str, optional
            What to call the result. Defaults to the geometry's name
            with ' Modes' after it.
        progress : callable, optional
            Called with ``(done, total)`` as the solve advances, and with
            a total of `core.progress.BUSY` while a stage runs that
            cannot count itself. The app's progress bar uses it; a
            script can print it.

        Returns
        -------
        str
            The name the shape set was added under.
        """
        from .core.fem import Model

        source = self.name_of(source)
        geometry = self[source]
        if not isinstance(geometry, Geometry):
            raise TypeError(f'{source!r} is not a geometry')
        if not geometry.group_properties:
            raise ValueError(
                f'{source} has no element group properties: give each element group a '
                'material and a thickness or a section, in the Element Groups '
                'table or on geometry.group_properties')
        model = Model.from_geometry(geometry, name=source)
        shapes = model.eigensolution(maximum_frequency=maximum_frequency,
                                     num_modes=num_modes, damping=damping,
                                     progress=progress)
        if not shapes.num_shapes:
            lowest = model.eigensolution(num_modes=1).frequency[0]
            raise ValueError(f'{source} has no mode up to {maximum_frequency:g} Hz; '
                             f'its lowest is at {lowest:.4g} Hz')
        if not geometry.units_defined:
            # coordinates with no unit: these shapes are per the root of no
            # declared mass, whatever the solve divided by
            shapes.mass_unit = None
        # a model's result, as the modes and results read from another solver's file are
        shapes.source = SIM
        shapes.comment = [f'{PREDICTED}: {each}' for each in shapes.comment]
        params = {'maximum_frequency': maximum_frequency,
                  'num_modes': num_modes, 'damping': damping}
        return self._derive(source, shapes, name or f'{source} Modes',
                            recipe=('solve_modes', params))

    def plan_instrumentation(self, source: Any, triaxial: int, uniaxial: int = 0, *,
                             modes: Any = None, groups: Any = None,
                             surfaces: Any = None, edge_angle: float | None = None,
                             axes: Any = (2,), name: str | None = None,
                             progress: Any = None, edge_distance: float | None = None,
                             unit: str = 'm') -> dict[str, str]:
        """Plan a test's accelerometers from finite element modes, by
        Effective Independence.

        The model's outer surface is split into surfaces at its sharp
        edges (`core.instrumentation.skin`), and every place on the
        surfaces kept a sensor can sit is a candidate, measured in its own system with +Z out of the surface
        and +X in the plane of a system axis (`core.instrumentation.plan`).
        Tri-axial accelerometers are placed first, then uni-axial ones
        along the surface normal. Three objects are added and linked: the
        experimental geometry of the chosen places, the channel table, and
        the modes at exactly those channels.

        Parameters
        ----------
        source : str or object
            The shape set, by name or as the object itself. It is read
            on the geometry in its object group, or the active one.
        triaxial : int
            How many tri-axial accelerometers.
        uniaxial : int, default 0
            How many uni-axial accelerometers.
        modes : sequence of int, optional
            The modes to measure, by index. Every mode above 0 Hz when
            omitted.
        groups : sequence of int or str, optional
            The element groups sensors may go on, by id or name. All
            when omitted.
        surfaces : sequence of int, optional
            The surfaces sensors may go on, by their number in
            `core.instrumentation.skin`. When omitted, every surface of
            `groups` of at least 1 % of the outside's area
            (`core.instrumentation.default_surfaces`).
        edge_angle : float, optional
            Degrees between two neighboring faces' normals beyond which
            they are on separate surfaces;
            `core.instrumentation.EDGE_ANGLE` when omitted. A coarse
            curved mesh may need more.
        axes : sequence of int, default (2,)
            The directions a uni-axial accelerometer may measure, 0, 1, 2
            for X, Y, Z of its place: Z, the surface normal, by default.
        name : str, optional
            The start of the three names. The shape set's name with
            ' Plan' after it when omitted.
        progress : callable, optional
            Called with ``(0, core.progress.BUSY)`` as the work starts,
            which cannot count its own stages; the app's progress bar
            uses it.
        edge_distance : float, optional
            How near a sensor may be to the edge of its surface, in
            `unit`: a sharp edge, a free edge, a hole or where parts
            touch. A quarter of an inch when omitted
            (`core.instrumentation.EDGE_DISTANCE`), and 0 for a geometry
            whose units are not defined; 0 allows a sensor on the edge.
        unit : str, default 'm'
            The unit `edge_distance` is in. A geometry whose units are
            not defined takes it as given.

        Returns
        -------
        dict
            The names added, under 'geometry', 'channels' and 'shapes'.

        Raises
        ------
        TypeError
            When `source` is not a shape set.
        ValueError
            When it has no geometry to plan on, or the plan cannot be
            made (no sensors, fewer places than sensors, no mode chosen).

        Warns
        -----
        core.instrumentation.FewerDirectionsWarning
            When the sensors measure fewer directions than there are
            modes: the plan is made for the lowest modes that many, and
            the shapes kept still hold every mode asked for, so their
            auto-MAC shows which the sensors cannot tell apart.
        """
        from .core.instrumentation import FewerDirectionsWarning, plan, shortfall
        from .core.progress import BUSY

        if progress is not None:
            progress(0, BUSY)
        source = self.name_of(source)
        shapes = self[source]
        if not isinstance(shapes, ShapeSet):
            raise TypeError(f'{source!r} is not a shape set')
        found = self.geometry_for(source)
        if found is None:
            raise ValueError(f'{source} has no geometry to plan the instrumentation on')
        geometry_name, geometry = found
        ids = None if groups is None else [self._group_of(geometry, g) for g in groups]
        kept = None if surfaces is None else [int(s) for s in surfaces]
        if edge_distance is not None:
            edge_distance = float(edge_distance) * self._solid_scale(geometry, unit)
        made = plan(shapes, geometry, triaxial, uniaxial, modes=modes, groups=ids,
                    surfaces=kept, edge_angle=edge_angle, axes=axes,
                    edge_distance=edge_distance)
        short = shortfall(made.placement, made.shapes.num_shapes)
        if short:
            warnings.warn(FewerDirectionsWarning(f'{source}: {short}'), stacklevel=2)
        base = name or f'{source} Plan'
        params = {'triaxial': int(triaxial), 'uniaxial': int(uniaxial),
                  'modes': None if modes is None else [int(m) for m in modes],
                  'groups': ids, 'surfaces': kept,
                  'edge_angle': None if edge_angle is None else float(edge_angle),
                  'edge_distance': None if edge_distance is None else float(edge_distance),
                  'axes': [int(a) for a in axes],
                  'geometry': geometry_name}
        added = {
            'geometry': self._derive(source, made.geometry, f'{base} Geometry',
                                     recipe=('plan_instrumentation', params), link=False),
        }
        added['channels'] = self.add(f'{base} Channels', made.channels)
        added['shapes'] = self.add(f'{base} Shapes', made.shapes)
        self.link(added['geometry'], added['channels'], added['shapes'])
        return added

    def convert_to_specification(self, name: Any) -> str:
        """Convert a PSD or CPSD to a specification, the requirement
        measurements are judged against, keeping its name, object group
        and every reference to it.

        Some formats have no way to mark a requirement (the ESCDF data
        types do not), so a file can only suggest one by its name, and a
        name is not evidence. The person who knows marks it here
        instead. An object that is not a PSD, or is already a
        specification, raises TypeError.

        Parameters
        ----------
        name : str or Psd
            The PSD.

        Returns
        -------
        str
            Its name.
        """
        name = self.name_of(name)
        obj = self[name]
        if not isinstance(obj, Psd) or isinstance(obj, Specification):
            raise TypeError(f'{name} is not a PSD read as data')
        self.check_not_issued(name)
        self[name] = obj.as_specification()
        return name

    def convert_to_psd(self, name: Any, spacing: float | None = None) -> str:
        """Convert a specification to a plain PSD or CPSD, under its own
        name. This undoes `convert_to_specification`, and makes a
        target written on the Specification sheet a CPSD to drive or
        predict with.

        A specification on lines converts as it is. One written at
        breakpoints is read onto evenly spaced lines at `spacing`, the
        sheet's own reading (`core.author.read_onto_lines`), since a
        density to drive or predict with is read line by line: one
        value at each breakpoint would miss everything between them.

        A PSD cannot hold warning and abort limits, so a specification's
        limits are left out; asking for the conversion is asking for
        that (`Specification.limit` takes one out as a PSD of its own
        first). An object that is not a specification raises TypeError.

        Parameters
        ----------
        name : str or Specification
            The specification.
        spacing : float, optional
            The line spacing in Hz, for a specification at breakpoints.
            Defaults to the spacing its sheet remembers
            (`remembered_spacing`); with neither, ValueError is raised,
            since the spacing is not guessed. Given for a specification
            already on lines, ValueError is raised.

        Returns
        -------
        str
            Its name.
        """
        # the spacing is chosen here (Brandon, 2026-10-30): a breakpoint
        # CPSD reached Compute Modal Responses and was answered at four
        # breakpoints alone
        from .core.author import read_onto_lines

        name = self.name_of(name)
        obj = self[name]
        if not isinstance(obj, Specification):
            raise TypeError(f'{name} is not a specification')
        if obj.interpolation == 'bin':
            if spacing is not None:
                raise ValueError(f'{name} is already on lines; it converts '
                                 'as it is, with no spacing')
            self[name] = obj.as_psd(drop_limits=True)
            return name
        if spacing is None:
            spacing = self.remembered_spacing(name)
        if spacing is None:
            raise ValueError(f'{name} is written at breakpoints: give the '
                             'frequency spacing of the lines to read it onto')
        self[name], _notes = read_onto_lines(obj, float(spacing))
        return name

    def remembered_spacing(self, name: Any) -> float | None:
        """The frequency spacing the specification's sheet remembers, in
        Hz: the spacing of its lines form, or of the lines it was opened
        from. None when it has none, such as a specification imported at
        breakpoints.

        Parameters
        ----------
        name : str or Specification
            The specification.

        Returns
        -------
        float or None
            The spacing.
        """
        from .core.author import uniform_spacing

        name = self.name_of(name)
        draft = (self.provenance.get(name) or {}).get('params', {}).get('draft')
        if isinstance(draft, dict) and draft.get('spacing'):
            return float(draft['spacing'])
        return uniform_spacing(getattr(self[name], 'abscissa', []))

    def scale_family(self, measured: Any) -> list[str]:
        """The measured PSDs that share one comparison scale: the object
        and every PSD in its object group that is not a specification,
        such as its source or the octave bands made from it.

        The family has one scale because an octave-band PSD is the same
        measurement on another frequency grid, and two scales for one
        run would contradict each other.

        Parameters
        ----------
        measured : str or Psd
            A measured PSD.

        Returns
        -------
        list of str
            The family's names, `measured` among them.
        """
        from .core.data import Psd, Specification

        name = self.name_of(measured)
        group = self.object_group_of(name) or [name]
        if name not in group:
            group = [name, *group]
        return [n for n in group
                if isinstance(self.get(n), Psd)
                and not isinstance(self.get(n), Specification)]

    def comparison_scale(self, specification: Any, measured: Any) -> int:
        """The decibels a measured PSD is scaled by when it is compared
        with a specification. The comparison's plot, bars and report all
        use this value.

        A scale held on any member of the family is used
        (`set_comparison_scale` keeps the family equal). Otherwise it is
        detected on the family's narrowband member, so the same data on
        octave bands cannot round to a different decibel than the lines
        it came from.

        Parameters
        ----------
        specification : str or Specification
            What is compared against.
        measured : str or Psd
            The measurement.

        Returns
        -------
        int
            Whole decibels.
        """
        from .core.compliance import comparison_scale_db

        # an object as itself: the window hands over a specification it
        # may have banded for the plot, which is in no project
        spec = (self[specification] if isinstance(specification, str)
                else specification)
        name = self.name_of(measured)
        family = self.scale_family(name)
        held = [self[n].scale_db for n in family
                if self[n].scale_db is not None]
        if held:
            return int(held[0])
        roots = [n for n in family
                 if not is_banded(self[n])]
        return int(comparison_scale_db(spec, self[roots[0]] if roots
                                       else self[name]))

    def set_comparison_scale(self, measured: Any,
                             db: int | None) -> list[str]:
        """Hold a comparison scale on a measured PSD and its whole family
        (`scale_family`), or with None, go back to detecting it from the
        data.

        The scale is stored on the objects, not on a view, so the report
        compares exactly what the screen shows and a saved project keeps
        the choice. The data itself is never changed. A value that is
        not a whole number raises ValueError.

        Parameters
        ----------
        measured : str or Psd
            A measured PSD.
        db : int or None
            Whole decibels, or None for automatic.

        Returns
        -------
        list of str
            The PSDs the value was set on.
        """
        if db is not None:
            if isinstance(db, float) and not db.is_integer():
                raise ValueError('a comparison scale is whole decibels')
            db = int(db)
        family = self.scale_family(measured)
        for name in family:
            self[name].scale_db = db
        return family

    def fit_coherence(self, source: Any,
                      records: Sequence[int] | None = None) -> str | None:
        """The coherence the fitting screen weights a fit of `source` by,
        or None when no coherence covers any of the fit's response DOFs.

        It is the coherence covering the most of those DOFs, and one in
        the FRF's own object group is chosen in a tie.

        Parameters
        ----------
        source : str or Frf
            The FRF set being fitted.
        records : sequence of int, optional
            The records fitted; every record when omitted.

        Returns
        -------
        str or None
            The coherence's name, for `fit_modes(coherence=...)`.
        """
        from .core.data import _CoherenceBase

        source = self.name_of(source)
        frf = self[source]
        rows = range(frf.num_records) if records is None else records
        wanted = {frf.response_dof[int(i)] for i in rows}
        linked = set(self.object_group_of(source) or ())
        best, best_key = None, (0, False)
        for name in self.ordered_names():
            obj = self[name]
            if not isinstance(obj, _CoherenceBase):
                continue
            covered = len(set(obj.response_dof) & wanted)
            key = (covered, name in linked)
            if covered and key > best_key:
                best, best_key = name, key
        return best

    def fit_modes(self, source: str, *, bounds: tuple[float, float] | None
                  = None, limit: int = 30, name: str | None = None,
                  at: Sequence[tuple[float, float]] | None = None,
                  refine: int = 0, records: Sequence[int] | None = None,
                  coherence: Any = None, complex_modes: bool = False,
                  scale_from: Sequence[str] | None = None) -> str:
        """Fit a modal model to an FRF set, as the fitting screen does.

        This runs the screen's loop: confirm the suggested mode, then
        take the next suggestion, up to `limit` times. The session's
        suggestion logic makes every choice (a peak already confirmed is
        not offered again unless a different shape is found there, as
        for a repeated pair). On the screen the person stops the loop;
        here it stops when no peak left in the residual is taken for a
        mode (`suggest(modes_only=True)`), since the rest is noise, what
        fitted modes left behind and the tails of modes outside the band,
        or at `limit`, and the plate demonstration's cap is a worked
        example of choosing it. With only a few records noise can look
        like a mode, so give a `limit` there. The first suggestion is
        always taken.

        On the screen the zoom does the job of `bounds`: what is on the
        plot is what gets searched. A script has no plot, so it gives
        `bounds` instead.

        The set made holds the reciprocal shapes of the poles found: the
        least squares answer on every FRF under residues phi_j phi_k, which
        is how the set resynthesizes anywhere
        (`ModalFitSession.shape_set`).

        Parameters
        ----------
        source : str
            The FRF set to fit.
        bounds : tuple of float, optional
            (low, high) frequency limits to fit within, in Hz. Defaults
            to the whole band. Bounds that hold none of the FRF set's
            lines raise ValueError, rather than fitting the whole band
            as the screen does with a view scrolled off the data.
        limit : int, default 30
            The most modes to accept.
        name : str, optional
            What to call the shape set. Defaults to the FRF set's name
            followed by 'Modes'.
        at : sequence of tuple, optional
            Explicit (frequency, damping) picks, each optionally
            (frequency, damping, description), confirmed in the order
            given. Each mode is removed from the residual before the
            next is fitted, so the order is part of the fit. The fitting
            screen journals its confirms as this call, which is how an
            interactive session is replayed. `bounds` and `limit` are
            ignored when picks are given.
        refine : int, default 0
            How many times to refine the fit after the confirms (the
            screen's Refine): modes whose half-power bands overlap get
            their poles searched together and their residues fitted
            together, and a mode alone gets its pole searched and its
            shape fitted again there, kept where the CMIF over its band
            comes closer in height and shape
            (`ModalFitSession.refine_residues`). With `at` left out, a
            second mode hidden under a fitted one, as in a very close pair,
            is then looked for, and the fit refined once more for each found.
        records : sequence of int, optional
            Fit these records only; the screen fits the records picked
            in the tree. Every record when omitted.
        coherence : str or Coherence, optional
            Weight each response's least-squares fit by this coherence,
            line by line. The screen weights by
            `fit_coherence(source, records)` when the project has one.
            Unweighted when omitted.
        complex_modes : bool, default False
            Fit complex modes, each with a complex shape scaled by its modal
            A, in place of real normal modes
            (`ModalFitSession.set_complex`). The screen's Real/Complex
            toggle.
        scale_from : sequence of str, optional
            Per mode, in frequency order, the reference to take the mode's
            scale from, or '' to let every record set it
            (`ModalFitSession.set_scale_from`). The screen's Scale column.
            Every record sets every mode's scale when omitted.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        # The loop adds no second opinion on where a mode is. It used to: a proximity guard
        # here vetoed any suggestion within 1 Hz of a confirmed mode, the
        # same ridge-trap fix the session has since outgrown, and it
        # silently skipped the second mode of a repeated pair that
        # `suggest` had offered on purpose.
        from .core.modal_fit import ModalFitSession
        from .core.modal_test import note_window_damping

        source = self.name_of(source)
        if at is None and bounds is not None:
            # The session reads its range as the plot's view, and a view
            # scrolled off the data, or narrower than a line, searches the
            # whole range rather than nothing, which suits the screen. A
            # script's bounds are a statement of where the modes are, and
            # bounds past the data came back fitted over all of it
            # (2026-11-02, found in Hertzforge's analysis service).
            low, high = sorted(float(edge) for edge in bounds)
            lines = np.asarray(self[source].abscissa, dtype=float)
            if not np.any((lines >= low) & (lines <= high)):
                raise ValueError(
                    f'the bounds {low:g} to {high:g} Hz hold none of '
                    f'{source}\'s lines, which span {lines[0]:g} to '
                    f'{lines[-1]:g} Hz at {np.median(np.diff(lines)):g} Hz')
        if isinstance(coherence, str):
            coherence = self[self.name_of(coherence)]
        session = ModalFitSession(self[source], records, coherence,
                                  complex_modes=complex_modes)
        if at is not None:
            _confirm_picks(session, at)
        else:
            low, high = bounds or (float(self[source].abscissa[0]),
                                   float(self[source].abscissa[-1]))
            session.suggest((low, high))
            for count in range(limit):
                session.confirm()
                if (count + 1 < limit
                        and session.suggest((low, high), modes_only=True) is None):
                    break
        for _ in range(int(refine)):
            session.refine_residues()
        # a mode hidden under a fitted one shows only once the fit is refined
        while (at is None and refine and len(session.modes) < limit
               and session.suggest_hidden((low, high)) is not None):
            session.confirm()
            session.refine_residues()
        _scale_modes(session, scale_from)
        # an FRF estimated with an exponential window: each mode notes the
        # damping it added, and the mode less it (`core.modal_test`)
        shapes = note_window_damping(session.shape_set(), self[source])
        return self._derive(source, shapes, name or f'{source} Modes')

    def fit_replay_line(self, source: str, name: str, session: Any,
                        coherence: str | None = None) -> str:
        """The journal line that replays a fit made by hand and published
        as `name`, and the recipe `refresh` runs it again from: a
        `fit_modes(at=...)` call, or a comment when no call can make the set
        (`ModalFitSession.replay`).

        Parameters
        ----------
        source : str
            The FRF set fitted.
        name : str
            The shape set the fit was published as.
        session : ModalFitSession
            The fit.
        coherence : str, optional
            The coherence the fit was weighted by, by name.

        Returns
        -------
        str
            The line, for the journal.
        """
        replay = session.replay()
        args = '' if replay is None else f'at={replay["at"]!r}' + ''.join(
            f', {key}={value!r}' for key, value in (
                ('refine', replay['refine'] or None), ('records', replay['records']),
                ('coherence', coherence), ('complex_modes', replay['complex_modes'] or None),
                ('scale_from', replay['scale_from']))
            if value is not None)
        if replay is None:
            self.provenance.pop(name, None)
            return f'# project.fit_modes({source!r}, name={name!r}) — not replayable'
        self.provenance[name] = {'verb': 'fit_modes', 'source': source, 'state': None,
                                 'params': {**replay, 'coherence': coherence}}
        return f'project.fit_modes({source!r}, {args}, name={name!r})'

    def project_onto_basis(self, source: str, *, onto: str | None = None,
                           channels: Iterable[int] | None = None,
                           modes: Iterable[int] | None = None,
                           tolerance: float = 0.02,
                           distance: float | None = None,
                           name: str | None = None) -> str:
        """Sample a shape set at the Basis shape set's DOFs, at a
        channel table's, or at every node of a geometry (Project onto
        Basis DOFs). Returns the new shape set's name.

        For each target DOF, the nearest node of the source's geometry
        is found, and the displacement there is dotted with the DOF's
        direction on the target's geometry, its node's coordinate system
        and sign included. A DOF with no node within `tolerance` is
        dropped rather than estimated. The result is linked into the
        target's group. A channel table as the target puts a model's
        modes at a test's sensors and drives before there are test modes
        to compare with: its channels' DOFs, on the geometry the table
        answers to. A strain channel is left out unless a motion channel
        shares its node and direction, since a shape set holds
        displacements; the report's 'strain' names those left out, and
        `gauge_strains` reads them. `channels` narrows a channel table to some of its
        rows, such as the drives alone; each row's values are the same as
        in the projection onto the whole table. A geometry as the target
        puts the set on another model: its X, Y and Z at each of the
        geometry's nodes, in the node's own coordinate system, which only
        a set holding three directions at its nodes can give. With no
        target, or the source or the target without a geometry, this
        raises ValueError.

        Parameters
        ----------
        source : str
            The shape set to project.
        onto : str, optional
            The shape set, channel table or geometry to project onto.
            Defaults to the shape set in the project's Basis.
        channels : iterable of int, optional
            Rows of the channel table `onto` (0-based, the table's
            order) whose DOFs are the target. Rows with no node or
            direction are skipped. Every row when omitted.
        modes : iterable of int, optional
            The source's modes to project, by index from zero, such as
            the ones picked in the tree. Every mode when omitted.
        tolerance : float, default 0.02
            How far the nearest node may be, as a fraction of the Basis
            geometry's extent (the largest distance of a node from the
            nodes' mean position), when no `distance` is given.
        distance : float, optional
            How far the nearest node may be, in meters when the
            geometries' units are defined and in the model's own units
            otherwise. Left out, `match_distance` says.
        name : str, optional
            What to call the result. Defaults to the source's name
            followed by '@ Basis DOFs', or by '@' and the table's or the
            geometry's name,
            with the number of channels in parentheses when `channels`
            picks some.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        projected, basis_name, named = self._projected(
            source, onto, channels=channels, tolerance=tolerance, distance=distance)
        if modes is not None:
            report = projected.projection_report
            projected = projected.kept(list(modes))
            projected.projection_report = report
        return self._derive(basis_name, projected, name or named,
                            others=[self.name_of(source)])

    def projected(self, source: str, onto: str, *, tolerance: float = 0.02,
                  distance: float | None = None) -> ShapeSet:
        """The shape set `project_onto_basis` would add, without adding it:
        `source` sampled at the DOFs of `onto` (a shape set, a channel
        table or a geometry), its `projection_report` saying what matched.
        What a view shows of a projection before one is made.

        Parameters
        ----------
        source : str
            The shape set to project.
        onto : str
            The shape set, channel table or geometry to project onto.
        tolerance, distance : float, optional
            As `project_onto_basis`.

        Returns
        -------
        ShapeSet
            The projected set.

        Raises
        ------
        ValueError
            As `project_onto_basis`; `core.correlate.NoNodeMatched`, with
            its report, when no node is matched.
        """
        return self._projected(self.name_of(source), self.name_of(onto),
                               tolerance=tolerance, distance=distance)[0]

    def _projected(self, source, onto, *, channels=None, tolerance=0.02, distance=None,
                   name=None):
        """(the projected set, what it belongs with, its default name) for
        `project_onto_basis` and `projected`."""
        from .core.correlate import project_shapes

        source = self.name_of(source)
        onto = None if onto is None else self.name_of(onto)
        if onto is not None and isinstance(self[onto], ChannelTable):
            # Brandon, 2026-10-29: the BARC's FE modes at its test
            # geometry's sensors took a placeholder shape set by script.
            # Only the DOFs are read from the target
            labels = self[onto].dof_strings()
            if channels is None:
                rows = range(len(labels))
            else:
                # the twelve drives picked in the table's grid beside the
                # FE modes (Brandon, 2026-10-31, the band-average BARC):
                # the same projection, at those rows' DOFs alone
                rows = list(dict.fromkeys(int(row) for row in channels))
                outside = [row for row in rows
                           if not 0 <= row < len(labels)]
                if outside:
                    raise ValueError(f'{onto} has {len(labels)} channels; '
                                     f'rows {outside} are not among them')
            # a strain channel reads a gauge, not a displacement: left out
            # here, unless a motion channel shares its node and direction,
            # and read where its strain is asked for (`gauge_strains`)
            kinds = self[onto].types()
            moving = {labels[row] for row in rows if labels[row] and kinds[row] != 'strain'}
            strained = list(dict.fromkeys(labels[row] for row in rows if labels[row]
                                          and kinds[row] == 'strain'
                                          and labels[row] not in moving))
            dofs = list(dict.fromkeys(labels[row] for row in rows
                                      if labels[row] and labels[row] not in strained))
            if not dofs and strained:
                raise ValueError(
                    f'the channels of {onto} picked all measure strain, and a shape set '
                    'holds displacements: Expand at the table reads a strain channel as a '
                    'gauge')
            if not dofs:
                raise ValueError(
                    f'{onto} has no channel with a node and direction'
                    if channels is None else
                    'none of the picked channels has a node and direction')
            target = ShapeSet([], [], dofs, np.zeros((0, len(dofs))))
            used = sum(1 for row in rows if labels[row])
            name = name or (f'{source} @ {onto}' if channels is None else
                            f'{source} @ {onto} ({used} channel'
                            f'{"" if used == 1 else "s"})')
        elif channels is not None:
            raise ValueError('channels picks rows of a channel table; '
                             f'{onto or "the Basis"} is not one')
        elif onto is not None and isinstance(self[onto], Geometry):
            target = _geometry_target(self, source, onto)
            name = name or f'{source} @ {onto}'
        else:
            target = None
        basis = ((onto, target if target is not None else self[onto])
                 if onto is not None else self._basis_shapes())
        if basis is None:
            raise ValueError('name the set to project onto, or declare a '
                             'Basis holding one')
        basis_name, basis_shapes = basis
        # a geometry is its own home, linked to a group or not
        home = ((basis_name, self[basis_name])
                if isinstance(self[basis_name], Geometry)
                else self.geometry_for(basis_name))
        theirs = self.geometry_for(source)
        if home is None or theirs is None:
            raise ValueError(f'{source} and {basis_name} each need a '
                             'geometry — link one to each side')
        if target is None:
            # a set measured in fewer than three directions at a node has
            # no whole motion there to sample at another set's DOFs
            why = _measured_why(self, source, basis_name)
            if why:
                raise ValueError(f'{source} cannot be projected onto {basis_name}: '
                                 f'{why}. Project {basis_name} onto {source}')
        projected, report = project_shapes(self[source], theirs[1],
                                           basis_shapes, home[1],
                                           tolerance=tolerance,
                                           distance=distance)
        # how it was made travels with it: matched and dropped counts,
        # the worst distance accepted, and the strain channels left out
        if target is not None and onto is not None and isinstance(self[onto], ChannelTable):
            report['strain'] = strained
        projected.projection_report = report
        return projected, basis_name, name or f'{source} @ Basis DOFs'

    def match_modes(self, first: str, second: str, *,
                    pairs: Iterable[tuple[int, int]] | None = None,
                    macs: Iterable[float] | None = None,
                    threshold: float = LOWEST_MAC,
                    first_modes: Iterable[int] | None = None,
                    second_modes: Iterable[int] | None = None,
                    name: str = 'Matched Modes') -> str:
        """Save matched mode pairs as an object (the comparison screen's +
        button).

        With `pairs`, exactly those pairs are kept. Otherwise each of
        `first`'s modes is paired with the mode in `second` that has the
        highest MAC, when that MAC is at least `threshold`. Across
        geometries the MAC is computed after projection, as the screen
        does it (`comparison_mac`). The result is in no object group,
        since it names a shape set in each; it records both geometries
        itself.

        Parameters
        ----------
        first : str
            One shape set, by name.
        second : str
            The other shape set, by name.
        pairs : iterable of tuple of int, optional
            Explicit (first, second) index pairs, overriding the
            automatic matching.
        macs : iterable of float, optional
            MAC values for those pairs. Computed from `comparison_mac`
            when omitted.
        threshold : float, default 0.7
            The lowest MAC an automatic pairing may have.
        first_modes, second_modes : iterable of int, optional
            The modes of each set an automatic pairing may use, by index
            from zero, such as the ones picked in the tree. Every mode
            when omitted.
        name : str, default 'Matched Modes'
            What to call the result.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        import numpy as np

        from .core.matches import MatchedModes

        first, second = self.name_of(first), self.name_of(second)
        if pairs is None or macs is None:
            # a mode of zero on the shared DOFs has no MAC, and is nobody's match
            matrix = np.nan_to_num(self.comparison_mac(first, second))
            if pairs is None:
                from .core.shapes import picked_modes

                rows = picked_modes(self[first], first_modes)
                columns = np.array(picked_modes(self[second], second_modes))
                pairs = [(row, int(columns[np.argmax(matrix[row, columns])]))
                         for row in rows if matrix[row, columns].max() >= threshold]
            pairs = [(int(row), int(column)) for row, column in pairs]
            # the displayed comparison's own values, which a
            # name-matched recompute would not reproduce
            macs = [float(matrix[row, column]) for row, column in pairs]
        pairs = [(int(row), int(column)) for row, column in pairs]
        macs = [float(mac) for mac in macs]
        first_home = self.geometry_for(first)
        second_home = self.geometry_for(second)
        matched = MatchedModes(
            first, second, pairs, macs,
            first_geometry=first_home[0] if first_home else None,
            second_geometry=second_home[0] if second_home else None)
        # Unlinked, unlike every other derived object. An object group is a
        # side of the comparison, and this object *is* the comparison —
        # it names a set on each side, so putting it in one of them
        # claims it belongs to the half it is measuring against the
        # other. It carries its own two geometries (`first_geometry`,
        # `second_geometry`), so it needs no group to find them.
        #
        # Linking it by hand still works, for anyone who wants it
        # bracketed with a side.
        return self.add(name, matched)

    def comparison_mac(self, first: str, second: str) -> np.ndarray:
        """The MAC between two shape sets, as the comparison screen shows
        it.

        When the sets are on different geometries, the second set is
        projected onto the first set's DOFs, because DOFs with the same
        name on two geometries need not point in the same direction.

        Parameters
        ----------
        first : str
            One shape set, by name.
        second : str
            The other shape set, by name.

        Returns
        -------
        numpy.ndarray
            The MAC matrix, with `first`'s shapes down the rows and
            `second`'s across the columns.
        """
        from .core.shapes import cross_mac

        rows, columns, _said, _report = self.compared_sets(first, second)
        return cross_mac(rows, columns)

    def compared_sets(self, first: str, second: str, *, tolerance: float = 0.02,
                      distance: float | None = None
                      ) -> tuple[ShapeSet, ShapeSet, str, dict | None]:
        """Two shape sets as they are compared: on DOFs they share.

        Sets on one geometry are compared as they are. Sets on two
        geometries share no DOF, so one is projected onto the other's
        DOFs, the way the pair's projection says (`projection_of`): as
        Project set it (`set_projection`), or else the way
        `core.correlate.projection_order` decides from what the sets
        measure, not the order they are named in. The MAC, the matches
        and the angle that aligns a pair are all read from these.

        Parameters
        ----------
        first : str
            One shape set, by name.
        second : str
            The other shape set, by name.
        tolerance : float, default 0.02
            How far the nearest node may be, as a share of the extent
            of the geometry projected onto, when neither `distance` nor
            the pair's projection gives a distance.
        distance : float, optional
            How far the nearest node may be, in place of the pair's
            projection's (`project_onto_basis`).

        Returns
        -------
        tuple of (ShapeSet, ShapeSet, str, dict or None)
            The first set and the second, one of them projected when
            they are on two geometries; which was projected onto which
            and why ('' on one geometry); and what the projection
            matched (`core.correlate.project_shapes`' report, None on
            one geometry).
        """
        from .core.correlate import project_shapes

        first, second = self.name_of(first), self.name_of(second)
        home, theirs = self.geometry_for(first), self.geometry_for(second)
        if (home is None or theirs is None or home[1] is theirs[1]):
            return self[first], self[second], '', None
        source, _onto, held, why = self._projection(first, second)
        distance = held if distance is None else distance
        if source == first:
            projected, report = project_shapes(self[first], home[1], self[second],
                                               theirs[1], tolerance=tolerance,
                                               distance=distance)
            return (projected, self[second], f'{first} projected onto {second}: {why}',
                    report)
        projected, report = project_shapes(self[second], theirs[1], self[first],
                                           home[1], tolerance=tolerance,
                                           distance=distance)
        return self[first], projected, f'{second} projected onto {first}: {why}', report

    def set_projection(self, first: str, second: str, *, source: str | None = None,
                       distance: float | None = None) -> None:
        """Set how the DOFs of two shape sets on two geometries are mapped
        onto each other (DOF Mapping): each DOF of one matched to the
        nearest node of the other's geometry within a distance, along its
        own direction. The MAC, the matches, the animated projection and a
        Matched Modes object of the pair compare the sets on those DOFs
        (`compared_sets`); Reduce takes the other set's modes at them
        (`project_onto_basis`) and Expand fits the set there with the
        other's modes and takes the fit to the other's DOFs
        (`expand_modes`). The project file keeps it.

        A shape set and a geometry it is not on are a pair too: the set's
        modes at the geometry's nodes, which Reduce adds at the distance
        kept.

        Parameters
        ----------
        first, second : str
            The two shape sets, or a shape set and a geometry, by name, in
            either order.
        source : str, optional
            The set whose nodes are matched to the other's DOFs, `first` or
            `second`: the one whose modes are taken at the other's DOFs.
            Left out, the one `core.correlate.projection_order` chooses from
            what the sets measure; beside a geometry, the set.
        distance : float, optional
            How far a node may be from the node it is matched to, in
            meters when the geometries' units are defined and in their own
            units otherwise. Left out, `match_distance`'s.

        Returns
        -------
        None

        Raises
        ------
        TypeError
            If either is not a shape set, or a geometry beside one.
        ValueError
            If the two are on one geometry, either has
            no geometry, `source` is neither of them or holds too little
            motion to be projected onto the other (`projection_why`), or
            `distance` is not above zero.
        """
        from .core.correlate import projection_order

        first, second = self.name_of(first), self.name_of(second)
        geometry = next((n for n in (first, second) if isinstance(self[n], Geometry)), None)
        for name in (first, second):
            if not isinstance(self[name], ShapeSet) and name != geometry:
                raise TypeError(f'{name} is not a shape set')
        if source is None and geometry is not None:
            source = second if geometry == first else first
        elif source is None:
            flipped, _why = projection_order(self[first], self[second])
            source = first if flipped else second
        source = self.name_of(source)
        if source not in (first, second):
            raise ValueError(f'the set projected is {first} or {second}, not {source}')
        onto = second if source == first else first
        if source == geometry:
            raise ValueError(f'{source} is a geometry, with no modes to bring onto the DOFs '
                             f'of {onto}')
        why = projection_why(self, source, onto)
        if why:
            raise ValueError(f'{source} cannot be projected onto {onto}: {why}')
        if distance is not None and not (np.isfinite(distance) and distance > 0):
            raise ValueError(f'the node match distance is {distance}; it must be above zero')
        self.projections[tuple(sorted((first, second)))] = {
            'source': source, 'distance': None if distance is None else float(distance)}

    def projection_of(self, first: str, second: str) -> tuple[str, str, float | None]:
        """How two shape sets are projected when compared (`compared_sets`):
        (the set projected, the one it is projected onto, the node match
        distance or None for `match_distance`'s), as Project set it
        (`set_projection`), or else the way
        `core.correlate.projection_order` decides, with no distance.
        For a shape set and a geometry, the set onto the geometry.

        Parameters
        ----------
        first, second : str
            The two shape sets, or a shape set and a geometry, by name, in
            either order.

        Returns
        -------
        tuple of (str, str, float or None)
        """
        source, onto, distance, _why = self._projection(self.name_of(first),
                                                        self.name_of(second))
        return source, onto, distance

    def _projection(self, first: str, second: str) -> tuple[str, str, float | None, str]:
        """`projection_of` with why it goes that way. Beside a geometry, the set is the
        one moved."""
        from .core.correlate import projection_order

        held = self.projections.get(tuple(sorted((first, second))))
        if isinstance(self[first], Geometry) or isinstance(self[second], Geometry):
            source = second if isinstance(self[first], Geometry) else first
            return (source, second if source == first else first,
                    None if held is None else held['distance'], 'a geometry has no modes')
        flipped, why = projection_order(self[first], self[second])
        chosen = first if flipped else second
        if held is not None:
            source = held['source']
            if source != chosen:
                why = 'the direction set in DOF Mapping'
            return source, second if source == first else first, held['distance'], why
        return chosen, second if chosen == first else first, None, why

    def shown_in(self, system: Any) -> None:
        """Keep the unit system the project is shown in, by name, for the
        next save; a name that is no system's is not kept.

        Parameters
        ----------
        system : str or bytes
            The unit system's name, as `hertzforge.units.SYSTEMS` lists it.

        Returns
        -------
        None
        """
        from .units import SYSTEMS

        name = system.decode('utf-8', 'replace') if isinstance(system, bytes) else system
        self.display_units = name if isinstance(name, str) and name in SYSTEMS else None

    def set_details(self, *, article: str | None = None, part_number: str | None = None,
                    serial_number: str | None = None, operator: str | None = None,
                    notes: str | None = None, display_units: str | None = None) -> None:
        """Say what the project is of: the article under test, who runs the
        test, notes, and the unit system to show it in.

        All of it is optional. The form of a new test starts from the article
        and the operator. A report of a run gives the article from here where
        the run's own record names none, and says that it did; the operator
        is never put on a run already made.

        Parameters
        ----------
        article, part_number, serial_number : str, optional
            The test article, by name, part number and serial number.
        operator : str, optional
            Who runs the test.
        notes : str, optional
            Anything else worth keeping with the project.
        display_units : str, optional
            The unit system's name, as `hertzforge.units.SYSTEMS` lists it.

            Each one left out stays as it is, and '' clears it.

        Returns
        -------
        None

        Raises
        ------
        ValueError
            For a unit system there is none of. Nothing is changed.
        """
        from .units import SYSTEMS

        given = {name: value for name, value in (
            ('article', article), ('part_number', part_number), ('serial_number', serial_number),
            ('operator', operator), ('notes', notes)) if value is not None}
        if display_units and display_units not in SYSTEMS:
            raise ValueError(f'there is no unit system {display_units!r}: they are '
                             f'{", ".join(SYSTEMS)}')
        said = project_details.checked(given)
        self.details = {name: value for name, value in {**self.details, **said}.items() if value}
        if display_units is not None:
            self.shown_in(display_units or None)

    # ---- tests -------------------------------------------------------------

    @property
    def tests(self) -> list[dict[str, Any]]:
        """The tests the project holds, as they are now.

        Each is a dict: its `id`, which stays when it is renamed, `name`,
        `module` (one of `core.test_setup.MODULES`, or 'series'), the names
        of its `setup` and its channel `table`, None for one it has not, its
        `runs` in time order, and `kept`. Each run gives the name of its
        `record` and of the `objects` that came with it or were computed from
        them, and lists in `left` the streams whose time histories stayed in
        its folder, `left_in`: each a dict of its `name`, `channels` (how
        many), `frames`, `rate_hz`, `seconds` and `bytes`, what bringing it in
        writes. [] where nothing was left.

        A file saved before projects held tests says which setup some of its
        runs came from, and those are gathered here, with `kept` False until
        the project's tests are changed. Changing what this returns changes
        nothing: `new_test`, `rename_test`, `remove_test`, `apply_setup` and
        `add_run` do.
        """
        return project_tests.all_of(self)[0]

    @property
    def runs_in_no_test(self) -> list[dict[str, Any]]:
        """The runs of the project in none of its `tests`, in time order,
        each as a test lists it."""
        return project_tests.all_of(self)[1]

    def _journal_test(self, line: str) -> None:
        """Journal a change of the project's tests, where it is no part of
        another call. A test is named in it: its id is this session's own."""
        if not self._journal_depth:
            self.journal.append(line)

    def new_test(self, module: str, name: str | None = None, setup: str | None = None,
                 table: str | None = None) -> str:
        """Add a test to the project, to hold its setup, its channel table
        and its runs (New Test).

        Parameters
        ----------
        module : str
            What it is run with, one of `hertzforge.core.test_setup.MODULES`,
            or 'series' for a test series.
        name : str, optional
            What to call it. Defaults to the module's name, 'Random'.
        setup, table : str, optional
            A saved setup and a channel table of the project to start it
            from, by name. They stay as they are: the first `apply_setup`
            gives the test its own.

        Returns
        -------
        str
            The test's name, numbered when another test has it.
        """
        tests, _loose = project_tests.to_keep(self)
        test = project_tests.made(tests, project_tests.check_module(module),
                                  shown_name(file_text(name)) if name else None)
        if setup is not None:
            setup = self.name_of(setup)
            held = self[setup]
            if not isinstance(held, TestSetup):
                raise NotFound(f'the project has no setup named {setup!r}')
            project_tests.check_setup(test, held)
            test['setup'] = setup
        if table is not None:
            test['table'] = project_tests.check_table(self, self.name_of(table))
        self._tests = [*tests, test]
        self._journal_test(f'project.new_test({module!r}, name={test["name"]!r}'
                           + (f', setup={test["setup"]!r}' if setup is not None else '')
                           + (f', table={test["table"]!r}' if table is not None else '') + ')')
        return test['name']

    def rename_test(self, test: str, name: str) -> str:
        """Give a test another name. Its setup, its table and its runs keep
        theirs.

        Parameters
        ----------
        test : str
            The test, by its name or its id.
        name : str
            The name to give it. One another test has is refused with
            ValueError.

        Returns
        -------
        str
            The name it has now.
        """
        tests, _loose = project_tests.to_keep(self)
        held = project_tests.find(tests, test)
        name = shown_name(file_text(str(name))).strip()
        if not name:
            raise ValueError('a test\'s name cannot be empty')
        if any(each['name'] == name for each in tests if each is not held):
            raise ValueError(f'another test is named {name!r}')
        if name != held['name']:
            was, held['name'] = held['name'], name
            self._tests = tests
            self._journal_test(f'project.rename_test({was!r}, {name!r})')
        return name

    def test_holds(self, test: str) -> list[str]:
        """What `remove_test` would remove: the setup and the table the test
        was given by `apply_setup`, and what its runs gave. What it was
        started from stays, and so does what another test uses.

        Parameters
        ----------
        test : str
            The test, by its name or its id.

        Returns
        -------
        list of str
            The names of those objects. Nothing is changed.
        """
        return project_tests.holds(self, test)[1]

    def remove_test(self, test: str) -> list[str]:
        """Remove a test and what it holds from the project (`test_holds`).
        The folders its runs were recorded in are never deleted.

        Parameters
        ----------
        test : str
            The test, by its name or its id.

        Returns
        -------
        list of str
            The names of the objects removed.
        """
        entry, goes, _stays = project_tests.holds(self, test)
        self.check_no_issue_parted(goes)
        tests, _loose = project_tests.to_keep(self)
        with self.journal_as(None):
            self.remove(*goes)
        project_tests.forget(tests, set(goes))
        self._tests = [each for each in tests if each['id'] != entry['id']]
        self._journal_test(f'project.remove_test({entry["name"]!r})')
        return goes

    def apply_setup(self, setup: TestSetup | Mapping[str, Any], test: str | None = None,
                    channels: Sequence[Mapping[str, Any]] | None = None,
                    environments: Mapping[str, Any] | None = None) -> str:
        """Give a test the setup, and the channel table, it is run with now.

        The test's own setup and table are changed in place, or made the
        first time. Only those are ever changed: a setup or a table the test
        was started from, or that another test uses or a run recorded, stays
        as it is, and the test is given its own beside it. Runs already made
        keep what they ran with, which each run's record holds.

        Parameters
        ----------
        setup : TestSetup or mapping
            The setup, or what `TestSetup.as_dict` gives.
        test : str, optional
            The test, by its name or its id. A new one is made for the
            setup's module when omitted.
        channels : sequence of mapping, optional
            The channel table as the control service's rows. The table stays
            as it is when omitted.
        environments : mapping, optional
            The table's control loops by name. They stay as they are when
            omitted.

        Returns
        -------
        str
            The test's name.

        Raises
        ------
        ValueError
            For a setup of another module than the test's. Nothing is
            changed.
        """
        from .io.run_convert import environment_to_json
        from .io.tables import channel_table_of_rows

        setup = setup if isinstance(setup, TestSetup) else TestSetup.from_dict(setup)
        tests, _loose = project_tests.to_keep(self)
        if test is None:
            held = project_tests.made(tests, setup.module)
            tests.append(held)
        else:
            held = project_tests.find(tests, test)
        project_tests.check_setup(held, setup)
        given: list[tuple[str, Any, str]] = [('setup', setup, 'Setup')]
        if channels is not None:
            present = self.get(held['table'] or '')
            loops = environments
            if loops is None and isinstance(present, ChannelTable):
                loops = {key: environment_to_json(env)
                         for key, env in present.environments.items()}
            given.append(('table', channel_table_of_rows(list(channels), loops), 'Channel Table'))
        elif environments is not None:
            raise ValueError('a table\'s control loops are given with its channels')
        own = project_tests.its_own(self, held)
        changed = [(key, obj, what) for key, obj, what in given
                   if key not in own or self[held[key]] != obj]
        self.check_not_issued(*(held[key] for key, _obj, _what in changed if key in own))
        with self.journal_as(None):
            for key, obj, what in changed:
                if key in own:
                    self[held[key]] = obj
                else:
                    held[key] = self.add(f'{held["name"]} {what}', obj)
                    held['own'] = sorted({*held.get('own', ()), key})
        if changed or test is None:
            self._tests = tests
            self._journal_test(''.join((
                f'project.apply_setup({setup.as_dict()!r}',
                f', test={held["name"]!r}' if test is not None else '',
                f', channels={list(channels)!r}' if channels is not None else '',
                f', environments={dict(environments)!r}' if environments is not None else '',
                ')')))
        return held['name']

    def add_run(self, path: str | os.PathLike, test: str | None = None,
                histories: Literal['auto', 'all', 'none'] = 'auto',
                progress: Callable[[int, int], None] | None = None) -> dict[str, Any]:
        """Add a run to a test of the project, from the folder it was
        recorded in (Add Run). The project keeps its name and its units, an
        empty one too, and the run folder stays where it is.

        A run is known by its `run_uid`, so one added twice is one run:
        nothing changes when the project has all its folder holds, and what
        came from it is brought up to date in place when the folder has more.
        How it ended, when, and whether it was simulated are what its record
        says; a run that did not end cleanly is added like any other.

        Its time histories are converted to a file in its folder, about two
        and a half times what the run recorded. Long ones are left in the
        folder instead, and the run lists them (`tests`, `left`) until they
        are asked for: the same run added again with `histories` 'all' brings
        them in beside what is there, which stays as it is.

        What comes in is what the run recorded: a project file that a person
        saved in the run folder is not read for it. Open or import that file
        to use it.

        An object a person changed is kept, with what the run holds now
        beside it, and one a person removed or merged is not brought back, in
        a project that got the run by opening or importing it too, where the
        run's record there tells that it had it; a warning says so. What was computed from an object that was brought up
        to date is stale, as after any change of its source (`stale`).

        Without `test`, the run goes to the test whose setup it ran, or whose
        setup was made from it, or that holds a run of the same
        configuration, and otherwise to a new test named for its module.

        Parameters
        ----------
        path : str or os.PathLike
            The run folder, or its `run.json`.
        test : str, optional
            The test it belongs to, by its name or its id. A run already in
            another test moves to it.
        histories : {'auto', 'all', 'none'}, optional
            Whether the time histories come in. 'auto' brings them in when
            they take no more than `run_convert.HISTORIES_UP_TO_BYTES`
            together and the disk has room, or when a file beside the run is
            just as it was converted; 'all' always, and 'none' never. Those
            that are in stay.
        progress : callable, optional
            Called as ``progress(done, total)`` while the run is converted,
            and again while it is read.

        Returns
        -------
        dict
            `test`, the name of the test it is in; `record`, the name of its
            run record; `added`, the names of what came in, or was brought up
            to date; `left`, the streams left in the folder, as the run lists
            them; `was`, 'added', 'updated' or 'already'; `moved`, whether
            the project's tests changed for it; `made_test`, whether the test
            is new; and `by`, what put it there: 'told', 'setup', 'origin',
            'run' or 'module', or 'held' where it was there before.

        Raises
        ------
        ValueError
            For a path that is no run folder or is not there, a folder that
            cannot be converted, a disk with no room for histories that were
            asked for, and a test of another module. Nothing is changed.
        """
        from .core.as_it_was import as_it_was

        put_back = as_it_was(self)
        try:
            return self._run_added(path, test, histories, progress)
        except BaseException:                   # one that is cancelled too
            put_back()
            raise

    def _run_added(self, path: str | os.PathLike, test: str | None, histories: str,
                   progress: Callable[[int, int], None] | None) -> dict[str, Any]:
        """`add_run`, which puts the project back where this does not finish."""
        from .io import run_folder

        if histories not in ('auto', 'all', 'none'):
            raise ValueError(f"histories is 'auto', 'all' or 'none', not {histories!r}")
        folder = run_folder.folder_of(path)
        if folder is None:
            if not os.path.exists(os.path.expanduser(path)):
                raise ValueError(f'the run folder {path} is not there: it was moved, renamed or '
                                 'deleted, or its disk is not connected. Nothing was brought in')
            raise ValueError(f'{path} is not a run folder: it holds no run.json that a control '
                             'run wrote')
        manifest = run_folder.manifest_of(folder)
        before, loose = project_tests.to_keep(self)
        if test is not None:
            project_tests.check_run(project_tests.find(before, test),
                                    str(manifest.get('test') or ''))
        uid = str(manifest.get('run_uid') or '')
        there = self._held_run(uid, folder)
        kept, self._tests = self._tests, copy.deepcopy(before)
        run: dict[str, Any] = next((run for run in (
            *(run for each in before for run in each['runs']), *loose)
            if run['record'] == there), {'objects': []})
        # taken before the folder is read: what the run writes meanwhile is more than this
        now = run_folder.state(folder)
        whole = False
        with self.journal_as(None):
            if run.get('state') == now and not self._histories_due(run, folder, histories):
                added, keeps = [], {key: run[key] for key in ('origins', 'left', 'left_in')
                                    if key in run}
            else:
                found = self._read_run(folder, histories, progress)
                # where the run itself has no more, only what was left of it comes
                added, keeps = self._run_brought(run, found, {
                    each['name'] for each in run.get('left', [])} if run.get('state') == now else None)
                whole = found.whole
            if keeps.get('left'):
                keeps['left_in'] = folder
            record = there or keeps['origins'][next(
                name for name, obj in found.project.items() if isinstance(obj, RunRecord))]['name']
            # what judges a run may say so in its log once it has ended and been converted
            log = run_folder.log_of(folder)
            if len(log) > len(self[record].log):
                held = copy.copy(self[record])
                held.log = log
                self[record] = held
                added = added or [record]
        left = keeps.get('left', [])
        was = 'added' if there is None else 'updated' if added or (
            left, keeps.get('left_in')) != (run.get('left', []), run.get('left_in')) else 'already'
        placed = self._place_run(record, added, before, test, there is not None,
                                 {**keeps, 'state': now})
        if was != 'already' or placed['moved']:
            # a session run again brings in what this one did, whatever the disk has room for then
            told = 'none' if left else 'all' if whole else histories
            self._journal_test(f'project.add_run({str(path)!r}'
                               + (f', test={placed["test"]!r}' if test is not None else '')
                               + (f', histories={told!r}' if told != 'auto' else '') + ')')
        else:
            self._tests = kept
        return {'record': record, 'added': added, 'left': copy.deepcopy(left), 'was': was, **placed}

    def _histories_due(self, run: Mapping[str, Any], folder: str, histories: str) -> bool:
        """Whether the histories a run was added without come in now."""
        from .io import run_convert

        return bool(run.get('left')) and (histories == 'all' or histories == 'auto' and (
            sum(each['bytes'] for each in run['left']) <= run_convert.HISTORIES_UP_TO_BYTES
            or run_convert.current(folder, recorded=True) is not None))

    def _read_run(self, folder: str, histories: str,
                  progress: Callable[[int, int], None] | None) -> _RunRead:
        """What a run recorded, with its time histories or with what was left of them: read from
        its folder, or from a file that is as it was converted. One a person saved is not read."""
        from .io import import_file as read
        from .io import run_convert, run_folder
        from .io.notes import ImportNote

        project, left, held = run_convert.without_histories(folder)
        size = sum(each['bytes'] for each in left)
        file = None
        if histories == 'all' or histories == 'auto' and (
                size <= run_convert.HISTORIES_UP_TO_BYTES
                or run_convert.current(folder, recorded=True) is not None):
            try:
                file = run_convert.converted_as_recorded(folder, progress)
            except run_convert.NoRoomError as error:
                if histories == 'all':
                    raise
                warnings.warn(f'The time histories were left in the run folder: {error}',
                              ImportNote, stacklevel=5)
        if file is None:
            return _RunRead(os.path.join(folder, run_folder.MANIFEST), project, left, held)
        return _RunRead(file, read(file, progress=progress), [], held,
                        size > run_convert.HISTORIES_UP_TO_BYTES)

    def _held_run(self, run_uid: str, folder: str) -> str | None:
        """The record of the run the project has already, by its identity, or for one that has none
        by the folder it came from."""
        from .io.run_folder import said_folder

        if run_uid:
            return next((name for name in project_tests.records_in(self)
                         if self[name].run_uid == run_uid), None)
        return next((name for entry in self.data_index if entry.path
                     and (said := said_folder(entry.path)) is not None
                     and os.path.realpath(said) == os.path.realpath(folder)
                     for name in entry.objects if isinstance(self.get(name), RunRecord)), None)

    def _run_brought(self, run: Mapping[str, Any], found: _RunRead,
                     streams: Collection[str] | None = None) -> tuple[list[str], dict[str, Any]]:
        """Bring in what a run's folder gives that the project has not: what is new in it, and what
        changed since, in the place of what came before. An object a person changed is kept as it
        is, with what the run holds now beside it, and one a person removed or merged stays so.
        `streams`, where given, are the only ones anything comes in of. The names of what came in,
        and what the run keeps of it: its `origins` and what was `left`."""
        from .io.notes import ImportNote

        now = {name: project_tests.content(obj) for name, obj in found.project.items()}
        origins = project_tests.origins_of(
            self, run, found.project, found.histories, self._read_from(found.path, run))
        new, place, notes = [], [], []
        beside: dict[str, str] = {}
        gone = [name for name, origin in origins.items()
                if origin['name'] is None and 'origins' not in run]
        for name, held in now.items():
            if streams is not None and not (name in found.histories and any(
                    each in streams for each in found.histories[name].streams)):
                continue
            origin = origins.get(name)
            if origin is None:
                new.append(name)
            elif name in gone or origin['is'] == held or origin['name'] and origin['name'] not in self:
                continue                        # as it was, or held in a file not at hand
            elif origin['name'] is None:
                notes.append(f'{name} has changed in the run since, and was removed from this '
                             'project or merged in it, so it was not brought in again')
            elif project_tests.content(self[origin['name']]) == origin['is']:
                try:
                    self.check_not_issued(origin['name'])
                    place.append(name)
                except ValueError:
                    beside[name] = 'issued'
            elif isinstance(self[origin['name']], RunRecord):
                notes.append(f'{origin["name"]} {"was" if origin["is"] else "may have been"} changed '
                             'in this project and is kept as it is. The run folder holds a newer one')
            else:
                beside[name] = 'changed' if origin['is'] else ''
        if gone:
            # removed, merged, or renamed and changed since: which is not known
            notes.append(f'This project had {", ".join(gone)} with the run and no longer has '
                         + ('it under that name, so it was' if len(gone) == 1
                            else 'them under those names, so they were') + ' not brought in again')
        if new and run.get('record') and 'origins' not in run:
            notes.append(f'{", ".join(new)} came in from the run: this project had none, and whether '
                         f'{"it was" if len(new) == 1 else "they were"} removed from it is not known')
        comes = {*new, *place, *beside}
        lacks = {stream for name, history in found.histories.items()
                 if self._lacks(origins.get(name), history.samples) for stream in history.streams}
        left = [each for each in found.left if each['name'] in lacks]
        tables = [name for name in run['objects'] if isinstance(self.get(name), ChannelTable)]
        added = []
        if comes:
            found.project.remove(*(name for name in found.project if name not in comes))
            inside = list(found.project)
            for name, came in zip(inside, self._bring_in(
                    found.path, joining=True, given=found.project), strict=True):
                if name in place:
                    old = origins[name]['name']
                    self._put_in_place(old, came)
                    came = old
                elif name in beside:
                    old = origins[name]['name']
                    notes.append((f'{old} was {beside[name]} in this project and is kept as it is. '
                                  if beside[name] else f'{old} may have been changed in this '
                                  'project, so it is kept as it is. ')
                                 + f'What the run holds now is in {came}')
                # another name can change what names it, and never a recording, which is long
                origins[name] = {'name': came, 'is': now[name] if isinstance(
                    self[came], TimeHistory) else project_tests.content(self[came])}
                added.append(came)
            made = self._transformed_on_import(
                [*tables, *(origins[name]['name'] for name in new)])
            if run.get('record'):
                self._join_run(run['record'], [*added, *made])
            added += made
        for note in notes:
            warnings.warn(note, ImportNote, stacklevel=5)
        return added, {'origins': origins, **({'left': left} if left else {})}

    def _join_run(self, record: str, names: Sequence[str]) -> None:
        """Put objects in the group a run's record is in, where it is in one."""
        group = next((group for group in self.object_groups if record in group['members']), None)
        if group is not None:
            for other in self.object_groups:
                if other is not group:
                    other['members'] = [name for name in other['members'] if name not in names]
            group['members'] = list(dict.fromkeys([*group['members'], *names]))
            self._prune_links()

    def _lacks(self, origin: Mapping[str, Any] | None, samples: int) -> bool:
        """Whether a history of a run has more samples than the project has of it. One a person
        removed is not lacking."""
        if origin is None:
            return True
        held = self.get(origin['name'])
        return isinstance(held, TimeHistory) and held.stored.shape[-1] < samples

    def _read_from(self, file: str, run: Mapping[str, Any]) -> bool:
        """Whether what the project has of a run was read from this very file."""
        if self.file and os.path.exists(self.file) and os.path.samefile(self.file, file):
            return True
        entry = next((entry for entry in self.data_index
                      if run.get('record') in entry.objects), None)
        return entry is not None and (entry.size, entry.sha256) == digest_file(file)

    def _in_its_place(self, names: Sequence[str], added: Sequence[str], same: bool = True
                      ) -> list[str]:
        """Put each object a file gave now in place of the one that came from the file before and is
        the same in it, in the order the file has them; the names of what the file gave, as they are
        then. `same` is whether its numbers are read as they were, so that a unit stated of them
        holds."""
        in_file = {name: called for entry in self.data_index
                   for name, called in entry.in_file.items()}
        pairs = list(project_tests.paired(self, names, added, in_file))
        self.check_not_issued(*(old for old, _new in pairs if old is not None))
        for old, new in pairs:
            if old is not None:
                self._put_in_place(old, new, same)
        return [old or new for old, new in pairs]

    def _put_in_place(self, old: str, new: str, same: bool = True) -> None:
        """Give object `new` the place and the name of `old`."""
        was, now = self[old], self[new]
        if getattr(was, 'source', None) and not getattr(now, 'source', None):
            now.source = was.source         # what a person said of it is said of it still
        silent = [k for k, dim in enumerate(now.ordinate_dim) if dim == UNKNOWN] \
            if same and isinstance(now, DataArray) else []
        if silent and was.reference_dof is None and was.num_records == now.num_records \
                and list(was.response_dof) == list(now.response_dof):
            now.define_units({k: was.ordinate_unit[k] or None for k in silent})
        for held in (self.provenance, self.made_from, self.references,
                     self._reference_prints, self.unresolved):
            held.pop(old, None)
            if new in held:
                held[old] = held.pop(new)
        for record in self.provenance.values():
            retarget_record(record, {new: old})
        self.data_index.forget_objects([old])
        self.data_index.rename_object(new, old)
        before, self._remade = self._remade, frozenset({old})
        line = f'project[{old!r}] = project[{new!r}]; project.remove({new!r})'
        try:
            with self.journal_as(None if self._journal_depth else line):
                self[old] = now
                self.remove(new)
        finally:
            self._remade = before

    def _place_run(self, record: str, added: Sequence[str], before: Sequence[Mapping[str, Any]],
                   test: str | None, held: bool, keeps: Mapping[str, Any]) -> dict[str, Any]:
        """Put a run in its test, with what it `keeps` of its folder, and keep the project's tests,
        which were `before`; where it is, what put it there, and whether one `held` before was
        somewhere else."""
        tests, loose = project_tests.to_keep(self)
        home = next((each for each in tests
                     if any(run['record'] == record for run in each['runs'])), None)
        run = next(run for run in (home['runs'] if home else loose) if run['record'] == record)
        was_in = next((each['id'] for each in before
                       if any(run['record'] == record for run in each['runs'])), None)
        if test is not None:
            goes, by = project_tests.find(tests, test), 'told'
        elif home is not None:
            goes = home
            by = 'held' if was_in else project_tests.why_in(self, home, self[record])
        elif (other := project_tests.ran_before(self, tests, self[record])) is not None:
            goes, by = other, 'run'
        else:
            goes, by = project_tests.made(tests, self[record].test), 'module'
            tests.append(goes)
        if goes is not home:
            if home is not None:
                home['runs'].remove(run)
            goes['runs'].append(run)
        run['objects'] = list(dict.fromkeys([*run['objects'], *added]))
        for key in ('origins', 'state', 'left', 'left_in'):
            run.pop(key, None)
        run.update(keeps)
        there = {each['id'] for each in before}
        self._tests = [each for each in tests if each['runs'] or each['id'] in there]
        return {'test': goes['name'], 'moved': held and was_in != goes['id'],
                'made_test': goes['id'] not in there, 'by': by}

    def left_out_of(self, path: str | os.PathLike) -> list[str]:
        """What the project holds that a file at `path` would not, in
        words: a `.mat` or an ESCDF file has no place for the data index,
        the DOF mappings between shape sets, or an object held in another
        file that is not at hand. Nothing for a `.hforge` file.

        Parameters
        ----------
        path : str or path-like
            The file the project would be saved as; its ending is the format.

        Returns
        -------
        list of str
            One phrase a kind of thing left out.
        """
        from .io.escdf_objects import SUFFIXES

        if not str(path).lower().endswith(('.mat', *SUFFIXES)):
            return []
        out = []
        if files := len(self.data_index.records()):
            out.append(f'the data index, which names the {count_of(files, "file")} it rests on '
                       'and their checksums')
        if self.projections:
            out.append(count_of(len(self.projections), 'DOF mapping') + ' between shape sets')
        if self.unresolved:
            out.append(f'{count_of(len(self.unresolved), "object")} held in another file that is '
                       f'not at hand: {", ".join(self.unresolved)}')
        return out

    def projection_records(self) -> list[dict[str, Any]]:
        """The pairs' DOF mappings as the project file holds them: one
        `{'first', 'second', 'source', 'distance'}` per pair set."""
        return [{'first': pair[0], 'second': pair[1], **held}
                for pair, held in self.projections.items()]

    def expanded(self, source: str, onto: str, *, modes: Any = None, basis: Any = None,
                 tolerance: float = 0.02, distance: float | None = None) -> ShapeSet:
        """The shape set `expand_modes` would add, without adding it: `source`
        expanded to the DOFs of `onto`'s modes (SEREP,
        `core.correlate.expand_shapes`), its `expansion_report` saying what
        matched and how well it fits.

        Parameters
        ----------
        source : str
            The shape set to expand, a test's.
        onto : str
            The shape set to expand through.
        modes : sequence of int, optional
            The modes of `source` to expand, indices from 0. Every one when
            left out.
        basis : sequence of int, optional
            The modes of `onto` to expand through, indices from 0, no more of
            them than the test DOFs matched. Every one when left out.
        tolerance : float, optional
            As `project_onto_basis`.
        distance : float, optional
            As `project_onto_basis`. Left out, the distance the pair's DOF
            mapping keeps (`projection_of`).

        Returns
        -------
        ShapeSet
            The expanded set.

        Raises
        ------
        ValueError
            If it cannot be expanded (`mapping_why`), or as
            `core.correlate.expand_shapes`.
        """
        return self._expanded(self.name_of(source), self.name_of(onto), modes=modes,
                              basis=basis, tolerance=tolerance, distance=distance)

    def expand_modes(self, source: str, *, onto: str, modes: Any = None, basis: Any = None,
                     tolerance: float = 0.02, distance: float | None = None,
                     name: str | None = None) -> str:
        """Expand a test's shape set to a model's DOFs through the model's
        modes (Expand): SEREP, each test mode fitted at the test
        DOFs as a combination of the model's modes and taken at every model
        DOF (`core.correlate.expand_shapes`). The result is linked with the
        model, so it animates on the model's geometry. `expand` is another
        thing: modal responses back to physical ones.

        Parameters
        ----------
        source : str
            The test's shape set.
        onto : str
            The model's shape set.
        modes, basis, tolerance, distance : optional
            As `expanded`.
        name : str, optional
            What to call the result. Defaults to the source's name followed by
            '@' and the model set's name.

        Returns
        -------
        str
            The name the result was added under, unique within the project.
        """
        source, onto = self.name_of(source), self.name_of(onto)
        expanded = self._expanded(source, onto, modes=modes, basis=basis, tolerance=tolerance,
                                  distance=distance)
        return self._derive(onto, expanded, name or f'{source} @ {onto}', others=[source])

    def _expanded(self, source, onto, *, modes=None, basis=None, tolerance=0.02,
                  distance=None):
        """`source`'s `modes` expanded through the model set `onto`'s `basis`."""
        from .core.correlate import expand_shapes

        why = mapping_why(self, source, onto, 'expansion')
        if why:
            raise ValueError(f'{source} cannot be expanded onto {onto}: {why}')
        test = self[source]
        if modes is not None:
            picked = sorted({int(k) for k in modes})
            outside = [k + 1 for k in picked if not 0 <= k < test.num_shapes]
            if outside or not picked:
                raise ValueError(f'{source} has {test.num_shapes} modes; pick some of them'
                                 + (f', not {outside}' if outside else ''))
            test = copy.deepcopy(test)
            test.delete_modes([k for k in range(test.num_shapes) if k not in picked])
        if distance is None:
            distance = self.projection_of(source, onto)[2]
        expanded, report = expand_shapes(
            test, self.geometry_for(source)[1], self[onto], self.geometry_for(onto)[1],
            basis=basis, tolerance=tolerance, distance=distance)
        expanded.expansion_report = report
        return expanded

    def match_distance(self, source: Any, onto: Any, *,
                       tolerance: float = 0.02) -> float | None:
        """How far a node may be from the nearest node of `source`'s
        geometry when `source` is projected onto `onto` and no distance
        is given (`core.correlate.match_distance`): `tolerance` of the
        extent of `onto`'s geometry, plus half the thickest plate of
        `source`'s. What a projection form opens on.

        Parameters
        ----------
        source : str or object
            The shape set that would be projected.
        onto : str or object
            The shape set, channel table or geometry it would be
            projected onto.
        tolerance : float, default 0.02
            The share of the extent.

        Returns
        -------
        float or None
            In meters when the geometries' units are defined, in the
            model's own units otherwise. None when either has no
            geometry or their units do not agree, so no projection
            would be made.
        """
        from .core.correlate import match_distance

        source, onto = self.name_of(source), self.name_of(onto)
        home = ((onto, self[onto]) if isinstance(self[onto], Geometry)
                else self.geometry_for(onto))
        theirs = self.geometry_for(source)
        if (home is None or theirs is None
                or home[1].units_defined != theirs[1].units_defined):
            return None
        return match_distance(theirs[1], home[1], tolerance)

    def merge(self, *names: str, name: str | None = None) -> str:
        """Combine compatible objects into one (Merge). The merged object
        replaces its parts.

        Only objects of the same type can be merged, and each kind has
        its own rule: geometries need disjoint node ids, shape sets the
        same DOFs, and data arrays an identical abscissa. The merged
        object is linked into the first part's object group.

        Parameters
        ----------
        *names : str
            The objects to merge, by name.
        name : str, optional
            What to call the merged object. Defaults to the first
            part's name.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        from .core.merge import merge as merge_objects

        names = tuple(self.name_of(n) for n in names)
        merged = merge_objects([self[n] for n in names])
        self._carry_label(merged, names)
        homes = project_tests.homes(self._tests, names)
        group = self.object_group_of(names[0]) or []
        # the merged object rests on every file its parts were read from
        held = DataIndex([entry for entry in self.data_index
                          if set(entry.objects) & set(names)])
        self.remove(*names)
        added = self.add(name or names[0], merged)
        self.data_index.adopt(held, dict.fromkeys(names, added))
        rest = [member for member in group if member in self]
        if rest:
            self.link(added, *rest)
        project_tests.stands_in(self._tests, homes, added)
        return added

    def export(self, name: str, path: str | os.PathLike,
               unit_system: Any = None, *, records: Sequence[int] | None = None,
               allow_stale: bool = False, **kwargs: Any) -> str:
        """Write an object to another file format, chosen by the file's
        suffix (Export).

        Any registered writer can be used: `.unv`, `.exo`, `.npz`,
        `.bdf`, `.afu`/`.ati`/`.ash`, `.xlsx`, `.3mf`, `.stl`,
        `.hftemplate` and the rest of `io.exporters()`.

        Parameters
        ----------
        name : str
            The object to write.
        path : str or os.PathLike
            Where to write it. The format follows the extension.
        unit_system : UnitSystem, optional
            Units to write in. Omitted, the stored (SI) values are
            written as they are.
        records : sequence of int, optional
            The records of a data object, or the modes of a shape set,
            to write, by index from zero, such as the ones picked in the
            tree. Every one when omitted.
        allow_stale : bool, default False
            Write an object that rests on what its derivation has made
            again since; the comment of each of its records then says that
            it is not current. A format that keeps no comments is refused.
        **kwargs
            Passed through to the exporter. An Exodus file's `geometry`
            may be the object or its name, as the journal writes it. A
            channel table's is the geometry its direction columns are
            read from in an Excel workbook, the one its window uses
            (`geometry_for`) when omitted.

        Returns
        -------
        str
            The path written.
        """
        from .core.derivation import put_right, stale_in
        from .io import export_file
        from .io.exporters import keeps_comments, kept_in
        from .report.standing import of_object as standing_of

        name = self.name_of(name)
        if isinstance(kwargs.get('geometry'), str):
            kwargs['geometry'] = self[kwargs['geometry']]
        if isinstance(self[name], ChannelTable) and 'geometry' not in kwargs:
            found = self.geometry_for(name)
            if found is not None:
                kwargs['geometry'] = found[1]
        stale = origins_of.is_refused(origins_of.refuse_stale_use, self, [name],
                                      allow_stale=allow_stale)
        if stale and not keeps_comments(self[name], str(path), kwargs.get('format')):
            other = kept_in(self[name])
            raise ValueError(
                f'{name} is stale, and a file of that kind has no place to say so. '
                f'{put_right(stale_in(self, name))}, and write it then'
                + (f'; or write it as it is as {other}, which says that it is not current'
                   if other else ''))
        written = self[name].kept(records) if records is not None else self[name]
        written = origins_of.marked(written, '; '.join(filter(None, (
            origins_of.NOT_CURRENT if stale else '', standing_of(self, name)))))
        export_file(written, str(path), unit_system=unit_system, **kwargs)
        return str(path)

    def export_state_space(self, shapes: Any, table: Any,
                           path: str | os.PathLike, *,
                           maximum_frequency: float | None = None,
                           rigid_frequency: float = 1.0,
                           modes: Sequence[int] | None = None,
                           unit_system: Any = None) -> Any:
        """Write a shape set at a channel table's channels as a modal
        state-space model, the file Rattlesnake's state-space virtual
        hardware loads (Export State Space).

        The table's reference rows are the inputs, each a force at its
        DOF, and every row is an output, in table order, in its own unit
        (`core.state_space`). The file matches that table row for row,
        so it is written for the whole table.

        Parameters
        ----------
        shapes : str or object
            The shape set: real, mass-normalized, with a mass unit.
        table : str or object
            The channel table.
        path : str or os.PathLike
            Where to write the `.npz`.
        maximum_frequency : float, optional
            Modes at or above this frequency, in Hz, are left out. For a
            controller, its Nyquist frequency, since a mode above it
            aliases into the band. Every mode is kept when omitted.
        rigid_frequency : float, default 1.0
            Modes below this frequency, in Hz, are moved up to it, so a
            rigid-body mode does not drift through a long run.
        modes : sequence of int, optional
            The set's modes to put in the model, by index from zero,
            such as the ones picked in the tree. Every mode when omitted.
        unit_system : UnitSystem or str, optional
            The units for a channel whose unit cell is blank, or the
            name of one of `units.SYSTEMS`. SI when omitted.

        Returns
        -------
        StateSpaceModel
            The model written: its matrices, the rows' DOFs and units,
            and how many modes were lifted and left out.

        Raises
        ------
        TypeError
            If `shapes` is not a shape set or `table` not a channel table.
        ValueError
            As `core.state_space.state_space_model`.
        """
        # Brandon, 2026-10-31: run Rattlesnake synthetically on the
        # RC-on-plate model. Its FRF hardware inverse-transforms the FRF
        # to a periodic impulse response, which folds any resonance cut
        # off at Nyquist back around in time; the state-space hardware
        # integrates the model and carries its state, so nothing folds.
        from .core.state_space import state_space_model
        from .io.rattlesnake_state_space import save

        set_name, table_name = self.name_of(shapes), self.name_of(table)
        if not isinstance(self[set_name], ShapeSet):
            raise TypeError(f'{set_name!r} is not a shape set')
        if not isinstance(self[table_name], ChannelTable):
            raise TypeError(f'{table_name!r} is not a channel table')
        if isinstance(unit_system, str):
            # by name, so the journal's line replays: a UnitSystem
            # object has no source text
            from .units import SYSTEMS

            if unit_system not in SYSTEMS:
                raise ValueError(f'no unit system is named {unit_system!r}')
            unit_system = SYSTEMS[unit_system]
        origins_of.refuse_stale_use(self, [set_name, table_name])
        model = state_space_model(self[set_name].kept(modes), self[table_name],
                                  maximum_frequency=maximum_frequency,
                                  rigid_frequency=rigid_frequency,
                                  unit_system=unit_system)
        save(model, path)
        return model

    def simulation_plant(self, source: Any, table: Any, *,
                         force_per_volt: float | Sequence[float] | None = None,
                         force_unit: str = 'N',
                         specification: Any = None,
                         name: str | None = None,
                         modes: Sequence[int] | None = None,
                         records: Sequence[int] | None = None,
                         maximum_frequency: float | None = None,
                         rigid_frequency: float | None = None,
                         sample_rate: float | None = None,
                         band_hz: float | None = None,
                         softening: float | None = None,
                         softening_above: float | None = None,
                         block_frames: int | None = None,
                         transport_delay_samples: int = 0,
                         noise_rms: float = 1e-4,
                         noise_seed: int | None = None) -> Any:
        """A shape set or a set of FRFs at a channel table's rows as a
        plant the simulator plays (`core.plant`): the table's Drive rows
        drive it, in volts, and its other rows read it, each in its own
        unit.

        A shape set makes a modal plant, which reads accelerations and
        its drives' forces. FRFs make a plant that plays their matrix by
        convolution, and reads whatever quantities they hold at the
        table's rows. A setting that belongs to the other kind of source
        is refused.

        The plant is built when it is asked for and is not kept in the
        project. Its `frf` is the FRF matrix the simulator will play,
        and its `write` makes the plant file a simulated station is
        selected with (`docs/plant-file.md`).

        Parameters
        ----------
        source : str or object
            A shape set (real, mass-normalized, with a mass unit) or
            FRFs (with declared units, on evenly spaced lines, per unit
            force or per volt of drive).
        table : str or object
            The test's channel table.
        force_per_volt : float or sequence of float, optional
            The force a volt of drive puts on the structure, in
            `force_unit`: one value for every drive, or one for each in
            table order. When omitted for a shape set a volt is one unit
            of force, or, with a `specification`, the force that puts the
            largest drive the specification asks for at 1 V rms
            (`core.plant.scale_to`). FRFs per unit force need it. FRFs
            per volt of drive are played as they are, and it is refused
            for them.
        force_unit : str, default 'N'
            The unit `force_per_volt` is in.
        name : str, optional
            The plant's name, which a run's record states. The source's
            name when omitted.
        modes : sequence of int, optional
            A shape set's modes to put in the plant, by index from zero,
            such as the ones picked in the tree. Every mode when omitted.
        records : sequence of int, optional
            The FRFs' records to read the plant from, by index from
            zero. Every record when omitted.
        maximum_frequency : float, optional
            A shape set's modes at or above this frequency, in Hz, are
            left out.
        rigid_frequency : float, optional
            A shape set's modes below this frequency, in Hz, are moved
            up to it. 1 Hz when omitted.
        sample_rate : float, optional
            The rate the plant will be played at, in Hz. When given, a
            kept mode at or above half of it is refused unless `band_hz`
            is given, and so are FRFs whose lines are too fine to play
            at it.
        band_hz : float, optional
            The top of the band each mode's filter is fitted over, in
            Hz. The file's plain filter when omitted.
        softening : float, optional
            The largest drop of a mode's natural frequency as it
            responds, as a fraction of it: 0.16 for modes that fall by up
            to 16 %. Each mode is down about half of it at the full level of
            `specification`, which it needs, as it needs `band_hz`
            (`core.plant.soften`). The plant is linear when omitted.
        softening_above : float, optional
            No mode at or below this frequency, in Hz, softens. Rigid-body
            modes never do: those at or below `rigid_frequency` are left
            out whatever this is, and a structure on soft supports, whose
            rigid-body modes are above it, needs this set over them.
        block_frames : int, optional
            The samples the simulator convolves FRFs in at a time, a
            power of two, which is also the delay it adds. 256 when
            omitted.
        transport_delay_samples : int, default 0
            A delay common to every path, in samples.
        noise_rms : float, default 1e-4
            The noise added to every output, in the outputs' units.
        noise_seed : int, optional
            The noise's seed. The simulator's own when omitted.

        Returns
        -------
        ModalPlant or FrfPlant
            The plant: its rows, its modes or its FRF matrix at them,
            and its settings.

        Raises
        ------
        TypeError
            If `source` is not a shape set or FRFs, or `table` not a
            channel table.
        ValueError
            As `core.plant.modal_plant` and `core.plant.frf_plant`, or if
            a setting of the other kind of source is given.
        """
        from .core.plant import FRF_BLOCK_FRAMES, frf_plant, modal_plant, scale_to, soften

        source_name, table_name = self.name_of(source), self.name_of(table)
        held = self[source_name]
        if not isinstance(held, (ShapeSet, Frf)):
            raise TypeError(f'{source_name!r} is not a shape set or FRFs')
        if not isinstance(self[table_name], ChannelTable):
            raise TypeError(f'{table_name!r} is not a channel table')
        shared = {'force_unit': force_unit,
                  'name': source_name if name is None else name,
                  'sample_rate': sample_rate,
                  'transport_delay_samples': transport_delay_samples,
                  'noise_rms': noise_rms, 'noise_seed': noise_seed}
        if isinstance(held, Frf):
            given = {'modes': modes, 'maximum_frequency': maximum_frequency,
                     'rigid_frequency': rigid_frequency, 'band_hz': band_hz,
                     'specification': specification, 'softening': softening,
                     'softening_above': softening_above}
            other = [key for key, value in given.items() if value is not None]
            if other:
                raise ValueError(f'a structure from FRFs takes no {" or ".join(other)}: '
                                 'it plays the FRFs as they are')
            return frf_plant(
                held, self[table_name], force_per_volt=force_per_volt, records=records,
                block_frames=FRF_BLOCK_FRAMES if block_frames is None else block_frames,
                **shared)
        given = {'records': records, 'block_frames': block_frames}
        other = [key for key, value in given.items() if value is not None]
        if other:
            raise ValueError(f'a structure from modes takes no {" or ".join(other)}: '
                             'that is a setting of a structure from FRFs')
        if softening is not None and specification is None:
            raise ValueError('the softening is set by how far each mode moves at a '
                             "specification's full level; give the specification")
        controls = None
        if specification is not None:
            # the specification says where control is: the channels of its autospectra
            spec = self[self.name_of(specification)]
            cross = getattr(spec, 'reference_dof', None)
            controls = list(dict.fromkeys(
                str(dof) for i, dof in enumerate(spec.response_dof)
                if cross is None or str(cross[i]) == str(dof)))
        plant = modal_plant(
            held.kept(modes), self[table_name], force_per_volt=force_per_volt,
            controls=controls, maximum_frequency=maximum_frequency,
            rigid_frequency=1.0 if rigid_frequency is None else rigid_frequency,
            band_hz=band_hz, **shared)
        if specification is not None and force_per_volt is None:
            # no gain was given: the one a test would be set up with for this specification
            scale_to(plant, spec, sample_rate)
        if softening is not None:
            soften(plant, spec, softening, above_hz=softening_above, sample_rate=sample_rate)
        return plant

    def generate_report(self, template: str = 'modal',
                        name: str = 'Report', marking: str | None = None,
                        marking_color: str | None = None,
                        specification: str | None = None,
                        revision: str | None = None, run: str | None = None) -> str:
        """Build a report from a starter template, bound by type to this
        project's objects (Generate Report).

        An unknown template raises ValueError.

        Parameters
        ----------
        template : str, default 'modal'
            Which starter to build: 'modal', 'random', 'shock',
            'transient', 'sine', 'sysid', 'mimo' (a multiple-input
            random run, judged on its control matrix), 'model' (a finite
            element model and its modes), 'specify' (the specifications
            with their limits), 'specify_sheet' (one issued specification
            on one page), 'signals' (the time histories and spectra)
            or 'empty'. (In
            the app, a
            Random and Sine project makes 'random' and 'sine', one
            report each.) It can also be a saved template, by the name
            it was saved under in the templates folder, or the path of a
            `.hftemplate` file, a report exported on its own
            (`io.report_template`).
        name : str, default 'Report'
            What to call the report object. A 'specify' or 'specify_sheet'
            one left at the default is called what it is: "Derivation of
            Panel Random, Revision B".
        marking : str, optional
            The banner across the top and bottom of every page.
            No banner when omitted.
        marking_color : str, optional
            'ink' or 'red'.
        specification : str, optional
            The specification a 'specify' report is of, every issued one
            when omitted, or a 'specify_sheet' one, the only one issued
            when omitted. One not in the project, or not as it was
            issued, raises ValueError, as does another template.
        revision : str, optional
            The letter of the revision of `specification` the report is
            of, where it was issued more than once. Without it the report
            is of what the project holds under the name. One that was not
            issued, or that the project no longer holds, raises
            ValueError.
        run : str, optional
            The run record of the run the report is of, in a project that
            holds several: it is bound by name to what that run recorded
            and to nothing another run did. Without it, and with no
            group the Basis, the report is of the most recent run of a
            test the template reports, and lists the others. A run of MIMO Sine, MIMO TWR
            or MIMO Mixed, which have no template of their own yet, is
            reported from its own record, with or without `run`.

        Returns
        -------
        str
            The name the result was added under, unique within the
            project. A name already taken gets a numbered suffix.
        """
        # `marking` lets a batch stamp its own banner (Brandon, 2026-10-02).
        from .core.report import (
            TEMPLATE_BUILDERS,
            Report,
            bound_to,
            names_its_run,
            names_the_other_runs,
            only_the_run,
            own_record_template,
            run_with_no_template,
            the_run,
            without_other_tests,
        )

        builders = TEMPLATE_BUILDERS
        if specification is not None and template not in ('specify', 'specify_sheet'):
            raise ValueError(f'a {template} report is not of one specification')
        if revision and specification is None:
            raise ValueError('a revision is of one specification: name it')
        if template in builders:
            own = run_with_no_template(self, template, run, self.object_groups)
            chosen = run is not None
            run = own or run or the_run(self, template, self.object_groups)
            objects, groups = (only_the_run(self, run, self.object_groups) if run else
                               without_other_tests(self, template, self.object_groups))
            build = own_record_template if own else builders[template]
            report = build(objects, object_groups=groups, **(
                {} if specification is None else {'specification': specification}),
                **({'revision': revision} if revision else {}))
            from .service.reports import TEMPLATE_LABELS, runs

            if not own:
                names_its_run(report, template, dict(TEMPLATE_LABELS)[template], objects, groups)
            if run and not chosen and not any(
                    group['role'] == 'Basis' for group in self.object_groups):
                names_the_other_runs(report, self, template, run, dict(TEMPLATE_LABELS)['run'],
                                     {each['name']: each['label'] for each in runs(self)})
            if run:
                bound_to(report, objects, groups or ())
            if template in ('specify', 'specify_sheet') and name == 'Report':
                # named for what it holds, as the others can be told apart by no more than a number
                name = report.title.replace(': ', ' of ', 1)
        elif template == 'empty':
            report = Report('Report')
        else:
            import pathlib

            from .io import report_template

            saved = dict(report_template.saved_templates())
            path = pathlib.Path(saved.get(str(template), str(template)))
            if not (report_template.is_template_path(path) and path.is_file()):
                raise ValueError(
                    f'unknown template {template!r}: not a built-in '
                    f'({", ".join([*builders, "empty"])}), a saved '
                    f'template ({", ".join(saved) or "none saved"}) or a '
                    f'{report_template.SUFFIX} file')
            report = report_template.load(path)
        if marking is not None:
            report.marking = str(marking)
        if marking_color is not None:
            report.marking_color = marking_color
        added = self.add(name, report)
        # which template it is goes by this record, not by its title,
        # which the author can change (`work_up`)
        self.provenance.pop(added, None)
        if template in builders:
            self.provenance[added] = {'verb': 'generate_report', 'source': None,
                                      'params': {'template': template, **(
                                          {} if specification is None
                                          else {'specification': specification})}}
        return added

    def report_features(self, name: str, *, enable: Sequence[str] = (),
                        disable: Sequence[str] = (),
                        preset: str | None = None) -> FeatureSelection:
        """Turn a report's optional features on or off (the report
        editor's Report Features panel).

        A report feature is an addition to the generated report, off
        until it is enabled; with none enabled the report is exactly
        what Hertzforge writes otherwise. The features, their
        groups and what each one needs are listed in
        `hertzforge.report.features.FEATURES`, and the presets in
        `PRESETS`. The choice is saved with the report and in a
        `.hftemplate` template.

        Parameters
        ----------
        name : str
            The report.
        enable : sequence of str, optional
            Feature keys to turn on. A feature that needs another can
            be enabled in the same call as the one it needs.
        disable : sequence of str, optional
            Feature keys to turn off. A feature that needs one turned
            off goes with it, and the notes say so.
        preset : str, optional
            'default' (no features), 'test_report' or 'flash_report':
            the report's features are replaced by the preset's before
            `disable` and `enable` apply. A feature the preset names
            that is not available yet is skipped with a note.

        Returns
        -------
        FeatureSelection
            `enabled`, the report's features afterwards, and `notes`,
            what was skipped or turned off along the way.

        Raises
        ------
        ValueError
            For an unknown feature or preset, a feature not yet
            available, or a feature whose requirement is not met.
            Nothing is changed.
        TypeError
            When `name` is not a report, or a key is not a string.
        """
        from .report.features import configure

        return configure(self._report(name), enable=enable,
                         disable=disable, preset=preset)

    def report_section(self, name: str, section: str,
                       text: str | None = None, *, none: bool = False,
                       by: str | None = None) -> None:
        """Write one skeleton section of a report (the report editor's
        pane on a section's block).

        With the report feature `skeleton_sections` on, the report is
        laid out on the sections in
        `hertzforge.report.skeleton.SECTIONS`, and each section only
        the author can write is shown as owed until it says something.
        This sets what it says.

        Parameters
        ----------
        name : str
            The report.
        section : str
            The section's key: 'identification', 'summary',
            'requirement', 'article', 'setup', 'instrumentation',
            'chronology', 'results', 'deviations', 'discussion',
            'conclusion' or 'record'.
        text : str, optional
            The section's words, in the report's Markdown, replacing
            what it said.
        none : bool, default False
            Write the section's own wording for nothing to report, in
            one step ('deviations' and 'discussion' only): "No
            deviations. No anomalies. No nonconformances." With the
            report feature `findings` on and findings entered, the
            deviations' None says "none" only of each kind with
            nothing entered (`hertzforge.report.findings.none`).
        by : str, optional
            Who made the interpretation ('discussion' only); an empty
            string clears it.

        Returns
        -------
        None

        Raises
        ------
        ValueError
            For an unknown section, `text` and `none` together, `none`
            for a section that always has something to say, or `by`
            outside the discussion. Nothing is changed.
        TypeError
            When `name` is not a report, or a value is not a string.
        """
        from .report import findings
        from .report.features import enabled
        from .report.skeleton import write

        report = self._report(name)
        if (none and text is None and by is None
                and section == findings.SECTION
                and findings.FEATURE in enabled(report)):
            # the register's None: "none" only of the kinds with nothing
            # entered, so it cannot contradict a finding
            findings.none(report)
            return
        write(report, section, text, none=none, by=by)

    def report_check_block(self, name: str, check: str, *,
                           source: str | None = None,
                           measured: str | None = None,
                           specification: str | None = None,
                           shapes: str | None = None,
                           **settings: Any) -> int:
        """Give a report a check of its own, with what it reads and its
        settings (report feature `check_blocks`).

        With the feature on, the report carries a block for every check
        it can make from what it shows. A check that needs a fact no
        object holds is made from a block of its own: the classical
        pulse ('pulse', with its nominal shape, peak and duration), the
        sweep rate against the modes the test plan names ('sweep_rate',
        `modes`), two signatures before and after the test
        ('signature', `source` before and `measured` after) and a
        replicated record's segments ('segments', `segments`). A check
        made from what the report shows, given a block of its own, is
        made from the block, so its settings hold. The checks and what
        each reads are `hertzforge.report.check_blocks.CHECKS`.

        Parameters
        ----------
        name : str
            The report.
        check : str
            'time_statistics', 'rms', 'chance', 'shock_validity',
            'srs_points', 'pulse', 'distortion', 'frequency',
            'sweep_rate', 'signature' or 'segments'.
        source, measured, specification, shapes : str, optional
            What the check reads, by object name or symbolic binding
            ('@basis:TimeHistory'); each field the check takes defaults
            to its own binding.
        **settings
            The keyword arguments of the check's reading in `core`, such
            as `shape`, `peak` (SI) and `duration` for the pulse, or
            `modes` as [[frequency, Q], ...] for the sweep rate.

        Returns
        -------
        int
            The index of the check's block in the report.

        Raises
        ------
        ValueError
            For an unknown check, a field or setting the check does not
            take, a required setting left out, or settings that cannot
            be saved. Nothing is changed.
        TypeError
            When `name` is not a report.
        """
        from .report.check_blocks import add

        bindings = {key: value for key, value in (
            ('source', source), ('measured', measured),
            ('specification', specification), ('shapes', shapes))
            if value is not None}
        return add(self._report(name), check, bindings, settings)

    def report_check(self, name: str) -> list[str]:
        """What a report still owes before it is issued, one line per
        section, in order (what Export lists and asks about).

        A line names the section and why: not yet written; nothing in
        it (Instrumentation or Results with nothing generated or
        written); or a discussion that does not say by whom. With the
        report feature `findings` on, section 9 is read off the
        register: a kind neither entered nor set to None, a kind both
        entered and said to be none, and each finding's blank parts,
        such as '9. Deviations, Anomalies and Nonconformances: D-1:
        cause not yet written'. An empty list means every section of
        the skeleton says something. With the report feature
        `flash_report` on, the lines are what the flash report's one
        page still owes (`hertzforge.report.flash.check`), such as
        'Condition on release: not yet written', since the page draws
        none of the skeleton's sections.

        Parameters
        ----------
        name : str
            The report.

        Returns
        -------
        list of str
            One line per owed section, such as '4. Test Article: not
            yet written', in the skeleton's order.

        Raises
        ------
        ValueError
            When the report does not have the report feature
            `skeleton_sections` enabled: without the skeleton there is
            nothing to check against, and an empty list would read as a
            complete report.
        TypeError
            When `name` is not a report.
        """
        from .report import findings, flash
        from .report.features import enabled
        from .report.persons import unsettled
        from .report.skeleton import check

        report = self._report(name)
        if flash.FEATURE in enabled(report):
            owed = flash.check(report, self, self.object_groups)
        else:
            owed = [str(each) for each in findings.check(
                report, check(report, self, self.object_groups))]
        return [*owed, *unsettled(report, self)]

    def report_flash(self, name: str, *, condition: str | None = None,
                     next_steps: str | None = None,
                     report_date: str | None = None,
                     opinions: Sequence[Any] | None = None,
                     opinions_none: bool | None = None,
                     by: Any = None) -> None:
        """Type the parts of a flash report only the author can write.

        With the report feature `flash_report` on, the report is one
        preliminary page drawn from the identity, the result table and
        the findings register (`hertzforge.report.flash`). What the
        project does not hold is owed on the page until it is typed
        here.

        Parameters
        ----------
        name : str
            The report.
        condition : str, optional
            The article's condition on release: the post-test functional
            and inspection results as far as they go, and who received
            it ('' clears it).
        next_steps : str, optional
            What is still to be done before the result is final.
        report_date : str, optional
            The date the test report will be issued, as the lab writes
            it.
        opinions : sequence, optional
            The opinions given at the console, replacing those entered,
            each (by, text) or a mapping of 'by' and 'text'. Each is
            drawn marked as an opinion, with who gave it.
        opinions_none : bool, optional
            True to say no opinion was given; False takes it back.
        by : str or dict, optional
            Who types them, as `report_finding` takes it; the page says
            it for each part. Omitted, the page says it is not recorded.

        Returns
        -------
        None

        Raises
        ------
        ValueError
            When the feature is off, for an opinion without its words or
            without who gave it, and for opinions entered while None is
            said of them. Nothing is changed.
        TypeError
            When `name` is not a report, or a value is of the wrong
            type.
        """
        from .report.flash import enter

        enter(self._report(name), condition=condition,
              next_steps=next_steps, report_date=report_date,
              opinions=opinions, opinions_none=opinions_none, by=by)

    def report_finding(self, name: str, number: str | None = None, *,
                       kind: str | None = None, run: str | None = None,
                       channel: str | None = None,
                       band: Sequence[float] | None = None,
                       fact: str | None = None, cause: str | None = None,
                       effect: str | None = None,
                       approval: str | None = None,
                       status: str | None = None, accept: bool = False,
                       discard: bool = False,
                       remove: bool = False, by: Any = None) -> str:
        """Enter, change or remove a finding in a report's findings
        register (report feature `findings`; the report editor's pane
        on section 9).

        A finding is a deviation, an anomaly or a nonconformance,
        numbered by kind (D-1, A-1, NC-1) and written in four parts:
        the fact, the cause, the effect, and the approval (of a
        deviation) or disposition (of an anomaly or nonconformance).
        Section 9 of the report draws each one, and the summary lists
        them by number. A blank part is drawn as owed, and
        `report_check` lists it.

        Parameters
        ----------
        name : str
            The report.
        number : str, optional
            The finding to change. Without it a finding of `kind` is
            entered under the next number of its kind.
        kind : str, optional
            'deviation', 'anomaly' or 'nonconformance', for a new
            finding only: a finding's kind is its number's.
        run, channel : str, optional
            The run and the channel the finding concerns.
        band : (float, float), optional
            The band it concerns, low and high in Hz; an empty
            sequence clears it.
        fact, cause, effect, approval : str, optional
            The four parts, in the author's words.
        status : str, optional
            'open', 'closed' or '' (not stated).
        accept : bool, default False
            Make the fact draft offered on the finding its fact
            (`draft_finding_fact`); with `fact`, as edited.
        discard : bool, default False
            Drop the fact draft offered on the finding.
        remove : bool, default False
            Take the finding out of the register. Its number is not
            given again.
        by : str or dict, optional
            Who does it: 'person', 'agent', or a dict of `by` with
            `name`, an agent's `level`, and `at`, an ISO 8601 time (now
            when omitted). It is kept with the finding, for a draft
            accepted or discarded and for the fact, approval and status
            written. Omitted,
            nobody is recorded, and the report says so.

        Returns
        -------
        str
            The finding's number.

        Raises
        ------
        ValueError
            When the report does not have the feature enabled; for a
            kind on an existing finding or none for a new one, an
            unknown number, a band that is not two ordered frequencies,
            a status other than open or closed, `accept` with no draft
            waiting, `discard` with none, more than one of `accept`,
            `discard` and `remove`, or `remove` with fields. Nothing is
            changed.
        TypeError
            When `name` is not a report, or a text field is not a
            string.
        """
        from .report import findings
        from .report.identity import act_on_issued

        report = self._report(name)
        fields = {'run': run, 'channel': channel, 'band': band,
                  'fact': fact, 'cause': cause, 'effect': effect,
                  'approval': approval, 'status': status}
        given = {key: value for key, value in fields.items()
                 if value is not None}
        if sum((accept, discard, remove)) > 1:
            raise ValueError('accept, discard and remove are one at a time')
        if number is None:
            if accept or discard or remove:
                raise ValueError('name the finding to accept, discard or '
                                 'remove')
            if kind is None:
                raise ValueError('a new finding needs its kind: deviation, '
                                 'anomaly or nonconformance')
            number = findings.add(report, kind, by=by, **given)
            act_on_issued(report, f'Finding {number} entered', by)
            return number
        if kind is not None:
            raise ValueError(f"{number}: a finding's kind is its number's; "
                             'enter it again under the other kind')
        if remove:
            if given:
                raise ValueError(f'{number}: remove takes no fields')
            findings.remove(report, number, by)
            act_on_issued(report, f'Finding {number} removed', by)
            return number
        if accept:
            # the accepted fact, as offered or as edited, then the rest
            findings.accept(report, number, given.pop('fact', None), by)
            act_on_issued(report, f'Drafted fact of {number} accepted', by)
        elif discard:
            findings.discard(report, number, by)
            act_on_issued(report, f'Drafted fact of {number} discarded', by)
        if given:
            findings.edit(report, number, by=by, **given)
            act_on_issued(report, f'Finding {number} changed', by)
        elif not accept and not discard:
            findings.find(report, number)
        return number

    def draft_finding_fact(self, name: str, number: str, measured: str,
                           specification: str, channel: str | None = None,
                           *, band: Sequence[float] | None = None,
                           limits: str = 'abort',
                           progress: Any = None
                           ) -> str:
        """Offer a finding a draft of its fact, read off a comparison the
        project holds.

        The draft names the channel, each stretch where `measured`
        went outside `specification`'s `limits` (its band, its side,
        how far beyond at worst in dB, how many lines), the record and
        the time history it was computed from, and what was not
        judged. It is read on the same cells, at the same scale, as the
        comparison figure (`hertzforge.core.findings.excursions`).
        The draft fills nothing: the author accepts it, edits it or
        discards it (`report_finding(..., accept=True)`). Only the
        fact is ever offered; a channel inside its limits gives no
        draft.

        Parameters
        ----------
        name : str
            The report.
        number : str
            The finding.
        measured, specification : str
            The measured spectrum and the specification it is compared
            with.
        channel : str, optional
            The channel, such as '2Y+'; the finding's own when omitted.
        band : (float, float), optional
            The band to read, in Hz; the finding's own when omitted,
            and the whole comparison when it has none.
        limits : str, default 'abort'
            'abort' or 'warning'.
        progress : callable, optional
            Accepted so the app can run the reading on its worker; not
            called.

        Returns
        -------
        str
            The draft offered.

        Raises
        ------
        ValueError
            When the report does not have the feature enabled; for an
            unknown finding, a name that is not a spectrum or a
            specification of the project, a channel they do not share,
            no channel, a pair of limits the specification does not
            carry, a comparison refused (different quantities, units on
            one side only), nothing judged in the band, an all-zero
            channel, and a channel inside its limits wherever it was
            judged. Nothing is changed.
        TypeError
            When `name` is not a report.
        """
        from .report import findings

        return findings.draft_from_comparison(
            self._report(name), number, self, measured, specification,
            channel, band=band, pair=limits, provenance=self.provenance).text

    def draft_finding_from_requirement(self, name: str, number: str,
                                       measured: str, specification: str,
                                       criterion: int | str) -> str:
        """Offer a finding a draft of its fact, read off a row of a
        requirement's result table.

        A row offers a fact where the run departed from the plan: a
        limit channel's notch the plan does not name (its band, its
        line count and how far the control fell under the reference),
        and a cross-axis channel over its limit (its worst percentage,
        the lines over and their reach). The draft names the channel
        and the record and the time history it was computed from, and
        reaches the finding as `draft_finding_fact`'s does, through the
        register's one entry point for drafts
        (`hertzforge.report.findings.offer`): it fills nothing
        until the author accepts it, edits it or discards it
        (`report_finding(..., accept=True)`).

        Parameters
        ----------
        name : str
            The report, with the features `test_requirement` and
            `findings` on.
        number : str
            The finding.
        measured, specification : str
            The run and the specification the requirement is bound to
            (`report_requirement`).
        criterion : int or str
            The row: its number in the result table from 1, or its name,
            such as 'Limit channel 3Z+'.

        Returns
        -------
        str
            The draft offered.

        Raises
        ------
        ValueError
            When the report does not have both features enabled; for an
            unknown finding, no requirement bound to the pair, one that
            cannot be read, a row number out of range, a name no row has,
            a name two offering rows share, and a row that offers no
            finding. Nothing is changed.
        TypeError
            When `name` is not a report.
        """
        from .report import requirement

        return requirement.draft_finding(
            self._report(name), number, self, measured, specification,
            criterion, self.object_groups, provenance=self.provenance).text

    def draft_findings_from_run_log(self, name: str,
                                    run_log: str | None = None) -> list[str]:
        """Offer a report the deviations and anomalies a run log extract
        holds, as drafts beside its findings register.

        Each is offered with the log's number, proposed (D-1, A-1), its
        kind and its fact as typed at the console, citing the log, test
        and entry (with the extract's badge when the log has newer
        entries). Nothing enters the register: the deviations section
        stays owed, the editing page shows the drafts marked as drafted
        from the run log, and the check lists them as waiting. The
        author accepts one (`accept_logged_finding`), which enters the
        finding, or discards it. A new offer replaces the drafts
        waiting. A finding the register holds with its fact written is
        not offered over, one with no fact logged is not offered, and
        the cause, effect and approval or disposition are never
        offered. A log holding no deviation or anomaly offers nothing:
        setting the section to None stays the author's step.

        Parameters
        ----------
        name : str
            The report, with the report feature `findings` on.
        run_log : str, optional
            The run log extract; the project's one extract when
            omitted.

        Returns
        -------
        list of str
            A line per finding of the log: offered, or left alone and
            why; or one line saying the log holds none.

        Raises
        ------
        ValueError
            When the report does not have the feature enabled, the
            project holds no run log extract, or holds several and
            `run_log` does not name one. Nothing is changed.
        TypeError
            When `name` is not a report, or `run_log` is not a run log
            extract.
        """
        from .report import findings

        report = self._report(name)
        findings._require(report)
        _held, extract = self._one_run_log(run_log)
        return findings.offer_log(report, extract)

    def accept_logged_finding(self, name: str, number: str, *,
                              fact: str | None = None,
                              discard: bool = False, by: Any = None) -> str | None:
        """Accept, or discard, a finding a run log offered a report
        (`draft_findings_from_run_log`).

        Accepting is what enters the finding in the register: under the
        log's number when the register has not given it, otherwise under
        the next number of its kind (a finding already entered under
        that number with its fact blank takes the fact instead). Its
        fact, as offered or as edited (`fact`), reaches it through the
        register's one entry point for drafts
        (`hertzforge.report.findings.offer`) and is accepted; its
        cause, effect and approval or disposition stay owed, for the
        author to type (`report_finding`). Discarding drops the draft and
        enters nothing.

        Parameters
        ----------
        name : str
            The report, with the report feature `findings` on.
        number : str
            The number the log gave it, as offered.
        fact : str, optional
            The fact as the author edited it; the logged fact when
            omitted.
        discard : bool, default False
            Drop the draft instead.
        by : str or dict, optional
            Who does it: 'person', 'agent', or a dict of `by` with
            `name`, an agent's `level`, and `at`, an ISO 8601 time (now
            when omitted). It is kept with the finding, or
            beside the register for one discarded. Omitted,
            nobody is recorded, and the report says so.

        Returns
        -------
        str or None
            The number the finding was entered under; None when
            discarded.

        Raises
        ------
        ValueError
            When the report does not have the feature enabled, no
            finding is offered as `number`, the fact accepted is blank,
            or `fact` is given with `discard`. Nothing is changed.
        TypeError
            When `name` is not a report, or `fact` is not a string.
        """
        from .report import findings
        from .report.identity import act_on_issued

        report = self._report(name)
        if discard:
            if fact is not None:
                raise ValueError(f'{number}: a discarded draft takes no fact')
            findings.discard_log(report, number, by)
            act_on_issued(report, f'Finding {number} offered from the run log discarded', by)
            return None
        entered = findings.accept_log(report, number, fact, by)
        act_on_issued(report, f'Finding {entered} offered from the run log accepted', by)
        return entered

    def report_test_date(self, name: str, start: str | None,
                         end: str | None = None) -> None:
        """Set the dates of the test a report covers, which its sensors'
        calibration is judged against (the dates in the report editor's
        pane on the channel table).

        With the report feature `calibration_in_date` on, the report's
        channel table carries each sensor's calibration status on these
        dates: in date, expired before the test, lapsing during it, or
        no date given (`hertzforge.core.calibration`). The dates are
        kept with the report's channel table blocks, and a `.hftemplate`
        template leaves them out.

        Parameters
        ----------
        name : str
            The report.
        start : str or None
            The first test day, YYYY-MM-DD. None or '' clears the dates.
        end : str, optional
            The last test day, YYYY-MM-DD, for a test over several
            days; the first day when omitted.

        Returns
        -------
        None

        Raises
        ------
        ValueError
            When the report does not have `calibration_in_date` enabled
            or has no channel table block, or for a date not written
            YYYY-MM-DD (a slashed date reads two ways) or a last day
            before the first. Nothing is changed.
        TypeError
            When `name` is not a report, or a date is not a string.
        """
        from .report.calibration import set_dates

        set_dates(self._report(name), self, self.object_groups, start, end)

    def report_calibration(self, name: str) -> CalibrationCheck:
        """Each sensor of a report's channel table against its test
        dates (what the report's Calibration column shows).

        Parameters
        ----------
        name : str
            The report.

        Returns
        -------
        CalibrationCheck
            `span`, the test dates; `channels`, one entry per channel
            with its `status` ('in date', 'expired', 'lapses during the
            test' or 'no date given') and `days`; `summary()`, the
            check in words.

        Raises
        ------
        ValueError
            When the report does not have `calibration_in_date` enabled,
            has no channel table block or no test date (there is then
            nothing to judge against, and no answer would read as in
            date), or when a date or an Expiration cell cannot be read
            as a date; the message names the cell.
        TypeError
            When `name` is not a report.
        """
        from .report.calibration import checked

        return checked(self._report(name), self, self.object_groups)[0]

    def report_calibration_text(self, name: str) -> str:
        """The equipment list with each sensor's calibration status on
        the test date, as Markdown offered for the report's Setup and
        Method section (the section pane's Insert Calibration Status).

        The section is the author's, so nothing is written into it
        here; put the text in with `report_section`:

            text = project.report_calibration_text('Report')
            project.report_section('Report', 'setup', text)

        Parameters
        ----------
        name : str
            The report.

        Returns
        -------
        str
            A sentence, a pipe table of the sensors (channel, DOF,
            quantity, make, model, serial number, expiration and
            calibration status) and the lines of the check.

        Raises
        ------
        ValueError
            As `report_calibration` refuses.
        TypeError
            When `name` is not a report.
        """
        from .report.calibration import draft

        return draft(self._report(name), self, self.object_groups)

    def predict(self, name: str, channel: str, quantity: str,
                peaks: Sequence[Any], *, unit: str | None = None,
                level_db: float | None = None,
                curve: tuple[Sequence[float], Sequence[float]] | None = None,
                reference: str | None = None, source: str = '',
                customer: bool = False,
                frequency_uncertainty: float | None = None,
                level_uncertainty: float | None = None) -> str:
        """Enter one response channel's predicted response, the
        analyst's numbers, into the predictions object `name`, made
        when the project has nothing of that name. A prediction already
        held for the channel and quantity is replaced.

        A report reads a measurement against these with the report
        feature `prediction` (`hertzforge.report.prediction`), and
        a script with `core.prediction.compare`.

        Parameters
        ----------
        name : str
            The predictions object.
        channel : str
            The response DOF, as the records name it ('201Z+').
        quantity : str
            'asd', 'amplitude' or 'transmissibility'.
        peaks : sequence
            The predicted peaks, each (frequency [Hz], level, Q, band):
            the level in `unit` (squared per hertz for an ASD), Q
            optional, and the band (low, high) in Hz to look for the
            measured peak in, optional when the model states its
            frequency uncertainty. For a `curve`, each mode's frequency
            alone.
        unit : str, optional
            The unit of the quantity: 'g' for an ASD in g²/Hz or an
            amplitude in g. A transmissibility has none.
        level_db : float, optional
            The input level the prediction is stated at, dB relative to
            full level (0 at full level). A transmissibility has none.
        curve : (frequencies, values), optional
            The predicted curve, in `unit`; the peaks' levels and Q are
            read off it. Given as lists, the journal's line replays it.
        reference : str, optional
            The input DOF of a transmissibility.
        source : str, optional
            The analysis it comes from, with its document and revision.
        customer : bool, default False
            Whether the customer supplied it.
        frequency_uncertainty : float, optional
            The model's stated frequency uncertainty, plus or minus, in
            percent.
        level_uncertainty : float, optional
            The model's stated level uncertainty, plus or minus, in dB.

        Returns
        -------
        str
            The name of the predictions object.

        Raises
        ------
        ValueError
            For what a prediction cannot hold
            (`core.prediction.Prediction` lists it). Nothing is changed.
        TypeError
            When `name` is an object that is not a predictions object.
        """
        from .core.prediction import Prediction

        held = self.get(name)
        if held is not None and not isinstance(held, Predictions):
            raise TypeError(f'{name!r} is a {type(held).__name__}, not a '
                            'predictions object')
        prediction = Prediction(
            channel, quantity, peaks, unit=unit, level_db=level_db,
            curve=curve, reference=reference, source=source,
            customer=customer, frequency_uncertainty=frequency_uncertainty,
            level_uncertainty=level_uncertainty)
        if held is None:
            return self.add(name, Predictions([prediction]))
        held.put(prediction)
        return name

    def report_prediction(self, name: str, measured: Any, predictions: Any,
                          *, level: float | None = None,
                          caption: str = '') -> int:
        """Add a block reading `measured` against `predictions` at the
        end of the report `name` (the report editor's Insert, Responses
        Against Prediction), and return its index.

        While the report feature `prediction` is on, the block draws a
        figure per response channel, the measurement over its
        prediction scaled to the level run, and a table of each
        predicted peak against the measured one.

        Parameters
        ----------
        name : str
            The report.
        measured : str or object
            The response: a PSD, an amplitude spectrum or sine level, or
            a transmissibility (an FRF).
        predictions : str or object
            The predictions object.
        level : float, optional
            The level `measured` was run at, dB relative to full level
            (-12 for a run at minus 12 dB). Required for an ASD or an
            amplitude, unless the PSD holds its scaling; refused for a
            transmissibility.
        caption : str, optional
            The table's caption.

        Returns
        -------
        int
            The block's index in the report.

        Raises
        ------
        ValueError
            When the comparison cannot be read; `core.prediction.compare`
            says why. Nothing is changed.
        TypeError
            When `name` is not a report or `predictions` not a
            predictions object.
        """
        from .core.prediction import compare

        report = self._report(name)
        measured_name = self.name_of(measured)
        predictions_name = self.name_of(predictions)
        held = self[predictions_name]
        if not isinstance(held, Predictions):
            raise TypeError(f'{predictions_name!r} is a '
                            f'{type(held).__name__}, not a predictions '
                            'object')
        compare(held, self[measured_name], level)
        report.add({'kind': 'prediction', 'source': predictions_name,
                    'measured': measured_name,
                    'level': None if level is None else float(level),
                    'caption': str(caption)})
        return report.num_blocks - 1

    def report_requirement(self, name: str, specification: Any,
                           measured: Any, document: str,
                           composite_bands: Sequence[Any], *,
                           revision: str = '', clause: str = '',
                           strategy: str = 'single',
                           channels: Sequence[str] = (),
                           weights: Sequence[float] | None = None,
                           individual_bands: Sequence[Any] = (),
                           grms_percent: float | None = None,
                           duration: float | None = None,
                           duration_tolerance: Sequence[float] | None = None,
                           min_dof: float | None = None,
                           max_line_spacing: float | None = None,
                           cross_axis: Sequence[Any] = (),
                           cross_axis_channels: Mapping[str, str] | None = None,
                           limit_channels: Sequence[Any] = (),
                           rule: str = 'any_line', combine: int = 1,
                           sources: Mapping[str, Any] | None = None,
                           uncertainty: Mapping[str, Any] | None = None,
                           duration_run: float | None = None,
                           caption: str = '') -> int:
        """Bind a test requirement to a run in the report `name`, and
        return its block's index.

        While the report feature `test_requirement` is on, the block
        draws the requirement in words and a result table with one row
        per criterion, worded met, not met or not judged, and the
        report's pass/fail box for the same specification and run reads
        from it (`hertzforge.report.requirement`). The requirement's
        fields are `core.requirement.TestRequirement`'s; a band is
        (low, high, below_db, above_db), low or high None for the
        specification's own end.

        Parameters
        ----------
        name : str
            The report.
        specification : str or object
            The specification the run was controlled to; a symbolic
            binding ('@basis:Specification') is kept as given, so a
            template carries it.
        measured : str or object
            The run's PSD, likewise.
        document : str
            The governing document.
        composite_bands : sequence
            The control band: the one channel's, or the composite's
            under a multi-point strategy; one band per frequency range.
        revision, clause : str, optional
            The document's revision, and the tolerance clause as the
            plan copied it.
        strategy : str, default 'single'
            'single', or a multi-point composite: 'average', 'weighted',
            'maximum' or 'minimum'.
        channels : sequence of str, optional
            The control channels by response DOF; by default the
            channel table's Control flags, else the records that pair
            with the specification.
        weights : sequence of float, optional
            One per channel, under 'weighted' only.
        individual_bands : sequence, optional
            Each control channel's band, under a multi-point strategy.
        grms_percent : float, optional
            The overall rms tolerance, plus or minus, percent.
        duration : float, optional
            The nominal duration at level, seconds.
        duration_tolerance : (float, float), optional
            Its tolerance below and above, percent.
        min_dof : float, optional
            The fewest degrees of freedom the control may have.
        max_line_spacing : float, optional
            The widest line spacing the control may have, Hz.
        cross_axis : sequence, optional
            The cross-axis limits, each (low, high, percent).
        cross_axis_channels : mapping, optional
            Each cross-axis channel's response DOF, to the in-axis
            control channel it is read against as a percentage.
        limit_channels : sequence, optional
            The response channels held under a limit profile, each
            (channel, profile, notches): the name of the object holding
            its profile ('' for the specification's own record at the
            channel) and the notches the plan names for it, each
            (low, high) Hz.
        rule : str, default 'any_line'
            The decision rule: 'any_line' or 'combined'.
        combine : int, default 1
            How many adjacent lines are combined under 'combined'.
        sources : mapping, optional
            Where each number came from, by field: (origin, owner), the
            origin 'laboratory', 'customer' or 'derived'.
        uncertainty : mapping, optional
            Each control channel's measurement uncertainty, by response
            DOF: a list of contributions, each (name, percent, coverage,
            source), an expanded uncertainty in percent on the
            acceleration with its coverage factor (2 when left out),
            drawn against one third of the tolerance.
        duration_run : float, optional
            How long the run was at level, seconds: the controller's
            counter, which the duration row is judged on.
        caption : str, optional
            The result table's caption.

        Returns
        -------
        int
            The block's index in the report.

        Raises
        ------
        ValueError
            For a requirement `TestRequirement` refuses, or a run it
            cannot be read against at all (`core.requirement.evaluate`
            says why). Nothing is changed.
        TypeError
            When `name` is not a report, or the specification or the run
            is not of its kind.
        """
        from .core.report import resolve_binding
        from .core.requirement import TestRequirement, evaluate
        from .report.requirement import add, channel_table

        report = self._report(name)
        bound = []
        for given in (specification, measured):
            if isinstance(given, str) and given.startswith('@'):
                # a symbolic binding is kept as given, so a template
                # carries it; it must resolve here
                held = resolve_binding(given, self, self.object_groups)
                if held not in self:
                    raise ValueError(f'{given!r} names nothing in this '
                                     'project')
                bound.append((given, held))
            else:
                held = self.name_of(given)
                bound.append((held, held))
        (specification_name, spec_held), (measured_name, run_held) = bound
        requirement = TestRequirement(
            document, tuple(composite_bands), revision=revision,
            clause=clause, strategy=strategy, channels=tuple(channels),
            weights=None if weights is None else tuple(weights),
            individual_bands=tuple(individual_bands),
            grms_percent=grms_percent, duration=duration,
            duration_tolerance=(None if duration_tolerance is None
                                else tuple(duration_tolerance)),
            min_dof=min_dof, max_line_spacing=max_line_spacing,
            cross_axis=tuple(cross_axis),
            cross_axis_channels=dict(cross_axis_channels or {}),
            limit_channels=tuple(limit_channels), rule=rule, combine=combine,
            sources=dict(sources or {}), uncertainty=dict(uncertainty or {}))
        evaluate(requirement, self[spec_held], self[run_held],
                 table=channel_table(self), duration_run=duration_run,
                 profiles={c.profile: self[resolve_binding(
                     c.profile, self, self.object_groups)]
                     for c in requirement.limit_channels
                     if resolve_binding(c.profile, self,
                                        self.object_groups) in self})
        return add(report, requirement, source=specification_name,
                   measured=measured_name, duration_run=duration_run,
                   caption=caption)

    def report_test_requirements(self, name: str, specification: Any, *,
                                 replace: bool = False, **entries: Any) -> int:
        """Enter what a laboratory needs to run a specification, besides its
        levels, in the report `name`, and return the block's index.

        The page is headed Test Requirements and has a line for every entry.
        One nobody made prints as NOT SPECIFIED, and the page counts them.
        What follows from the specification is worked out each time the page
        is drawn: the overall level, the time its derivation set, and the
        force, acceleration, velocity and displacement asked of the shaker,
        a random test's at 3 sigma.

        Parameters
        ----------
        name : str
            The report. The page is added after what it has of the
            specification, or changed where it has the page.
        specification : str or object
            The specification, issued or not.
        replace : bool, default False
            Whether the entries given are all there are. Without it, one not
            given stays as it is.
        **entries
            Words: `article`, `mounting`, `axis`, `fixture`, `powered`,
            `control_points`, `control_method`, `response_points`,
            `response_limit`, `overall_tolerance`, `time_tolerance`,
            `line_spacing`, `averaging`, `peak_clipping`, `survey`,
            `step_up`, `functional_check` and `pass_criteria`; an empty one
            is taken out. Numbers: `moving_mass`, kg, everything the shaker
            accelerates, and `time_on_test`, s, for a specification whose
            derivation sets none; None is taken out.

        Returns
        -------
        int
            The index of the page's block in the report.

        Raises
        ------
        ValueError
            For an entry the page does not have, a number that is not above
            zero, and a time beside another the derivation set.
        TypeError
            For an object that is no specification.
        """
        from .report.derivation import SPECIFICATIONS
        from .report.lab_pages import put

        report, held = self._report(name), self.name_of(specification)
        if not isinstance(self[held], SPECIFICATIONS):
            raise TypeError(f'{held!r} is not a specification')
        return put(report, held, entries, self, replace)

    def index_file(self, path: str | os.PathLike, holds: str | None = None,
                   *, role: str = 'referenced', objects: Sequence[str] = (),
                   source: str = 'author',
                   progress: Any | None = None) -> IndexEntry:
        """Add a file to the project's data index (the report editor's
        Insert, Attached File).

        The data index lists every file the project rests on, by name,
        what it holds, format, size and SHA-256, and the report feature
        `data_index` prints it in the report's record. A file imported
        into the project is indexed by the import; this adds any other
        file: a document that goes with the report (the settings list,
        the log, the as-run procedure, the flash report), or a data
        file kept in the archive that was not imported. Another source
        of files adds its entries through this verb as well, naming
        itself in `source`, so the project keeps one index.

        Parameters
        ----------
        path : str or os.PathLike
            The file. It is hashed now.
        holds : str, optional
            What the file is or holds, in words ("settings list", "log,
            Day 1 and Day 2"). Taken from `objects` when omitted.
        role : str, default 'referenced'
            'attached' for a document sent with the report, or
            'referenced' for a file named in it and kept in the archive.
            An attached text file of up to 64 KiB is kept whole, so the
            report can print it; a CSV prints as a table.
        objects : sequence of str, optional
            The project objects read from the file, by name.
        source : str, default 'author'
            What added the entry, as the index records it.
        progress : callable, optional
            Called as ``progress(bytes read, bytes in the file)`` while
            the file is hashed.

        Returns
        -------
        IndexEntry
            The file's entry. The same file indexed again with the same
            checksum is the same entry.

        Raises
        ------
        ValueError
            When neither `holds` nor `objects` says what the file holds,
            for an unknown role, or for an object not in the project.
            Nothing is changed.
        FileNotFoundError, IsADirectoryError
            When `path` is not a file.
        """
        from .io import format_of

        names = [self.name_of(name) for name in objects]
        if holds is None:
            holds = holds_of_names(self, names)
        local = os.path.expanduser(str(path))
        return self.data_index.add(local, holds, format=format_of(local),
                                   role=role, source=source, objects=names,
                                   progress=progress)

    def index_run_log_files(self, run_log: str | None = None, *,
                            search: Sequence[str | os.PathLike] = (),
                            progress: Any | None = None) -> list[str]:
        """Add the files a run log extract names to the project's data
        index, each checked against the SHA-256 the log records.

        Each file is looked for by its name in each folder of `search`,
        then beside the log, then beside the project's own file. Found,
        it is hashed; when its SHA-256 is the one the log
        records it is indexed through the index's own entry point
        (`DataIndex.add`, source 'run log'), saying which entry named
        it. A file found but not the one the log records, and a file
        not found, are not indexed, and each has a line saying so. The
        log itself is never indexed: its checksum changes with every
        entry, and the test's head hash, which the report's data index
        prints beside the extract, stands for it.

        Parameters
        ----------
        run_log : str, optional
            The run log extract; the project's one extract when
            omitted.
        search : sequence of str, optional
            Folders to look in first, for example the archive copy.
        progress : callable, optional
            Called as ``progress(bytes read, bytes in the file)`` while
            each file is hashed.

        Returns
        -------
        list of str
            One line per file the log names, in the order first named:
            'run11.nc4: indexed', or why it was not; or one line saying
            the log names no file.

        Raises
        ------
        ValueError
            When the project holds no run log extract, or holds several
            and `run_log` does not name one.
        TypeError
            When `run_log` is not a run log extract.
        """
        from .io import format_of

        _held, extract = self._one_run_log(run_log)
        log = os.path.normcase(os.path.abspath(extract.path))
        folders = [os.path.expanduser(str(folder)) for folder in search]
        folders.append(os.path.dirname(extract.path))
        if self.file:
            folders.append(os.path.dirname(self.file))
        rows = extract.files()
        if not rows:
            return [(f'The run log names no file in test {extract.test} by '
                     f'entry #{extract.upto}; nothing is indexed.')]
        lines: list[str] = []
        seen: set[tuple[str, str]] = set()
        for row in rows:
            ref = row.file
            if (ref.name, ref.sha256) in seen:
                continue
            seen.add((ref.name, ref.sha256))
            where = next((os.path.join(folder, ref.name) for folder in folders
                          if os.path.isfile(os.path.join(folder, ref.name))),
                         None)
            if where is not None and os.path.normcase(
                    os.path.abspath(where)) == log:
                lines.append(f"{ref.name}: the run log itself, whose checksum "
                             "changes with every entry; the test's head hash "
                             'stands for it, so it is not indexed.')
                continue
            if where is None:
                lines.append(f'{ref.name}: not found (looked in '
                             f'{", ".join(folders)}); not indexed.')
                continue
            # the checksum decides: the same SHA-256 is the same bytes, so
            # the size the log may record adds nothing to it
            size, sha = digest_file(where, progress)
            if sha != ref.sha256:
                lines.append(f'{ref.name}: found at {where}, but it is not the '
                             'file the run log records (its checksum '
                             'differs); not indexed.')
                continue
            title = f' {extract.log_title!r}' if extract.log_title else ''
            self.data_index.add(
                where, f'named in the run log{title}, test {extract.test}, '
                f'entry #{row.entry.id} ({row.entry.label})',
                format=format_of(where), source='run log',
                checksum=(size, sha))
            lines.append(f'{ref.name}: indexed.')
        return lines

    def unindex_file(self, name: str) -> IndexEntry:
        """Take a file out of the data index (the report editor's
        Insert, Detach File).

        For a document added by mistake, or one that no longer goes
        with the report. A file imported into the project leaves the
        index on its own when the last object read from it is removed.

        Parameters
        ----------
        name : str
            The file's name as the index prints it, or its path when
            two entries share a name.

        Returns
        -------
        IndexEntry
            The entry taken out.

        Raises
        ------
        ValueError
            When no entry, or more than one, has that name. Nothing is
            changed.
        """
        return self.data_index.remove(name)

    def verify_data_index(self, search: Sequence[str | os.PathLike] = (),
                          progress: Any | None = None) -> list[str]:
        """Hash every file in the data index again and record whether
        it matches (what Export does when the report prints the index).

        A file is looked for where it was indexed, then by its name in
        each folder of `search`, then beside the project's own file. It
        matches when its size and SHA-256 are the ones indexed; it has
        changed when they are not; it is not found when it is nowhere.
        The result is kept with each entry and printed in the report.
        The project's own file, when it has one, is hashed too, and the
        report states it.

        Parameters
        ----------
        search : sequence of str, optional
            Folders to look in for files that are not where they were
            indexed, for example the archive copy.
        progress : callable, optional
            Called as ``progress(bytes read, bytes to read)`` across the
            whole index.

        Returns
        -------
        list of str
            One line per file, in the index's order: its name and what
            the check found, such as 'run11.nc4: matches'. Empty when the
            index is empty.
        """
        folders = [os.path.expanduser(str(folder)) for folder in search]
        if self.file:
            folders.append(os.path.dirname(self.file))
        entries = self.data_index.verify(folders, progress)
        self.data_index.project_file = None
        if self.file and os.path.isfile(self.file):
            size, sha = digest_file(self.file)
            self.data_index.project_file = (
                os.path.basename(self.file), size, sha, entries[0].checked
                if entries else _index_now())
        return [f'{entry.name}: {entry.status}' for entry in entries]

    # ---- the run log --------------------------------------------------------

    def attach_run_log(self, path: str | os.PathLike, test: int | None = None,
                       upto: int | None = None, *,
                       name: str | None = None) -> str:
        """Bring one test of a run log into the project, frozen at a stated
        entry, as a run log extract (`core.run_log_extract`).

        The extract holds the test's entries as they stood at entry
        `upto` (corrected), with the test's head hash, and reads them as
        the run log model does: its runs, interruptions, credited
        duration, findings, files and chronology. A report drawing on it
        never changes because the log grew; the extract says when the
        log holds newer entries (`RunLogExtract.status`), and
        `refresh_run_log` takes them, as a step of its own. The log's
        path is saved relative to the project file when the log is in
        the project file's folder or one beneath it, and absolute
        otherwise.

        Parameters
        ----------
        path : str or os.PathLike
            The run log (`.hflog`, or an older `.vdlog`).
        test : int, optional
            The test, by number; may be left out when the log holds one.
        upto : int, optional
            The id of the last entry to take; the log's last entry when
            omitted.
        name : str, optional
            What to call the extract; 'Run Log, Test N' when omitted.

        Returns
        -------
        str
            The name the extract was added under.

        Raises
        ------
        FileNotFoundError
            When there is no file at `path`.
        RunLogError
            A `ValueError`: when the file is not a run log, holds no test
            `test` (or no entry `upto`), cannot read an entry before the
            cut, or a chain the extract rests on does not verify, the
            message naming the chain, entry and line. Nothing is
            changed.
        """
        from .core.run_log_extract import take

        extract = take(path, test, upto)
        return self.add(name or f'Run Log, Test {extract.test}', extract)

    def detach_run_log(self, name: Any) -> RunLogExtract:
        """Take a run log extract out of the project, and return it.

        Attaching the same log with the same test and entry
        (`attach_run_log(path, test=..., upto=...)`) brings back the same
        entries, since a log is only ever added to.

        Parameters
        ----------
        name : str or RunLogExtract
            The extract.

        Returns
        -------
        RunLogExtract
            The extract taken out.

        Raises
        ------
        TypeError
            When `name` is not a run log extract. Nothing is changed.
        """
        name = self.name_of(name)
        extract = self._run_log_extract(name)
        self.remove(name)
        return extract

    def refresh_run_log(self, name: Any, upto: int | None = None
                        ) -> RunLogExtract:
        """Take a run log extract again from its log, to its newest entry
        or to entry `upto`: the one way an extract changes, and never on
        its own.

        Refused when the log at the extract's path is another log, or no
        longer holds the entries the extract was taken from (cut short or
        changed since): attach it again to take it as it is now. Giving
        the `upto` the extract had before takes back its entries.

        Parameters
        ----------
        name : str or RunLogExtract
            The extract.
        upto : int, optional
            The id of the last entry to take; the log's last entry when
            omitted.

        Returns
        -------
        RunLogExtract
            The new extract, under the same name.

        Raises
        ------
        TypeError
            When `name` is not a run log extract.
        FileNotFoundError
            When the log is not at the extract's path.
        RunLogError
            A `ValueError`: when the log is another log, has changed
            under the extract, or is refused as `attach_run_log` refuses
            it. Nothing is changed.
        """
        from .core.run_log import RunLogError
        from .core.run_log_extract import take

        name = self.name_of(name)
        extract = self._run_log_extract(name)
        fresh = take(extract.path, extract.test, upto)
        if fresh.log_id != extract.log_id:
            raise RunLogError(f'{extract.path} is another run log now (its id '
                              "is not the extract's); attach it to bring it "
                              'in as an extract of its own')
        found = extract.status()
        if found.state == 'changed':
            raise RunLogError(f'{found.message}. Attach it again to take it '
                              'as it is now.')
        self[name] = fresh
        return fresh

    def _one_run_log(self, name: Any = None) -> tuple[str, RunLogExtract]:
        """The run log extract a report feature draws on: `name`'s, or the
        project's one extract when `name` is None. `ValueError` when
        there is none, or several and none is named; `TypeError` when
        `name` is not a run log extract."""
        from .core.run_log_extract import held

        if name is not None:
            name = self.name_of(name)
            return name, self._run_log_extract(name)
        extracts = held(self)
        if not extracts:
            raise ValueError('the project holds no run log extract; bring one '
                             'in with attach_run_log')
        if len(extracts) > 1:
            names = ', '.join(repr(found) for found, _extract in extracts)
            raise ValueError(f'the project holds {len(extracts)} run log '
                             f'extracts ({names}); name the one to draw on')
        return extracts[0]

    def _run_log_extract(self, name: str) -> RunLogExtract:
        """The run log extract called `name`; `TypeError` for anything
        else."""
        held = self[name]
        if not isinstance(held, RunLogExtract):
            raise TypeError(f'{name!r} is a {type(held).__name__}, not a run '
                            'log extract')
        return held

    def report_identity(self, name: str, *, by: Any = None, **fields: Any) -> None:
        """Enter a report's identification (the report editor's Identity
        and Issue fields).

        With the report feature `report_identity` on, every printed page
        carries the laboratory, the report number and revision, the
        title and page n of N, and the first page the identification
        block. Every field is the author's: the program never writes a
        number, a date or a name of its own, and a field left blank
        shows as not entered.

        Parameters
        ----------
        name : str
            The report.
        by : str or dict, optional
            Who enters them, as `report_finding` takes it; kept for each
            person named in 'authorized', and printed. Omitted, the page
            says it is not recorded.
        **fields
            Any of 'number', 'revision', 'laboratory', 'address',
            'location', 'customer', 'contact', 'received', 'tested',
            'issued' (the dates as the lab writes them) and
            'distribution', each a str ('' clears it); 'authorized',
            the people authorizing the report, a list of names or one
            per line ("name, role"), printed each with a blank line for
            the signature; and 'full_only', whether the first page says
            the report is not reproduced except in full (True unless
            turned off).

        Returns
        -------
        None

        Raises
        ------
        ValueError
            For an unknown field, the status or issue record (changed
            only by issuing and amending), or the number or revision of
            a report already issued. Nothing is changed.
        TypeError
            When `name` is not a report, or a value is of the wrong
            type.
        """
        from .report.identity import identify

        identify(self._report(name), by, **fields)

    def amend_report(self, name: str, changes: Sequence[Mapping[str, str]],
                     *, revision: str, number: str | None = None,
                     by: Any = None) -> None:
        """Make an issued report an amendment, to be issued in its turn
        (`report.issue`).

        The amendment carries its own revision (and, if given, its own
        number), refers to the revision it amends by number, revision
        and date of issue, and prints a table of what it changes. It
        ends "End of amendment.". The original's record is kept.

        Parameters
        ----------
        name : str
            The report.
        changes : sequence of mapping
            Each change: 'where' (page or section), 'was' (what it
            said), 'now' (what it says) and, where appropriate,
            'reason'.
        revision : str
            The amendment's revision, entered by the author.
        number : str, optional
            The amendment's own report number; the original's when left
            out.
        by : str or dict, optional
            Who makes it, as `report_finding` takes it, printed with the
            amendment. Omitted, the page says it is not recorded.

        Returns
        -------
        None

        Raises
        ------
        ValueError
            When the report has not been issued, a change lacks where,
            was or now, there are no changes, or the number and revision
            were already issued. Nothing is changed.
        TypeError
            When `name` is not a report, or a value is of the wrong
            type.
        """
        from .report.identity import amend

        amend(self._report(name), changes, revision=revision, number=number, by=by)

    def _verify_index_for(self, name: str) -> None:
        """With the report feature `data_index` on report `name`, hash
        every indexed file again (`verify_data_index`), so what is
        written states what the check found today, not at the last
        check; nothing is read with the feature off."""
        from .report.features import enabled

        if 'data_index' in enabled(self._report(name)):
            self.verify_data_index()

    def _report_page(self, name: str, unit_system: Any = None) -> str:
        """The report as it leaves the project: the one document issued,
        printed and exported. Light whatever the reader's own theme, as
        paper is."""
        from .report import render_html

        return render_html(self._report(name), self, unit_system,
                           object_groups=self.object_groups, theme='light')

    def _viewer_export(self, name: str, unit_system: Any = None, not_current: bool = False,
                       path: str = '') -> str:
        """The report as it is exported, printed and issued: the shell's
        own page (`report.viewer.viewer_html`), light as paper is, for the
        reader to switch. Refused when the report was issued and has changed
        since (`report.identity.guard`). With `not_current` its title and the marking on every
        page say that what it draws was made from steps that have changed. One of a specification
        that is superseded, or whose inputs changed, says so on every page
        (`report.standing.marked`). Written to `path`, it
        names the table files that go beside it (`report.points_file`)."""
        from .report import points_file
        from .report.identity import guard
        from .report.standing import marked
        from .report.viewer import viewer_html

        report = self._report(name)
        if not_current:
            report = copy.copy(report)
            report.title = f'{report.title} ({origins_of.NOT_CURRENT})'
            report.marking = '; '.join(filter(None, (origins_of.NOT_CURRENT, report.marking)))
            report.marking_color = 'red'
        page = viewer_html(report, self, unit_system, object_groups=self.object_groups,
                           theme='light')
        try:
            guard(report, page)
        except ValueError:
            # an issue recorded from the core's own page, before reports were
            # the shell's page, is checked against that page
            guard(report, self._report_page(name, unit_system))
        # that it is superseded, and the names of the files, are of this page and not the report's,
        # which is checked without them
        written = marked(points_file.named(report, path) if path else report, self)
        return page if written is report else viewer_html(
            written, self, unit_system, object_groups=self.object_groups, theme='light')

    def run_identity(self, name: str) -> Any:
        """Which run of the test a time history is, as a report reads it.

        The axis, run, level against full and start the history carries
        (read from its file's name on import, or entered with
        `set_run_identity`), and the level the comparison with its
        specification detects when nothing else gives one. A field read
        two ways is not read, and `refused` says why, naming the
        record.

        Parameters
        ----------
        name : str
            A time history, or an object computed from one (which
            answers with that run's identity).

        Returns
        -------
        RunIdentity
            `axis`, `run`, `level_db`, `start` and `comment`; `sources`,
            where each came from; `refused`, what was not read and why.

        Raises
        ------
        ValueError
            When `name` is not in the project.
        TypeError
            When `name` is not a time history and comes from none.
        """
        from .report.runs import identity

        return identity(self, self.name_of(name), self.object_groups)

    def set_run_identity(self, name: str, *, axis: str | None = None,
                         run: str | int | None = None,
                         level_db: float | str | None = None,
                         start: Any = None,
                         comment: str | None = None) -> Any:
        """Enter which run of the test a time history is.

        An entered field stands over what the file's name or the
        comparison gave. A field left out (None) is unchanged; an empty
        string clears it, back to what the record shows. The identity
        is saved with the history in the project file.

        Parameters
        ----------
        name : str
            The time history: one imported, not one computed from
            another (that is part of the run it came from).
        axis : str, optional
            The test axis, 'X', 'Y', 'Z' or a lab's own name.
        run : str or int, optional
            The run's identifier.
        level_db : float, optional
            The level against full, in decibels: 0 for full level.
        start : str, datetime or date, optional
            When the run started, ISO 8601 text such as
            '2026-10-11T11:11:05'.
        comment : str, optional
            A free note on the run.

        Returns
        -------
        RunIdentity
            What the history carries afterwards.

        Raises
        ------
        ValueError
            For a history computed from another, a level that is not a
            finite number, a start that is not a date, or an axis or
            run on more than one line; the message names the record.
            Nothing is changed.
        TypeError
            For an object that is not a time history, or a value of the
            wrong type.
        """
        from .report.runs import set_identity

        given = {key: value for key, value in (
            ('axis', axis), ('run', run), ('level_db', level_db),
            ('start', start), ('comment', comment)) if value is not None}
        return set_identity(self, self.name_of(name), **given)

    def report_chronology(self, name: str, *, window_s: float = 0.5,
                          drop_db: float = 6.0, min_s: float = 1.0,
                          progress: Callable[[int, int], None] | None = None
                          ) -> str:
        """Draft the chronology of the project's runs and offer it to a
        report's Chronology section (the editor's Draft from the Runs).

        Each run in the order it was run, with its axis, level, start,
        the time its record was at level and the interruptions found in
        it, as a Markdown table, then how they were read. The chronology
        is the author's: the draft is offered beside the section, marked
        as drafted on the editing page, and the section stays owed until
        the author accepts it (`accept_chronology`) or writes the
        section (`report_section`). The outcome of each run and the
        cause of each interruption are left for the author.

        With a run log brought into the project (`attach_run_log`), the
        draft also carries what the log records: each run's outcome,
        matched by run number and axis, the cause of each interruption
        where the record and the log count the same, and under the table
        the log's interruptions with their cause, path and restart and
        the time credited on each axis, with which log, test and entry
        they come from. A project with an extract and no time history is
        offered the log's own chronology. Without an extract, the draft
        is the records' alone.

        Parameters
        ----------
        name : str
            The report, with the report feature `run_sections` on.
        window_s : float, default 0.5
            The running-RMS window, in seconds.
        drop_db : float, default 6.0
            How far below the run's level an interruption reaches.
        min_s : float, default 1.0
            How long an interruption lasts at least, in seconds.
        progress : callable, optional
            Called with (runs read, runs) as each record is read.

        Returns
        -------
        str
            The draft offered, in the report's Markdown.

        Raises
        ------
        ValueError
            When the report does not have `run_sections` enabled, the
            project holds no time history (and no run log extract with a
            run), the order of the runs cannot be read (the records with
            neither a start nor a run number are named), or a setting is
            not one the reading can use.
        TypeError
            When `name` is not a report.
        """
        from .core.run_log_extract import DRAFTED as FROM_LOG
        from .core.run_log_extract import held
        from .report.features import enabled
        from .report.runs import (
            DRAFTED,
            DRAFTED_WITH_LOG,
            FEATURE,
            chronology,
            draft,
            histories,
            offer,
        )

        report = self._report(name)
        if FEATURE not in enabled(report):
            raise ValueError(f'report {report.title!r} does not have Runs and '
                             'chronology enabled')
        logs = held(self)
        if logs and not histories(self):
            # a lab that analyzes elsewhere still gets the log's own
            # chronology; the records' reading has nothing to read
            drafts = [extract.draft_chronology() for _name, extract in logs]
            if not any(drafts):
                said = ' '.join(note for found in drafts
                                for note in found.notes)
                raise ValueError(f'the project holds no time history, and no '
                                 f'run log extract holds a run: {said}')
            text = '\n\n'.join(found.text for found in drafts if found)
            offer(report, text, [name for name, _extract in logs], FROM_LOG)
            return text
        found = chronology(self, self.object_groups, window_s, drop_db,
                           min_s, progress)
        text = draft(found)
        offer(report, text, found.logs,
              DRAFTED_WITH_LOG if found.logs else DRAFTED)
        return text

    def accept_chronology(self, name: str, text: str | None = None, *,
                          by: Any = None) -> None:
        """Accept the drafted chronology as a report's Chronology section,
        as it was drafted or as the author edited it.

        Parameters
        ----------
        name : str
            The report.
        text : str, optional
            The draft as the author edited it; the draft on offer when
            omitted.
        by : str or dict, optional
            Who does it: 'person', 'agent', or a dict of `by` with
            `name`, an agent's `level`, and `at`, an ISO 8601 time (now
            when omitted). It is kept with the section. Omitted,
            nobody is recorded, and the report says so.

        Returns
        -------
        None

        Raises
        ------
        ValueError
            When no draft is on offer and no `text` is given.
        TypeError
            When `name` is not a report, or `text` is not a string.
        """
        from .report.identity import act_on_issued
        from .report.runs import accept

        report = self._report(name)
        accept(report, text, by)
        act_on_issued(report, 'Chronology accepted', by)

    def report_runs(self, name: str) -> list[str]:
        """Repeat a report's Results for every run (the editor's Results
        for Every Run).

        The report's generated Results sections drawn from its first
        run are added again for each run it does not draw on yet, each
        figure bound by name to the object computed from that run the
        same way, its caption naming the run. A section whose figure
        has nothing computed from a run is not added for that run, and
        the line for the run says what to compute. A second call adds
        nothing for a run already drawn on.

        Parameters
        ----------
        name : str
            The report, with the report feature `run_sections` on.

        Returns
        -------
        list of str
            A line per run: the figures added, and what was not added
            and why.

        Raises
        ------
        ValueError
            When the report does not have `run_sections` enabled, or
            draws on no run.
        TypeError
            When `name` is not a report.
        """
        from .report.features import enabled
        from .report.runs import FEATURE, repeat

        report = self._report(name)
        if FEATURE not in enabled(report):
            raise ValueError(f'report {report.title!r} does not have Runs and '
                             'chronology enabled')
        return repeat(report, self, self.object_groups)

    def _report(self, name: str) -> Report:
        """The report called `name`; `TypeError` for anything else."""
        name = self.name_of(name)
        report = self[name]
        if not isinstance(report, Report):
            raise TypeError(f'{name!r} is a {type(report).__name__}, not a '
                            'report')
        return report

    def work_up(self, project_type: str | None = None) -> list[str]:
        """Compute every missing object a kind of test expects from what
        is loaded, with the report last (Work Up, in that kind's module).

        The empty slots are filled in their own order, each from the
        objects already there, the way the workflow guide makes them:
        PSDs from the time data, octave bands from the PSDs and the
        specification, and the coherence from the time data; the FRFs, a
        fitted shape set and the matched modes for a modal test; the
        levels for a sine sweep; the filtered record, its SRS and the
        integrated motion for a shock; the two streams' PSDs on shared
        frames and the H1 FRFs for a system identification; and then
        the type's report. A slot the loaded data cannot fill (a
        geometry, the photographs, a specification) is left gray. A
        computation the data refuses (no drive channel for a coherence)
        is skipped, with its reason in `last_work_up_skipped`, and the
        rest still run. Nothing already present is made again, so calling
        this twice adds nothing the second time; but an object already
        present that is out of date (its source's settings or values
        changed since it was made, `stale`) is recomputed first, and its
        name is in `last_work_up_refreshed`.

        It is journaled as one line, `project.work_up()`, the way
        `merge` is. The verbs it calls are the ones the guide describes,
        and a script that wants them one at a time can call them.

        Parameters
        ----------
        project_type : str, optional
            The kind of test, one of `core.report.PROJECT_TYPES`, which
            becomes the project's type. Defaults to the type it has.

        Returns
        -------
        list of str
            The names added, in the order made; empty when the
            skeleton was already full.

        Raises
        ------
        ValueError
            When the project has no type, so there are no slots to
            fill.
        """
        # Work Up, by module (Brandon, 2026-09-30 and 2026-11-06).
        from .core.data import Psd, Specification, TransientSpecification
        from .core.report import (
            PROJECT_TEMPLATES,
            TEMPLATE_BUILDERS,
            project_expectations,
        )
        from .core.shapes import ShapeSet

        project_type = self.project_type = project_type or self.project_type
        if not project_type:
            raise ValueError('the project has no type, so there is nothing '
                             'to work up: name the kind of test')
        added: list[str] = []
        self.last_work_up_skipped = []
        # what is already here is brought up to date first: PSDs made
        # before the averaging or the scale was changed were left as they
        # were, and the report read them while it named the new frames
        # (Brandon, 2026-11-18)
        self.last_work_up_refreshed = self.refresh_stale()

        def make(verb, *args, **kwargs):
            names = verb(*args, **kwargs)
            names = names if isinstance(names, list) else [names]
            added.extend(names)
            return names

        def on(side, cls):
            sides = self.sides()
            pool = sides.get(side, []) if 'Basis' in sides else self.names
            return [name for name in pool if isinstance(self[name], cls)]

        def source_of(name):
            return self.provenance.get(name, {}).get('source')

        def verb_of(name):
            return self.provenance.get(name, {}).get('verb')

        def derived(name, verb):
            return next((other for other in self.names
                         if verb_of(other) == verb
                         and source_of(other) == name), None)

        def recorded(side):
            # the imported record, ahead of anything derived from one
            histories = on(side, TimeHistory)
            histories = [name for name in histories
                         if not isinstance(self[name], TransientSpecification)]
            return next((name for name in histories
                         if verb_of(name) is None), None) or (
                histories[0] if histories else None)

        def filtered(side):
            record = recorded(side)
            if record is None:
                return None
            done = derived(record, 'filter_data')
            return done or make(self.filter_data, record)[0]

        def playings(record, side):
            # a run against a reference is read a playing to a frame, so
            # that the two PSDs share their lines: one window over six
            # playings put the same power on lines six times closer and
            # read 7.8 dB over the reference at its peak
            from .core.replication import averaging_for

            target = next(iter(on(side, TransientSpecification)), None)
            if target is not None and self[record].averaging is None:
                self[record].averaging = averaging_for(self[record], self[target])

        def settled(record):
            # the FRFs and the coherence adopt the suggested averaging,
            # so PSDs made ahead of them on no averaging were one window
            # over the whole record, and stale as soon as they were made.
            # A random run's frames also go to its steady stretch when
            # nobody chose where they start: a run folder's setup names
            # the recipe and a count from the record's beginning, and
            # that came through to the report undetected (Brandon,
            # 2026-11-18). A burst record has no steady stretch to find.
            if self.transformed_from(record) is not None:
                # framed as its recording is, never on its own
                self._borrow_averaging(record)
                return
            own = self[record].averaging
            random = project_type in ('Random Vibration', 'Random and Sine')
            if own is None or (random and not own.start_set):
                with contextlib.suppress(ValueError):
                    self[record].averaging = self[record].suggest_averaging()
            self.follow_averaging(record)

        for slot in project_expectations(project_type):
            _label, _cls, icon, ordinal, _optional, side = slot
            # a report from another kind of test does not fill this one's:
            # the branch below goes by which are here, by title
            if icon != 'Report' and slot not in self.missing():
                continue
            side = side or 'Basis'
            try:
                if icon == 'Psd':
                    if project_type == 'System ID':
                        noise, driven = _quiet_and_driven(self)
                        # the excitation's frames are the detected ones,
                        # as `compute_frfs` adopts them, and the ambient
                        # borrows them on purpose: the ratio the report
                        # reads is only defined on lines both hold
                        if self[driven].averaging is None:
                            self[driven].averaging = \
                                self[driven].suggest_averaging()
                        if derived(driven, 'compute_psds') is None:
                            make(self.compute_psds, driven)
                        if noise and derived(noise, 'compute_psds') is None:
                            self[noise].averaging = self[driven].averaging
                            make(self.compute_psds, noise)
                        continue
                    record = recorded(side)
                    if record is not None:
                        if project_type == 'Transient':
                            playings(record, side)
                        else:
                            settled(record)
                        make(self.compute_psds, record)
                        # a transformed loop's specification is over its
                        # rows, so their PSDs are what it is read against
                        for rows in self.names:
                            if (self.transformed_from(rows) == record
                                    and derived(rows, 'compute_psds') is None):
                                make(self.compute_psds, rows)
                elif icon == 'Specification':
                    # a transient's target is a recording too, and its
                    # spectrum is the requirement the run is read against
                    target = next((name for name in on(side, TransientSpecification)
                                   if derived(name, 'compute_psds') is None),
                                  None)
                    if target is not None:
                        make(self.compute_psds, target)
                elif icon == 'OctavePsd':
                    plain = [name for name in on(side, Psd)
                             if not isinstance(self[name], Specification)
                             and not is_banded(self[name])]
                    if plain:
                        make(self.compute_octave, plain[0])
                elif icon == 'OctaveSpecification':
                    plain = [name for name in on(side, Specification)
                             if not is_banded(self[name])]
                    if plain:
                        make(self.compute_octave, plain[0])
                elif icon == 'MultipleCoherence':
                    record = (_quiet_and_driven(self)[1]
                              if project_type == 'System ID'
                              else recorded(side))
                    if record is not None:
                        make(self.compute_multiple_coherence, record)
                elif icon == 'Frf':
                    record = (_quiet_and_driven(self)[1]
                              if project_type == 'System ID'
                              else recorded(side))
                    if record is not None:
                        # H1 for a system identification: the excitation
                        # is known and what noise there is sits on the
                        # response
                        make(self.compute_frfs, record,
                             *(['H1'] if project_type == 'System ID' else []))
                elif icon == 'ShapeSet' and side == 'Basis':
                    frfs = on(side, Frf)
                    if frfs:
                        make(self.fit_modes, frfs[0])
                elif icon == 'MatchedModes':
                    from .core.report import OTHER_SIDE
                    ours, theirs = on('Basis', ShapeSet), on(OTHER_SIDE, ShapeSet)
                    if ours and theirs and ours[0] != theirs[0]:
                        make(self.match_modes, ours[0], theirs[0])
                elif icon == 'SineLevelSet':
                    record = recorded(side)
                    if record is not None:
                        make(self.extract_sine, record)
                elif icon == 'Srs':
                    # the recommended order: the SRS is read from the
                    # filtered record, so the filtering comes first even
                    # though its slot is listed after
                    record = filtered(side) if project_type == 'Shock' \
                        else recorded(side)
                    if record is not None:
                        make(self.compute_srs, record)
                elif (icon == 'TimeHistory' and ordinal > 1
                      and project_type == 'Shock'):
                    # the shock's motion chain: filtered, then velocity,
                    # then displacement, each from the one before
                    chain = filtered(side)
                    for _step in range(ordinal - 2):
                        if chain is None:
                            break
                        chain = derived(chain, 'integrate') or \
                            make(self.integrate, chain)[0]
                elif icon == 'Report':
                    # the type's reports in order, each made once: chosen
                    # by which are already here, not by the slot's number,
                    # so a random-and-sine project holding its sine report
                    # gets the random one, not a second sine (2026-10-05,
                    # two reports for that type). A report's recipe says
                    # which template made it; one from a file older than
                    # that goes by its title
                    reports = [name for name in self.names
                               if isinstance(self[name], Report)]
                    built = {(self.provenance.get(name) or {}).get('params', {}).get('template')
                             for name in reports}
                    titles = {self[name].title for name in reports}
                    wanted = next(
                        (template for template
                         in PROJECT_TEMPLATES[project_type]
                         if template not in built
                         and TEMPLATE_BUILDERS[template]({}, object_groups=[]).title
                         not in titles), None)
                    if wanted is not None:
                        make(self.generate_report, wanted)
            except ValueError as error:
                # what the data refuses (a coherence with no drive
                # channel) stays gray; the slots after it still fill
                self.last_work_up_skipped.append((_label, str(error)))
                continue
        return added

    def export_report(self, name: str, path: str | os.PathLike,
                      unit_system: Any = None, *, allow_stale: bool = False) -> str:
        """Write a report as one self-contained HTML file (Export).

        The points of a specification with more than a report prints go to a CSV file beside it,
        under the same base name, and the page gives that file's name and SHA-256.

        Parameters
        ----------
        name : str
            The report object to render.
        path : str or os.PathLike
            Where to write the self-contained HTML file.
        unit_system : UnitSystem, optional
            Units to render in. Defaults to `units.DEFAULT_SYSTEM`,
            'in-slinch-lbf-s (g)'.
        allow_stale : bool, default False
            Write it although what the report draws rests on what its derivation has made
            again since; its title and the marking on
            every page then say that it is not current.

        Returns
        -------
        str
            The path written.

        Raises
        ------
        ValueError
            For a report of a stale specification, without `allow_stale`.
            With the report feature `report_identity` on, when the
            report was issued and has changed since: an issued report
            is not written again under its identity, and a change after
            issue is an amendment (`amend_report`).
        """
        name = self.name_of(name)
        self._verify_index_for(name)
        stale = origins_of.is_refused(origins_of.refuse_stale_report, self, name,
                                      allow_stale=allow_stale)
        path = os.path.expanduser(str(path))
        from .io import atomic
        from .report import points_file

        beside = points_file.files(self[name], self, path)
        html = self._viewer_export(name, unit_system, stale, path)
        atomic.asked_first(path)
        points_file.write(beside)
        with open(path, 'w', encoding='utf-8') as out:
            out.write(html)
        return path

    def export_report_pdf(self, name: str, path: str | os.PathLike,
                          unit_system: Any = None, *, allow_stale: bool = False) -> str:
        """Print a report to a PDF with no window open, as the app prints it.

        The page `export_report` writes, drawn in headless Chrome and printed with its own
        margins and running heads. Printing a PDF this way records no issue of the report;
        the app's Issue does that.

        Parameters
        ----------
        name : str
            The report object to print.
        path : str or os.PathLike
            Where to write the PDF.
        unit_system : UnitSystem, optional
            Units to print in. Defaults to `units.DEFAULT_SYSTEM`.
        allow_stale : bool, default False
            As `export_report` takes it.

        Returns
        -------
        str
            The path written.

        Raises
        ------
        ValueError
            As `export_report` raises it: an issued report that has changed since, or one of a
            stale specification.
        hertzforge.figure.FigureError
            When Chrome cannot be found, or the page does not draw.
        """
        from .figure import print_pdf
        from .report import points_file

        name = self.name_of(name)
        self._verify_index_for(name)
        stale = origins_of.is_refused(origins_of.refuse_stale_report, self, name,
                                      allow_stale=allow_stale)
        path = os.path.expanduser(str(path))
        beside = points_file.files(self[name], self, path)
        page = self._viewer_export(name, unit_system, stale, path)
        points_file.write(beside)
        return str(print_pdf(page, path))

    def table(self, name: Any, *, values: bool = False, dofs: Any = None,
              form: str = 'shapes', environment: str | None = None
              ) -> tuple[list[str], list[list[str]]]:
        """(headers, rows) for an object that can be shown as a table.

        The rows are a channel table's instrumentation, a shape set's
        identified parameters, or a matched-modes object's pairs beside
        both sets' parameters. They are the same rows the report prints,
        so a script and a report always agree. With `values`, a shape
        set gives its shape values instead, as the app's Shape Values
        table shows them: at every DOF of the set, or at `dofs`, and as
        the shapes or one of the transformations through them
        (`core.transform.matrix_at`). With `environment`, a channel
        table's Control column is that control loop's, and with `form`
        'response' or 'reference' as well the rows are that loop's
        transformation instead, as the app shows it with the
        environment and the view picked on the table's bar. An object
        with no table raises ValueError.

        Parameters
        ----------
        name : str or object
            The object to tabulate.
        values : bool, default False
            For a shape set, its values rather than its modes.
        dofs : str or sequence of str, optional
            With `values`, where: a list of DOFs, or a channel choice
            ('all', 'control', 'reference', 'response' or 'monitor') of
            the channel table in the set's object group. Every DOF of
            the set when left out.
        form : str, default 'shapes'
            With `values`, what: 'shapes' (`Φ`, a row per DOF),
            'response' (`Φ⁺`, a row per mode) or 'reference' (`Φᵀ`).
            With `environment`, 'response' or 'reference' for that
            loop's transformation (`ChannelTable.transformation`).
        environment : str, optional
            For a channel table, one of its environments
            (`ChannelTable.environments`).

        Returns
        -------
        tuple of (list of str, list of list of str)
            The column headings and the rows, both as text.
        """
        from .core.channel_table import TRANSFORMATION_FORMS
        from .core.shapes import ShapeSet
        from .core.tables import shape_values, table_of, transformation_table

        name = self.name_of(name)
        if values:
            if not isinstance(self[name], ShapeSet):
                raise ValueError(f'{name} is a {type(self[name]).__name__}; '
                                 'only a shape set has shape values')
            return shape_values(self[name], self._shape_dofs(name, dofs), form)
        if environment is not None:
            if not isinstance(self[name], ChannelTable):
                raise ValueError(f'{name} is a {type(self[name]).__name__}; '
                                 'only a channel table has environments')
            if form in TRANSFORMATION_FORMS:
                return transformation_table(self[name], environment, form)
        built = table_of(self[name], objects=self, environment=environment)
        if built is None:
            raise ValueError(f'{name} is a {type(self[name]).__name__}, '
                             'which does not read as a table')
        return built

    def transformation_of(self, name: Any, dofs: Any = None, *,
                          max_condition: float | None = None) -> Any:
        """A rigid set's transformation at a choice of DOFs, as an object
        (`core.transformation.Transformation.from_shapes`): the matrix
        from motions at the DOFs to the set's six coordinates, with its
        conditioning, its residual projector and its table.

        Parameters
        ----------
        name : str or ShapeSet
            Six unscaled rigid-body shapes.
        dofs : str or sequence of str, optional
            Where, as for `table`: a list of DOFs or a channel choice
            ('control', 'response', ...) of the channel table in the
            set's object group. Every DOF of the set when left out.
        max_condition : float, optional
            The conditioning past which it is refused; the package's
            limit (`core.transformation.MAX_CONDITION`) when left out.

        Returns
        -------
        Transformation

        Raises
        ------
        ValueError
            If the set is not unscaled rigid shapes, a DOF is not in it,
            or the DOFs resolve too little or too poorly.
        TypeError
            If the object is not a shape set.
        """
        from .core.transformation import MAX_CONDITION, Transformation

        name = self.name_of(name)
        shapes = self[name]
        if not isinstance(shapes, ShapeSet):
            raise TypeError(f'{name} is a {type(shapes).__name__}, not a '
                            'shape set')
        chosen = self._shape_dofs(name, dofs)
        return Transformation.from_shapes(
            shapes, list(shapes.coordinate) if chosen is None else chosen,
            max_condition=(MAX_CONDITION if max_condition is None
                           else float(max_condition)))

    def read_transformation(self, name: Any, *,
                            threshold: float | None = None,
                            progress: Any = None) -> Any:
        """What a rigid-body transformation leaves unexplained of the
        density it was applied to, line by line
        (`core.transformation.read_residual`).

        `name` is a density transformed in this project (Transform to
        Modal Responses) from a cross-spectral density through six
        unscaled rigid-body shapes. The transformation is rebuilt from
        the set at the channels the transform used, and the source's
        measured power at those channels is split into the part the six
        motions explain and the residual, with the frequency up to which
        the residual stays under `threshold` of it. The conditioning is
        reported, not refused: a reading of a poor layout is the point.

        Parameters
        ----------
        name : str or object
            The transformed density, by name or as the object itself.
        threshold : float, optional
            The residual's share of the measured power at which the
            rigid-body assumption is said to stop holding; a tenth when
            left out (`core.transformation.RESIDUAL_THRESHOLD`).
        progress : callable, optional
            Called with ``(0, core.progress.BUSY)`` as the work starts,
            which cannot count its own stages; the app's progress bar
            uses it.

        Returns
        -------
        TransformationResidual

        Raises
        ------
        ValueError
            If the object was not transformed in this project from a
            cross-spectral density through rigid shapes, or no motion
            channel of the source is in the set.
        """
        from .core.progress import Ticker
        from .core.transform import MOTIONS, to_modal
        from .core.transformation import (
            RESIDUAL_THRESHOLD,
            Transformation,
            read_residual,
        )

        Ticker(progress).busy()
        name = self.name_of(name)
        provenance = self.provenance.get(name, {})
        params = provenance.get('params', {}) or {}
        source = self.get(provenance.get('source'))
        shapes = self.get(params.get('shapes'))
        if (provenance.get('verb') != 'transform'
                or not isinstance(source, Psd)
                or source.reference_dof is None
                or not isinstance(shapes, ShapeSet)):
            raise ValueError(
                f'{name!r} was not transformed in this project from a '
                'cross-spectral density, so there is no measured matrix '
                'behind it to split')
        picked = params.get('records')
        _modal, report = to_modal(source, shapes, picked)
        motions = [quantity for quantity in report.shared
                   if quantity in MOTIONS]
        if not motions:
            raise ValueError(f'no motion density of {provenance["source"]!r} '
                             f'is at a DOF of {params["shapes"]!r}')
        quantity = motions[0]
        transformation = Transformation.from_shapes(
            shapes, report.shared[quantity], max_condition=np.inf)
        return read_residual(
            transformation, source, picked, quantity=quantity,
            threshold=(RESIDUAL_THRESHOLD if threshold is None
                       else float(threshold)))

    def _shape_dofs(self, name: str, dofs: Any, table_name: str | None = None
                    ) -> list[str] | None:
        """`dofs` as DOF strings for the shape values of `name`: a list as
        given, None for every DOF of the set, or a channel choice read
        from the channel table `table_name`, or the one in its object group
        when none is named, in table order and
        with a channel's sign as the table writes it. One reading for
        the window's drop-down and a script's `table`."""
        if dofs is None or not isinstance(dofs, str):
            return None if dofs is None else [str(dof) for dof in dofs]
        found = ((table_name, self[table_name]) if table_name
                 else self.channel_table_for(name))
        if found is None:
            raise ValueError(f'{name} has no channel table in its object '
                             f'group to take {dofs!r} channels from')
        table = found[1]
        strings = table.dof_strings()
        # a channel with no node or direction yet names no DOF
        return [strings[i] for i in table.chosen(dofs)
                if str(table['node'][i]) and str(table['direction'][i])]

    @property
    def names(self) -> list[str]:
        """Every object's name, in the order the tree shows them."""
        return self.ordered_names()

    def name_of(self, target: Any) -> str:
        """The name an object is stored under; a string is returned as
        it is.

        Every verb accepts either, so `project.compute_psds('Time
        History')` and `project.compute_psds(project.basis.time_history)`
        are the same call. An object not in the project raises
        ValueError.

        Parameters
        ----------
        target : str or object
            A name, or an object the project holds.

        Returns
        -------
        str
            The name it is stored under.
        """
        if isinstance(target, str):
            return target
        for name, obj in self.items():
            if obj is target:
                return name
        raise ValueError(f'that {type(target).__name__} is not in this '
                         f'project — add it first')

    def _basis_shapes(self) -> tuple[str, Any] | None:
        for member in self.basis.names:
            if isinstance(self.get(member), ShapeSet):
                return member, self[member]
        return None

    def extract_sine(self, source: Any,
                     specification: Any = None,
                     progress: Any = None, *,
                     records: Sequence[int] | None = None) -> list[str]:
        """Read each specification tone's level out of a recording
        (Extract Sine Levels), as one sine level set holding every tone.

        Each tone is read against its own sweep, since each sweeps its
        own frequencies on its own clock. When no specification is
        named, the project's one sine sweep specification is used. The
        settings are the recording's `sine_extraction`; when none is
        set, the suggested setting is used, as `filter_data` uses its
        suggested filter, and the setting with the smoothing chosen is
        stored on the recording. The result is linked to the recording.

        Parameters
        ----------
        source : str or object
            The recording (a time history) to read.
        specification : str or object, optional
            The sweep specification to extract against. Defaults to the
            project's own, when it holds exactly one.
        progress : callable, optional
            Called with ``(done, total)`` as the extraction advances:
            the matched filter for each tone, the smoothing steps, then
            the solve's pieces for each channel. The app's progress bar
            uses it; a script can print it. Anything it raises stops
            the extraction.
        records : sequence of int, optional
            Which of the source's records to read, by index from zero,
            such as the ones picked in the tree. Every record when
            omitted; a refresh reads the same ones.

        Returns
        -------
        list of str
            A list holding the name of the sine level set added.

        Raises
        ------
        ValueError
            When none is named and the project does not hold exactly one.
        """
        from dataclasses import replace

        from .core.sine import extract_sine

        source = self.name_of(source)
        if specification is None:
            found = Selection(self).of_type(SineSweepSpecification)
            if len(found) != 1:
                raise ValueError(
                    'no sine sweep specification in the project' if not found else
                    f'{len(found)} sine sweep specifications in the project, '
                    f'{" and ".join(repr(name) for name in found)}: name the one to read')
            spec_name = found[0]
            spec = self[spec_name]
        else:
            spec_name = self.name_of(specification)
            spec = self[spec_name]
        held = set(self[source].response_dof)
        if not set(spec.response_dof) <= held:
            # a sweep that controlled a transformation's rows is read from
            # the history holding them; it is named rather than read in its
            # place, so the result is filed under the history it came from
            try:
                rows = self.recording_for(spec_name, source)
            except ValueError:
                rows = None
            if rows is not None:
                raise ValueError(f'{spec_name!r} is over the rows of a response '
                                 f'transformation, which are in {rows!r}: '
                                 'extract from that')
        history = self._working(source)
        # the settings are the history's own; with none set, the
        # suggestion is adopted the way `filter_data` adopts its filter,
        # so the button works before the sine view has been visited
        setting = history.sine_extraction
        if setting is None:
            setting = history.suggest_sine_extraction()
        levels = extract_sine(self._picked(history, records), spec, cycles=setting.cycles,
                              refine=setting.refine,
                              target_db=setting.target_db,
                              progress=progress)
        # what the automatic chose rides the setting, so the view and
        # the journal say what was used
        history.sine_extraction = replace(setting, chosen=levels.cycles)
        return [self._derive(source, levels, 'Sine Levels',
                             recipe=('extract_sine', self._with_records(
                                 {'specification': spec_name}, records)))]

    # ---- a service life and what is derived from it ------------------------

    def _of_kind(self, name: Any, cls: type, what: str) -> Any:
        """(name, object) of an object of one kind, refused by name."""
        name = self.name_of(name)
        if not isinstance(self[name], cls):
            raise ValueError(f'{name!r} is not {what}')  # noqa: TRY004 (refused in words)
        return name, self[name]

    def new_environment(self, name: str = 'Environment', title: str = '',
                        notes: str = '') -> str:
        """Add an empty service life (`core.environment.Environment`). Its
        events are added with its own `add_event`.

        Parameters
        ----------
        name : str, default 'Environment'
            What to call it in the project.
        title : str, optional
            What it is called in words, for a report.
        notes : str, optional
            Free text.

        Returns
        -------
        str
            The name it was added under.
        """
        return self.add(name, Environment(title, notes))

    def new_component(self, name: str = 'Component', **said: Any) -> str:
        """Add what a specification is written for (`core.component.Component`).

        Parameters
        ----------
        name : str, default 'Component'
            What to call it in the project.
        **said
            As `Component` takes them.

        Returns
        -------
        str
            The name it was added under.
        """
        return self.add(name, Component(**said))

    def new_region(self, name: str, channels: Iterable[str], notes: str = '') -> str:
        """Add a named set of channels on the system (`core.component.Region`).

        Parameters
        ----------
        name : str
            What to call it in the project.
        channels : iterable of str
            The channels, each as a matrix names it.
        notes : str, optional
            Free text.

        Returns
        -------
        str
            The name it was added under.
        """
        return self.add(name, Region(channels, notes))

    def edit_event(self, environment: Any, event: str, **change: Any) -> str:
        """Change an event of an environment (`Environment.edit_event`), with
        every derivation of that environment, every component that names
        the event and every environment that rests on it following a new name (`DerivationRecord.rename_event`).

        Parameters
        ----------
        environment : str or Environment
        event : str
            The event, by the name it has.
        **change
            As `Environment.edit_event` takes them.

        Returns
        -------
        str
            The event's name.
        """
        name, held = self._of_kind(environment, Environment, 'an environment')
        self.check_not_issued(name)
        called = held.edit_event(event, **change)
        for record in self.values():
            if isinstance(record, DerivationRecord) \
                    and record.aliases.get(record.environment, record.environment) == name:
                record.rename_event(event, called)
            elif isinstance(record, Component):
                record.rename_event(name, event, called)
            elif isinstance(record, Environment):
                record.event_renamed_below(name, event, called)
        return called

    def add_source(self, environment: Any, event: str, source: Any, source_class: str,
                   weight: float = 1.0, uncertainty_db: float = 0.0,
                   by: Any = 'person', unit: str = '', origin: str = '') -> str:
        """Name an object of the project as a source of an environment's
        event (`Environment.add_source`).

        Parameters
        ----------
        environment : str or Environment
        event : str
            The event it describes.
        source : str or object
            The object.
        source_class : str
            'field', 'lab', 'model' or 'table'.
        weight : float, default 1
            Its weight in a combination that weighs its sources.
        uncertainty_db : float, default 0
            Decibels a combination adds to it.
        by : str or mapping, default 'person'
            Who chose its class, weight, adder and unit
            (`Environment.add_event`).
        unit : str, optional
            Which unit, an article or a vehicle, it was measured on.
        origin : str, optional
            'measured' or 'simulated', stated for an object that does not
            say.

        Returns
        -------
        str
            The object's name.
        """
        _name, held = self._of_kind(environment, Environment, 'an environment')
        source = self.name_of(source)
        if isinstance(self[source], (Environment, DerivationRecord, ArticleModel,
                                     TailoringPolicy, TestSeries, Component, Region,
                                     ComponentMap)):
            raise ValueError(f'{source!r} holds no data to derive from')  # noqa: TRY004
        held.add_source(event, source, self[source], source_class, weight, uncertainty_db,
                        self._all_behind(source), by, unit, origin,
                        self.rests_on_mapping(source))
        return source

    def take_changed_source(self, environment: Any, event: str, source: Any,
                            by: Any = 'person') -> str:
        """Name a source of an environment's event as its object is now
        (`Environment.take_changed_source`).

        Parameters
        ----------
        environment : str or Environment
        event : str
        source : str or object
            The source, whose object changed since it was added.
        by : str or mapping, default 'person'
            Who takes the change (`Environment.add_event`).

        Returns
        -------
        str
            The object's name.
        """
        _name, held = self._of_kind(environment, Environment, 'an environment')
        source = self.name_of(source)
        held.take_changed_source(event, source, self[source], by)
        return source

    def names_behind(self, name: str) -> list[str]:
        """The names of every object `name` was computed from that the
        project still holds, through any number of steps.

        Parameters
        ----------
        name : str
            The object to look behind.

        Returns
        -------
        list of str
            The names, in no order; empty for an object nothing here made.
        """
        seen, waiting = {name}, [name]
        while waiting:
            made = self.provenance.get(waiting.pop()) or {}
            for before in (made.get('source'),
                           *_names_read(made.get('verb') or '', made.get('params') or {})):
                if isinstance(before, str) and before not in seen:
                    seen.add(before)
                    waiting.append(before)
        return [each for each in seen - {name} if each in self]

    def _all_behind(self, name: str) -> list[Any]:
        """The objects of `names_behind`."""
        return [self[each] for each in self.names_behind(name)]

    def rests_on_mapping(self, name: str) -> bool:
        """Whether an object was expanded or mapped through mode shapes, or
        made, by any step or analysis, from one that was.

        Parameters
        ----------
        name : str
            The object to look behind.

        Returns
        -------
        bool
            True where its comment says so, or that of anything behind it,
            or the step of a derivation record that made it as it is.
        """
        from .core.derivation import made_from

        behind = [name, *self.names_behind(name)]
        if any(rests_on_expansion(self[each]) for each in behind):
            return True
        for record in self.values():
            for step in record.steps if isinstance(record, DerivationRecord) else ():
                told = {found.get('record_name') for entry in step.get('quality', ())
                        for found in entry.get('findings', ())
                        if found['kind'] == 'rests_on_mapping'}
                if told and any(made['name'] in behind and told & set(made_from(step, i))
                                and made['sha256'] == content_hash(self[made['name']])
                                for i, made in enumerate(step['produced'])):
                    return True
        return False

    def _said_of_source(self, record: DerivationRecord, name: str, sha256: str,
                        param: str | None = None) -> dict[str, Any]:
        """What a step says of an object it reads: its label where the
        object has none, its class and marks as the record's environment has them; for one it
        does not list, only a mark its comment or that of what it was made
        from gives, since nothing says that it is not a table or a model's.
        One read as a run of the laboratory's (`core.derivation.ROLES`) is
        said by that to be neither, unless a comment says it is."""
        life = self.get(record.environment)
        source = (life.source_of(record.event, name, sha256)
                  if isinstance(life, Environment) else None)
        if source is not None:
            return {key: source[key] for key in ('class', 'label', 'inherited', 'predicted')
                    if key in source}
        marks = marks_of(self.get(name), *self._all_behind(name))
        if param in ROLES:
            return {'class': 'lab', **marks}
        said = self._said_by_another_event(record, name, sha256)
        return {**({'class': said} if said else {}),
                **{key: True for key, held in marks.items() if held}}

    def _said_by_another_event(self, record: DerivationRecord, name: str, sha256: str) -> str:
        """The class another event of the record's environment gives an object: one it lists, or
        one a derivation of it made of those. '' where none says, and where the record made it."""
        life = self.get(record.environment)
        if not isinstance(life, Environment):
            return ''
        here = record.event_now(record.event)
        said = [source['class'] for each in life.events if each['name'] != here
                and (source := life.source_of(each['name'], name, sha256)) is not None]
        for other in self.values() if not said else ():
            if isinstance(other, DerivationRecord) and other.environment == record.environment \
                    and other.event_now(other.event) != here \
                    and any(made['name'] == name and made['sha256'] == sha256
                            for step in other.steps for made in step['produced']):
                held = next((each for each in life.events
                             if each['name'] == other.event_now(other.event)), None)
                words = {} if held is None else carried_sources(self, other, held)
                said += [words[name]['class']] if name in words else []
        return ', '.join(dict.fromkeys(said))

    def start_derivation(self, environment: Any, event: str, name: str | None = None,
                         revises: Any = None, keep: int | Collection[int] = 0,
                         by: Any = None) -> str:
        """Start the record of how a specification is derived for an event
        (`core.derivation.DerivationRecord`), linked with its environment.

        Parameters
        ----------
        environment : str or Environment
        event : str
            The event derived for.
        name : str, optional
            What to call the record; when omitted, '<event> Derivation', or for a
            next revision '<specification> Revision <letter> Derivation'.
        revises : str or DerivationRecord, optional
            The issued record this one is the next revision of.
        keep : int or collection of int, default 0
            With `revises`, how many of its steps to start with, or which,
            from 0.
        by : str or mapping, optional
            The person who starts it, by name, or who chose it as
            `DerivationRecord.append_step` takes it. Needed when the record
            revised is not as it was issued, and kept in the new one.

        Returns
        -------
        str
            The record's name.
        """

        environment, held = self._of_kind(environment, Environment, 'an environment')
        held.event(event)
        if revises is None:
            if keep:
                many = keep if isinstance(keep, int) else len(keep)
                raise ValueError(f'{many} step{"s" * (many != 1)} {"is" if many == 1 else "are"} to be kept, and no issued derivation is named '
                                 'to keep them from (`revises`)')
            record = DerivationRecord(environment, event)
        else:
            revises, before = self._of_kind(revises, DerivationRecord, 'a derivation record')
            listed = held.revision_of(revises)
            if listed is None or not any(listed in issued['revisions']
                                         for issued in held.specifications
                                         if issued['event'] == event):
                raise ValueError(f'{revises!r} was not issued from {event!r} of {environment!r}')
            record = before.revise(keep, {'by': 'person', 'name': by} if isinstance(by, str) and by
                                   else by or None, listed['record_sha256'])
            # the event may have been renamed since that revision was issued
            record.event = event
            entry = held.entry_of(record.supersedes)
            assert entry is not None
            from .core.derivation import next_revision

            letter = next_revision(entry['revisions'][-1]['revision'])
            name = name or f'{entry["name"]} Revision {letter} Derivation'
        # not the name of a derivation issued and since removed: it would stand in for that one
        issued = {name for name in held.names_together()[-1] if name not in self}
        added = self.add(self._unique(name or f'{event} Derivation', issued), record)
        with contextlib.suppress(ValueError):       # a group that will not take it
            self.link(environment, added)
        return added

    def append_step(self, derivation: Any, stage: str, operation: str,
                    params: Mapping[str, Any], chosen: Mapping[str, Any],
                    reads: Sequence[Any] = (), produced: Sequence[Any] = (),
                    note: str = '', references: Sequence[str] = (),
                    quality: Sequence[Mapping[str, Any]] = (),
                    presets: Sequence[Mapping[str, Any]] = (), *, by_hand: bool = False,
                    recorded_by: Any = None) -> int:
        """Add a step to an open derivation
        (`DerivationRecord.append_step`), its objects given by name and
        hashed as they are now, each with the fingerprint a replay compares
        it by (`core.fingerprint`).

        Parameters
        ----------
        derivation : str or DerivationRecord
        stage, operation, params, chosen, note, references, quality, presets, by_hand, recorded_by
            As `DerivationRecord.append_step` takes them.
        reads, produced : sequence
            The objects read and made, each by its name, or as
            `DerivationRecord.append_step` takes one, for an object that
            has changed since it was read. A mapping without a fingerprint
            is given the object's while the object still has its hash.

        Returns
        -------
        int
            The step's number, from 0.
        """
        from .core.fingerprint import take

        _name, record = self._of_kind(derivation, DerivationRecord, 'a derivation record')

        def entry(each: Any) -> Any:
            if isinstance(each, Mapping):
                # read before the step ran: what is there now is it only while the hash is
                name = each.get('name')
                if 'fingerprint' in each or name not in self:
                    return each
                sha256, fingerprint = take(self[name], name)
                return {**each, 'fingerprint': fingerprint} if sha256 == each.get('sha256') \
                    else each
            if not isinstance(each, str):
                return each
            each = self.name_of(each)
            sha256, fingerprint = take(self[each], each)
            return {'name': each, 'sha256': sha256, 'fingerprint': fingerprint,
                    'label': getattr(self[each], 'source', None)}

        read = [entry(each) for each in reads]
        read = [{**self._said_of_source(record, each['name'], each['sha256'], each.get('param')),
                 **{key: value for key, value in each.items() if value is not None}}
                if isinstance(each, Mapping) and each.get('name') and each.get('sha256')
                else each for each in read]
        life = self.get(record.environment)
        used = (life.used(record.event, (each for each in read if isinstance(each, Mapping)
                                         and each.get('name') and each.get('sha256')))
                if isinstance(life, Environment) else None)
        made = [entry(each) for each in produced]
        named = [{each['name'] if isinstance(each, Mapping) else each[0] for each in each_way
                  if each} for each_way in (read, made)]
        linked = dict.fromkeys(each for name in sorted(named[0]) if name in self
                               for each in self.reached_from(name))
        number = record.append_step(stage, operation, params, chosen, read, made, note,
                                    references, quality, presets, used,
                                    [(each, content_hash(self[each])) for each in linked
                                     if each not in named[0] | named[1]],
                                    by_hand, recorded_by)
        if not by_hand:
            # the step says from now on what these were made from; what it changed in place, which
            # it read too, keeps its own
            for name in named[1] - named[0]:
                self.made_from.pop(name, None)
        return number

    def issue_derivation(self, derivation: Any, by: str,
                         specification: Any = None, *, approve_agent: bool = False,
                         earlier: bool = False, called: str = '', revises: str = '',
                         name_with_revision: bool = False, at_station: str = '') -> str:
        """Issue a derivation: freeze its record as a revision and list the
        specification it gives under its environment.

        The specification leaves the object group of what it was derived
        from and joins its environment's, so two environments that share a
        source stay two groups. One already issued from another
        environment, or as another specification, is refused. So is an
        issue while anything that blocks it waits for a person
        (`core.derivation.open_findings`):
        a source, an event, an input or an object linked to one changed since
        a step used it, or a step found something that blocks an issue, until
        the step is done again or a person accepts the finding by its name.

        Parameters
        ----------
        derivation : str or DerivationRecord
        by : str
            The person who issues it.
        specification : str or object, optional
            The specification issued; when omitted, the end of the chain, the
            one nothing was made from or in place of
            (`core.derivation.ends_of_chain`). With several, one is named.
        approve_agent : bool, default False
            Whether `by` approves every value an agent chose, in the record
            and of the event and its sources, and in each derivation the
            specification rests on, where it is recorded too
            (`core.derivation_inputs.agent_waiting`); without it, an issue
            that rests on one is refused.
        earlier : bool, default False
            Whether a specification that others were made after is issued by
            choice, which the record then says (`issued['earlier']`);
            without it, naming one is refused.
        called : str, optional
            The name a first revision is listed by, one no other specification
            of the environment has; the specification's object is then called
            that too. The object's own name when omitted. A later revision is
            listed by the name of the first, and its object keeps its own
            unless `name_with_revision`: the issue says the revision
            (`Environment.issues`). One that an earlier revision issued is
            copied first, so each revision has an object of its own.
        revises : str, optional
            The specification, by the name it is listed by, that this
            derivation issues the next revision of though it was started apart
            from it.
        name_with_revision : bool, default False
            Whether the object issued takes the name it is listed by and its
            revision ("Shelf Life Ascent Revision B"), in place of the name of
            the steps that made it (`_named_for`). A first revision given no
            `called` keeps its own.
        at_station : str, optional
            The name the person at the station gave there, kept in the record
            beside `by` where the two differ (`issued['at_station']`).

        Returns
        -------
        str
            The revision issued. The record keeps every finding that was open
            or accepted (`issued['findings']`, `core.derivation.findings_at_issue`).
        """
        from .core import assumptions, system_data
        from .core.brought_in import refuse_waiting
        from .core.derivation import (
            findings_at_issue,
            next_revision,
            open_findings,
            products,
            standing_at_issue,
        )
        from .core.derivation_inputs import agent_waiting, chain_of
        from .core.tailored import tailoring_of

        name, record = self._of_kind(derivation, DerivationRecord, 'a derivation record')
        if record.environment not in self:
            raise ValueError(f'{name} is of the environment {record.environment!r}, which is not '
                             'in the project any more, and a revision is listed there: bring it '
                             'back under that name, or start a derivation in one the project has')
        environment, held = self._of_kind(record.environment, Environment, 'an environment')
        refuse_waiting(name, record)
        refuse_waiting(environment, held)
        event = held.event(record.event)
        made = products(self, record, _ISSUED_KINDS)
        if specification is None:
            ends = [each for each in made if not each.after]
            if not ends:
                raise ValueError('no step has made a specification that is in the project; make '
                                 'one, then issue it')
            if len(ends) > 1:
                raise ValueError(f'{name} ends in {len(ends)} specifications: ' + ', '.join(
                    f'{each.name} (step {each.step + 1})' for each in ends)
                    + '; name the one to issue')
            specification = ends[0].name
        specification = self.name_of(specification)
        after = next((each.after for each in made if each.name == specification), ())
        if after and not earlier:
            raise ValueError(f'{specification} is not where {name} ends: ' + ' and '.join(
                f'step {k + 1} made {later}' for later, k in after)
                + f' after it. Issue {after[-1][0]}, or say that the earlier one is issued by '
                'choice')
        if earlier and not after:
            raise ValueError(f'{specification} is where {name} ends, and no earlier '
                             'specification; leave out that an earlier one is issued')
        if not isinstance(self[specification], _ISSUED_KINDS):
            raise ValueError(f'{specification!r} is not a specification')  # noqa: TRY004
        held.name_is_free(name)
        if revises:
            record.supersedes = self._revised(record, held, revises)
        entry = held.entry_of(record.supersedes)
        called = called.strip()
        if entry is not None and called not in ('', entry['name']):
            raise ValueError(f'this is the next revision of {entry["name"]!r} and keeps its name; '
                             f'leave {called!r} out')
        if entry is None and (called or specification) in {
                each['name'] for each in held.specifications}:
            raise ValueError(f'{environment} has issued {called or specification!r} already; give '
                             'this one a name of its own, or issue it as the next revision')
        family = called or (specification if entry is None else entry['name'])
        if called and entry is None and specification != called and not name_with_revision:
            own = self._unique(called)
            self.rename(specification, own)
            specification = own
        for other, obj in self.items():
            if isinstance(obj, Environment) and any(
                    revision['specification'] == specification
                    for each in obj.specifications if each is not entry
                    for revision in each['revisions']):
                raise ValueError(f'{specification!r} was already issued from {other!r}, and a '
                                 'specification belongs to one environment')
        if not record.frozen and not any(made['name'] == specification for step in record.steps
                                         for made in step['produced']):
            raise ValueError(f'no step of the derivation produced {specification!r}')
        now = content_hash(self[specification])
        if entry is not None and any(revision['specification'] == specification
                                     and revision['sha256'] != now
                                     for revision in entry['revisions']):
            raise ValueError(f'{specification!r} is what an earlier revision issued and has '
                             'changed since; give this revision\'s a name of its own')
        for each in open_findings(self, record, held, event, specification):
            if each.severity == 'blocks' and each.accepts:
                raise ValueError(f'{each.words}. {each.action}, or a person accepts the '
                                 'finding, as Open Findings names it')
            if each.severity == 'blocks' and each.kind != 'agent_chose':
                raise ValueError(f'{each.words}. {each.action}. Nobody can accept it: '
                                 f'{each.why_not}')
        tones = self._tones_issued(record, specification)
        waiting = held.unapproved(record.event)
        if waiting and not approve_agent:
            raise ValueError('an agent chose ' + ', '.join(
                f'{value} of {of}' for of, value in waiting) + ', and no person has approved it')
        below = agent_waiting(self, record, specification)
        if below and not approve_agent:
            raise ValueError('an agent chose ' + ', '.join(
                [f'{param} in step {k + 1} of {each.derivation}' for each in below
                 for k, param in each.steps]
                + [f'{value} of {of}, which {each.derivation} is of' for each in below
                   for of, value in each.values]) + ', and no person has approved it')
        revision = next_revision(None if entry is None else entry['revisions'][-1]['revision'])
        if not record.frozen:
            # `record.issue` may still refuse; the service then puts the project back as it was
            if self.issued_as(specification) is not None:
                specification = self._own_copy(record, specification, f'{family} Revision {revision}')
            if tones is not None and self.issued_as(tones['name']) is not None:
                self._own_copy(record, tones['name'], f'{family} Tones Revision {revision}')
                tones = self._tones_issued(record, specification)
            if name_with_revision and (called or entry is not None):
                specification = self._named_for(specification, f'{family} Revision {revision}')
        standing = standing_at_issue(self, record, held, event, specification)
        kept = {'findings': findings_at_issue(self, record, held, event, specification,
                                              by if approve_agent else '', standing),
                'assumptions': assumptions.at_issue(self, record, specification, standing),
                'system_data': system_data.at_issue(self, record, specification),
                'earlier': {'made_after': [
                    {'name': later, 'step': k, 'sha256': content_hash(self[later])}
                    for later, k in after]} if after else None,
                'tailoring': tailoring_of(self, record, specification),
                'at_station': at_station}
        if approve_agent:
            # tried on a copy, so a refused issue leaves no approval behind
            trial = copy.deepcopy(record)
            trial.approve(by)
            trial.issue(by, specification, now, **kept)
            record.approve(by)
            held.approve(record.event, by)
            for each in below:
                each.approve(by)
        # what is open in the derivations it rests on, once those choices are approved
        revision = record.issue(by, specification, now, revision, held.event(record.event), **kept,
                                chain=chain_of(self, record, specification))
        held.list_issued(record, name, entry, tones, family)
        self.unlink(specification)
        with contextlib.suppress(ValueError):       # a group that will not take it
            self.link(environment, name, specification)
        return revision

    def _named_for(self, specification: str, wanted: str) -> str:
        """Name a specification for what it is issued as, and return its name."""
        if specification == wanted:
            return wanted
        new = self._unique(wanted)
        self.rename(specification, new)
        return new

    def _own_copy(self, record: DerivationRecord, name: str, called: str) -> str:
        """Give a derivation an object of its own in place of one an issued revision keeps, and
        return its name. An open record names it wherever it named the other, and an issued one
        remembers what it is called now."""
        links = origins_of.origins(self, name)
        own = self.add(called, copy.deepcopy(self[name]))
        if name in self.provenance:
            self.provenance[own] = copy.deepcopy(self.provenance[name])
        record.rename_source(name, own)
        origins_of.keep(self, own, links)
        return own

    def own_to_edit(self, derivation: str, name: str) -> str:
        """The object to change in place for a derivation in work, by name: one it kept from the
        issued revision before is copied, and the copy is the next revision's. Any other is
        itself, and `check_not_issued` answers for it.

        Parameters
        ----------
        derivation : str
            The derivation record in work, by name.
        name : str
            The object to be changed.

        Returns
        -------
        str
            The name of the object to change: the copy's, or `name`.
        """
        record = self[derivation]
        if record.frozen or self.issued_as(name) is None or not any(
                entry['name'] == name for step in record.steps for entry in step['produced']):
            return name
        from .core.derivation import next_revision

        life = self.get(record.environment)
        entry = life.entry_of(record.supersedes) if isinstance(life, Environment) else None
        if entry is None:
            return name
        return self._own_copy(record, name, f'{entry["name"]}, revision '
                              f'{next_revision(entry["revisions"][-1]["revision"])} in work')

    def _split_revisions(self) -> None:
        """Give each issued revision an object of its own where an older file has one object for
        several that were issued unchanged."""
        for life in [each for each in self.values() if isinstance(each, Environment)]:
            for entry in life.specifications:
                seen: dict[str, str] = {}
                for revision in entry['revisions']:
                    name, record = revision['specification'], self.get(revision['record'])
                    if seen.setdefault(name, revision['revision']) == revision['revision'] \
                            or name not in self or not isinstance(record, DerivationRecord):
                        continue
                    revision['specification'] = self._own_copy(
                        record, name, f'{entry["name"]} Revision {revision["revision"]}')
                for name, letter in seen.items():
                    if name in self and name.startswith(f'{entry["name"]} Revisions '):
                        self.rename(name, self._unique(f'{entry["name"]} Revision {letter}'))

    def _revised(self, record: DerivationRecord, held: Environment, name: str
                 ) -> dict[str, Any]:
        """What a derivation started apart supersedes when it is issued as the next revision of
        the specification listed as `name`."""
        entry = next((each for each in held.specifications if each['name'] == name), None)
        if entry is None or entry['event'] != record.event:
            raise ValueError(f'{record.event!r} has no specification issued as {name!r}; it has '
                             + (', '.join(repr(each['name']) for each in held.specifications
                                          if each['event'] == record.event) or 'none'))
        if record.supersedes is not None and held.entry_of(record.supersedes) is not entry:
            raise ValueError(f'this derivation was started as the next revision of '
                             f'{record.supersedes["specification"]!r}, not of {name!r}')
        last = entry['revisions'][-1]
        return {'specification': last['specification'], 'revision': last['revision'],
                'sha256': last['record_sha256']}

    def _tones_issued(self, record: DerivationRecord, specification: str
                      ) -> dict[str, str] | None:
        """The sines a floor is issued with, by name and hash: its own, still
        as its derivation holds them. None for a specification of another
        kind, or a floor with none."""

        found = record.sines_with(specification)
        if len(found) > 1:
            raise ValueError(f'{specification!r} was made from what has different sines ('
                             + ', '.join(each['name'] for each in found) + '), and is issued '
                             'with one: make it again with its tones named')
        for each in found:
            if each['name'] not in self or content_hash(self[each['name']]) != each['sha256']:
                raise ValueError(f'the sines of {specification!r}, {each["name"]!r}, are not in '
                                 'the project as its derivation left them; make it again')
            return each
        return None

    def _carry_label(self, obj: Any, sources: Sequence[str],
                     recipe: tuple[str, Mapping[str, Any]] | None = None) -> None:
        """Label a made object with where its sources' values came from:
        `SIM` when any of `sources`, or of the objects `recipe` names, is
        simulated; otherwise their label when every one has the same, and
        none when they differ or one of them says nothing. A geometry or a
        channel table holds no measured values, so it has no say."""
        # what a simulated run gives is simulated, however far it is
        # carried: simulated data stays labeled. Anything short of agreement
        # is no label: a result is not called measured on the word of one
        # of its sources
        read = [*sources, *(() if recipe is None else _names_read(*recipe))]
        labels = {getattr(self.get(each), 'source', None) for each in read
                  if not isinstance(self.get(each), (Geometry, ChannelTable))}
        if SIM in labels or getattr(obj, 'source', None) == SIM:
            obj.source = SIM
            return
        label = labels.pop() if len(labels) == 1 else None
        # an object that carries no label at all is not given an empty one
        if label is not None or getattr(obj, 'source', None) is not None:
            obj.source = label

    def _keep_origins(self, name: str, sources: Sequence[str],
                      recipe: tuple[str, Mapping[str, Any]] | None = None) -> None:
        """Keep what a made object was made from (`core.made_from`) while its sources are here as
        they were read: one may be removed, or something else be put under its name."""
        read = [*sources, *(() if recipe is None else _names_read(*recipe))]
        origins_of.keep(self, name, [each for source in dict.fromkeys(read)
                                     for each in origins_of.origins(self, source)])

    def _derive(self, source: str, obj: Any, name: str,
                recipe: tuple[str, dict[str, Any]] | None = None,
                link: bool = True, others: Sequence[str] = ()) -> str:
        """Add what a verb made from `source`. `others` names what else
        it was made from, where no recipe names it."""
        self._carry_label(obj, [source, *others], recipe)
        added = self.add(name, obj)
        if link:
            try:
                self.link(source, added)
            except ValueError:
                # a derived object that will not share its source's
                # geometry still belongs in the project; the link is
                # the claim that failed, not the result
                pass
        if recipe is not None:
            verb, params = recipe
            self.provenance[added] = {
                'verb': verb, 'source': source, 'params': dict(params),
                'state': self._analysis_state(source, verb, params)}
            values = self._source_values(source, verb)
            if values is not None:
                self.provenance[added]['source_print'] = values
            values = self._others_values(source, verb, params)
            if values is not None:
                self.provenance[added]['others_print'] = values
        self._keep_origins(added, [source, *others], recipe)
        return added

    # ---- staleness: what a change to the analysis settings owes ---------

    #: which part of a source each verb reads — the fingerprint follows
    #: the dependency, so changing the shocks never marks a PSD stale
    _VERB_READS: ClassVar[dict[str, str]] = {
        'compute_psds': 'averaging', 'compute_cpsds': 'averaging',
        # the two read the channels' roles as well as the framing; the
        # fingerprint stays an 'averaging' one with the roles folded in
        # only when set, so a project saved before roles existed opens
        # with nothing marked stale
        'compute_frfs': 'averaging+roles',
        'compute_multiple_coherence': 'averaging+roles',
        'compute_srs': 'shocks', 'compute_octave': 'content',
        'make_realizable': 'content',
        # the levels of the set; only the first source is fingerprinted,
        # which is the one the result is filed under
        'derive_specification': 'content',
        # every source's values: a comparison reads two or more objects
        'compare_time_histories': 'sources',
        # the filter reads the settings riding the source; integration
        # and differentiation read the record's bytes, so refreshing a
        # re-filtered source cascades down the whole motion chain
        'filter_data': 'filtering', 'truncate_data': 'truncation',
        # the rows are the recording's values through the matrix, framed
        # by the recording's averaging, which they keep taking
        'transform_responses': 'transform',
        # the smoothing and the refinement the levels were read with
        'extract_sine': 'sine_extraction',
        'integrate': 'content', 'differentiate': 'content',
        'resample': 'content', 'rescale': 'content',
        # the settings and the nodes both: a moved node, or a turned
        # displacement system, changes the shapes as surely as a moved
        # reference point does
        'generate_rigid_body_modes': 'rigid',
        # what the signal is drawn from: the spectrum's levels, the
        # tone's schedule, the table's reference channels
        'generate_signal': 'signal',
        # the record and the set both: a refitted set badges the modal
        # responses made through it
        'transform': 'pair', 'expand': 'pair',
        # the pair and the set's damping and modal masses, which a
        # transform never reads and a response does
        'compute_modal_responses': 'pair+model',
        # a mode's own FRF reads its frequency, damping and modal mass,
        # never its shape (2026-11-11)
        'synthesize_modal_frfs': 'model',
        # the modes and the model they were solved on: a moved node, a
        # new material or a mated surface changes the strain
        'element_shapes': 'elements',
        # the stress shapes, the density, and the modes that answer forces
        'compute_element_stress': 'stress',
        'compare_element_stresses': 'stresses'}

    #: the fingerprints that hold settings only: a verb reading one reads
    #: the record's values as well, and those are compared on their own
    #: (`source_print` in the record), so a project saved before they
    #: were kept still compares its settings and opens with nothing stale
    _READS_VALUES_TOO: ClassVar[frozenset[str]] = frozenset({
        'averaging', 'averaging+roles', 'shocks', 'filtering', 'truncation',
        'sine_extraction', 'transform'})

    def _source_values(self, source: str, verb: str) -> str | None:
        """The digest of the source's values when `verb` reads them and
        its fingerprint does not, otherwise None."""
        obj = self.get(source)
        if (obj is None or not hasattr(obj, 'abscissa')
                or self._VERB_READS.get(verb) not in self._READS_VALUES_TOO):
            return None
        return _values_digest(obj)

    def _others_values(self, source: str, verb: str,
                       params: Mapping[str, Any]) -> str | None:
        """The digest of the values of every source a specification was
        derived from but the first, whose own fingerprint follows it; None
        for one source, for another verb, or when one is gone."""
        import hashlib

        others = [name for name in dict.fromkeys(_names_read(verb, params)) if name != source]
        if verb != 'derive_specification' or not others or any(
                name not in self for name in others):
            return None
        digest = hashlib.blake2b(digest_size=16)
        for name in others:
            digest.update(_values_digest(self[name]).encode())
        return digest.hexdigest()

    def _analysis_state(self, source: str, verb: str,
                        params: Mapping[str, Any] | None = None) -> Any:
        """The fingerprint of what `verb` would read from `source` now.

        Settings, never timestamps: the badge must appear exactly when
        the numbers would differ, and survive a save and a load.
        `params` is the recipe's, for a verb that reads a second
        object named there.
        """
        from dataclasses import asdict

        reads = self._VERB_READS.get(verb)
        obj = self.get(source)
        if reads is None or obj is None:
            return None
        if reads in ('pair', 'pair+model'):
            other = self.get((params or {}).get('shapes'))
            if other is None:
                return None
            import hashlib

            digest = hashlib.blake2b(digest_size=16)
            arrays = [obj.abscissa, obj.ordinate, other.shape_matrix,
                      other.frequency]
            if reads == 'pair+model':
                arrays += [other.damping, other.modal_mass]
            for array in arrays:
                digest.update(np.ascontiguousarray(array).tobytes())
            digest.update(','.join(obj.response_dof).encode())
            digest.update(','.join(other.coordinate).encode())
            table = self.get((params or {}).get('table'))
            if isinstance(table, ChannelTable):
                # the channels the FRFs are between (2026-11-11)
                for column in (table.dof_strings(), table.roles(),
                               table.types()):
                    digest.update('|'.join(column).encode())
            return ('content', digest.hexdigest())
        if reads == 'sources':
            import hashlib

            digest = hashlib.blake2b(digest_size=16)
            for each in (params or {}).get('sources', [source]):
                other = self.get(each)
                if other is None:
                    return None
                digest.update(_values_digest(other).encode())
            return ('sources', digest.hexdigest())
        if reads == 'elements':
            return ('elements', _elements_digest(obj, self.get((params or {}).get('geometry'))))
        if reads == 'stress':
            digest = _stress_digest(self, source, (params or {}).get('response'))
            return None if digest is None else ('content', digest)
        if reads == 'stresses':
            field = self.get((params or {}).get('field'))
            if not isinstance(obj, ElementStress) or not isinstance(field, ElementStress):
                return None
            return ('content', _array_digest(each for held in (obj, field) for each in
                                             (held.rms, held.volume, held.xyz)))
        if reads == 'model':
            import hashlib

            digest = hashlib.blake2b(digest_size=16)
            for array in (obj.frequency, obj.damping, obj.modal_mass):
                digest.update(np.ascontiguousarray(array).tobytes())
            digest.update(str(obj.mass_unit).encode())
            return ('model', digest.hexdigest())
        if reads in ('averaging', 'averaging+roles'):
            averaging = getattr(obj, 'averaging', None)
            state = None if averaging is None else asdict(averaging)
            resolved = (obj.channel_roles()
                        if reads.endswith('roles')
                        and getattr(obj, 'roles', None) is not None else None)
            if resolved is not None and resolved != obj.channel_roles(
                    stated=False):
                # the composite kind only where the roles differ from the
                # guess: otherwise the fingerprint is the plain averaging
                # one it always was, so an older project opens with
                # nothing stale, and stating what the guess already said
                # (an import seeding from its table) changes nothing
                return ('averaging+roles',
                        {'averaging': state,
                         'roles': sorted([dof, quantity, role] for
                                         (dof, quantity), role
                                         in resolved.items())})
            return ('averaging', state)
        if reads == 'transform':
            averaging = getattr(obj, 'averaging', None)
            return ('transform', None if averaging is None else asdict(averaging))
        if reads == 'filtering':
            filtering = getattr(obj, 'filtering', None)
            return ('filtering', None if filtering is None
                    else asdict(filtering))
        if reads == 'sine_extraction':
            setting = getattr(obj, 'sine_extraction', None)
            # `chosen` is what the automatic found, not a choice: a
            # fingerprint that moved when the data answered would
            # badge a result for having been computed
            return ('sine_extraction', None if setting is None else
                    (setting.cycles, setting.target_db, setting.refine))
        if reads == 'truncation':
            truncation = getattr(obj, 'truncation', None)
            return ('truncation', None if truncation is None
                    else asdict(truncation))
        if reads == 'shocks':
            shocks = getattr(obj, 'shocks', None) or ()
            return ('shocks', tuple((float(s.start), float(s.duration))
                                    for s in shocks))
        if reads == 'signal':
            return ('signal', _signal_source_digest(obj))
        if reads == 'rigid':
            import hashlib

            properties = getattr(obj, 'mass_properties', None)
            digest = hashlib.blake2b(digest_size=16)
            for field in ('node_id', 'node_xyz', 'node_disp_cs',
                          'cs_id', 'cs_matrix'):
                digest.update(np.ascontiguousarray(
                    getattr(obj, field)).tobytes())
            return ('rigid', {
                'properties': (None if properties is None
                               else asdict(properties)),
                'nodes': digest.hexdigest()})
        # content: the source is itself derived (an octave banding of a
        # PSD), so a recompute upstream changes these bytes and the
        # staleness cascades without anyone walking a graph
        import hashlib

        digest = hashlib.blake2b(digest_size=16)
        digest.update(np.ascontiguousarray(obj.abscissa).tobytes())
        digest.update(np.ascontiguousarray(obj.ordinate).tobytes())
        return ('content', digest.hexdigest())

    def stale(self) -> dict[str, str]:
        """{derived name: reason} for every derived object whose source's
        settings or values have changed since it was computed.

        An object whose source is gone, or whose provenance records no
        state to compare, is not reported.
        """
        # one source's digest for all that was computed from it
        values: dict[tuple[str, str], str | None] = {}
        said = {name: self._stale_reason(name, values) for name in self.provenance}
        return {name: reason for name, reason in said.items() if reason}

    def _stale_reason(self, name: str, values: dict[tuple[str, str], str | None]) -> str:
        """The reason `stale` gives for one object, '' for one it does not report; `values` keeps
        the digests of sources already read."""
        record = self.provenance.get(name) or {}
        if name not in self or record.get('source') not in self:
            return ''
        now = self._analysis_state(record['source'], record['verb'],
                                   record.get('params'))
        was = record.get('state')
        if was is None or now is None:
            return ''
        if _state_tuple(now) != _state_tuple(was):
            return _state_story(was, now)
        if record.get('source_print') is not None:
            key = (record['source'], record['verb'])
            if key not in values:
                values[key] = self._source_values(*key)
            if values[key] not in (None, record['source_print']):
                return "its source's values have changed"
        elif record.get('others_print') is not None:
            others = self._others_values(record['source'], record['verb'],
                                         record.get('params') or {})
            if others not in (None, record['others_print']):
                return "the values of one of its sources have changed"
        return ''

    def stale_behind(self, names: Iterable[Any]) -> dict[str, str]:
        """`stale` of these objects and of what each was computed from, back to
        the first record, and of nothing else in the project.

        Parameters
        ----------
        names : iterable of str
            The objects.

        Returns
        -------
        dict
            {name: reason} for each of them, and each object behind one, that is
            out of date.
        """
        values: dict[tuple[str, str], str | None] = {}
        out: dict[str, str] = {}
        waiting, seen = [str(each) for each in names], set()
        while waiting:
            name = waiting.pop(0)
            if name in seen:
                continue
            seen.add(name)
            reason = self._stale_reason(name, values)
            if reason:
                out[name] = reason
            source = (self.provenance.get(name) or {}).get('source')
            if source:
                waiting.append(source)
        return out

    def refresh_refusal(self, name: Any) -> str:
        """Why `refresh` would not recompute an object, '' when it would.
        A menu asks this before it offers the refresh.

        Parameters
        ----------
        name : str or object
            The object.

        Returns
        -------
        str
            The reason, in a sentence with no full stop.
        """
        name = self.name_of(name)
        try:
            self.check_not_issued(name)
        except ValueError as error:
            return str(error)
        record = self.provenance.get(name)
        if record is None or record['verb'] not in _RECOMPUTE:
            made = next(((of, k + 1) for of, held in self.items()
                         if isinstance(held, DerivationRecord)
                         for k, step in reversed(list(enumerate(held.steps)))
                         if any(held.aliases.get(entry['name'], entry['name']) == name
                                for entry in step['produced'])), None)
            if made is not None:
                return (f'{name!r} is what step {made[1]} of {made[0]!r} made; do that step '
                        'again there')
            if record is not None:
                return (f'{name!r} is made again by the operation that made it, with what it '
                        'was given then')
            return f'{name!r} records no derivation to re-run'
        if record['source'] not in self:
            return f"{name!r} was computed from {record['source']!r}, which is gone"
        return ''

    def refresh(self, name: Any) -> str:
        """Recompute a derived object in place, under its own name.

        What was set on the object itself (its comparison scale, its run
        identity) is kept. Links, the report's
        figures and the grids all refer to the object by name, so replacing the value under that name keeps
        every reference correct. Objects derived from this one then
        become stale by content, and are refreshed one at a time or all
        together with `refresh_stale`, never automatically. An object
        with no recorded derivation, or whose source is gone, raises
        ValueError, and so does an issued specification: what its sources
        are now belongs in its next revision.

        Parameters
        ----------
        name : str or object
            The derived object to recompute, in place and under
            its own name.

        Returns
        -------
        str
            The name refreshed.
        """
        name = self.name_of(name)
        refusal = self.refresh_refusal(name)
        if refusal:
            raise ValueError(refusal)
        record = self.provenance[name]
        source = record['source']
        verb, params = record['verb'], record.get('params', {})
        rebuilt = _RECOMPUTE[verb](self, source, params)
        self._carry_label(rebuilt, [source], (verb, params))
        # what was set on the object itself is the user's, not the
        # recipe's: a comparison scale lost on a refresh put a -6 dB run
        # back on detection and the report read it as an under-test
        # (Brandon, 2026-11-18)
        was = self[name]
        for setting in _HELD_ON_REFRESH:
            value = getattr(was, setting, None)
            if value is not None and hasattr(rebuilt, setting):
                setattr(rebuilt, setting, value)
        self[name] = rebuilt
        record['state'] = self._analysis_state(source, verb, params)
        record.pop('source_print', None)
        values = self._source_values(source, verb)
        if values is not None:
            record['source_print'] = values
        record.pop('others_print', None)
        values = self._others_values(source, verb, params)
        if values is not None:
            record['others_print'] = values
        self._keep_origins(name, [source], (verb, params))
        return name

    def refresh_stale(self) -> list[str]:
        """Refresh every stale object, sources before the objects derived
        from them, until nothing is stale. Returns the names refreshed.
        An issued specification stays as it was issued, and stale.

        This is the refresh on the project's row in the tree.
        """
        done: list[str] = []
        # bounded: each pass refreshes at least one or stops, and a
        # refresh can only newly stale things derived from it
        for _ in range(len(self.provenance) + 1):
            waiting = [name for name in self.stale() if self.issued_as(name) is None]
            if not waiting:
                break
            for name in self.ordered_names():
                if name in waiting:
                    done.append(self.refresh(name))
        return done

    # ---- the file ----------------------------------------------------------

    def save(self, path: str | os.PathLike, compress: bool = False,
             overwrite: bool = False, **options: Any) -> str:
        """Write the whole project to one file: `.hforge`, `.mat` for the
        same layout in a MATLAB file, or `.h5` for the Engineering
        Sciences Common Data Format.

        The file is written beside the old one and takes its place whole
        (`io.atomic.replacing`), so a save stopped at any point leaves the
        old file as it was. A file that somebody else saved since this
        project opened it, or last saved to it, is not written over: the
        save is refused (`io.atomic.FileChanged`) and nothing is written.
        Save to another path, open the file again, or pass `overwrite`. What a
        `.mat` or ESCDF file has no place for (`left_out_of`) is said in a
        warning and in `file_notes`.

        A project with an id (`identity`) that is saved to another file than
        its own is another project from then on, and the new file has an id of
        its own: the old one stays behind with what it holds, and what is done
        next is not of it. The id stays where nothing stays behind, for a
        project in no file yet and for one whose file was renamed or moved.

        Parameters
        ----------
        path : str or os.PathLike
            Where to write the file. A `.mat` suffix writes the project
            as MATLAB structs (`io.matlab`), and `.h5`, `.hdf5` or
            `.escdf` writes the standard's types with each object stored
            whole in an attachment (`io.escdf_objects`). Any other
            suffix writes a `.hforge` file, with `.hforge` added when the
            path does not end in it. A `.vdyn` path raises ValueError:
            `.vdyn` files are opened, never written.
        compress : bool, optional
            For a `.hforge` file, write the large arrays with gzip, for
            archiving: a file with quiet stretches shrinks by most of its
            size, a continuous random record by about a tenth, and the
            save takes longer (`io.native.compressed`). ValueError for
            any other format.
        overwrite : bool, optional
            Save over the file even when it changed since this project
            opened or last saved it. The journal says that it was done.
        **options
            Passed to the MATLAB or ESCDF writer, for example an ESCDF
            file's `created_by`. Not used for a `.hforge` file.

        Returns
        -------
        str
            The path written.
        """
        from .io import atomic, export_file
        from .io.escdf_objects import SUFFIXES
        from .io.native import hforge_path

        text = str(path)
        exchanged = text.lower().endswith(('.mat', *SUFFIXES))
        if compress and exchanged:
            raise ValueError('compress applies to a .hforge file; the .mat and '
                             'ESCDF writers do not compress')
        written = text if exchanged else hforge_path(text)
        target = os.path.abspath(os.path.expanduser(written))
        key = atomic.key_of(target)
        known, before = self._known_files.get(key), 'since this project opened or last saved it'
        if known is None:
            # a file named for the first time is replaced as asked; one that came to be, or
            # changed, while this save waited its turn is not the one that was meant
            known, before = atomic.held(target), 'while this save was being made'
        now: list[atomic.Held | None] = []
        own = self.identity

        def ready(partial: str) -> None:
            if not overwrite:
                atomic.check(target, known, before)
            now.append(atomic.held(partial))

        with atomic.in_turn(target):
            over = None
            try:
                atomic.check(target, known, before)
            except atomic.FileChanged as changed:
                if not overwrite:
                    self._changed_files[key] = changed
                    raise
                over = changed
            if (own and self.file and atomic.key_of(self.file) != key
                    and (exchanged or not atomic.gone(self.file))):
                self.identity = uuid.uuid4().hex
            try:
                left = self.left_out_of(target)
                self._say([*atomic.clean(target), *(
                    [f'{os.path.basename(target)} does not hold ' + '; '.join(left) + '. Save the '
                     'project as .hforge to keep all of it'] if left else [])])
                if text.lower().endswith('.mat'):
                    export_file(self, text, before=ready, **options)
                elif exchanged:
                    # by name: the writer's own suffix is `.h5`, and picking by
                    # suffix would refuse the other two it keeps
                    export_file(self, text, format='escdf', before=ready, **options)
                else:
                    kept = self._kept_references(target)
                    self._write(target, kept, compress, ready)
                    # an object edited since it was read is in this file now, whole
                    for name in set(self.references) - set(kept):
                        del self.references[name]
                        del self._reference_prints[name]
                    self.file = target
            finally:
                if self.file != target:
                    self.identity = own             # nothing was saved, or an exchange file was
            if now[0] is not None:
                # the disk answers for a file that is there, so its key is asked for now
                self._known_files[atomic.key_of(target)] = now[0]
                atomic.saved_by(target, now[0], 'another window of this program')
        self._journal_changed_file(key, target, over)
        return written

    def save_copy(self, path: str | os.PathLike, compress: bool = False) -> str:
        """Write the whole project to a `.hforge` file of its own and stay
        with the file the project has: for a copy to keep or hand on.
        Neither `file` nor what a later `save` compares against changes, and a
        copy replaces an earlier one at the same path without asking.

        Parameters
        ----------
        path : str or os.PathLike
            Where to write the copy, `.hforge` added when missing.
        compress : bool, optional
            As for `save`.

        Returns
        -------
        str
            The path written.
        """
        from .io import atomic
        from .io.native import hforge_path

        written = hforge_path(str(path))
        target = os.path.abspath(os.path.expanduser(written))
        with atomic.in_turn(target):
            atomic.clean(target)
            self._write(target, self._kept_references(target), compress)
        return written

    def _write(self, path: str, kept: dict[str, Reference], compress: bool,
               before: Callable[[str], None] | None = None) -> None:
        from .io import save_test

        save_test(path, self.name, dict(self),
                  active_geometry=self.active_geometry,
                  project_type=self.project_type, object_groups=self.object_groups,
                  provenance=self.provenance, projections=self.projection_records(),
                  data_index=self.data_index.records(), compress=compress,
                  references={**kept, **self.unresolved}, before=before,
                  display_units=self.display_units, made_from=self.made_from,
                  details=project_details.kept(self), tests=self._tests)

    def _say(self, notes: Sequence[str]) -> None:
        """Say what opening or saving a file found beside it: a warning in a
        script, and `file_notes` for a front end to show."""
        from .io import ImportNote

        self.file_notes = list(notes)
        for note in notes:
            warnings.warn(ImportNote(note), stacklevel=3)

    def _journal_changed_file(self, key: str, target: str, over: Any) -> None:
        """What was chosen after a save was refused because the file had
        changed: another name, or saving over it. (Opening it again starts a
        project of its own, whose journal says so.)"""
        if over is not None:
            who = f' by {over.who}' if over.who else ''
            self.journal.append(f'# saved on purpose over {target}, as it was changed{who} '
                                f'{over.when:%Y-%m-%d %H:%M:%S}')
        else:
            for other, changed in self._changed_files.items():
                if other != key:
                    self.journal.append(f'# saved under another name, as {changed.path} was '
                                        f'changed {changed.when:%Y-%m-%d %H:%M:%S}')
        self._changed_files.clear()

    def _kept_references(self, target: str) -> dict[str, Reference]:
        """The references a save to `target` writes: each object still
        as it was read from its file. One edited since, and one whose
        file is `target` itself, which the save replaces, are written
        whole."""
        from .io.native import fingerprint

        kept = {}
        for name, reference in self.references.items():
            if name not in self:
                continue
            if (os.path.normcase(reference.path) == os.path.normcase(target)
                    or os.path.exists(target) and os.path.exists(reference.path)
                    and os.path.samefile(reference.path, target)):
                continue
            if fingerprint(self[name]) == self._reference_prints[name]:
                kept[name] = reference
        return kept

    @classmethod
    def open(cls, path: str | os.PathLike) -> Project:
        """Read a project from a `.hforge`, an older `.vdyn`, a
        `.mat` or an ESCDF `.h5` (`.hdf5`, `.escdf`) file, or from a
        control run's folder (or its `run.json`), which opens as the
        `.hforge` file it converts to inside the folder, converted first
        when there is none or the run has changed since
        (`io.run_convert.converted`).

        The journal starts over with the one line that opens the file. A
        file holding a single object rather than a project raises
        SingleObjectFile, a ValueError.
        """
        from .io import atomic, import_file, load, run_convert, run_folder
        from .io.escdf_objects import SUFFIXES

        said: list[str] = []
        if run_folder.folder_of(path) is not None:
            # a control run's folder opens as the project file it
            # converts to, which is where the project saves
            path = run_convert.converted(path, notes=said)
        where = os.path.abspath(os.path.expanduser(str(path)))
        notes = [*said, *atomic.clean(where)]
        # as it is before the read: whatever changes it from here on is
        # another's work
        known = atomic.held(where)
        loaded = (import_file(str(path))
                  if str(path).lower().endswith(('.mat', *SUFFIXES))
                  else load(str(path)))
        if isinstance(loaded, Project):
            for name in [each for each in loaded if shown_name(each) != each]:
                called = loaded.rename(name, loaded._unique(name, loaded._named_missing()))
                notes = [*notes, (f'An object is called {called} here: its name in the file '
                                  'holds characters that cannot be shown')]
            # whatever the loader did on the way — construct, add,
            # link — the session's story starts here: one line that
            # reproduces this state exactly
            loaded.journal = [
                f'project = hertzforge.Project.open({str(path)!r})']
            loaded.file = where
            if known is not None:
                loaded._known_files[atomic.key_of(where)] = known
            loaded._split_revisions()
            loaded.journal = loaded.journal[:1]
            loaded._say(notes)
            return loaded
        raise SingleObjectFile(f'{path} holds a single object, not a project')

    def _journal_arg(self, value: Any) -> str:
        """One argument as the source text a script would pass.

        An object handed to a verb — `project.basis.time_history` —
        is not eval-able by repr, but its *name* is what the verb
        resolves it to and what a script would say; everything plain
        reprs as itself.
        """
        from .units import SYSTEMS, UnitSystem

        if isinstance(value, os.PathLike):
            return repr(str(value))
        if isinstance(value, UnitSystem) and SYSTEMS.get(value.name) is value:
            return f'hertzforge.units.SYSTEMS[{value.name!r}]'
        if isinstance(value, (str, int, float, bool, type(None),
                              tuple, list, dict, View)):
            return repr(value)
        try:
            return repr(self.name_of(value))
        except (KeyError, ValueError):
            return repr(value)

    @contextlib.contextmanager
    def journal_as(self, line: str | None) -> Iterator[None]:
        """Record a stretch of front-end work as the one line that
        replays it.

        The app imports a file by building the objects itself and
        adding them one at a time. Journaled verb by verb, that stretch
        would be lines that do not replay, when the accurate record is
        the single `import_file` call a script would make. Inside the
        stretch, verbs record nothing, the same as verbs called from
        other verbs, and the line is added only when the stretch
        finishes without an error.

        Parameters
        ----------
        line : str or None
            The line that replays the stretch, or None to record
            nothing.

        Returns
        -------
        None
        """
        self._journal_depth += 1
        try:
            yield
        finally:
            self._journal_depth -= 1
        if line is not None:
            self.journal.append(line)

    def record_setting(self, target: Any, attribute: str,
                       value: Any) -> None:
        """Journal a settings write the way a script would make it.

        The app stores analysis settings by assignment (a dragged
        averaging span, a filter corner, the shock windows), and those
        writes are part of the session as much as any verb. A repeated
        write to the same attribute replaces its own last line, so a
        setting adjusted many times leaves one assignment, not a line
        for each change. An object not in the project is ignored.

        Parameters
        ----------
        target : str or object
            The object written to, by name or as the object.
        attribute : str
            Which settings attribute was stored.
        value : Any
            What was stored. Its repr must rebuild it, as every settings
            dataclass in hertzforge does.

        Returns
        -------
        None
        """
        try:
            name = self.name_of(target)
        except (KeyError, ValueError):
            return                     # not (or no longer) in the project
        prefix = f'project[{name!r}].{attribute} = '
        line = prefix + repr(value)
        if self.journal and self.journal[-1].startswith(prefix):
            self.journal[-1] = line
        else:
            self.journal.append(line)

    def record_call(self, target: Any, method: str, *args: Any,
                    settle: bool = False, **kwargs: Any) -> None:
        """Journal a method call on an object the way a script would make
        it.

        This is for object methods that are not Project verbs, such as a
        line added to a geometry or a photo renamed, so the console
        shows every change made in the session. An object not in the
        project is ignored.

        Parameters
        ----------
        target : str or object
            The object acted on, by name or as the object.
        method : str
            The method a script would call.
        *args : Any
            The call's arguments. Their reprs must rebuild them.
        settle : bool, default False
            Replace the last line when it was the same call (the same
            object, method, positional arguments and keyword names, with
            only the keyword values different), so a gesture adjusted
            again leaves one line, not one per adjustment.
        **kwargs : Any
            Keyword arguments, under the same rule as `args`.

        Returns
        -------
        None
        """
        # Brandon, 2026-08-30: adding a line said nothing in the console.
        try:
            name = self.name_of(target)
        except (KeyError, ValueError):
            return
        shown = [self._journal_arg(a) for a in args]
        key = (name, method, tuple(shown), tuple(kwargs))
        shown += [f'{word}={self._journal_arg(value)}'
                  for word, value in kwargs.items()]
        line = f'project[{name!r}].{method}({", ".join(shown)})'
        last = self._settling
        if (settle and last is not None and last[0] == key
                and self.journal and self.journal[-1] == last[1]):
            self.journal[-1] = line
        else:
            self.journal.append(line)
        self._settling = (key, line) if settle else None

    #: what a settings repr needs in scope, added to `session_script`
    #: only when a journal line uses it
    _SCRIPT_IMPORTS: ClassVar[tuple[tuple[str, str], ...]] = (
        ('Averaging(', 'from hertzforge.core.averaging import Averaging'),
        ('Filtering(', 'from hertzforge.core.filters import Filtering'),
        ('SineExtraction(',
         'from hertzforge.core.sine import SineExtraction'),
        ('Truncation(', 'from hertzforge.core.truncate import Truncation'),
        ('Shock(', 'from hertzforge.core.shocks import Shock'),
        ('Segment(',
         'from hertzforge.core.replication_segments import Segment'),
        ('Photos(', 'from hertzforge.core.photos import Photos'),
        ('MassProperties(',
         'from hertzforge.core.rigid import MassProperties'),
        ('View(', 'from hertzforge import View'),
        ('SpecificationDraft(',
         'from hertzforge.core.author import SpecificationDraft'),
        ('np.array(', 'import numpy as np'),
        ('hertzforge.core.sweep_rate.',
         'import hertzforge.core.sweep_rate'),
        ('hertzforge.service.ops_environment.',
         'import hertzforge.service.ops_environment'),
        ('GroupProperties(',
         ('from hertzforge.core.fem import RIGID, GroupProperties, '
          'Material, Section')),
    )

    def session_script(self) -> str:
        """This session's changes to the project as a runnable Python
        script.

        It is the journal under the imports it needs: every verb that
        ran and every setting stored, whether clicked in the app or
        called from a script, as the line that reproduces it. A session
        worked up by hand can then be replayed, adapted or kept. Reads
        and refused calls are left out, because the script records what
        changed the project, and a verb that raised changed nothing.

        Returns
        -------
        str
            A Python script; running it rebuilds this session's
            project from the same inputs.
        """
        head = ['import hertzforge']
        head += [imported for token, imported in self._SCRIPT_IMPORTS
                 if any(token in line for line in self.journal)]
        return '\n'.join([*head, '', *self.journal])


def _journaled(verb, name=None):
    """Record a successful verb call as the line that would replay it,
    under `name` when given (a private step journaled as its verb).

    After success, never before: a refused verb changed nothing, and a
    script replaying the session must not replay the refusal. The
    depth guard keeps a verb that calls other verbs — merge removes,
    adds and links; refresh recomputes — down to the one line the user
    could have typed.
    """
    import functools

    @functools.wraps(verb)
    def recorded(self, *args, **kwargs):
        self._journal_depth += 1
        try:
            result = verb(self, *args, **kwargs)
        finally:
            self._journal_depth -= 1
        if not self._journal_depth:
            # `add` takes the object itself, and an object built in
            # this session has no source text to replay it from — the
            # honest line is a comment, so the reader sees the gap and
            # exec skips it, rather than a plausible call that adds
            # the wrong thing (name_of would have resolved the object
            # to its own just-added name).
            plain = (str, int, float, bool, type(None))
            unsayable = (verb.__name__ == 'add' and len(args) > 1
                         and not isinstance(args[1], plain))
            if unsayable:
                built = (f'<{type(args[1]).__name__} built in '
                         'this session>')
                shown = [self._journal_arg(args[0]), built]
            else:
                shown = [self._journal_arg(a) for a in args]
            # a callback — the window's progress bar — is this session's,
            # not the script's: a replay has no bar to feed, and the
            # line reads as the user could have typed it (2026-10-01)
            shown += [f'{key}={self._journal_arg(value)}'
                      for key, value in kwargs.items()
                      if not callable(value)]
            called = name or verb.__name__
            line = f'project.{called}({", ".join(shown)})'
            if unsayable:
                line = f'# {line} — not replayable'
            # the sheet edits a specification live, one verb call per
            # keystroke (2026-09-06): a run of edits on one object
            # settles to the line that stands, as a nudged setting
            # does in `record_setting`, rather than a line per key
            prefix = (f'project.{called}({shown[0]}, '
                      if called in _SETTLING and shown else None)
            if (prefix and kwargs.get('replace') and self.journal
                    and self.journal[-1].startswith(prefix)
                    and self.journal[-1].endswith(', replace=True)')):
                self.journal[-1] = line
            else:
                self.journal.append(line)
        return result
    return recorded


#: verbs whose consecutive calls on one object replace their own last
#: journal line — the live edits of an editor, not acts in sequence
_SETTLING = frozenset({'author_specification'})


#: every verb that changes the project, or writes one of its outputs —
#: what the journal records. Reads (names, stale, table) say nothing a
#: script needs to replay. Wrapped in one pass rather than decorated at
#: thirty definition sites, so the list of what journals is one list.
def _has_both_sides(history) -> bool:
    """Whether a history's roles give an FRF something to estimate."""
    return bool(history.reference_channels()) and bool(
        history.response_channels())


def _table_identities(table, history) -> list:
    """Each channel-table row as the (DOF, quantity) channel it names,
    or None where it names none of `history`'s channels; with no
    history, each row's own (DOF, type). `ChannelTable.identities`
    holds the rule."""
    return table.identities(history)


def _is_time(project, obj):
    return isinstance(obj, TimeHistory)


def _own_axes(axes: Mapping[int, Any]) -> dict[int, Any]:
    """Those of `axes` that say how a sensor is turned. A node measured along the global axes,
    as in a geometry that gives positions alone, says where it is and not how a sensor there is
    turned: it keeps the axes the data gives it."""
    return {node: rows for node, rows in axes.items()
            if not np.allclose(rows, np.eye(3), rtol=0.0, atol=1e-12)}


def _reads_rigid_motion(project, obj):
    """A time history with more translations of one quantity than a rigid
    body has motions (`core.motion_geometry`): fewer cannot tell the six
    from anything else."""
    from .core.data import parse_dof
    from .core.motion_geometry import MOTIONS, QUANTITIES

    if not isinstance(obj, TimeHistory):
        return False
    counts: dict[str, set] = {}
    for dof, dimension in zip(obj.response_dof, obj.ordinate_dim, strict=True):
        node, direction = parse_dof(dof)
        if dimension in QUANTITIES and node is not None and direction.rstrip('+-') in ('X', 'Y', 'Z'):
            counts.setdefault(dimension, set()).add((node, direction.rstrip('+-')))
    return any(len(found) > MOTIONS for found in counts.values())


def _has_dims(obj, wanted):
    return isinstance(obj, TimeHistory) and bool(
        {obj.known_dim(i) for i in range(obj.num_records)} & wanted)


def _has_measured_points(project, obj) -> bool:
    """Whether a geometry holds points measured on accelerometers
    (`io.point_files`), which `create_sensors` fits."""
    from .core.geometry import MEASURED_POINT

    return isinstance(obj, Geometry) and bool(
        np.any(np.asarray(obj.elem_type, dtype=np.int64) == MEASURED_POINT))


def _plannable(project, obj) -> bool:
    """Whether a shape set can plan a test's instrumentation: it has a
    mode above 0 Hz and is drawn on a geometry with solids, plates or
    beams to place sensors on."""
    from .core.geometry import ELEMENT_TYPES

    if not isinstance(obj, ShapeSet) or not np.any(np.asarray(obj.frequency) > 0):
        return False
    try:
        found = project.geometry_for(project.name_of(obj))
    except (KeyError, ValueError, TypeError):
        return False
    if found is None:
        return False
    kinds = {ELEMENT_TYPES.get(int(code), ('', 0, ''))[2]
             for code in np.unique(found[1].elem_type)}
    return bool(kinds & {'volume', 'face', 'line'})


def _two_shape_sets(project, obj):
    return isinstance(obj, ShapeSet) and sum(
        isinstance(other, ShapeSet) for other in project.values()) >= 2


def _integrable(project, obj):
    from .core.filters import INTEGRATED

    return _has_dims(obj, INTEGRATED.keys())


def _differentiable(project, obj):
    from .core.filters import DIFFERENTIATED

    return _has_dims(obj, DIFFERENTIATED.keys())


#: verb → does it apply to this object — the one applicability table,
#: read by `Project.verbs`, which the service asks for the interface
#: (`service.projects.verbs_of`), so the API and the interface cannot disagree about what an object offers.
#: Each predicate mirrors the verb's own cheap refusals (a time history
#: with no acceleration cannot integrate; FRFs need drive channels),
#: never its deep ones — a predicate that re-ran the verb to answer
#: would make asking as expensive as doing.
def _makes_signals(obj: Any) -> bool:
    """Whether a signal can be generated from `obj` (`generate_signal`)."""
    from .core.signals import kinds_for

    return bool(kinds_for(obj))


def _generated_again(source: Any, params: Mapping[str, Any]) -> Any:
    """A generated signal made again from its recorded settings."""
    from .core.signals import SignalSettings, generate

    return generate(source, SignalSettings.from_dict(params))


#: an array up to this size is digested whole, and a longer one by blocks
#: spread over it, so a stale check on a run of any size reads a bounded
#: amount. Every way the core changes a long record reaches the blocks: a
#: rescale, a recompute, or a change of shape.
_DIGEST_WHOLE_BYTES = 1 << 24
_DIGEST_BLOCKS = 256


def _values_digest(obj: Any) -> str:
    """A digest of a data object's abscissa, ordinate and units, the same
    whether the arrays are in memory or mapped from a saved file. The
    coordinates are left out: correcting one follows through to what was
    derived (`Project.rename_dof`) and changes no number."""
    import hashlib

    digest = hashlib.blake2b(digest_size=16)
    for array in (obj.abscissa, obj.ordinate):
        array = np.asarray(array)
        digest.update(repr(array.shape).encode())
        flat = np.ascontiguousarray(array).reshape(-1)
        if flat.nbytes <= _DIGEST_WHOLE_BYTES:
            digest.update(flat.tobytes())
            continue
        block = max(_DIGEST_WHOLE_BYTES // (_DIGEST_BLOCKS * flat.itemsize), 1)
        for start in np.linspace(0, flat.size - block, _DIGEST_BLOCKS,
                                 dtype=np.int64):
            digest.update(flat[start:start + block].tobytes())
    digest.update(repr((obj.ordinate_dim, obj.ordinate_unit,
                        obj.reference_unit)).encode())
    return digest.hexdigest()


def _signal_source_digest(obj: Any) -> str:
    """What a generated signal reads from its source, as a digest: a
    spectrum's lines and levels, a sine specification's tones, a channel
    table's channels, roles and types."""
    import hashlib

    from .core.sine import SineSweepSpecification

    digest = hashlib.blake2b(digest_size=16)
    if isinstance(obj, SineSweepSpecification):
        for tone in obj.tones:
            for array in (tone.frequency, tone.amplitude, tone.segment_rate):
                digest.update(np.ascontiguousarray(array).tobytes())
        digest.update(','.join(obj.response_dof).encode())
    elif isinstance(obj, ChannelTable):
        digest.update('|'.join(obj.dof_strings()).encode())
        digest.update('|'.join(obj.roles()).encode())
        digest.update('|'.join(obj.types()).encode())
    else:
        digest.update(np.ascontiguousarray(obj.abscissa).tobytes())
        digest.update(np.ascontiguousarray(obj.ordinate).tobytes())
        digest.update(','.join(obj.ordinate_dim).encode())
        if isinstance(obj, ShockSpecification):
            # a synthesis puts every point inside the warning band, at
            # the requirement's Q and of its type
            digest.update(f'{obj.q!r}|{obj.kind}'.encode())
            for key in sorted(obj.limits or {}):
                digest.update(key.encode())
                digest.update(np.ascontiguousarray(obj.limits[key]).tobytes())
    return digest.hexdigest()


_VERB_APPLIES: tuple = (
    ('integrate', _integrable),
    ('differentiate', _differentiable),
    ('filter_data', _is_time),
    ('truncate_data', _is_time),
    ('resample', _is_time),
    ('rescale', _is_time),
    ('detect_shocks', _is_time),
    ('compute_spectra', _is_time),
    ('compute_psds', _is_time),
    ('compute_cpsds', _is_time),
    ('compute_srs', _is_time),
    # offered where the roles give both sides: a history with no
    # reference, or none but references and monitors, has nothing to
    # estimate
    ('compute_frfs', lambda p, o: (_is_time(p, o) and _has_both_sides(o))),
    ('compute_multiple_coherence', lambda p, o: (
        _is_time(p, o) and _has_both_sides(o))),
    ('extract_sine', lambda p, o: (_is_time(p, o) and any(
        isinstance(other, SineSweepSpecification)
        for other in p.values()))),
    # a specification bands too, limits and all (Brandon, 2026-09-18)
    ('compute_octave', lambda p, o: isinstance(o, Psd)),
    # a cross-spectral matrix repaired where no signals could have it;
    # the Realizability reading's apply button
    ('make_realizable', lambda p, o: (isinstance(o, Psd)
                                      and o.reference_dof is not None)),
    # what a file could not say: a PSD that is a requirement, and back.
    # A specification with limits is converted too, the limits left
    # out (Brandon, 2026-10-29): the Specification sheet always writes
    # its bands, so a target made there could never become a CPSD
    ('convert_to_specification', lambda p, o: (
        isinstance(o, Psd) and not isinstance(o, Specification))),
    ('convert_to_psd', lambda p, o: isinstance(o, Specification)),
    ('fit_modes', lambda p, o: isinstance(o, Frf)),
    ('transform', lambda p, o: _reads_as(p, o, 'physical')),
    ('expand', lambda p, o: _reads_as(p, o, 'modal')),
    ('generate_rigid_body_modes', lambda p, o: isinstance(o, Geometry)),
    ('generate_signal', lambda p, o: _makes_signals(o)),
    ('synthesize_modal_frfs', lambda p, o: (isinstance(o, ShapeSet)
                                            and o.num_shapes > 0
                                            and not o.is_complex)),
    # modes solved on a model of solids, read as strain and stress element
    # by element (2026-11-22, for the benchmark's stress table)
    ('element_shapes', lambda p, o: _on_solids(p, o)),
    ('compute_element_stress', lambda p, o: _strains_by_mode(p, o)),
    ('compare_element_stresses', lambda p, o: isinstance(o, ElementStress)),
    # a geometry is a model once its element groups say what they are made of
    ('solve_modes', lambda p, o: (isinstance(o, Geometry)
                                  and bool(o.group_properties))),
    # finite element modes on a model to put sensors on (Brandon,
    # 2026-10-21, Plan Instrumentation)
    ('plan_instrumentation', _plannable),
    # points measured on accelerometers with a measuring arm, to make the
    # test geometry and channel table of (Brandon, 2026-11-16)
    ('create_sensors', _has_measured_points),
    # sensors placed by the rigid motion they measured (Brandon, 2026-11-24)
    ('geometry_from_motion', _reads_rigid_motion),
    ('orientations_from_motion', _reads_rigid_motion),
    # a layout read from motion, to set at the size and in the frame of a geometry that
    # holds some of its nodes
    ('align_layout', lambda p, o: isinstance(o, Geometry) and o.inferred is not None),
    # coincident nodes matter to connectivity, so a geometry of elements;
    # a sensor layout of bare nodes has none to tie
    ('merge_coincident_nodes', lambda p, o: (isinstance(o, Geometry)
                                             and len(o.elem_conn) > 0)),
    # a model of solids, its inside dropped to make the file smaller
    ('remove_internal_nodes', lambda p, o: (isinstance(o, Geometry) and _has_solids(o))),
    # where parts meshed apart meet, the step before the merge
    ('align_meshes', lambda p, o: (isinstance(o, Geometry)
                                   and len(o.elem_conn) > 0)),
    # surfaces to mate: two element groups or more; the app offers it on
    # the groups picked, as it does the merge (2026-10-20)
    ('mate_surfaces', lambda p, o: (isinstance(o, Geometry)
                                    and len(o.group_id) > 1 and len(o.elem_conn) > 0)),
    # solids go into any geometry, an empty one above all (2026-10-11;
    # Add Plane and Add Block, which put elements straight in, retired
    # 2026-10-26 for plates and blocks meshed by Mesh Solids)
    ('add_solid_block', lambda p, o: isinstance(o, Geometry)),
    ('add_solid_cylinder', lambda p, o: isinstance(o, Geometry)),
    ('add_solid_cone', lambda p, o: isinstance(o, Geometry)),
    ('add_solid_sphere', lambda p, o: isinstance(o, Geometry)),
    ('add_solid_section', lambda p, o: isinstance(o, Geometry)),
    ('add_solid_plate', lambda p, o: isinstance(o, Geometry)),
    ('add_solid_disk', lambda p, o: isinstance(o, Geometry)),
    ('set_view', lambda p, o: isinstance(o, Geometry)),
    # a channel table takes rows, an empty one above all (2026-10-22)
    ('add_channels', lambda p, o: isinstance(o, ChannelTable)),
    # a channel table's control channels, or a specification to edit;
    # a shape set's modal coordinates came off the bar (Brandon,
    # 2026-10-22), and a script can still write one through the verb
    ('author_specification', lambda p, o: isinstance(
        o, (Specification, ChannelTable))),
    ('project_onto_basis', _two_shape_sets),
    ('expand_modes', _two_shape_sets),
    ('match_modes', _two_shape_sets),
    ('merge', lambda p, o: any(type(other) is type(o) and other is not o
                               for other in p.values())),
)


def _has_solids(geometry) -> bool:
    """Whether a geometry holds a solid element."""
    from .core.geometry import ELEMENT_TYPES

    return any(ELEMENT_TYPES[int(code)][2] == 'volume' for code in np.unique(geometry.elem_type))


def _dof_nodes(obj) -> set[int]:
    """The nodes an object's DOFs name: a record's responses and
    references, a shape set's coordinates — what a node deleted or moved
    under data would leave pointing nowhere."""
    from .core.data import parse_dof

    found = set()
    for dofs in (getattr(obj, 'response_dof', None), getattr(obj, 'reference_dof', None),
                 getattr(obj, 'coordinate', None)):
        for dof in dofs if dofs is not None else ():
            node, _direction = parse_dof(dof)
            if node is not None:
                found.add(node)
    return found


@functools.cache
def _first_words(doc):
    """A docstring's first paragraph on one line. Kept, since every object is asked for its verbs
    at each request."""
    return ' '.join(inspect.cleandoc(doc).split('\n\n', 1)[0].split())


def _reads_as(project, obj, direction):
    """Whether some shape set in the project reads `obj` as physical
    (transformable) or modal (expandable) — the applicability of a
    two-object verb, answered against every partner available."""
    if not isinstance(obj, DataArray):
        return False
    return any(_goes(obj, other, direction)
               for other in project.values() if isinstance(other, ShapeSet))


def _goes(data, shapes, direction):
    """Whether `data` transforms through `shapes` the given way. Modal
    is wider than reading as modal: a history of forces with modal
    responses appended reads physical, and its modal records expand."""
    from .core.transform import expands, reads_as

    if shapes.is_complex:
        return False
    if direction == 'modal':
        return expands(data, shapes)
    return reads_as(data, shapes) == direction


def _physical_name(source, result=None):
    """'Run Modal Coordinates' expands to 'Run Physical Responses'; a
    specification to '… Physical Specification'; anything else gets
    the responses suffix."""
    # 'Modal Responses' is the name transforms took until Brandon renamed
    # the act Transform to Modal Coordinates (2026-10-25), and the name
    # Compute Modal Responses gives its result (2026-10-27)
    for suffix in (' Modal Coordinates', ' Modal Responses'):
        if source.endswith(suffix):
            return source[:-len(suffix)] + ' Physical Responses'
    if isinstance(result, Specification):
        return f'{source} at Physical DOFs'
    return f'{source} Physical Responses'


def _pair_reads(project, objects, direction):
    """One data object and one shape set — a geometry may come along
    — and the record reads through the set the given way."""
    data = [o for o in objects if isinstance(o, DataArray)]
    sets = [o for o in objects if isinstance(o, ShapeSet)]
    rest = [o for o in objects
            if not isinstance(o, (DataArray, ShapeSet, Geometry))]
    return (len(data) == 1 and len(sets) == 1 and not rest
            and _goes(data[0], sets[0], direction))


def projection_why(project: Project, source: Any, onto: Any) -> str:
    """Why the shape set `source` cannot be projected onto `onto` (a shape
    set, channel table or geometry), as far as the objects say before
    any node is matched; '' when it can be. The action table greys
    Project out with it, and `project_onto_basis` refuses a geometry
    with it."""
    source, onto = project.name_of(source), project.name_of(onto)
    on_geometry = isinstance(project[onto], Geometry)
    theirs = project.geometry_for(source)
    home = (onto, project[onto]) if on_geometry else project.geometry_for(onto)
    for name, found in ((source, theirs), (onto, home)):
        if found is None:
            return f'{name} has no geometry; link one to it'
    if theirs[1] is home[1]:
        return (f'{source} is on {onto} already' if on_geometry else
                f'Both are on {home[0]}, so there is nothing to project')
    if on_geometry and not home[1].num_nodes:
        return f'{onto} has no nodes'
    return _measured_why(project, source, onto)


def mapping_why(project: Project, source: Any, onto: Any, method: str) -> str:
    """Why `source` cannot be brought onto the DOFs of `onto` by `method`; '' when it
    can. A reduction takes `source`'s modes at `onto`'s DOFs (`projection_why`); an
    expansion fits `source` with the modes of the shape set `onto`, which must hold the
    whole motion at `source`'s nodes. A geometry holds no modes to expand through, and
    the set to expand through is the one picked, never one found by a link: the reason
    names the set linked to the geometry that it could be picked with."""
    if method == 'reduction':
        return projection_why(project, source, onto)
    source, onto = project.name_of(source), project.name_of(onto)
    if isinstance(project[onto], Geometry):
        linked = next((name for name in project.object_group_of(onto) or ()
                       if name != source and isinstance(project.get(name), ShapeSet)
                       and not projection_why(project, name, source)), None)
        return (f'{onto} holds no modes to expand through'
                + (f'; pick {source} with {linked} to expand through its modes'
                   if linked else ''))
    if not isinstance(project[onto], ShapeSet):
        return f'{onto} is not a shape set'
    return projection_why(project, onto, source)


def _measured_why(project: Project, source: str, onto: str) -> str:
    """Why `source` holds too little motion to be projected onto `onto`; '' when it
    holds enough. What a node did not measure would be taken as no motion there, so a set
    held in fewer than three directions is not projected onto a geometry, nor onto a set
    that holds every direction, which is projected onto it instead (`projection_order`)."""
    from .core.correlate import partial_nodes

    partial = partial_nodes(project[source])
    target = project[onto]
    if partial and (isinstance(target, Geometry) or (isinstance(target, ShapeSet)
                                                     and not partial_nodes(target))):
        return (f'{source} has {partial} node{"s" * (partial != 1)} measured in '
                'fewer than three directions')
    return ''


def _geometry_target(project, source, onto):
    """What `project_onto_basis` samples `source` at on the geometry `onto`:
    X, Y and Z at each of its nodes, as a shape set of no modes."""
    why = projection_why(project, source, onto)
    if why:
        raise ValueError(f'{source} cannot be projected onto {onto}: {why}')
    dofs = [f'{int(node)}{axis}+' for node in project[onto].node_id for axis in 'XYZ']
    return ShapeSet([], [], dofs, np.zeros((0, len(dofs))))


def _two_sets_on_two_geometries(project, objects):
    """Two shape sets, each answering to its own geometry — the
    projection samples one model's field at the other's points."""
    if len(objects) != 2 or not all(isinstance(o, ShapeSet) for o in objects):
        return False
    homes = [project.geometry_for(o) for o in objects]
    return (all(home is not None for home in homes)
            and homes[0][1] is not homes[1][1])


def _set_and_table(objects):
    """One real, scaled shape set and one channel table, wherever they live: what a
    state-space model takes (`core.state_space`)."""
    sets = [o for o in objects if isinstance(o, ShapeSet)]
    tables = [o for o in objects if isinstance(o, ChannelTable)]
    return (len(objects) == 2 and len(sets) == 1 and len(tables) == 1
            and not sets[0].is_complex and sets[0].units_defined and not sets[0].unscaled)


def _set_and_table_apart(project, objects):
    """A shape set and a channel table, each answering to its own
    geometry: the model's modes put at the test's channels."""
    sets = [o for o in objects if isinstance(o, ShapeSet)]
    tables = [o for o in objects if isinstance(o, ChannelTable)]
    if len(objects) != 2 or len(sets) != 1 or len(tables) != 1:
        return False
    homes = [project.geometry_for(sets[0]), project.geometry_for(tables[0])]
    return (all(home is not None for home in homes)
            and homes[0][1] is not homes[1][1])


def _expandable_pair(project, objects):
    """Two shape sets on two geometries, one of which can be expanded through the
    other (`mapping_why`)."""
    if not _two_sets_on_two_geometries(project, objects):
        return False
    a, b = objects
    return any(not mapping_why(project, x, y, 'expansion') for x, y in ((a, b), (b, a)))


def _set_and_geometry_apart(project, objects):
    """A shape set and a geometry it is not on, which it holds the whole motion to
    be put on: the set on another model, at every node of the geometry."""
    sets = [o for o in objects if isinstance(o, ShapeSet)]
    geometries = [o for o in objects if isinstance(o, Geometry)]
    if len(objects) != 2 or len(sets) != 1 or len(geometries) != 1:
        return False
    return not projection_why(project, sets[0], geometries[0])


def _mergeable(project, objects):
    from .core.merge import mergeable

    return len(objects) >= 2 and mergeable(list(objects)) is None


#: the verbs that act on a *combination* of objects, with what makes
#: one — the bar's answer for a multi-selection (`selection_verbs`)
def _forces_and_modes(objects: Sequence[Any]) -> bool:
    """One time history holding a force channel, or one CPSD holding a
    force density, and one real shape set (`compute_modal_responses`)."""
    sources = [o for o in objects if isinstance(o, (TimeHistory, Psd))]
    sets = [o for o in objects if isinstance(o, ShapeSet)]
    if len(objects) != 2 or len(sources) != 1 or len(sets) != 1:
        return False
    if sets[0].num_shapes == 0 or sets[0].is_complex:
        return False
    return holds_forces(sources[0])


def _modal_frfs_and_table(project: Any, objects: Sequence[Any]) -> bool:
    """Modal FRFs whose shape set is known beside a channel table with
    a force reference and a motion response: what Expand to Physical
    Responses takes to the FRFs between the table's channels."""
    from .core.validate import modal_coordinate

    frfs = [o for o in objects if isinstance(o, Frf)]
    tables = [o for o in objects if isinstance(o, ChannelTable)]
    if len(objects) != 2 or len(frfs) != 1 or len(tables) != 1:
        return False
    frf, table = frfs[0], tables[0]
    if not all(modal_coordinate(dof) is not None
               for dof in (*frf.response_dof, *frf.reference_dof)):
        return False
    if project.modal_basis(frf) is None:
        return False
    pairs = list(zip(table.roles(), table.types()))
    return (('reference', 'force') in pairs
            and any(role in ('response', 'monitor')
                    and kind in ('acceleration', 'velocity', 'length')
                    for role, kind in pairs))


def holds_forces(data: Any) -> bool:
    """Whether a time history holds a force or modal force channel, or a
    CPSD a force or modal force density: what Compute Modal Responses
    answers."""
    from .core.data import channel_quantities

    if isinstance(data, Psd):
        # the CPSD of forces (Brandon, 2026-10-30), answered line by line
        return any(channel_quantities(data.known_dim(i))[0]
                   in ('force', 'modal_force')
                   for i in range(data.num_records))
    return isinstance(data, TimeHistory) and any(
        dim in ('force', 'modal_force') for dim in data.ordinate_dim)


_SELECTION_APPLIES: tuple = (
    ('compute_modal_responses', lambda p, o: _forces_and_modes(o)),
    ('transform', lambda p, o: _pair_reads(p, o, 'physical')),
    ('expand', lambda p, o: (_pair_reads(p, o, 'modal')
                             or _modal_frfs_and_table(p, o))),
    ('project_onto_basis', lambda p, o: (_two_sets_on_two_geometries(p, o)
                                         or _set_and_table_apart(p, o)
                                         or _set_and_geometry_apart(p, o))),
    # a test's set expanded through a model's modes, the model's set picked with it
    ('expand_modes', lambda p, o: _expandable_pair(p, o)),
    ('match_modes', lambda p, o: (len(o) == 2 and all(
        isinstance(x, ShapeSet) for x in o))),
    # a shape set at a channel table's channels, for Rattlesnake's
    # state-space hardware (Brandon, 2026-10-31)
    ('export_state_space', lambda p, o: _set_and_table(o)),
    ('compute_element_stress', lambda p, o: _stresses(p, o)),
    ('compare_element_stresses', lambda p, o: (len(o) == 2 and all(
        isinstance(x, ElementStress) for x in o))),
    ('merge', _mergeable),
)

#: the verbs that need a partner, so a lone selection is not offered them
PARTNER_VERBS = frozenset(verb for verb, _applies in _SELECTION_APPLIES)


def _solids_take_a_material_alone(geometry: Geometry, groups: Sequence[int]) -> dict:
    """Take a section, a thickness or an orientation off each of these
    element groups that holds solids alone, keeping its material, and
    say what went: {group name: 'a beam section and an orientation'}.

    A group keeps its properties when its part is meshed again, so one
    given a beam's section by mistake gave it to the new bricks too, and
    the solve refused them (Brandon, 2026-10-20: he deleted the mesh and
    meshed again twice, and the round tube came back each time)."""
    from dataclasses import replace

    from .core.geometry import SOLID_FAMILIES
    from .core.mesh import group_families

    cleared = {}
    names = dict(zip((int(g) for g in geometry.group_id), geometry.group_name))
    for group in groups:
        props = geometry.group_properties.get(int(group))
        families = group_families(geometry, int(group))
        if props is None or not families or not families <= SOLID_FAMILIES:
            continue
        went = [what for what, there in (('a beam section', props.section is not None),
                                         ('a thickness', props.thickness is not None),
                                         ('an orientation', props.orientation is not None))
                if there]
        if not went:
            continue
        geometry.group_properties[int(group)] = replace(props, section=None, thickness=None,
                                                        orientation=None)
        label = str(names.get(int(group), '')).strip() or f'element group {group}'
        cleared[label] = ' and '.join([', '.join(went[:-1]), went[-1]] if len(went) > 1
                                      else went)
    return cleared


_JOURNALED_VERBS = (
    'set_details',
    'add', 'import_file', 'remove', 'rename', 'rename_dof', 'link', 'unlink',
    'name_object_group',
    'place', 'set_role', 'set_basis', 'merge', 'set_channel_role',
    'compute_spectra', 'compute_psds', 'compute_cpsds', 'compute_octave',
    'make_realizable',
    'compute_frfs', 'compute_multiple_coherence', 'compute_srs',
    'reprocess_modal_test',
    'detect_shocks', 'filter_data', 'truncate_data', 'resample', 'rescale',
    'filter_histories', 'rescale_histories', 'integrate',
    'differentiate', 'fit_modes', 'generate_rigid_body_modes', 'solve_modes',
    'generate_signal', 'compute_modal_responses', 'synthesize_modal_frfs',
    'element_shapes', 'compute_element_stress', 'compare_element_stresses',
    'plan_instrumentation', 'create_sensors', 'set_sensor', 'set_scan_set',
    'geometry_from_motion', 'orientations_from_motion', 'align_layout',
    'merge_coincident_nodes', 'align_meshes', 'remove_internal_nodes', 'new_geometry',
    'new_channel_table', 'add_channels', 'delete_channels',
    'add_solid_block', 'add_solid_cylinder', 'add_solid_cone',
    'add_solid_sphere', 'add_solid_section', 'add_solid_plate', 'add_solid_disk',
    'add_solid_hole', 'combine_solids',
    'delete_solids', 'separate_solids', 'mesh_solids', 'pattern_solids',
    'copy_solids', 'reorder_solids',
    'edit_solid', 'move_solids', 'delete_elements', 'delete_element_groups',
    'tie_elements', 'mate_surfaces', 'add_mated_surfaces',
    'edit_mated_surfaces', 'delete_mated_surfaces',
    'merge_groups', 'set_view', 'set_comparison_scale',
    'transform_responses', 'follow_averaging',
    'convert_to_specification', 'convert_to_psd',
    'author_specification', 'scale_levels', 'derive_specification',
    'new_environment', 'new_component', 'new_region', 'edit_event', 'add_source', 'take_changed_source',
    'start_derivation', 'append_step', 'issue_derivation',
    'transform', 'expand', 'project_onto_basis', 'set_projection', 'expand_modes',
    'match_modes',
    'extract_sine', 'refresh', 'refresh_stale', 'work_up',
    'compare_time_histories', 'set_time_comparison_window', 'set_time_comparison_pairs',
    'generate_report', 'report_features', 'report_section',
    'report_test_date', 'predict', 'report_prediction', 'export_report',
    'index_file', 'unindex_file', 'verify_data_index', 'report_check_block',
    'index_run_log_files',
    'attach_run_log', 'detach_run_log', 'refresh_run_log',
    'report_identity', 'amend_report',
    'set_run_identity', 'report_runs', 'report_chronology',
    'accept_chronology',
    'report_finding', 'draft_finding_fact', 'report_flash',
    'report_requirement', 'report_test_requirements', 'draft_finding_from_requirement',
    'draft_findings_from_run_log', 'accept_logged_finding',
    'export', 'export_state_space', 'save', 'duplicate',
)
for _verb in _JOURNALED_VERBS:
    setattr(Project, _verb, _journaled(getattr(Project, _verb)))


def _scale_modes(session, scale_from):
    """Each mode's scale from the reference `scale_from` gives it, '' for every record."""
    if scale_from is None:
        return
    if len(scale_from) != len(session.modes):
        raise ValueError(f'scale_from names {len(scale_from)} references for '
                         f'{len(session.modes)} modes')
    for k, reference in enumerate(scale_from):
        session.set_scale_from(k, reference)


def _confirm_picks(session, picks):
    """Confirm these (frequency, damping[, description]) in the order given."""
    for frequency, damping, *described in picks:
        session.confirm(frequency=float(frequency), damping=float(damping),
                        description=described[0] if described else None)


def _fitted_again(project, source, params):
    """The modes a hand fit's picks give on the FRF as it stands."""
    from .core.modal_fit import ModalFitSession

    coherence = params.get('coherence')
    session = ModalFitSession(project[source], params.get('records'),
                              None if coherence is None else project[coherence],
                              complex_modes=bool(params.get('complex_modes')))
    _confirm_picks(session, params['at'])
    for _ in range(int(params.get('refine') or 0)):
        session.refine_residues()
    _scale_modes(session, params.get('scale_from'))
    return session.shape_set()


def _extract_again(project, source, params):
    """The sine levels read again with the history's current setting
    — what `refresh` does for a level set whose smoothing moved."""
    from .core.sine import extract_sine

    history = project[source]
    setting = history.sine_extraction or history.suggest_sine_extraction()
    return extract_sine(history, project[params['specification']],
                        cycles=setting.cycles, refine=setting.refine,
                        target_db=setting.target_db)


#: how each verb rebuilds its object from the source, for `refresh` —
#: the same core calls the verbs make, minus the add
#: what a refresh carries from the object it replaces to the one it makes:
def _rescale_factor(factor: float | None, recorded: float | None,
                    correct: float | None) -> float:
    """The factor a rescale multiplies by: given outright, or the
    sensitivity recorded with over the correct one, never both."""
    from .core.rescale import sensitivity_factor

    if not ((factor is not None and (recorded, correct) == (None, None))
            or (factor is None and None not in (recorded, correct))):
        raise ValueError('give a factor or two sensitivities, the one '
                         'recorded with and the correct one')
    if factor is None:
        return sensitivity_factor(float(recorded), float(correct))
    return float(factor)


#: settings made on the object itself, which its recipe does not hold
_HELD_ON_REFRESH = ('scale_db', 'run_identity')

_RECOMPUTE = {
    'compute_spectra': lambda p, s, k: p[s].compute_spectra(),
    'compute_psds': lambda p, s, k: p[s].compute_psds(),
    'compute_cpsds': lambda p, s, k: p[s].compute_cpsds(),
    'compute_frfs': lambda p, s, k: p[s].compute_frfs(
        method=k.get('method', 'Hv')),
    'compute_multiple_coherence':
        lambda p, s, k: p[s].compute_multiple_coherence(),
    'compute_srs': lambda p, s, k: p[s].compute_srs(
        per_octave=k.get('per_octave'), q=k.get('q'),
        kind=k.get('kind', 'maximax'), low=k.get('low'),
        high=k.get('high', p.srs_ceiling(s))),
    'make_realizable': lambda p, s, k: p[s].made_realizable(
        tolerance=k.get('tolerance'),
        keep_diagonal=k.get('keep_diagonal', True)),
    'compute_octave': lambda p, s, k: p[s].to_octave(
        k.get('per_octave', 6)),
    'filter_data': lambda p, s, k: p[s].filter(),
    'transform_responses': lambda p, s, k: p[k['table']].transformed_responses(
        p[s], k['environment']),
    'extract_sine': lambda p, s, k: _extract_again(p, s, k),
    'fit_modes': lambda p, s, k: _fitted_again(p, s, k),
    'truncate_data': lambda p, s, k: p[s].truncate(),
    'resample': lambda p, s, k: p[s].resample(
        k['rate'], anti_alias=k.get('anti_alias', True), order=k.get('order')),
    'rescale': lambda p, s, k: p[s].rescale(k['factor'], k.get('records')),
    # `get` with the module default, so a recipe that recorded None
    # stays raw — None is a choice here, not an absence
    'integrate': lambda p, s, k: p[s].integrate(
        k.get('drift_corner', _default_drift())),
    'differentiate': lambda p, s, k: p[s].differentiate(),
    'generate_rigid_body_modes': lambda p, s, k: _rigid_shapes(p[s]),
    'generate_signal': lambda p, s, k: _generated_again(p[s], k),
    'transform': lambda p, s, k: _through(p, s, k, 'to_modal'),
    'expand': lambda p, s, k: (_at_channels(p, s, k) if 'table' in k
                               else _through(p, s, k, 'to_physical')),
    'compute_modal_responses': lambda p, s, k: _answered(p, s, k),
    'synthesize_modal_frfs': lambda p, s, k: _synthesized(p, s, k),
    'element_shapes': lambda p, s, k: _read_in_elements(p, s, k),
    'compute_element_stress': lambda p, s, k: p.read_element_stress(
        s, k['response'], band=k.get('band')),
    'compare_element_stresses': lambda p, s, k: p.read_stress_comparison(
        s, k['field'], tolerance_db=k.get('tolerance_db', TOLERANCE_DB)),
    'author_specification': lambda p, s, k: _authored(p, s, k),
    'derive_specification': lambda p, s, k: _derived_again(p, k),
    'compare_time_histories': lambda p, s, k: _compared_again(p, k),
}


def _compared_again(project, params):
    """A time comparison worked out again from its sources, with the
    pairs and the window it was saved with."""
    from .core.time_compare import compare

    return compare({name: project[name] for name in params['sources']},
                   pairs=params['pairs'], start=params.get('start'),
                   stop=params.get('stop'))


def _derived_again(project, params):
    """The specification a set gives, worked out again from the
    recipe: what `refresh` does when the set's levels have moved."""
    settings = {key: params[key] for key in (
        'statistic', 'coverage', 'confidence', 'k', 'sigma_db', 'band',
        'max_overshoot_db', 'rms', 'max_breakpoints', 'band_rule', 'weight', 'adder_db',
        'to_ends') if key in params}
    fit = project.field_limit(params['sources'], params.get('records'),
                              **settings)
    return fit.specification(margin_db=params.get('margin_db', 0.0),
                             dof=params.get('dof'))


def _keeps_cross_terms(spec, draft):
    """Whether a sheet of every channel is merged into `spec` in place of
    replacing it: the specification holds a cross term the sheet states
    no coherence and phase for (one that varies over frequency), and the
    sheet is still on the specification's own lines in the form it
    opened in, so each such cross term has its lines to stay on. A sheet
    retyped at other breakpoints, or switched to the other form, is a
    new specification of what the sheet states."""
    from .core.author import SpecificationDraft

    lines = {float(f) for f in spec.abscissa}
    if not all(float(f) in lines for f in draft.frequencies):
        return False
    if draft.form != SpecificationDraft.opened_form(spec, len(draft.frequencies)):
        return False
    index = {name: k for k, name in enumerate(draft.channels)}
    references = spec.reference_dof or list(spec.response_dof)
    for i in range(spec.num_records):
        a, b = spec.response_dof[i], references[i]
        if a != b and a in index and b in index and draft.pairs.get(
                (min(index[a], index[b]), max(index[a], index[b]))) is None:
            return True
    return False


def loses_cross_terms(spec: Specification, draft: Any) -> bool:
    """Whether writing a sheet back into `spec` would leave out a cross term
    it holds: one that varies over frequency, which a sheet cannot state,
    where the sheet is not on the specification's own lines any more
    (`_keeps_cross_terms`)."""
    from .core.author import SpecificationDraft

    references = spec.reference_dof or list(spec.response_dof)
    pairs = [{a, b} for a, b in zip(spec.response_dof, references, strict=True) if a != b]
    autos = {a for a, b in zip(spec.response_dof, references, strict=True) if a == b}
    if not pairs or set(draft.channels) != autos or _keeps_cross_terms(spec, draft):
        return False
    opened = SpecificationDraft.from_specification(spec)
    return any(held is None and {opened.channels[a], opened.channels[b]} in pairs
               for (a, b), held in opened.pairs.items())


def _rewritten(spec, draft, comment):
    """The specification as the sheet leaves it: the sheet's own
    form when it holds every channel (fold a target to its
    breakpoints and the object *is* the breakpoints), merged at the
    object's lines when it holds a picked subset, or when it holds
    every channel and the specification has cross terms the sheet
    cannot state (`_keeps_cross_terms`)."""
    references = spec.reference_dof or list(spec.response_dof)
    autos = {spec.response_dof[i] for i in range(spec.num_records)
             if references[i] == spec.response_dof[i]}
    if set(draft.channels) != autos or _keeps_cross_terms(spec, draft):
        return draft.written_into(spec, comment)
    out = draft.make(comment)
    # what the sheet does not edit rides through it: a mixed-mode
    # floor's narrowbands and the width left out about its tones
    out.narrowbands = tuple(getattr(spec, 'narrowbands', ()) or ())
    out.tone_exclusion = getattr(spec, 'tone_exclusion', None)
    return out


def _kept_levels(spec):
    """The levels and limits of a specification, to the bit, as a file's
    JSON holds them."""
    def packed(values):
        values = np.asarray(values)
        return {'type': values.dtype.str, 'shape': list(values.shape),
                'bytes': base64.b64encode(values.tobytes()).decode('ascii')}

    return {'ordinate': packed(spec.ordinate),
            'limits': {key: packed(value) for key, value in spec.limits.items()}}


def _scaled_levels(spec, kept, by_db):
    """A copy of `spec` with the levels and limits `_kept_levels` kept, each
    record raised by the mean of its two channels' decibels."""
    def read(held):
        return np.frombuffer(base64.b64decode(held['bytes']), dtype=held['type']
                             ).reshape(held['shape']).copy()

    out = copy.deepcopy(spec)
    seconds = spec.reference_dof or spec.response_dof
    decibels = [(by_db.get(a, 0.0) + by_db.get(b, 0.0)) / 2.0
                for a, b in zip(spec.response_dof, seconds, strict=True)]
    # a record that is not moved is not multiplied, by one or by anything
    factor = [None if not each else 10.0 ** (each / 10.0) for each in decibels]

    def scaled(held):
        values = read(held)
        for row, by in zip(values, factor, strict=True):
            if by is not None:
                row *= by
        return values

    out.ordinate = scaled(kept['ordinate'])
    for key, held in kept['limits'].items():
        out.limits[key] = scaled(held)
    return out


def _authored(project, source, params):
    from .core.author import SpecificationDraft

    if params.get('scaled'):
        # raised or lowered in place: it is what it was made
        return copy.deepcopy(project[source])
    if params.get('raised'):
        # one of its own with the levels of another changed (`Project.scale_levels`)
        spec = project[source]
        return _scaled_levels(spec, _kept_levels(spec), params['raised'])
    draft = SpecificationDraft.from_dict(params['draft'])
    if params.get('into'):
        # the sheet written into the specification again: the same
        # levels land on the same lines, so a refresh changes nothing
        return _rewritten(project[source], draft,
                          f'edited as a sheet on {source}')
    return draft.make(f'written on {source}')


def _through(project, source, params, which):
    from .core import transform

    shapes = params.get('shapes')
    if shapes not in project:
        raise ValueError(f'{source!r} was transformed through {shapes!r}, '
                         'which is gone')
    records = params.get('records')
    if which == 'to_modal':
        result, report = transform.to_modal(project[source],
                                            project[shapes], records)
    else:
        project._room_to_expand(source, project[source], shapes, project[shapes], records)
        result, report = transform.to_physical(project[source],
                                               project[shapes], records)
        project._said_expanded(source, shapes, result)
    result.transform_report = report
    return result


def _at_channels(project, source, params):
    """The physical FRFs `expand` makes from modal FRFs at a channel
    table's channels, from its recipe: first and when refreshed."""
    from .core.modal_frf import frfs_at_channels

    table = params['table']
    if table not in project:
        raise ValueError(f'{source!r} was expanded at {table!r}, which is gone')
    channels = project[table]
    if not isinstance(channels, ChannelTable):
        raise TypeError(f'{table!r} is not a channel table')
    modal = project[source]
    if not isinstance(modal, Frf):
        raise TypeError(f'{source!r} is not an FRF: a channel table expands '
                        'modal FRFs')
    basis = project.modal_basis(source, records=params.get('records'))
    if basis is None:
        raise ValueError(f'nothing says which shape set {source!r} is of')
    shapes, projection = project.channel_shapes(
        basis, table, tolerance=params.get('tolerance', 0.02),
        distance=params.get('distance'))
    roles, kinds = channels.roles(), channels.types()
    dofs = channels.dof_strings()
    references, responses, skipped = [], [], {}
    for dof, role, kind in zip(dofs, roles, kinds):
        if not dof or role not in ('reference', 'response', 'monitor'):
            continue
        wanted = ('force',) if role == 'reference' else (
            'acceleration', 'velocity', 'length', 'strain')
        if kind not in wanted:
            label = kind or 'no type'
            skipped[label] = skipped.get(label, 0) + 1
        elif role == 'reference':
            references.append(dof)
        else:
            responses.append((dof, kind))
    if not references:
        raise ValueError(f'{table!r} has no reference channel measuring force')
    if not responses:
        raise ValueError(f'{table!r} has no response or monitor channel '
                         'measuring a motion or a strain')
    carried = project.modal_residual(source)
    if carried is not None and any(kind == 'strain' for _dof, kind in responses):
        raise ValueError(f'{source!r} carries the residual of {carried!r}, which is not read '
                         'at a strain gauge: synthesize the modal FRFs without the Residual, '
                         'or expand at a table with no strain channel')
    strains, gauges = {}, None
    if any(kind == 'strain' for _dof, kind in responses):
        # each strain channel a gauge on the model the set was solved on
        values, read, gauges = project.gauge_strains(
            basis, table, tolerance=params.get('tolerance', 0.02),
            distance=params.get('distance'))
        strains = {dof: values[:, k] for k, dof in enumerate(read)}
    residual = None
    if carried is not None:
        # the modal FRFs carry their set's residual (Synthesize with the Residual picked):
        # the forces are known here, so it is read at the channels the modes are read at
        if carried != basis:
            raise ValueError(f'{source!r} carries the residual of {carried!r}, and its records '
                             f'are modes of {basis!r}')
        try:
            residual = project._residual_at_table(
                basis, table, references, tolerance=params.get('tolerance', 0.02),
                distance=params.get('distance'))
        except _StaleModes as error:
            # the modes alone need no model; only the residual is refused
            raise ValueError(f'{source!r} carries the residual of {carried!r}, which cannot be '
                             f'read: {error}, then synthesize the modal FRFs again from the new '
                             'set; or synthesize them without the Residual to expand the modes '
                             'alone') from error
    result, report = frfs_at_channels(modal, shapes, references, responses,
                                      records=params.get('records'), strains=strains,
                                      residual=residual)
    report.flexibility_of = carried
    if gauges is not None:
        report.dropped += [dof for dof in gauges['dropped'] if dof not in report.dropped]
    # a channel the projection could not reach is not in the projected
    # set, so the expansion has already named it among the dropped
    report.skipped.update(skipped)
    report.basis = basis
    report.projection = projection
    result.transform_report = report
    project._said_expanded(source, basis, result)
    return result


def _synthesized(project, source, params):
    """The modal FRFs `synthesize_modal_frfs` makes, from its recipe:
    synthesized first and when refreshed."""
    from .core.modal_frf import synthesize_modal_frfs

    shapes = project[source]
    if not isinstance(shapes, ShapeSet):
        raise TypeError(f'{source!r} is not a shape set')
    return synthesize_modal_frfs(
        shapes, params['sample_rate'], params['frame_length'],
        quantity=params.get('quantity', 'acceleration'),
        modes=params.get('modes'), label=source)


def _read_in_elements(project, source, params):
    """The element shape set `element_shapes` makes, from its recipe:
    read first and when refreshed."""
    from .core.element_shapes import element_shapes

    shapes = project[source]
    if not isinstance(shapes, ShapeSet):
        raise TypeError(f'{source!r} is not a shape set')
    geometry = params.get('geometry')
    if geometry not in project or not isinstance(project[geometry], Geometry):
        raise ValueError(f'{source!r} was read on the geometry {geometry!r}, which is gone')
    return element_shapes(project[geometry], shapes, groups=params.get('groups'),
                          modes=params.get('modes'), comment=source)


def _array_digest(arrays) -> str:
    import hashlib

    digest = hashlib.blake2b(digest_size=16)
    for array in arrays:
        digest.update(np.ascontiguousarray(array).tobytes())
    return digest.hexdigest()


#: how many stress points an element shape set is told apart by. Every mode's strain at them, with
#: every point's weight and elasticity, changes with the modes, the mesh and the materials; the
#: whole of a set is up to 1 GB, and what is out of date is asked after every edit
_STRAIN_ROWS = 512


def _stress_digest(project, source, response) -> str | None:
    """The digest of what an element stress is read from: the strain shapes, the density, and
    the frequencies, damping and modal masses of the shape set forces are answered through."""
    shapes, density = project.get(source), project.get(response)
    if not isinstance(shapes, ElementShapeSet) or not isinstance(density, Psd):
        return None
    step = max(shapes.num_points // _STRAIN_ROWS, 1)
    arrays = [np.frombuffer(_values_digest(density).encode(), np.uint8), shapes.frequency,
              shapes.weight, shapes.strain[:, ::step]]
    arrays += [each for each in (shapes.lame, shapes.shear) if each is not None]
    found = project.modes_of_elements(source)
    if found is not None and found[0] is not None:
        modes = project[found[0]]
        arrays += [modes.frequency, modes.damping, modes.modal_mass]
        homes = [project.geometry_for(each) for each in (found[0], response)]
        if None not in homes and homes[0][1] is not homes[1][1]:
            # the forces are placed on the model by where both geometries' nodes are
            arrays += [geometry.node_xyz for _name, geometry in homes]
    return _array_digest(arrays)


def _strains_by_mode(project, obj) -> bool:
    """Whether `obj` is an element shape set whose modes are known by the shape set's numbers."""
    return (isinstance(obj, ElementShapeSet)
            and project.modes_of_elements(obj) is not None)


def _stresses(project, objects) -> bool:
    """Whether a pair is an element shape set and a CPSD of forces or modal responses."""
    from .core.data import channel_quantities
    from .core.validate import modal_coordinate

    if len(objects) != 2:
        return False
    shapes = next((x for x in objects if _strains_by_mode(project, x)), None)
    density = next((x for x in objects if isinstance(x, Psd)), None)
    if shapes is None or density is None or density.reference_dof is None:
        return False
    return any(modal_coordinate(density.response_dof[i]) is not None
               or channel_quantities(density.known_dim(i))[0] in ('force', 'modal_force')
               for i in range(density.num_records))


def _on_solids(project, obj) -> bool:
    """Whether `obj` is a set of real modes on a geometry with a group of
    solids that has a material: what `element_shapes` reads."""
    if not isinstance(obj, ShapeSet) or not obj.num_shapes or obj.is_complex:
        return False
    try:
        found = project.geometry_for(obj)
    except (KeyError, ValueError):
        return False
    if found is None:
        return False
    geometry = found[1]
    solid = {int(g) for g, props in (geometry.group_properties or {}).items()
             if getattr(props, 'kind', '') == 'solid'}
    rows = np.flatnonzero(np.isin(np.asarray(geometry.elem_group, dtype=np.int64), list(solid)))
    if not len(rows):
        return False
    # the first and last solid's nodes stand for the rest: a set at a test's
    # DOFs misses them, and reading every node of a large model each time the
    # action table asks would hold it up. They are looked for in the set's parsed
    # DOFs, which the set keeps and drawing it reads too, not in a lookup by DOF
    # string, which costs a pass of Python over every DOF the first time
    wanted = np.unique(np.concatenate([geometry.elem_conn[rows[0]],
                                       geometry.elem_conn[rows[-1]]]).astype(np.int64))
    node, axis, _negative = obj._parsed_dofs()
    held = np.isin(node, wanted) & (axis >= 0)
    return len(np.unique(node[held] * 3 + axis[held])) == 3 * len(wanted)


def _model_digest(shapes, geometry) -> str:
    """The digest of what a solved set's residual is computed from: the
    modes, and the geometry's model with what its elements are made of,
    density and thickness included, which the element digest leaves out."""
    import hashlib

    digest = hashlib.blake2b(digest_size=16)
    digest.update((_elements_digest(shapes, geometry) or '').encode())
    digest.update(np.ascontiguousarray(shapes.modal_mass).tobytes())
    digest.update(repr(sorted((geometry.group_properties or {}).items())).encode())
    return digest.hexdigest()


class _StaleModes(ValueError):
    """A solved set's modes are not the modes of its geometry's model as
    the geometry stands (`_check_solved_on`)."""


def _check_solved_on(model, modes, name, geometry) -> np.ndarray:
    """Where each of `model`'s DOFs is in `modes`, -1 for none; ValueError
    unless each elastic mode of `modes` is a mode of `model`: its Rayleigh
    quotient the mode's frequency and its mass the modal mass, each to a
    part in 1e6. A residual from a model the modes were not solved on would
    subtract the wrong sum.

    The DOFs are matched by name, not by place. A node the geometry gained
    since the solve that nothing touches is grounded in the solve
    (`fem.Model.loose_nodes`), and one it lost that did not move in any mode
    was such a node: neither changes the model, so neither refuses. A node
    gained or lost that elements use is named in the refusal."""
    from .core.data import parse_dof

    dofs = model.dof_strings()
    where = {dof: k for k, dof in enumerate(modes.coordinate)}
    at = np.array([where.get(dof, -1) for dof in dofs], dtype=np.int64)
    shapes = np.real(np.asarray(modes.shape_matrix))
    if len(dofs) != len(where) or np.any(at < 0):
        loose = set(model.loose_nodes())
        model_dofs = set(dofs)
        gained = sorted({parse_dof(dof)[0] for dof, k in zip(dofs, at, strict=True)
                         if k < 0} - loose)
        lost = sorted({parse_dof(dof)[0] for k, dof in enumerate(modes.coordinate)
                       if dof not in model_dofs and np.any(shapes[:, k] != 0.0)})
        if gained or lost:
            changes = []
            if gained:
                changes.append(f'{geometry} has {_nodes_named(gained)} that elements use, '
                               f'which {name} does not')
            if lost:
                changes.append(f'{name} moves at {_nodes_named(lost)}, which {geometry} no '
                               'longer has')
            raise _StaleModes(f'{name} does not have the DOFs of the model of {geometry} as it '
                               f'stands ({"; ".join(changes)}): solve its modes again on '
                              f'{geometry} as it is now')
    elastic = np.flatnonzero(np.asarray(modes.frequency) > 0.0)
    if not len(elastic):
        return at
    mass, stiffness = model.sparse_matrices()
    phi = np.zeros((len(dofs), len(elastic)))
    held = at >= 0
    phi[held] = shapes[elastic][:, at[held]].T
    phi = model._out_of_displacement_frames(phi)
    m = np.einsum('ij,ij->j', phi, mass @ phi)
    k = np.einsum('ij,ij->j', phi, stiffness @ phi)
    omega2 = (2.0 * np.pi * np.asarray(modes.frequency)[elastic]) ** 2
    expected = np.asarray(modes.modal_mass)[elastic]
    if (np.any(np.abs(m - expected) > 1e-6 * expected)
            or np.any(np.abs(k / m - omega2) > 1e-6 * omega2)):
        raise _StaleModes(f'the modes of {name} are not the modes of {geometry} as it stands '
                          '(a material, thickness, section or the mesh changed since they '
                          'were solved): solve its modes again')
    return at


def _nodes_named(nodes) -> str:
    """'node 12', 'nodes 12, 13 and 14', or the first eight and a count."""
    shown = [str(n) for n in nodes[:8]]
    if len(nodes) > 8:
        return f'nodes {", ".join(shown)} and {len(nodes) - 8} more'
    if len(shown) == 1:
        return f'node {shown[0]}'
    return f'nodes {", ".join(shown[:-1])} and {shown[-1]}'


def _elements_digest(shapes, geometry) -> str | None:
    """The digest of what an element shape set is read from: the modes
    and the model they were solved on, nodes, elements, frames, materials
    and mated surfaces."""
    import hashlib

    if not isinstance(shapes, ShapeSet) or not isinstance(geometry, Geometry):
        return None
    digest = hashlib.blake2b(digest_size=16)
    for array in (shapes.shape_matrix, shapes.frequency, shapes.damping,
                  geometry.node_id, geometry.node_xyz, geometry.node_disp_cs,
                  geometry.cs_matrix, geometry.elem_id, geometry.elem_group):
        digest.update(np.ascontiguousarray(array).tobytes())
    digest.update(','.join(shapes.coordinate).encode())
    conn = [np.asarray(c, dtype=np.int64) for c in geometry.elem_conn]
    digest.update(np.array([len(c) for c in conn], dtype=np.int64).tobytes())
    if conn:
        digest.update(np.concatenate(conn).tobytes())
    # by value, not by repr: a density typed 2700 reads back 2700.0
    for group, props in sorted((geometry.group_properties or {}).items()):
        material = getattr(props, 'material', None)
        digest.update(np.array([int(group)], dtype=np.int64).tobytes())
        digest.update(props.kind.encode())
        if material is not None:
            digest.update(np.array([material.youngs_modulus, material.poissons_ratio,
                                    material.shear_modulus], dtype=np.float64).tobytes())
    for mated in getattr(geometry, 'mates', None) or []:
        digest.update(f'{mated.normal_mode} {mated.shear_mode}'.encode())
        for array in (mated.groups, mated.nodes_a, mated.nodes_b):
            digest.update(np.asarray(array, dtype=np.int64).tobytes())
        digest.update(np.array([mated.normal_stiffness, mated.shear_stiffness],
                               dtype=np.float64).tobytes())
    return digest.hexdigest()


def _answered(project, source, params):
    """The modal responses `compute_modal_responses` makes, from its
    recipe: computed first and when refreshed."""
    from .core.filters import carrying_marks
    from .core.modal_response import modal_response_density, modal_responses

    shapes = params.get('shapes')
    if shapes not in project:
        raise ValueError(f'{source!r} was answered through {shapes!r}, '
                         'which is gone')
    history, modal_set = project[source], project[shapes]
    if not isinstance(history, (TimeHistory, Psd)):
        raise TypeError(f'{source!r} is neither a time history nor a CPSD')
    if not isinstance(modal_set, ShapeSet):
        raise TypeError(f'{shapes!r} is not a shape set')
    if isinstance(history, Psd):
        return modal_response_density(
            history, modal_set, modes=params.get('modes'),
            quantity=params.get('quantity', 'acceleration'),
            records=params.get('records'))
    responses = modal_responses(
        history, modal_set, modes=params.get('modes'),
        quantity=params.get('quantity', 'acceleration'),
        records=params.get('records'), label=shapes)
    return carrying_marks(history, responses)


def _rigid_shapes(geometry):
    from .core.rigid import rigid_body_shapes

    return rigid_body_shapes(
        geometry, geometry.mass_properties
        or geometry.suggest_mass_properties())


def _default_drift():
    from .core.filters import DRIFT_CORNER

    return DRIFT_CORNER


#: what the motion chain's quantities are called in an object's name
_QUANTITY_WORDS = {'acceleration': 'Acceleration',
                   'velocity': 'Velocity', 'length': 'Displacement'}


def _motion_name(source: str, result: Any, fallback: str) -> str:
    """What to call an integrated or differentiated history.

    Named by what it *is*, not by what was done: 'Shock Run Velocity',
    and integrating that gives 'Shock Run Displacement' rather than
    'Shock Run Velocity Displacement' — the trailing quantity word is
    swapped, not stacked. A result of mixed quantities (a record
    carrying both accelerations and velocities) has no one word and
    falls back to the verb.
    """
    dims = {result.known_dim(i) for i in range(result.num_records)}
    if len(dims) != 1:
        return f'{source} {fallback}'
    word = _QUANTITY_WORDS[next(iter(dims))]
    for old in _QUANTITY_WORDS.values():
        if source.endswith(f' {old}'):
            return f'{source[:-len(old)]}{word}'
    return f'{source} {word}'


#: the settings classes a fingerprint can be of, by the name it records
_STATE_CLASSES = {'averaging': 'hertzforge.core.averaging:Averaging',
                  'filtering': 'hertzforge.core.filters:Filtering',
                  'truncation': 'hertzforge.core.truncate:Truncation'}


def _named_state(kind, value):
    """An averaging or filtering fingerprint as {field: value}, whatever
    shape it was recorded in.

    Fingerprints used to be positional — `astuple` — and that made them
    a record of the *class* as much as of the settings: adding `pad` to
    `Averaging` (2026-08-27) lengthened the tuple, so every project
    saved before it opened with a refresh badge on everything derived,
    over a story that said the same thing twice. Nothing had changed but
    the arity.

    Names fix it, and an absent field reads as the class's own default,
    which is right rather than merely convenient: a project saved before
    padding existed was computed unpadded, and `pad=1` is exactly what
    it meant. It is also the rule the `.hforge` format already states for
    optional fields — absent, not sentinel-valued.

    The values then go through the class itself, because a *rename* is
    the other way a fingerprint drifts without the settings moving:
    'rectangle' became 'boxcar' (2026-08-29, the scipy spelling), the
    loader normalizes the object's own averaging through `Averaging`,
    and a fingerprint recorded before the rename compared unequal to
    the identical computation — every older project opened with a
    refresh badge over a story that named the same window twice
    (Brandon, 2026-08-30). One implementation of the normalization:
    the class's, here as at load.
    """
    import importlib
    from dataclasses import MISSING, asdict, fields

    module, _, name = _STATE_CLASSES[kind].partition(':')
    cls = getattr(importlib.import_module(module), name)
    spec = {field.name: (None if field.default is MISSING else field.default)
            for field in fields(cls)}
    if (kind == 'filtering' and not isinstance(value, dict)
            and len(value) == 2):
        # a positional filtering fingerprint of two values predates
        # 2026-08-28, when `Filtering` was `(corner, order)` and only a
        # low-pass; laid onto today's (low, high, order) it read the
        # corner as `low` and the order as `high`, and the story
        # builder then refused its own fingerprint — a saved shock
        # project raised from `stale()` (2026-09-08)
        corner, order = value
        value = {'low': None, 'high': corner, 'order': order}
    named = dict(value) if isinstance(value, dict) else dict(zip(spec, value))
    named = {field: named.get(field, default)
             for field, default in spec.items()}
    # a field the class leaves out of its own equality (who chose an
    # averaging's start) is not a setting that moved; older fingerprints
    # do not have it
    uncompared = [field.name for field in fields(cls) if not field.compare]
    try:
        named = asdict(cls(**named))
    except (TypeError, ValueError):
        # a fingerprint the class refuses outright (recorded by some
        # future format this code predates) compares as recorded —
        # absence of evidence is not staleness
        pass
    return {field: value for field, value in named.items()
            if field not in uncompared}


def _state_tuple(state):
    """The fingerprint in a form two of them can be compared in.

    JSON round-trips tuples as lists, so the comparison is shape-blind;
    and an averaging or filtering fingerprint is named first, so one
    recorded before a field existed compares equal to one recorded after
    when nothing about the settings moved. See `_named_state`.
    """
    import json

    kind, value = state
    if kind in _STATE_CLASSES and value is not None:
        value = _named_state(kind, value)
    elif kind == 'averaging+roles' and value['averaging'] is not None:
        # the framing inside normalizes the way a bare one does
        value = dict(value, averaging=_named_state('averaging',
                                                   value['averaging']))
    return json.loads(json.dumps([kind, value]))


def _summarize_state(state):
    kind, value = state
    if kind == 'averaging':
        if value is None:
            return 'no framing'
        named = _named_state(kind, value)
        return (f'{named["frames"]} frames of {named["frame_length"]} '
                f'({named["window"]})')
    if kind == 'transform':
        # what a transformed history keeps taking from its recording
        return _summarize_state(('averaging', value))
    if kind == 'averaging+roles':
        framing = _summarize_state(('averaging', value['averaging']))
        named = ', '.join(f'{dof} {quantity}' for dof, quantity, role
                          in value['roles'] if role == 'reference')
        return f'{framing}, references {named or "none"}'
    if kind == 'shocks':
        return f'{len(value)} window{"s" * (len(value) != 1)}'
    if kind == 'filtering':
        if value is None:
            return 'no filter'
        from .core.filters import Filtering

        named = _named_state(kind, value)
        # rebuilt rather than re-worded: `describe` is the one
        # implementation of a filter said in words
        try:
            return ('a ' + Filtering(low=named['low'], high=named['high'],
                                     order=named['order']).describe()
                    + f', order {named["order"]}')
        except (TypeError, ValueError):
            # a fingerprint the class refuses is still a story to tell,
            # not a reason to refuse the whole staleness reading
            return ('a filter ' + ', '.join(
                f'{field} {named[field]}' for field in ('low', 'high', 'order')
                if named.get(field) is not None))
    if kind == 'truncation':
        if value is None:
            return 'no span'
        from .core.truncate import Truncation

        named = _named_state(kind, value)
        return Truncation(named['start'], named['stop']).describe()
    if kind == 'rigid':
        from .core.rigid import MassProperties

        properties = value.get('properties')
        if properties is None:
            return 'the centroid, unit shapes'
        return MassProperties(**properties).describe()
    return 'its source'


def _state_story(was, now):
    was, now = _state_tuple(was), _state_tuple(now)
    if now[0] == 'sources':
        # a comparison another program made recorded its first source alone,
        # so nothing says whether the others are as they were
        return ("a source's values have changed" if was[0] == 'sources' else
                'it was made by another program; refresh it to check it against its sources')
    if was[0] == 'content':
        return 'its source was recomputed'
    if was[0] == 'rigid':
        if was[1]['properties'] == now[1]['properties']:
            return 'computed on nodes that have since moved'
        return (f'computed {_summarize_state(was)}; the geometry now '
                f'says {_summarize_state(now)}')
    if was[0] == 'shocks' and len(was[1]) == len(now[1]):
        return 'computed before its shock windows moved'
    return (f'computed with {_summarize_state(was)}; the recording '
            f'now says {_summarize_state(now)}')


def _specification_kind(specification) -> str:
    """The kind of test a specification is for, as a control loop names
    its kind (`Environment.kind`)."""
    from .core.data import TransientSpecification
    from .core.sine import SineSweepSpecification

    if isinstance(specification, SineSweepSpecification):
        return 'sine'
    if isinstance(specification, TransientSpecification):
        return 'transient'
    return 'random'


def _sweep_recording(project, history):
    """The history the project's sine sweep specification is read from:
    `history`, or the transformed history made from it that holds the
    sweep's control rows (`Project.recording_for`)."""
    from .core.sine import SineSweepSpecification

    sweeps = [name for name, obj in project.items()
              if isinstance(obj, SineSweepSpecification)]
    return project.recording_for(sweeps[0], history) if len(sweeps) == 1 else history


def _last_window(run, last):
    """The import options for the last `last` seconds of a run: empty
    when the run is no longer than that, so a short run is imported
    whole and the journal line stays the plain one."""
    from .io.rattlesnake import last_window, stream_summary

    streams = stream_summary(run)['streams']
    if not streams:
        return {}
    start = last_window(max(s['seconds'] for s in streams), last)
    return {} if start is None else {'start': start}


def _photos_from(photos) -> Photos:
    """A `Photos` from a folder, one file, or a sequence of files."""
    from .core.photos import FORMATS

    if isinstance(photos, (str, os.PathLike)):
        if os.path.isdir(photos):
            files = [os.path.join(photos, name)
                     for name in sorted(os.listdir(photos))
                     if os.path.splitext(name)[1].lower() in FORMATS]
            if not files:
                raise ValueError(f'{photos} holds no png or jpeg to add')
        else:
            files = [photos]
    else:
        files = [str(p) for p in photos]
    out = Photos()
    for file in files:
        out.add_file(file)
    return out


def random_vibration_run(run: str | os.PathLike,
                         per_octave: int | None = None, *,
                         last: float | None = None,
                         geometry: str | os.PathLike | None = None,
                         length_unit: str | None = None,
                         photos: Any = None) -> Project:
    """Work a Rattlesnake random vibration run up into a project.

        project = hertzforge.random_vibration_run('run.nc4')
        project = hertzforge.random_vibration_run(
            'run.nc4', last=100.0, geometry='article.stp', length_unit='mm',
            photos='setup_photos/')

    These are the steps the app takes from a controller file to a
    finished project, in the same order: import the run, average PSDs
    from the control time histories, put those on proportional bands,
    put the specification on the same bands with its limits (the report
    compares the banded measurement with the banded requirement), and
    compute how much of each response the drives account for. The run
    records that it is a random vibration test, so the project's type
    is set to Random Vibration.

    The averaging is what Detect finds: the controller's own frame
    length, window and overlap from the file, with the start and the
    number of frames worked out from the record (where the run is at
    level and how many frames that stretch holds). A script, an import
    and a click on Detect therefore give the same numbers.

    The other arguments are what the app's tree asks for after the run
    is imported, so a script never has to open the app: the article's
    geometry, with its length unit given when the file does not carry
    one; the setup photographs, as a folder of png or jpeg files, one
    file, or a list of files in the order they should appear; and, for
    a run too long to hold in memory, `last`, the number of seconds
    before the end to import. `last` is the same window the import
    dialog's Last field sets, and a run shorter than that is imported
    whole. The geometry and the photographs are linked into the run's
    own group, so the report can read them against the channel table.
    A run with no time data raises ValueError, and so does one whose
    specification the file ties to no control channel (rows the
    importer names 'Spec 1' and so on), since there is nothing to
    compare it with.

    Parameters
    ----------
    run : str or os.PathLike
        The controller's `.nc4`.
    per_octave : int, optional
        Bands per octave for the banded PSD and specification. Defaults
        to 6.
    last : float, optional
        Import only the last `last` seconds of the run's streams.
    geometry : str or os.PathLike, optional
        A geometry file to import and link to the run.
    length_unit : str, optional
        The geometry's length unit, for a file that does not say.
    photos : str, os.PathLike or sequence of them, optional
        A folder of photographs, one photograph, or several.

    Returns
    -------
    Project
        The worked-up project, of type Random Vibration.
    """
    # The specification is banded too, limits and all, because the
    # report reads the banded measurement against the banded
    # requirement (Brandon, 2026-09-18). The averaging is the Detect
    # answer, and the geometry, photos and `last` are taken here so a
    # script never has to open the window (Brandon, 2026-09-19).
    project = Project()
    project.import_file(run, **(_last_window(run, last) if last is not None
                                else {}))
    history = next((name for name, obj in project.items()
                    if isinstance(obj, TimeHistory)), None)
    if history is None:
        raise ValueError(f'{run} holds no time data to work up')
    psds = project.compute_psds(history)
    project.compute_octave(psds, per_octave)
    from .core.data import Specification, parse_dof
    specification = next((name for name, obj in project.items()
                          if isinstance(obj, Specification)), None)
    if specification is not None:
        project.compute_octave(specification, per_octave)
        # a loop that controlled its transformation's rows is judged on
        # their PSDs, framed as the recording is
        try:
            against = project.recording_for(specification, history)
        except ValueError:
            # a specification whose rows the file could not tie to
            # channels has names for rows (the importer's 'Spec 1'),
            # and every page of this report pairs it with a channel
            rows = project[specification]
            if any(parse_dof(dof)[0] is not None for dof in rows.response_dof):
                raise
            why = next((text for text in rows.comment if text),
                       'its rows name no channel')
            raise ValueError(
                f'{run}: the specification is tied to no control channel '
                f'({why}), so there is nothing to compare it with; '
                'the run imports, specification included') from None
        if against != history:
            project.compute_octave(project.compute_psds(against), per_octave)
    project.compute_multiple_coherence(history)
    extras: list[str] = []
    if geometry is not None:
        options = {} if length_unit is None else {'length_unit': length_unit}
        extras += project.import_file(geometry, **options)
    if photos is not None:
        extras.append(project.add('Photos', _photos_from(photos)))
    if extras:
        project.link(history, *extras)
    return project


def _quiet_and_driven(project: Project) -> tuple[str | None, str]:
    """(the ambient recording, the driven one) among the time histories.

    A system identification is made from two recordings — the room on
    its own, then the room with the shakers running — and the file
    does not say which is which. The quieter one is the ambient, by
    the only measure that is always there: how much the signal moves.
    A file holding one recording has no ambient, and the report's
    signal-to-noise stands down on its own.
    """
    # a loop's transformed rows are part of the recording they came from
    names = [name for name, obj in project.items()
             if isinstance(obj, TimeHistory) and project.transformed_from(name) is None]
    if not names:
        raise ValueError('no time data to work up')
    ranked = sorted(names, key=lambda name: float(
        np.std(np.asarray(project[name].ordinate, dtype=float))))
    return (ranked[0] if len(ranked) > 1 else None), ranked[-1]


def work_up_system_id(project: Project) -> tuple[str | None, str]:
    """Work up an imported system identification in place.

    The project type is set to System ID, the driven stream is renamed
    'Excitation Time History' and the ambient one 'Noise Time History',
    and the H1 FRFs, the multiple coherence and both streams' PSDs (on
    the excitation's frames) are computed. Returns the two stream
    names, with the ambient one None when the recording holds only the
    driven stream.
    """
    # Kept apart from reading the file so the work can be tested on a
    # recording built by hand: no file a test can commit holds the two
    # streams a system identification is made of (2026-09-22).
    noise, driven = _quiet_and_driven(project)
    project.project_type = 'System ID'
    driven = project.rename(driven, 'Excitation Time History')
    if noise is not None:
        noise = project.rename(noise, 'Noise Time History')
    # H1: the plant is measured driving through a known excitation, so
    # what noise there is sits on the response
    project.compute_frfs(driven, 'H1')
    project.compute_multiple_coherence(driven)
    project.compute_psds(driven)
    if noise is not None:
        # the ambient borrows the excitation's frames on purpose: the
        # ratio the report reads is only defined on lines both hold
        project[noise].averaging = project[driven].averaging
        project.compute_psds(noise)
    return noise, driven


def system_id_run(run: str | os.PathLike, *,
                  last: float | None = None,
                  geometry: str | os.PathLike | None = None,
                  length_unit: str | None = None,
                  photos: Any = None) -> Project:
    """Work a Rattlesnake system identification up into a project.

        project = hertzforge.system_id_run('sysid.nc4')

    These are the steps the app takes, in the same order: import the
    recording, name the two streams (the ambient and the driven), and
    compute the FRFs from the driven stream by H1, the controller's own
    estimator, since the excitation is known and the noise is on the
    response. Then compute the multiple coherence, and average a PSD
    from each stream on the same frames, since the signal-to-noise
    ratio is a ratio of densities and is only defined on lines both
    hold. The project's type is set to System ID. A recording with no
    time data raises ValueError.

    `last`, `geometry`, `length_unit` and `photos` mean the same as in
    `random_vibration_run`. The ambient stream, the geometry and the
    photographs are linked into the driven stream's group.

    Parameters
    ----------
    run : str or os.PathLike
        The controller's `.nc4`.
    last : float, optional
        Import only the last `last` seconds of the run's streams; a
        shorter run is imported whole.
    geometry : str or os.PathLike, optional
        A geometry file to import and link to the run.
    length_unit : str, optional
        The geometry's length unit, for a file that does not say.
    photos : str, os.PathLike or sequence of them, optional
        A folder of photographs, one photograph, or several in order.

    Returns
    -------
    Project
        The worked-up project, of type System ID.
    """
    project = Project()
    project.import_file(run, **(_last_window(run, last) if last is not None
                                else {}))
    try:
        noise, driven = work_up_system_id(project)
    except ValueError as exc:
        raise ValueError(f'{run} holds no time data to work up') from exc
    extras: list[str] = []
    if geometry is not None:
        options = {} if length_unit is None else {'length_unit': length_unit}
        extras += project.import_file(geometry, **options)
    if photos is not None:
        extras.append(project.add('Photos', _photos_from(photos)))
    linked = [name for name in (noise, *extras) if name]
    if linked:
        project.link(driven, *linked)
    return project


class _Ask:
    """The value that once meant "open a dialog and ask me". Kept so an
    older script reads a clear refusal rather than a type error; the Python
    API opens no dialog.

    A sentinel rather than None, because None already means something
    on every one of these keywords: no geometry, no photographs, the
    whole run. `hertzforge.ASK` is the public name.
    """

    def __repr__(self) -> str:           # pragma: no cover - a label
        return 'hertzforge.ASK'

    def __bool__(self) -> bool:
        return False


#: a path left to be asked for, which the Python API refuses
ASK = _Ask()

#: what `ASK` answers: Python code here opens no windows; the shell asks instead
_NO_DIALOG = ('the Python API opens no dialog to ask with: name the {what} '
              '(a path, or a list of paths for several runs)')


def _report_path(run: str | os.PathLike,
                 path: str | os.PathLike | None) -> str:
    """Where one run's report is written.

    A *folder* is taken as a folder — the report lands in it under the
    run's own name — and anything else is the file to write (Brandon,
    2026-09-22). Without a path at all it lands beside the run, which
    is what it always did. A name that does not exist yet and does not
    end in a separator is a file: there is no way to tell a folder
    nobody has made from a file nobody has written, and guessing wrong
    writes a report where nothing will look for it.
    """
    if path is None:
        return os.path.splitext(os.path.expanduser(str(run)))[0] + '.html'
    path = os.path.expanduser(str(path))
    if os.path.isdir(path) or path.endswith((os.sep, '/')):
        # a name ending in a separator says folder, so one not made yet
        # is made: it was taken as a folder and then not found when the
        # report was written (2026-10-13, found by the website pass)
        os.makedirs(path, exist_ok=True)
        stem = os.path.splitext(os.path.basename(os.path.expanduser(
            str(run))))[0]
        return os.path.join(path, stem + '.html')
    return path


def _runs_of(run: Any) -> tuple[list[Any], bool]:
    """(runs, many) for what a one-call report was handed.

    One path is one run; a list or tuple of paths is a batch, a script's
    way of naming a campaign. `many` says whether the answer is a list.
    `ASK` is refused, since there is no dialog to open.
    """
    if run is ASK:
        raise ValueError(_NO_DIALOG.format(what='run'))
    if isinstance(run, (str, os.PathLike)):
        return [run], False
    runs = list(run)
    if not runs:
        raise ValueError('no run given')
    return runs, True


def _one_call_reports(run: Any, path: Any, geometry: Any,
                      unit_system: Any, kind: str,
                      work_up: Any, marking: str | None = None) -> Any:
    """What every one-call report function does around its workup.

    The run, the batch and the destination, in one place because they
    are one rule: a run left out or `ASK` is refused,
    several may be given as a list, and `path` may be a folder each
    report lands in under its run's own name.
    """
    runs, many = _runs_of(run)
    # a script that names its run and leaves the geometry out means "no
    # geometry", and has meant it since these functions existed
    if geometry is ASK:
        raise ValueError(_NO_DIALOG.format(what='geometry'))
    if len(runs) > 1 and path is not None and not (
            os.path.isdir(os.path.expanduser(str(path)))
            or str(path).endswith((os.sep, '/'))):
        raise ValueError(
            f'{len(runs)} runs cannot be written to one file '
            f'{str(path)!r} — give a folder, or no path at all')
    written = []
    for one in runs:
        project = work_up(one, geometry)
        report = project.generate_report(kind, name='Report', marking=marking)
        written.append(project.export_report(
            report, _report_path(one, path), unit_system))
    return written if many else written[0]



def mixed_run(run: str | os.PathLike, per_octave: int | None = None, *,
              last: float | None = None,
              geometry: str | os.PathLike | None = None,
              length_unit: str | None = None,
              photos: Any = None) -> Project:
    """Work a Rattlesnake random run with a sine sweep under it up into a
    project, both halves.

        project = hertzforge.mixed_run('run.nc4')

    This does everything `random_vibration_run` does (imports the run,
    averages and bands the PSDs, bands the specification, computes the
    coherence, and brings in the geometry and photographs), and then the
    sine half: each tone's level is extracted from the same recording
    against the sweep specification the file carries. The run records
    that it is both, so the project's type is set to Random and Sine. A
    run with no sine sweep specification raises ValueError instead of
    being worked up as half of what was asked for; use
    `random_vibration_run` for it. The keyword arguments are the same
    as `random_vibration_run`'s.

    Parameters
    ----------
    run : str or os.PathLike
        The controller's `.nc4`.
    per_octave : int, optional
        Bands per octave for the banded PSD and specification. Defaults
        to 6.
    last : float, optional
        Import only the last `last` seconds of the run's streams; a
        shorter run is imported whole.
    geometry : str or os.PathLike, optional
        A geometry file to import and link to the run.
    length_unit : str, optional
        The geometry's length unit, for a file that does not say.
    photos : str, os.PathLike or sequence of them, optional
        A folder of photographs, one photograph, or several in order.

    Returns
    -------
    Project
        The worked-up project, of type Random and Sine.
    """
    project = random_vibration_run(run, per_octave, last=last,
                                   geometry=geometry,
                                   length_unit=length_unit, photos=photos)
    from .core.sine import SineSweepSpecification

    if not any(isinstance(obj, SineSweepSpecification)
               for _name, obj in project.items()):
        raise ValueError(
            f'{run} holds no sine sweep specification: it is not a random '
            'and sine run — random_vibration_run is the call for it')
    project.extract_sine(_sweep_recording(project, project.time_history))
    return project


def sine_run(run: str | os.PathLike, *,
             last: float | None = None,
             geometry: str | os.PathLike | None = None,
             length_unit: str | None = None,
             photos: Any = None) -> Project:
    """Work a Rattlesnake sine sweep run up into a project.

        project = hertzforge.sine_run('sweep.nc4')

    The run is imported, each tone's level is extracted from the
    control channels against the sweep specification the file carries,
    and the geometry and photographs are imported and linked the way
    `random_vibration_run` does it. The run records that it is a sine
    sweep, so the project's type is set to Sine Sweep. A run with no
    sine sweep specification, or no time data, raises ValueError; use
    `random_vibration_run` or `mixed_run` for a run without a sweep. The
    keyword arguments are `random_vibration_run`'s except `per_octave`,
    which a sweep does not use.

    Parameters
    ----------
    run : str or os.PathLike
        The controller's `.nc4`.
    last : float, optional
        Import only the last `last` seconds of the run's streams; a
        shorter run is imported whole.
    geometry : str or os.PathLike, optional
        A geometry file to import and link to the run.
    length_unit : str, optional
        The geometry's length unit, for a file that does not say.
    photos : str, os.PathLike or sequence of them, optional
        A folder of photographs, one photograph, or several in order.

    Returns
    -------
    Project
        The worked-up project, of type Sine Sweep.
    """
    project = Project()
    project.import_file(run, **(_last_window(run, last) if last is not None
                                else {}))
    from .core.sine import SineSweepSpecification

    if not any(isinstance(obj, SineSweepSpecification)
               for _name, obj in project.items()):
        raise ValueError(
            f'{run} holds no sine sweep specification: it is not a sine '
            'sweep run — random_vibration_run or mixed_run is the call for it')
    history = next((name for name, obj in project.items()
                    if isinstance(obj, TimeHistory)), None)
    if history is None:
        raise ValueError(f'{run} holds no time data to work up')
    project.extract_sine(_sweep_recording(project, history))
    extras: list[str] = []
    if geometry is not None:
        options = {} if length_unit is None else {'length_unit': length_unit}
        extras += project.import_file(geometry, **options)
    if photos is not None:
        extras.append(project.add('Photos', _photos_from(photos)))
    if extras:
        project.link(history, *extras)
    return project


def sine_report(run: Any = ASK, path: str | os.PathLike | None = None, *,
                last: float | None = None,
                geometry: Any = None,
                photos: Any = None,
                unit_system: Any = None,
                marking: str | None = None) -> Any:
    """Read a Rattlesnake sine sweep run and write an HTML report.

        hertzforge.sine_report('sweep.nc4', 'report.html')
        hertzforge.sine_report('sweep.nc4', 'reports/')

    This is `random_vibration_report` for a sweep: the batch and folder
    rules are the same, the project is
    worked up by `sine_run`, and the Sine Sweep report is written as one
    self-contained HTML file. Returns the path written, or the list of
    them when several runs were chosen. `marking` is the banner across
    every page of the report, none when omitted.

    Parameters
    ----------
    run : str, os.PathLike, sequence of them, or `hertzforge.ASK`
        The controller's `.nc4`, or a list of them for a batch. Required:
        left out, or `ASK`, it is refused with a message to name it, since
        the Python API opens no file dialog.
    path : str, os.PathLike or None, optional
        The file to write, or a folder (one that exists, or a name ending
        in a separator) the report is written into under the run's own
        name. Beside the run when omitted. Several runs need a folder or
        None.
    last : float, optional
        Import only the last `last` seconds of the run; a shorter run is
        imported whole.
    geometry : str, os.PathLike, `hertzforge.ASK` or None, optional
        A geometry file to import and link to the run. None, the default,
        means no geometry; `ASK` is refused, as for the run.
    photos : str, os.PathLike or sequence of them, optional
        A folder of photographs, one photograph, or several in order.
    unit_system : UnitSystem, optional
        The units the report is written in. Defaults to the package
        default, 'in-slinch-lbf-s (g)'.
    marking : str, optional
        The banner across the top and bottom of every page.
        No banner when omitted.

    Returns
    -------
    str or list of str
        The path written, or a list of them when several runs were
        chosen or a list of runs was given.
    """
    # Brandon, 2026-10-02: the batch tool stopped at a run that was sine
    # alone, and a batch wanted its own banner (`marking`, on every
    # one-call report since).
    return _one_call_reports(
        run, path, geometry, unit_system, 'sine',
        lambda one, geo: sine_run(one, last=last, geometry=geo, photos=photos),
        marking=marking)


#: the one-call report each kind of run gets, by the project type the
#: run declares: (template, workup, report function)
_REPORTS_BY_TYPE = {
    'Random Vibration': 'random', 'Random and Sine': 'mixed',
    'Sine Sweep': 'sine', 'System ID': 'sysid'}


def report_kind(run: str | os.PathLike) -> str:
    """Which one-call reports a Rattlesnake run gets: 'random', 'mixed',
    'sine' or 'sysid', from the project type the file records.

    'mixed' is a random run with a sweep under it, which gets both a
    random report and a sine report (`run_report`). 'sysid' is also
    given for a streamed save shaped like a system identification (two
    streams, a quiet one and then a loud one); the app asks in that
    case, and this function chooses 'sysid'. A run of a type with no
    one-call report, such as a modal or transient run, raises
    ValueError.

    Parameters
    ----------
    run : str or os.PathLike
        The controller's `.nc4`.

    Returns
    -------
    str
        'random', 'mixed', 'sine' or 'sysid'.
    """
    # Brandon, 2026-10-02: a batch defaults to the likeliest reading.
    from .io.rattlesnake import project_type, streamed_sysid_candidate

    declared = project_type(run)
    if declared == 'System ID' or streamed_sysid_candidate(run):
        return 'sysid'
    kind = _REPORTS_BY_TYPE.get(declared or '')
    if kind is None:
        raise ValueError(
            f'{run} is {declared or "of no type hertzforge reports on"}: '
            'no one-call report exists for it — a project worked up in the '
            'window can still generate its report')
    return kind


#: the reports `run_report` can be told a run gets, by `kinds`
REPORT_KINDS = ('random', 'mixed', 'sine', 'sysid')


def run_report(run: Any = ASK, path: str | os.PathLike | None = None, *,
           last: Any = None,
           kinds: Any = None,
           geometry: Any = None,
           photos: Any = None,
           per_octave: int | None = None,
           unit_system: Any = None,
           marking: str | None = None,
           progress: Any = None) -> Any:
    """Read a Rattlesnake run and write the report its type calls for.

        hertzforge.run_report('run.nc4', 'report.html')
        hertzforge.run_report('run.nc4', 'reports/')
        hertzforge.run_report(['a.nc4', 'b.nc4'], 'reports/',
                                  geometry='article.stp')

    This one-call report reads the run's own type (`report_kind`) and
    writes that report. A random run gets `random_vibration_report`'s
    report, a sweep `sine_report`'s, a system identification
    `system_id_report`'s, and a random and sine run gets both a random
    and a sine report, as `<name>_random.html` and `<name>_sine.html`.
    For that run the random report reads only the last `last` seconds
    when they are given, and the sine report always reads the whole
    run, since a sweep cut short loses tones. A streamed save that
    looks like a system identification (two streams, quiet and then
    loud) is treated as one without asking. The function is named for
    what it takes, since `hertzforge.report` is the rendering
    package.

    The asking, the batch and the folder follow the same rules as the
    typed functions, and a batch may mix kinds. The keyword arguments
    are the union of theirs, and `per_octave` is used only for the
    random reports.

    Every run's kind is read before any report is written, so a batch
    holding a run with no one-call report raises ValueError before
    writing anything instead of stopping partway through. `kinds`
    overrides the reading run by run, for example for a restarted
    random run that was taken for a system identification or a file
    that records no type, and `last` can be given run by run too.
    `progress(done, total)` is called after each run, which is what the
    app's progress bar and Cancel use; a run is the smallest step, so a
    cancel takes effect between runs.

    Parameters
    ----------
    run : str, os.PathLike, sequence of them, or `hertzforge.ASK`
        The controller's `.nc4`, or a list of them for a batch. Required:
        left out, or `ASK`, it is refused with a message to name it, since
        the Python API opens no file dialog.
    path : str, os.PathLike or None, optional
        The file to write, or a folder (one that exists, or a name ending
        in a separator) the report is written into under the run's own
        name. Beside the run when omitted. Several runs need a folder or
        None.
    last : float or Mapping, optional
        Import only the last `last` seconds of the run; a shorter run is
        imported whole. For a random and sine run it applies to the
        random report only, and the sine report reads the whole run. A
        mapping gives each run its own value, by path; a run it leaves
        out, or maps to None, is read whole.
    kinds : Mapping, optional
        The report each run gets, by path: 'random', 'mixed' (a random
        and a sine report), 'sine' or 'sysid'. Any other value raises
        ValueError. A run it leaves out gets the report its file
        records (`report_kind`).
    geometry : str, os.PathLike, `hertzforge.ASK` or None, optional
        A geometry file to import and link to the run. None, the default,
        means no geometry; `ASK` is refused, as for the run.
    photos : str, os.PathLike or sequence of them, optional
        A folder of photographs, one photograph, or several in order.
    per_octave : int, optional
        Bands per octave for the banded PSD and specification. Defaults
        to 6. Only the random reports use it.
    unit_system : UnitSystem, optional
        The units the report is written in. Defaults to the package
        default, 'in-slinch-lbf-s (g)'.
    marking : str, optional
        The banner across the top and bottom of every page.
        No banner when omitted.
    progress : callable, optional
        Called as ``progress(done, total)`` before the first run and
        after each one. It may raise to stop the batch between runs.

    Returns
    -------
    str or list of str
        The path written, or a list of them when several runs were
        chosen, a list of runs was given, or a run was random and sine
        (two reports).
    """
    # The combined random-and-sine report was retired on 2026-10-05.
    # `kinds` is the per-run choice in Reports from Runs (2026-10-06),
    # and `progress` the hook its bar and Cancel use (2026-10-04).
    runs, many = _runs_of(run)
    chosen = {str(key): value for key, value in (kinds or {}).items()}
    wrong = sorted({str(value) for value in chosen.values()
                    if value not in REPORT_KINDS})
    if wrong:
        raise ValueError(f'no report is called {", ".join(wrong)}: '
                         f'the kinds are {", ".join(REPORT_KINDS)}')
    kinds = [chosen.get(str(one)) or report_kind(one) for one in runs]

    def seconds(one):
        # one number for the batch, or each run's own; read whole when
        # a mapping says nothing about it
        if isinstance(last, Mapping):
            return last.get(str(one))
        return last

    if geometry is ASK:
        raise ValueError(_NO_DIALOG.format(what='geometry'))
    if len(runs) > 1 and path is not None and not (
            os.path.isdir(os.path.expanduser(str(path)))
            or str(path).endswith((os.sep, '/'))):
        raise ValueError(
            f'{len(runs)} runs cannot be written to one file '
            f'{str(path)!r} — give a folder, or no path at all')
    workups = {
        'random': lambda one, geo: random_vibration_run(
            one, per_octave, last=seconds(one), geometry=geo, photos=photos),
        'sine': lambda one, geo: sine_run(one, last=seconds(one),
                                          geometry=geo, photos=photos),
        'sysid': lambda one, geo: system_id_run(one, last=seconds(one),
                                                geometry=geo, photos=photos),
    }
    written = []
    if progress is not None:
        progress(0, len(runs))
    for done, (one, kind) in enumerate(zip(runs, kinds), start=1):
        if kind == 'mixed':
            # two reports, each read the way its own test is: the
            # random from the last `last` seconds when given, the sweep
            # from the whole run, since a sweep cut short loses tones
            # (Brandon, 2026-10-05, when the combined report retired)
            stem, suffix = os.path.splitext(_report_path(one, path))
            suffix = suffix or '.html'
            written.append(_one_call_reports(
                one, f'{stem}_random{suffix}', geometry, unit_system,
                'random', workups['random'], marking=marking))
            written.append(_one_call_reports(
                one, f'{stem}_sine{suffix}', geometry, unit_system, 'sine',
                lambda whole, geo: sine_run(whole, geometry=geo,
                                            photos=photos),
                marking=marking))
        else:
            written.append(_one_call_reports(one, path, geometry,
                                             unit_system, kind,
                                             workups[kind], marking=marking))
        if progress is not None:
            progress(done, len(runs))
    return written if many or len(written) > 1 else written[0]


def system_id_report(run: Any = ASK,
                     path: str | os.PathLike | None = None, *,
                     last: float | None = None,
                     geometry: Any = None,
                     photos: Any = None,
                     unit_system: Any = None,
                     marking: str | None = None) -> Any:
    """Read a Rattlesnake system identification and write an HTML
    report.

        hertzforge.system_id_report('sysid.nc4', 'sysid.html')

    This is `system_id_run` followed by the System ID report: the
    measured FRFs, the coherence map, and the signal-to-noise ratio of
    the measurement at each line and for each channel. Where the ratio
    falls to zero decibels, the measurement is of the ambient noise,
    not of the structure.

    Batches and folders work as in `random_vibration_report`: a list
    of runs writes one report each, and `path` may be the file to write
    or the folder to write into.

    Parameters
    ----------
    run : str, os.PathLike, sequence of them, or `hertzforge.ASK`
        The controller's `.nc4`, or a list of them for a batch. Required:
        left out, or `ASK`, it is refused with a message to name it, since
        the Python API opens no file dialog.
    path : str, os.PathLike or None, optional
        The file to write, or a folder (one that exists, or a name ending
        in a separator) the report is written into under the run's own
        name. Beside the run when omitted. Several runs need a folder or
        None.
    last : float, optional
        Import only the last `last` seconds of the run; a shorter run is
        imported whole.
    geometry : str, os.PathLike, `hertzforge.ASK` or None, optional
        A geometry file to import and link to the run. None, the default,
        means no geometry; `ASK` is refused, as for the run.
    photos : str, os.PathLike or sequence of them, optional
        A folder of photographs, one photograph, or several in order.
    unit_system : UnitSystem, optional
        The units the report is written in. Defaults to the package
        default, 'in-slinch-lbf-s (g)'.
    marking : str, optional
        The banner across the top and bottom of every page.
        No banner when omitted.

    Returns
    -------
    str or list of str
        The path written, or a list of them when several runs were
        chosen or a list of runs was given.
    """
    return _one_call_reports(
        run, path, geometry, unit_system, 'sysid',
        lambda one, geo: system_id_run(one, last=last, geometry=geo,
                                       photos=photos),
        marking=marking)


def random_vibration_report(run: Any = ASK,
                            path: str | os.PathLike | None = None, *,
                            last: float | None = None,
                            geometry: Any = None,
                            photos: Any = None,
                            per_octave: int | None = None,
                            unit_system: Any = None,
                            marking: str | None = None) -> Any:
    """Read a Rattlesnake random vibration run and write an HTML report.

        hertzforge.random_vibration_report('run.nc4', 'report.html')
        hertzforge.random_vibration_report(
            'run.nc4', 'report.html', last=100.0,
            geometry='article.stp', photos='setup_photos/')
        hertzforge.random_vibration_report('run.nc4', 'reports/')

    Given a list of runs, it writes one report for each and returns the
    list. A run given without a `geometry` argument means no geometry.
    The Python API opens no file dialog, so a run left out, or `ASK` in
    either place, is refused with a message to name the file; in the
    app the shell asks.

    `path` may be the file to write, or a folder the report is written
    into under the run's own name with an `.html` extension. Without a
    path the report is written beside the run. Several runs need a
    folder or no path; a single file name raises ValueError.

    The whole workflow runs in one call: import the run (or only its
    last `last` seconds; a shorter run is imported whole), detect the
    averaging, compute the PSDs, put them and the specification on
    octave bands, compute the multiple coherence, bring in the geometry
    and the photographs when they are given, generate the Random
    Vibration report, and write it as one self-contained HTML file. The
    keyword arguments are `random_vibration_run`'s except `length_unit`,
    plus `unit_system` and `marking` for the report.

    It is `random_vibration_run` followed by `generate_report` and
    `export_report`. Use those instead when the project is wanted
    afterwards, to write the test summary or to save it as `.hforge`.

    Parameters
    ----------
    run : str, os.PathLike, sequence of them, or `hertzforge.ASK`
        The controller's `.nc4`, or a list of them for a batch. Required:
        left out, or `ASK`, it is refused with a message to name it, since
        the Python API opens no file dialog.
    path : str, os.PathLike or None, optional
        The file to write, or a folder (one that exists, or a name ending
        in a separator) the report is written into under the run's own
        name. Beside the run when omitted. Several runs need a folder or
        None.
    last : float, optional
        Import only the last `last` seconds of the run; a shorter run is
        imported whole.
    geometry : str, os.PathLike, `hertzforge.ASK` or None, optional
        A geometry file to import and link to the run. None, the default,
        means no geometry; `ASK` is refused, as for the run.
    photos : str, os.PathLike or sequence of them, optional
        A folder of photographs, one photograph, or several in order.
    per_octave : int, optional
        Bands per octave for the banded PSD and specification. Defaults
        to 6.
    unit_system : UnitSystem, optional
        The units the report is written in. Defaults to the package
        default, 'in-slinch-lbf-s (g)'.
    marking : str, optional
        The banner across the top and bottom of every page.
        No banner when omitted.

    Returns
    -------
    str or list of str
        The path written, or a list of them when several runs were
        chosen or a list of runs was given.
    """
    # The whole workflow in one call, with nothing to click (Brandon,
    # 2026-09-19).
    #
    # no length unit reaches the workup: the report draws the geometry
    # as a shape and never states a coordinate or a scale, so declaring
    # what the file's numbers meant changed one label and nothing else
    # (Brandon, 2026-09-22). The `_run` calls still take it, for a
    # project that lives on.
    return _one_call_reports(
        run, path, geometry, unit_system, 'random',
        lambda one, geo: random_vibration_run(one, per_octave, last=last,
                                              geometry=geo, photos=photos),
        marking=marking)
