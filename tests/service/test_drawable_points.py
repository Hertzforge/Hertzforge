"""Which points of a curve a plot draws is one rule (`views.can_draw`): a finite
number, above zero on a log axis. A view then leaves the others out
(`views.drawable_points`) or, for a stepped density that keeps every bin, draws
them as a gap (`spec_lines.positive`)."""

from __future__ import annotations

import warnings
from pathlib import Path

import numpy as np
import pytest

from hertzforge.service import fitting, ops_sine_shock, ops_spectra, projects, spec_lines
from hertzforge.service import views as v
from hertzforge.service.ops_compare import OPERATIONS as COMPARE
from hertzforge.service.ops_history import OPERATIONS as HISTORY

PLATE = Path(__file__).resolve().parents[2] / 'testdata' / 'plate'
X = np.array([0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
Y = np.array([1.0, np.nan, 0.0, -2.0, np.inf, 3.0, 4.0])


def test_a_point_is_drawn_when_finite_and_above_zero_on_a_log_axis():
    assert v.can_draw(Y).tolist() == [True, False, True, True, False, True, True]
    assert v.can_draw(Y, above_zero=True).tolist() == [True, False, False, False, False,
                                                       True, True]
    x, y = v.drawable_points(X, Y, positive=True, x_above_zero=True)
    assert (x.tolist(), y.tolist()) == ([5.0, 6.0], [3.0, 4.0])


def test_every_helper_that_had_its_own_mask_reads_by_the_rule():
    log_log = ops_sine_shock._positive('c', 'measured', X, Y)
    assert (list(log_log['x']), list(log_log['y'])) == ([5.0, 6.0], [3.0, 4.0])
    # the fit's frequency axis is linear: 0 Hz is kept
    x, y = fitting._finite(X, Y)
    assert (x.tolist(), y.tolist()) == ([0.0, 5.0, 6.0], [1.0, 3.0, 4.0])
    # a gap where the axis cannot draw, an infinite value too
    gapped = spec_lines.positive(Y)
    assert np.isnan(gapped).tolist() == [False, True, True, True, True, False, False]


class _Spy:
    """`views.drawable_points` that keeps the first point only, so a curve drawn
    through it is told from one drawn through a copy of the rule."""

    def __init__(self, rule):
        self.rule, self.calls = rule, 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        x, y = self.rule(*args, **kwargs)
        return x[:1], y[:1]


def _run(operations, project, op_id, **given):
    op = next(op for op in operations if op.id == op_id)
    values = op.resolve(given, objects={name: projects.kind_of(obj)
                                        for name, obj in project.items()})
    return op.run(project, values)


@pytest.fixture
def spy(monkeypatch):
    found = _Spy(v.drawable_points)
    monkeypatch.setattr(v, 'drawable_points', found)
    return found


def test_the_history_readings_draw_by_the_rule(spy):
    state, _ = projects.import_file(None, {'path': str(PLATE / 'random.nc4')})
    view, _reading = _run(HISTORY, state.project, 'project.amplitude_spectrum')
    assert spy.calls and all(len(line['x']) <= 1 for line in view['series'])
    view, _reading = _run(HISTORY, state.project, 'project.resample_reading', factor=4)
    assert all(len(line['x']) <= 1 for line in view['series'])


def test_the_signature_and_the_shock_spectra_draw_by_the_rule(spy):
    from hertzforge.core.data import Frf, ShockSpecification
    from hertzforge.project import Project

    f = np.linspace(1.0, 400.0, 400)
    project = Project()
    for name, at in (('Before', 100.0), ('After', 97.0)):
        h = at ** 2 / (at ** 2 - f ** 2 + 2j * 0.02 * at * f)
        project.add(name, Frf(f, [h], response_dof='1Z+', reference_dof='1Z+',
                              ordinate_dim='acceleration/force'))
    plot, _reading = _run(COMPARE, project, 'project.signature', before='Before',
                          after='After')
    measured = [line for line in plot['series'] if line['role'] == 'measured']
    assert measured and all(len(line['x']) <= 1 for line in measured)

    state, _ = projects.import_file(None, {'path': str(PLATE / 'shock.nc4')})
    shock = state.project
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        srs = shock[shock.compute_srs('Time History')]
    first = np.real(srs.ordinate[0])
    shock.add('Requirement', ShockSpecification(
        srs.abscissa, [first], response_dof=srs.response_dof[0],
        ordinate_dim=srs.ordinate_dim[0], q=srs.q))
    plot, _reading = _run(COMPARE, shock, 'project.srs_spectra')
    measured = [line for line in plot['series'] if line['role'] == 'measured']
    assert measured and all(len(line['x']) <= 1 for line in measured)


def test_a_density_is_drawn_by_the_rule(spy):
    state, _ = projects.import_file(None, {'path': str(PLATE / 'random.nc4')})
    psd = state.project[state.project.compute_psds('Time History')]
    line = ops_spectra._shaped('PSD', 'measured', psd, 0)
    assert spy.calls == 1 and len(line['x']) == 1
