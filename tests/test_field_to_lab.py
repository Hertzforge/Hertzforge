"""From field gauges to lab control points (`core.field_to_lab`).

The field case is the package's own BARC model driven by its demonstration
forces, so the truth at a point nobody "measured" is the model's own
response there, computed with every mode while the expansion uses only the
few its rule gives each band. The lab cases are random complex plants, since
a real one cannot see a conjugation error, against spectra built directly
from the signals' amplitudes.
"""

from __future__ import annotations

import numpy as np
import pytest
from scipy.stats import spearmanr

from hertzforge.core import field_to_lab as ftl
from hertzforge.core.compliance import rms
from hertzforge.core.drive_prediction import through
from hertzforge.core.field_to_lab import ModeRule
from hertzforge.core.matrix_checks import judge_lines
from hertzforge.core.modal_response import modal_response_density
from hertzforge.core.shapes import ShapeSet
from hertzforge.core.stress_scalars import von_mises
from hertzforge.core.transform import matrix_at
from hertzforge.demo import barc

BANDS = [(100.0, 230.0), (230.0, 400.0), (400.0, 540.0), (540.0, 800.0),
         (800.0, 1300.0), (1300.0, 1900.0)]
RULE = ModeRule(nearest=8)


def _response(phi, modal):
    """The response density at DOFs of shapes `phi`, every mode in it."""
    return through(np.broadcast_to(phi, (len(modal), *phi.shape)), modal)


def _asd(density):
    return np.real(np.einsum('lii->li', density))


@pytest.fixture(scope='module')
def field():
    """The BARC under its demonstration forces: (lines, modal acceleration
    density, shapes at 59 tri-axial candidates, mode frequencies, set)."""
    shapes = barc.build().eigensolution(maximum_frequency=2000.0)
    shapes.damping[:] = barc.DAMPING
    geometry = barc.geometry()
    inch = np.asarray(geometry.node_xyz) / 0.0254

    def near(point):
        away = ((inch - np.array(point)) ** 2).sum(axis=1)
        return int(geometry.node_id[np.argmin(away)])

    drives = [f'{near(p)}{d}' for p in barc.DRIVES.values() for d in barc.inward(p)]
    psd = modal_response_density(barc.force_cpsd(drives), shapes)
    n = shapes.num_shapes
    f = np.asarray(psd.abscissa)
    modal = np.asarray(psd.ordinate).T.reshape(len(f), n, n)
    keep = (f >= 100) & (f <= 1900) & (f % 2 == 0)
    points = np.random.default_rng(0).uniform([-3, -3, 0], [3, 5, 3], (60, 3))
    nodes = list(dict.fromkeys(near(p) for p in points))
    phi = np.stack([matrix_at(shapes, [f'{k}{a}+' for a in 'XYZ']).values for k in nodes])
    return f[keep], modal[keep], phi, np.asarray(shapes.frequency), shapes


def _split(phi, points):
    """The shapes at the points, and at the candidates left over."""
    held = np.setdiff1d(np.arange(len(phi)), points)
    return phi[list(points)].reshape(-1, phi.shape[2]), phi[held].reshape(-1, phi.shape[2])


def _held_out(field, count, **options):
    _f, _modal, phi, modes, _shapes = field
    return _expanded(field, ftl.choose_points(phi, count, modes, BANDS, RULE), **options)


def _expanded(field, choice, **options):
    """The expansion from the points chosen to the candidates left over, and
    its true rms error there by band."""
    f, modal, phi, modes, _shapes = field
    gauges, targets = _split(phi, choice.points)
    out = ftl.expand(f, _response(gauges, modal), gauges, targets, modes, BANDS, RULE,
                     allowed_db=3.0, points=np.repeat(choice.points, 3), **options)
    error = 10 * np.log10(_asd(out.density) / _asd(_response(targets, modal)))
    by_band = np.array([np.sqrt(np.mean(error[(f >= low) & (f < high)] ** 2))
                        for low, high in BANDS])
    return out, by_band


# ---- modes and bands ------------------------------------------------------------

def test_a_rule_picks_the_modes_near_a_band():
    modes = [0.0, 0.0, 50.0, 120.0, 180.0, 390.0, 900.0]
    assert ModeRule(factor=2.0).pick(modes, 100, 200).tolist() == [0, 1, 2, 3, 4, 5]
    assert ModeRule(factor=1.0, rigid=False).pick(modes, 100, 200).tolist() == [3, 4]
    # by ratio 390 Hz is 1.95 from 200, and 50 Hz is 2 from 100
    assert ModeRule(nearest=3).pick(modes, 100, 200).tolist() == [0, 1, 3, 4, 5]
    for bad in ({}, {'factor': 2.0, 'nearest': 3}, {'factor': 0.5}, {'nearest': 0},
                {'nearest': 2.5}):
        with pytest.raises(ValueError):
            ModeRule(**bad)


def test_a_line_on_an_edge_two_bands_share_belongs_to_the_upper():
    f = np.arange(0.0, 41.0, 10.0)
    first, second = ftl._band_lines(f, [(10.0, 20.0), (20.0, 40.0)])
    assert first.tolist() == [1]
    assert second.tolist() == [2, 3, 4]


# ---- the expansion ----------------------------------------------------------------

def test_expansion_is_exact_when_the_band_holds_every_mode():
    """Complex shapes, complex cross terms: the target's matrix, phase and
    all, to rounding. The truth is built from the modal amplitudes."""
    rng = np.random.default_rng(1)
    f = np.linspace(10, 20, 6)

    def complex_normal(*shape):
        return rng.normal(size=shape) + 1j * rng.normal(size=shape)

    field_shapes, target_shapes = complex_normal(6, 3), complex_normal(4, 3)
    q = complex_normal(len(f), 3, 5)                    # five averages

    def density(phi):
        x = phi @ q
        return np.einsum('lak,lbk->lab', x.conj(), x)

    out = ftl.expand(f, density(field_shapes), field_shapes, target_shapes,
                     [12.0, 15.0, 18.0], [(10, 20)], ModeRule(nearest=3), allowed_db=1.0,
                     points=range(6))
    np.testing.assert_allclose(out.density, density(target_shapes), rtol=1e-9)
    assert out.check.limit == 20.0
    assert np.nanmax(np.abs(out.check.error_db)) < 1e-6
    for caution in ftl.CAUTIONS:
        assert caution in out.notes


