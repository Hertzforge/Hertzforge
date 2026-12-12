"""A mode's published scale taken from one reference (`ModalFitSession.set_scale_from`).

The plant is the close-modes one: seven modes, three references that are also responses.
One force gauge reading 20 % low makes the FRFs against it 25 % large, so the set is not
reciprocal. Every record then splits the difference, a mode scaled from a good reference has
its true size, and one scaled from the bad reference is large by the root of the FRFs' error,
as the drive-point formula says it must be.
"""

from __future__ import annotations

import numpy as np
import pytest
from test_modal_fit_close_modes import BOUNDS, DRIVES, RESPONSE_ONLY, _plant

import hertzforge
from hertzforge.core.data import Frf
from hertzforge.core.merge import merge
from hertzforge.core.modal_fit import ModalFitSession
from hertzforge.core.shapes import ShapeSet
from hertzforge.io.native import load_shapes, save_shapes

#: the gauge at 202Z+ reads 20 % low, so every FRF against it is 25 % large
GAIN = 1.25
#: the modes the plant has inside BOUNDS
INSIDE = (418.1, 1125.4, 1190.7, 1216.0, 1950.5)


def _gauge_low():
    truth, frf = _plant()
    gain = np.array([GAIN if ref == '202Z+' else 1.0 for ref in frf.reference_dof])
    return truth, Frf(frf.abscissa, np.asarray(frf.ordinate) * gain[:, None],
                      response_dof=list(frf.response_dof), reference_dof=list(frf.reference_dof))


def _size(fit, truth, frequency):
    """The truth's amplitude over the fit's, on the DOFs only responses measured."""
    i = int(np.argmin(np.abs(fit.frequency - frequency)))
    j = int(np.argmin(np.abs(truth.frequency - frequency)))
    a = np.array([fit.shape_matrix[i, fit.coordinate.index(dof)] for dof in RESPONSE_ONLY])
    b = np.array([truth.shape_matrix[j, truth.coordinate.index(dof)] for dof in RESPONSE_ONLY])
    return abs(np.vdot(a, b)) / np.vdot(a, a).real


def _fits(complex_modes):
    # six picks: past them a complex fit confirms modes the plant does not have, and one
    # among the close three moves their sizes by as much as the test allows
    truth, frf = _gauge_low()
    project = hertzforge.Project('gauge')
    project.add('FRF', frf)
    every = project[project.fit_modes('FRF', bounds=BOUNDS, limit=6, refine=3,
                                      complex_modes=complex_modes, name='Every record')]
    count = every.num_shapes
    good = project[project.fit_modes('FRF', bounds=BOUNDS, limit=6, refine=3,
                                     complex_modes=complex_modes, scale_from=['201Z+'] * count,
                                     name='From 201Z+')]
    bad = project[project.fit_modes('FRF', bounds=BOUNDS, limit=6, refine=3,
                                    complex_modes=complex_modes, scale_from=['202Z+'] * count,
                                    name='From 202Z+')]
    return truth, every, good, bad


@pytest.mark.parametrize('complex_modes', [False, True])
def test_a_mode_scaled_from_a_trusted_gauge_has_its_true_size(complex_modes):
    """Every record leaves some modes more than 5 % large; from 201Z+ each mode comes within
    1.5 % of the plant, and from the gauge reading low each is sqrt(1.25) of it, 12 % large."""
    truth, every, good, bad = _fits(complex_modes)
    assert max(abs(_size(every, truth, f) - 1.0) for f in INSIDE) > 0.05, \
        'every record splits the difference visibly, or this checks nothing'
    for frequency in INSIDE:
        assert _size(good, truth, frequency) == pytest.approx(1.0, abs=0.015)
        assert _size(bad, truth, frequency) == pytest.approx(GAIN ** -0.5, abs=0.01)
    assert good.scale_reference == ['201Z+'] * good.num_shapes
    assert every.scale_reference == [''] * every.num_shapes


def test_the_shape_is_every_records_and_only_its_size_moves():
    """Each mode scaled from a reference is the shape every record gives, times one
    positive number: the reference sets the size and nothing else."""
    _truth, every, good, _bad = _fits(False)
    for row, other in zip(good.shape_matrix, every.shape_matrix):
        factor = float(row @ other) / float(other @ other)
        assert factor > 0.0
        assert np.allclose(row, factor * other, rtol=0, atol=1e-12 * np.abs(row).max())


def _session(gain=GAIN, records=None):
    _truth, frf = _gauge_low() if gain == GAIN else _plant()
    session = ModalFitSession(frf, records)
    for _ in range(5):
        session.suggest(BOUNDS)
        session.confirm()
    session.refine_residues()
    return session


def test_a_reference_that_gives_no_scale_is_refused_and_says_why():
    session = _session()
    assert session.scale_references() == DRIVES
    with pytest.raises(ValueError, match=r'101Z\+ is not a reference with a drive point in '
                                         r'this fit; the scale can come from 201Z\+, 202Z\+, '
                                         r'203Z\+'):
        session.set_scale_from(0, '101Z+')
    # a drive-point residue of the wrong sign: noise at a node, never a reciprocal mode
    mode = session.modes[0]
    k = session.references.index('203Z+')
    mode['participation'] = mode['participation'].copy()
    mode['participation'][k] *= -1.0
    with pytest.raises(ValueError, match=r'418\.1 Hz cannot take its scale from 203Z\+: its '
                                         r'drive-point residue has the wrong sign'):
        session.set_scale_from(0, '203Z+')
    # a drive point at the mode's node
    mode['shape'] = mode['shape'].copy()
    mode['shape'][session.coordinate.index('202Z+')] = 0.0
    with pytest.raises(ValueError, match=r'its drive point is at a node of this mode'):
        session.set_scale_from(0, '202Z+')
    assert 'scale_from' not in mode, 'a refusal leaves the mode as it was'


