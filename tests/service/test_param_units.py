"""What a param says a bare number is read in is what it is read in, for every operation.

`tests/data/bare_numbers.json` holds how each was read before the words were corrected, so that
only words changed; but for a quantity on a geometry with no units, which was read in SI there
and is read as on any other (`test_param_defaults`), and for a mass, which the inch system
showed and read in its coherent unit and now does in pounds. It is written by running this file against that earlier source:

    PYTHONPATH=<earlier source>/src python tests/service/test_param_units.py
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hertzforge import Project
from hertzforge.core.geometry import Geometry
from hertzforge.service import typed_units
from hertzforge.service.descriptors import Resolved
from hertzforge.service.server import OPERATIONS
from hertzforge.units import si_transform

FROZEN = Path(__file__).parents[1] / 'data' / 'bare_numbers.json'
SI, INCHES = 'm-kg-N-s', 'in-slinch-lbf-s (g)'
#: how a 2 is typed in a text that names what each amount is of
AMOUNT = {'rest_levels': 'Drop: 2'}
TYPED = [(op, param) for op in OPERATIONS for param in op.params if param.length or param.quantity]


def read(op, param, system, geometry=None):
    """What the operation gets for a bare 2 typed for one param."""
    given = AMOUNT.get(param.name, '2') if param.type == 'string' else 2.0
    blank = {each.name: '' if each.type == 'string' else 0.0 for each in op.params
             if each.length or each.quantity}
    typed = typed_units.Typed(op, {param.name: given}, Project(), system)
    held = typed.into_si(Resolved({**blank, param.name: given}, [param.name]), geometry)[param.name]
    if param.type == 'string' and param.quantity:       # a text of amounts, kept as typed, with its unit
        held, unit = held.rpartition(':')[2].split()
        held = 2.0 * si_transform(unit)[0] if float(held) == 2.0 else None
    return float(held)


def reading():
    unknown = Geometry([1], [[0.0, 0.0, 0.0]])
    out = {}
    for op, param in TYPED:
        out.setdefault(op.id, {})[param.name] = [
            read(op, param, SI), read(op, param, INCHES), read(op, param, INCHES, unknown)]
    return out


def test_no_bare_number_is_read_differently():
    now = reading()
    quantities = {op.id: {p.name for p in op.params if p.quantity} for op in OPERATIONS}
    masses = {(op.id, p.name) for op in OPERATIONS for p in op.params if p.quantity == 'mass'}
    for op, params in json.loads(FROZEN.read_text()).items():
        for name, values in params.items():
            if name in quantities[op]:
                values = [*values[:2], values[1]]
            if (op, name) in masses:
                # by hand: 2 lb x 0.45359237 kg/lb
                values = [2.0, 0.90718474, 0.90718474]
            assert now[op][name] == pytest.approx(values, rel=1e-12), (op, name)


@pytest.mark.parametrize('system', [SI, INCHES, 'ft-slug-lbf-s'])
def test_a_param_names_the_unit_a_bare_number_is_read_in(system):
    wrong = []
    for op, param in TYPED:
        said = param.to_json(system)
        in_label = said['label'].partition('[')[2].partition(']')[0]
        assert said.get('unit') or in_label or said['reads'], (op.id, param.name)
        for unit in filter(None, (said.get('unit'), in_label)):
            if read(op, param, system) != pytest.approx(2 * si_transform(unit)[0], rel=1e-6):
                wrong.append((op.id, param.name, unit))
    assert not wrong


def test_the_least_a_param_takes_is_not_said_in_another_unit():
    """The least is held against the number typed, whatever its unit."""
    from hertzforge.service.protocol import ProtocolError

    for op, param in TYPED:
        if param.min is not None:
            with pytest.raises(ProtocolError) as refusal:
                param.check(param.min - 1.0, None)
            assert str(refusal.value).endswith(f'takes is {param.min:g}'), (op.id, param.name)


if __name__ == '__main__':
    FROZEN.write_text(json.dumps(reading(), indent=1, sort_keys=True) + '\n')