def test_held_out_points_are_predicted_where_the_gauges_carry_the_modes(field):
    """Eight tri-axials against the 14 modes each band uses of the 21 there
    are. Measured 0.03, 0.25 and 0.43 dB rms in the three lowest bands, where
    the modes left out are far away; bounded at 1 dB."""
    out, held = _held_out(field, 8)
    assert [len(fit.modes) for fit in out.bands] == [14] * 6
    assert all(fit.refused is None and np.isfinite(fit.condition) for fit in out.bands)
    assert held[:3].max() < 1.0
    assert out.check.judged_db[:3].max() < 1.0


@pytest.mark.parametrize('count, leave_out', [(8, 'point'), (8, 'channel'), (6, 'channel')])
def test_the_left_out_error_ranks_the_bands_as_the_held_out_error_does(field, count,
                                                                       leave_out):
    out, held = _held_out(field, count, leave_out=leave_out)
    # measured 0.94 each time over the six bands; 0.8 is one-sided p < 0.05
    assert spearmanr(out.check.judged_db, held).statistic > 0.8


def test_with_no_point_to_spare_the_check_reads_high_and_not_low(field):
    """Six points chosen by effective independence carry the 14 modes with
    18 channels; five do so badly, and leaving one out reads 3.7 to 7 dB
    where the true error is 0.07 to 3.4. It ranks nothing (0.26), and it
    errs toward refusing."""
    out, held = _held_out(field, 6)
    assert (out.check.judged_db > held).all()
    assert out.check.limit == BANDS[0][0]


def test_the_model_stops_at_the_first_band_with_a_gauge_past_the_allowed_error(field):
    """The fourth band and the sixth read under 3 dB over their gauges
    together and hold a gauge that does not: the limit is the fourth's low
    edge."""
    out, _held = _held_out(field, 8, leave_out='channel')
    judged = out.check.judged_db
    assert judged[4] > 3.0 > judged[5] and judged[3] < 3.0 < out.check.band_db[3].max()
    assert out.check.status == ('pass',) * 3 + ('fail',) * 3
    assert out.check.limit == BANDS[3][0]
    assert '540 to 800' in out.check.reason
    worst = _held_out(field, 8, leave_out='channel', statistic='worst')[0].check
    assert (worst.judged_db >= judged).all()


def test_the_check_names_the_gauge_that_missed_in_every_band_and_by_how_much(field):
    out, _true = _held_out(field, 8)
    check = out.check
    assert ftl.FAIL in check.status and ftl.PASS in check.status
    for k, (name, error, over) in enumerate(check.worst):
        assert error == np.nanmax(check.band_db[k])
        assert check.band_db[k][check.gauges.index(name)] == error
        assert over == pytest.approx(error - 3.0)
        assert (over > 0) == (check.status[k] == ftl.FAIL)


def _nearly_alike(likeness, gain=0.03, seed=0, weak=1.0, scale=1.0, allowed_db=3.0):
    """Ten triaxial gauges and four modes, the last two `likeness` apart at the gauges and
    unrelated at the targets, each gauge read with its own error of `gain`: the expansion, and
    how far its worst target is off, dB. `weak` divides the last mode at the
    gauges alone; `scale` multiplies its shape at both, the motion as it was; `likeness` None
    leaves the modes unrelated."""
    rng = np.random.default_rng(seed)
    phi = rng.standard_normal((10, 3, 4))
    if likeness is not None:
        phi[:, :, 3] = phi[:, :, 2] + likeness * rng.standard_normal((10, 3))
    phi, target = phi.reshape(-1, 4), rng.standard_normal((6, 4))
    phi[:, 3] /= weak
    size = np.array([1.0, 1.0, 1.0, scale])
    f = np.arange(5.0, 51.0)
    z = rng.standard_normal((len(f), 4, 50)) + 1j * rng.standard_normal((len(f), 4, 50))
    modal = np.einsum('lia,lja->lij', z.conj(), z) / 50
    read = 1 + gain * rng.standard_normal(30)
    out = ftl.expand(f, _response(phi, modal) * read[:, None] * read, phi * size,
                     target * size,
                     [10.0, 20.0, 30.0, 40.0], [(5, 50)], ModeRule(factor=1.0), allowed_db=allowed_db,
                     points=np.repeat(range(10), 3))
    off = 10 * np.log10(_asd(out.density).sum(0) / _asd(_response(target, modal)).sum(0))
    return out, float(np.abs(off).max())


def test_modes_the_gauges_barely_tell_apart_are_found_though_the_check_passes():
    out, off = _nearly_alike(1e-6)
    assert out.check.status == (ftl.PASS,) and off > 50.0
    assert out.bands[0].refused is None and out.bands[0].condition > 1e6
    (found,) = out.poorly_conditioned
    assert found is out.bands[0]
    said = ' '.join(out.notes)
    assert f'condition number of the fit is {out.bands[0].condition:.3g}' in said
    assert 'cannot see it' in said


def test_modes_well_told_apart_have_their_condition_written_and_nothing_found(field):
    out, off = _nearly_alike(1.0)
    assert out.poorly_conditioned == () and off < 1.0
    assert f'{max(out.bands[0].target_gain):.3g} times' in ' '.join(out.notes)
    assert f'condition number of the fit is {out.bands[0].condition:.3g}' in ' '.join(out.notes)
    for count in (8, 12, 16):
        assert _held_out(field, count)[0].poorly_conditioned == ()


def test_the_gain_allowed_falls_with_the_error_allowed():
    assert ftl.gain_allowed(3.0, 0.05) == pytest.approx((10 ** 0.15 - 1) / 0.05)
    assert ftl.gain_allowed(1.0, 0.05) < ftl.gain_allowed(3.0, 0.05) < ftl.gain_allowed(6.0, 0.05)
    assert ftl.gain_allowed(3.0, 0.1) == pytest.approx(ftl.gain_allowed(3.0, 0.05) / 2)
    # 3 % at the gauges, 1 dB allowed: what is found at 3 dB is found at 1 dB too
    found = {db: [bool(_nearly_alike(0.03, seed=k, allowed_db=db)[0].poorly_conditioned)
                  for k in range(20)] for db in (3.0, 1.0)}
    assert all(strict >= loose for strict, loose in zip(found[1.0], found[3.0], strict=True))
    assert sum(found[1.0]) > sum(found[3.0])
    for bad in (0.0, -1.0, np.nan):
        with pytest.raises(ValueError, match='gauge error'):
            ftl.gain_allowed(3.0, bad)


