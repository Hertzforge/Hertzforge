"""What a selection stands for: the objects picked in the tree, and no others.

A view or an action uses the objects picked, all of them, and reads no object
that is not picked. A link, the active geometry or an object's history says
which of the picked objects go together; it never brings in one that is not
picked. `reads` says which objects an operation would read beyond the ones its
params name, and `fill` offers an operation only when those are picked too, so
the action table, the views and a script asking `project.actions` agree.

The one object that brings others is one whose content is their names: matched
modes hold pairs of modes of two shape sets, a strain/stress set the shapes of
the modes it was read at, a time comparison its histories' records, a report
its blocks' objects.
"""

from __future__ import annotations

from itertools import combinations
from typing import Any, NamedTuple

from .actions import _fill
from .descriptors import Operation

Chosen = tuple[str, str, list[str]]


class Read(NamedTuple):
    """An object an operation reads that its params do not name."""

    #: the kind of object read
    kind: str
    #: the object, or None when there is none to read
    name: str | None
    #: the object it is read for
    of: str
    #: False for one that only adds a drawing: picked or not, the operation runs
    needed: bool = True
    #: why there is none to read, when picking one of the kind would not help
    none: str = ''


def linked_geometry(project: Any, name: str) -> str | None:
    """The geometry `name` is linked with, by name; None when it is linked with none."""
    from hertzforge.core.geometry import Geometry

    for member in project.object_group_of(name) or ():
        if isinstance(project.get(member), Geometry):
            return member
    return None


def stage_for(project: Any, name: str, picked: list[str]) -> str | None:
    """The geometry among the objects `picked` that `name` is drawn on: the one it is linked
    with, or for an object linked with none, the one geometry picked. None when no geometry
    picked is its own."""
    from hertzforge.core.geometry import Geometry

    stages = [other for other in picked if isinstance(project[other], Geometry)]
    linked = linked_geometry(project, name)
    if linked is not None:
        return linked if linked in stages else None
    return stages[0] if len(stages) == 1 else None


def apart(project: Any, first: str, second: str) -> bool:
    """Whether two objects are on two geometries, so comparing them reads both."""
    homes = project.geometry_for(first), project.geometry_for(second)
    return all(home is not None for home in homes) and homes[0][1] is not homes[1][1]


def _geometry(project: Any, name: str, needed: bool = True) -> Read:
    found = project.geometry_for(name)
    return Read('geometry', found[0] if found else None, name, needed,
                '' if found else f'{name} has no geometry; link one to it')


def _own(*params: str) -> Any:
    """Reads the geometry of the object each of these params names."""
    return lambda project, fill: [_geometry(project, fill[p]) for p in params]


def _compared(first: str, second: str) -> Any:
    """Reads both geometries of two shape sets on two; one they share only draws the pairs."""
    def read(project: Any, fill: dict[str, str]) -> list[Read]:
        names = fill[first], fill[second]
        needed = apart(project, *names)
        found = [_geometry(project, name, needed) for name in names]
        return found if needed else [one for one in found[:1] if one.name]

    return read


def _mapped(source: str, onto: str) -> Any:
    """Reads the geometry of the set moved, and the target's unless it is one itself; none
    when the two are on one, where there is nothing to map."""
    def read(project: Any, fill: dict[str, str]) -> list[Read]:
        from hertzforge.core.geometry import Geometry

        moved, target = fill[source], fill[onto]
        if not isinstance(project[target], Geometry) and all(
                project.geometry_for(name) for name in (moved, target)) and not apart(
                project, moved, target):
            return []
        return [_geometry(project, fill[p]) for p in (source, onto)
                if not isinstance(project[fill[p]], Geometry)]

    return read


def _at_table(shapes: str, table: str) -> Any:
    """Reads both geometries when a shape set and a channel table are linked with two."""
    def read(project: Any, fill: dict[str, str]) -> list[Read]:
        homes = (linked_geometry(project, fill[shapes]), linked_geometry(project, fill[table]))
        if None in homes or homes[0] == homes[1]:
            return []
        return [Read('geometry', home, fill[p])
                for home, p in zip(homes, (shapes, table), strict=True)]

    return read


