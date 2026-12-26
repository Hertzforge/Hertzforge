"""The Model workspace's tools on the connection's project: a geometry seen
on its own, its element groups listed, set, merged, deleted and tied,
parts meshed apart aligned and their coincident nodes merged, the steps
between importing a mesh and Solve Modes.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from . import group_cells
from . import views as v
from .descriptors import Operation, Option, Param
from .mesh import element_colors, places_view, shown_mesh
from .ops_geometry import entity_table
from .parsing import parse_id_runs, parse_optional_picks
from .protocol import core_refusals, refused

GEOMETRY = Param('geometry', 'Geometry', 'enum', options_from='objects:geometry')
GROUPS = Param('groups', 'Element groups', 'string', default='')


#: the Material list's entry whose modulus, ratio and density are typed in the form
CUSTOM = 'custom'


def _materials() -> tuple[Option, ...]:
    from hertzforge.core.fem import MATERIALS, RIGID

    return (*(Option(name, name) for name in MATERIALS if name != RIGID.name),
            Option(CUSTOM, 'Custom'))


MATERIAL = Param('material', 'Material', 'enum', default='6061-T6', options=_materials())
MATERIAL_NAME = Param('material_name', 'Name', 'string', default='',
                      shown_with=('material', CUSTOM))
MODULUS = Param('modulus', "Young's modulus", 'number', default=200e9, unit='Pa', min=0.0,
                quantity='pressure', shown_with=('material', CUSTOM))
POISSON = Param('poisson', "Poisson's ratio", 'number', default=0.3, min=-1.0, max=0.5,
                step=0.01, shown_with=('material', CUSTOM))
DENSITY = Param('density', 'Density', 'number', default=7850.0, unit='kg/m³', min=0.0,
                quantity='density', shown_with=('material', CUSTOM))
THICKNESS = Param('thickness', 'Plate thickness', 'number', default=3.0, unit='mm',
                  min=0.0, step=0.5)
GROUPS_TO_MERGE = Param('groups', 'Element groups', 'string', default='')
ELEMENTS = Param('elements', 'Elements', 'string', default='')
TIE_TO = Param('to', 'Tie to: an element group, by name or number', 'string', default='')
TIE_SECOND = Param('second', 'Or a second patch of elements', 'string', default='')
TIE_SIDE = Param('side', 'Clicks pick', 'enum', default='patch', options=(
    Option('patch', 'The patch'), Option('second', 'The second patch')))
TIE_ADD = Param('add', 'Elements clicked in', 'string', default='', in_view=True)
TIE_DROP = Param('drop', 'Elements clicked out', 'string', default='', in_view=True)
TIE_KEEP = Param('keep', 'Tie (else pick the elements)', 'boolean', default=False)
REACH = Param('reach', 'Reach (the file\'s own numbers if its units are not defined)', 'number',
              default=0.0, unit='mm', min=0.0, step=0.1)
TOLERANCE = Param('tolerance', 'Tolerance', 'number', default=0.0, unit='m', min=0.0,
                  step=0.0001, length=True)
LEFT_OUT = Param('left_out', 'Places left out: node ids, or all', 'string', default='')
#: a place the view was clicked on; not a setting of the form's
TOGGLE = Param('toggle', 'Place clicked', 'string', default='', in_view=True)
MERGE_KEEP = Param('keep', 'Merge (else mark the places)', 'boolean', default=False)
ALIGN_KEEP = Param('keep', 'Align (else mark the moves)', 'boolean', default=False)


def view_geometry(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.view_geometry`: a geometry on its own, nodes and elements, and the
    surfaces of solids not meshed yet, so the geometry and its parts draw the same model
    and the camera stays put between them (Brandon, 2026-11-10)."""
    from hertzforge.core import solids

    from .ops_solids import _drawn

    name = params['geometry']
    geometry = project[name]
    if solids.top_level(geometry):
        return [_drawn(name, geometry)[0]]
    return [_geometry_view(name, geometry)]


