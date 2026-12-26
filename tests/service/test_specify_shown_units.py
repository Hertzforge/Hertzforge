"""One rule in every form: a number typed bare is in the unit the screen shows beside it."""

from __future__ import annotations

import json
import re

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.client import ServiceError
from hertzforge.core.data import Frf, TimeHistory
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS
from hertzforge.service.typed_units import Typed

from .test_specify_issue import article_frf, floor
from .test_specify_units import SI, SPECIFY, G, served, understood, walk  # noqa: F401

IN_G = 'm-kg-N-s (g)'
OPS = {op.id: op for op in OPERATIONS}


def sheet():
    p = Project('Sheet')
    p.add('Spec', floor(20.0, 2000.0, 1.75))
    return p


def table_of(views):
    return next(view for view in views if view['view'] == 'table')


def opened(walk):  # noqa: F811
    return table_of(walk.look('edit_specification', specification='Spec'))


@pytest.mark.parametrize(('typed', 'system', 'density'), [
    ('0.005', IN_G, 0.005 * G ** 2), ('0.005 g^2/Hz', SI, 0.005 * G ** 2),
    ('0.005', SI, 0.005), ('0.48 (m/s^2)^2/Hz', IN_G, 0.48)])
def test_a_breakpoint_is_read_in_the_unit_of_the_table(walk, typed, system, density):  # noqa: F811
    walk.open(sheet())
    walk.client.call('units.system', {'name': system})
    given = {'specification': 'Spec', 'row': 1, 'column': '1Z+', 'value': typed}
    before = opened(walk)['rows'][0][1]
    looked = walk.client.call('op.run', {'op': 'project.set_breakpoint', 'params': given,
                                         'preview': True})
    assert opened(walk)['rows'][0][1] == before, 'a preview changes nothing'
    walk.look('set_breakpoint', **given)
    held = opened(walk)
    unit = 'g²/Hz' if system == IN_G else '(m/s²)²/Hz'
    assert held['columns'][1] == f'1Z+ ({unit})'
    wanted = density / G ** 2 if system == IN_G else density
    assert held['rows'][0][1] == f'{wanted:.4g}' == table_of(looked['views'])['rows'][0][1]
    # a cell is sent as it is typed: nothing takes it to SI on the way
    assert 'to_si' not in held['edit']


def test_every_level_of_the_table_has_four_figures(walk):  # noqa: F811
    walk.open(sheet())
    walk.look('set_breakpoint', specification='Spec', row=1, column='1Z+', value='0.0123456')
    assert opened(walk)['rows'][0][1] == '0.01235'


@pytest.mark.parametrize(('entry', 'typed'), [
    ('levels', '20, 0.01\n2000, 0.02'), ('levels', '20 0.01; 2000 0.02'),
    ('levels', '20 Hz, 0.01 g^2/Hz\n2 kHz, 0.02'), ('slopes', '20, 0.01\n2000, 0')])
def test_breakpoints_typed_as_a_list_are_read_the_same(walk, entry, typed):  # noqa: F811
    walk.open(sheet())
    walk.client.call('units.system', {'name': IN_G})
    walk.look('edit_specification', specification='Spec', breakpoints=typed, entry=entry)
    assert [row[1] for row in opened(walk)['rows']] == [
        '0.01', '0.01' if entry == 'slopes' else '0.02']


@pytest.mark.parametrize(('op_id', 'name', 'given'), [
    ('project.set_breakpoint', 'value', {'row': 1, 'column': '1Z+', 'value': '0.005'}),
    ('project.edit_specification', 'breakpoints', {'breakpoints': '20, 0.005\n2000, 0.01'})])
@pytest.mark.parametrize('system', [IN_G, SI])
def test_a_step_holds_the_unit_of_its_level(op_id, name, given, system):
    """What a record holds is what it says wherever a form opens with it, and runs again to it."""
    project, op = sheet(), OPS[op_id]

    def read(value, shown):
        typed = Typed(op, {'specification': 'Spec', **given, name: value}, project, shown)
        return typed.into_si(op.resolve(typed.given, objects={'Spec': 'specification'}, verbs={}),
                             None)

    held = read(given[name], system)
    unit = 'g²/Hz' if system == IN_G else '(m/s²)²/Hz'
    assert held[name] == {'value': f'0.005 {unit}', 'breakpoints':
                          f'20 Hz, 0.005 {unit}\n2000 Hz, 0.01 {unit}'}[name]
    for other in (IN_G, SI):
        assert read(held[name], other)[name] == held[name]
    op.run(project, held)
    assert float(np.real(project['Spec'].ordinate[0][0])) == pytest.approx(
        0.005 * (G ** 2 if system == IN_G else 1.0))


def recorded(quantity):
    p = Project('Records')
    x = np.random.default_rng(4).standard_normal((1, 20000))
    p.add('Run', TimeHistory(np.arange(20000) / 2000.0, x, response_dof=['1Z+'],
                             ordinate_dim=quantity))
    return p


def test_the_range_of_a_record_is_read_in_the_unit_it_is_drawn_in(walk):  # noqa: F811
    walk.open(recorded('acceleration'))
    walk.client.call('units.system', {'name': IN_G})
    views = walk.look('screen_data', source='Run', full_scale=50)
    assert '50 g (490.3 m/s²)' in understood(views).values()


def test_a_range_of_another_quantity_is_typed_with_its_unit():
    op, project, source = OPS['project.screen_data'], recorded('force'), 'Run'
    with pytest.raises(ProtocolError, match='with its unit'):
        Typed(op, {'source': source, 'full_scale': 500}, project, IN_G)
    typed = Typed(op, {'source': source, 'full_scale': '500 N'}, project, IN_G)
    values = op.resolve(typed.given, objects={source: 'time_history'}, verbs={})
    assert typed.into_si(values, None)['full_scale'] == pytest.approx(500.0)
    assert Typed(op, {'source': source, 'full_scale': 0}, project, IN_G).given['full_scale'] == 0


def test_a_force_drive_is_not_taken_in_newtons_where_the_screen_shows_pounds(walk):  # noqa: F811
    p, held = sheet(), article_frf()
    p.add('Article', Frf(held.abscissa, held.ordinate, response_dof=held.response_dof,
                         reference_dof=held.reference_dof, ordinate_dim='acceleration/force'))
    p.add('Amplifier', held)
    walk.open(p)
    given = {'specification': 'Spec', 'frf': 'Article'}
    with pytest.raises(ServiceError, match='50 lbf'):
        walk.look('check_feasibility', **given, drive_limit=50)
    views = walk.look('check_feasibility', **given, drive_limit='50 N')
    assert understood(views)['Peak drive limit'] == '50 N'
    walk.look('check_feasibility', specification='Spec', frf='Amplifier', drive_limit=5)
    walk.client.call('units.system', {'name': IN_G})
    walk.look('check_feasibility', **given, drive_limit=50)


def test_no_form_reads_a_level_in_a_unit_the_screen_does_not_show():
    fixed = re.compile(r'\(m/s²\)²/Hz|m/s² for|SI (unit|density)')
    assert [(op.id, param.name) for op in SPECIFY for param in op.params if fixed.search(
        json.dumps([param.reads or '', param.label], ensure_ascii=False))] == []
