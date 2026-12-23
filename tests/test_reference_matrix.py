"""A multi-shaker reference derived from records: the average, the two
level methods, the cross-term rules and their repairs, and the file."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.averaging import Averaging
from hertzforge.core.data import HARDWARE, SIM, Specification, TimeHistory
from hertzforge.core.matrix_checks import judge_lines, made_realizable
from hertzforge.core.reference_matrix import (
    ANNEX_EXPONENT,
    CROSS_INDEPENDENT,
    CROSS_NONE,
    MIL_STD_810H_527,
    RecordMatrix,
    coherence_threshold,
    coherency,
    derive,
    derive_annex,
    derive_limit_rebuild,
    from_levels,
    independent_drive_coherency,
    reduced_cross_terms,
)
from hertzforge.io import native, reference_convert

F = np.arange(0.0, 101.0, 5.0)
NAMES = ('1X+', '2Y+', '3Z+')
#: long averages, so that no coherence here is under the noise threshold
MANY = 1e6
#: a test as long as the service with no margin: levels are the average
SAME = {'exponent': ANNEX_EXPONENT, 'service_seconds': 60.0, 'test_seconds': 60.0,
        'margin_db': 0.0}


def _matrix(seed=0, n=3, lines=F.size):
    """A positive definite Hermitian matrix per line, complex cross terms."""
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(lines, n, 6)) + 1j * rng.normal(size=(lines, n, 6))
    return np.einsum('kia,kja->kij', np.conj(x), x)


def _record(matrix, averages=MANY, weight=1.0, **more):
    more.setdefault('unit', 'g')
    return RecordMatrix(F, matrix, NAMES[:matrix.shape[1]], averages, weight, **more)


def _db(ratio):
    return 10 * np.log10(ratio)


# ---- the average and the annex's method -------------------------------------

def test_scaled_copies_average_to_the_expected_level_and_keep_their_coherence():
    base = _matrix()
    made = derive_annex([_record(base, weight=1.0), _record(4 * base, weight=3.0)], **SAME)
    # (1 x 1 + 3 x 4) / 4; exact but for rounding
    assert np.allclose(made.matrix, 3.25 * base[1:], rtol=1e-12)
    assert np.allclose(coherency(made.matrix), coherency(base[1:]), atol=1e-12)
    assert np.array_equal(made.frequencies, F[1:])      # 0 Hz has no place in it
    assert not made.repairs and not made.zeroed and not made.proposed
    assert '810H' in made.standing


def test_the_average_is_of_complex_cross_terms_not_of_their_magnitudes():
    base = np.tile(np.array([[1.0, 0.8], [0.8, 1.0]], dtype=complex), (F.size, 1, 1))
    turned = base.copy()
    turned[:, 0, 1], turned[:, 1, 0] = 0.8j, -0.8j
    made = derive_annex([_record(base), _record(turned)], **SAME)
    assert np.allclose(made.matrix[:, 0, 1], 0.4 + 0.4j)
    assert np.allclose(made.phase(0, 1), 45.0)


def test_time_compression_and_margin_scale_each_channel_and_nothing_else():
    base = _matrix(1)
    made = derive_annex([_record(base)], exponent=[7.0, 5.0, 7.0], service_seconds=400.0,
                        test_seconds=200.0, margin_db=0.5)
    ratio = made.autospectra / np.real(np.einsum('kii->ki', base[1:]))
    # (T/t)^(2/m) on the density: 0.860 dB at 7 and 1.204 dB at 5
    assert np.allclose(_db(ratio), np.array([2 / 7, 2 / 5, 2 / 7]) * _db(2.0) + 0.5)
    assert np.allclose(coherency(made.matrix), coherency(base[1:]), atol=1e-12)
    assert made.levels[1]['compression_db'] == pytest.approx(1.20412, abs=1e-5)
    # one record is its own highest, so its own time stands
    assert made.levels[0]['seconds_at_highest_rms'] == pytest.approx(400.0)


def test_the_time_at_the_highest_rms_is_the_equal_damage_one():
    base = _matrix(2)
    made = derive_annex([_record(base), _record(3 * base)], **{**SAME, 'exponent': 6.0})
    # mean square 2 against a highest of 3, so 60 (2/3)^(6/2)
    assert made.levels[0]['seconds_at_highest_rms'] == pytest.approx(60 * (2 / 3) ** 3)


def test_a_level_is_held_3_db_above_the_highest_measured_and_lifted_only_with_a_reason():
    low, high = _matrix(3), 2 * _matrix(4)
    asked = {'exponent': 7.0, 'service_seconds': 1e6, 'test_seconds': 60.0, 'margin_db': 3.0}
    records = [_record(low), _record(high)]
    made = derive_annex(records, **asked)
    over = _db(made.autospectra / made.highest)
    assert over.max() <= 3.0 + 1e-9 and over.max() == pytest.approx(3.0, abs=1e-9)
    # and on the overall level too: 3 dB over the loudest record, not over
    # the envelope of both
    for row in made.levels:
        assert row['rms'] <= row['highest_record_rms'] * 10 ** (3 / 20) * (1 + 1e-9)
        assert row['held_by_overall_cap']
    assert any('was held to 3 dB' in note for note in made.notes)

    lifted = derive_annex(records, **asked, accept_above_cap='agreed for this article')
    assert _db(lifted.autospectra / lifted.highest).max() > 6.0
    assert any('agreed for this article' in note for note in lifted.notes)
    assert np.allclose(coherency(lifted.matrix), coherency(made.matrix), atol=1e-12)


def test_the_exponent_has_no_default():
    with pytest.raises(TypeError, match='exponent'):
        derive_annex([_record(_matrix())], service_seconds=1.0, test_seconds=1.0,
                     margin_db=0.0)
    with pytest.raises(TypeError, match='margin_db'):
        derive_annex([_record(_matrix())], exponent=7.0, service_seconds=1.0, test_seconds=1.0)


def test_a_record_that_is_not_realizable_is_reported_and_the_average_repaired():
    bad = np.tile(np.array([[1, .9, -.9], [.9, 1, .9], [-.9, .9, 1]], dtype=complex),
                  (F.size, 1, 1))
    made = derive_annex([_record(bad, label='run 1')], **SAME, repair='nearest')
    assert not made.records[0].realizable
    # eigenvalues of that matrix: 1 - 2(0.9) and 1 + 0.9 twice
    assert np.allclose(made.records[0].smallest_eigenvalue, -0.8)
    assert any('run 1 is not realizable at 20 lines' in note for note in made.notes)
    assert made.repairs[0].stage == 'average' and made.repairs[0].frequencies.size == 20
    assert made.realizability().realizable
    assert np.allclose(made.autospectra, 1.0)
    # this repair, asked for by name, is `made_realizable`'s own
    said = from_levels(F[1:], np.ones((20, 3)), NAMES, cross='none')
    spec = Specification(F[1:], np.moveaxis(bad[1:], 0, 2).reshape(9, -1),
                         response_dof=np.repeat(NAMES, 3).tolist(),
                         reference_dof=list(NAMES) * 3)
    theirs, _reading = made_realizable(spec)
    assert np.allclose(np.moveaxis(made.matrix, 0, 2).reshape(9, -1), theirs.ordinate,
                       atol=1e-6)
    assert said.cross_terms == CROSS_NONE


# ---- the limit with the records' coherence ----------------------------------

def test_limit_rebuild_has_the_limits_levels_the_averages_coherence_and_is_realizable():
    from hertzforge.core.field_limit import tolerance_factor

    rng = np.random.default_rng(5)
    scales = rng.lognormal(sigma=0.5, size=(4, 3))
    base = _matrix(6)
    records = [_record(base * np.sqrt(np.outer(s, s))) for s in scales]
    made = derive_limit_rebuild(records, coverage=0.95, confidence=0.5)
    assert made.proposed and 'proposed by this project' in made.standing
    decibels = _db(scales)
    want = decibels.mean(axis=0) + tolerance_factor(4, 0.95, 0.5) * decibels.std(axis=0, ddof=1)
    got = _db(made.autospectra / np.real(np.einsum('kii->ki', base[1:])))
    assert np.allclose(got, want, atol=1e-9)
    assert np.allclose(coherency(made.matrix), coherency(made.average), atol=1e-12)
    assert made.realizability().realizable
    assert made.matrix.shape == (20, 3, 3)
    # the exact statement, on a singular average too: rank one stays rank one
    x = np.exp(1j * np.array([0.0, 1.0, 2.5]))
    single = np.tile(np.outer(np.conj(x), x), (F.size, 1, 1))
    one = derive_limit_rebuild([_record(single), _record(single * np.outer([1, 2, 3], [1, 2, 3]))],
                               statistic='envelope', coherence_confidence=None)
    assert np.linalg.eigvalsh(one.matrix)[:, 0].min() > -1e-12 * one.matrix.real.max()


def test_derive_takes_a_method_by_name_and_the_annex_by_default():
    records = [_record(_matrix())]
    assert derive(records, **SAME).method == 'annex'
    assert derive(records, 'limit_rebuild', sigma_db=3.0).method == 'limit_rebuild'
    with pytest.raises(ValueError, match='unknown method'):
        derive(records, 'envelope')


# ---- coherence too low to trust, and bands -----------------------------------

def test_the_threshold_is_what_unrelated_noise_stays_under():
    """White noise, 32 averages, 20000 trials: the share of coherences over
    the 95 percent threshold is 5 percent, within four standard errors, and
    the mean is 1/n."""
    rng = np.random.default_rng(7)
    n, trials = 32, 20000
    x = rng.normal(size=(2, trials, n)) + 1j * rng.normal(size=(2, trials, n))
    gxy = np.sum(np.conj(x[0]) * x[1], axis=1)
    value = np.abs(gxy) ** 2 / (np.sum(np.abs(x[0]) ** 2, 1) * np.sum(np.abs(x[1]) ** 2, 1))
    assert np.mean(value > coherence_threshold(n)) == pytest.approx(
        0.05, abs=4 * np.sqrt(0.05 * 0.95 / trials))
    assert value.mean() == pytest.approx(1 / n, rel=0.03)
    assert coherence_threshold(1) == 1.0


def test_unrelated_channels_from_a_windowed_overlapped_record_lose_their_cross_terms():
    """Two noises and a third made from the first, through the package's
    own estimator with a Hann window and 50 percent overlap."""
    rng = np.random.default_rng(8)
    fs, seconds = 512.0, 64
    a, b = rng.normal(size=(2, int(fs) * seconds))
    history = TimeHistory(np.arange(a.size) / fs, np.stack([a, b, a + 0.3 * b]),
                          response_dof=list(NAMES))
    cpsd = history.compute_cpsds(Averaging(frame_length=512, window='hann', overlap=0.5,
                                           frames=127))
    matrix = np.moveaxis(cpsd.ordinate.reshape(3, 3, -1), 2, 0)
    keep = slice(1, 200)
    averages = float(np.min(cpsd.statistical_dof)) / 2
    made = derive_annex([RecordMatrix(cpsd.abscissa[keep], matrix[keep], NAMES, averages, 1.0)],
                        **SAME)
    lost = {z.pair: z.low_coherence for z in made.zeroed}
    # 199 lines: about 5 percent of them kept by chance
    assert lost[('1X+', '2Y+')] > 0.88 * 199
    assert ('1X+', '3Z+') not in lost
    assert made.realizability().realizable


def test_one_average_leaves_no_cross_term():
    x = np.exp(1j * np.arange(3.0))
    single = np.tile(np.outer(np.conj(x), x), (F.size, 1, 1))
    made = derive_annex([_record(single, averages=1)], **SAME)
    assert np.allclose(made.matrix, np.eye(3))
    assert any('its matrix is singular' in note for note in made.notes)


def test_zeroing_one_pair_that_breaks_the_matrix_is_repaired_and_reported():
    """Three channels, two pairs at coherence 0.81 and the third at 0.42,
    zeroed: [[1,.9,0],[.9,1,.9],[0,.9,1]] has a smallest eigenvalue of
    1 - 0.9 sqrt(2) = -0.273."""
    c = np.tile(np.array([[1, .9, .65], [.9, 1, .9], [.65, .9, 1]], dtype=complex),
                (F.size, 1, 1))
    assert np.linalg.eigvalsh(c)[:, 0].min() > 0
    made = derive_annex([_record(c)], **SAME, coherence_floor=0.5)
    (repair,) = made.repairs
    assert repair.stage == 'cross terms' and repair.how == 'reduced'
    assert np.array_equal(repair.frequencies, F[1:])
    assert repair.worst_eigenvalue == pytest.approx(
        (1 - .9 * np.sqrt(2)) / (1 + .9 * np.sqrt(2)))
    assert made.zeroed[0].pair == ('1X+', '3Z+') and made.zeroed[0].low_coherence == 20
    assert np.all(made.matrix[:, 0, 2] == 0)          # the pair stays at zero
    assert np.allclose(np.abs(made.matrix[:, 0, 1]), 1 / np.sqrt(2), atol=1e-8)
    assert np.allclose(made.autospectra, 1.0)
    assert np.linalg.eigvalsh(made.matrix)[:, 0].min() > 0
    np.linalg.cholesky(made.matrix)                   # the annex's own test


def test_reducing_cross_terms_keeps_phases_and_leaves_a_good_matrix_alone():
    good = coherency(_matrix(9))
    out, factor = reduced_cross_terms(good)
    assert np.array_equal(factor, np.ones(F.size)) and np.array_equal(out, good)
    bad = good.copy()
    bad[:, 0, 1] *= 0.99 / np.abs(bad[:, 0, 1])
    bad[:, 0, 2] *= 0.99 / np.abs(bad[:, 0, 2])
    bad[:, 1, 2] = -0.99 * np.exp(1j * (np.angle(bad[:, 0, 2]) - np.angle(bad[:, 0, 1])))
    low = np.tril_indices(3, -1)
    bad[:, low[0], low[1]] = np.conj(bad[:, low[1], low[0]])
    assert judge_lines(F, bad, NAMES).failing.all()
    out, factor = reduced_cross_terms(bad)
    assert (factor < 1).all() and np.linalg.eigvalsh(out)[:, 0].min() > 0
    assert np.allclose(np.angle(out), np.angle(bad))


def test_cross_terms_are_kept_in_the_chosen_bands_alone():
    base = _matrix(10)
    made = derive_annex([_record(base)], **SAME, cross_bands=[(20.0, 40.0), (60.0, 60.0 + 1)])
    kept = np.any(made.matrix[:, 0, 1:] != 0, axis=1)
    assert made.frequencies[kept].tolist() == [20.0, 25.0, 30.0, 35.0, 40.0, 60.0]
    assert np.allclose(made.matrix[kept], base[1:][kept])
    assert '20 to 40 Hz' in made.cross_terms
    with pytest.raises(ValueError, match='no line'):
        derive_annex([_record(base)], **SAME, cross_bands=[(21.0, 22.0)])


def test_a_loud_record_with_few_averages_sets_what_the_average_is_worth():
    """Worked by hand: levels 1 and 100 with 1000 and 10 averages give
    (101)^2 / (1/1000 + 100^2/10) = 10.2, not a thousand."""
    from hertzforge.core.reference_matrix import combine

    base = np.tile(np.eye(2, dtype=complex), (F.size, 1, 1))
    both = combine([_record(base, averages=1000), _record(100 * base, averages=10)])
    assert np.allclose(both.averages, 101 ** 2 / (1 / 1000 + 1000))
    alike = combine([_record(base, averages=10), _record(base, averages=10)])
    assert np.allclose(alike.averages, 20)


# ---- levels alone ------------------------------------------------------------

def test_levels_with_no_cross_terms_say_so():
    levels = np.ones((20, 3))
    made = from_levels(F[1:], levels, NAMES, cross='none', unit='g')
    assert made.cross_terms == CROSS_NONE
    assert np.array_equal(made.matrix, np.tile(np.eye(3), (20, 1, 1)))
    assert made.to_specification().num_records == 3     # unstated, not zero
    with pytest.raises(TypeError, match='cross'):
        from_levels(F[1:], levels, NAMES)


def test_independent_drives_recovers_known_drives_with_the_cores_phase():
    """A complex square plant and drives of known densities: the drives and
    the whole matrix come back, in conj(X)·Y."""
    rng = np.random.default_rng(11)
    h = rng.normal(size=(20, 3, 3)) + 1j * rng.normal(size=(20, 3, 3))
    drives = rng.uniform(0.5, 2.0, size=(20, 3))
    # truth from signals: x_i = H_ia d_a, G_ij = E[conj(x_i) x_j]
    truth = np.zeros((20, 3, 3), dtype=complex)
    for a in range(3):
        truth += (np.conj(h[:, :, a])[:, :, None] * h[:, :, a][:, None, :]
                  * drives[:, a][:, None, None])
    levels = np.real(np.einsum('kii->ki', truth))
    _c, got, error = independent_drive_coherency(levels, h)
    assert np.allclose(got, drives, rtol=1e-6)
    assert np.abs(error).max() < 1e-6
    made = from_levels(F[1:], levels, NAMES, cross='independent_drives', frf=h,
                       sources=[HARDWARE, SIM])
    assert np.allclose(made.matrix, truth, rtol=1e-6)
    assert made.cross_terms == CROSS_INDEPENDENT and made.simulated


def test_independent_drives_take_the_least_sum_and_says_when_levels_are_out_of_reach():
    # two drives alike but for size: the stronger alone is the least sum
    h = np.ones((1, 2, 2)) * np.array([1.0, 3.0])
    _c, drives, _e = independent_drive_coherency(np.full((1, 2), 9.0), h)
    assert np.allclose(drives, [[0.0, 1.0]])
    # one drive that moves both channels alike cannot give 1 and 4
    made = from_levels(F[1:], np.tile([1.0, 4.0], (20, 1)), NAMES[:2], cross='independent_drives',
                       frf=np.ones((20, 2, 1)))
    assert np.allclose(made.autospectra, [1.0, 4.0])
    assert np.all(made.matrix[:, 0, 1] == 0) and made.cross_terms == CROSS_NONE
    (finding,) = made.findings
    assert finding['kind'] == 'levels_out_of_reach'
    assert 'cannot give the levels at 20 of 20 lines' in finding['effect']
    # as shares of the levels the drive x gives x and x / 4, nearest to one
    # and one at x = 1.25 / 1.0625 = 1.176: 5.3 dB under the second level
    assert finding['size']['worst_db'] == pytest.approx(_db(1.25 / 1.0625 / 4))
    assert finding['where']['channel'] == '2Y+'
    kept = from_levels(F[1:], np.tile([1.0, 4.0], (20, 1)), NAMES[:2],
                       cross='independent_drives', frf=np.ones((20, 2, 1)),
                       unmet='approximate')
    assert np.allclose(kept.coherence(0, 1), 1.0) and np.allclose(kept.autospectra, [1.0, 4.0])
    assert 'approximate at 20 of 20 lines (5 to 100 Hz)' in kept.cross_terms
    with pytest.raises(ValueError, match='no drive moves channel 2'):
        independent_drive_coherency(np.ones((1, 2)), np.array([[[1.0], [0.0]]]))


@pytest.mark.parametrize('unmet', ['none', 'approximate'])
def test_cross_terms_are_labeled_line_by_line_where_drives_miss_the_levels(unmet, tmp_path):
    """The first ten lines have levels made by known drives; on the rest one
    channel is asked for a hundred times what they can give beside the others."""
    rng = np.random.default_rng(12)
    h = rng.normal(size=(20, 3, 3)) + 1j * rng.normal(size=(20, 3, 3))
    levels = np.einsum('kia,ka->ki', np.abs(h) ** 2, rng.uniform(0.5, 2.0, size=(20, 3)))
    levels[10:, 0] *= 100.0
    made = from_levels(F[1:], levels, NAMES, cross='independent_drives', frf=h, unmet=unmet)
    _c, _drives, error = independent_drive_coherency(levels, h)
    missed = np.abs(error).max(axis=1) > 0.01
    assert not missed[:10].any() and missed[10:].all()
    off = made.matrix[:, [0, 0, 1], [1, 2, 2]]
    assert (np.abs(off[:10]) > 0).all()
    assert (np.abs(off[10:]) > 0).all() if unmet == 'approximate' else np.all(off[10:] == 0)
    assert np.allclose(made.autospectra, levels)
    assert made.cross_terms.startswith(CROSS_INDEPENDENT)
    assert f'{unmet} at 10 of 20 lines (55 to 100 Hz)' in made.cross_terms
    (finding,) = made.findings
    assert set(finding) == {'kind', 'where', 'size', 'effect', 'default_action', 'actions',
                            'person_only'}
    assert finding['where']['bands'] == [(55.0, 100.0)]
    assert abs(finding['size']['worst_db']) == pytest.approx(np.abs(error).max())
    said = made.to_native(df_hz=5.0, lines=21).provenance['assumptions']
    assert any(a.startswith('levels_out_of_reach: ') for a in said)
    assert finding['effect'] in made.describe()


def test_a_channel_the_nearest_drives_leave_still_has_no_cross_terms():
    """The first drive gives channels 1 and 2 powers of 2 and 0.5 and stands
    over the first level already; the second alone moves channel 3, but
    channel 1 far more, so the nearest fit does not use it."""
    power = np.tile([[2.0, 1.0], [0.5, 0.0], [0.0, 0.01]], (20, 1, 1))
    asked = {'cross': 'independent_drives', 'frf': np.sqrt(power)}
    for unmet in ('none', 'approximate'):
        made = from_levels(F[1:], np.ones((20, 3)), NAMES, unmet=unmet, **asked)
        assert np.all(made.matrix[:, 2, :2] == 0) and np.allclose(made.autospectra, 1.0)
        assert (made.coherence(0, 1) > 0).all() == (unmet == 'approximate')
        (finding,) = made.findings
        assert finding['size']['worst_db'] is None and finding['where']['channel'] == '3Z+'
        assert 'still' in finding['effect']
    h = np.sqrt(power)
    with pytest.raises(ValueError, match="unmet is"):
        from_levels(F[1:], np.ones((20, 3)), NAMES, cross='independent_drives', frf=h,
                    unmet='rescale')
    with pytest.raises(ValueError, match="unmet sets nothing"):
        from_levels(F[1:], np.ones((20, 2)), NAMES[:2], cross='none', unmet='approximate')


# ---- what is refused -----------------------------------------------------------

def test_what_cannot_be_combined_is_refused_by_name():
    base = _matrix()
    good = _record(base, label='run 1')
    with pytest.raises(ValueError, match='no records'):
        derive_annex([], **SAME)
    broken = base.copy()
    broken[4, 0, 1] = np.nan
    with pytest.raises(ValueError, match='run 2 holds a value that is not a number at 20 Hz'):
        derive_annex([good, _record(broken, label='run 2')], **SAME)
    dead = base.copy()
    dead[:, 1, :] = dead[:, :, 1] = 0
    with pytest.raises(ValueError, match=r'run 2: 2Y\+ has no level at 5 Hz'):
        derive_annex([good, _record(dead, label='run 2')], **SAME)
    skew = base.copy()
    skew[3, 0, 1] += 1.0
    with pytest.raises(ValueError, match='not Hermitian at 15 Hz'):
        derive_annex([_record(skew)], **SAME)
    with pytest.raises(ValueError, match='other lines'):
        derive_annex([good, RecordMatrix(F * 2, base, NAMES, 10, 1.0, 'g', 'run 2')], **SAME)
    with pytest.raises(ValueError, match='units'):
        derive_annex([good, _record(base, unit='m/s**2', label='run 2')], **SAME)
    with pytest.raises(ValueError, match='past the records'):
        derive_annex([good], **SAME, band=(20.0, 500.0))


# ---- tolerances ----------------------------------------------------------------

def test_the_standards_tolerances_are_attached_only_when_asked_and_read_as_written():
    t = MIL_STD_810H_527
    assert t.asd_db_at([20.0, 500.0, 500.1, 2000.0]).tolist() == [3.0, 3.0, 6.0, 6.0]
    assert (t.overall_percent, t.coherence, t.coherence_from) == (15.0, 0.1, 0.5)
    f = np.arange(0.0, 20.0)
    phase = np.where(f >= 10, 90.0, 0.0)              # 90 degrees in one line
    coherence = np.where(f >= 15, 0.3, 0.9)
    band = t.phase_deg_at(f, coherence, phase)
    assert band[:6].tolist() == [10.0] * 6            # more than 3 lines away
    assert band[6:14].tolist() == [40.0] * 8          # 9 and 10, and 3 beyond each
    assert band[14] == 10.0 and np.isnan(band[15:]).all()
    # a phase through 180 is not a fast change
    assert np.nanmax(t.phase_deg_at([1.0, 2.0], [0.9, 0.9], [179.0, -179.0])) == 10.0

    made = derive_annex([_record(_matrix())], **SAME)
    assert made.tolerances is None and made.limit_lines() == {}
    lines = made.with_tolerances(t).limit_lines()
    assert np.allclose(_db(lines['warning_upper'] / made.autospectra), 3.0)


# ---- what comes out ------------------------------------------------------------

def test_the_specification_holds_the_matrix_in_si_with_its_source():
    base = _matrix(12)
    made = derive_annex([_record(base, source=HARDWARE), _record(base, source=SIM)],
                        **SAME).with_tolerances(MIL_STD_810H_527)
    spec = made.to_specification()
    assert spec.source == SIM and made.simulated and made.describe().startswith('SIMULATED')
    got = np.moveaxis(spec.ordinate.reshape(3, 3, -1), 2, 0)
    assert np.allclose(got, base[1:] * 9.80665 ** 2)
    assert spec.ordinate_dim[0] == 'acceleration**2/frequency'
    assert np.isnan(spec.limits['warning_upper'][1]).all()     # a cross term has none
    # hardware only when every record is
    assert derive_annex([_record(base, source=HARDWARE), _record(base)], **SAME).source is None


def test_the_written_reference_reads_back_with_the_controllers_phase(tmp_path):
    """Channel 1 leads channel 2 by 40 degrees: +40 in E[X X^H] and -40 in
    the core's conj(X)·Y."""
    x = np.exp(1j * np.radians([40.0, 0.0]))
    g = 0.5 * np.outer(np.conj(x), x) + 0.5 * np.eye(2)
    base = np.tile(g, (F.size, 1, 1))
    made = derive_annex([_record(base, label='run 1', source=SIM)], **SAME)
    assert np.allclose(made.phase(0, 1), -40.0)
    digest = made.with_tolerances(MIL_STD_810H_527).write(
        tmp_path / 'ref', df_hz=5.0, lines=41, created_unix_secs=1)
    ref = reference_convert.read(tmp_path / 'ref')
    assert digest.startswith('sha256:')
    assert ref.band == (1, 21) and ref.labels == ['1X+', '2Y+'] and ref.unit == 'g'
    assert np.allclose(np.degrees(np.angle(ref.sdm[1:21, 0, 1])), 40.0)
    assert np.allclose(np.conj(ref.sdm[1:21]), made.matrix)
    assert np.all(ref.sdm[21:] == 0)
    assert np.allclose(ref.tolerances['alarm_upper'][1:21], 10 ** 0.3)
    assert np.isnan(ref.tolerances['abort_upper']).all()
    said = ref.provenance
    assert said['method'] == 'field_data' and said['source'] == 'SIMULATED: run 1'
    assert said['assumptions'][0] == 'derived from a simulated source'
    assert said['conjugated_on_import'] is None and said['repair'] is None
    assert any(a.startswith('exponent: 7') for a in said['assumptions'])


