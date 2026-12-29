"""A geometry's entities, grouped the way the project tree lists them.

`geometry.nodes`, `.coordinate_systems`, `.elements` and `.groups` each
return a view: the same rows that can be expanded in the tree, available
to a script under the same names. A view reads the geometry's own arrays
and is never a copy of them, so writing through a row writes into the
geometry:

    geometry.nodes[0].xyz = [0.0, 0.1, 0.0]     # moves the node
    geometry.nodes.xyz[:, 2] += 0.5             # and so does this
    geometry.nodes.ids[0] = 7                   # renumbers it, as a row does

A column has its plural name on the view and its singular name on a
row: `nodes.ids` is every id, and `nodes[3].id` is one. Adding and
deleting are passed to the geometry's own methods, which keep ids unique
and make sure elements only refer to nodes that exist. All four kinds of
entity are deleted by id.

A value written through a row is converted to its column's type: an
element's nodes to an array of ids, a name to text. An id written
through a row renumbers the entity as the geometry's own methods do
(`Geometry.renumber_node` and the like), so what refers to it follows,
and an id another entity of the kind already has is refused. A write
into a view's id column, or into a column the geometry keeps as a list
(an element's nodes, a name), goes through the same rules, row by row.
"""

from __future__ import annotations

from collections import UserList
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

import numpy as np

from .validate import Ids

if TYPE_CHECKING:                                    # pragma: no cover
    from .geometry import Geometry

# (plural on the view, singular on a row, what the geometry stores it as)
Column = tuple[str, str, str]

COLUMNS: dict[str, tuple[Column, ...]] = {
    'nodes': (
        ('ids', 'id', 'node_id'),
        ('xyz', 'xyz', 'node_xyz'),
        ('colors', 'color', 'node_color'),
        ('placement_systems', 'placement_system', 'node_def_cs'),
        ('displacement_systems', 'displacement_system', 'node_disp_cs'),
    ),
    'coordinate_systems': (
        ('ids', 'id', 'cs_id'),
        ('names', 'name', 'cs_name'),
        ('types', 'type', 'cs_type'),
        ('matrices', 'matrix', 'cs_matrix'),
    ),
    'elements': (
        ('ids', 'id', 'elem_id'),
        ('types', 'type', 'elem_type'),
        ('colors', 'color', 'elem_color'),
        ('groups', 'group', 'elem_group'),
        ('nodes', 'nodes', 'elem_conn'),
    ),
    # An element group is a *grouping* of elements rather than a thing in space: it
    # has an id and a name and nothing else, and what it holds is read off
    # the elements that name it (`elements_in`). Listing it beside the
    # other three is what the file says — exodus writes a mesh as element blocks —
    # and it is the only one of the four nothing is drawn for.
    'groups': (
        ('ids', 'id', 'group_id'),
        ('names', 'name', 'group_name'),
    ),
}

# what the geometry calls adding and deleting one of these
VERBS: dict[str, tuple[str, str]] = {
    'nodes': ('add_node', 'delete_nodes'),
    'coordinate_systems': ('add_coordinate_system',
                           'delete_coordinate_systems'),
    'elements': ('add_element', 'delete_elements'),
    'groups': ('add_group', 'delete_groups'),
}

# what the geometry calls giving one of these a new id; an element has no
# references to follow, so its id is only checked against the others
RENUMBER: dict[str, str] = {
    'nodes': 'renumber_node',
    'coordinate_systems': 'renumber_coordinate_system',
    'groups': 'renumber_group',
}

LABELS: dict[str, str] = {
    'nodes': 'node',
    'coordinate_systems': 'coordinate system',
    'elements': 'element',
    'groups': 'element group',
}


