"""Strain and stress shapes in the window: reading a solved model's modes
element by element (`Project.element_shapes`), and drawing a set on its
model each element its own color, its modes swinging or modal
coordinates played (`show.show`, `show.element_values`).

The view is the model's mode shape, or a clip of modal coordinates,
animated, with the elements read drawn over it in the colormap
(`element_values`). The service sends each mode's tensor at each
element's centroid once; the shell sums them with the modal coordinates
each frame and forms the scalar chosen (von Mises, a principal stress or
one component) from the summed tensor, so a clip is never stored element
by element in time. Strain and stress jump from one element to the next,
so each element keeps its own flat color rather than a value averaged at
the nodes. The rest of the model is drawn gray.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np

from . import views as v
from .descriptors import Operation, Param
from .mesh import drawn_mesh
from .mode_pairs import translations
from .parsing import parse_id_runs, parse_optional_picks
from .protocol import core_refusals, refused

SOURCE = Param('source', 'Shape set', 'enum', options_from='verb:element_shapes')
GROUPS = Param('groups', 'Element groups, blank for every solid group', 'string', default='')
MODES = Param('modes', 'Modes, blank for all', 'string', default='')
#: what each quantity is in, in SI: strain has no unit, stress is a pressure
UNITS = {'strain': '', 'stress': 'Pa'}


def outside_faces(geometry: Any, elements: Any) -> list[tuple[tuple[int, ...], int]]:
    """The outside of a set of solid elements: every face no second element of the set
    shares, as its corners' node rows and its element's index in `elements`."""
    from hertzforge.core.geometry import solid_faces

    where = {int(e): k for k, e in enumerate(np.asarray(geometry.elem_id))}
    index = {int(n): k for k, n in enumerate(np.asarray(geometry.node_id))}
    faces: dict[tuple[int, ...], tuple[tuple[int, ...], int]] = {}
    for owner, element in enumerate(elements):
        conn = [int(n) for n in geometry.elem_conn[where[int(element)]]]
        for face in solid_faces(len(conn)):
            corners = tuple(index[conn[k]] for k in face)
            key = tuple(sorted(corners))
            if key in faces:
                del faces[key]
            else:
                faces[key] = (corners, owner)
    return list(faces.values())


def element_skin(geometry: Any, elements: Any) -> tuple[np.ndarray, np.ndarray]:
    """`outside_faces` as triangles of node rows (u32 [T, 3]), each face fanned from its
    first corner, and each triangle's element, as its index in `elements` (u32 [T])."""
    return fanned(outside_faces(geometry, elements))


def fanned(faces: list[tuple[tuple[int, ...], int]]) -> tuple[np.ndarray, np.ndarray]:
    """Faces with their owners as `element_skin` gives them."""
    triangles, owners = [], []
    for corners, owner in faces:
        for k in range(1, len(corners) - 1):
            triangles.append((corners[0], corners[k], corners[k + 1]))
            owners.append(owner)
    return (np.asarray(triangles, dtype=np.int64).reshape(-1, 3),
            np.asarray(owners, dtype=np.int64))


def color_choices() -> list[dict[str, str]]:
    """What a set can be colored by, in the order its menu lists them: each stress, then
    each strain component, as `value` ('stress:von_mises'), `label` and `group`."""
    from hertzforge.core.element_shapes import COMPONENTS
    from hertzforge.core.stress_scalars import LABELS, SCALARS

    # a component says which it is of, so the menu reads when it is closed
    stresses = [{'value': f'stress:{name}', 'group': 'Stress',
                 'label': LABELS[name].removesuffix(' stress')}
                for name in SCALARS]
    return stresses + [{'value': f'strain:{name}', 'group': 'Strain', 'label': f'Strain {name}'}
                       for name in COMPONENTS]


def largest_component(shapes: Any, quantity: str) -> str:
    """The component that reaches furthest at the elements' centroids over
    every mode: what a recording colored by 'largest' is drawn by."""
    from hertzforge.core.element_shapes import COMPONENTS

    held = np.abs(shapes.tensors(quantity, np.flatnonzero(shapes.point == 0)))
    if not held.size:
        return COMPONENTS[0]
    return COMPONENTS[int(np.argmax(held.max(axis=(0, 1))))]