def test_a_specification_saved_and_converted_gives_the_same_reference(tmp_path):
    made = derive_annex([_record(_matrix(13), unit='m/s**2')], **SAME)
    path = tmp_path / 'spec.hforge'
    native.save(made.to_specification(), path)
    reference_convert.from_hforge(path, tmp_path / 'a', df_hz=5.0, lines=21)
    made.write(tmp_path / 'b', df_hz=5.0, lines=21)
    a, b = (reference_convert.read(tmp_path / k) for k in 'ab')
    assert np.allclose(a.sdm, b.sdm) and a.labels == b.labels and a.band == b.band


def test_a_repair_is_written_into_the_provenance(tmp_path):
    c = np.tile(np.array([[1, .9, .65], [.9, 1, .9], [.65, .9, 1]], dtype=complex),
                (F.size, 1, 1))
    made = derive_annex([_record(c)], **SAME, coherence_floor=0.5)
    repair = made.to_native(df_hz=5.0, lines=21).provenance['repair']
    assert repair['lines_repaired'] == 20 and repair['eigenvalues_clamped'] == 20
    assert repair['max_coherence_change'] == pytest.approx(0.81 - 0.5, abs=1e-6)


# ---- the annex's repair --------------------------------------------------------

def _severe(size, seed=0, lines=400, zero=False):
    """Four channels, every pair at magnitude `size` and a phase drawn at
    random, which no signals have on most lines; with `zero`, the first pair
    measured at no coherence at all."""
    rng = np.random.default_rng(seed)
    c = np.tile(np.eye(4, dtype=complex), (lines, 1, 1))
    for i in range(4):
        for j in range(i):
            c[:, i, j] = size * np.exp(2j * np.pi * rng.uniform(size=lines))
            c[:, j, i] = np.conj(c[:, i, j])
    if zero:
        c[:, 0, 1] = c[:, 1, 0] = 0.0
    return RecordMatrix(np.arange(1.0, lines + 1), c, tuple('abcd'), 60, 1.0, 'g')