class EntityRow:
    """One node, coordinate system, element or element group of a geometry.

    A row holds a row number, not the values, so it always reads and
    writes the geometry as it is now. If rows before it are deleted, it
    describes whatever entity moved into its position, so copy the values
    needed instead of keeping the row.
    """

    __slots__ = ('_row', '_view')

    def __init__(self, view: EntityView, row: int) -> None:
        object.__setattr__(self, '_view', view)
        object.__setattr__(self, '_row', row)

    @property
    def row(self) -> int:
        """The index of this entity in the geometry's arrays."""
        return self._row

    def __getattr__(self, name: str) -> Any:
        attr = self._view._by_singular.get(name)
        if attr is None:
            raise AttributeError(
                f'{LABELS[self._view.kind]} has no {name!r}; it has '
                + ', '.join(repr(single) for _p, single, _a
                            in COLUMNS[self._view.kind]))
        return getattr(self._view.geometry, attr)[self._row]

    def __setattr__(self, name: str, value: Any) -> None:
        kind = self._view.kind
        attr = self._view._by_singular.get(name)
        if attr is None:
            raise AttributeError(f'cannot set {name!r} on a {LABELS[kind]}')
        geometry = self._view.geometry
        if name == 'id':
            if kind in RENUMBER:
                getattr(geometry, RENUMBER[kind])(self._row, value)
                return
            value = int(value)
            clash = np.flatnonzero(geometry.elem_id == value)
            if len(clash) and clash[0] != self._row:
                raise ValueError(f'element {value} already exists')
        column = getattr(geometry, attr)
        if attr == 'elem_conn':
            # as `Geometry.add_element` stores them: the rest of the
            # geometry reads a row's nodes as an integer array
            value = np.asarray([int(n) for n in value], dtype=np.int64)
        elif isinstance(column, list):
            value = str(value)
        column[self._row] = value
        if attr == 'node_xyz':
            geometry.blank_xyz.pop(int(geometry.node_id[self._row]), None)

    def __repr__(self) -> str:
        parts = []
        for _plural, single, _attr in COLUMNS[self._view.kind]:
            if single == 'matrix':                 # 4x3, not worth printing
                continue
            value = getattr(self, single)
            if hasattr(value, 'tolist'):
                value = value.tolist()
            parts.append(f'{single}={value!r}')
        return f'<{LABELS[self._view.kind]} {", ".join(parts)}>'


class _IdColumn(np.ndarray):
    """A view's id column: the geometry's own array to read, with a write
    into it made row by row through `EntityRow`, so it renumbers and
    refuses a taken id as a row does. What is taken out of it (a slice,
    a sum) is a plain array of its own."""

    _view: EntityView | None = None

    def __array_finalize__(self, obj: Any) -> None:
        self._view = None

    def __getitem__(self, key: Any) -> Any:
        found = np.asarray(self)[key]
        return found.copy() if isinstance(found, np.ndarray) else found

    def __setitem__(self, key: Any, value: Any) -> None:
        if self._view is None:
            super().__setitem__(key, value)
            return
        rows = np.arange(len(self))[key]
        values = np.broadcast_to(np.asarray(value), np.shape(rows))
        for row, item in zip(np.atleast_1d(rows).tolist(), np.atleast_1d(values).tolist(),
                             strict=True):
            self._view[row].id = item


class _ListColumn(UserList):
    """A column the geometry keeps as a list (an element's nodes, a
    name): read, compared and copied as the geometry's own list is
    (`data` is that list), and written row by row through `EntityRow`,
    so each value takes its column's type. Its length is the geometry's
    to change: adding and deleting go through the view."""

    def __init__(self, view: EntityView, attr: str, single: str) -> None:
        self._view, self._attr, self._single = view, attr, single

    @property
    def data(self) -> list:
        return getattr(self._view.geometry, self._attr)

    # what is made from the column is a plain list of its own
    def __getitem__(self, key: Any) -> Any:
        return self.data[key]

    def __add__(self, other: Any) -> list:
        return self.data + list(other)

    def __radd__(self, other: Any) -> list:
        return list(other) + self.data

    def __mul__(self, count: int) -> list:
        return self.data * count

    __rmul__ = __mul__

    def copy(self) -> list:
        return list(self.data)

    def __setitem__(self, key: Any, value: Any) -> None:
        if isinstance(key, slice):
            rows = range(*key.indices(len(self)))
            values = list(value)
            if len(values) != len(rows):
                raise ValueError(f'{len(values)} values for {len(rows)} '
                                 f'{self._view.kind}; add and delete through the view')
            for row, item in zip(rows, values, strict=True):
                setattr(self._view[row], self._single, item)
            return
        setattr(self._view[key], self._single, value)

    def _resized(self, *_args: Any, **_kwargs: Any) -> Any:
        raise TypeError(f'a column of {self._view.kind} is not changed in length or '
                        'order; add and delete through the view, write through a row')

    __delitem__ = __iadd__ = __imul__ = append = insert = pop = remove = clear = _resized
    reverse = sort = extend = _resized