@pytest.mark.parametrize('scale', [1e-3, 50.0])
def test_the_gain_does_not_depend_on_how_a_mode_is_scaled(scale):
    plain, off = _nearly_alike(None)
    other, same = _nearly_alike(None, scale=scale)
    np.testing.assert_allclose(other.density, plain.density, rtol=1e-9)
    assert other.bands[0].condition > 20 * plain.bands[0].condition and off == pytest.approx(same)
    assert other.bands[0].gain == pytest.approx(plain.bands[0].gain)
    np.testing.assert_allclose(other.bands[0].target_gain, plain.bands[0].target_gain)
    assert plain.poorly_conditioned == other.poorly_conditioned == ()


def test_a_mode_weak_at_the_gauges_and_not_at_the_targets_is_found():
    for seed in range(10):
        out, _off = _nearly_alike(None, gain=0.1, seed=seed, weak=50.0)
        assert out.bands[0].condition < 200 and out.poorly_conditioned == out.bands


def test_the_gain_is_the_error_at_a_target_for_errors_at_the_gauges_unrelated():
    out, _off = _nearly_alike(0.3)
    rng = np.random.default_rng(3)
    phi = rng.standard_normal((30, 4))
    target = rng.standard_normal((6, 4))
    t = target @ np.linalg.pinv(phi)
    error = 0.05 * rng.standard_normal((30, 200000))
    np.testing.assert_allclose((t @ error).std(axis=1), 0.05 * np.linalg.norm(t, axis=1), rtol=0.01)
    fit = out.bands[0]
    assert max(fit.target_gain) <= fit.gain and len(fit.target_gain) == 6


def test_a_band_with_fewer_gauges_than_modes_is_refused(field):
    f, modal, phi, modes, _shapes = field
    gauges, targets = phi[[3, 20, 40]].reshape(-1, len(modes)), phi[5]      # 9 channels
    s = _response(gauges, modal)
    bands = [(100.0, 230.0), (1300.0, 1900.0)]
    rule = ModeRule(factor=1.15, rigid=False)
    at = {'allowed_db': 3.0, 'points': np.repeat([3, 20, 40], 3)}
    out = ftl.expand(f, s, gauges, targets, modes, bands, rule, **at)
    assert [fit.refused for fit in out.bands] == [None, None]
    with pytest.raises(ValueError, match='9 gauges for 14 modes.*accept a regularized'):
        ftl.expand(f, s, gauges, targets, modes, bands, RULE, **at)
    fitted = ftl.expand(f, s, gauges, targets, modes, bands, RULE, regularize=1e-3, **at)
    assert [fit.weight for fit in fitted.bands] == [1e-3, 1e-3]
    assert [fit.condition for fit in fitted.bands] == [np.inf, np.inf]
    assert any('Tikhonov weight 0.001' in note for note in fitted.notes)


def test_one_refused_band_leaves_the_others_and_takes_the_zone_level():
    f = np.arange(10.0, 41.0, 1.0)
    rng = np.random.default_rng(2)
    phi, target = rng.normal(size=(3, 4)), rng.normal(size=(2, 4))
    modes = [15.0, 28.0, 30.0, 32.0]
    s = np.broadcast_to(phi @ phi.T, (len(f), 3, 3))
    # the upper band has the three modes and one gauge short of a check
    out = ftl.expand(f, s, phi, target, modes, [(10, 20), (25, 35)],
                     ModeRule(factor=1.0), allowed_db=100.0, points='abc')
    assert out.check.limit == 25.0
    assert 'was not checked' in out.check.reason
    out = ftl.expand(f, s[:, :2, :2], phi[:2], target, modes, [(10, 20), (25, 35)],
                     ModeRule(factor=1.0), allowed_db=100.0, points='ab')
    assert out.bands[0].refused is None
    assert '2 gauges for 3 modes' in out.bands[1].refused
    assert np.isnan(out.density[f >= 25]).all()
    zone = np.where(f <= 38, 7.0, np.nan)
    done = ftl.splice_zone_level(out, zone, limit=40.0)
    assert done.source[(f >= 10) & (f <= 20)].tolist() == ['model'] * 11
    assert set(done.source[(f > 20) & (f <= 38)]) == {'zone'}
    assert done.source[f > 38].tolist() == ['none'] * 2
    assert np.isnan(done.density[f > 38]).all()
    assert any('past the 25 Hz' in note for note in done.notes)


def test_above_the_limit_a_target_has_its_zone_level_and_no_coherence(field):
    out, _held = _held_out(field, 8)
    f, count = out.frequency, len(out.targets)
    zone = np.outer(np.ones(len(f)), np.arange(1.0, count + 1))
    done = ftl.splice_zone_level(out, zone)
    above = f >= out.check.limit
    assert out.check.limit == 540.0
    assert (done.source == np.where(above, 'zone', 'model')).all()
    np.testing.assert_array_equal(done.density[above],
                                  np.broadcast_to(np.diag(zone[0]), (above.sum(), count, count)))
    np.testing.assert_array_equal(done.density[~above], out.density[~above])
    last = np.flatnonzero(~above)[-1]
    np.testing.assert_allclose(done.step_db, 10 * np.log10(zone[0] / _asd(out.density)[last]))
    with pytest.raises(ValueError, match='zone level is'):
        ftl.splice_zone_level(out, zone[:, :2])