def _rises(made, record):
    return (np.abs(coherency(made.matrix)) - np.abs(record.matrix)).max(axis=(1, 2))


@pytest.mark.parametrize('zero', [False, True])
def test_the_annex_repair_passes_cholesky_and_raises_no_coherence(zero):
    record = _severe(0.93 if zero else 0.9, zero=zero)
    made = derive_annex([record], **SAME)
    broken = np.linalg.eigvalsh(record.matrix)[:, 0] < 0
    assert broken.sum() > 100
    np.linalg.cholesky(made.matrix)                   # raises on any line that fails
    assert _rises(made, record).max() < 1e-12
    assert made.repairs[0].stage == 'average' and made.repairs[0].how == 'reduced'
    # one factor a line: every pair's coherence falls by the same share
    pairs = np.triu_indices(4, 1)
    kept = np.abs(coherency(made.matrix))[:, pairs[0], pairs[1]][:, 1:]
    assert np.allclose(kept, kept[:, :1]) and kept.min() < 0.9 * kept.max()
    if zero:
        assert np.all(made.matrix[:, 0, 1] == 0)


def test_an_average_that_is_only_semi_definite_is_reduced_and_reported():
    x = np.exp(1j * np.arange(3.0))
    single = np.tile(np.outer(np.conj(x), x), (F.size, 1, 1))
    made = derive_annex([_record(single)], **SAME)
    np.linalg.cholesky(made.matrix)
    (repair,) = made.repairs
    assert repair.frequencies.size == 20 and repair.negative == 0
    assert 'not positive definite' in repair.describe()
    assert repair.coherence_change < 1e-8


