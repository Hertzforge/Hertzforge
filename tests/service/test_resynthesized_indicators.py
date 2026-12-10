"""Mode Indicators on an FRF picked with a shape set: the FRF's CMIF or QMIF
with the set's resynthesis of it following each curve, with no fit open.
By default the set is read alone, each mode's residues as its shape gives
them: the curve the set resynthesizes wherever it is exported to. "Fitted
to the FRFs" reads it as Edit Fit opens it, each mode's shape and
participation fitted with its pole held, so a set fitted here and one
imported compare alike."""

from __future__ import annotations

import numpy as np
import pytest
from test_modal_fit_close_modes import _miscalibrated, _plant

import hertzforge
from hertzforge.core.shapes import ShapeSet
from hertzforge.report import _synthesized_cmif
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
    setting = next(p for p in CMIF.to_json()['params'] if p['name'] == 'resynthesis')
    assert setting['default'] == 'set'
    assert [o['value'] for o in setting['options']] == ['set', 'fitted']
    assert view['title'] == ('CMIF of FRF with Modes resynthesized from 7 modes, '
                             'from the set alone')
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
    view = _run(state, _row(state), resynthesis='fitted')
    assert view['title'].endswith('fitted to the FRFs')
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
    assert view['title'].endswith('resynthesized from 2 modes, from the set alone')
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
    view = _run(state, _row(state), resynthesis='fitted')
    curves = _curves(view)
    lines = np.asarray(view['series'][0]['x'], dtype=float)
    for frequency in (418.1, 1125.4, 1190.7, 1216.0, 1950.5):
        at = int(np.argmin(np.abs(lines - frequency)))
        assert curves['CMIF 1, synthesized'][at] == pytest.approx(curves['CMIF 1'][at],
                                                                  rel=1e-3), f'{frequency} Hz'


def test_from_the_set_alone_draws_what_an_export_resynthesizes():
    """Shakers miscalibrated by 35 % and 20 %: the set alone is the curve the
    report draws from `ShapeSet.synthesize_frf`, an independent path, and it
    misses the measured CMIF at the modes where the fitted reading meets it."""
    truth, frf = _miscalibrated()
    state = _state(frf, truth)
    view = _run(state, _row(state))
    curves = _curves(view)
    lines = np.asarray(view['series'][0]['x'], dtype=float)
    exported = _synthesized_cmif(frf, truth, hertzforge.SI)
    at = np.searchsorted(np.asarray(frf.abscissa, dtype=float), lines)
    for k in (1, 2, 3):
        np.testing.assert_allclose(curves[f'CMIF {k}, synthesized'], exported[k - 1][at],
                                   rtol=1e-6)
    fitted = _curves(_run(state, _row(state), resynthesis='fitted'))
    misses = []
    for frequency in (418.1, 1125.4, 1190.7, 1216.0, 1950.5):
        i = int(np.argmin(np.abs(lines - frequency)))
        assert fitted['CMIF 1, synthesized'][i] == pytest.approx(curves['CMIF 1'][i], rel=1e-3)
        misses.append(abs(curves['CMIF 1, synthesized'][i] / curves['CMIF 1'][i] - 1))
    assert max(misses) > 0.05, 'miscalibrated shakers leave the set alone off the measurement'


def test_on_reciprocal_frfs_the_two_readings_agree():
    truth, frf = _plant()
    state = _state(frf, truth)
    alone = _curves(_run(state, _row(state)))
    fitted = _curves(_run(state, _row(state), resynthesis='fitted'))
    for k in (1, 2, 3):
        np.testing.assert_allclose(alone[f'CMIF {k}, synthesized'],
                                   fitted[f'CMIF {k}, synthesized'], rtol=1e-6)