def _source_modes(project: Any, name: str, shapes: Any) -> tuple[Any, list[int] | None]:
    """The shape set an element shape set was read from and the index there
    of each of its modes, or (None, None) when that set is gone or no
    longer has them."""
    from hertzforge.core.shapes import ShapeSet

    record = (getattr(project, 'provenance', {}) or {}).get(name) or {}
    source = record.get('source')
    if record.get('verb') != 'element_shapes' or source not in project:
        return None, None
    modal = project[source]
    if not isinstance(modal, ShapeSet):
        return None, None
    chosen = (record.get('params') or {}).get('modes')
    picks = list(chosen) if chosen is not None else list(range(shapes.num_shapes))
    if len(picks) != shapes.num_shapes or max(picks, default=-1) >= modal.num_shapes:
        return None, None
    if not np.allclose(modal.frequency[picks], shapes.frequency):
        return None, None
    return modal, picks


def color_scalar(shapes: Any, quantity: str, component: str) -> str:
    """The scalar a set is colored by: `component`, or the component that
    reaches furthest for 'largest'. Strain is colored by one component; von
    Mises, Tresca and the principal stresses are stresses."""
    from hertzforge.core.element_shapes import COMPONENTS, QUANTITIES
    from hertzforge.core.stress_scalars import SCALARS

    if quantity not in QUANTITIES:
        raise ValueError(f'{quantity!r} is not strain or stress')
    if component == 'largest':
        return largest_component(shapes, quantity)
    if component not in SCALARS:
        raise ValueError(f'{component!r} is not a component or a stress scalar: largest, '
                         + ', '.join(SCALARS))
    if quantity == 'strain' and component not in COMPONENTS:
        raise ValueError(f'{component.replace("_", " ")} is a stress; strain is colored by one '
                         'component: ' + ', '.join(COMPONENTS))
    return component


def colored_elements(geometry: Any, name: str, shapes: Any, groups: str) -> np.ndarray:
    """Which of the set's elements are colored (a mask over `shapes.elements`):
    those in the element groups `groups` names, or every one for blank."""
    elements = np.asarray(shapes.elements)
    if not groups.strip():
        return np.ones(elements.size, dtype=bool)
    wanted = parse_id_runs(groups, 'an element group number')
    group_of = dict(zip(np.asarray(geometry.elem_id).tolist(),
                        np.asarray(geometry.elem_group).tolist(), strict=True))
    held = np.array([group_of[int(e)] for e in elements], dtype=np.int64)
    mask = np.isin(held, wanted)
    if not mask.any():
        names = _group_names(geometry)
        raise ValueError(f'{name} read no element of {", ".join(names(g) for g in wanted)}; '
                         f'it read {", ".join(names(g) for g in sorted(set(held.tolist())))}')
    return mask


#: how many element groups a reading or a note names before it counts the rest
NAMED = 6


def _group_names(geometry: Any) -> Callable[[int], str]:
    """What each element group is called, as the tree lists it: its name, or its number
    when it has none."""
    names = {int(g): str(n).strip() for g, n in
             zip(geometry.group_id, geometry.group_name, strict=True)}
    return lambda group: names.get(int(group)) or f'Element group {int(group)}'


def group_words(geometry: Any, elements: Any) -> list[str]:
    """The element groups `elements` (ids) are in, by name, with how many of them each
    holds, in the geometry's own order; past `NAMED` of them, the rest are counted."""
    wanted = np.isin(np.asarray(geometry.elem_id), np.asarray(elements))
    ids, counts = np.unique(np.asarray(geometry.elem_group)[wanted], return_counts=True)
    held = dict(zip(ids.tolist(), counts.tolist(), strict=True))
    names = _group_names(geometry)
    said = [f'{names(g)} ({held[g]:,} element{"s" * (held[g] != 1)})'
            for g in (int(g) for g in geometry.group_id) if g in held]
    more = len(said) - NAMED
    return said[:NAMED] + ([f'{more} more group{"s" * (more != 1)}'] if more > 0 else [])


def groups_text(geometry: Any, elements: Any) -> str:
    """`group_words` in one line."""
    return ', '.join(group_words(geometry, elements))


def elements_of(geometry: Any, groups: Any) -> np.ndarray:
    """The ids of the elements in these element groups."""
    return np.asarray(geometry.elem_id)[
        np.isin(np.asarray(geometry.elem_group), [int(g) for g in groups])]