def test_a_field_matrix_that_cannot_be_read_names_the_cause():
    f = np.arange(10.0, 21.0)
    phi = np.random.default_rng(3).normal(size=(4, 2))
    good = np.broadcast_to(np.eye(4, dtype=complex), (len(f), 4, 4))
    named = {'gauges': ['1X+', '2X+', '3X+', '4X+']}

    def run(s, shapes=phi, bands=((10, 20),)):
        return ftl.expand(f, s, shapes, phi, [12.0, 15.0], bands, ModeRule(nearest=2),
                          allowed_db=3.0, **named)

    run(good)
    dead = good.copy()
    dead[:, 2, 2] = 0
    with pytest.raises(ValueError, match='no power at 3X'):
        run(dead)
    holed = good.copy()
    holed[4, 1, 1] = np.nan
    with pytest.raises(ValueError, match=r'not a number at 2X\+ against 2X\+, 14 Hz'):
        run(holed)
    impossible = good.copy()
    impossible[3, 0, 1] = impossible[3, 1, 0] = 2.0
    with pytest.raises(ValueError, match='not realizable at 1 line, the first at 13 Hz'):
        run(impossible)
    with pytest.raises(ValueError, match='no value at row 2'):
        run(good, np.where(np.arange(4)[:, None] == 1, np.nan, phi))
    with pytest.raises(ValueError, match='no band'):
        run(good, bands=())
    with pytest.raises(ValueError, match='without overlapping'):
        run(good, bands=((10, 16), (15, 20)))
    with pytest.raises(ValueError, match='no line in the bands'):
        run(good, bands=((50, 60),))


# ---- the shapes and the points ------------------------------------------------------

def test_shapes_are_compared_at_the_gauges(field):
    shapes = field[4]
    dofs = [f'{k}{a}+' for k in (10, 900, 2500, 4000) for a in 'XYZ']
    elastic = np.flatnonzero(np.asarray(shapes.frequency) > 0)[:4]
    matrix = matrix_at(shapes, dofs).values.T[elastic]
    # the first test mode is right, turned over; the second is a mixture
    test = matrix.copy()
    test[0] *= -3.0
    test[1] = matrix[1] / np.linalg.norm(matrix[1]) + matrix[2] / np.linalg.norm(matrix[2])
    tested = ShapeSet(shapes.frequency[elastic] * 1.02, np.full(4, 0.01), dofs, test)
    read = ftl.compare_shapes(tested, shapes, dofs)
    assert read.dofs == 12
    assert read.best[0] == elastic[0]
    assert read.best_mac[0] == pytest.approx(1.0)
    assert read.frequency_percent[0] == pytest.approx(100 * (1 / 1.02 - 1))
    assert read.below(0.95) == [1]
    with pytest.raises(ValueError, match='second shape set has no 999999X'):
        ftl.compare_shapes(ShapeSet([1.0], [0.01], ['999999X+'], [[1.0]]), shapes,
                           ['999999X+'])


def test_effective_independence_beats_a_random_choice_on_average(field):
    """Over twenty seeds, the mean of the logarithm of the condition number
    (it spans decades) and the held-out error in the lowest bands."""
    f, modal, phi, modes, _shapes = field
    few = f <= 540
    bands = BANDS[:3]
    chosen = ftl.choose_points(phi, 6, modes, bands, RULE)
    drawn = [ftl.random_points(phi, 6, modes, bands, RULE, seed=k) for k in range(20)]
    assert len({choice.points for choice in drawn}) == 20

    def error(choice):
        gauges, targets = _split(phi, choice.points)
        out = ftl.expand(f[few], _response(gauges, modal[few]), gauges, targets, modes, bands,
                         RULE, allowed_db=3.0, points=np.repeat(choice.points, 3))
        db = 10 * np.log10(_asd(out.density) / _asd(_response(targets, modal[few])))
        return np.sqrt(np.nanmean(db ** 2))

    condition = np.array([np.log10(choice.band_condition) for choice in drawn])
    assert (np.log10(chosen.band_condition) < condition.mean(axis=0)).all()
    assert error(chosen) < np.mean([error(choice) for choice in drawn])


def test_gauges_and_controls_share_no_point(field):
    _f, _modal, phi, modes, _shapes = field
    allowed = np.arange(len(phi)) < 30
    gauges, controls = ftl.choose_gauges_and_controls(phi, 6, 5, modes, BANDS[:2], RULE,
                                                      control_allowed=allowed)
    assert len(gauges.points) == 6 and len(controls.points) == 5
    assert not set(gauges.points) & set(controls.points)
    assert max(controls.points) < 30
    # single directions: too few for the modes is said, not hidden
    single = ftl.choose_points(phi[:, 1], 5, modes, BANDS[:1], ModeRule(nearest=8, rigid=False))
    assert len(single.points) == 5
    assert len(single.planned) == 5 < len(single.modes)
    assert single.band_condition == (np.inf,)
    holed = phi.copy()
    holed[gauges.points[0]] = np.nan
    assert gauges.points[0] not in ftl.choose_points(holed, 6, modes, BANDS[:2], RULE).points


# ---- the lab preview --------------------------------------------------------------------

F = np.arange(20.0, 60.0)


def _signals(rng, channels, averages=12):
    """A realizable matrix with complex cross terms, from amplitudes."""
    x = (rng.normal(size=(len(F), channels, averages))
         + 1j * rng.normal(size=(len(F), channels, averages)))
    return np.einsum('lak,lbk->lab', x.conj(), x) / averages


def _plant(rng, gauges, drives):
    return (rng.normal(size=(len(F), gauges, drives))
            + 1j * rng.normal(size=(len(F), gauges, drives)))


@pytest.mark.parametrize('method', ['pseudo_inverse', 'scaled'])
def test_a_square_plant_reproduces_its_target_at_the_controls(method):
    """And the drives are the ones that made it, so the other gauges read
    what those drives give there."""
    rng = np.random.default_rng(4)
    h = _plant(rng, 5, 3)
    h[:, :3] += 6 * np.eye(3)                           # well conditioned at the controls
    drives = _signals(rng, 3)
    everything = through(h, drives)
    out = ftl.preview_lab_test(F, h, everything[:, :3, :3], [0, 1, 2], method,
                               field=everything)
    np.testing.assert_allclose(out.control_response, everything[:, :3, :3], atol=1e-10)
    np.testing.assert_allclose(out.drive, drives, atol=1e-10)
    np.testing.assert_allclose(out.drive_rms, [rms(F, _asd(drives)[:, k]) for k in range(3)])
    assert out.others == (3, 4)
    assert out.gauge_error.rms_db.max() < 1e-8
    assert out.gauge_error.share_within_db == out.gauge_error.share_within_percent == 1.0
    assert out.realizable.realizable
    assert out.condition.max() < 10
    assert set(ftl.CAUTIONS) <= set(out.notes)


