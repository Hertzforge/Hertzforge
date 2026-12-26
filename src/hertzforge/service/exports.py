"""What goes out of a project: nothing that rests on what its derivation has made again.

A file, a page, a drive or a test's setup made from such an object would be taken for what the
derivation gives now, and nothing outside the project says that it is not. So every way out asks
here first (`tests/service/test_specify_stale_products.py` walks them): an operation that writes
a file asks for each object it names, whatever it writes. The project itself, saved or dragged
out whole, takes its derivations with it, which say what is stale."""

from __future__ import annotations

import dataclasses
import functools
from collections.abc import Iterable, Mapping
from typing import Any

from hertzforge.core import derivation, made_from
from hertzforge.core.brought_in import refuse_waiting
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.environment import Environment
from hertzforge.core.report import Report
from hertzforge.core.test_series import TestSeries

from . import views as v
from .descriptors import Operation
from .protocol import core_refusals

#: the kinds an operation is taken to use as a specification
SPECIFICATIONS = frozenset({'specification', 'shock_specification', 'transient_specification',
                            'sine_sweep_specification'})
#: the operations that can take a specification and neither read its levels nor make anything of it,
#: each with what they do with it. Every other one says when it is stale (`saying_stale`)
MADE_NOTHING_OF = {
    'project.dof_arrows': 'draws the directions of its channels',
    'project.link': 'links two objects', 'project.unlink': 'takes a link off',
    'project.set_basis': 'names the basis its channels are in',
    'project.place': 'puts it in a group', 'project.set_role': 'names what it is for',
    'project.name_object_group': 'names a group',
    'project.same_channels': 'names channels',
}


def named_in(project: Mapping[str, Any], params: Mapping[str, Any]) -> list[str]:
    """The objects a request names, a line each where a value names several. A space beside a name
    is no part of it, as an operation reads one (`str.strip`)."""
    return list(dict.fromkeys(
        name for value in params.values() if isinstance(value, str)
        for line in (value, *value.split('\n')) for name in (line, line.strip())
        if name in project))


def refuse_stale(project: Mapping[str, Any], names: Iterable[str]) -> None:
    """`made_from.refuse_stale_use` as the service refuses."""
    with core_refusals():
        made_from.refuse_stale_use(project, names)


def refuse_stale_report(project: Any, name: str) -> None:
    """`made_from.refuse_stale_report`. A report an agent brought in says nothing outside the
    project of what a person did in it until a person confirms that."""
    with core_refusals():
        refuse_waiting(name, project[name])
        made_from.refuse_stale_report(project, name)


def saying_stale(operation: Operation) -> Operation:
    """An operation that takes a specification, which says in its answer when that one is stale: it
    may be looked at and worked with, and what is made of it is no more to be used than it is
    (`derivation.stale_in`, which follows what the project keeps of where each was made from). One
    that writes a file refuses it instead (`refuse_stale`)."""
    takes = any(param.verb or SPECIFICATIONS & set(param.kinds) for param in operation.params)
    if not takes or operation.id in MADE_NOTHING_OF:
        return operation
    run = operation.run

    @functools.wraps(run)
    def said_run(project: Any, params: Any, *args: Any, **kwargs: Any) -> Any:
        said = [f'{name} is stale, and so is what is made or read from it here: {each}'
                for name in named_in(project, params) if _is_specification(project, name)
                for each in derivation.stale_in(project, name)]      # before it changes any
        views = run(project, params, *args, **kwargs)
        return [*views, v.reading('Stale Specification', v.notes(said, 'warn'))] if said else views

    said_run.says_stale = True                  # type: ignore[attr-defined]
    return dataclasses.replace(operation, run=said_run, outputs=tuple(
        dict.fromkeys((*operation.outputs, 'reading'))))


def keeping_origins(operation: Operation) -> Operation:
    """An operation that takes objects, after which the project knows what each object it added,
    wrote over or changed was made from (`core.made_from`), named derivation or not: every product
    of a derivation that the objects it took were made from. So what is made of a stale one is
    stale, through any number of steps and whatever is edited in between."""
    if not any(param.kinds or param.verb for param in operation.params):
        return operation
    run = operation.run

    @functools.wraps(run)
    def kept_run(project: Any, params: Any, *args: Any, **kwargs: Any) -> Any:
        taken = named_in(project, params)
        links = {name: made_from.origins(project, name) for name in taken}
        if not any(links.values()):
            return run(project, params, *args, **kwargs)
        before = dict(project)
        with made_from.changes_told() as changed:
            views = run(project, params, *args, **kwargs)
        for name, obj in project.items():
            added = before.get(name) is not obj
            if (added or name in changed) and not isinstance(
                    obj, (DerivationRecord, Environment, Report, TestSeries)):
                made_from.keep(project, name, (each for held in links.values() for each in held),
                               beside=not added or name in taken)
        return views

    return dataclasses.replace(operation, run=kept_run)


def _is_specification(project: Any, name: str) -> bool:
    """Whether it is one, or was made from another object, as a signal generated from one is."""
    from .projects import kind_of

    return kind_of(project[name]) in SPECIFICATIONS or name in getattr(
        project, 'provenance', {}) or name in getattr(project, 'made_from', {})