def _expanded(project: Any, fill: dict[str, str]) -> list[Read]:
    """Modal records expanded at a channel table's channels read the shape set they are
    coordinates of, and both geometries when that set and the table are on two."""
    from hertzforge.core.channel_table import ChannelTable

    if not isinstance(project[fill['shapes']], ChannelTable):
        return []
    basis = project.modal_basis(fill['source'])
    if basis is None:
        return [Read('shape_set', None, fill['source'],
                     none='It was not transformed through a shape set of this project')]
    return [Read('shape_set', basis, fill['source']),
            *_at_table('shapes', 'table')(project, {'shapes': basis, 'table': fill['shapes']})]


def _table_of(param: str) -> Any:
    """Reads the channel table that describes a time history."""
    def read(project: Any, fill: dict[str, str]) -> list[Read]:
        found = project.channel_table_for(fill[param])
        return [Read('channel_table', found[0] if found else None, fill[param],
                     none='No channel table is linked with it')]

    return read


def _stressed(project: Any, fill: dict[str, str]) -> list[Read]:
    """Reads the model an element shape set is on, and the geometry the forces are given on
    when that is another, since they are placed on the model by it."""
    from hertzforge.core.element_stress import drives_of

    source, response = fill['source'], fill['response']
    found = [_geometry(project, source)]
    if apart(project, source, response) and drives_of(project[response]):
        found.append(_geometry(project, response))
    return found


def _ranges_of(param: str) -> Any:
    """Reads the channel table that states the ranges of a time history, where one is linked with
    it: with none, the range is the one typed in the form."""
    def read(project: Any, fill: dict[str, str]) -> list[Read]:
        found = project.channel_table_for(fill[param])
        return [Read('channel_table', found[0], fill[param])] if found else []

    return read


def _checked_against(project: Any, fill: dict[str, str]) -> list[Read]:
    """An RMS check with no time history picked reads the one the spectrum was computed from."""
    if fill.get('history') or project.rms_source(fill['spectrum']) is not None:
        return []
    return [Read('time_history', None, fill['spectrum'],
                 none='It does not say which time history it was computed from: pick that one too')]


def _made_with(param: str) -> Any:
    """Reads the sines a mixed specification was made with, when none are picked beside it."""
    def read(project: Any, fill: dict[str, str]) -> list[Read]:
        from hertzforge.core.data import Specification
        from hertzforge.io.seeds import tones_with

        floor = project[fill[param]]
        if fill.get('tones') or not isinstance(floor, Specification):
            return []
        found = tones_with(project, fill[param])
        return [Read('sine_sweep_specification', found, fill[param])] if found else []

    return read


def _revision_before(project: Any, fill: dict[str, str]) -> list[Read]:
    """An issued revision with no other picked is compared with the one before it."""
    if fill.get('before') or project.issued_as(fill['revision']) is None:
        return []
    from .ops_specify_revisions import revision_before
    from .projects import kind_of

    found = revision_before(project, fill['revision'])
    return [Read(kind_of(project[found or fill['revision']]), found, fill['revision'],
                 none='It is a first revision: pick the one to compare it with too')]


def _computed_from(param: str) -> Any:
    """Reads the time history an object was computed from."""
    def read(project: Any, fill: dict[str, str]) -> list[Read]:
        from hertzforge.core.data import TimeHistory

        source = (project.provenance.get(fill[param]) or {}).get('source')
        held = isinstance(project.get(source), TimeHistory) if source else False
        return [Read('time_history', source if held else None, fill[param],
                     none='It was not computed from a time history in this project')]

    return read


def _sweep(project: Any, fill: dict[str, str]) -> list[Read]:
    return [] if fill.get('specification') else [Read('sine_sweep_specification', None,
                                                      fill['source'])]