def test_scaling_counts_a_quiet_control_as_much_as_a_loud_one():
    """More controls than drives, one of them 40 dB down: the plain inverse
    lets it go, the scaled one does not."""
    rng = np.random.default_rng(5)
    h = _plant(rng, 4, 2)
    size = np.array([1.0, 1.0, 1.0, 0.01])
    s = _signals(rng, 4) * size[:, None] * size
    h = h * np.array([1.0, 1.0, 1.0, 0.1])[:, None]
    quiet = {m: ftl.preview_lab_test(F, h, s, range(4), m).control_error.rms_db[3]
             for m in ('pseudo_inverse', 'scaled')}
    assert quiet['scaled'] < quiet['pseudo_inverse'] - 3.0


def test_regularization_lowers_the_drive_and_raises_the_control_error():
    """Two drives that reach the controls nearly alike. The heavier the
    weight, the less drive and the more error; each step is read, so the
    price is stated and not assumed."""
    rng = np.random.default_rng(6)
    h = _plant(rng, 3, 3)
    h[:, :, 1] = h[:, :, 0] + 0.01 * h[:, :, 1]
    s = _signals(rng, 3)
    plain = ftl.preview_lab_test(F, h, s, range(3), 'pseudo_inverse')
    read = [ftl.preview_lab_test(F, h, s, range(3), 'tikhonov', weight=w)
            for w in (1e-6, 1e-4, 1e-2)]
    total = [np.linalg.norm(p.drive_rms) for p in (plain, *read)]
    error = [ftl._root_mean_square(p.control_error.error_db) for p in (plain, *read)]
    assert (np.diff(total) < 0).all() and total[-1] < 0.1 * total[0]
    assert (np.diff(error) > 0).all() and error[0] < 1e-6
    assert read[1].parameters == {'weight': 1e-4}


def test_a_lines_weight_is_a_share_of_that_lines_largest_singular_value():
    """lambda = weight * ||H^H H||, line by line: against the normal
    equations, on a plant whose level runs over four decades."""
    rng = np.random.default_rng(7)
    h = _plant(rng, 4, 3) * np.logspace(-2, 2, len(F))[:, None, None]
    got = ftl._tikhonov(h, 0.02)
    for line, matrix in enumerate(h):
        gram = matrix.conj().T @ matrix
        lam = 0.02 * np.linalg.norm(gram, 2)
        np.testing.assert_allclose(
            got[line], np.linalg.solve(gram + lam * np.eye(3), matrix.conj().T), rtol=1e-9)
    assert (ftl._tikhonov(np.zeros((1, 2, 2)), 0.1) == 0).all()


def test_the_iteration_keeps_the_levels_and_takes_its_own_cross_terms():
    """Its cross terms come from the plant, so two targets alike in their
    autospectra alone give one drive matrix; and on controls whose cross
    terms the drives cannot make, it meets the levels better than the
    single Tikhonov solve does."""
    rng = np.random.default_rng(8)
    h = _plant(rng, 6, 3)
    s = _signals(rng, 6, averages=2)
    diagonal = s * np.eye(6)
    one, other = (ftl.estimate_drives(h, target, 'iterative_tikhonov')
                  for target in (s, diagonal))
    np.testing.assert_allclose(one, other)
    assert judge_lines(F, one, 'abc').realizable
    error = {m: ftl._root_mean_square(
        ftl.preview_lab_test(F, h, s, range(6), m).control_error.error_db)
        for m in ('tikhonov', 'iterative_tikhonov')}
    assert error['iterative_tikhonov'] < error['tikhonov']
    # one pass is the plant's own coherence under equal independent drives
    made = through(h, np.broadcast_to(np.eye(3), (len(F), 3, 3)))
    level = np.sqrt(_asd(s) / _asd(made))
    np.testing.assert_allclose(
        ftl.estimate_drives(h, s, 'iterative_tikhonov', iterations=1),
        through(ftl._tikhonov(h, ftl.TIKHONOV), level[:, :, None] * made * level[:, None, :]))


@pytest.mark.parametrize('method', ftl.METHODS)
def test_every_method_gives_realizable_drives_on_a_barc_lab_setup(field, method):
    """The field expanded to controls nobody measured, spliced, and made the
    target of a lab test with other drives: the chain end to end."""
    f, modal, phi, modes, shapes = field
    gauges, controls = ftl.choose_gauges_and_controls(phi, 8, 3, modes, BANDS[:3], RULE)
    at = phi[list(gauges.points)].reshape(-1, len(modes))
    control = phi[list(controls.points)].reshape(-1, len(modes))
    band = f < 540
    out = ftl.expand(f[band], _response(at, modal[band]), at, control, modes, BANDS[:3], RULE,
                     allowed_db=3.0, points=np.repeat(gauges.points, 3))
    target = ftl.splice_zone_level(out, np.ones(band.sum()))
    assert set(target.source) == {'model'}
    terms = shapes.modal_frf(f[band], power=2)
    everywhere = np.vstack([control, at])
    push = phi[[2, 9, 17, 33]].reshape(-1, len(modes))[[0, 1, 4, 5, 8, 9]]
    plant = np.einsum('gr,rl,dr->lgd', everywhere, terms, push)
    truth = _response(everywhere, modal[band])
    seen = ftl.preview_lab_test(f[band], plant, target.density, range(9), method, field=truth)
    assert seen.realizable.realizable
    assert seen.drive.shape == (band.sum(), 6, 6)
    assert np.isfinite(seen.drive_rms).all() and (seen.drive_rms > 0).all()
    assert len(seen.gauge_error.rows()) == 24
    assert seen.control_error.judged == 9
    assert any('9 controls for 6 drives' in note for note in seen.notes)


