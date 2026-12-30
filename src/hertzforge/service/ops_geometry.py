"""Editing a geometry and what is drawn on it, and the project's own
structure: the entity tables, the coordinate system gizmo,
the DOF arrows and sensors of the 3-D view,
Auto Compute, channel roles and DOF names, a channel table's
control loops, and the object groups.

A geometry's nodes, coordinate systems, elements and element groups are
added, set and deleted through the geometry's own methods
(`core.entities.VERBS`), and elements and element groups are deleted
through the project's, which keep the nodes data is measured at. Each
edit returns the geometry drawn and the table of that kind of entity,
the columns of the entity tables. A `shape3d` has no
markers, so a coordinate system's axes and a DOF arrow are drawn as
extra nodes and lines of the mesh; a sensor's body is a solid of its own
(`bodies`).
"""

from __future__ import annotations

import copy
import math
from typing import Any

import numpy as np

from hertzforge.core.geometry import point_extent
from hertzforge.drawing.viz.geometry import dof_arrow_solids

from . import display_units, group_cells
from . import views as v
from .descriptors import TREE_PICKS, Operation, Option, Param, Workspace
from .mesh import drawn_mesh, element_colors
from .ops_files import SAVED_KINDS
from .ops_project import DATA_KINDS
from .ops_project import MORE as MORE_HISTORIES
from .ops_project import MORE_RECORDS as MORE_PICKS
from .parsing import each_picked, parse_id_runs, parse_optional_picks
from .protocol import core_refusals, refused, refusing

ANY = 'objects:' + '|'.join(SAVED_KINDS)

GEOMETRY = Param('geometry', 'Geometry', 'enum', options_from='objects:geometry')
KIND = Param('kind', 'Entities', 'enum', default='nodes', options=(
    Option('nodes', 'Nodes'), Option('coordinate_systems', 'Coordinate systems'),
    Option('elements', 'Elements'), Option('groups', 'Element groups')))

LABELS = {'nodes': 'node', 'coordinate_systems': 'coordinate system',
          'elements': 'element', 'groups': 'element group'}
ID_ARRAYS = {'nodes': 'node_id', 'coordinate_systems': 'cs_id', 'elements': 'elem_id',
             'groups': 'group_id'}


# ---- drawing ------------------------------------------------------------------------
def _drawn(title: str, geometry: Any, extra_nodes: Any = None,
           extra_lines: Any = None) -> dict:
    """The geometry with every node, its faces and lines, and `extra_nodes`
    joined by `extra_lines` (indices into `extra_nodes`): the axes, arrows
    or bodies drawn on it, which a `shape3d` has no markers for."""
    used, triangles, lines = drawn_mesh(geometry)
    xyz = np.asarray(geometry.node_xyz, dtype=float).reshape(-1, 3)
    nodes = xyz
    lines = used[lines].reshape(-1, 2)
    triangles = used[triangles].reshape(-1, 3)
    if extra_nodes is not None and len(extra_nodes):
        nodes = np.vstack([xyz, np.asarray(extra_nodes, dtype=float).reshape(-1, 3)])
        lines = np.vstack([lines, np.asarray(extra_lines, dtype=np.int64).reshape(-1, 2)
                           + len(xyz)])
    # the solids not meshed yet, after every node so a node's row stays its own: the model
    # looks the same whatever part of it is picked (Brandon, 2026-11-10)
    soup = _solid_surfaces(geometry)
    if len(soup):
        triangles = np.vstack([triangles, len(nodes) + np.arange(len(soup)).reshape(-1, 3)])
        nodes = np.vstack([nodes, soup])
    from . import scans

    # the nodes no line or face is drawn through, as points, so a geometry of measured
    # points shows while its coordinate system is moved or one of its groups is picked
    points, _note = scans.layers(geometry)
    # the first rows are the geometry's own nodes, so their ids caption and number them;
    # every element in its own color, as the plot of the geometry draws it
    return v.shape3d(title, 'm' if geometry.units_defined else 'undefined', nodes, [],
                     triangles=triangles, lines=lines, node_ids=np.asarray(geometry.node_id),
                     element_colors=element_colors(geometry),
                     **({'points': points} if points else {}))


def _solid_surfaces(geometry: Any) -> np.ndarray:
    """The corners of the triangles of every standing solid's surface, three to a triangle;
    a solid the kernel cannot make is left out."""
    from hertzforge.core import solids

    soups = []
    for item in solids.top_level(geometry):
        try:
            soups.append(solids.shape_triangles(solids.shape(geometry, item.id)).reshape(-1, 3))
        except ValueError:
            continue
    return np.concatenate(soups) if soups else np.empty((0, 3))


def frames(geometry: Any, drawn: Any = None) -> list[dict[str, Any]]:
    """Each coordinate system's origin and three axes, and how long to draw them, as a
    `shape3d`'s `frames`: the view draws them as the gimbal is drawn, X red, Y green and
    Z blue arrows (Brandon, 2026-11-10). Their length is a share of the model's size, the
    points `drawn` (solids too) when given, else its nodes."""
    matrices = np.asarray(geometry.cs_matrix, dtype=float).reshape(-1, 4, 3)
    model = np.asarray(geometry.node_xyz if drawn is None else drawn, dtype=float).reshape(-1, 3)
    points = np.vstack([model, matrices[:, 3]])
    length = 0.25 * point_extent(points)
    return [{'origin': [float(c) for c in matrix[3]],
             'axes': [[float(c) for c in matrix[axis]] for axis in range(3)],
             'length': float(length)} for matrix in matrices]


# ---- tables -------------------------------------------------------------------------

def id_runs_text(ids: Any) -> str:
    """Ids as sorted runs without repeats, `[1,2,3,7,9,10]` as
    '1-3 7 9-10'."""
    ids = np.unique(np.asarray(list(ids), dtype=np.int64))
    if not len(ids):
        return ''
    runs, start, previous = [], int(ids[0]), int(ids[0])
    for value in (int(i) for i in ids[1:]):
        if value == previous + 1:
            previous = value
            continue
        runs.append((start, previous))
        start = previous = value
    runs.append((start, previous))
    return ' '.join(str(a) if a == z else f'{a}-{z}' for a, z in runs)


def _group_label(geometry: Any, row: int) -> str:
    """An element group's name, or 'element group N' when it has none."""
    name = geometry.group_name[row].strip()
    return name or f'element group {int(geometry.group_id[row])}'


def _number(value: Any) -> str:
    return f'{float(value):.6g}'


#: past this many rows an entity table sends its first rows and its count, and the shell
#: asks for the rest as they scroll into view (`project.entity_rows`): a million elements
#: whole took 2 s to write and 80 MB to send (2026-11-10)
PAGE_ROWS = 1000


def part_link(kind: str, name: str) -> str:
    """What ties the views of one kind of a geometry's entities: one marked in one view
    (a row of the node table, a click in the 3-D view, a row of the tree) is marked in the
    others. The shell's tree builds the same words for its rows.

    Parameters
    ----------
    kind : str
        'nodes', 'systems' or 'elements'.
    name : str
        The geometry's name in the project.

    Returns
    -------
    str
        The link the views carry, as `marks.link` or a `mark_sets` entry's `link`.
    """
    return f'{kind}:{name}'


#: the kinds of coordinate system a node can be placed in, each a node table of its own
PLACEMENTS = ('cartesian', 'cylindrical', 'spherical')

#: what a node's three coordinates are in each kind of system, as (name, unit): a length,
#: in whatever unit lengths are in, where the unit is None
COORDINATES = {
    'cartesian': (('X', None), ('Y', None), ('Z', None)),
    'cylindrical': (('R', None), ('θ', '°'), ('Z', None)),
    'spherical': (('R', None), ('θ from Z', '°'), ('φ', '°')),
}


def node_placements(geometry: Any) -> np.ndarray:
    """Per node, the kind of system it is placed in (`PLACEMENTS`): a node placed in a
    system the geometry does not have is placed in global, cartesian, coordinates."""
    kinds = {int(cs): int(code) for cs, code in zip(geometry.cs_id, geometry.cs_type,
                                                     strict=True)}
    held, back = np.unique(np.asarray(geometry.node_def_cs, dtype=np.int64),
                           return_inverse=True)
    words = np.array([PLACEMENTS[kinds.get(int(cs), 0)] for cs in held] or [''])
    return words[back] if len(back) else np.zeros(0, dtype=words.dtype)


def placements_shown(geometry: Any) -> list[str]:
    """The node tables a geometry's Edit shows, one for each kind of system its nodes are
    placed in, each with the coordinates that system has; a geometry of none but
    cartesian ones, or of no nodes, has its one table."""
    present = set(node_placements(geometry).tolist())
    return [kind for kind in PLACEMENTS if kind in present] or ['cartesian']


def picked_rows(geometry: Any, kind: str, family: str = '', groups: str = '',
                placement: str = '') -> np.ndarray | None:
    """The rows, by index, of the part an entity table is about: a family's elements,
    element groups' elements or the groups themselves, or the nodes placed in one kind of
    system (`placement`). None for every row."""
    from hertzforge.core.geometry import element_family

    if kind == 'nodes' and placement:
        if placement not in PLACEMENTS:
            raise ValueError(f'a node is placed in a system that is one of '
                             f'{", ".join(PLACEMENTS)}, not {placement!r}')
        return np.flatnonzero(node_placements(geometry) == placement)

    if kind == 'elements' and family:
        codes = np.asarray(geometry.elem_type, dtype=int)
        kept = [c for c in np.unique(codes) if element_family(int(c)) == family]
        return np.flatnonzero(np.isin(codes, kept))
    if kind in ('elements', 'groups') and groups:
        wanted = parse_id_runs(groups)
        held = geometry.elem_group if kind == 'elements' else geometry.group_id
        return np.flatnonzero(np.isin(np.asarray(held, dtype=int), wanted))
    return None


def entity_columns(geometry: Any, kind: str, placement: str = '') -> list[str]:
    """An entity table's column titles, lengths in the geometry's stored unit. A node
    table of the nodes placed in cylindrical or spherical systems names their coordinates
    as those systems do, each in its own unit, angles in degrees."""
    unit = 'm' if geometry.units_defined else 'units undefined'
    if kind == 'nodes':
        coordinates = [f'{name} [{own or unit}]'
                       for name, own in COORDINATES[placement or 'cartesian']]
        return ['Node', *coordinates, 'Placement CS', 'Displacement CS']
    if kind == 'coordinate_systems':
        return ['CS', 'Name', 'Type', *(f'Origin {a} [{unit}]' for a in 'XYZ'),
                *(f'Rotation {a} [°]' for a in 'XYZ')]
    if kind == 'elements':
        return ['Element', 'Type', 'Element group', 'Nodes', 'Color']
    return ['Element group', 'Name', 'Elements', 'Elements are', 'Count',
            *group_cells.titles(geometry)]


def entity_rows(geometry: Any, kind: str, indices: Any) -> list[list[str]]:
    """The cells of the entities at `indices`, and of no others: a page of a long table
    is written without writing the rest."""
    from hertzforge.core.geometry import CS_TYPES, ELEMENT_TYPES
    from hertzforge.drawing.viz.geometry import color_text
    from hertzforge.rotate import angles_of

    indices = [int(k) for k in indices]
    if kind == 'nodes':
        # in each node's placement system, as the column beside them says, an angle in
        # degrees (Brandon, 2026-11-11)
        xyz = np.zeros((0, 3)) if not len(indices) else geometry.node_local_xyz(indices)
        blank = [geometry.blank_xyz.get(int(geometry.node_id[k]), '') for k in indices]
        return [[str(int(geometry.node_id[k])),
                 *('' if 'xyz'[axis] in blank[n] else _number(c) for axis, c in enumerate(xyz[n])),
                 str(int(geometry.node_def_cs[k])), str(int(geometry.node_disp_cs[k]))]
                for n, k in enumerate(indices)]
    if kind == 'coordinate_systems':
        matrices = np.asarray(geometry.cs_matrix).reshape(-1, 4, 3)
        return [[str(int(geometry.cs_id[k])), geometry.cs_name[k],
                 CS_TYPES.get(int(geometry.cs_type[k]), 'cartesian'),
                 *(_number(c) for c in matrices[k][3]),
                 *(_number(a) for a in angles_of(matrices[k]))] for k in indices]
    if kind == 'elements':
        labels = {int(g): _group_label(geometry, j) for j, g in enumerate(geometry.group_id)}
        return [[str(int(geometry.elem_id[k])),
                 ELEMENT_TYPES.get(int(geometry.elem_type[k]), ('unknown',))[0],
                 labels.get(int(geometry.elem_group[k]), ''),
                 ' '.join(str(int(n)) for n in geometry.elem_conn[k]),
                 color_text(int(geometry.elem_color[k]))] for k in indices]
    elem_group = np.asarray(geometry.elem_group)
    rows = []
    for k in indices:
        group = int(geometry.group_id[k])
        members = np.asarray(geometry.elem_id)[elem_group == group]
        rows.append([str(group), geometry.group_name[k], id_runs_text(members),
                     group_cells.family(geometry, group) or 'empty', str(len(members)),
                     *group_cells.cells(geometry, group)])
    return rows