def test_either_sign_names_the_reference_and_blank_puts_every_record_back():
    session = _session()
    session.set_scale_from(1, '201Z-')
    assert session.modes[1]['scale_from'] == '201Z+'
    session.set_scale_from(1, '')
    assert 'scale_from' not in session.modes[1]


def test_with_one_drive_point_there_is_no_choice_and_none_is_taken():
    """References measured only as references have no drive point: with one left that is,
    every record already takes each mode's scale from it."""
    _truth, frf = _plant()
    keep = [i for i in range(frf.num_records)
            if frf.reference_dof[i] in ('201Z+', '202Z+') and frf.response_dof[i] != '202Z+']
    session = _session(gain=1.0, records=keep)
    assert session.scale_references() == []
    with pytest.raises(ValueError, match='fewer than two references are also measured'):
        session.set_scale_from(0, '201Z+')


def test_a_reference_that_stops_giving_a_scale_falls_back_and_says_so():
    """After Refine a reference can lose its standing on a mode. The set is then scaled by
    every record for that mode, records that it was, and the mode says why."""
    session = _session()
    every = session.shape_set()
    session.set_scale_from(0, '203Z+')
    session.set_scale_from(1, '201Z+')
    mode = session.modes[0]
    mode['participation'] = mode['participation'].copy()
    mode['participation'][session.references.index('203Z+')] *= -1.0
    published = session.shape_set()
    assert published.scale_reference[:2] == ['', '201Z+']
    assert 'scaled by every record, since 203Z+: its drive-point residue' in mode['scale_note']
    assert np.allclose(published.shape_matrix[0], every.shape_matrix[0])
    assert not np.allclose(published.shape_matrix[1], every.shape_matrix[1])


def test_the_choice_is_saved_with_the_set_and_edit_fit_takes_it_back(tmp_path):
    import h5py

    session = _session()
    session.set_scale_from(2, '202Z+')
    published = session.shape_set()
    with h5py.File(tmp_path / 'set.h5', 'w') as handle:
        save_shapes(published, handle.create_group('shapes'))
    with h5py.File(tmp_path / 'set.h5', 'r') as handle:
        read = load_shapes(handle['shapes'])
    assert read.scale_reference == published.scale_reference
    assert read.scale_reference[2] == '202Z+' and read.scale_reference.count('') == 4

    _truth, frf = _gauge_low()
    again = ModalFitSession(frf)
    again.adopt(read)
    assert [mode.get('scale_from', '') for mode in again.modes] == read.scale_reference
    # Edit Fit fits each mode's participation again, which moves a shape a little
    assert np.allclose(again.shape_set().shape_matrix[2], published.shape_matrix[2], rtol=0.01,
                       atol=0.01 * np.abs(published.shape_matrix[2]).max())

    # a fit without that reference's drive point sets the scale by every record again
    keep = [i for i in range(frf.num_records) if frf.response_dof[i] != '202Z+']
    fewer = ModalFitSession(frf, keep)
    fewer.adopt(read)
    assert all('scale_from' not in mode for mode in fewer.modes)


def test_a_set_with_no_choice_writes_nothing_new(tmp_path):
    import h5py

    plain = ShapeSet([10.0, 20.0], [0.01, 0.01], ['1X+', '2X+'], np.eye(2))
    with h5py.File(tmp_path / 'set.h5', 'w') as handle:
        save_shapes(plain, handle.create_group('shapes'))
        assert 'scale_reference' not in handle['shapes']
    with h5py.File(tmp_path / 'set.h5', 'r') as handle:
        assert load_shapes(handle['shapes']).scale_reference == ['', '']


def test_the_choice_follows_its_mode_through_sorting_deleting_and_merging():
    shapes = ShapeSet([30.0, 10.0, 20.0], [0.01] * 3, ['1X+', '2X+', '3X+'], np.eye(3),
                      scale_reference=['3X+', '1X+', ''])
    assert shapes.scale_reference == ['1X+', '', '3X+']
    shapes.delete_modes([1])
    assert shapes.scale_reference == ['1X+', '3X+']
    other = ShapeSet([15.0], [0.01], ['1X+', '2X+', '3X+'], np.ones((1, 3)),
                     scale_reference=['2X+'])
    assert merge([shapes, other]).scale_reference == ['1X+', '2X+', '3X+']
    with pytest.raises(ValueError, match='scale_reference has 1 entries, expected 2'):
        ShapeSet([1.0, 2.0], [0.01, 0.01], ['1X+'], np.ones((2, 1)), scale_reference=['1X+'])


def test_the_journal_replays_the_choice():
    """The line a hand fit journals carries each mode's reference, and running it gives the
    same set."""
    _truth, frf = _gauge_low()
    project = hertzforge.Project('replay')
    project.add('FRF', frf)
    session = ModalFitSession(project['FRF'])
    for _ in range(5):
        session.suggest(BOUNDS)
        session.confirm()
    session.set_scale_from(0, '201Z+')
    session.set_scale_from(3, '203Z+')
    project.add('Fit', session.shape_set())
    line = project.fit_replay_line('FRF', 'Fit', session)
    assert "scale_from=['201Z+', '', '', '203Z+', '']" in line
    name = eval(line.replace("name='Fit'", "name='Again'"), {'project': project})
    assert project[name].scale_reference == ['201Z+', '', '', '203Z+', '']
    assert np.allclose(project[name].shape_matrix, project['Fit'].shape_matrix)
    with pytest.raises(ValueError, match='scale_from names 2 references for 5 modes'):
        project.fit_modes('FRF', at=session.replay()['at'], scale_from=['201Z+', ''])