def test_a_preview_refuses_what_it_cannot_read():
    rng = np.random.default_rng(9)
    h, s = _plant(rng, 3, 2), _signals(rng, 2)
    with pytest.raises(ValueError, match='the method is one of'):
        ftl.preview_lab_test(F, h, s, [0, 1], 'truncated')
    for controls in ([0, 0], [0, 3], [-1, 0], []):
        with pytest.raises(ValueError, match='controls'):
            ftl.preview_lab_test(F, h, s, controls, 'scaled')
    with pytest.raises(ValueError, match='weight'):
        ftl.preview_lab_test(F, h, s, [0, 1], 'tikhonov', weight=0.0)
    with pytest.raises(ValueError, match='passes'):
        ftl.preview_lab_test(F, h, s, [0, 1], 'iterative_tikhonov', iterations=0)
    holed = h.copy()
    holed[2, 1, 0] = np.nan
    with pytest.raises(ValueError, match='gauge 2 over drive 1, 22 Hz'):
        ftl.preview_lab_test(F, holed, s, [0, 1], 'scaled')
    dead = s.copy()
    dead[:, 1] = dead[:, :, 1] = 0
    with pytest.raises(ValueError, match='the target has no power at gauge 2'):
        ftl.preview_lab_test(F, h, dead, [0, 1], 'scaled')


# ---- the error report and stress --------------------------------------------------------

def test_the_report_reads_known_errors():
    wanted = _signals(np.random.default_rng(10), 3)
    gain = np.sqrt([2.0, 0.5, 1.1])
    out = ftl.error_report(F, wanted * gain[:, None] * gain, wanted, gauges=['a', 'b', 'c'])
    db = 10 * np.log10([2.0, 0.5, 1.1])
    np.testing.assert_allclose(out.rms_db, np.abs(db))
    np.testing.assert_allclose(out.mean_db, db)
    np.testing.assert_allclose(out.cumulative_db, len(F) * np.abs(db))
    np.testing.assert_allclose(out.level_percent, 100 * (gain - 1))
    np.testing.assert_allclose(out.rms_wanted, [rms(F, _asd(wanted)[:, k]) for k in range(3)])
    # 3.0103 dB is outside 3 dB; +41 % and -29 % are outside 15 %
    assert out.lines_within.tolist() == [0.0, 0.0, 1.0]
    assert out.share_within_db == out.share_within_percent == pytest.approx(1 / 3)
    asd = _asd(wanted)
    np.testing.assert_allclose(out.sum_asd_db,
                               10 * np.log10((asd * gain ** 2).sum(1) / asd.sum(1)))
    size = np.abs(wanted)
    pairs = [(0, 1), (0, 2), (1, 2)]
    np.testing.assert_allclose(out.sum_csd_db, 10 * np.log10(
        sum(size[:, a, b] * gain[a] * gain[b] for a, b in pairs)
        / sum(size[:, a, b] for a, b in pairs)))
    assert out.rows()[2]['gauge'] == 'c'
    assert ftl.error_report(F, asd, wanted).sum_csd_db is None


def test_a_gauge_with_nothing_to_judge_is_not_a_pass():
    wanted = np.ones((len(F), 3))
    wanted[:, 1] = 0.0
    wanted[:, 2] = np.nan
    out = ftl.error_report(F, np.ones((len(F), 3)), wanted)
    assert out.judged == 1 and out.share_within_db == 1.0
    assert np.isnan(out.rms_db[1:]).all() and np.isnan(out.cumulative_db[1:]).all()
    assert sum('was not judged' in note for note in out.notes) == 2
    nothing = ftl.error_report(F, wanted[:, 1:], wanted[:, 1:])
    assert nothing.judged == 0
    assert np.isnan(nothing.share_within_db) and np.isnan(nothing.share_within_percent)
    # a level wanted and none made is all the error there is
    silent = ftl.error_report(F, np.zeros((len(F), 1)), np.ones((len(F), 1)))
    assert silent.rms_db[0] == np.inf and silent.share_within_db == 0.0


def test_rms_von_mises_is_the_time_average_of_the_stress():
    """Two modes moving at one frequency with a phase between them: the mean
    square over a cycle of the von Mises stress of the summed tensor,
    against the quadratic form with the modes' cross term."""
    rng = np.random.default_rng(11)
    shapes = rng.normal(size=(2, 4, 6))
    amplitude = np.array([1.0, 0.7 * np.exp(1j * 0.9)])
    angle = 2 * np.pi * np.arange(64) / 64
    motion = np.real(amplitude[:, None] * np.exp(1j * angle))
    stress = von_mises(np.einsum('ms,mlc->slc', motion, shapes))
    wanted = np.sqrt((stress ** 2).mean(axis=0))
    f = np.array([10.0, 11.0, 12.0])
    q = np.zeros((3, 2, 2), dtype=complex)
    q[1] = np.outer(amplitude.conj(), amplitude) / 2    # the mean square, on one line of 1 Hz
    np.testing.assert_allclose(ftl.rms_stress(f, q, shapes), wanted)
    one = shapes[:, :, 0]
    np.testing.assert_allclose(ftl.rms_stress(f, q, one), np.sqrt(
        (np.einsum('ms,ml->sl', motion, one) ** 2).mean(axis=0)))
    q[0] = np.nan
    with pytest.raises(ValueError, match='rigid-body'):
        ftl.rms_stress(f, q, shapes)


def test_level_and_stress_errors_are_different_questions():
    """A stiff mode that holds the acceleration and a soft one that holds the
    stress. The test makes the first at a quarter of its level and the
    second right: every gauge fails and the stress is right."""
    f = np.arange(10.0, 13.0)
    omega = 2 * np.pi * np.array([10.0, 1000.0])
    q = np.broadcast_to(np.diag([1.0, 1e-6]), (3, 2, 2))
    lab = np.broadcast_to(np.diag([1.0, 1e-6 / 16]), (3, 2, 2))
    phi = np.array([[0.1, 1.0], [0.2, -1.0]]) * omega ** 2
    levels = ftl.error_report(f, _response(phi, lab), _response(phi, q))
    assert levels.share_within_percent == 0.0
    shapes = np.ones((2, 3))
    out = ftl.stress_error(ftl.rms_stress(f, lab, shapes), ftl.rms_stress(f, q, shapes))
    assert out.share_within_db == 1.0 and out.judged == 3
    assert np.abs(out.error_db).max() < 0.01
    np.testing.assert_allclose(ftl.stress_error([2.0], [1.0]).error_db, 20 * np.log10(2))
    assert np.isnan(ftl.stress_error([1.0], [0.0]).share_within_db)