def _element_choices(geometry: Any, picked: Any) -> dict[str, list[str]]:
    """What an element table's Type and Color cells offer: the types of the families its
    rows hold (every family when it has none), and the palette's colors."""
    from hertzforge.core.geometry import ELEMENT_TYPES, element_family
    from hertzforge.drawing.viz.geometry import PALETTE, color_text

    codes = np.asarray(geometry.elem_type, dtype=int)
    shown = codes if picked is None else codes[picked]
    families = {element_family(int(c)) for c in np.unique(shown)} or set(FAMILY_ADD_TYPES)
    return {'type': [word for c, (word, _n, _r) in ELEMENT_TYPES.items()
                     if element_family(c) in families],
            'color': [color_text(k) for k in range(len(PALETTE))]}


def _hex(index: int) -> str:
    from hertzforge.drawing.viz.geometry import color_rgb

    return '#' + ''.join(f'{round(255 * c):02x}' for c in color_rgb(index))


def entity_table(geometry: Any, kind: str, title: str, name: str | None = None,
                 family: str = '', groups: str = '', placement: str = '') -> dict:
    """One kind of a geometry's entities, lengths in the
    geometry's stored unit: meters once its units are declared. With the
    geometry's `name`, its cells are typed into in place
    (`project.set_entity_cell`), a column per field of `FIELDS`, Delete
    removes its rows (`project.delete_entities`), and past `PAGE_ROWS` rows
    it sends its first and its count, the rest asked for as they are
    scrolled to. `family`, `groups` or `placement` keeps a part's rows (`picked_rows`),
    and its edits and pages say the same part, so a row is the part's."""
    from hertzforge.drawing.viz.geometry import color_index

    picked = picked_rows(geometry, kind, family, groups, placement)
    count = len(getattr(geometry, ID_ARRAYS[kind])) if picked is None else len(picked)
    sent = min(count, PAGE_ROWS) if name is not None else count
    indices = np.arange(sent) if picked is None else picked[:sent]
    rows = entity_rows(geometry, kind, indices)
    part = {key: value for key, value in (('family', family), ('groups', groups),
                                          ('placement', placement)) if value}
    choices, kinds = (group_cells.choices(), None) if kind == 'groups' else (None, None)
    if kind == 'elements':
        choices, kinds = _element_choices(geometry, picked), {'type': 'choice', 'color': 'choice'}
    edit = None if name is None else v.editing(
        'project.set_entity_cell', {'geometry': name, 'kind': kind, **part}, FIELDS[kind],
        choices, kinds)
    if edit is not None and kind == 'elements':
        # each color's cell shows its swatch
        edit['swatches'] = {'color': {choice: _hex(color_index(choice))
                                      for choice in choices['color']}}
    if edit is not None:
        # the rows are the entities, so Delete takes rows, not cells: each by its id,
        # the first column
        edit['remove'] = {'op': 'project.delete_entities',
                          'params': {'geometry': name, 'kind': kind, **part}, 'column': 0}
    table = v.table(title, entity_columns(geometry, kind, placement), rows, edit)
    if name is not None and kind in ('nodes', 'elements'):
        # its rows and the nodes or elements of the view beside it are marked together
        table['marks'] = {'link': part_link(kind, name), 'column': 0}
    if name is not None and kind == 'coordinate_systems':
        # the row picked is the system the arrows and rings in the view are on
        # and the rows added to it with Cmd or Shift move with it, or the whole geometry
        table['select'] = {'op': 'project.view_entities',
                           'params': {'geometry': name, 'kind': kind}, 'param': 'cs',
                           'column': 0, 'with': 'together', 'legend': list(PIVOT_LEGEND),
                           'toggle': {'param': 'whole', 'label': 'Whole geometry',
                                      'on': False}}
    if name is not None and count > sent:
        table['total'] = count
        table['more'] = {'method': 'project.entity_rows',
                         'params': {'geometry': name, 'kind': kind, **part}}
    return table


def _global_system(geometry: Any) -> int | None:
    """The first of a geometry's coordinate systems that is the global one: cartesian,
    unturned, at the origin. None when it has none."""
    for k, cs in enumerate(geometry.cs_id):
        matrix = np.asarray(geometry.cs_matrix[k], dtype=float)
        if (int(geometry.cs_type[k]) == 0 and np.allclose(matrix[:3], np.eye(3))
                and np.allclose(matrix[3], 0.0)):
            return int(cs)
    return None


def _pick(name: str, geometry: Any, kind: str, element: dict[str, Any] | None) -> dict | None:
    """What a click in the view adds: a
    node or a coordinate system where the click lands, or an element on the
    nodes clicked, `element` saying its family, type and group (Add
    Element's own params, or its defaults)."""
    ids = [int(n) for n in geometry.node_id]
    if kind == 'nodes':
        # Add Node reads its coordinates in the placement system, and a click lands at a
        # global point, so the node clicked is placed in the global system where the
        # geometry has one
        held = _global_system(geometry)
        return v.picking('project.add_node', {'geometry': name, **(
            {'placement_cs': held} if held is not None else {})}, 'point',
                         'Click in the view to place a node', ids=ids, in_display=True)
    if kind == 'coordinate_systems':
        return v.picking('project.add_coordinate_system', {'geometry': name}, 'point',
                         'Click in the view to place a coordinate system', ids=ids, in_display=True)
    if kind != 'elements':
        return None
    from hertzforge.core.geometry import ELEMENT_TYPES, element_family

    element = element or {'family': FAMILY.default, 'type': '', 'group': 0}
    family = element['family']
    # the type Add mode makes: the one picked in its Type list, or the family's own
    wanted = str(element.get('type') or '').strip().lower()
    code = next((c for c, (word, _n, _r) in ELEMENT_TYPES.items()
                 if word == wanted and element_family(c) == family), FAMILY_ADD_TYPES[family][0])
    word = ELEMENT_TYPES[code][0]
    count, hint = _clicks(code)
    pick = v.picking('project.add_element', {'geometry': name, **element, 'type': word},
                     'nodes', hint, ids=ids, count=count, param='nodes')
    pick['settings'] = _add_settings(geometry, family)
    return pick


def _clicks(code: int) -> tuple[int, str]:
    """How many clicked nodes make an element of this type (0: a line through as many as
    are clicked, then Enter), and the hint that says so."""
    from hertzforge.core.geometry import ELEMENT_TYPES

    word, count, render = ELEMENT_TYPES[code]
    if render == 'line':
        return 0, f'Click nodes in order, then press Enter for the line of {word} elements'
    return count, f'Click {count} node{"s" * (count != 1)} to make a {word}'


def _add_settings(geometry: Any, family: str) -> list[dict[str, Any]]:
    """What Add mode asks beside the clicks: the type of the family to make, and the
    element group it goes in, of the groups that hold that family, or hold nothing yet and
    were made for it or for no family (`Geometry.group_family`)."""
    from hertzforge.core.geometry import ELEMENT_TYPES, element_family

    held: dict[int, set[str]] = {int(g): set() for g in geometry.group_id}
    for code, group in zip(geometry.elem_type, geometry.elem_group, strict=True):
        held.setdefault(int(group), set()).add(element_family(int(code)))
    made_for = geometry.group_family
    groups = [{'value': int(g), 'label': _group_label(geometry, k)}
              for k, g in enumerate(geometry.group_id)
              if held[int(g)] == {family}
              or (not held[int(g)] and made_for.get(int(g), family) == family)]
    return [
        {'param': 'type', 'label': 'Type',
         # each type says how many clicks make one, so the view counts them as it is picked
         'options': [{'value': word, 'label': word, 'count': _clicks(c)[0], 'hint': _clicks(c)[1]}
                     for c, (word, _n, _r) in ELEMENT_TYPES.items() if element_family(c) == family]},
        {'param': 'group', 'label': 'Element group',
         'options': [{'value': 0, 'label': 'First or new'}, *groups]}]


def _shown(name: str, geometry: Any, kind: str, said: str = '',
           element: dict[str, Any] | None = None, adds: bool = True, placement: str = '',
           **part: str) -> list[dict]:
    """The geometry drawn, with its coordinate systems' axes when they are
    the entities in hand and what a click in it adds (`_pick`), and the
    table of `kind` (of a part's rows, when `family` or `groups` names one). Of several
    node tables, only the one of `placement` says what was done, when it is given."""
    words = {'nodes': 'Nodes', 'coordinate_systems': 'Coordinate systems',
             'elements': 'Elements', 'groups': 'Element groups'}[kind]
    title = f'{words} of {name}' + (f': {said}' if said else '')
    drawn = _drawn(name, geometry)
    if kind == 'coordinate_systems':
        drawn['frames'] = frames(geometry, drawn['nodes'])
    pick = _pick(name, geometry, kind, element)
    # a node or a coordinate system is placed by a click only while one is being added
    # (`adds`): a click while their table was edited placed one nobody asked for
    # (Brandon, 2026-11-17)
    if pick is not None and (adds or kind not in ('nodes', 'coordinate_systems')):
        drawn['pick'] = pick
    if kind == 'nodes':
        drawn['marks'] = {'link': part_link('nodes', name)}
    if kind == 'elements':
        # in Select mode a click in the view marks the element under it, as its row does
        # and Delete there removes the elements marked, as it does in the table
        drawn['mark_sets'] = [{**_table_element_marks(name, geometry, **part), 'clicks': True,
                               'remove': {'op': 'project.delete_entities',
                                          'params': {'geometry': name, 'kind': 'elements', **part}}}]
        if len(drawn['mark_sets'][0]['ids']) == MARKED_ELEMENTS:
            drawn['note'] = (f'Rows after the first {MARKED_ELEMENTS} are not highlighted '
                             'in the view.')
    if kind == 'nodes':
        # a table for each kind of system the nodes are placed in, so each column says
        # what it holds and in what unit: R and theta in degrees, not X and Y (Brandon,
        # 2026-12-14)
        shown = placements_shown(geometry)
        if shown == ['cartesian']:
            return [drawn, entity_table(geometry, kind, title, name)]
        tables = []
        for each in shown:
            heading = title if placement in ('', each) else f'{words} of {name}'
            table = entity_table(geometry, kind, f'{heading} ({each} placement)', name,
                                 placement=each)
            # each folds apart from the others, as its title would not tell them apart
            table['pane'] = f'nodes.{each}'
            tables.append(table)
        return [drawn, *tables]
    return [drawn, entity_table(geometry, kind, title, name, **part)]


#: the most elements of an element table the 3-D view beside it highlights
MARKED_ELEMENTS = 10_000


def _table_element_marks(name: str, geometry: Any, family: str = '', groups: str = ''
                         ) -> dict[str, Any]:
    """The elements of an element table as the view beside it highlights the ones whose
    rows are selected: each element's id, the rows of its nodes (ringed), and its faces and
    edges (`mesh.element_highlights`), for the table's first `MARKED_ELEMENTS` rows."""
    from .mesh import element_highlights

    picked = picked_rows(geometry, 'elements', family, groups)
    elements = np.arange(len(geometry.elem_id)) if picked is None else picked
    elements = elements[:MARKED_ELEMENTS]
    rows = {int(node): row for row, node in enumerate(geometry.node_id)}
    faces, edges = element_highlights(geometry, elements)
    return {'link': part_link('elements', name),
            'ids': [int(geometry.elem_id[element]) for element in elements],
            'rows': [[rows[int(node)] for node in geometry.elem_conn[element]
                      if int(node) in rows] for element in elements],
            'faces': faces, 'edges': edges}


