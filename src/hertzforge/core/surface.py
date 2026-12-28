"""A model's surface: the nodes inside its element groups dropped (Remove Internal Nodes).

A finite element model of solids holds most of its nodes inside its
parts, where no sensor goes and no test reads a shape. `surface` makes a
geometry of the nodes on the outside of each element group and of the
faces that draw it: every node of a plate, a beam or a point element, the
nodes of the solid faces no second solid in the same element group shares,
and the nodes no element uses. Two groups that meet keep the nodes of the
face they share, since that face is on the outside of each. Each group's
solids are replaced by those outer faces, in the same group: a
four-node triangle or quadrilateral for a linear solid's face, and a six-
or eight-node one, with the face's midside nodes, for a quadratic solid's.

A quadratic solid's midside nodes are matched to its edges by where they
sit, each to the edge whose midpoint is nearest, so the node order a file
used does not matter. A solid whose midside nodes do not match its edges
one to one, and a solid with nodes on its faces or inside it (a 27-node
brick), keeps every node of it that touches the outside, and its outer
faces are drawn by their corners.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import numpy as np

from .geometry import ELEMENT_TYPES, Geometry, solid_faces

#: the face elements made, by corner count: plane triangles and quadrilaterals,
#: the codes Mesh Solids as Shells writes (`shells`) and their quadratic forms
LINEAR = {3: 41, 4: 44}
QUADRATIC = {3: 42, 4: 45}

#: a solid's corner count by its node count; its corners come first
_CORNERS = {4: 4, 10: 4, 5: 5, 13: 5, 6: 6, 15: 6, 24: 6, 8: 8, 20: 8, 27: 8, 32: 8}
#: node counts whose nodes after the corners are one on each edge
_ONE_PER_EDGE = frozenset({10, 13, 15, 20})
#: elements matched to their edges at a time: a brick's 12 midside nodes against its 12
#: edge midpoints is 144 distances each, so a model of a million is done in pieces
_BATCH = 20_000


def _edges(count: int) -> np.ndarray:
    """A solid's edges, as pairs of corner positions, lower first."""
    edges = {tuple(sorted((face[i], face[(i + 1) % len(face)])))
             for face in solid_faces(count) for i in range(len(face))}
    return np.asarray(sorted(edges), dtype=np.int64)


def _edge_nodes(geometry: Geometry, conn: np.ndarray, count: int
                ) -> tuple[np.ndarray, np.ndarray]:
    """Each solid's midside node on each of its edges (`_edges` order), and whether its
    midside nodes match its edges one to one."""
    corners = _CORNERS[count]
    edges = _edges(count)
    out = np.zeros((len(conn), len(edges)), dtype=np.int64)
    matched = np.zeros(len(conn), dtype=bool)
    for start in range(0, len(conn), _BATCH):
        piece = conn[start:start + _BATCH]
        xyz = geometry.node_xyz[geometry.node_index(piece.ravel())].reshape(
            len(piece), count, 3)
        middle = 0.5 * (xyz[:, edges[:, 0]] + xyz[:, edges[:, 1]])
        gaps = np.linalg.norm(xyz[:, corners:, None, :] - middle[:, None, :, :], axis=-1)
        nearest = gaps.argmin(axis=2)
        matched[start:start + _BATCH] = (np.sort(nearest, axis=1)
                                         == np.arange(len(edges))).all(axis=1)
        placed = np.zeros((len(piece), len(edges)), dtype=np.int64)
        np.put_along_axis(placed, nearest, piece[:, corners:], axis=1)
        out[start:start + _BATCH] = placed
    return out, matched