# ---- what the left-out check can tell ----------------------------------------------------

def _drawn(field, count, seed, **options):
    """`_held_out` for points drawn at random: the check, and the true error
    at the points left over by band."""
    _f, _modal, phi, modes, _shapes = field
    choice = ftl.random_points(phi, count, modes, BANDS, RULE, seed=seed)
    return _expanded(field, choice, **options)


@pytest.mark.parametrize('seed', [4, 13])
def test_leaving_out_one_channel_of_a_triaxial_point_reads_too_well(field, seed):
    """Two random layouts of eight triaxial gauges, exact shapes. In the
    lowest three bands the error left out by channel is under a third of the
    true one at points with no gauge; by point it is of its size."""
    out, held = _drawn(field, 8, seed)
    channel, _held = _drawn(field, 8, seed, leave_out='channel')
    assert out.check.leave_out == 'point' and channel.check.leave_out == 'channel'
    low = slice(0, 3)
    assert (channel.check.judged_db[low] < held[low] / 3).all()
    assert (out.check.judged_db[low] > held[low] / 2).all()
    assert any('optimistic' in note for note in channel.notes)
    assert not any('optimistic' in note for note in out.notes)


def test_a_point_left_out_is_predicted_by_the_other_points_alone():
    """Against the prediction written out, with complex shapes."""
    rng = np.random.default_rng(12)
    f = np.linspace(10, 20, 5)
    phi = rng.normal(size=(9, 2)) + 1j * rng.normal(size=(9, 2))
    x = rng.normal(size=(len(f), 9, 30)) + 1j * rng.normal(size=(len(f), 9, 30))
    s = np.einsum('lak,lbk->lab', x.conj(), x)
    labels = [f'{k}{a}+' for k in (7, 12, 30) for a in 'XYZ']
    out = ftl.leave_one_out(f, s, phi, [12.0, 15.0], [(10, 20)], ModeRule(nearest=2),
                            allowed_db=3.0, gauges=labels)
    assert out.points == ('7',) * 3 + ('12',) * 3 + ('30',) * 3
    rest, left = [0, 1, 2, 6, 7, 8], [3, 4, 5]
    t = phi[left] @ np.linalg.pinv(phi[rest])
    want = _asd(np.conj(t) @ s[np.ix_(range(5), rest, rest)] @ t.T)
    np.testing.assert_allclose(out.error_db[:, left], 10 * np.log10(want / _asd(s)[:, left]))
    # the points may be said, and have to be where the labels do not say them
    said = ftl.leave_one_out(f, s, phi, [12.0, 15.0], [(10, 20)], ModeRule(nearest=2),
                             allowed_db=3.0, points=np.repeat(['a', 'b', 'c'], 3))
    np.testing.assert_array_equal(said.error_db, out.error_db)
    with pytest.raises(ValueError, match="which point 'gauge 1' is at"):
        ftl.leave_one_out(f, s, phi, [12.0, 15.0], [(10, 20)], ModeRule(nearest=2),
                          allowed_db=3.0)
    with pytest.raises(ValueError, match='8 points for 9 gauges'):
        ftl.leave_one_out(f, s, phi, [12.0, 15.0], [(10, 20)], ModeRule(nearest=2),
                          allowed_db=3.0, points=range(8))
    with pytest.raises(ValueError, match='left out by'):
        ftl.leave_one_out(f, s, phi, [12.0, 15.0], [(10, 20)], ModeRule(nearest=2),
                          allowed_db=3.0, leave_out='axis')


def _partly_checked(**options):
    """Four gauges for three modes, the first two alike: each of those is
    predicted by the other, and nothing predicts the third or the fourth.
    The model's shapes at those two are a tenth of the true ones."""
    rng = np.random.default_rng(13)
    f = np.arange(5.0, 105.0, 5.0)
    true = np.array([[1.0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]])
    model = true * np.array([1, 1, 0.1, 0.1])[:, None]
    q = rng.normal(size=(len(f), 3, 9)) + 1j * rng.normal(size=(len(f), 3, 9))
    x = true @ q
    s = np.einsum('lak,lbk->lab', x.conj(), x)
    target = np.array([[0.1, 1.0, 1.0]])
    out = ftl.expand(f, s, model, target, [10, 20, 30], [(5, 100)], ModeRule(nearest=3),
                     allowed_db=1.0, gauges=['1X+', '2X+', '3X+', '4X+'], **options)
    y = target @ q
    return out, 10 * np.log10(_asd(out.density)[:, 0]
                              / np.real(np.einsum('lak,lak->l', y.conj(), y)))


def test_a_band_checked_at_some_gauges_alone_is_not_a_pass():
    out, error = _partly_checked()
    assert error.min() > 19.0                           # the target is 20 dB wrong
    check = out.check
    assert check.judged_db[0] < 1e-6                    # and the gauges read are exact
    assert check.status == ('checked in part',)
    assert check.unchecked == (('3X+', '4X+'),) and check.unchecked_share[0] == 0.5
    assert check.limit == 5.0
    assert 'checked in part' in check.reason and '3X+, 4X+' in check.reason
    accepted = _partly_checked(accept_in_part=[(5, 100)])[0]
    assert accepted.check.limit == 100.0 and accepted.check.status == ('checked in part',)
    assert 'accepted' in accepted.check.reason and '3X+, 4X+' in accepted.check.reason
    with pytest.raises(ValueError, match='5 to 50 Hz is not one of the bands'):
        _partly_checked(accept_in_part=[(5, 50)])