def test_the_nearest_matrix_is_an_option_that_says_it_is_not_the_annexs():
    record = _severe(0.9)
    made = derive_annex([record], **SAME, repair='nearest')
    assert made.repairs[0].how == 'nearest' and made.settings['repair'] == 'nearest'
    assert made.realizability().realizable and _rises(made, record).max() > 1e-3
    assert any('not the annex' in note for note in made.notes)
    assert derive_annex([record], **SAME).settings['repair'] == 'reduced'
    with pytest.raises(ValueError, match='repair is'):
        derive_annex([record], **SAME, repair='clamp')
    # a pair measured under the noise threshold is not given back by it
    zero = derive_annex([_severe(0.93, zero=True)], **SAME, repair='nearest')
    assert np.all(zero.matrix[:, 0, 1] == 0)
    # nor with no threshold asked for
    zero = derive_annex([_severe(0.93, zero=True)], **SAME, repair='nearest',
                        coherence_confidence=None)
    assert np.all(zero.matrix[:, 0, 1] == 0)


# ---- small silent cases ---------------------------------------------------------

def test_weights_that_do_not_total_the_service_time_are_noted():
    base = _matrix(14)

    def notes(weights, **more):
        made = derive_annex([_record(base, weight=w) for w in weights], **{**SAME, **more})
        return [n for n in made.notes if 'weights total' in n]

    (note,) = notes([3600.0])
    assert '3600' in note and '60 s' in note
    assert notes([1800.0, 1800.0]) and not notes([1800.0, 1800.0], service_seconds=3600.0)
    # shares, and records that count alike, say nothing of time
    assert not notes([0.25, 0.75]) and not notes([1.0, 1.0, 1.0])


def test_an_empty_list_of_bands_is_refused():
    with pytest.raises(ValueError, match='no band to keep cross terms in'):
        derive_annex([_record(_matrix())], **SAME, cross_bands=[])


def test_the_threshold_at_few_averages_is_the_closed_form():
    """P(coherence > x) = (1 - x)^(n - 1) for unrelated channels: 0.95 at
    two averages, 1 - sqrt(0.05) at three. The power is n - 1, not n."""
    assert coherence_threshold([2.0, 3.0]) == pytest.approx([0.95, 1 - np.sqrt(0.05)])
    # and by simulation, where n in its place would trip 22 percent of the time
    rng = np.random.default_rng(15)
    x = rng.normal(size=(2, 20000, 2)) + 1j * rng.normal(size=(2, 20000, 2))
    gxy = np.sum(np.conj(x[0]) * x[1], axis=1)
    value = np.abs(gxy) ** 2 / (np.sum(np.abs(x[0]) ** 2, 1) * np.sum(np.abs(x[1]) ** 2, 1))
    assert np.mean(value > coherence_threshold(2)) == pytest.approx(
        0.05, abs=4 * np.sqrt(0.05 * 0.95 / 20000))
