"""Which side of a limit line is out of limits, said by the service (`limit_side`) and not left to
the line's name. A shell that is told nothing reads the name, and a name such as "band" says no
side, while "half-power band, upper" says one the line does not have."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.data import Frf
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.core.stroke import compensated_half_sine
from hertzforge.project import Project
from hertzforge.report import identity
from hertzforge.service import projects
from hertzforge.service.server import OPERATIONS

from .conftest import wire_views
from .test_sine_shock import G, _sweep, history

OPS = {op.id: op for op in OPERATIONS}


def _limits(project, op_id, **given):
    """The plots of an operation that draw alarm or abort lines, and those lines: each one's name,
    side and values."""
    op = OPS[op_id]
    values = op.resolve(given, objects={name: projects.kind_of(obj)
                                        for name, obj in project.items()})
    views = [view for view in op.run(project, values) if view['view'] == 'spectrum'
             and any(line['role'] in ('tolerance', 'abort') for line in view['series'])]
    return views, [(line['name'], line.get('limit_side'), np.asarray(line['y']))
                   for view in views for line in view['series']
                   if line['role'] in ('tolerance', 'abort')]


@pytest.fixture(scope='module')
def swept():
    project = _sweep()
    project.extract_sine('Sweep')
    return project


def _pulse():
    project = Project()
    project.add('Nominal', compensated_half_sine(50.0, 0.011, 20000.0, unit='g'))
    return project


def _noise():
    project = Project()
    project.add('Noise', history(np.arange(40960) / 4096.0,
                                 np.random.default_rng(0).standard_normal(40960), ['1Z+']))
    return project


def test_a_band_with_two_edges_is_out_of_limits_past_either(swept, validate):
    """Kurtosis by frame, a tone's frequency error and a shaker's travel, on Stroke and on
    Replication Fit: the higher line of each pair is the upper limit."""
    pulse = _pulse()
    ratings = {'history': 'Nominal', 'stroke': 0.0635, 'velocity': 1.778}
    for project, op_id, given, words in (
            (_noise(), 'project.time_statistics', {}, 'band'),
            (swept, 'project.sine_frequency', {}, 'band'),
            (pulse, 'project.stroke', ratings, 'stop'),
            (pulse, 'project.replication_fit', ratings, 'stop')):
        views, lines = _limits(project, op_id, **given)
        wire_views(views, validate)
        pair = [(side, values) for name, side, values in lines if name.startswith(words)]
        assert sorted(side for side, _values in pair) == ['lower', 'upper'], op_id
        by_side = dict(pair)
        assert np.all(by_side['upper'] > by_side['lower']), op_id


def _sine_sweep():
    project = Project()
    project.add('Sweep', SineSweepSpecification(
        [SineTone('Up', 0.0, [20.0, 200.0], [[G], [2 * G]], [1], [8.0])], ['1X+'],
        ordinate_unit='m/s**2'))
    return project


def _signatures():
    project = Project()
    f = np.arange(1.0, 401.0)
    for name, at in (('Before', 100.0), ('After', 97.0)):
        h = 1.0 / (at ** 2 - f ** 2 + 2j * 0.02 * at * f)
        project.add(name, Frf(f, [h * at ** 2], response_dof='1Z+', reference_dof='1Z+',
                              ordinate_dim='acceleration/force'))
    return project


def test_a_band_that_is_no_limit_on_the_curve_says_so(swept, validate):
    """A mode's half-power band across a sweep, too fast or not, a tracking filter's edges and the
    box a peak must land in: the curve crosses each as it should."""
    for project, op_id, given, words in (
            (_sine_sweep(), 'project.sweep_rate', {'modes': '50 40, 120 5'}, 'half-power band'),
            (swept, 'project.tracking_band', {'history': 'Sweep', 'specification': 'Profile'},
             'band, -3 dB'),
            (_signatures(), 'project.signature', {'before': 'Before', 'after': 'After'},
             'window')):
        views, lines = _limits(project, op_id, **given)
        wire_views(views, validate)
        said = [side for name, side, _values in lines if words in name]
        assert len(said) >= 2 and set(said) == {'none'}, op_id


def test_the_side_is_no_part_of_what_a_report_is_signed_as_saying():
    """A report issued before its lines said a side still reads as it was issued."""
    line = {'name': 'stop', 'role': 'abort', 'x': [0.0, 1.0], 'y': [1.0, 1.0]}
    assert (identity._said({'series': [{**line, 'limit_side': 'upper'}]}, ())
            == identity._said({'series': [line]}, ()))