def test_every_gauge_has_to_pass_and_not_their_mean():
    """Nine good gauges and one 4 dB wrong: 1.3 dB rms, and not a pass."""
    rng = np.random.default_rng(14)
    f = np.arange(10.0, 21.0)
    phi = np.ones((10, 1))
    s = np.ones((len(f), 10, 10)) * (1 + 0j)
    gain = np.ones(10)
    gain[rng.integers(10)] = 10 ** (-4 / 20)
    s = s * gain[:, None] * gain
    out = ftl.leave_one_out(f, s, phi, [15.0], [(10, 20)], ModeRule(nearest=1), allowed_db=3.0,
                            points=range(10))
    assert out.judged_db[0] < 1.5 and out.status == ('fail',) and out.limit == 10.0
    assert f'gauge {np.argmin(gain) + 1}' in out.reason and '1 of 10 gauges' in out.reason


def test_the_model_stops_at_the_first_of_two_failing_bands():
    """Three bands, a passing one between two that no modes explain."""
    rng = np.random.default_rng(15)
    f = np.arange(10.0, 41.0)
    phi = rng.normal(size=(8, 2))
    s = np.tile(phi @ phi.T, (len(f), 1, 1)).astype(complex)
    for low, high in ((10, 20), (30, 41)):
        s[(f >= low) & (f < high)] = np.diag(10.0 ** rng.uniform(-3, 3, 8))
    out = ftl.leave_one_out(f, s, phi, [15.0, 35.0], [(10, 20), (20, 30), (30, 40)],
                            ModeRule(nearest=2), allowed_db=3.0, points=range(8))
    assert out.status == ('fail', 'pass', 'fail')
    assert out.limit == 10.0 and out.reason.startswith('10 to 20 Hz')


def test_a_gauge_judged_on_part_of_a_band_passes_only_above_the_share_asked():
    f = np.arange(10.0, 20.0)
    s = np.ones((10, 4, 4), dtype=complex)
    s[:3, 2] = s[:3, :, 2] = 0.0                        # one gauge silent on 3 of 10 lines

    def check(**options):
        return ftl.leave_one_out(f, s, np.ones((4, 1)), [15.0], [(10, 20)],
                                 ModeRule(nearest=1), allowed_db=30.0, points='abcd', **options)

    out = check()
    assert out.lines_judged[0].tolist() == [1.0, 1.0, 0.7, 1.0]
    assert out.status == ('checked in part',) and out.limit == 10.0
    assert out.unchecked == (('gauge 3',),) and '70 percent' in out.reason
    assert check(least_lines=0.7).status == ('pass',)
    assert check(least_lines=0.71).status == ('checked in part',)
    for bad in (0.0, 1.1, np.nan):
        with pytest.raises(ValueError, match='share of lines'):
            check(least_lines=bad)


def test_the_error_report_says_how_much_of_each_gauge_was_judged():
    wanted = np.full((20, 2), np.nan)
    wanted[:, 0] = 1.0
    wanted[0, 1] = 1.0
    f = np.arange(20.0, 40.0)
    out = ftl.error_report(f, np.ones((20, 2)), wanted, gauges=['a', 'b'])
    assert out.lines_judged.tolist() == [1.0, 0.05]
    assert out.judged == 2 and out.share_within_db == out.share_within_percent == 0.5
    assert out.rows()[1]['lines_judged'] == 0.05
    assert any(note.startswith('b was judged on 1 of 20 lines') for note in out.notes)
    assert ftl.error_report(f, np.ones((20, 2)), wanted, least_lines=0.05).share_within_db == 1.0
    preview = ftl.preview_lab_test(f, np.ones((20, 2, 1)), np.ones((20, 1, 1)), [0], 'scaled',
                                   field=wanted, least_lines=0.05)
    assert preview.gauge_error.share_within_db == 1.0


def test_no_band_passed_on_twenty_random_layouts_is_wrong(field):
    """Exact shapes, eight triaxial points drawn at random, 120 bands. Judged
    by the rms over the gauges, 5 of the 60 bands within 3 dB by point have a
    true error over 3 dB, and 16 of 82 by channel. Judged gauge by gauge, as
    a pass is, none of the 35 does."""
    f, modal, *rest = field
    # every fifth line, for time: 6 of 61, 15 of 81 and none of 35
    field = (f[::5], modal[::5], *rest)
    by_point, by_channel, true, passed = [], [], [], []
    for seed in range(20):
        out, held = _drawn(field, 8, seed)
        by_point.append(out.check.judged_db)
        by_channel.append(_drawn(field, 8, seed, leave_out='channel')[0].check.judged_db)
        true.append(held)
        passed.append([state == 'pass' for state in out.check.status])
    by_point, by_channel, true, passed = map(np.array, (by_point, by_channel, true, passed))
    missed = [np.sum((read <= 3.0) & (true > 3.0)) for read in (by_point, by_channel)]
    assert missed[0] < missed[1] / 2
    assert passed.sum() > 20 and not (passed & (true > 3.0)).any()
    # from band to band of a layout the two go together
    assert np.median([spearmanr(a, b).statistic for a, b in zip(by_point, true)]) > 0.8


def test_unrelated_points_mapped_read_under_the_threshold_of_the_fields_averages():
    """What a mapped matrix's count means: a fixed linear map keeps the averages of an estimate,
    so two mapped points with nothing in common stand over `coherence_threshold` as often as two
    gauges would, 5 percent at a confidence of 0.95. Each line here is an estimate of its own."""
    from hertzforge.core.reference_matrix import coherence_threshold

    rng = np.random.default_rng(7)
    lines, averages, modes = 8000, 12, 3
    x = rng.normal(size=(2, lines, modes, averages))
    q = x[0] + 1j * x[1]
    modal = np.einsum('lia,lja->lij', np.conj(q), q) / averages
    field = rng.normal(size=(6, modes))
    # the targets each follow one mode, and the modes are unrelated
    target = np.eye(modes)
    out = ftl.expand(np.arange(1.0, lines + 1), field @ modal @ field.T, field, target,
                     [10.0, 20.0, 30.0], [(1.0, lines)], ModeRule(nearest=3), allowed_db=3.0,
                     leave_out='channel')
    s = out.density
    coherence = np.abs(s[:, 0, 1]) ** 2 / np.real(s[:, 0, 0] * s[:, 1, 1])
    over = (coherence > coherence_threshold(averages)).mean()
    # four standard deviations of a share of 8000 lines
    assert abs(over - 0.05) < 4 * np.sqrt(0.05 * 0.95 / lines)
