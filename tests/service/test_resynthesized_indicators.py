"""Mode Indicators on an FRF picked with a shape set: the FRF's CMIF or QMIF
with the set's resynthesis of it following each curve, as Edit Fit draws
them, with no fit open. The set is read as Edit Fit reads it, each mode's
participation fitted to the FRFs, so a set fitted here and one imported
compare alike."""

from __future__ import annotations

import numpy as np
import pytest
from test_modal_fit_close_modes import _miscalibrated, _plant

import hertzforge
from hertzforge.core.shapes import ShapeSet
from hertzforge.service import fitting, projects
from hertzforge.service.ops_spectra import OPERATIONS
from hertzforge.service.protocol import ProtocolError

CMIF = next(op for op in OPERATIONS if op.id == 'project.cmif')


def _state(frf, shapes):
    project = hertzforge.Project('indicators')
    project.add('FRF', frf)
    project.add('Modes', shapes)
    return projects.OpenProject(project=project)


def _row(state, records=None, validate=None):
    out = projects.actions(state, {'objects': ['FRF', 'Modes'], 'records': records or {}})
    if validate:
        validate(out, 'actions')
    return next(row for row in out['table']['columns'][0]['rows'] if row['id'] == 'project.cmif')


def _run(state, row, **given):
    project = state.project
    values = CMIF.resolve({**row['fill'], **given},
                          objects={n: projects.kind_of(o) for n, o in project.items()})
    (view,) = CMIF.run(project, values)
    return view


def _curves(view):
    """{name: y} of the view's series, and the frequencies of the first."""
    return {s['name']: np.asarray(s['y'], dtype=float) for s in view['series']}


def test_an_frf_and_a_shape_set_picked_offer_mode_indicators_resynthesized(validate):
    truth, frf = _plant()
    state = _state(frf, truth)
    row = _row(state, validate=validate)
    assert row.get('ready', True) is not False
    assert row['fill']['frf'] == 'FRF' and row['fill']['shapes'] == 'Modes'
    view = _run(state, row)
    curves = _curves(view)
    assert view['title'] == 'CMIF of FRF with Modes resynthesized from 7 modes'
    assert 'CMIF 1, synthesized' in curves
    # the plant's own modes on its own exact FRFs: the resynthesis is the measurement
    np.testing.assert_allclose(curves['CMIF 1, synthesized'], curves['CMIF 1'], rtol=1e-6)
    np.testing.assert_allclose(curves['CMIF 2, synthesized'], curves['CMIF 2'], rtol=1e-6)


def test_the_curves_are_the_ones_edit_fit_opens_on():
    """Two shakers miscalibrated: read as phi phi^T alone the resynthesis
    would miss by their error; read as Edit Fit reads the set, it is Edit
    Fit's own synthesis, curve for curve."""
    truth, frf = _miscalibrated(noise=0.02)
    state = _state(frf, truth)
    view = _run(state, _row(state))
    fit = fitting.start(state.project, {'frf': 'FRF', 'shapes': 'Modes'})
    edit = {s['name']: np.asarray(s['y'], dtype=float) for s in fitting._view(fit)['series']}
    ours = _curves(view)
    for k in (1, 2, 3):
        name = f'CMIF {k}, synthesized'
        np.testing.assert_allclose(ours[name], edit[name], rtol=1e-9)
        np.testing.assert_allclose(ours[f'CMIF {k}'], edit[f'CMIF {k}'], rtol=1e-9)


def test_the_modes_picked_under_the_set_limit_the_synthesis():
    truth, frf = _plant()
    state = _state(frf, truth)
    near = [int(np.argmin(np.abs(truth.frequency - f))) for f in (418.1, 1950.5)]
    row = _row(state, records={'Modes': near})
    assert row['fill']['modes'] == f'{near[0] + 1}, {near[1] + 1}'
    view = _run(state, row)
    assert view['title'].endswith('resynthesized from 2 modes')
    curves = _curves(view)
    lines = np.asarray(view['series'][0]['x'], dtype=float)
    at = int(np.argmin(np.abs(lines - 1190.7)))
    assert curves['CMIF 1, synthesized'][at] < 0.2 * curves['CMIF 1'][at], \
        'the close modes were not picked, so their peak is not resynthesized'


def test_qmif_draws_the_quadrature_parts():
    truth, frf = _plant()
    state = _state(frf, truth)
    view = _run(state, _row(state), indicator='qmif')
    assert view['title'].startswith('QMIF of FRF')
    curves = _curves(view)
    np.testing.assert_allclose(curves['QMIF 1, synthesized'], curves['QMIF 1'], rtol=1e-6)


def test_a_set_with_no_value_at_the_frfs_dofs_is_refused_with_the_cause():
    _truth, frf = _plant()
    elsewhere = ShapeSet([500.0], [0.01], ['901Z+', '902Z+'], [[1.0, 0.5]])
    state = _state(frf, elsewhere)
    with pytest.raises(ProtocolError, match='901Z|902Z|no value|DOF'):
        _run(state, {'fill': {'frf': 'FRF', 'shapes': 'Modes', 'records': '', 'modes': ''}})


def test_on_frfs_that_are_not_reciprocal_the_true_modes_still_resynthesize_them():
    """Read as phi phi^T alone, the plant's own modes miss FRFs whose shakers
    are miscalibrated by 35 % and 20 %; with each mode's participation fitted
    they give the measured CMIF back at every mode's peak. Judged at the
    peaks: between modes near 300 Hz the 150 Hz mode's tail, on the
    participation its shape gives since it lies below the first line, is
    off by a tenth where the CMIF is low."""
    truth, frf = _miscalibrated()
    state = _state(frf, truth)
    view = _run(state, _row(state))
    curves = _curves(view)
    lines = np.asarray(view['series'][0]['x'], dtype=float)
    for frequency in (418.1, 1125.4, 1190.7, 1216.0, 1950.5):
        at = int(np.argmin(np.abs(lines - frequency)))
        assert curves['CMIF 1, synthesized'][at] == pytest.approx(curves['CMIF 1'][at],
                                                                  rel=1e-3), f'{frequency} Hz'