def element_colors(shapes: Any, rows: list[int], quantity: str, component: str,
                   mask: np.ndarray, color_max: float = 0.0, coordinates: Any = None) -> dict:
    """How a set's elements are colored, without the faces they are drawn as: the set's
    modes `rows`, in the order the view plays them, as each element's tensor at its centroid
    (modes, elements, 6, in SI) for the elements `mask` keeps, and the top of the color
    scale. That is `color_max` (SI) when above 0, else the largest value shown: over the clip
    of `coordinates` (modes, samples), or over each mode's cycle for modes."""
    from hertzforge.core.stress_scalars import LABELS, clip_peak, mode_peaks

    scalar = color_scalar(shapes, quantity, component)
    tensors = np.array(shapes.tensors(quantity, np.flatnonzero(shapes.point == 0)[mask], rows),
                       dtype=np.float64)
    # a rigid-body mode strains nothing, and what it holds is round-off: drawn as
    # the zero it is, not spread over the whole colormap by its own peak
    tensors[np.asarray(shapes.frequency)[rows] == 0.0] = 0.0
    stated = bool(color_max and color_max > 0)
    if stated:
        top = [float(color_max)] * (len(rows) if coordinates is None else 1)
    elif coordinates is None:
        top = [float(p) for p in mode_peaks(tensors, scalar)]
    else:
        top = [clip_peak(tensors, coordinates, scalar)]
    out = {'quantity': quantity,
           'label': LABELS[scalar] if quantity == 'stress' else f'Strain {scalar}',
           'unit': UNITS[quantity], 'scalar': scalar, 'elements': int(mask.sum()),
           'shapes': np.ascontiguousarray(tensors, np.float32), 'max': top}
    if stated:
        out['stated'] = True
    return out


def element_field(geometry: Any, name: str, shapes: Any, rows: list[int], quantity: str,
                  component: str, mask: np.ndarray, color_max: float = 0.0,
                  coordinates: Any = None) -> dict:
    """The `element_values` of a view: `element_colors`, with the outside faces of
    the elements `mask` keeps as rows of `geometry`'s nodes (the caller maps them to
    its own drawing)."""
    elements = np.asarray(shapes.elements)
    have = set(np.asarray(geometry.elem_id).tolist())
    missing = [int(e) for e in elements[mask] if int(e) not in have]
    if missing:
        raise ValueError(f'the geometry no longer has element {missing[0]}, which {name} '
                         'was read at: read it again')
    skin, owner = element_skin(geometry, elements[mask])
    return {**element_colors(shapes, rows, quantity, component, mask, color_max, coordinates),
            'triangles': skin, 'owner': np.ascontiguousarray(owner, np.uint32)}