def test_a_complex_set_alone_is_what_it_resynthesizes():
    """A complex set's residues psi_j psi_k / A, read alone, with complex
    cross terms, against `ShapeSet.synthesize_frf`."""
    from test_complex_mode_fit import plant

    frf, modes = plant(spread=45.0)
    shapes = ShapeSet([m[0] for m in modes], [m[1] for m in modes],
                      ['1Z+', '2Z+', '3Z+', '4Z+', '5Z+', '6Z+'],
                      np.stack([m[2] for m in modes]),
                      modal_mass=[2j * 2 * np.pi * f * np.sqrt(1 - z ** 2) for f, z, _ in modes])
    assert shapes.is_complex
    # one reference miscalibrated, so the fitted reading and the set alone differ
    rows = np.asarray(frf.ordinate) * np.array(
        [1.3 if ref == '4Z+' else 1.0 for ref in frf.reference_dof])[:, None]
    frf = type(frf)(frf.abscissa, rows, response_dof=list(frf.response_dof),
                    reference_dof=list(frf.reference_dof), ordinate_dim=list(frf.ordinate_dim))
    state = _state(frf, shapes)
    view = _run(state, _row(state))
    curves = _curves(view)
    lines = np.asarray(view['series'][0]['x'], dtype=float)
    at = np.searchsorted(np.asarray(frf.abscissa, dtype=float), lines)
    exported = _synthesized_cmif(frf, shapes, hertzforge.SI)
    for k in (1, 2):
        np.testing.assert_allclose(curves[f'CMIF {k}, synthesized'], exported[k - 1][at],
                                   rtol=1e-6)
    fitted = _curves(_run(state, _row(state), resynthesis='fitted'))
    assert np.max(np.abs(fitted['CMIF 1, synthesized'] / curves['CMIF 1, synthesized'] - 1)) > 0.05


def test_fitted_to_the_frfs_with_no_set_is_refused():
    _truth, frf = _plant()
    project = hertzforge.Project('indicators')
    project.add('FRF', frf)
    state = projects.OpenProject(project=project)
    blank = {'fill': {'frf': 'FRF', 'shapes': '', 'records': '', 'modes': '',
                      'indicator': 'cmif'}}
    assert _run(state, blank)['title'].startswith('CMIF of FRF: ')
    with pytest.raises(ProtocolError, match='shape set'):
        _run(state, blank, resynthesis='fitted')


@pytest.mark.parametrize('indicator', ['cmif', 'qmif'])
@pytest.mark.parametrize(('mass', 'said'), [(-1.0, '-1'), (0.0, '0'), (1.0 + 0.5j, '1+0.5j')])
def test_a_mode_whose_modal_mass_a_fit_cannot_scale_by_is_named(indicator, mass, said):
    # an imported set may carry one mode with a negative modal mass (a residue of the wrong
    # sign, as a computational mode of the fit it came from has); the refusal names that mode
    # by its frequency and mass, since the set in the tree may hold dozens
    truth, frf = _plant()
    masses = np.ones(truth.num_shapes, dtype=complex)
    masses[2] = mass
    shapes = ShapeSet(truth.frequency, truth.damping, truth.coordinate, truth.shape_matrix,
                      modal_mass=masses)
    state = _state(frf, shapes)
    named = f'{truth.frequency[2]:.4g} Hz (modal mass {said})'
    with pytest.raises(ProtocolError) as refusal:
        _run(state, _row(state), indicator=indicator)
    message = str(refusal.value)
    assert named in message, message
    others = [f'{f:.4g} Hz' for k, f in enumerate(truth.frequency) if k != 2]
    assert not any(other in message for other in others), message


def test_past_three_bad_modes_the_rest_are_counted():
    truth, frf = _plant()
    assert truth.num_shapes >= 5
    shapes = ShapeSet(truth.frequency, truth.damping, truth.coordinate, truth.shape_matrix,
                      modal_mass=-np.ones(truth.num_shapes))
    state = _state(frf, shapes)
    with pytest.raises(ProtocolError, match=f', and {truth.num_shapes - 3} more$'):
        _run(state, _row(state))