def _geometry_view(name: str, geometry: Any) -> dict:
    """A geometry drawn on its own: its elements, and the nodes no element uses as points."""
    from . import scans

    rows, triangles, lines = shown_mesh(geometry)
    view = v.shape3d(name, 'm' if geometry.units_defined else 'undefined',
                     np.asarray(geometry.node_xyz, dtype=float)[rows], [],
                     triangles=triangles, lines=lines,
                     node_ids=np.asarray(geometry.node_id)[rows],
                     element_colors=element_colors(geometry, rows))
    # the nodes no line or face is drawn through, as points: a geometry of
    # measured points, or of nodes alone, drew nothing
    points, note = scans.layers(geometry)
    if points:
        view['points'] = points
    if note:
        view['note'] = note
    return view


_family = group_cells.family


def _groups(geometry: Any, text: str) -> list[int]:
    known = [int(g) for g in geometry.groups.ids]
    if not text.strip():
        return known
    chosen = parse_id_runs(text, 'an element group number')
    for group in chosen:
        if group not in known:
            raise refused(f'the geometry has element groups {", ".join(map(str, known))}; '
                          f'not {group}')
    return chosen


def _properties_reading(name: str, geometry: Any) -> dict:
    rows = []
    for group in (int(g) for g in geometry.groups.ids):
        held = geometry.group_properties.get(group)
        family = _family(geometry, group)
        if held is None:
            said = 'not set'
        elif held.thickness is not None:
            said = f'{held.material.name}, {held.thickness * 1000:g} mm'
        elif held.section is not None:
            said = f'{held.material.name}, {held.section.shape or "custom"} section'
        else:
            said = held.material.name if held.material else held.kind
        rows.append(v.row(f'Group {group} ({family or "empty"})', said, None,
                          'info' if held is not None else 'warn'))
    return v.reading(f'Element groups of {name}', rows)


def _material(params: dict[str, Any]) -> Any:
    """The library material picked, or a custom one from the numbers typed beside it, in
    SI. A custom material cannot take a library material's name: the Element Groups table
    reads that name as the library's numbers."""
    from hertzforge.core.fem import MATERIALS, Material, material

    if params['material'] != CUSTOM:
        return material(params['material'])
    name = params['material_name'].strip() or CUSTOM
    if name in MATERIALS:
        raise refused(f'{name} is a library material: pick it in Material, or give the '
                      'custom material another name')
    for key, said in (('modulus', "Young's modulus"), ('density', 'the density')):
        if not params[key] > 0:
            raise refused(f'{said} of a custom material is above 0, not {params[key]:g}')
    with core_refusals():
        poisson = group_cells.poissons_ratio(params['poisson'])
    return Material(name, youngs_modulus=float(params['modulus']),
                    density=float(params['density']), poissons_ratio=poisson)