def with_rows(rows: np.ndarray, triangles: np.ndarray, lines: np.ndarray, extra: np.ndarray,
              num_nodes: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """A drawing (`drawn_mesh`'s rows, triangles and lines) with the nodes
    `extra` drawn too, as (rows, triangles, lines, each geometry node's
    drawn index or -1): the skin of a group inside the model has nodes the
    model's own drawing leaves out."""
    every = np.union1d(rows, np.asarray(extra, dtype=np.int64).ravel())
    remap = np.full(num_nodes, -1, dtype=np.int64)
    remap[every] = np.arange(every.size)
    return every, remap[rows][triangles], remap[rows][lines], remap


def element_view(project: Any, name: str, picked: list[int] | None = None,
                 quantity: str = 'stress', component: str = 'von_mises',
                 title: str | None = None, color_groups: str = '',
                 color_max: float = 0.0) -> dict:
    """An element shape set on its model: the modes picked (all when
    None), each animated by the shape set it was read from while that set
    is still in the project, with the elements read (those of the element
    groups `color_groups` when given) colored by one scalar of their tensor
    at their centroids through each mode's cycle."""
    shapes = project[name]
    found = project.geometry_for(name)
    if found is None:
        raise refused(f'{name} has no geometry to be drawn on: link it with its model')
    geometry_name, geometry = found
    picks = list(picked) if picked else list(range(shapes.num_shapes))
    try:
        mask = colored_elements(geometry, name, shapes, color_groups)
        field = element_field(geometry, name, shapes, picks, quantity, component, mask,
                              color_max)
    except ValueError as error:
        raise refused(str(error).replace('the geometry', geometry_name, 1)) from None
    rows, triangles, lines = drawn_mesh(geometry)
    every, triangles, lines, remap = with_rows(rows, triangles, lines, field['triangles'],
                                               geometry.num_nodes)
    field['triangles'] = np.ascontiguousarray(remap[field['triangles']], np.uint32)
    modal, source_modes = _source_modes(project, name, shapes)
    if modal is not None:
        moved = translations(geometry, modal, modal.shape_matrix, every,
                             [source_modes[k] for k in picks])
    else:
        moved = np.zeros((len(picks), every.size, 3))
    modes = [v.mode(k + 1, float(shapes.frequency[k]), float(shapes.damping[k]), moved[i])
             for i, k in enumerate(picks)]
    label = field['label']
    out = v.shape3d(title or f'{label} of {name} on {geometry_name}',
                    'm' if geometry.units_defined else 'undefined',
                    np.asarray(geometry.node_xyz, dtype=float)[every], modes,
                    triangles=triangles, lines=lines,
                    node_ids=np.asarray(geometry.node_id)[every],
                    normalization='mass')
    out['element_values'] = field
    from .show import _home

    # the geometry's own view, so a model built with Y up opens upright, as `show` draws it
    _home(project, [out], [geometry_name])
    notes = []
    if color_groups.strip():
        notes.append(f'colored: {groups_text(geometry, shapes.elements[mask])}')
    if any(shapes.frequency[k] == 0.0 for k in picks):
        notes.append('a rigid-body mode at 0 Hz strains nothing, and is drawn at zero')
    if modal is None:
        notes.append(f'the shape set {name} was read from is gone, so its modes are drawn '
                     'still')
    if notes:
        out['note'] = '; '.join(notes)
    return out


def played_rows(project: Any, name: str, basis: str, played: list[int]) -> list[int]:
    """The set's mode for each mode of `basis` a clip plays (`played`, from 0),
    in that order; ValueError when the set was not read from `basis` or does
    not hold one of them."""
    shapes = project[name]
    modal, picks = _source_modes(project, name, shapes)
    source = ((getattr(project, 'provenance', {}) or {}).get(name) or {}).get('source')
    if modal is None or source != basis:
        said = f'from {source}' if source else 'from no shape set still in the project'
        raise ValueError(f'{name} was read {said}, and the clip plays {basis}: read the strain '
                         f'and stress of {basis}')
    where = {s: k for k, s in enumerate(picks)}
    missing = [s for s in played if s not in where]
    if missing:
        raise ValueError(f'{name} holds no strain or stress for mode {missing[0] + 1} of '
                         f'{basis}, which the clip plays: read every mode it plays')
    return [where[s] for s in played]


def read_rows(geometry: Any, shapes: Any) -> list[dict]:
    """What a set holds, for the reading beside its drawing: the element groups and
    modes it was read at, and its size."""
    from hertzforge.core.element_shapes import LIMIT, size_text

    lowest, highest = float(shapes.frequency.min()), float(shapes.frequency.max())
    modes = f'{shapes.num_shapes:,}, {lowest:.4g} to {highest:.4g} Hz'
    return [v.row('Element groups', groups_text(geometry, shapes.elements), None, 'info'),
            v.row('Modes', modes if shapes.num_shapes > 1 else f'1, {lowest:.4g} Hz', None,
                  'info'),
            v.row('Elements', float(len(shapes.elements)), '', 'info'),
            v.row('Stress points', float(shapes.num_points), '', 'info'),
            v.row('Size', f'{size_text(shapes.strain.nbytes)} of the '
                  f'{LIMIT / 2 ** 30:.0f} GB a set may hold', None, 'info')]


#: what to do about which groups and modes are read: they are picked in the tree, where
#: the action has no field for them
PICK = 'Pick element groups or modes in the project tree to read only those'


def element_shapes(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.element_shapes`: a solved model's modes read as strain at each
    solid element's centroid and rule points (`Project.element_shapes`), drawn
    on the model by its von Mises stress."""
    from hertzforge.core.element_shapes import TooLarge

    name = params['source']
    modal = project[name]
    found = project.geometry_for(name)
    if found is None:
        raise refused(f'{name} has no geometry: link it with the model it was solved on')
    geometry = found[1]
    groups = None
    if params['groups'].strip():
        known = [int(g) for g in geometry.group_id]
        groups = parse_id_runs(params['groups'], 'an element group number')
        for group in groups:
            if group not in known:
                raise refused(f'{found[0]} has element groups {", ".join(map(str, known))}; '
                              f'not {group}')
    modes = parse_optional_picks(params['modes'], modal.num_shapes, 'mode')
    with core_refusals():
        try:
            added = project.element_shapes(name, groups=groups, modes=modes)
        except TooLarge as error:
            raise ValueError(f'{error}. {PICK}') from None
    return [element_view(project, added),
            v.reading(added, [v.row('Added', added, None, 'info'),
                              *read_rows(geometry, project[added])])]


OPERATIONS = (
    Operation(
        id='project.element_shapes', title='Strain/Stress', workspace='modal',
        summary='A solved model\'s modes read as strain at each solid element\'s centroid and '
                'integration points, with the elasticity that makes it stress, drawn on the '
                'model by its von Mises stress.',
        params=(SOURCE, GROUPS, MODES), outputs=('shape3d', 'reading'), run=element_shapes),
)