def part_entities(name: str, geometry: Any, part: dict[str, Any]) -> list[dict] | None:
    """What a part of a geometry picked in the tree shows: the geometry drawn, with the
    coordinate systems' axes when they are the part, and no table: a part's table is its
    Edit verb (`view_entities`), not its plot (Brandon, 2026-11-13). None for a part
    drawn another way (solids, mated surfaces)."""
    from .verbs import part_key, picked_ids

    where = part_key(part)
    if where not in ('part:nodes', 'part:coordinate_systems', 'family', 'group'):
        return None
    drawn = _drawn(name, geometry)
    if where == 'part:nodes':
        drawn['marks'] = {'link': part_link('nodes', name)}
    elif where == 'part:coordinate_systems':
        drawn['frames'] = frames(geometry, drawn['nodes'])
        # a system's row in the tree marks its origin among the frames drawn
        drawn['mark_sets'] = [{'link': part_link('systems', name), 'frames': True,
                               'ids': [int(cs) for cs in geometry.cs_id]}]
    elif where == 'group':
        _mark_points(drawn, geometry, picked_ids(part))
        drawn['mark_sets'] = [_element_marks(name, geometry, picked_ids(part))]
    return [drawn]


def _element_marks(name: str, geometry: Any, groups: Any) -> dict[str, Any]:
    """The elements of the groups picked, as the view marks them one at a time: each
    element's id and the rows of its nodes, which an element's row in the tree rings. The
    first of a large group's, the ones the tree lists (`tree.listed_elements`)."""
    from .tree import listed_elements

    rows = {int(node): row for row, node in enumerate(geometry.node_id)}
    listed = listed_elements(geometry)
    # in the geometry's order, as the tree lists them group by group
    elements = sorted(element for group in {int(group) for group in groups}
                      for element in listed.get(group, ()))
    return {'link': part_link('elements', name),
            'ids': [int(geometry.elem_id[element]) for element in elements],
            'rows': [[rows[int(node)] for node in geometry.elem_conn[element]
                      if int(node) in rows] for element in elements]}


def _mark_points(drawn: dict, geometry: Any, groups: Any) -> None:
    """The points of the element groups picked, drawn over the rest in their own color."""
    from . import scans

    layer = scans.picked_layer(geometry, [int(g) for g in groups])
    if layer is not None:
        drawn['points'] = [*drawn.get('points', ()), layer]


# ---- View Entities and the edits ----------------------------------------------------

