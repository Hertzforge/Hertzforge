"""What a text field can be picked from: the DOFs of the object a form is about, and the records of
the shocks marked on it. A form that asks for a name the project holds lists it."""

from __future__ import annotations

import dataclasses
from typing import Any

from hertzforge.core.data import TimeHistory
from hertzforge.core.shock_environment import at_dof

from .descriptors import Operation, Param

#: {field: (the list it is of, whether it holds several)}
_LISTED = {'dof': ('dofs', False), 'dofs': ('dofs', True), 'reject': ('shock_records', True),
           'restore': ('shock_records', True), 'salvage': ('shock_records', True)}


def with_lists(operation: Operation) -> Operation:
    """The operation with each field of `_LISTED` that has no list yet picked from the first object
    its form names."""
    of = next((each.name for each in operation.params if each.options_from), None)

    def listed(param: Param) -> Param:
        key, several = _LISTED.get(param.name, ('', False))
        if not key or of is None or param.type != 'string' or param.picks or param.offers:
            return param
        return dataclasses.replace(param, **{'offers' if several else 'picks': f'{of}.{key}'})

    return dataclasses.replace(operation, params=tuple(map(listed, operation.params)))


def lists_of(name: str, obj: Any) -> dict[str, list[str]]:
    """The lists of an object by key: its `dofs`, each once, and the `shock_records` marked on it as
    a step names them."""
    held = getattr(obj, 'response_dof', None)
    if held is None:
        return {}
    out = {'dofs': list(dict.fromkeys(filter(None, map(str, held))))}
    windows = getattr(obj, 'shocks', None) if isinstance(obj, TimeHistory) else None
    if windows:
        read = list(dict.fromkeys(str(dof) for dof, dim in zip(
            held, obj.ordinate_dim, strict=True) if dim == 'acceleration'))
        out['shock_records'] = [at_dof(f'{name} event {k}', dof) for k in range(1, len(windows) + 1)
                                for dof in read]
    return out
