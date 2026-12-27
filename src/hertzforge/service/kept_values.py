"""What a form of a derivation opens on that no field's default says: the values a person stated in
an earlier step, which the operation keeps for the same records unless it is sent another.

The operations keep them themselves (`ops_specify_shock._as_before`, `ops_specify_screen._stated`,
`ops_specify_tones._carried`, `sine_answers.carried`). This says the same beforehand, for the stages view, so that a form
shows what would run and from which step it is, and never a default that would not be used."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from typing import Any

#: the table of the stages view, and its columns: `Value` as the param holds it, in SI, and `Shown`
#: as a person reads it; a row holds for a form that reads `Object`
TITLE = 'Values kept from earlier steps'
COLUMNS = ('Operation', 'Param', 'Value', 'Step', 'From', 'Object', 'Label', 'Shown')


def _rows(op_id: str, param: Any, value: Any, step: int, title: str, of: str) -> list[str]:
    from .ops_environment import value_words

    return [op_id, param.name, value if isinstance(value, str) else json.dumps(value), str(step),
            title, of, param.label, value_words(param, value)]


def _last_reads(steps: list[Mapping[str, Any]], op_ids: tuple[str, ...]
                ) -> dict[str, tuple[int, Mapping[str, Any]]]:
    """{object: (number, step)} of the last step that ran one of these on it."""
    out: dict[str, tuple[int, Mapping[str, Any]]] = {}
    for number, step in enumerate(steps, 1):
        if step['operation'] in op_ids and not step.get('by_hand'):
            out.update({entry['name']: (number, step) for entry in step['reads']})
    return out


def _of_shocks(steps: list[Mapping[str, Any]]) -> Iterator[tuple[str, Any, Any, int, str]]:
    from . import ops_specify_shock as shock

    forms = {
        'project.screen_shocks': shock.READ[2:], 'project.reduce_shocks': shock.READ[2:],
        'project.limit_shocks': (*shock.READ[2:], *shock.LIMITED_BY),
        # it reads one event of a record, whose range and velocity change are the record's own
        shock.REPLICATE: (shock.FULL_SCALE, shock.KNOWN_CHANGE),
        shock.PROPOSE: shock.FIND[1:], shock.SEVERAL: shock.FIND[1:]}
    for op_id, stated in forms.items():
        finds = op_id in shock.FINDING
        alike = _last_reads(steps, shock.FINDING if finds else shock.ALIKE.get(op_id, shock.READING))
        own = _last_reads(steps, (op_id,))
        for param in stated:
            for of, (number, step) in (alike if finds or param in shock.READ else own).items():
                who = step['chosen'].get(param.name)
                if who is None or who['by'] != 'person':
                    continue
                value = step['params'][param.name]
                if param in shock.BY_RECORD:
                    value = shock._lines_about(value, [of], [e['name'] for e in step['reads']])
                    if not value:
                        continue                 # stated of another record alone
                yield op_id, param, value, number, of


def _of_screen(steps: list[Mapping[str, Any]]) -> Iterator[tuple[str, Any, Any, int, str]]:
    from . import ops_specify_screen as screen
    from .ops_environment import _params_of

    params = _params_of(screen.SCREEN)
    for of, (number, step) in _last_reads(steps, (screen.SCREEN,)).items():
        for key in screen.STATED:
            who = step['chosen'].get(key)
            if who is not None and who['by'] == 'person':
                yield screen.SCREEN, params[key], step['params'][key], number, of


def _of_tones(steps: list[Mapping[str, Any]]) -> Iterator[tuple[str, Any, Any, int, str]]:
    from . import ops_specify_tones as tones

    for of, (number, step) in _last_reads(steps, (tones.FIND,)).items():
        for param in tones.FINDER:
            value = step['params'].get(param.name, param.default)
            if param.name not in ('source', 'more') and value != param.default:
                yield 'project.lift_tones', param, value, number, of


def _of_shape(steps: list[Mapping[str, Any]]) -> Iterator[tuple[str, Any, Any, int, str]]:
    """What the last sine profile was shaped by, which the next is whatever limit it is over."""
    from . import ops_specify_sine as sine

    shaped = [(number, step) for number, step in enumerate(steps, 1)
              if step['operation'] == sine.SHAPE_OP and not step.get('by_hand')]
    if not shaped:
        return
    number, step = shaped[-1]
    limits = dict.fromkeys(entry['name'] for each in steps for entry in (
        each['produced'] if each['operation'] == sine.LIMIT_OP else
        each['reads'] if each['operation'] == sine.SHAPE_OP else ()))
    for param in (sine.SHAPE, sine.SEGMENTS):
        value = step['params'].get(param.name, param.default)
        if value != param.default:
            for of in limits:
                yield sine.SHAPE_OP, param, value, number, of


def _marked(project: Any, derivation: str) -> Iterator[list[str]]:
    """The first shock marked on each record of the derivation as it stands, which Mark Shock opens
    on: applied untouched it moves nothing. The start of a record with none marked."""
    from .action_table import _shock_fill
    from .ops_environment import _op_title, _params_of, became

    params, steps = _params_of('project.set_shock'), project[derivation].steps
    for name in dict.fromkeys(made for made, _source, _step in became(project, derivation)):
        number = next((k for k, step in reversed(list(enumerate(steps, 1)))
                       if any(entry['name'] == name for entry in step['produced'])), 0)
        for key, value in _shock_fill(project, name).items():
            yield _rows('project.set_shock', params[key], json.loads(value), number,
                        _op_title(steps[number - 1]['operation']) if number else 'the record', name)


def rows(project: Any, derivation: str, issued: bool = False) -> list[list[str]]:
    """A row for each value a form of this derivation keeps, by the object it was stated of. One that
    is issued takes no step, and keeps only the shocks marked on its records, which can still move."""
    from .ops_environment import _op_title

    if issued:
        return list(_marked(project, derivation))
    steps = project[derivation].steps
    return [_rows(op_id, param, value, number, _op_title(steps[number - 1]['operation']), of)
            for found in (_of_screen, _of_shocks, _of_tones, _of_shape)
            for op_id, param, value, number, of in found(steps)] + list(_marked(project, derivation))