def surface(geometry: Geometry, keep: Iterable[int] = (),
            groups: Iterable[int] | None = None) -> tuple[Geometry, dict[str, Any]]:
    """The geometry with the nodes inside its element groups dropped, and its
    solids replaced by their outer faces.

    A node stays if it is on the outside of any element group it belongs
    to: every node of a plate, a beam or a point element, the nodes of the
    solid faces no second solid in the same group shares, and a node no
    element uses. Nodes in `keep` stay wherever they are, as nodes no
    element uses when they were inside. The faces go into their solid's
    element group (a group of wedges or pyramids, whose faces are both
    triangles and quadrilaterals, is split by family as any geometry is),
    numbered after the highest element id. A group that held solids loses
    its properties, since a skin of plates is not the model those
    properties describe, and the mated surfaces go with the solids they
    joined. With `groups`, only the solids of those groups are replaced:
    every other element stays as it is, with all of its nodes. Coordinate
    systems, the parts' solids and the view are kept. The geometry given
    is not changed.

    Parameters
    ----------
    geometry : Geometry
        The model.
    keep : iterable of int, optional
        Nodes kept wherever they are, such as the nodes data is measured
        at. Ids the geometry does not have are ignored.
    groups : iterable of int, optional
        The element groups whose solids are replaced. Every group when
        omitted.

    Returns
    -------
    (Geometry, dict)
        The surface, and what was done: 'nodes' (how many the geometry
        had), 'kept', 'removed', 'held' (nodes inside kept for `keep`),
        'solids' (the solid elements replaced) and 'faces' (the face
        elements made).
    """
    codes = np.asarray(geometry.elem_type, dtype=np.int64)
    solid_codes = [c for c in np.unique(codes) if ELEMENT_TYPES[int(c)][2] == 'volume']
    volume = np.isin(codes, solid_codes)
    if groups is not None:
        volume &= np.isin(np.asarray(geometry.elem_group, dtype=np.int64),
                          np.asarray(list(groups), dtype=np.int64))
    solid_rows = np.flatnonzero(volume)
    other_rows = np.flatnonzero(~volume)
    used = (np.unique(np.concatenate([geometry.elem_conn[r] for r in range(len(codes))]))
            if len(codes) else np.zeros(0, dtype=np.int64))
    outside: set[int] = set(np.setdiff1d(geometry.node_id, used).tolist())
    if len(other_rows):
        outside.update(np.concatenate([geometry.elem_conn[r] for r in other_rows]).tolist())

    # every solid face as (group, its corners sorted, -1 for a triangle's fourth), with
    # where it came from: a face that comes once in its group is on the outside
    by_count: dict[int, np.ndarray] = {}
    for row in solid_rows.tolist():
        by_count.setdefault(len(geometry.elem_conn[row]), []).append(row)
    keys, origin = [], []
    for count, rows in by_count.items():
        rows = np.asarray(rows, dtype=np.int64)
        by_count[count] = rows
        conn = np.stack([geometry.elem_conn[r] for r in rows]).astype(np.int64)
        groups = np.asarray(geometry.elem_group, dtype=np.int64)[rows]
        for k, face in enumerate(solid_faces(count)):
            corners = np.sort(conn[:, list(face)], axis=1)
            if corners.shape[1] == 3:
                corners = np.column_stack([corners, np.full(len(rows), -1)])
            keys.append(np.column_stack([groups, corners]))
            origin.append(np.column_stack([rows, np.full(len(rows), k)]))
    faces: list[tuple[int, int, list[int], int, int]] = []
    if keys:
        keys = np.concatenate(keys)
        origin = np.concatenate(origin)
        _unique, inverse, counts = np.unique(keys, axis=0, return_inverse=True,
                                             return_counts=True)
        once = counts[inverse.ravel()] == 1
        outer_rows = origin[once]
        lengths = np.asarray([len(c) for c in geometry.elem_conn], dtype=np.int64)
        for count in by_count:
            faces.extend(_outer_faces(geometry, count, outer_rows, lengths, outside))
    # the faces in the order of the solids they came from, each solid's in its own order
    faces.sort(key=lambda face: (face[0], face[1]))
    wanted = {int(n) for n in keep} & set(geometry.node_id.tolist())
    held = wanted - outside
    kept_ids = outside | wanted
    mask = np.isin(geometry.node_id, list(kept_ids))

    first = int(geometry.elem_id.max()) + 1 if len(geometry.elem_id) else 1
    conn = [np.asarray(geometry.elem_conn[r], dtype=np.int64) for r in other_rows]
    conn += [np.asarray(face[2], dtype=np.int64) for face in faces]
    elem_id = np.concatenate([geometry.elem_id[other_rows],
                              np.arange(first, first + len(faces))]).astype(np.int64)
    elem_type = np.concatenate([codes[other_rows], [face[3] for face in faces]])
    elem_color = np.concatenate([geometry.elem_color[other_rows],
                                 geometry.elem_color[[face[0] for face in faces]]])
    elem_group = np.concatenate([geometry.elem_group[other_rows],
                                 [face[4] for face in faces]])
    replaced = {int(g) for g in np.asarray(geometry.elem_group)[solid_rows]}
    properties = {group: value for group, value in geometry.group_properties.items()
                  if int(group) not in replaced}
    out = Geometry(
        node_id=geometry.node_id[mask], node_xyz=geometry.node_xyz[mask],
        node_def_cs=geometry.node_def_cs[mask], node_disp_cs=geometry.node_disp_cs[mask],
        node_color=geometry.node_color[mask], cs_id=geometry.cs_id,
        cs_name=geometry.cs_name, cs_type=geometry.cs_type, cs_matrix=geometry.cs_matrix,
        elem_id=elem_id, elem_type=elem_type.astype(np.int64),
        elem_color=elem_color.astype(np.int64), elem_conn=conn,
        elem_group=elem_group.astype(np.int64), group_id=geometry.group_id,
        group_name=geometry.group_name, length_unit=geometry.length_unit,
        group_properties=properties, from_deck=geometry.from_deck,
        mass_unit=geometry.mass_unit)
    from copy import deepcopy

    for name in ('mass_properties', 'view', 'solids', 'sensor_choices', 'group_solids',
                 'group_family', 'inferred'):
        setattr(out, name, deepcopy(getattr(geometry, name)))
    out.blank_xyz = {node: geometry.blank_xyz[node] for node in
                     geometry.without_position(out.node_id)}
    # a mate joins faces of solids: it goes with them, and stays where none of its groups
    # was replaced
    out.mates = [deepcopy(m) for m in geometry.mates
                 if not {int(g) for g in m.groups} & replaced]
    kept = int(mask.sum())
    return out, {'nodes': int(geometry.num_nodes), 'kept': kept,
                 'removed': int(geometry.num_nodes) - kept, 'held': len(held),
                 'solids': len(solid_rows), 'faces': len(faces)}