#: what an operation reads beyond its params, by its id. An operation that comes to read
#: another object is given a param for it, or a row here
READS: dict[str, Any] = {
    'project.element_shapes': _own('source'),
    'project.compute_element_stress': _stressed,
    'project.plan_instrumentation': _own('source'),
    'project.sensors': _own('table'),
    'project.set_projection': _mapped('first', 'second'),
    'project.project_onto_basis': _mapped('source', 'onto'),
    'project.expand_modes': _mapped('source', 'onto'),
    'project.projection_overlay': _mapped('first', 'second'),
    'project.match_modes': _compared('first', 'second'),
    'project.add_matches': _compared('first', 'second'),
    'project.project_onto_channels': _mapped('source', 'table'),
    'project.export_state_space': _at_table('shapes', 'table'),
    'project.expand': _expanded,
    'project.overload': _table_of('history'),
    'project.rms_check': _checked_against,
    **dict.fromkeys(('project.propose_shocks', 'project.suggest_shock_settings',
                     'project.screen_shocks', 'project.reduce_shocks', 'project.limit_shocks',
                     'project.replicate_shock'), _ranges_of('source')),
    **dict.fromkeys(('project.check_feasibility', 'project.issue_to_mixed',
                     'project.issue_to_mimo_mixed'), _made_with('specification')),
    'project.margin_on_tones': _made_with('floor'),
    'project.compare_revisions': _revision_before,
    'project.extract_sine': _sweep,
    'project.transmissibility': _computed_from('frf'),
    'project.partial_coherence': _computed_from('coherence'),
}


def reads(project: Any, op_id: str, fill: dict[str, str]) -> list[Read]:
    """The objects `op_id`, filled with `fill`, reads that no param names."""
    found = READS[op_id](project, fill) if op_id in READS else []
    named = set(fill.values())
    return list(dict.fromkeys(one for one in found if one.name not in named))


def words(kind: str) -> str:
    """An object kind in a sentence."""
    return kind.replace('_', ' ')


def fill(project: Any, op: Operation, chosen: list[Chosen]) -> tuple[dict[str, str] | None, str]:
    """(the object params `chosen` [(name, kind, verbs)] fill, why it cannot run on them).

    Every object picked is used: it fills a param, or is one the operation reads (`reads`).
    None with '' when the operation is not for these objects, and None with a reason when it
    would be if another object were picked, or the ones picked went together."""
    whole = _fill(op, chosen)
    missing = ''
    if whole is not None:
        lacking = [one for one in reads(project, op.id, whole) if one.needed]
        if not lacking:
            return whole, ''
        missing = _pick_too(lacking)
    if op.id not in READS:
        return None, ''
    for count in range(1, min(len(chosen), 4)):
        for beside in combinations(chosen, count):
            rest = [c for c in chosen if c not in beside]
            filled = _fill(op, rest)
            if filled is None:
                continue
            found = reads(project, op.id, filled)
            names = {c[0] for c in beside}
            lacking = [one for one in found if one.needed and one.name not in names]
            if names <= {one.name for one in found}:
                if not lacking:
                    return filled, ''
                missing = missing or _pick_too(lacking)
            elif lacking and {c[1] for c in beside} <= {one.kind for one in lacking}:
                missing = missing or _not_its_own(project, lacking[0], beside)
    return None, missing


def _pick_too(lacking: list[Read]) -> str:
    none = next((one for one in lacking if one.name is None), None)
    if none is not None:
        return none.none or f'It needs a {words(none.kind)} picked too'
    return f'It needs {" and ".join(str(one.name) for one in lacking)} picked too'


def _not_its_own(project: Any, one: Read, beside: tuple[Chosen, ...]) -> str:
    picked = next(c[0] for c in beside if c[1] == one.kind)
    if one.name is None or one.name not in (project.object_group_of(one.of) or ()):
        return f'{one.of} is linked with no {words(one.kind)}: link it with {picked}'
    return f'{one.of} goes with {one.name}, not {picked}'