class EntityView:
    """One of a geometry's four kinds of entity, as rows and columns.

    Returned by `geometry.nodes`, `geometry.coordinate_systems`,
    `geometry.elements` and `geometry.groups`. Iterating gives one
    `EntityRow` per entity. A column is read by its plural name and is the
    geometry's own array, so slicing and assigning into it edit the
    geometry in place. The id column and the columns the geometry keeps
    as lists (an element's nodes, a name) read the geometry's own values
    but take a write row by row, by a row's rules.
    """

    def __init__(self, geometry: Geometry, kind: str) -> None:
        self.geometry: Geometry = geometry
        self.kind: str = kind
        self._by_plural = {plural: attr
                           for plural, _single, attr in COLUMNS[kind]}
        self._by_singular = {single: attr
                             for _plural, single, attr in COLUMNS[kind]}
        self._singular_of = {attr: single
                             for _plural, single, attr in COLUMNS[kind]}

    def __len__(self) -> int:
        first = COLUMNS[self.kind][0][2]
        return len(getattr(self.geometry, first))

    def __iter__(self) -> Iterator[EntityRow]:
        return (EntityRow(self, row) for row in range(len(self)))

    def __getitem__(self,
                    index: int | slice) -> EntityRow | list[EntityRow]:
        if isinstance(index, slice):
            return [EntityRow(self, row)
                    for row in range(*index.indices(len(self)))]
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(
                f'{self.kind}[{index}]: there are {len(self)}')
        return EntityRow(self, index)

    def __getattr__(self, name: str) -> Any:
        # __getattr__ runs only when normal lookup fails, so the real
        # attributes set in __init__ never come through here
        attr = self._by_plural.get(name)
        if attr is None:
            raise AttributeError(
                f'{self.kind} has no column {name!r}; it has '
                + ', '.join(repr(plural) for plural, _s, _a
                            in COLUMNS[self.kind]))
        column = getattr(self.geometry, attr)
        single = self._singular_of[attr]
        if single == 'id':
            guarded = column.view(_IdColumn)
            guarded._view = self
            return guarded
        if isinstance(column, list):
            return _ListColumn(self, attr, single)
        return column

    @property
    def columns(self) -> tuple[str, ...]:
        """The plural names of this view's columns, in table order."""
        return tuple(plural for plural, _s, _a in COLUMNS[self.kind])

    def add(self, *args: Any, **kwargs: Any) -> int:
        """Add one entity through the geometry's own method.

        The arguments and the return value are those of
        `Geometry.add_node`, `add_coordinate_system`, `add_element` or
        `add_group`: the new id, except for an element, which returns its
        row index. Those methods keep ids unique and check that an
        element's nodes exist.
        """
        return getattr(self.geometry, VERBS[self.kind][0])(*args, **kwargs)

    def delete(self, ids: Ids) -> None:
        """Delete entities by id, through the geometry's own method.

        Ids that are not present are ignored, so deleting twice is not
        an error.
        """
        getattr(self.geometry, VERBS[self.kind][1])(ids)

    def __repr__(self) -> str:
        count = len(self)
        label = LABELS[self.kind]
        return f'<{count} {label}{"s" * (count != 1)}>'