def group_properties(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.group_properties`: what the chosen element groups are made
    of (`fem.GroupProperties`), many at once: a library material or a custom
    one typed number by number, and for plates a thickness. Beams and points take more than that, a section, a
    mass, a stiffness or a ground, in the Element Groups table; with no group
    named they are left alone, and one named is refused with where to go."""
    from hertzforge.core.fem import GroupProperties

    name = params['geometry']
    geometry = project[name]
    chosen = _groups(geometry, params['groups'])
    if not chosen:
        raise refused(f'{name} has no element groups')
    if not params['groups'].strip():
        taking = [g for g in chosen if _family(geometry, g) in ('face', 'volume')]
        if taking:
            chosen = taking
    made = _material(params)
    thickness = params['thickness'] / 1000.0
    set_now = {}
    for group in chosen:
        family = _family(geometry, group)
        if family == 'face':
            if not thickness > 0:
                raise refused(f'group {group} is plates, which take a thickness above 0')
            set_now[group] = GroupProperties(made, thickness)
        elif family == 'volume':
            set_now[group] = GroupProperties(made)
        elif family == 'line':
            raise refused(f'group {group} is beams, which take a section: set it in the '
                          'Element Groups table')
        elif family == 'point':
            raise refused(f'group {group} is points, which take a mass, a stiffness or a '
                          'ground: set it in the Element Groups table')
        else:
            raise refused(f'group {group} holds {family or "no"} elements; give it one '
                          'kind of element first')
    geometry.group_properties = {**geometry.group_properties, **set_now}
    project.record_setting(name, 'group_properties', geometry.group_properties)
    return [_properties_reading(name, geometry)]


def _left_out(params: dict[str, Any], places: list[int]) -> set[int]:
    """The places left out: every one for 'all', the ids named otherwise, with `toggle`
    moved across. Ids that are no longer places drop out."""
    text = params['left_out'].strip()
    named = set(places) if text.lower() == 'all' else set(_ids(text, 'a node id'))
    toggle = params['toggle'].strip()
    if toggle:
        named ^= set(_ids(toggle, 'a node id'))
    return named & set(places)

def _id_text(ids: set[int] | list[int]) -> str:
    """Ids as `_ids` reads them: a list in the order named, a set in order."""
    return ', '.join(str(i) for i in (sorted(ids) if isinstance(ids, set) else ids))


def merge_coincident_nodes(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.merge_coincident_nodes`: every place a geometry's nodes coincide marked, a
    click leaving one out or putting it back, and with `keep` each place still in merged
    into one node, the elements reconnected to the lowest id
    (`Project.merge_coincident_nodes`)."""
    name = params['geometry']
    geometry = project[name]
    if not geometry.num_nodes:
        raise refused(f'{name} has no nodes to merge: mesh it first')
    groups = _groups(geometry, params['groups']) if params['groups'].strip() else None
    tolerance = params['tolerance'] or geometry.merge_tolerance()
    every = geometry.coincident_spots(tolerance, groups)
    places = [spot[0] for spot in every]
    out = _left_out(params, places)
    exclude = [node for spot in every if spot[0] in out for node in spot]
    if params['keep']:
        with core_refusals():
            project.merge_coincident_nodes(name, tolerance=tolerance, groups=groups,
                                           exclude=exclude or None)
        return view_geometry(project, params)
    rows = [v.row('Places', float(len(places)), '', 'info'),
            v.row('Left out', _id_text(out) or 'none', None, 'info')]
    fold = geometry.merge_folds(tolerance, groups, exclude or None)
    if fold:
        rows.append(v.row('Refused', fold, None, 'warn'))
    held = {'geometry': name, 'groups': params['groups'], 'tolerance': params['tolerance'],
            'left_out': _id_text(out), 'keep': False}
    return [v.reading(f'Merge Coincident Nodes on {name}', rows),
            places_view(geometry, f'Where {name} would merge', 'project.merge_coincident_nodes',
                         held, places, out, 'Click a place to leave it out or put it back')]


def _ids(text: str, what: str) -> list[int]:
    """The ids '3, 7-9' names, each once, in the order named."""
    return list(dict.fromkeys(parse_id_runs(text, what)))


def element_groups(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.element_groups`: a geometry's element groups, and takes them typed in place
    (`group_cells`): each group's id, name and elements, and what it is
    made of."""
    name = params['geometry']
    return [entity_table(project[name], 'groups', f'Element groups of {name}', name)]


def merge_element_groups(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.merge_element_groups`: two or more of a geometry's element
    groups merged into the first named, which keeps its id, name and
    properties (`Project.merge_groups`)."""
    name = params['geometry']
    chosen = _groups(project[name], params['groups'])
    if len(chosen) < 2:
        raise refused('name two or more element groups to merge, such as 1, 3')
    with core_refusals():
        project.merge_groups(name, chosen)
    return element_groups(project, params)


def delete_element_groups(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.delete_element_groups`: element groups deleted with their
    elements and the nodes only they used, except nodes where data in the
    project is measured or solved (`Project.delete_element_groups`). Every
    group may go: a geometry with none is still a geometry, its solids left to
    mesh again (Brandon, 2026-11-13)."""
    name = params['geometry']
    geometry = project[name]
    if not params['groups'].strip():
        raise refused('name the element groups to delete, such as 2, 4')
    chosen = _groups(geometry, params['groups'])
    with core_refusals():
        project.delete_element_groups(name, chosen)
    return element_groups(project, params)


#: past this many elements the view does not offer them one by one
TIE_CLICKS_MOST = 20_000


def _element_faces(geometry: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The drawn rows, and each element's own faces as triangles of them with the element's
    id beside each triangle: a whole solid's faces, shared ones too, so a click finds it."""
    from hertzforge.core.geometry import ELEMENT_TYPES, face_corners, solid_faces

    row_of = {int(node): row for row, node in enumerate(geometry.node_id)}
    triangles, owners = [], []
    for element, code, conn in zip(geometry.elem_id, geometry.elem_type, geometry.elem_conn,
                                   strict=True):
        render = ELEMENT_TYPES[int(code)][2]
        if render == 'face':
            faces = (tuple(range(face_corners(int(code)))),)
        elif render == 'volume':
            faces = solid_faces(len(conn))
        else:
            continue
        rows = [row_of[int(node)] for node in conn]
        for face in faces:
            for k in range(1, len(face) - 1):
                triangles.append((rows[face[0]], rows[face[k]], rows[face[k + 1]]))
                owners.append(int(element))
    corners = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    used = np.unique(corners)
    position = np.full(geometry.num_nodes, -1, dtype=np.int64)
    position[used] = np.arange(used.size)
    return used, position[corners], np.asarray(owners, dtype=np.int32)


def _tie_groups(geometry: Any) -> list[str]:
    """What a patch can tie to: every group with elements, less those
    with nothing to tie to, a link or a lumped mass."""
    out = []
    for k, group in enumerate(geometry.group_id):
        held = geometry.group_properties.get(int(group))
        if (held is not None and held.kind in ('rigid', 'mass', 'spring', 'ground')) \
                or not geometry.elements_in(int(group)):
            continue
        out.append(str(geometry.group_name[k]) or str(int(group)))
    return out


def tie_elements(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.tie_elements`: a patch of a geometry's elements tied
    rigidly to the part under it, each node by a rigid link to the
    nearest node of an element group or a second patch
    (`Project.tie_elements`), as for a bolted joint modeled from the
    elements its washer covers. Without `keep`, the way in: the elements
    drawn, a click adding one to the patch or the second patch (`side`) or
    taking it away, and the groups it can tie to listed."""
    name = params['geometry']
    geometry = project[name]
    patch = _ids(params['elements'], 'an element id')
    second = _ids(params['second'], 'an element id')
    to = params['to'].strip()
    added = _ids(params['add'], 'an element id')
    gone = set(_ids(params['drop'], 'an element id'))
    if added or gone:
        if params['side'] == 'second':
            second = [e for e in [*second, *added] if e not in gone]
            to = ''
        else:
            patch = [e for e in [*patch, *added] if e not in gone]
    if not params['keep']:
        groups = _tie_groups(geometry)
        rows = [v.row('Patch', f'{len(patch)} elements' if patch else 'none yet', None, 'info'),
                v.row('Tie to', _id_text(second) or to or 'not set', None, 'info'),
                v.row('Element groups', ', '.join(groups) or 'none', None, 'info')]
        held = {'geometry': name, 'elements': _id_text(patch), 'to': to,
                'second': _id_text(second), 'side': params['side'], 'keep': False}
        out = [v.reading(f'Tie on {name}', rows)]
        if geometry.elem_id.size > TIE_CLICKS_MOST:
            rows.append(v.row('Clicks', f'over {TIE_CLICKS_MOST:,} elements: name them in the '
                              'form', None, 'info'))
            return out
        used, triangles, owners = _element_faces(geometry)
        if not len(triangles):
            return out
        kept = second if params['side'] == 'second' else patch
        out.append(v.shape3d(
            f'Elements of {name}', 'm' if geometry.units_defined else 'undefined',
            np.asarray(geometry.node_xyz, dtype=float)[used], [], triangles=triangles,
            node_ids=np.asarray(geometry.node_id)[used],
            pick=v.picking('project.tie_elements', held, 'faces',
                           'Click an element to add it or take it away', faces=owners,
                           kept=sorted(kept), out='drop', back='add')))
        return out
    if not patch:
        raise refused('name the elements of the patch, such as 101-104')
    if not to and not second:
        raise refused('name what the patch ties to: an element group, by name or '
                      'number, or a second patch of elements')
    if to and second:
        raise refused('name an element group or a second patch of elements, not both')
    target: Any = second
    if to:
        if to in geometry.groups.names:
            target = to
        elif to.isdigit() and int(to) in geometry.groups.ids:
            target = int(to)
        else:
            raise refused(f'the geometry has no element group {to!r}; a second patch of '
                          'elements has its own field')
    with core_refusals():
        project.tie_elements(name, patch, target)
    return view_geometry(project, params)


def align_meshes(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.align_meshes`: every move marked on the node that would move, a click leaving
    one out or putting it back, and with `keep` each one still in made
    (`Project.align_meshes`)."""
    name = params['geometry']
    geometry = project[name]
    groups = _groups(geometry, params['groups']) if params['groups'].strip() else None
    reach = (params['reach'] / 1000.0 if geometry.units_defined else params['reach']) or None
    used = reach if reach is not None else (geometry.align_reach(groups) or 0.0)
    every = geometry.align_moves(used, groups)
    places = [int(move[0]) for move in every]
    out = _left_out(params, places)
    exclude = sorted(out) or None
    if params['keep']:
        with core_refusals():
            project.align_meshes(name, reach, groups, exclude)
        return view_geometry(project, params)
    moves = [move for move in every if int(move[0]) not in out]
    rows = [v.row('Moves', float(len(every)), '', 'info'),
            v.row('Left out', _id_text(out) or 'none', None, 'info')]
    fold = geometry.align_folds(moves)
    if fold:
        rows.append(v.row('Refused', fold, None, 'warn'))
    held = {'geometry': name, 'groups': params['groups'], 'reach': params['reach'],
            'left_out': _id_text(out), 'keep': False}
    return [v.reading(f'Align Meshes on {name}', rows),
            places_view(geometry, f'What would move on {name}', 'project.align_meshes', held,
                         places, out, 'Click a move to leave it out or put it back')]


SOLIDS = Param('geometry', 'Geometry', 'enum', options_from='verb:remove_internal_nodes')
SURFACE_SHAPES = Param('shapes', 'Shape set (none: the geometry alone)', 'enum',
                       options_from='objects:shape_set', default='')
SURFACE_MODES = Param('modes', 'Modes (blank: all)', 'string', default='')
SURFACE_KEEP = Param('keep', 'Keep (else show what would be kept)', 'boolean', default=False)


def _size(count: int) -> str:
    """A byte count in words, three figures."""
    for unit, scale in (('GB', 1e9), ('MB', 1e6), ('kB', 1e3)):
        if count >= scale:
            return f'{count / scale:.3g} {unit}'
    return f'{count} bytes'


def remove_internal_nodes(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.remove_internal_nodes`: the nodes inside a picked geometry's element groups,
    or inside the element groups picked, dropped and their solids replaced by their outer
    faces, and a shape set picked with them cut to the nodes kept. Only what is picked is
    reduced. Shown first: how many nodes go and stay, the set's DOFs, the file size saved,
    and the surface drawn; with `keep`, the surface and the set added
    (`Project.remove_internal_nodes`)."""
    name = params['geometry']
    shapes = params['shapes'] or None
    # the groups picked in the tree, every group when the geometry is picked whole
    groups = _groups(project[name], params['groups']) if params['groups'].strip() else None
    # the modes picked under the set, every one when it is picked whole
    modes = (None if shapes is None
             else parse_optional_picks(params['modes'], project[shapes].num_shapes, 'mode'))
    if params['keep']:
        with core_refusals():
            done = project.remove_internal_nodes(name, shapes, modes, groups)
        return [_geometry_view(done['geometry'], project[done['geometry']])]
    with core_refusals():
        made, cut, report = project.surface_of(name, shapes, modes, groups)
    rows = [v.row('Nodes', float(report['nodes']), '', 'info'),
            v.row('Kept', float(report['kept']), '', 'info'),
            v.row('Removed', float(report['removed']), '', 'info')]
    if report['held']:
        rows.append(v.row('Kept inside, where data is measured', float(report['held']), '',
                          'info'))
    rows += [v.row('Solid elements replaced', float(report['solids']), '', 'info'),
             v.row('Faces made', float(report['faces']), '', 'info')]
    if shapes is not None:
        before, after = report['dofs']
        rows.append(v.row(f'{shapes} DOFs', f'{before:,} to {after:,}', None, 'info'))
        if cut.num_shapes < project[shapes].num_shapes:
            rows.append(v.row(f'{shapes} modes', f'{cut.num_shapes} of '
                              f'{project[shapes].num_shapes}, as picked', None, 'info'))
    what = 'geometry and set' if shapes is not None else 'geometry'
    surface = 'surface and set' if shapes is not None else 'surface'
    saved = report['bytes'] - report['surface_bytes']
    rows += [v.row(f'File size, {what}', _size(report['bytes']), None, 'info'),
             v.row(f'File size, {surface}', _size(report['surface_bytes']), None, 'info'),
             v.row('Saved once the full model is deleted', _size(max(saved, 0)), None, 'info')]
    return [v.reading(f'Remove Internal Nodes of {name}', rows),
            _geometry_view(f'Surface of {name}', made)]


def _kept(params: dict[str, Any]) -> bool:
    return params['keep']


OPERATIONS = (
    Operation(
        id='project.view_geometry', title='View Geometry', workspace='geometry', everywhere=True, summary='A geometry on its own: its nodes and elements.',
        params=(GEOMETRY,), outputs=('shape3d',), run=view_geometry),
    Operation(
        id='project.group_properties', title='Set Element Group Properties',
        workspace='geometry',
        summary='What element groups are made of, for Solve Modes: a library '
                'material or a custom one, and for plates a thickness. Every group '
                'when none are named, or "1, 3".',
        params=(GEOMETRY, GROUPS, MATERIAL, MATERIAL_NAME, MODULUS, POISSON, DENSITY,
                THICKNESS), outputs=('reading',),
        run=group_properties, edits=True),
    Operation(
        id='project.merge_coincident_nodes', title='Merge Coincident Nodes',
        workspace='geometry',
        summary='Every place nodes coincide marked, for leaving some out, then each one '
                'left in merged into one node; tolerance 0 for the core\'s own.',
        params=(GEOMETRY, GROUPS, TOLERANCE, LEFT_OUT, TOGGLE, MERGE_KEEP),
        outputs=('reading', 'shape3d'),
        run=merge_coincident_nodes, edits=True, edits_when=_kept, commits='keep'),
    Operation(
        id='project.remove_internal_nodes', title='Remove Internal Nodes', workspace='geometry',
        summary='The nodes inside each element group of the picked geometry, or of the '
                'element groups picked, dropped and their solids replaced by their outer '
                'faces, and a shape set picked with them cut to the nodes kept, as new '
                'objects, to make a large model\'s file smaller.',
        params=(SOLIDS, GROUPS, SURFACE_SHAPES, SURFACE_MODES, SURFACE_KEEP),
        outputs=('reading', 'shape3d'), run=remove_internal_nodes,
        edits=True, edits_when=_kept, commits='keep', opens_previewed=True),
    Operation(
        id='project.element_groups', title='Show Element Groups', workspace='geometry',
        summary='A geometry\'s element groups: each one\'s name, what its elements are, '
                'how many, and what it is made of.',
        params=(GEOMETRY,), outputs=('table',), run=element_groups),
    Operation(
        id='project.merge_element_groups', title='Merge Element Groups', workspace='geometry',
        summary='Two or more element groups merged into the first named, which keeps its '
                'name and properties, such as "1, 3".',
        params=(GEOMETRY, GROUPS_TO_MERGE), outputs=('table',), run=merge_element_groups,
        edits=True),
    Operation(
        id='project.delete_element_groups', title='Delete Element Groups', workspace='geometry',
        summary='Element groups deleted with their elements and the nodes only they used, '
                'keeping nodes where the project has data.',
        params=(GEOMETRY, GROUPS_TO_MERGE), outputs=('table',), run=delete_element_groups,
        edits=True),
    Operation(
        id='project.tie_elements', title='Tie', workspace='geometry',
        summary='A patch of elements tied rigidly to the part under it, each node to the '
                'nearest node of an element group or a second patch.',
        params=(GEOMETRY, ELEMENTS, TIE_TO, TIE_SECOND, TIE_SIDE, TIE_ADD, TIE_DROP, TIE_KEEP),
        outputs=('reading', 'shape3d'), run=tie_elements,
        edits=True, edits_when=_kept, commits='keep'),
    Operation(
        id='project.align_meshes', title='Align Meshes', workspace='geometry',
        summary='Where parts meshed apart meet, every move of a coarser node onto a finer '
                'one marked, for leaving some out, then each one left in made; reach 0 for '
                'half the coarsest spacing.',
        params=(GEOMETRY, GROUPS, REACH, LEFT_OUT, TOGGLE, ALIGN_KEEP),
        outputs=('reading', 'shape3d'), run=align_meshes,
        edits=True, edits_when=_kept, commits='keep'),
)
