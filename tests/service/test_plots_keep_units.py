"""A plot reads the same however often it is drawn, and in whatever units were shown before it."""

from __future__ import annotations

import copy
import importlib
import pkgutil

import numpy as np
import pytest

import hertzforge.service as service_package
from hertzforge import Project
from hertzforge.service import display_units
from hertzforge.service import views as v

from . import test_specify_shock as shock

G = 9.80665
SYSTEMS = ('m-kg-N-s (g)', 'm-kg-N-s', 'm-kg-N-s (g)', 'in-slinch-lbf-s', 'm-kg-N-s (g)')


def peaks(views):
    """The unit and the largest value of each curve of every plot, in m/s²."""
    out = []
    for view in views:
        if view['view'] != 'spectrum':
            continue
        unit = view['y']['unit']
        scale = {'g': G, 'm/s²': 1.0, 'in/s²': 0.0254}[unit]
        out += [(line['name'], unit, scale * float(np.nanmax(np.abs(line['y']))))
                for line in view['series']]
    return out


@pytest.mark.parametrize('op, given', [
    ('reduce_shocks', {}), ('limit_shocks', {'statistic': 'envelope'})])
def test_a_step_drawn_again_and_after_a_units_switch_reads_the_same(op, given):
    project = shock.service()
    first = None
    for system in SYSTEMS:
        views = shock.run(copy.deepcopy(project), op, source='Drop A', more='Drop B',
                          per_octave='12', **given)
        shown = peaks(display_units.convert(views, system))
        assert shown
        first = first or shown
        assert [each[0] for each in shown] == [each[0] for each in first]
        assert [each[2] for each in shown] == pytest.approx([each[2] for each in first], rel=1e-5)
        assert {each[1] for each in shown} == {
            display_units._system(system).label_text('acceleration')}


def _shared():
    """Every axis a module of the service holds for all its plots, by where it is."""
    out = {}
    for found in pkgutil.iter_modules(service_package.__path__):
        module = importlib.import_module(f'{service_package.__name__}.{found.name}')
        for name, held in vars(module).items():
            if isinstance(held, dict) and set(held) == {'label', 'unit', 'scale'}:
                out[f'{found.name}.{name}'] = held
    return out


def test_no_conversion_changes_an_axis_the_modules_share():
    shared = _shared()
    assert 'ops_specify_shock.LEVEL' in shared
    before = copy.deepcopy(shared)
    for axis in shared.values():
        views = [v.spectrum('Two plots of one axis', axis, axis,
                            [v.series('a', 'measured', np.ones(2), np.ones(2))])
                 for _ in range(2)]
        one, two = display_units.convert(views, 'in-slinch-lbf-s')
        assert one['y'] == two['y'] and np.array_equal(one['series'][0]['y'],
                                                       two['series'][0]['y'])
    assert _shared() == before


G2 = 0.04 * G ** 2 / 80.0


def _density_project():
    """Two matrices of three channels and three records of one: what the
    tools of each module are run on below."""
    from hertzforge.core.data import Psd

    from .test_specify_mimo import THREE, F, density, psd_of, started

    project = Project('Plots')
    for k, name in enumerate(('Run 1', 'Run 2')):
        project.add(name, psd_of(F, density(3, k + 1), THREE))
    started(project, ('Run 1', 'Run 2'))
    f = np.arange(5.0, 505.0, 5.0)
    project.add('Measured', Psd(f, np.full((3, f.size), G2) * np.array([[1.0], [2.0], [3.0]]),
                                ['1Z+'] * 3, ['1Z+'] * 3,
                                ordinate_dim='acceleration**2/frequency'))
    return project


#: an operation of each module that holds a frequency axis for all its plots
DRAWN = {
    'ops_spectra': ('project.field_limit', {'source': 'Measured', 'margin_db': 3.0}),
    'spec_lines': ('project.psd_overlay', {'first': 'Run 1', 'second': 'Run 2'}),
    'ops_generate': ('project.realizability', {'data': 'Run 1'}),
    'ops_specify_mimo': ('project.derive_reference_matrix', {'source': 'Run 1', 'more': 'Run 2', 'derivation': 'Record', 'exponent': 7.0,
                          'service_seconds': 60.0, 'test_seconds': 60.0, 'margin_db': 0.0})}


def _curves(views):
    """The axes and every curve of every plot, its values in the unit they are in."""
    return [(view['title'], dict(view['x']), dict(view['y']),
             [(line['name'], np.array(line['x']), np.array(line['y']))
              for line in view['series']])
            for view in views if view['view'] == 'spectrum']


@pytest.mark.parametrize('module', DRAWN)
def test_units_switched_and_back_draw_the_same_curves(module):
    from hertzforge.service import projects
    from hertzforge.service.server import OPERATIONS

    ops = {op.id: op for op in OPERATIONS}
    op_id, given = DRAWN[module]
    project = _density_project()
    objects = {name: projects.kind_of(obj) for name, obj in project.items()}
    seen = {}
    for system in SYSTEMS:
        op = ops[op_id]
        views = op.run(copy.deepcopy(project), op.resolve(given, objects=objects))
        plots = [view for view in views if view['view'] == 'spectrum']
        assert plots
        # each has axes of its own: no other plot's, and no module's
        axes = [id(plot[key]) for plot in plots for key in 'xy']
        assert len(set(axes)) == len(axes)
        assert not set(axes) & {id(axis) for axis in _shared().values()}
        drawn = _curves(display_units.convert(views, system))
        first = seen.setdefault(system, drawn)
        assert len(drawn) == len(first)
        for one, other in zip(drawn, first, strict=True):
            assert one[:3] == other[:3]
            for (name, x, y), (called, x0, y0) in zip(one[3], other[3], strict=True):
                assert name == called
                np.testing.assert_array_equal(x, x0)
                np.testing.assert_array_equal(y, y0)
    # and the same levels, whatever they are read in
    in_si = seen['m-kg-N-s']
    for system, drawn in seen.items():
        for one, reference in zip(drawn, in_si, strict=True):
            change = display_units._change(reference[2]['unit'], display_units._system(system))
            assert one[2]['unit'] == (change[2] if change else reference[2]['unit'])
            for (_name, _x, y), (_called, _x0, y0) in zip(one[3], reference[3], strict=True):
                np.testing.assert_allclose(y * (change[0] if change else 1.0), y0, rtol=1e-6)
