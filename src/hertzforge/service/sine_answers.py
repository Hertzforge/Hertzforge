"""What an earlier step of a derivation was told, taken for the fields a swept sine form leaves as
they open, each marked as carried and with who chose it.

A step done again, a stage Run All Stages goes past and a revision that starts from the one before
need not be told the same thing twice. Only a value a step recorded is carried. A margin and a notch
are an answer as a whole, with its reason: neither is taken when any of it is given, nor for a
profile that already has one."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from hertzforge.core.derivation import DerivationRecord, being_replayed

from . import typed_units
from . import views as v
from .descriptors import REQUIRED, Param

LIMIT_OP, SHAPE_OP = 'project.limit_sines', 'project.shape_sine'
MARGIN_OP, NOTCH_OP = 'project.margin_sine', 'project.notch_sine'
SWEEP_OP, TRACK_OP = 'project.sweep_sine', 'project.track_sweep'
#: the operations whose answers go together or not at all, by the verb of the recipe that says a
#: profile has one
WHOLE = {MARGIN_OP: 'margin_sine', NOTCH_OP: 'notch_sine'}


@dataclass
class Carried:
    """What was taken from an earlier step: who chose each value, each in words, and where."""

    chosen: dict[str, Any] = field(default_factory=dict)
    said: list[tuple[str, str]] = field(default_factory=list)
    where: str = ''

    def note(self) -> str:
        """What was taken and from where, as a sentence of a step's note; '' for nothing."""
        return '' if not self.said else f'Carried from {self.where}: ' + ', '.join(
            f'{label.lower()} {value}' for label, value in self.said) + '.'

    def views(self) -> list[dict[str, Any]]:
        """The same as a reading beside a result; none for nothing."""
        return [] if not self.said else [v.reading(f'Carried from {self.where}', [
            v.row(label, value, None, 'info') for label, value in self.said])]


def _records(project: Any, name: str) -> list[tuple[str, DerivationRecord]]:
    """The derivation, and the issued one it is the next revision of when that is in the project."""
    record = project[name]
    before = record.supersedes
    return [('', record), *((f' of revision {each.revision}', each) for each in project.values()
                            if before and isinstance(each, DerivationRecord) and each is not record
                            and each.frozen and each.revision == before['revision']
                            and (each.specification or {}).get('name') == before['specification'])]


def told(project: Any, name: str, op_id: str, reads: Sequence[str] | None = None
         ) -> tuple[str, Mapping[str, Any]] | None:
    """The last step of this operation the derivation holds, and what it is called; of the same
    objects only where `reads` names them. None when no step says."""
    for of, record in _records(project, name):
        for number, step in reversed(list(enumerate(record.steps, 1))):
            if step['operation'] == op_id and not step.get('by_hand') and (
                    reads is None or [each['name'] for each in step['reads']] == list(reads)):
                return f'step {number}{of}', step
    return None


def has(project: Any, name: str, verb: str) -> bool:
    """Whether an object was made through a step of this recipe since its profile was shaped."""
    seen: set[str] = set()
    while name in project.provenance and name not in seen:
        seen.add(name)
        made = project.provenance[name]
        if made['verb'] == verb:
            return True
        if made['verb'] == 'shape_sine':
            return False
        name = made['source']
    return False


def _said(param: Param, value: Any) -> str:
    option = next((each.label for each in param.options if each.value == value), None)
    if option is not None:
        return option
    if isinstance(value, bool):
        return 'Yes' if value else 'No'
    if isinstance(value, float) or (isinstance(value, int) and param.unit):
        if param.quantity:
            from .display_units import words_in

            unit, factor = words_in(param.quantity)
            return f'{value * factor:.4g} {unit}'
        return f'{value:.4g} {param.unit or ""}'.rstrip()
    return '; '.join(str(value).split('\n'))


def carried(project: Any, params: Any, op_id: str, fields: Sequence[Param],
            reads: Sequence[str] | None = None) -> tuple[Any, Carried]:
    """The params with each of `fields` the request leaves as the form opens taken from the last
    step that was told it, and what was taken. A field the request sets is the request's; one sent
    blank says nothing, and a field that goes with another choice than the one made is left. Outside a derivation, and in a replay, which has what was recorded, nothing
    is carried."""
    if not params['derivation'] or being_replayed() is not None:
        return params, Carried()
    if op_id in WHOLE and (has(project, params['source'], WHOLE[op_id])
                           or any(_set(params, param) for param in fields)):
        return params, Carried()
    found = told(project, params['derivation'], op_id, reads)
    if found is None:
        return params, Carried()
    where, step = found
    out, values = Carried(where=where), {}
    for param in fields:
        held = step['params'].get(param.name, param.default)
        if _set(params, param) or held == param.default or held == params[param.name]:
            continue
        if step['chosen'].get(param.name, {}).get('by') == 'default':
            continue                     # filled in from the data of that step, and told by nobody
        if param.shown_with and {**params, **values}[param.shown_with[0]] not in param.shown_with[1:]:
            continue
        values[param.name] = held
        out.chosen[param.name] = step['chosen'][param.name]
        out.said.append((typed_units.short_label(param.label), _said(param, held)))
    return params.with_values({**params, **values}).unsent_all(values), out


def _set(params: Any, param: Param) -> bool:
    """Whether the request says something in this field."""
    value = params[param.name]
    if value == '' or param.default is REQUIRED:
        return value != ''
    return value != param.default or param.name in params.given