def stored_bytes(obj: Any) -> int:
    """About how many bytes a geometry or a shape set takes in a `.hforge`
    file saved without compression: its node, element and shape arrays,
    and its DOF names, each a variable-length string HDF5 keeps on a heap
    of its own (about 32 bytes beside the text). The rest of an object,
    its names and settings, is a few kilobytes whatever its size.

    Parameters
    ----------
    obj : Geometry or ShapeSet

    Returns
    -------
    int
    """
    if isinstance(obj, Geometry):
        arrays = (obj.node_id, obj.node_xyz, obj.node_def_cs, obj.node_disp_cs,
                  obj.node_color, obj.elem_id, obj.elem_type, obj.elem_color, obj.elem_group)
        conn = sum(len(c) for c in obj.elem_conn) + len(obj.elem_conn) + 1
        return int(sum(np.asarray(a).nbytes for a in arrays) + 8 * conn)
    strings = sum(len(dof) + 32 for dof in obj.coordinate)
    return int(np.asarray(obj.shape_matrix).nbytes + strings)


def _outer_faces(geometry: Geometry, count: int, outer_rows: np.ndarray,
                 lengths: np.ndarray, outside: set[int]) -> list[tuple[int, int, list[int], int, int]]:
    """The outer faces of the solids with `count` nodes, as (row, face, nodes, code,
    group), the nodes they keep added to `outside`."""
    faces_of = solid_faces(count)
    mine = outer_rows[lengths[outer_rows[:, 0]] == count]
    if not len(mine):
        return []
    rows = np.unique(mine[:, 0])
    conn = np.stack([geometry.elem_conn[r] for r in rows]).astype(np.int64)
    at = {int(r): k for k, r in enumerate(rows)}
    corners = _CORNERS.get(count, count)
    edge_nodes = matched = None
    if count in _ONE_PER_EDGE:
        edge_nodes, matched = _edge_nodes(geometry, conn, count)
        edge_at = {tuple(e): k for k, e in enumerate(_edges(count).tolist())}
    elif count > corners:
        matched = np.zeros(len(rows), dtype=bool)
    if matched is not None:
        # a solid whose nodes past its corners cannot be put on its edges keeps all of them
        outside.update(conn[~matched].ravel().tolist())
    found = []
    for row, k in mine.tolist():
        i = at[row]
        face = faces_of[k]
        nodes = [int(conn[i, p]) for p in face]
        code = LINEAR[len(face)]
        if edge_nodes is not None and matched[i]:
            nodes += [int(edge_nodes[i, edge_at[tuple(sorted((a, b)))]])
                      for a, b in zip(face, (*face[1:], face[0]))]
            code = QUADRATIC[len(face)]
        outside.update(nodes)
        found.append((row, k, nodes, code, int(geometry.elem_group[row])))
    return found
