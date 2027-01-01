"""A param left out is its default, in the unit its descriptor states the default in, whatever the
connection displays; and a geometry with no units changes how a length is read, and nothing else.
"""

from __future__ import annotations

import pytest

from hertzforge.core.geometry import Geometry
from hertzforge.service import display_units, typed_units
from hertzforge.service.descriptors import REQUIRED
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

from . import test_specify_mimo as mimo
from .test_solid_forms_units import add_block, answers

WITH_UNITS = [(op, param) for op in OPERATIONS for param in op.params if param.quantity]
QUANTITIES = [(op, param) for op, param in WITH_UNITS if param.type == 'number']
#: a text of amounts, with one amount in it
TEXTS = [(op, param) for op, param in WITH_UNITS if param.type != 'number']
AMOUNT = {'known_change': '{}', 'rest_levels': 'Drop: {}'}
DEFAULTS = [(op, param) for op, param in QUANTITIES
            if param.default is not REQUIRED and param.default is not None]
SPECIFY = [(op, param) for op, param in WITH_UNITS if op.workspace == 'specify']
UNKNOWN = Geometry([1], [[0.0, 0.0, 0.0]])
KNOWN = Geometry([1], [[0.0, 0.0, 0.0]], length_unit='m')
METERS, INCHES = 'm-kg-N-s', 'in-slinch-lbf-s'


def name_of(case):
    return f'{case[0].id.removeprefix("project.")}-{case[1].name}'


def received(op, given, system, geometry=None):
    """What an operation is run with for the params of a request, as `op.run` reads them."""
    typed = typed_units.Typed(op, given, {}, system)
    objects = {f'A {kind}': kind for param in op.params for kind in param.kinds}
    verbs = {f'A {param.verb}': [param.verb] for param in op.params if param.verb}
    needed = {param.name: param.options[0].value if param.options
              else max(1, param.min or 1) if param.type in ('number', 'integer') else '1'
              for param in op.params
              if param.default is REQUIRED and not param.options_from and param.name not in given}
    typed.given = {**needed, **typed.given}
    return dict(typed.into_si(op.resolve(typed.given, objects, verbs), geometry))


@pytest.mark.parametrize('case', DEFAULTS, ids=name_of)
def test_a_param_left_out_is_its_default_typed_with_its_unit(case):
    op, param = case
    for system in display_units.systems():
        said = param.to_json(system)
        assert said['default'] == param.default
        typed = f'{said["default"]!r} {said["default_unit"]}'
        for geometry in (None, KNOWN, UNKNOWN):
            left_out = received(op, {}, system, geometry)
            assert left_out[param.name] == param.default, system
            stated = received(op, {param.name: typed}, system, geometry)
            assert stated.pop(param.name) == pytest.approx(left_out.pop(param.name), rel=1e-12)
            assert stated == left_out, system


@pytest.mark.parametrize('case', DEFAULTS, ids=name_of)
def test_a_default_is_what_the_shell_sends_for_it(case):
    """The default in the display unit with that unit after it, as a form shows and sends it."""
    op, param = case
    for system in display_units.systems():
        shown = display_units.quantities_of(system, {param.quantity})[param.quantity]
        typed = f'{param.default / shown["to_si"]!r} {shown["unit"]}'
        assert received(op, {param.name: typed}, system)[param.name] == pytest.approx(
            param.default, rel=1e-12), (system, typed)


@pytest.mark.parametrize('case', QUANTITIES, ids=name_of)
def test_a_geometry_without_units_changes_no_quantity(case):
    """Bare, each is read in the unit the descriptor names; with its unit, in that."""
    op, param = case
    for system in display_units.systems():
        unit = param.to_json(system)['unit']
        for typed in (2.0, f'2 {unit}'):
            with_units, without = (received(op, {param.name: typed}, system, geometry)[param.name]
                                   for geometry in (KNOWN, UNKNOWN))
            assert with_units == without == pytest.approx(received(
                op, {param.name: f'2 {unit}'}, system)[param.name], rel=1e-12), (system, typed)


@pytest.mark.parametrize('case', TEXTS, ids=name_of)
def test_a_text_of_amounts_is_read_as_a_number_of_that_quantity_is(case):
    """Blank left out or sent; and an amount in it, bare, in the unit the descriptor names."""
    op, param = case
    assert param.default == ''
    for system in display_units.systems():
        unit = param.to_json(system)['unit']
        for geometry in (None, KNOWN, UNKNOWN):
            for given in ({}, {param.name: ''}):
                assert received(op, given, system, geometry)[param.name] == ''
            bare, stated = (received(op, {param.name: AMOUNT[param.name].format(typed)}, system,
                                     geometry)[param.name] for typed in ('2', f'2 {unit}'))
            # held as it was typed, with its unit, so a form opened with it gives it back
            assert bare == stated == AMOUNT[param.name].format(f'2 {unit}'), system
        assert received(op, {param.name: stated}, system)[param.name] == stated, 'as recorded'


def test_every_specify_operation_with_a_quantity_is_held():
    assert {op.id for op, _param in SPECIFY} >= {
        'project.check_feasibility', 'project.drive_prediction', 'project.propose_shocks',
        'project.replication_reference', 'project.synthesize_shock_pulse'}


def test_an_operation_that_needs_a_length_refuses_a_geometry_without_units():
    """The one that reads where sensors are; it is done once the unit is stated."""
    needs = {op.id for op in OPERATIONS if op.workspace == 'specify'
             and any(param.length or 'geometry' in param.kinds for param in op.params)}
    # the second takes the nodes of one, and refuses only a place typed beside them; the third says
    # beside the rigid route that it needs them, and refuses a rigid band alone; the fourth says so
    # of each route it does not try
    assert needs == {'project.derive_table_reference', 'project.declare_component',
                     'project.make_component_map', 'project.compare_component_routes'}
    (op,) = [op for op in OPERATIONS if op.id == 'project.derive_table_reference']
    project = mimo.table.__wrapped__()
    given = {**mimo.FIT, 'states': '6dof'}
    values = op.resolve(given, {name: mimo.projects.kind_of(obj) for name, obj in project.items()})
    project[values['geometry']].length_unit = None
    with pytest.raises(ProtocolError, match='no declared length unit; declare it first'):
        op.run(project, values)


@pytest.mark.parametrize('system', [METERS, INCHES, f'{INCHES} (g)'])
def test_a_mate_left_at_its_stiffness_is_that_stiffness(system):
    """Run whole: the answer is the same words with the default left out and typed."""
    block = {'width_x': 1.0, 'width_y': 1.0, 'width_z': 1.0}
    said = []
    for given in ({}, {'normal_stiffness': '1000000 N/m'}):
        *_made, shown = answers(
            add_block(**block), add_block(z=1.0, **block),
            ('op.run', {'op': 'project.mesh_solids', 'params': {
                'geometry': 'Part', 'size': 0.5, 'parts_apart': True}}),
            ('units.system', {'name': system}),
            ('op.run', {'op': 'project.mate_surfaces', 'params': {
                'geometry': 'Part', 'tolerance': '0.01 in', 'normal': 'stiffness', **given,
                'keep': True}}),
            ('units.system', {'name': METERS}),
            ('op.run', {'op': 'project.mate_surfaces', 'params': {'geometry': 'Part'}}))
        table = next(view for view in shown['result']['views'] if view['view'] == 'table'
                     and view['title'].startswith('Mated'))
        said.append(table['rows'][0][-1])
    assert said[0] == said[1] and 'normal 1e+06 N/m' in said[0]