def view_entities(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.view_entities`, a part's Edit: its entities as a table beside the geometry
    drawn, cells typed over and rows deleted in place (Brandon, 2026-11-13: the table is
    editing's, not the plot's). The nodes or coordinate systems; a family's elements
    (`family`), a click on its nodes adding one; element groups and their elements, with
    their connections (`groups`). The coordinate system on the row picked (`cs`), or the
    only one, has the arrows and rings on it: dragging them slides and turns it, as typing
    in its row does (Brandon, 2026-11-17)."""
    from hertzforge.core.geometry import FAMILY_LABELS

    name = params['geometry']
    geometry = project[name]
    family, runs = params['family'].strip(), params['groups'].strip()
    if runs:
        groups = parse_id_runs(runs)
        runs = id_runs_text(groups)
        return _group_views(name, geometry, groups,
                            ('element group ' if len(groups) == 1 else 'element groups ') + runs)
    if family:
        return _shown(name, geometry, 'elements', FAMILY_LABELS.get(family, family).lower(),
                      _family_element(family), family=family)
    views = _shown(name, geometry, params['kind'], adds=False)
    if params['kind'] == 'coordinate_systems':
        ids = [int(c) for c in geometry.cs_id]
        # -1 is none: a system may be numbered 0, and its row puts the arrows and rings on it
        cs = params['cs'] if params['cs'] >= 0 else (ids[0] if len(ids) == 1 else None)
        if cs is not None:
            cs = _system(geometry, cs)
            views = _with_gizmo(views, name, geometry, cs, _riders(geometry, cs, params),
                                bool(params.get('whole')))
    return views


def _group_views(name: str, geometry: Any, groups: list[int], said: str) -> list[dict]:
    """Element groups' Edit: the geometry drawn, the groups' table and their elements'
    table. Add mode makes an element of the groups' family, in the group when one is
    picked, and shows the groups again."""
    from hertzforge.core.geometry import element_family

    runs = id_runs_text(groups)
    rows = picked_rows(geometry, 'elements', groups=runs)
    families = {element_family(int(geometry.elem_type[r])) for r in rows}
    family = families.pop() if len(families) == 1 else ''
    element = None
    if family in FAMILY_ADD_TYPES:
        element = {'family': family, 'type': '', 'group': groups[0] if len(groups) == 1 else 0,
                   'groups': runs}
    drawn, elements = _shown(name, geometry, 'elements', said, element, groups=runs)
    _mark_points(drawn, geometry, groups)
    return [drawn, entity_table(geometry, 'groups', f'Element groups of {name}: ' + runs,
                                name, groups=runs), elements]


def _family_element(family: str) -> dict[str, Any] | None:
    """What a click adds while a family's table is open: an element of that family."""
    return {'family': family, 'type': '', 'group': 0} if family in FAMILY_ADD_TYPES else None


def _optional_id(value: int) -> int | None:
    return int(value) or None


def _system(geometry: Any, cs: int) -> int:
    """`cs` when the geometry has it; for 0, its first system, unless it has a
    system numbered 0."""
    held = {int(c) for c in geometry.cs_id}
    if not cs and 0 not in held:
        return int(geometry.cs_id[0]) if len(geometry.cs_id) else 1
    if cs not in held:
        raise refused(f'no coordinate system {cs}; the geometry has '
                      + ', '.join(str(int(c)) for c in geometry.cs_id))
    return cs


X = Param('x', 'X', 'number', default=0.0, unit='m', step=0.001, length=True)
Y = Param('y', 'Y', 'number', default=0.0, unit='m', step=0.001, length=True)
Z = Param('z', 'Z', 'number', default=0.0, unit='m', step=0.001, length=True)
NODE_ID = Param('id', 'Id (0: one more than the highest)', 'integer', default=0, min=0,
                step=1)
PLACEMENT_CS = Param('placement_cs', 'Placement CS (0: the first, if none is 0)', 'integer',
                     default=0, min=0, step=1)
DISPLACEMENT_CS = Param('displacement_cs', 'Displacement CS (0: the first, if none is 0)',
                        'integer', default=0, min=0, step=1)


def add_node(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.add_node`: a node at coordinates typed in its placement system
    (`Geometry.add_node` with `local`), as the node table shows them: (r, theta, z) in a
    cylindrical system and (r, theta, phi) in a spherical one, angles in degrees. The
    lengths are the geometry's stored length unit, meters once its units are declared."""
    name = params['geometry']
    geometry = project[name]
    placed = _system(geometry, params['placement_cs'])
    moved = _system(geometry, params['displacement_cs'])
    xyz = [float(params[a]) for a in 'xyz']
    for k in _angle_axes(geometry, placed):
        # the form takes each of X, Y and Z as a length typed in the display system and
        # sends it in meters; an angle is degrees in any system, so it is taken back
        xyz[k] *= _typed_scale(geometry)
    with core_refusals():
        node = geometry.add_node(xyz, node_id=_optional_id(params['id']), def_cs=placed,
                                 disp_cs=moved, local=True)
    project.record_call(name, 'add_node', xyz, node_id=int(node), def_cs=placed,
                        disp_cs=moved, local=True)
    return _shown(name, geometry, 'nodes', f'added node {node}',
                  placement=_system_kind(geometry, placed))


def _system_kind(geometry: Any, cs: int) -> str:
    """The kind (`PLACEMENTS`) of the system `cs`; cartesian for one the geometry lacks."""
    rows = np.flatnonzero(np.asarray(geometry.cs_id) == int(cs))
    return PLACEMENTS[int(geometry.cs_type[rows[0]])] if len(rows) else 'cartesian'


def _angle_axes(geometry: Any, cs: int) -> tuple[int, ...]:
    """Which of a node's three coordinates in the system `cs` are angles in degrees: Y
    (theta) in a cylindrical system, Y and Z (theta and phi) in a spherical one."""
    return tuple(k for k, (_name, unit) in enumerate(COORDINATES[_system_kind(geometry, cs)])
                 if unit is not None)


def coordinate_fields(geometry: Any) -> dict[str, dict[str, dict[str, Any]]]:
    """What Add Node's X, Y and Z are for each value of its Placement CS that names a
    cylindrical or spherical system: `{value: {param: {'label', 'unit', 'step'}}}`, a
    length with a label alone. 0 is there when it stands for such a system (`_system`)."""
    held = [int(cs) for cs in geometry.cs_id]
    out = {}
    for value in ([] if 0 in held or not held else [0]) + held:
        kind = _system_kind(geometry, _system(geometry, value))
        if kind != 'cartesian':
            out[str(value)] = {
                param: {'label': name} | ({} if unit is None else {'unit': unit, 'step': 1.0})
                for param, (name, unit) in zip('xyz', COORDINATES[kind], strict=True)}
    return out


def _typed_scale(geometry: Any) -> float:
    """What undoes the display system's length scaling of a typed number: a geometry
    without units takes its numbers as they are."""
    return display_units.words_in('length')[1] if geometry.units_defined else 1.0


RX = Param('rx', 'Rotation about X', 'number', default=0.0, unit='°', step=1.0)
RY = Param('ry', 'Rotation about Y', 'number', default=0.0, unit='°', step=1.0)
RZ = Param('rz', 'Rotation about Z', 'number', default=0.0, unit='°', step=1.0)
CS_NAME = Param('name', 'Name', 'string', default='')
CS_TYPE = Param('type', 'Type', 'enum', default='cartesian', options=(
    Option('cartesian', 'Cartesian'), Option('cylindrical', 'Cylindrical'),
    Option('spherical', 'Spherical')))


def add_coordinate_system(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.add_coordinate_system`: a coordinate system at a typed
    origin, turned by angles about the fixed X, then Y, then Z axes, the
    convention of the table's Rotation columns
    (`rotate.frame_from_angles`, `Geometry.add_coordinate_system`)."""
    from hertzforge.core.geometry import CS_TYPES
    from hertzforge.rotate import frame_from_angles

    name = params['geometry']
    geometry = project[name]
    code = next(c for c, word in CS_TYPES.items() if word == params['type'])
    frame = frame_from_angles((params['rx'], params['ry'], params['rz']))
    with core_refusals():
        cs = geometry.add_coordinate_system(
            origin=(params['x'], params['y'], params['z']), rotation=frame[:3],
            cs_id=_optional_id(params['id']), name=params['name'], cs_type=code)
    project.record_call(name, 'add_coordinate_system',
                        origin=(params['x'], params['y'], params['z']),
                        rotation=np.asarray(frame[:3]).tolist(), cs_id=int(cs),
                        name=params['name'], cs_type=code)
    return _shown(name, geometry, 'coordinate_systems', f'added coordinate system {cs}')


#: what an element added to a family is: (type code, node count), Visual
#: Dynamics' `FAMILY_ADD_TYPES`
FAMILY_ADD_TYPES = {'beams': (21, 2), 'triangles': (41, 3), 'quads': (44, 4),
                    'tetras': (111, 4), 'wedges': (112, 6), 'hexes': (115, 8),
                    'pyramids': (201, 5), 'points': (161, 1)}
FAMILY = Param('family', 'Family', 'enum', default='quads', options=tuple(
    Option(family, family.capitalize()) for family in FAMILY_ADD_TYPES))
ELEMENT_TYPE = Param('type', 'Type (blank: the family\'s own)', 'string', default='')
NODES = Param('nodes', 'Nodes, in order', 'string', default='')
GROUP = Param('group', 'Element group (0: the family\'s first, or a new one)', 'integer',
              default=0, min=0, step=1)


def _element_code(family: str, text: str, count: int) -> int | None:
    """The type the element is made as: the family's own when its node
    count fits, or the type named, which must be of the family and take
    that many nodes; None lets the core fit the count."""
    from hertzforge.core.geometry import ELEMENT_TYPES, element_family

    if not text.strip():
        code, takes = FAMILY_ADD_TYPES[family]
        return code if count == takes or ELEMENT_TYPES[code][2] == 'line' else None
    wanted = text.strip().lower()
    code = next((c for c, (word, _n, _r) in ELEMENT_TYPES.items() if word == wanted), None)
    if code is None:
        raise refused(f'{text!r} is not an element type; the {family} are '
                      + ', '.join(word for c, (word, _n, _r) in ELEMENT_TYPES.items()
                                  if element_family(c) == family))
    if element_family(code) != family:
        raise refused(f'a {wanted} is one of the {element_family(code)}, not the {family}')
    takes = ELEMENT_TYPES[code][1]
    if ELEMENT_TYPES[code][2] != 'line' and count != takes:
        raise refused(f'a {wanted} joins {takes} nodes; {count} are named')
    return code


def add_element(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.add_element`: an element of a family on named nodes
    (`Geometry.add_element`), or for a family of lines the chain of
    elements through every node named (`Geometry.add_beams`)."""
    from hertzforge.core.geometry import ELEMENT_TYPES

    name = params['geometry']
    geometry = project[name]
    nodes = parse_id_runs(params['nodes'])
    family = params['family']
    least = 1 if FAMILY_ADD_TYPES[family][1] == 1 else 2
    if len(nodes) < least:
        raise refused(f'name the nodes the element joins, in order: {least} at least')
    code = _element_code(family, params['type'], len(nodes))
    group = params['group'] or None
    with core_refusals():
        if ELEMENT_TYPES[code or FAMILY_ADD_TYPES[family][0]][2] == 'line':
            held = geometry.add_beams(nodes, group=group,
                                      elem_type=code or FAMILY_ADD_TYPES[family][0])
            project.record_call(name, 'add_beams', nodes, group=group,
                                elem_type=code or FAMILY_ADD_TYPES[family][0])
            said = (f'added {len(nodes) - 1} element{"s" * (len(nodes) != 2)} through '
                    f'{len(nodes)} nodes in element group {held}')
        else:
            row = geometry.add_element(nodes, elem_type=code, group=group)
            project.record_call(name, 'add_element', nodes, elem_type=code, group=group)
            said = (f'added {ELEMENT_TYPES[int(geometry.elem_type[row])][0]} element '
                    f'{int(geometry.elem_id[row])}')
    if params['groups'].strip():
        # added from element groups' Edit: those groups again
        return _group_views(name, geometry, parse_id_runs(params['groups']), said)
    # the family's own table again, as its Edit opened it, not every element
    return _shown(name, geometry, 'elements', said,
                  {key: params[key] for key in ('family', 'type', 'group')}, family=family)


GROUP_NAME = Param('name', 'Name', 'string', default='')


def add_element_group(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.add_element_group`: an empty element group
    (`Geometry.add_group`), added outright since
    an element group is not placed in space. With `family` it is that family's, listed
    under it in the tree while it is empty and offered in its Edit's Add mode."""
    name = params['geometry']
    geometry = project[name]
    family = params['family'].strip()
    with core_refusals():
        group = geometry.add_group(params['name'], _optional_id(params['id']), family=family)
    project.record_call(name, 'add_group', params['name'], int(group), family=family)
    return _shown(name, geometry, 'groups', f'added element group {group}'
                  + (f' for the {family}' if family else ''))


def move_elements(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.move_elements`: elements put in another element group
    (`Geometry.move_elements`), as dragging them onto it in the tree does; the group's
    Edit views show after."""
    name = params['geometry']
    geometry = project[name]
    ids = parse_id_runs(params['elements'])
    if not ids:
        raise refused('name the elements to move, such as 1-3, 7')
    with core_refusals():
        moved = geometry.move_elements(ids, params['group'])
    project.record_call(name, 'move_elements', ids, int(params['group']))
    views = view_entities(project, {'geometry': name, 'kind': 'elements', 'family': '',
                                    'groups': str(params['group']), 'cs': -1})
    views[-1]['title'] += f' ({moved} element{"s" * (moved != 1)} moved in)'
    return views


ENTITY = Param('entity', 'Id', 'integer', default=0, min=0, step=1)
FIELDS = {
    'nodes': ('id', 'x', 'y', 'z', 'placement_cs', 'displacement_cs'),
    'coordinate_systems': ('id', 'name', 'type', 'origin_x', 'origin_y', 'origin_z',
                           'rotation_x', 'rotation_y', 'rotation_z'),
    'elements': ('id', 'type', 'group', 'nodes', 'color'),
    'groups': ('id', 'name', 'elements', None, None, *group_cells.KEYS),
}
FIELD = Param('field', 'Field', 'enum', default='id', options=tuple(
    Option(key, label) for key, label in (
        ('id', 'Id'), ('x', 'X'), ('y', 'Y'), ('z', 'Z'),
        ('placement_cs', 'Placement CS'), ('displacement_cs', 'Displacement CS'),
        ('name', 'Name'), ('type', 'Type'), ('origin_x', 'Origin X'),
        ('origin_y', 'Origin Y'), ('origin_z', 'Origin Z'), ('rotation_x', 'Rotation X (°)'),
        ('rotation_y', 'Rotation Y (°)'), ('rotation_z', 'Rotation Z (°)'),
        ('group', 'Element group'), ('nodes', 'Nodes'), ('color', 'Color'),
        ('elements', 'Elements'),
        *((key, title) for key, title, *_rest in group_cells.COLUMNS))))
VALUE = Param('value', 'Value', 'string', default='')


def _row(geometry: Any, kind: str, entity: int) -> int:
    ids = [int(i) for i in getattr(geometry, ID_ARRAYS[kind])]
    if entity not in ids:
        shown = id_runs_text(ids) or 'none'
        raise refused(f'no {LABELS[kind]} {entity}; the geometry has {shown}')
    return ids.index(entity)


def _whole(text: str, least: int | None = None) -> int:
    value = int(float(text))
    if least is not None and value < least:
        raise ValueError(f'must be at least {least}')
    return value


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError('must be a finite number')
    return value


def _check_nodes(code: int, nodes: list[int]) -> None:
    """An element of this type holds its count of nodes, and more than one place."""
    from hertzforge.core.geometry import ELEMENT_TYPES

    word, count, _render = ELEMENT_TYPES[code]
    if count and len(nodes) != count:
        raise ValueError(f'a {word} takes {count} nodes, not {len(nodes)}')
    if len(nodes) > 1 and len(set(nodes)) == 1:
        raise ValueError(f'a {word} needs more than one node, not {nodes[0]} over and over')


def _set_field(geometry: Any, kind: str, row: int, field: str, text: str) -> None:
    """One cell of an entity table written: an id that others refer to is
    renumbered by the geometry, a coordinate system a node names must
    exist, an element group takes the elements named into it."""
    from hertzforge.core.geometry import CS_TYPES, ELEMENT_TYPES
    from hertzforge.rotate import angles_of

    if kind == 'groups' and field in group_cells.KEYS:
        group_cells.set_cell(geometry, int(geometry.group_id[row]), field, text)
        return
    if kind == 'nodes':
        if field == 'id':
            # node 0 is a node like any other; a format that cannot hold it refuses it when
            # it is written
            geometry.renumber_node(row, _whole(text, 0))
        elif field in ('x', 'y', 'z'):
            # in the node's placement system (Brandon, 2026-11-11)
            geometry.set_node_coordinate(row, 'xyz'.index(field),
                                         _finite(text) if text.strip() else None)
        elif field == 'placement_cs':
            # the same numbers in the other system, so the node moves to them
            geometry.set_node_placement(row, _whole(text))
        else:
            cs = _whole(text)
            if cs not in {int(c) for c in geometry.cs_id}:
                raise ValueError(f'no coordinate system {cs}')
            geometry.node_disp_cs[row] = cs
    elif kind == 'coordinate_systems':
        if field == 'id':
            # system 0 is one like any other here; a Nastran deck, which reads 0 as its basic
            # system, refuses it when it is written
            geometry.renumber_coordinate_system(row, _whole(text, 0))
        elif field == 'name':
            geometry.cs_name[row] = text
        elif field == 'type':
            wanted = text.strip().lower()
            codes = [c for c, word in CS_TYPES.items() if word == wanted]
            if not codes:
                raise ValueError(f'expected one of {sorted(CS_TYPES.values())}')
            # the nodes placed in it keep their numbers, so they move
            geometry.set_coordinate_system_type(int(geometry.cs_id[row]), codes[0])
        elif field.startswith('origin'):
            # through `place_coordinate_system`, so its nodes move with it
            origin = np.array(geometry.cs_matrix[row, 3], dtype=float)
            origin['xyz'.index(field[-1])] = _finite(text)
            geometry.place_coordinate_system(int(geometry.cs_id[row]), origin=origin)
        else:
            angles = list(angles_of(geometry.cs_matrix[row]))
            angles['xyz'.index(field[-1])] = _finite(text)
            geometry.place_coordinate_system(int(geometry.cs_id[row]), angles=angles)
    elif kind == 'elements':
        if field == 'id':
            geometry.elem_id[row] = _whole(text, 1)
        elif field == 'type':
            wanted = text.strip().lower()
            codes = [c for c, (word, _n, _r) in ELEMENT_TYPES.items() if word == wanted]
            if not codes:
                raise ValueError(f'unknown element type {text!r}')
            _check_nodes(codes[0], [int(n) for n in geometry.elem_conn[row]])
            geometry.elem_type[row] = codes[0]
        elif field == 'group':
            wanted = text.strip()
            for k, group in enumerate(geometry.group_id):
                if wanted in (_group_label(geometry, k), geometry.group_name[k].strip(),
                              str(int(group))):
                    geometry.elem_group[row] = int(group)
                    return
            raise ValueError(f'no element group {wanted!r}; add it first')
        elif field == 'nodes':
            nodes = parse_id_runs(text, 'a node id')
            missing = set(nodes) - set(geometry.node_id.tolist())
            if missing:
                raise ValueError(f'unknown nodes {sorted(missing)}')
            _check_nodes(int(geometry.elem_type[row]), nodes)
            geometry.elem_conn[row] = np.asarray(nodes, dtype=np.int64)
        elif field == 'color':
            from hertzforge.drawing.viz.geometry import color_index

            geometry.elem_color[row] = color_index(text)
    else:
        if field == 'id':
            geometry.renumber_group(row, _whole(text, 1))
        elif field == 'name':
            geometry.group_name[row] = text
        else:
            _set_group_elements(geometry, row, text)


def _set_group_elements(geometry: Any, row: int, text: str) -> None:
    """Claim the elements named for this element group: an element named
    leaves the group it was in, and one left out that would be in no
    group is refused, since every element is in exactly one."""
    wanted = parse_id_runs(text)
    known = {int(i) for i in geometry.elem_id}
    missing = sorted(set(wanted) - known)
    if missing:
        raise ValueError(f'unknown elements {missing}')
    group = int(geometry.group_id[row])
    here = {int(i) for i in geometry.elem_id[geometry.elem_group == group]}
    dropped = sorted(here - set(wanted))
    if dropped:
        shown = ', '.join(str(i) for i in dropped[:4])
        more = f' (and {len(dropped) - 4} more)' if len(dropped) > 4 else ''
        raise ValueError(f'element {shown}{more} would be left with no element group; '
                         'name it in the element group it belongs in instead')
    if wanted:
        geometry.elem_group[np.isin(geometry.elem_id, wanted)] = group


def _snapshot(geometry: Any) -> dict[str, Any]:
    names = ('node_id', 'node_xyz', 'node_def_cs', 'node_disp_cs', 'cs_id', 'cs_type',
             'cs_matrix', 'elem_id', 'elem_type', 'elem_group', 'group_id')
    held = {name: np.array(getattr(geometry, name), copy=True) for name in names}
    held['cs_name'] = list(geometry.cs_name)
    held['group_name'] = list(geometry.group_name)
    held['group_properties'] = dict(geometry.group_properties)
    held['group_solids'] = dict(geometry.group_solids)
    held['blank_xyz'] = dict(geometry.blank_xyz)
    held['inferred'] = copy.deepcopy(geometry.inferred)
    held['elem_conn'] = [np.array(c, copy=True) for c in geometry.elem_conn]
    return held


def _restore(geometry: Any, held: dict[str, Any]) -> None:
    for name, value in held.items():
        setattr(geometry, name, value)


def set_entity(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.set_entity`: one field of one entity written, a cell of
    the entity table typed over. The geometry is checked
    after (`Geometry.validate`) and left as it was when the edit would
    make it inconsistent: an element given a type of another family than
    its group's, say."""
    name = params['geometry']
    return _set_at_row(project, name, params['kind'], _row(project[name], params['kind'],
                                                           params['entity']),
                       params['field'], params['value'])


def _set_at_row(project: Any, name: str, kind: str, row: int, field: str, value: str,
                part: dict[str, str] | None = None) -> list[dict]:
    """One field of the entity on `row` written; ids may repeat, so the row says which.
    The table shown after is the `part`'s (`family` or `groups`) when one is named."""
    part = part or {}
    geometry = project[name]
    if field not in FIELDS[kind]:
        raise refused(f'a {LABELS[kind]} has the fields {", ".join(filter(None, FIELDS[kind]))}; '
                      f'not {field}')
    entity = int(getattr(geometry, ID_ARRAYS[kind])[row])
    if kind == 'nodes' and field == 'id' and entity in project._data_nodes():
        raise refused(f'data in the project is measured at node {entity}; delete or rename '
                      'those channels first')
    held = _snapshot(geometry)
    try:
        _set_field(geometry, kind, row, field, value)
        geometry.validate()
    except (ValueError, KeyError) as error:
        _restore(geometry, held)
        said = str(error).strip(chr(39))
        if said.startswith(('could not convert', 'invalid literal')):
            said = f'{value!r} is not a number'
        raise refused(f'{LABELS[kind]} {entity}, {field}: {said}') from None
    views = _shown(name, geometry, kind, f'{LABELS[kind]} {entity}, {field} set',
                   _family_element(part.get('family', '')), adds=False, **part)
    if kind == 'coordinate_systems':
        # the arrows and rings stay on the system just typed into
        views = _with_gizmo(views, name, geometry, int(geometry.cs_id[row]))
    return views


def set_entity_cell(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.set_entity_cell`: a cell of an entity table typed over in
    place, by row (from 1) and column (a field of `FIELDS`): Set Entity
    for the entity on that row."""
    geometry = project[params['geometry']]
    kind = params['kind']
    part = {key: params.get(key, '') for key in ('family', 'groups', 'placement')}
    with core_refusals():
        picked = picked_rows(geometry, kind, part['family'], part['groups'], part['placement'])
    count = len(getattr(geometry, ID_ARRAYS[kind])) if picked is None else len(picked)
    if not 1 <= params['row'] <= count:
        raise refused(f'the {LABELS[kind]} table has {count} rows; there is no row '
                      f'{params["row"]}')
    at = params['row'] - 1 if picked is None else int(picked[params['row'] - 1])
    # the part's own table again, not every row of the kind
    return _set_at_row(project, params['geometry'], kind, at, params['column'],
                       params['value'], {key: value for key, value in part.items() if value})


IDS = Param('ids', 'Ids, as 1-3, 7', 'string', default='')
#: the kind of system the nodes of a node table are placed in ('': every node)
PLACEMENT_PART = Param('placement', 'Kind of system the nodes the table shows are placed in',
                       'string', default='')


def delete_entities(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.delete_entities`: entities deleted by id, as Delete does
    on the rows of the entity table. Nodes go with the
    elements that use them (`Geometry.delete_nodes`), and a node some
    data in the project is measured or solved at is refused, by the
    project's own list of them; coordinate systems go through
    `Geometry.delete_coordinate_systems`, which refuses the last one;
    elements and element groups through the project's
    `delete_elements` and `delete_element_groups`, which keep the nodes
    data is measured at."""
    name = params['geometry']
    geometry = project[name]
    kind = params['kind']
    ids = parse_id_runs(params['ids'])
    if not ids:
        raise refused(f'name the {LABELS[kind]}s to delete, such as 1-3, 7')
    known = {int(i) for i in getattr(geometry, ID_ARRAYS[kind])}
    unknown = sorted(set(ids) - known)
    if unknown:
        raise refused(f'{name} has no {LABELS[kind]} {id_runs_text(unknown)}')
    with core_refusals():
        if kind == 'nodes':
            measured = sorted(set(ids) & project._data_nodes())
            if measured:
                raise ValueError(f'data in the project is measured at node '
                                 f'{id_runs_text(measured)}; delete or rename those '
                                 'channels first')
            report = geometry.delete_nodes(ids)
        elif kind == 'coordinate_systems':
            report = geometry.delete_coordinate_systems(ids)
        elif kind == 'elements':
            report = project.delete_elements(name, ids)
        else:
            report = project.delete_element_groups(name, ids)
    singular = {'nodes': 'node', 'elements': 'element', 'groups': 'element group',
                'coordinate_systems': 'coordinate system'}
    removed = ', '.join(f'{count} {singular[key]}{"s" * (count != 1)}'
                        for key, count in report.items() if count and key in singular)
    # the table the rows were deleted from: a family's or element groups' own
    part = {key: params[key] for key in ('family', 'groups', 'placement') if params[key]}
    return _shown(name, geometry, kind, f'removed {removed}' if removed else '',
                  _family_element(part.get('family', '')), adds=False, **part)


# ---- turning and sliding a coordinate system ----------------------------------------

CS = Param('cs', 'Coordinate system (0: the first, if none is 0)', 'integer', default=0, min=0,
           step=1)
AXIS = Param('axis', 'About its own axis', 'enum', default='z', options=(
    Option('x', 'X'), Option('y', 'Y'), Option('z', 'Z')))
SLIDE_AXIS = Param('axis', 'Along its own axis', 'enum', default='x', options=(
    Option('x', 'X'), Option('y', 'Y'), Option('z', 'Z')))
ANGLE = Param('angle', 'Angle', 'number', default=0.0, unit='°', step=1.0)
DISTANCE = Param('distance', 'Distance', 'number', default=0.0, unit='m', step=0.001,
                 length=True)


def _frame(geometry: Any, cs: int) -> tuple[int, np.ndarray]:
    cs = _system(geometry, cs)
    row = [int(c) for c in geometry.cs_id].index(cs)
    return cs, np.asarray(geometry.cs_matrix[row], dtype=float)


TOGETHER = Param('together', 'Systems that move with it, as 1-3, 7', 'string', default='')
WHOLE = Param('whole', 'The whole geometry moves with it', 'boolean', default=False)

#: what the two highlights of the coordinate-system table mean, pivot first
PIVOT_LEGEND = ('Pivot: dragged about its own axes', 'Moves with the pivot')


def _riders(geometry: Any, cs: int, params: dict[str, Any]) -> list[int]:
    """The systems named in `together` to ride with system `cs`, without `cs`; the table
    keeps them under Whole geometry, so turning it off leaves them riding."""
    named = parse_id_runs(params.get('together', ''), 'a coordinate system id')
    unknown = sorted(set(named) - {int(c) for c in geometry.cs_id})
    if unknown:
        raise refused(f'{params["geometry"]} has no coordinate system {id_runs_text(unknown)}')
    return [c for c in dict.fromkeys(named) if c != cs]


def _moving(geometry: Any, cs: int, params: dict[str, Any]) -> tuple[list[int], bool]:
    """The systems a drag on system `cs` moves, `cs` first, and whether the nodes placed in
    no system move too: every system and those nodes for the whole geometry, else `cs` and
    the systems named in `together`."""
    riders = _riders(geometry, cs, params)
    if params.get('whole'):
        return [cs, *(int(c) for c in geometry.cs_id if int(c) != cs)], True
    return [cs, *riders], False


def _moved_words(cs: int, ids: list[int], loose: bool) -> str:
    """Which systems a drag moved, for the status line."""
    if loose:
        return 'the whole geometry'
    return str(cs) if len(ids) == 1 else ', '.join(map(str, ids))


def _whose(cs: int, ids: list[int], loose: bool) -> str:
    """Whose axis a drag was along, for the status line: its own, or the pivot's."""
    return 'its' if len(ids) == 1 and not loose else f"{cs}'s"


def _with_gizmo(views: list[dict], name: str, geometry: Any, cs: int,
                together: list[int] | None = None, whole: bool = False) -> list[dict]:
    """The drawn geometry with the arrows and rings on coordinate system `cs`, along its
    own axes: dragging them runs Slide or Rotate, moving the systems in `together` (or the
    whole geometry) with it. The table's pivot row is `cs` and the rows moving with it are
    `together`'s; with `together` None (a row typed into, which does not know them) the table
    names the pivot alone, and the shell sends the rows riding with it again."""
    _cs, matrix = _frame(geometry, cs)
    riders = [c for c in (together or []) if c != cs]
    held = {'geometry': name, 'cs': cs, 'together': id_runs_text(riders), 'whole': whole}
    views[0]['gizmo'] = v.gizmo(
        matrix[3], matrix[:3],
        {'op': 'project.slide_coordinate_system', 'params': held, 'in_display': True,
         'values': dict.fromkeys('xyz', 'distance'), 'adds': {a: {'axis': a} for a in 'xyz'}},
        {'op': 'project.rotate_coordinate_system', 'params': held,
         'values': dict.fromkeys('xyz', 'angle'), 'adds': {a: {'axis': a} for a in 'xyz'}})
    for view in views[1:]:
        if view.get('view') == 'table' and 'select' in view:
            view['select'] = {**view['select'], 'current': str(cs)}
            if together is not None:
                view['select']['current_with'] = [str(c) for c in riders]
                view['select']['toggle'] = {**view['select']['toggle'], 'on': bool(whole)}
    return views


def rotate_coordinate_system(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.rotate_coordinate_system`: a coordinate system turned by
    a typed angle about one of its own axes (`rotate.rotate_frame`) and
    placed there (`Geometry.place_coordinate_system`). The systems named in
    `together`, or with `whole` every system and the nodes placed in none,
    turn with it as one rigid body about its origin
    (`Geometry.move_coordinate_systems`)."""
    from hertzforge.rotate import angles_of, rotate_frame, rotation_about

    name = params['geometry']
    geometry = project[name]
    cs, matrix = _frame(geometry, params['cs'])
    ids, loose = _moving(geometry, cs, params)
    axis = 'xyz'.index(params['axis'])
    if len(ids) == 1 and not loose:
        turned = rotate_frame(matrix, axis, np.radians(params['angle']))
        geometry.place_coordinate_system(cs, angles=angles_of(turned))
        project.record_call(name, 'place_coordinate_system', cs,
                            angles=[float(a) for a in angles_of(turned)])
    else:
        turn = rotation_about(matrix[axis], np.radians(params['angle']))
        with core_refusals():
            geometry.move_coordinate_systems(ids, rotation=turn, about=matrix[3], loose=loose)
        project.record_call(name, 'move_coordinate_systems', ids,
                            rotation=[[float(x) for x in row] for row in turn],
                            about=[float(x) for x in matrix[3]], loose=loose)
    said = (f'turned {_moved_words(cs, ids, loose)} {params["angle"]:+g}° about '
            f'{_whose(cs, ids, loose)} {params["axis"].upper()}')
    return _with_gizmo(_shown(name, geometry, 'coordinate_systems', said, adds=False),
                       name, geometry, cs, _riders(geometry, cs, params), bool(params.get('whole')))


def slide_coordinate_system(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.slide_coordinate_system`: a coordinate system's origin
    moved a typed distance along one of its own axes
    (`rotate.translate_frame`, `Geometry.place_coordinate_system`). The distance is typed
    in the display system's length unit and arrives here in meters; a geometry whose units are
    not defined takes it in its file's own numbers. The systems named in `together`, or with
    `whole` every system and the nodes placed in none, move with it
    (`Geometry.move_coordinate_systems`)."""
    from hertzforge.rotate import translate_frame

    name = params['geometry']
    geometry = project[name]
    cs, matrix = _frame(geometry, params['cs'])
    ids, loose = _moving(geometry, cs, params)
    moved = translate_frame(matrix, 'xyz'.index(params['axis']), params['distance'])
    if len(ids) == 1 and not loose:
        geometry.place_coordinate_system(cs, origin=moved[3])
        project.record_call(name, 'place_coordinate_system', cs,
                            origin=[float(x) for x in moved[3]])
    else:
        offset = moved[3] - matrix[3]
        with core_refusals():
            geometry.move_coordinate_systems(ids, offset=offset, loose=loose)
        project.record_call(name, 'move_coordinate_systems', ids,
                            offset=[float(x) for x in offset], loose=loose)
    unit, scale = display_units.words_in('length') if geometry.units_defined else ('', 1.0)
    moved_by = f'{params["distance"] * scale:+.6g}{" " + unit if unit else ""}'
    said = (f'moved {_moved_words(cs, ids, loose)} {moved_by} along '
            f'{_whose(cs, ids, loose)} {params["axis"].upper()}')
    return _with_gizmo(_shown(name, geometry, 'coordinate_systems', said, adds=False),
                       name, geometry, cs, _riders(geometry, cs, params), bool(params.get('whole')))


def reset_rotation(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.reset_rotation`: a coordinate system set back to no
    rotation, keeping its origin (`rotate.identity_frame`, placed with
    `Geometry.place_coordinate_system`)."""
    from hertzforge.rotate import angles_of, identity_frame

    name = params['geometry']
    geometry = project[name]
    cs, matrix = _frame(geometry, params['cs'])
    angles = [float(a) for a in angles_of(identity_frame(matrix))]
    geometry.place_coordinate_system(cs, angles=angles)
    project.record_call(name, 'place_coordinate_system', cs, angles=angles)
    return _with_gizmo(_shown(name, geometry, 'coordinate_systems', f'rotation of {cs} reset',
                              adds=False), name, geometry, cs)


# ---- DOF arrows and sensors ---------------------------------------------------------

#: past this many nodes a geometry's own arrows hide it
DOF_ARROW_NODE_LIMIT = 300
MARKED = ('geometry', 'channel_table', *DATA_KINDS)
MARKED_SOURCE = Param('source', 'DOFs of', 'enum', options_from='objects:' + '|'.join(MARKED))
QUANTITY = Param('measured', 'Quantity (blank: the first the data measures)', 'string',
                 default='')
ROLE = Param('role', 'Channels of a table', 'enum', default='all', options=(
    Option('all', 'All channels'), Option('control', 'Control channels'),
    Option('reference', 'References'), Option('response', 'Responses'),
    Option('monitor', 'Monitors')))


def _home(project: Any, name: str) -> tuple[str, Any]:
    from hertzforge.core.geometry import Geometry

    if isinstance(project[name], Geometry):
        return name, project[name]
    found = project.geometry_for(name)
    if found is None:
        raise refused(f'{name} has no geometry to draw on; link one')
    return found


def _marked_dofs(project: Any, name: str, params: dict[str, Any]
                 ) -> tuple[list[str], list[bool], str]:
    """The DOFs to mark, whether each points in, and what they are:
    a geometry's every node X, Y and Z; a channel table's channels in a
    role (`ChannelTable.chosen`), a force or a drive voltage pointing in; or the DOFs data
    measures as a quantity (`core.report.series_quantity_dofs`)."""
    from hertzforge.core.channel_table import ChannelTable
    from hertzforge.core.geometry import Geometry
    from hertzforge.core.report import (
        EXCITATION_QUANTITIES,
        series_dof_quantities,
        series_quantity_dofs,
    )

    obj = project[name]
    if isinstance(obj, Geometry):
        if obj.num_nodes > DOF_ARROW_NODE_LIMIT:
            raise refused(f'no DOF arrows on {obj.num_nodes:,} nodes: past '
                          f'{DOF_ARROW_NODE_LIMIT} they hide the model; pick data with it '
                          'to see the DOFs it measures')
        dofs = [f'{int(node)}{axis}' for node in obj.node_id for axis in ('X+', 'Y+', 'Z+')]
        return dofs, [False] * len(dofs), 'every node\'s X, Y and Z'
    if isinstance(obj, ChannelTable):
        with core_refusals():
            rows = obj.chosen(params['role'])
        dofs, types = obj.dof_strings(), obj.types()
        return ([dofs[i] for i in rows], [types[i] in EXCITATION_QUANTITIES for i in rows],
                {o.value: o.label for o in ROLE.options}[params['role']].lower())
    series = [(name, obj, None)]
    quantities = series_dof_quantities(series)
    quantity = params['measured'].strip().lower().replace(' ', '_')
    if not quantities:
        raise refused(f'{name} measures no quantity at a DOF; declare its units first')
    if not quantity:
        quantity = quantities[0]
    elif quantity not in quantities:
        raise refused(f'{name} measures {", ".join(quantities)} at its DOFs; not {quantity}')
    dofs = series_quantity_dofs(series, quantity)
    return dofs, [quantity in EXCITATION_QUANTITIES] * len(dofs), quantity.replace('_', ' ')


def dof_arrows(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.dof_arrows`: an arrow at each DOF on the geometry the
    source is linked with, along that axis of the node's displacement
    coordinate system (`drawing.viz.geometry.dof_arrow_vectors`), all
    one length (`dof_arrow_length`); a force points in and ends on its node. The arrows are
    the view's `arrows`, and their table lists each DOF and where it points."""
    from hertzforge.drawing.viz.geometry import dof_arrow_length, dof_arrow_vectors

    name = params['source']
    home, geometry = _home(project, name)
    dofs, incoming, what = _marked_dofs(project, name, params)
    if not dofs:
        raise refused(f'{name} has no {what} to mark')
    found = dof_arrow_vectors(geometry, dofs)
    xyz = np.asarray(geometry.node_xyz, dtype=float).reshape(-1, 3)
    drawn = [(dof, into, hit) for dof, into, hit in zip(dofs, incoming, found, strict=True)
             if hit is not None]
    view = _drawn(f'{home}, DOFs of {name}', geometry)
    if drawn:
        length = dof_arrow_length(xyz[[hit[0] for _d, _i, hit in drawn]], point_extent(xyz))
        view['arrows'] = dof_arrow_solids(xyz, [(into, hit) for _d, into, hit in drawn], length,
                                [dof for dof, _i, _h in drawn])
    rows = []
    for dof, into, hit in zip(dofs, incoming, found, strict=True):
        if hit is None:
            rows.append([dof, '', 'not drawn: no such node or direction on ' + home])
            continue
        _row, vector, _axis = hit
        rows.append([dof, ' '.join(f'{c:+.3f}' for c in vector),
                     'in, ending on the node' if into else 'out from the node'])
    missing = len(dofs) - len(drawn)
    title = (f'DOFs of {name} on {home}: {what}, {len(drawn)} arrow'
             f'{"s" * (len(drawn) != 1)}'
             + (f'; {missing} of {len(dofs)} have none' if missing else ''))
    return [view,
            v.table(title, ['DOF', 'Direction (global)', 'Arrow'], rows)]


TABLE = Param('table', 'Channel table', 'enum', options_from='objects:channel_table')
#: a multiple of true size, since a 6 mm
#: sensor on a 2 m structure is a speck
SIZE = Param('size', 'Drawn at', 'enum', default=1, options=tuple(
    Option(factor, label) for label, factor in (
        ('True size', 1), ('×2', 2), ('×5', 5), ('×10', 10), ('×20', 20), ('×50', 50),
        ('×100', 100))))
def sensors(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.sensors`: the sensors a channel table places on its
    geometry (`Project.sensors`, `core.sensors.place`), each centered on
    its node and turned into its frame, at a multiple of true size. Each
    body is built from its catalog entry's shape and size, with its
    connector and cable, and a triax's letters or a uniaxial's arrows on
    its faces (`drawing.viz.sensors`), as `bodies` on the `shape3d`."""
    from hertzforge.drawing.viz.sensors import rows_of, sensor_bodies

    name = params['table']
    with core_refusals():
        placed, notes = project.sensors(name)
    if not placed:
        raise refused(f'{name} names no sensor model at a node of its geometry'
                      + (f': {notes[0]}' if notes else ''))
    home, geometry = project.geometry_for(name)
    bodies, said = sensor_bodies(placed, geometry, rows_of(geometry.node_id),
                                 float(params['size']))
    notes = [*notes, *said]
    rows = [[str(sensor.node), sensor.model or 'none named', sensor.kind,
             ' '.join(str(r + 1) for r in sensor.rows),
             ' × '.join(f'{s:g}' for s in sensor.entry.size) + ' mm',
             'generic body' if sensor.generic else ''] for sensor in placed]
    readings = [v.row('Sensors', float(len(placed)), '', 'info'),
                v.row('Drawn at', f'{params["size"]} × true size', None, 'info')]
    readings += [v.row('Note', note, None, 'warn') for note in notes]
    view = _drawn(f'{home}, sensors of {name}', geometry)
    view['bodies'] = bodies
    return [view,
            v.table(f'Sensors of {name} on {home}',
                    ['Node', 'Model', 'Kind', 'Channels', 'Body', 'Note'], rows),
            v.reading(f'Sensors of {name}', readings)]


# ---- Auto Compute (the ids keep `work_up`) ------------------------------------------------------------------------

def _still_missing(project: Any) -> list[dict]:
    """What the reports are still without: the slots required, those left
    optional, and the blocks with nothing to show."""
    from hertzforge.core.report import Report

    slots = project.missing()
    rows = [v.row('Missing', label, None, 'warn')
            for label, _cls, _icon, _n, optional, _side in slots if not optional]
    rows = rows or [v.row('Missing', 'nothing required', None, 'pass')]
    rows += [v.row('Optional', label, None, 'info')
             for label, _cls, _icon, _n, optional, _side in slots if optional]
    for name, held in project.items():
        count = len(held.unbound(project, project.object_groups)) if isinstance(held, Report) else 0
        if count:
            rows.append(v.row('Unbound', f'{count} block{"s" * (count != 1)} of {name}', None,
                              'info'))
    return rows


def _is_a_run(project: Any, members: Any) -> bool:
    """Whether objects in one group are a test's: they hold a recording,
    or they hold neither a geometry nor shapes, which make a model of it."""
    from hertzforge.core.data import TimeHistory, TransientSpecification
    from hertzforge.core.geometry import Geometry
    from hertzforge.core.shapes import ShapeSet

    held = [project[name] for name in members]
    return (any(isinstance(obj, TimeHistory) and not isinstance(obj, TransientSpecification)
                for obj in held)
            or (bool(held) and not any(isinstance(obj, (Geometry, ShapeSet)) for obj in held)))


def _place_the_run(project: Any) -> list[str]:
    """A file's import group into the Basis when the Basis holds no run: a
    Basis of a geometry alone leaves every other slot looking for its object
    in a group that has none of them. A second run stays where it is."""
    basis = project.object_group_with_role('Basis')
    if basis is not None and _is_a_run(project, basis['members']):
        return []
    groups = [group for group in project.object_groups if group is not basis]
    from hertzforge.core.data import TimeHistory

    run = next((group for group in groups
                if any(isinstance(project[name], TimeHistory) for name in group['members'])
                and _is_a_run(project, group['members'])),
               next((group for group in groups if _is_a_run(project, group['members'])), None))
    if run is None:
        return []
    members = list(run['members'])
    if basis is None:
        project.set_role(members[0], 'Basis')
        return members
    try:
        project.link(*basis['members'], *members, role='Basis')
    except (ValueError, KeyError) as error:
        return [f'not placed: {str(error).strip(chr(39))}']
    return members


def _place_basis(project: Any, test: str) -> list[str]:
    """The run's group placed in the Basis, then the Basis slots of a kind of
    test filled from the objects that satisfy them
    (`core.report.expectation_satisfiers`), each placed in the Basis group
    (`Project.place`) unless it is already in another group. Returns what
    was placed, or the core's refusal of a placement."""
    from hertzforge.core.report import expectation_satisfiers

    moved = _place_the_run(project)
    placed = project.sides()
    members = expectation_satisfiers(test, dict(project.items()),
                                     placed).get('Basis', [])
    elsewhere = {name for group in project.object_groups if group['role'] != 'Basis'
                 for name in group['members']}
    here = set(placed.get('Basis', ()))
    for name in members:
        if name in elsewhere or name in here:
            continue
        try:
            project.place(name, 'Basis')
        except (ValueError, KeyError) as error:
            return [*moved, f'not placed: {str(error).strip(chr(39))}']
        moved.append(name)
    return moved


def _srs_bands(project: Any, added: list[str]) -> list[dict]:
    """Where a low-pass stopped an SRS Auto Compute made, since nothing else in
    its reading would say the top of the band was left off."""
    rows = []
    for name in added:
        made = project.provenance.get(name) or {}
        corner = (project.srs_ceiling(made['source']) if made.get('verb') == 'compute_srs'
                  else None)
        if corner is not None:
            rows.append(v.row('SRS band', f'{name} stops at {corner:g} Hz, the low-pass corner '
                              'of the record it was read from; the filter takes 6 dB at the '
                              'corner, so the top of the band reads low', None, 'info'))
    return rows


def _work_up(test: str) -> Any:
    def run(project: Any, params: dict[str, Any]) -> list[dict]:
        """Auto Compute in one module, which says the kind of test: the objects
        that fill its Basis placed there, anything out of date recomputed,
        then every missing object it expects computed from what is loaded, the report last
        (`Project.work_up`), and what is still missing after it."""
        if not project.names:
            raise refused('Nothing is loaded to compute from')
        moved = _place_basis(project, test)
        with core_refusals():
            added = project.work_up(test)
        rows = [v.row('Recomputed', name, None, 'info')
                for name in project.last_work_up_refreshed]
        rows += ([v.row('Added', name, None, 'info') for name in added]
                 or [v.row('Added', 'nothing to compute', None, 'info')])
        if moved:
            rows.append(v.row('Placed in the Basis', ', '.join(moved), None, 'info'))
        rows += _srs_bands(project, added)
        rows += [v.row('Not computed', f'{slot}: {why}', None, 'warn')
                 for slot, why in dict.fromkeys(project.last_work_up_skipped)]
        return [v.reading(f'Auto Compute, {test}', rows + _still_missing(project))]
    return run


# ---- channel roles and DOF names ----------------------------------------------------

ROLE_SOURCE = Param('source', 'Time history or channel table', 'enum',
                    options_from='objects:time_history|channel_table')
RECORD = Param('record', 'Channel', 'integer', default=1, min=1, step=1)
CHANNEL_ROLE = Param('role', 'Role', 'enum', default='response', options=(
    Option('reference', 'Reference: drives the structure'),
    Option('response', 'Response: measured on the structure'),
    Option('monitor', 'Monitor: recorded, not analyzed')))
RENAMED = ('channel_table', *DATA_KINDS)
RENAME_SOURCE = Param('source', 'Object', 'enum', options_from='objects:' + '|'.join(RENAMED))
OLD = Param('old', 'DOF', 'string', default='')
NEW = Param('new', 'New DOF', 'string', default='')
RENAME_QUANTITY = Param('measured', 'Quantity (blank: every channel at the DOF)', 'string',
                        default='')


def channels_table(project: Any, name: str, title: str) -> dict:
    """An object's channels as a table: a channel table's own columns
    (`core.tables.table_of`), or a data object's records with each one's
    DOF, reference, quantity and, for a time history, role."""
    from hertzforge.core.channel_table import ChannelTable
    from hertzforge.core.data import TimeHistory
    from hertzforge.core.tables import table_of

    obj = project[name]
    if isinstance(obj, ChannelTable):
        home = project.geometry_for(name)
        headers, rows = table_of(obj, geometry=None if home is None else home[1])
        return v.table(title, headers, rows)
    references = obj.reference_dof
    roles = obj.channel_roles() if isinstance(obj, TimeHistory) else None
    headers = ['Record', 'DOF', *(['Reference'] if references is not None else []),
               'Quantity', *(['Role'] if roles is not None else [])]
    rows = []
    for i in range(obj.num_records):
        dof = str(obj.response_dof[i])
        row = [str(i + 1), dof]
        if references is not None:
            row.append(str(references[i]))
        row.append(obj.known_dim(i).replace('_', ' '))
        if roles is not None:
            row.append(roles.get((dof, str(obj.ordinate_dim[i])), ''))
        rows.append(row)
    return v.table(title, headers, rows)


def set_channel_role(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.set_channel_role`: one channel made a reference, a
    response or a monitor (`Project.set_channel_role`), on a time
    history or a channel table and on what is linked with it. The channel is the record, or
    the table's row, counted from 1."""
    from hertzforge.core.data import TimeHistory

    name = params['source']
    obj = project[name]
    count = obj.num_records if isinstance(obj, TimeHistory) else obj.num_channels
    if params['record'] > count:
        raise refused(f'{name} has {count} channels; there is no channel {params["record"]}')
    index = params['record'] - 1
    if isinstance(obj, TimeHistory):
        dof, quantity = str(obj.response_dof[index]), str(obj.ordinate_dim[index])
    else:
        dof, quantity = obj.identities()[index]
    try:
        changed = project.set_channel_role(name, dof, quantity, params['role'])
    except (ValueError, TypeError) as error:
        raise refused(f'{name}: {error}') from None
    said = f'{dof} ({quantity}) is a {params["role"]} on {", ".join(changed)}'
    histories = [n for n in changed if isinstance(project[n], TimeHistory)]
    if histories:
        roles = list(project[histories[0]].channel_roles().values())
        counts = [sum(r == kind for r in roles) for kind in ('reference', 'response',
                                                             'monitor')]
        said += (f': {counts[0]} reference{"s" * (counts[0] != 1)}, {counts[1]} '
                 f'response{"s" * (counts[1] != 1)}, {counts[2]} monitor'
                 f'{"s" * (counts[2] != 1)}')
    return [channels_table(project, name, said)]


def rename_dof(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.rename_dof`: a channel's coordinate corrected on an object
    and on every object derived from it (`Project.rename_dof`), the
    channel and not the point: with a quantity, only that channel at the
    DOF moves. Where two channels of the object have the DOF of the record
    picked, that record alone moves."""
    from hertzforge.core.channel_table import ChannelTable

    name = params['source']
    old, new = params['old'].strip(), params['new'].strip()
    quantity = params['measured'].strip().lower().replace(' ', '_') or None
    obj = project[name]
    count = len(obj.dof_strings()) if isinstance(obj, ChannelTable) else obj.num_records
    picked = parse_optional_picks(params.get('source_records', ''), count, 'channel')
    alone, notes = None, []
    if picked is not None:
        # the channel picked is the one renamed, the quantity it measures with it
        if len(picked) > 1:
            raise refused('one DOF is renamed at a time: pick one channel under '
                          f'{name}')
        if isinstance(obj, ChannelTable):
            old = obj.dof_strings()[picked[0]]
        else:
            from hertzforge.core.data import TimeHistory, channel_quantities

            # the quantity its response channel measures, a density's or an FRF's included
            old = str(obj.response_dof[picked[0]])
            quantity = channel_quantities(obj.known_dim(picked[0]))[0]
            # a spectrum's blocks have a channel's DOF once each, and are one channel
            if isinstance(obj, TimeHistory) and sum(
                    str(dof) == old and channel_quantities(obj.known_dim(i))[0] == quantity
                    for i, dof in enumerate(obj.response_dof)) > 1:
                alone = picked[0]
    if not old or not new:
        raise refused('name the DOF as it is and the DOF to give it, such as 101Z+')
    try:
        changed = project.rename_dof(name, old, new, quantity,
                                     **({} if alone is None else {'record': alone}))
    except (ValueError, TypeError) as error:
        raise refused(f'{name}: {error}') from None
    what = f'{old} ({quantity.replace("_", " ")})' if quantity else old
    if alone is not None:
        what = f'Record {alone + 1}, {what},'
        left = [other for other in project if project._descends_from(other, name)
                and old in map(str, getattr(project[other], 'response_dof', None) or ())]
        if left:
            notes = [v.row('Not changed', f'{", ".join(left)}: made from {name} while two of its '
                           f'channels were {old}, and nothing there tells them apart. Make them '
                           'again', None, 'warn')]
    return [channels_table(project, name, f'{what} is now {new} on {", ".join(changed)}'),
            v.reading(f'Renamed {old}', [*(v.row('Changed', changed_name, None, 'info')
                                           for changed_name in changed), *notes])]


DOF_LABELS = Param('dofs', 'DOF labels, top to bottom (one a line, or comma separated)',
                   'string', default='', multiline=True)
PASTE_RECORDS = Param('records', 'Channels (blank: all)', 'string', default='')


def dof_labels(text: str) -> list[str]:
    """DOF labels pasted or typed: one a line, or separated by commas, semicolons, tabs or
    spaces, as a column copied from a spreadsheet or the tree gives them; each refused by
    its place when it is not a DOF."""
    import re

    from hertzforge.core.validate import dofs

    labels = [part for part in re.split(r'[,;\s]+', str(text).strip()) if part]
    if not labels:
        raise refused('no DOF labels: copy the DOFs of the channels picked under another '
                      'object (Cmd-C), or a column of them, then paste (Cmd-V)')
    for place, label in enumerate(labels, start=1):
        try:
            dofs([label], 'DOF')
        except ValueError:
            raise refused(f'label {place}, {label!r}, is not a DOF such as 101Z+') from None
    return labels


def paste_channels(obj: Any, records: list[int] | None) -> list[tuple[str, str]]:
    """The channels a paste relabels, as (DOF, quantity) in the order the project tree lists
    them: a data object's rows (`tree.grid`) holding a record picked, every row when none
    is, or a channel table's rows picked. Two channels the tree tells apart only by their
    order (the same DOF and quantity) are refused, since a DOF names one of them."""
    from hertzforge.core.channel_table import ChannelTable

    from .tree import grid

    if isinstance(obj, ChannelTable):
        quantities = obj.row_quantities()
        rows = range(len(quantities)) if records is None else sorted(set(records))
        channels = [(obj.dof_strings()[i], quantities[i]) for i in rows]
    else:
        held = grid(obj)
        picked = None if records is None else set(records)
        channels = [(row['dof'], row['quantity'])
                    for row, cells in zip(held['rows'], held['cells'], strict=True)
                    if picked is None or picked & {i for i in cells if i >= 0}]
    seen: set[tuple[str, str]] = set()
    for channel in channels:
        if channel in seen:
            raise refused(f'two {channel[1]} channels are at {channel[0]}, which a DOF cannot '
                          'tell apart: rename one of them alone first')
        seen.add(channel)
    return channels


def rename_dofs(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.rename_dofs`: DOF labels pasted onto the channels picked under one or more
    objects, the first label on the first channel the tree lists and so on, every object
    and what derives from it at once (`Project.rename_dofs`). Each object must have as many
    channels picked as there are labels."""
    from hertzforge.core.channel_table import ChannelTable

    from .ops_project import _more_picks, more_histories

    labels = dof_labels(params['dofs'])
    first = params['source']
    more = more_histories(params)
    for name in more:
        if name not in project:
            raise refused(f'there is no object named {name}')
        if not isinstance(project[name], ChannelTable) and not hasattr(project[name],
                                                                       'num_records'):
            raise refused(f'{name} has no channels to paste DOF labels onto; name data or a '
                          'channel table')
    count = (len(project[first].dof_strings()) if isinstance(project[first], ChannelTable)
             else project[first].num_records)
    picked = parse_optional_picks(params.get('records', ''), count, 'channel')
    picks = _more_picks(project, first, picked, more, params.get('more_records', ''))
    plans = []
    for name in [first, *more]:
        channels = paste_channels(project[name], picks.get(name))
        if len(channels) != len(labels):
            raise refused(f'{len(labels)} DOF label{"s" * (len(labels) != 1)} to paste and '
                          f'{len(channels)} channel{"s" * (len(channels) != 1)} picked under '
                          f'{name}: pick as many channels as there are labels')
        plans.append((name, [(dof, new, quantity or None)
                             for (dof, quantity), new in zip(channels, labels, strict=True)]))
    # every object is checked before any is changed
    with core_refusals():
        for name, changes in plans:
            project.rename_dofs(name, changes, check=True)
        changed = [other for name, changes in plans
                   for other in project.rename_dofs(name, changes)]
    said = (f'{len(labels)} DOF label{"s" * (len(labels) != 1)} pasted onto '
            f'{", ".join(name for name, _c in plans)}')
    return [channels_table(project, first, said),
            v.reading('DOF labels pasted', [v.row('Changed', name, None, 'info')
                                            for name in dict.fromkeys(changed)])]


# ---- a channel table's control loops ------------------------------------------------

ENVIRONMENT = Param('environment', 'Environment (blank: the first)', 'string', default='')
FORM = Param('form', 'View', 'enum', default='channels', options=(
    Option('channels', 'Channels'), Option('response', 'Response transformation'),
    Option('reference', 'Reference transformation')))
CONTROL = Param('control', 'Control', 'boolean', default=True)


def _environment(table: Any, text: str) -> str | None:
    loops = list(table.environments)
    if not text.strip():
        return loops[0] if loops else None
    if text.strip() not in loops:
        held = ', '.join(loops) if loops else 'none'
        raise refused(f'the table\'s environments are {held}; not {text.strip()!r}')
    return text.strip()


def channel_table_view(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.channel_table_view`: a channel table in one of its control
    loops: its channels with
    the Control column of that environment (`core.tables.table_of`), or
    what the controller put over them, the response transformation (a
    row per controlled response over the control channels) or the
    reference transformation over the drives
    (`core.tables.transformation_table`)."""
    from hertzforge.core.tables import table_of, transformation_table

    name = params['table']
    table = project[name]
    environment = _environment(table, params['environment'])
    form = params['form']
    if form == 'channels':
        home = project.geometry_for(name)
        headers, rows = table_of(table, geometry=None if home is None else home[1],
                                 environment=environment)
        title = name + (f', control channels of {environment}' if environment else '')
        return [v.table(title, headers, rows)]
    if environment is None:
        raise refused(f'{name} has no control loops, so no transformation')
    with core_refusals():
        headers, rows = transformation_table(table, environment, form)
    return [v.table(f'{name}, {environment}, {form} transformation', headers, rows)]


def set_control(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.set_control`: Control checked or cleared on one channel
    of one control loop (`ChannelTable.set_control`), the Control column
    of the table in that environment; a table with no loops
    has its own Control column, written as a cell (`set_cell`). The
    channel is the table's row, counted from 1."""
    name = params['table']
    table = project[name]
    if params['record'] > table.num_channels:
        raise refused(f'{name} has {table.num_channels} channels; there is no channel '
                      f'{params["record"]}')
    environment = _environment(table, params['environment'])
    row = params['record'] - 1
    with core_refusals():
        if environment is None:
            table.set_cell('control', row, params['control'])
            project.record_call(name, 'set_cell', 'control', row, params['control'])
        else:
            table.set_control(environment, row, params['control'])
            project.record_call(name, 'set_control', environment, row, params['control'])
    return channel_table_view(project, {**params, 'form': 'channels'})


# ---- object groups ------------------------------------------------------------------

OBJECT = Param('object', 'Object', 'enum', options_from=ANY)
FIRST = Param('first', 'Object', 'enum', options_from=ANY)
SECOND = Param('second', 'Linked with', 'enum', options_from=ANY)
MORE = Param('more', 'And (names, comma separated)', 'string', default='')
LINK_NAME = Param('name', 'Group name (blank: keep it)', 'string', default='')
GROUP_ROLE = Param('role', 'Role', 'enum', default='Basis', options=(
    Option('Basis', 'Basis of comparisons'), Option('none', 'None')))
SIDE = Param('side', 'Into', 'enum', default='Basis', options=(
    Option('Basis', 'The Basis'), Option('other', 'The other group')))
NEW_NAME = Param('name', 'Name (blank: remove it)', 'string', default='')


def groups_table(project: Any, said: str = '') -> dict:
    """The project's object groups: each one's name, role, members, and
    whether comparisons are made against it."""
    rows = [[str(k + 1), group.get('name', ''), group['role'] or '',
             ', '.join(group['members']), 'yes' if group['role'] == 'Basis' else '']
            for k, group in enumerate(project.object_groups)]
    return v.table('Object groups' + (f': {said}' if said else ''),
                   ['Group', 'Name', 'Role', 'Members', 'Basis'], rows)

def link(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.link`: objects linked into one group, merging the groups
    they are in (`Project.link`), which refuses a second geometry and a
    member the group's geometry cannot carry."""
    names = [params['first'], params['second'],
             *(n.strip() for n in params['more'].split(',') if n.strip())]
    if len(set(names)) < 2:
        raise refused('linking takes two or more different objects')
    members = refusing(project.link, *dict.fromkeys(names), name=params['name'].strip() or None)
    return [groups_table(project, 'linked ' + ', '.join(members))]


def unlink(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.unlink`: an object taken out of its group, a group left
    with one member dissolved unless it has a role (`Project.unlink`)."""
    name = params['object']
    if project.object_group_of(name) is None:
        raise refused(f'{name} is in no object group')
    project.unlink(name)
    return [groups_table(project, f'unlinked {name}')]


def set_basis(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.set_basis`: an object's group made the Basis, the group
    comparisons are made against (`Project.set_basis`); the Basis is
    unique, so any other group loses it."""
    name = params['object']
    refusing(project.set_basis, name)
    return [groups_table(project, f'the group of {name} is the Basis')]


def set_role(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.set_role`: the role of an object's group set or cleared
    (`Project.set_role`), the bracket menu's Basis of Comparisons
    checked or not."""
    name = params['object']
    role = None if params['role'] == 'none' else params['role']
    refusing(project.set_role, name, role)
    return [groups_table(project, f'the group of {name} has role {role or "none"}')]


def place(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.place`: one object put into the Basis or the other
    group, the group made when there is none (`Project.place`), as a
    drop on a gray slot of the tree does."""
    name = params['object']
    role = None if params['side'] == 'other' else params['side']
    refusing(project.place, name, role)
    return [groups_table(project, f'placed {name} in '
                         + ('the Basis' if role else 'the other group'))]


def name_object_group(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.name_object_group`: the group an object is in named, or
    its name removed when blank (`Project.name_object_group`); a named
    group exports as an activity of that name."""
    name, given = params['object'], params['name'].strip()
    refusing(project.name_object_group, name, given or None)
    return [groups_table(project, f'group named {given!r}' if given else 'group name removed')]


# ---- descriptors --------------------------------------------------------------------

def _model(id_: str, title: str, summary: str, params: tuple, outputs: tuple, run: Any,
           edits: bool = True, workspace: Workspace = 'geometry',
           previews: bool = False) -> Operation:
    """An act on a geometry: in the Geometry module unless it is the finite
    element model's (element groups, solving)."""
    return Operation(id=id_, title=title, workspace=workspace,
                     summary=summary, params=params, outputs=outputs, run=run, edits=edits,
                     previews=previews)


def _shared(id_: str, title: str, summary: str, params: tuple, outputs: tuple, run: Any,
            edits: bool = True, workspace: Workspace = 'signals') -> Operation:
    """An act on the project every module offers: the groups, a channel's
    role or DOF. `workspace` is its home."""
    return Operation(id=id_, title=title, workspace=workspace,
                     summary=summary, params=params, outputs=outputs, run=run, edits=edits,
                     everywhere=True)


DRAWN = ('shape3d', 'table')
GROUPS = ('table',)

OPERATIONS = (
    _model('project.view_entities', 'Edit',
           'A geometry\'s nodes, coordinate systems, a family\'s elements or element groups '
           'as a table to edit, beside the geometry drawn.',
           (GEOMETRY, KIND, Param('family', 'Family whose elements the table shows', 'string',
                                  default=''),
            Param('groups', 'Element groups the table shows', 'string', default=''),
            Param('cs', 'Coordinate system with the arrows and rings (-1: none)', 'integer',
                  default=-1, min=-1, step=1), TOGETHER, WHOLE),
           DRAWN, view_entities, edits=False),
    _model('project.add_node', 'Add Node',
           'A node at coordinates typed in its placement system (R, θ and Z in a '
           'cylindrical one, R, θ from Z and φ in a spherical one, angles in degrees), or '
           'where the view is clicked.',
           (GEOMETRY, X, Y, Z, NODE_ID, PLACEMENT_CS, DISPLACEMENT_CS), DRAWN, add_node,
           previews=True),
    _model('project.add_coordinate_system', 'Add Coordinate System',
           'A coordinate system at a typed origin, turned about the fixed X, then Y, then '
           'Z axes.',
           (GEOMETRY, X, Y, Z, RX, RY, RZ, CS_NAME, CS_TYPE, NODE_ID), DRAWN,
           add_coordinate_system, previews=True),
    _model('project.add_element', 'Add Element',
           'An element of a family on the nodes named, in order; for beams, the chain of '
           'elements through every node named.',
           (GEOMETRY, FAMILY, NODES, ELEMENT_TYPE, GROUP,
            Param('groups', 'Element groups whose Edit shows after', 'string', default='')),
           DRAWN, add_element),
    _model('project.move_elements', 'Move Elements',
           'Elements put in another element group of the same element family, as dragging '
           'them onto it in the tree does.',
           (GEOMETRY, Param('elements', 'Elements, as 1-3, 7', 'string', default=''),
            Param('group', 'Element group', 'integer', default=1, min=1, step=1)),
           DRAWN, move_elements),
    _model('project.add_element_group', 'Add Element Group', 'An empty element group.',
           (GEOMETRY, GROUP_NAME, NODE_ID,
            Param('family', 'Element family (blank: none yet)', 'string', default='')),
           DRAWN, add_element_group, workspace='geometry'),
    _model('project.set_entity', 'Set Entity',
           'One field of a node, coordinate system, element or element group, as a cell '
           'of its table is typed over.',
           (GEOMETRY, KIND, ENTITY, FIELD, VALUE), DRAWN, set_entity),
    _model('project.delete_entities', 'Delete Entities',
           'Nodes, coordinate systems, elements or element groups deleted by id; nodes '
           'data is measured at, and the last coordinate system, are kept.',
           (GEOMETRY, KIND, IDS,
            Param('family', 'Family whose elements the table shows', 'string', default=''),
            Param('groups', 'Element groups the table shows', 'string', default=''),
            PLACEMENT_PART),
           (*DRAWN, 'reading'), delete_entities),
    _model('project.rotate_coordinate_system', 'Rotate Coordinate System',
           'A coordinate system turned by a typed angle about one of its own axes.',
           (GEOMETRY, CS, AXIS, ANGLE, TOGETHER, WHOLE), DRAWN, rotate_coordinate_system),
    _model('project.slide_coordinate_system', 'Slide Coordinate System',
           'A coordinate system\'s origin moved a typed distance along one of its own '
           'axes.',
           (GEOMETRY, CS, SLIDE_AXIS, DISTANCE, TOGETHER, WHOLE), DRAWN,
           slide_coordinate_system),
    _model('project.reset_rotation', 'Reset Rotation',
           'A coordinate system set back to no rotation, keeping its origin.',
           (GEOMETRY, CS), DRAWN, reset_rotation),
    _model('project.dof_arrows', 'DOF Arrows',
           'An arrow at each DOF on the geometry: every node\'s X, Y and Z, a channel '
           'table\'s channels in a role, or what data measures as one quantity.',
           (MARKED_SOURCE, QUANTITY, ROLE), DRAWN, dof_arrows, edits=False),
    _model('project.sensors', 'Sensors',
           'The sensors a channel table names, centered on their nodes and turned as the '
           'table says, at a multiple of true size.',
           (TABLE, SIZE), (*DRAWN, 'reading'), sensors, edits=False),
    _shared('project.set_channel_role', 'Set Channel Role',
             'One channel made a reference, a response or a monitor, on a time history or '
             'channel table and on what is linked with it.',
             (ROLE_SOURCE, RECORD, CHANNEL_ROLE, TREE_PICKS), ('table',),
             each_picked(set_channel_role)),
    _shared('project.rename_dof', 'Rename DOF',
             'A channel\'s DOF corrected on an object and on everything derived from it; '
             'with a quantity, only that channel at the DOF. Where two channels were given one '
             'DOF by mistake, pick the record of one of them: it alone is renamed.',
             (RENAME_SOURCE, OLD, RENAME_QUANTITY, NEW,
              Param('source_records', 'Records (blank: all)', 'string', default='')),
             ('table', 'reading'), rename_dof),
    _shared('project.rename_dofs', 'Paste Labels',
             'DOF labels, copied from the channels picked under another object or from a '
             'column of a spreadsheet, given to the channels picked, in the order the tree '
             'lists them, on each object picked and on everything derived from it.',
             (RENAME_SOURCE, PASTE_RECORDS, MORE_HISTORIES, MORE_PICKS, DOF_LABELS),
             ('table', 'reading'), rename_dofs),
    _shared('project.channel_table_view', 'Channel Table View',
             'A channel table in one control loop: its channels with that loop\'s Control '
             'column, or the loop\'s response or reference transformation.',
             (TABLE, ENVIRONMENT, FORM), ('table',), channel_table_view, edits=False,
             workspace='geometry'),
    _shared('project.set_control', 'Set Control',
             'Control checked or cleared on one channel of one control loop.',
             (TABLE, ENVIRONMENT, RECORD, CONTROL, TREE_PICKS), ('table',),
             each_picked(set_control, source='table'), workspace='geometry'),
    _shared('project.link', 'Link', 'Objects linked into one group, merging the groups '
             'they are in.', (FIRST, SECOND, MORE, LINK_NAME), GROUPS, link),
    _shared('project.unlink', 'Unlink', 'An object taken out of its group.',
             (OBJECT,), GROUPS, unlink),
    _shared('project.set_basis', 'Basis of Comparisons',
             'An object\'s group made the Basis, the group the others are compared against.',
             (OBJECT,), GROUPS, set_basis),
    _shared('project.place', 'Place',
             'One object put into the Basis or the other group.', (OBJECT, SIDE), GROUPS,
             place),
    _shared('project.set_role', 'Set Group Role',
             'The role of an object\'s group set, or cleared.', (OBJECT, GROUP_ROLE),
             GROUPS, set_role),
    _shared('project.name_object_group', 'Name Object Group',
             'The group an object is in named, or its name removed.',
             (OBJECT, NEW_NAME), GROUPS, name_object_group),
    Operation(
        id='project.set_entity_cell', title='Set Entity Cell', workspace='geometry', everywhere=True,
        summary='One cell of an entity table typed over in place, by row and column; the '
                'tables edit through it.',
        params=(GEOMETRY, KIND, Param('row', 'Row', 'integer', default=1, min=1, step=1),
                Param('column', 'Column', 'string', default='id'),
                Param('value', 'Value', 'string', default=''),
                Param('family', 'Family whose elements the table shows', 'string', default=''),
                Param('groups', 'Element groups the table shows', 'string', default=''),
                PLACEMENT_PART),
        outputs=('shape3d', 'table'), run=set_entity_cell, edits=True),
    *(Operation(
        id=f'project.work_up_{module}', title=f'Auto Compute {test}', workspace=module,
        summary=f'Every object a {test} test expects computed from what is loaded, the report '
                'last.',
        params=(), outputs=('reading',), run=_work_up(test), edits=True)
      for module, test in (('sysid', 'System ID'), ('random', 'Random Vibration'),
                           ('shock', 'Shock'), ('transient', 'Transient'),
                           ('sine', 'Sine Sweep'), ('modal', 'Modal Test'))),
)
