"""A multi-shaker reference derived from records: the average, the two
level methods, the cross-term rules and their repairs, and the file."""

from __future__ import annotations

import dataclasses
import re

import numpy as np
import pytest

from hertzforge.core import reference_matrix as rm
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


# ---- what a raise does to the cross terms ------------------------------------

RAISED = {'exponent': 7.0, 'service_seconds': 400.0, 'test_seconds': 200.0, 'margin_db': 2.0}


def test_a_raise_keeps_coherence_and_phase_to_the_last_bit():
    records = [_record(_matrix(1)), _record(2 * _matrix(2))]
    made = derive_annex(records, **RAISED)
    # D C D, bit for bit
    average = rm.combine(records).average
    root = np.sqrt(made.autospectra)
    want = coherency(average) * root[:, :, None] * root[:, None, :]
    want[:, range(3), range(3)] = made.autospectra
    assert not made.repairs and not made.zeroed and np.array_equal(made.matrix, want)
    assert np.allclose(coherency(made.matrix), coherency(average), atol=1e-12)
    assert 'level_raise' not in made.settings


def test_step_8_word_for_word_is_not_offered():
    with pytest.raises(TypeError, match='level_raise'):
        derive_annex([_record(_matrix())], **SAME, level_raise='cross_terms_unchanged')


# ---- what the average does to damage -----------------------------------------

@pytest.mark.parametrize('factor, weights, by_hand', [
    # two records of equal time 6 dB apart: ((2^7.5 + 1) / 2)^(1/7.5) over sqrt((4 + 1) / 2)
    (2.0, (1.0, 1.0), 1.25),
    # 1 % of the time at four times the rms of the rest
    (4.0, (0.99, 0.01), 6.1)])
def test_the_average_is_short_of_a_miner_sum_by_what_a_hand_gives(factor, weights, by_hand):
    base = _matrix(1)
    records = [_record(base, weight=weights[0]), _record(factor ** 2 * base, weight=weights[1])]
    rule = {**SAME, 'exponent': 7.5}
    made = derive_annex(records, **rule)
    w = np.array(weights) / sum(weights)
    levels = np.array([1.0, factor])
    want = 20 * np.log10((w @ levels ** 7.5) ** (1 / 7.5) / np.sqrt(w @ levels ** 2))
    assert want == pytest.approx(by_hand, abs=0.02)
    for row in made.levels:
        assert row['damage_shortfall_db'] == pytest.approx(want, rel=1e-9)
        assert row['worst_line_shortfall_db'] == pytest.approx(want, rel=1e-9)
    looks = [each for each in made.findings if each['kind'] == 'average_low_in_damage']
    assert [each['where']['channel'] for each in looks] == list(NAMES)
    assert f'{want:.2f} dB low over the band' in looks[0]['effect']
    assert looks[0]['size']['over'] == 'the band' and not looks[0]['person_only']
    # the reference is the average all the same: nothing is added for it
    assert np.allclose(made.matrix, (w @ levels ** 2) * base[1:], rtol=1e-12)


def test_a_low_average_of_four_events_says_what_simulation_found_and_of_fewer_does_not():
    base = _matrix(1)
    levels = [_record(factor * base) for factor in (1.0, 2.0, 4.0, 4.0)]

    def effects(records):
        return [each['effect'] for each in derive_annex(records, **{**SAME, 'exponent': 7.5}).findings
                if each['kind'] == 'average_low_in_damage']

    four, three = effects(levels), effects(levels[:3])
    assert four and all(rm.AVERAGE_DIFFERENT in each for each in four)
    assert three and not any('coherence' in each for each in three)
    # four records of three events are three events
    of_three = [dataclasses.replace(each, known_event=event)
                for each, event in zip(levels, 'ABCC', strict=True)]
    held = effects(of_three)
    assert held and not any('coherence' in each for each in held)


def test_records_of_one_level_are_not_short_and_one_record_says_nothing():
    base = _matrix(1)
    alike = derive_annex([_record(base), _record(base)], **SAME)
    assert all(abs(row['damage_shortfall_db']) < 1e-12 for row in alike.levels)
    assert not alike.findings
    alone = derive_annex([_record(base)], **SAME)
    assert not alone.findings and 'damage_shortfall_db' not in alone.levels[0]


def test_a_shortfall_at_one_line_is_told_from_the_scatter_of_its_estimate():
    base, tone = _matrix(1), _matrix(1)
    tone[8, 0, 0] *= 10 ** 0.6
    few = derive_annex([_record(base, 20), _record(tone, 20)], **SAME)
    many = derive_annex([_record(base, 400), _record(tone, 400)], **SAME)
    row = many.levels[0]
    assert row['worst_line_hz'] == F[8] and row['worst_line_shortfall_db'] == pytest.approx(
        10 * np.log10(((10 ** (0.6 * 3.5) + 1) / 2) ** (2 / 7) / ((10 ** 0.6 + 1) / 2)))
    assert row['damage_shortfall_db'] < rm.SHORTFALL_LOOK_DB
    # 3 standard errors of a line are 2.2 dB at 20 averages and 0.6 dB at 400
    assert not few.findings
    (look,) = many.findings
    assert look['size']['over'] == 'the worst line' and look['where']['channel'] == NAMES[0]


def test_records_of_one_true_level_seldom_need_a_look():
    rng = np.random.default_rng(4)
    f = np.arange(1.0, 401.0)
    looks = 0
    for _trial in range(20):
        records = []
        for k in range(3):
            x = rng.normal(size=(400, 2, 30)) + 1j * rng.normal(size=(400, 2, 30))
            records.append(RecordMatrix(f, x @ np.conj(np.swapaxes(x, 1, 2)) / 60, ('1X+', '2Y+'),
                                        30.0, 1.0, unit='g', label=f'run {k}'))
        looks += any(each['kind'] == 'average_low_in_damage'
                     for each in derive_annex(records, **{**SAME, 'exponent': 7.5}).findings)
    assert looks == 0


# ---- how far the records' phases agree ---------------------------------------

def _turned(degrees, coherence=0.81):
    """Two channels of one coherence, the second ahead by an angle at every line."""
    cross = np.sqrt(coherence) * np.exp(1j * np.deg2rad(degrees))
    return np.tile(np.array([[1.0, cross], [np.conj(cross), 1.0]]), (F.size, 1, 1))


@pytest.mark.parametrize('derive_it', [
    lambda records: derive_annex(records, **SAME),
    lambda records: derive_limit_rebuild(records, statistic='envelope')])
def test_an_average_over_phases_that_differ_shows_less_coherence_and_says_where(derive_it):
    apart = derive_it([_record(_turned(0.0)), _record(_turned(90.0))])
    # each record's coherence is 0.81; two unit phases a quarter turn apart sum to sqrt(2)
    assert np.allclose(apart.coherence(0, 1), 0.81 / 2)
    (row,) = apart.phase_agreement
    assert row['pair'] == NAMES[:2] and row['lines'] == F.size - 1
    assert row['mean'] == pytest.approx(np.sqrt(0.5)) == pytest.approx(row['least'])
    alike = derive_it([_record(_turned(40.0)), _record(_turned(40.0))])
    assert alike.phase_agreement[0]['least'] == pytest.approx(1.0)
    assert np.allclose(alike.coherence(0, 1), 0.81)


def test_the_phases_count_by_weight_at_the_line_they_are_worst():
    other = _turned(0.0)
    other[8] = _turned(180.0)[8]
    made = derive_annex([_record(_turned(0.0), weight=3.0), _record(other)], **SAME)
    (row,) = made.phase_agreement
    assert row['least'] == pytest.approx(0.5) and row['at_hz'] == F[8]
    assert row['mean'] == pytest.approx(1 - 0.5 / (F.size - 1))


def test_no_phase_is_read_from_noise_or_from_one_record():
    # at 5 averages two unrelated channels read a coherence up to 0.53
    faint = [_record(_turned(angle, 0.4), averages=5) for angle in (0.0, 90.0)]
    (row,) = derive_annex(faint, **SAME, coherence_confidence=None).phase_agreement
    assert row == {'pair': NAMES[:2], 'mean': None, 'least': None, 'at_hz': None, 'lines': 0}
    assert derive_annex([_record(_turned(0.0))], **SAME).phase_agreement == ()


# ---- the damage-weighted sum -------------------------------------------------

def _hand(weights, factor, b=7.5):
    """One line's density by each rule, for a first record of one and a second
    `factor` times its rms: (the sum, a Miner sum, the time average)."""
    w, power = np.array(weights) / sum(weights), np.array([1.0, factor ** 2])
    return w ** (2 / b) @ power, (w @ power ** (b / 2)) ** (2 / b), w @ power


@pytest.mark.parametrize('factor, weights, by_hand', [
    (2.0, (1.0, 1.0), 2.21), (4.0, (0.99, 0.01), 6.94)])
def test_the_sum_covers_the_miner_sum_the_average_is_short_of(factor, weights, by_hand):
    base = _matrix(1)
    records = [_record(base, weight=weights[0]), _record(factor ** 2 * base, weight=weights[1])]
    rule = {**SAME, 'exponent': 7.5}
    summed, miner, mean = _hand(weights, factor)
    assert _db(summed / mean) == pytest.approx(by_hand, abs=0.01)
    made, annex = rm.derive_damage_weighted(records, **rule), derive_annex(records, **rule)
    assert np.allclose(made.matrix, summed * base[1:], rtol=1e-12)
    assert np.allclose(coherency(made.matrix), coherency(base[1:]), atol=1e-12)
    # over the Miner sum, by no more than two records can be
    assert 0.0 < _db(summed / miner) < 10 * (1 - 2 / 7.5) * np.log10(2)
    # and each method says how far they are apart
    for row, other in zip(made.levels, annex.levels, strict=True):
        for held in (row, other):
            assert held['damage_weighted_over_annex_db'] == pytest.approx(by_hand, abs=0.01)
            assert held['worst_line_over_annex_db'] == pytest.approx(_db(summed / mean))
        assert row['compression_db'] == pytest.approx(_db(summed / mean))
    assert 'average_low_in_damage' in [each['kind'] for each in annex.findings]
    assert not made.findings


@pytest.mark.parametrize('b', [4.0, 7.5])
def test_one_channel_is_the_missions_own_compression_of_one_event(b):
    from hertzforge.core.data import Psd
    from hertzforge.core.mission import Event, compress_event

    level = np.linspace(0.01, 0.05, F.size)
    asd = Psd(F[1:], level[None, 1:], response_dof=['1X+'], ordinate_dim='acceleration**2/frequency')
    event = Event('drive', asd, duration=30.0, occurrences=2, steady_gaussian=True)
    record = RecordMatrix(F, level[:, None, None].astype(complex), ('1X+',), MANY, 1.0, unit='g')
    rule = {'service_seconds': 60.0, 'test_seconds': 20.0, 'margin_db': 0.0}
    made = rm.derive_damage_weighted([record], exponent=b, **rule)
    for convention, exponent in (('rms_exponent', b), ('asd_exponent', b / 2)):
        want = compress_event(event, exponent=exponent, convention=convention, q=10.0,
                              frequencies=[20.0, 50.0], test_duration=20.0)
        assert np.allclose(made.autospectra[:, 0], want.asd.ordinate[0], rtol=1e-12)
        assert np.allclose(made.autospectra[:, 0], 3.0 ** (2 / b) * level[1:], rtol=1e-12)
        # and both stop at the same cap
        with pytest.raises(ValueError):
            compress_event(event, exponent=exponent, convention=convention, q=10.0,
                           frequencies=[20.0, 50.0], test_duration=0.99 * 60 / 4 ** (b / 2))
    with pytest.raises(ValueError, match='no more than 4'):
        rm.derive_damage_weighted([record], exponent=b, **{
            **rule, 'test_seconds': 0.99 * 60 / 4 ** (b / 2)}, accept_above_cap='a reason')


def test_the_sum_does_not_under_test_a_point_of_a_linear_structure_and_the_average_does():
    rng = np.random.default_rng(5)
    b, seconds, test = 7.5, np.array([300.0, 40.0, 5.0]), 60.0
    records = [_record(10 ** k * _matrix(k), weight=t) for k, t in enumerate(seconds)]
    rule = {'exponent': b, 'service_seconds': seconds.sum(), 'test_seconds': test,
            'margin_db': 0.0, 'accept_above_cap': 'to compare them unheld',
            'coherence_confidence': None}
    made, annex = rm.derive_damage_weighted(records, **rule), derive_annex(records, **rule)
    assert made.realizability().realizable and np.linalg.eigvalsh(made.matrix).min() > 0
    h = rng.normal(size=(200, F.size - 1, 3)) + 1j * rng.normal(size=(200, F.size - 1, 3))

    def power(matrix):
        return np.real(np.einsum('pki,kij,pkj->p', np.conj(h), matrix, h))

    wanted = sum(t / test * power(r.matrix[1:]) ** (b / 2)
                 for t, r in zip(seconds, records, strict=True)) ** (2 / b)
    over = _db(power(made.matrix) / wanted)
    assert over.min() > 0 and over.max() <= 10 * (1 - 2 / b) * np.log10(3)
    assert _db(power(annex.matrix) / wanted).max() < 0


def test_events_coherent_in_different_directions_or_alike_over_test_by_the_stated_most():
    # two channels, one record in phase and one out of phase, equal in level and time
    a, b = (np.tile(np.array([[1.0, s], [s, 1.0]], dtype=complex), (F.size, 1, 1))
            for s in (0.99, -0.99))
    rule = {**SAME, 'exponent': 7.5, 'coherence_confidence': None}
    made = rm.derive_damage_weighted([_record(a), _record(b)], **rule)
    most = 10 * (1 - 2 / 7.5) * np.log10(2)
    # a channel alone takes like damage from both, and each direction from nearly one
    assert np.allclose(_db(made.autospectra), most)
    along = np.real(made.matrix.sum(axis=(1, 2))) / 2
    miner = (0.5 * 1.99 ** 3.75 + 0.5 * 0.01 ** 3.75) ** (1 / 3.75)
    assert (0 < _db(along / miner)).all() and (_db(along / miner) < 0.05).all()
    assert any(f'{most:.2f} dB over the damage-equivalent level' in note for note in made.notes)
    # ten events alike are 7.33 dB over it, and are held only where a hold is given
    ten = rm.derive_damage_weighted([_record(a)] * 10, **rule, hold_db=3.0)
    assert np.allclose(_db(ten.autospectra), rm.CAP_DB)
    assert ten.levels[0]['compression_db'] == pytest.approx(7.33, abs=0.01)
    assert ten.levels[0]['overall_change_db'] == pytest.approx(rm.CAP_DB)
    assert any('7.33 dB' in note and '3.00 dB is delivered' in note for note in ten.notes)
    assert not any('never gives less' in note for note in ten.notes)
    assert ten.levels[0]['damage_weighted_over_equivalent_db'] == pytest.approx(rm.CAP_DB)
    assert not ten.findings
    free = rm.derive_damage_weighted([_record(a)] * 10, **rule)
    # N^(1 - 2/b) in density, and a look by name
    for row in free.levels:
        assert row['damage_weighted_over_equivalent_db'] == pytest.approx(
            10 * np.log10(10 ** (1 - 2 / 7.5)))
        assert row['over_highest_db'] == pytest.approx(7.33, abs=0.01)
        assert not row['held_by_overall_cap'] and not row['lines_held_by_cap']
    assert [each['where']['channel'] for each in free.findings] == list(free.channels)
    look = free.findings[0]
    assert look['kind'] == 'sum_high_in_damage' and look['size']['look_db'] == 3.0
    assert '7.33 dB' in look['effect'] and not look['person_only']
    assert np.allclose(_db(free.autospectra), 7.33, atol=0.01)
    assert any('1X+ stands 7.33 dB above its highest measured level over the band' in note
               and note.endswith('and is not held') for note in free.notes)
    assert free.settings['hold_db'] is None and free.settings['accept_above_cap'] is None


@pytest.mark.parametrize('hold', [0.0, 1.5, 3.0])
def test_a_hold_given_is_the_most_any_channel_stands_above_its_highest_measured(hold):
    records = [_record(_matrix(1))] * 10
    made = rm.derive_damage_weighted(records, **{**SAME, 'exponent': 7.5}, hold_db=hold)
    for row in made.levels:
        assert row['over_highest_db'] == pytest.approx(hold, abs=1e-9)
        assert row['worst_line_over_highest_db'] == pytest.approx(hold, abs=1e-9)
        assert row['lines_held_by_cap'] or row['held_by_overall_cap']
    said = ' '.join(made.notes)
    assert f'was held to {hold:g} dB above its highest measured level' in said
    assert 'held at 3 dB, 5 to 17 percent of missions' in said          # what was simulated
    assert (f'simulated at 3 dB only, and not at {hold:g} dB' in said) == (hold != 3.0)
    assert 'never gives less' not in said
    assert made.settings['hold_db'] == hold == rm.hold_of(made.settings)


def test_a_hold_no_level_reaches_changes_nothing():
    rule = {**SAME, 'exponent': 7.5}
    free, held = (rm.derive_damage_weighted([_record(_matrix(1))], **rule, hold_db=hold)
                  for hold in (None, 3.0))
    assert np.array_equal(free.matrix, held.matrix)
    assert 'never gives less' in ' '.join(held.notes)


@pytest.mark.parametrize('hold', [-1.0, np.nan, np.inf])
def test_a_hold_that_is_no_figure_is_refused(hold):
    with pytest.raises(ValueError, match='the hold is zero or more decibels'):
        rm.derive_damage_weighted([_record(_matrix(1))], **SAME, hold_db=hold)


def test_a_sum_made_when_every_sum_was_held_reads_as_it_was():
    """Settings with no hold in them are of that time: at 3 dB, unless a reason went past it."""
    assert rm.hold_of({'accept_above_cap': None}) == 3.0
    assert rm.hold_of({'accept_above_cap': 'a reason'}) is None
    assert rm.hold_of({'lift_cap': False}) == 3.0 and rm.hold_of({'lift_cap': True}) is None
    assert rm.hold_of({'hold_db': None, 'lift_cap': False}) is None
    records = [_record(_matrix(1))] * 10
    rule = {**SAME, 'exponent': 7.5}
    lifted = rm.derive_damage_weighted(records, **rule, accept_above_cap='a reason')
    assert np.array_equal(lifted.matrix, rm.derive_damage_weighted(records, **rule).matrix)
    assert any('stands more than 3 dB above its highest measured level, accepted: a reason' in note
               for note in lifted.notes)
    with pytest.raises(ValueError, match='the hold or the reason, not both'):
        rm.derive_damage_weighted(records, **rule, accept_above_cap='a reason', hold_db=3.0)


def test_a_sum_held_at_the_cap_does_not_say_it_never_gives_less():
    # 14 s of one event in 1 s at an exponent of 4: 5.73 dB asked, 3 delivered
    rule = {'exponent': 4.0, 'service_seconds': 14.0, 'test_seconds': 1.0, 'margin_db': 0.0}
    held = rm.derive_damage_weighted([_record(_matrix(1))], **rule, hold_db=3.0)
    said = ' '.join(held.notes)
    assert 'never gives less' not in held.describe() and 'never gives less' not in said
    assert ('held at 3 dB above the highest measured level, and can be under the damage-equivalent '
            'level') in said
    assert rm._CAP_TAKES in said
    for name in NAMES:
        assert (f'{name} was held to 3 dB above its highest measured level: 5.73 dB over the '
                "records' time-weighted average was asked for over the band, and 3.00 dB is "
                'delivered, 2.73 dB under the damage-equivalent level') in said
    # and one that is not held, at the same settings, does
    free = rm.derive_damage_weighted([_record(_matrix(1))], **rule)
    assert 'never gives less' in ' '.join(free.notes)
    assert rm._CAP_TAKES not in ' '.join(free.notes) and 'was held to' not in ' '.join(free.notes)
    assert 'can still leave parts of the structure short under any rule' in ' '.join(free.notes)
    # nor where a pair was set to zero
    faint = np.tile(np.array([[1.0, 0.1], [0.1, 1.0]], dtype=complex), (F.size, 1, 1))
    zeroed = rm.derive_damage_weighted([_record(faint, 20)], **SAME)
    assert zeroed.zeroed and 'never gives less' not in ' '.join(zeroed.notes)
    # what is said with no result at hand says when it holds
    assert 'Where it is not held' in rm.DAMAGE_WEIGHTED
    assert 'not held above the highest measured level unless a hold is entered' in rm.DAMAGE_WEIGHTED


@pytest.mark.parametrize(('ratio', 'low'), [(2.0, 0.70), (10.0, 2.33)])
def test_a_larger_exponent_than_the_materials_reads_low(ratio, low):
    """One event, its test shortened by `ratio`: the level at 7.5 against what 4 asks for."""
    given = {'service_seconds': 60.0 * ratio, 'test_seconds': 60.0, 'margin_db': 0.0}
    used, own = (rm.damage_weighted_sum([_record(_matrix(1))], exponent=b,
                                        **{k: v for k, v in given.items() if k != 'margin_db'})
                 for b in (7.5, 4.0))
    under = 10 * np.log10(np.real(own.average[:, 0, 0]) / np.real(used.average[:, 0, 0]))
    assert under == pytest.approx(low, abs=0.01)


def test_the_sum_says_what_it_is_and_what_is_published_beside_it():
    made = rm.derive([_record(_matrix(1)), _record(_matrix(2))], 'damage_weighted', **SAME)
    said = made.describe()
    for words in ('not the procedure of MIL-STD-810H Method 527.2 Annex E',
                  ('never gives less narrowband damage at any one linear response than running each '
                   'event with its own matrix in the same setup. It does not make up for a mounting'),
                  "This holds when the exponent used is the material's own",
                  "a larger exponent than the material's gives less damage than the events it replaces",
                  'grows with the number of events of similar level', 'as described in Proner and Mucchi (2026)',
                  'not implemented here'):
        assert words in said, words
    assert made.cross_terms == rm.CROSS_SUM
    # the proof needs an exponent of 2 or more, and no other is taken
    with pytest.raises(ValueError, match='outside 2 to'):
        rm.derive_damage_weighted([_record(_matrix())], **{**SAME, 'exponent': 1.5})
    with pytest.raises(ValueError, match='one fatigue exponent'):
        rm.derive_damage_weighted([_record(_matrix())], **{**SAME, 'exponent': [7.0, 7.0, 7.0]})
    # a pair that is only noise goes to zero in the sum as it does in the average
    apart = np.tile(np.array([[1.0, 0.1], [0.1, 1.0]], dtype=complex), (F.size, 1, 1))
    made = rm.derive_damage_weighted([_record(apart, 20), _record(apart, 20)], **SAME)
    assert made.zeroed and any('can be under' in note for note in made.notes)


def _of_event(record, event, seconds=None):
    return dataclasses.replace(record, event=event, event_weight=seconds)


def test_the_sum_does_not_depend_on_how_many_records_were_taken_of_an_event():
    rule = {**SAME, 'exponent': 7.5}
    cruise, climb = _of_event(_record(_matrix(1)), 'Cruise', 50.0), _of_event(
        _record(2 * _matrix(2)), 'Climb', 10.0)
    one = rm.derive_damage_weighted([cruise, climb], **rule)
    for n in (2, 10):
        many = rm.derive_damage_weighted([cruise] * n + [climb], **rule)
        assert np.allclose(many.matrix, one.matrix, rtol=1e-12, atol=1e-15)
        assert many.levels[0]['damage_weighted_over_equivalent_db'] == pytest.approx(
            one.levels[0]['damage_weighted_over_equivalent_db'])
        alone = rm.derive_damage_weighted([_of_event(cruise, 'Cruise')] * n, **rule)
        single = rm.derive_damage_weighted([_of_event(cruise, 'Cruise')], **rule)
        assert np.allclose(alone.matrix, single.matrix, rtol=1e-12, atol=1e-15)
        assert alone.levels[0]['damage_weighted_over_equivalent_db'] == pytest.approx(0, abs=1e-9)
    # with no time for the event, its records' weights would count it once for each
    with pytest.raises(ValueError, match='time in service of each of Cruise, Climb'):
        rm.derive_damage_weighted([_of_event(cruise, 'Cruise')] * 2 + [climb], **rule)
    with pytest.raises(ValueError, match='Cruise do not give it one time'):
        rm.derive_damage_weighted([cruise, _of_event(cruise, 'Cruise', 3.0)], **rule)


def test_event_times_are_the_weights_of_the_annexs_average():
    a, b = _matrix(1), 16 * _matrix(1)
    timed = derive_annex([_of_event(_record(a, weight=3.0), 'Cruise', 99.0),
                          _of_event(_record(a), 'Cruise', 99.0),
                          _of_event(_record(b), 'Dash', 1.0)], **SAME)
    assert np.allclose(timed.matrix, (0.99 + 0.16) * a[1:], rtol=1e-12)
    assert [each.weight for each in timed.records] == [74.25, 24.75, 1.0]


def test_one_event_of_several_records_is_their_average_by_the_missions_compression():
    from hertzforge.core.data import Psd
    from hertzforge.core.mission import Event, compress_event

    a, b = _matrix(1), 2 * _matrix(2)
    records = [_of_event(_record(m, weight=w), 'Cruise') for m, w in ((a, 3.0), (b, 1.0))]
    rule = {'service_seconds': 60.0, 'test_seconds': 20.0, 'margin_db': 0.0}
    made = rm.derive_damage_weighted(records, exponent=7.5, **rule)
    average = (3 * a + b)[1:] / 4
    assert np.allclose(made.matrix, 3.0 ** (2 / 7.5) * average, rtol=1e-12, atol=1e-15)
    for i in range(3):
        asd = Psd(F[1:], np.real(average[None, :, i, i]), response_dof=['1X+'],
                  ordinate_dim='acceleration**2/frequency')
        want = compress_event(
            Event('cruise', asd, duration=60.0, steady_gaussian=True), exponent=7.5,
            convention='rms_exponent', q=10.0, frequencies=[20.0, 50.0], test_duration=20.0)
        assert np.allclose(made.autospectra[:, i], want.asd.ordinate[0], rtol=1e-12)


@pytest.mark.parametrize('factor, weights, by_hand', [
    (2.0, (1.0, 1.0), 1.24), (4.0, (0.99, 0.01), 6.1)])
def test_records_of_one_event_that_differ_in_level_read_low_by_both_methods(
        factor, weights, by_hand):
    base, rule = _matrix(1), {**SAME, 'exponent': 7.5}
    records = [_of_event(_record(m, weight=w), 'Cruise', 50.0)
               for m, w in zip((base, factor ** 2 * base), weights, strict=True)]
    other = _of_event(_record(0.5 * base), 'Climb', 10.0)
    annex = derive_annex(records, **rule)
    assert annex.levels[0]['damage_shortfall_db'] == pytest.approx(by_hand, abs=0.02)
    for made in (annex, rm.derive_damage_weighted(records, **rule),
                 rm.derive_damage_weighted([*records, other], **rule)):
        looks = [each for each in made.findings if each['kind'] == 'average_low_in_damage']
        assert [each['where']['channel'] for each in looks] == list(NAMES)
        assert looks[0]['size']['shortfall_db'] == pytest.approx(by_hand, abs=0.02)
        if made.method == 'damage_weighted':
            assert {each['where']['event'] for each in looks} == {'Cruise'}
            assert "Cruise's records" in looks[0]['effect']
            assert any('reads low' in note for note in made.notes)
    for made in (derive_annex([records[0]] * 5, **rule),
                 rm.derive_damage_weighted([records[0]] * 5 + [other], **rule)):
        assert not made.findings


def test_both_methods_say_how_far_they_are_over_the_damage_equivalent_level():
    b, times = 7.5, np.array([300.0, 40.0])
    records = [_of_event(_record(_matrix(1), weight=2.0), 'Cruise', times[0]),
               _of_event(_record(_matrix(2), weight=1.0), 'Cruise', times[0]),
               _of_event(_record(3 * _matrix(3)), 'Climb', times[1])]
    rule = {'exponent': b, 'service_seconds': 340.0, 'test_seconds': 170.0, 'margin_db': 1.0,
            'coherence_confidence': None, 'accept_above_cap': 'to compare them unheld'}
    made, annex = rm.derive_damage_weighted(records, **rule), derive_annex(records, **rule)
    events = np.array([(2 * _matrix(1) + _matrix(2)) / 3, 3 * _matrix(3)])[:, 1:]
    assert np.allclose(made.matrix, 10 ** 0.1 * np.tensordot(
        (times / 170) ** (2 / b), events, axes=1), rtol=1e-12, atol=1e-15)
    df = np.gradient(F[1:])
    for i in range(3):
        g = np.real(events[:, :, i, i])
        level = (times / 170 @ g ** (b / 2)) ** (2 / b)
        whole = (times / 170 @ (g @ df) ** (b / 2)) ** (2 / b)
        for ref in (made, annex):
            row = ref.levels[i]
            for key, line, of in (
                    ('damage_weighted_over_equivalent_db', 'over_equivalent', made),
                    ('annex_over_equivalent_db', 'annex_over_equivalent', annex)):
                lines = _db(of.autospectra[:, i] / level)
                worst = np.argmax(np.abs(lines))
                assert row[key] == pytest.approx(_db(of.autospectra[:, i] @ df / whole))
                assert row[f'worst_line_{line}_db'] == pytest.approx(lines[worst])
                assert row[f'worst_line_{line}_hz'] == F[1:][worst]
        assert made.levels[i]['damage_weighted_over_equivalent_db'] > 0


@pytest.mark.parametrize('count', [2, 3, 10])
def test_events_alike_are_over_by_the_count_to_one_less_two_over_the_exponent(count):
    rule = {**SAME, 'exponent': 7.5, 'accept_above_cap': 'to see it unheld'}
    made = rm.derive_damage_weighted([_record(_matrix(1))] * count, **rule)
    for row in made.levels:
        for key in ('damage_weighted_over_equivalent_db', 'worst_line_over_equivalent_db'):
            assert row[key] == pytest.approx(_db(count ** (1 - 2 / 7.5)))
        assert row['annex_over_equivalent_db'] == pytest.approx(0, abs=1e-9)
    assert bool(made.findings) == (_db(count ** (1 - 2 / 7.5)) > rm.EXCESS_LOOK_DB)
    # the margin is in the level delivered, and is no part of what is found
    margin = rm.derive_damage_weighted([_record(_matrix(1))] * count, **{**rule, 'margin_db': 6.0})
    assert margin.levels[0]['damage_weighted_over_equivalent_db'] == pytest.approx(
        made.levels[0]['damage_weighted_over_equivalent_db'] + 6.0)
    assert bool(margin.findings) == bool(made.findings)


@pytest.mark.parametrize('b, service, margin, cap, sums, annexes', [
    # one event, no compression, 6 dB of margin asked and 3 delivered: over
    (7.5, 1.0, 6.0, True, 3.0, 3.0), (7.5, 1.0, 6.0, False, 6.0, 6.0),
    # 14 to 1 at an exponent of 4 asks for 5.73 dB with no margin: 2.73 dB under
    (4.0, 14.0, 0.0, True, -2.73, -2.73), (4.0, 14.0, 3.0, True, -2.73, -2.73),
    (4.0, 14.0, 0.0, False, 0.0, 0.0), (4.0, 14.0, 3.0, False, 3.0, 3.0)])
def test_the_level_delivered_is_what_stands_over_the_damage_equivalent_level(
        b, service, margin, cap, sums, annexes):
    rule = {'exponent': b, 'service_seconds': service, 'test_seconds': 1.0, 'margin_db': margin,
            'accept_above_cap': '' if cap else 'to see it unheld'}
    for made in (rm.derive_damage_weighted([_record(_matrix(1))], **rule,
                                           hold_db=3.0 if cap else None),
                 derive_annex([_record(_matrix(1))], **rule)):
        assert 'sum_high_in_damage' not in [each['kind'] for each in made.findings]
        # beside the annex's level the sum is as it would be made, which is not held
        sum_db = sums if made.method == 'damage_weighted' else margin
        for row in made.levels:
            assert row['margin_db'] == margin
            for key, want in (('damage_weighted_over_equivalent_db', sum_db),
                              ('worst_line_over_equivalent_db', sum_db),
                              ('annex_over_equivalent_db', annexes),
                              ('worst_line_annex_over_equivalent_db', annexes)):
                assert row[key] == pytest.approx(want, abs=0.005)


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
                       frf=np.ones((20, 2, 1)), unmet='none')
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
                       cross='independent_drives', frf=np.ones((20, 2, 1)))
    assert np.allclose(kept.coherence(0, 1), 1.0) and np.allclose(kept.autospectra, [1.0, 4.0])
    assert 'approximate at 20 of 20 lines (5 to 100 Hz)' in kept.cross_terms
    with pytest.raises(ValueError, match='no drive moves channel 2'):
        independent_drive_coherency(np.ones((1, 2)), np.array([[[1.0], [0.0]]]))


def test_independent_drives_keep_the_nearest_drives_cross_terms_unless_told_not_to():
    levels = np.tile([1.0, 4.0], (20, 1))
    levels[:10, 1] = 1.0
    given = {'cross': 'independent_drives', 'frf': np.ones((20, 2, 1))}
    made = from_levels(F[1:], levels, NAMES[:2], **given)
    asked = from_levels(F[1:], levels, NAMES[:2], unmet='approximate', **given)
    assert np.array_equal(made.matrix, asked.matrix) and made.notes == asked.notes
    assert np.allclose(made.coherence(0, 1), 1.0) and np.allclose(made.autospectra, levels)
    (finding,) = made.findings
    assert finding['kind'] == 'levels_out_of_reach' and finding['person_only']
    assert finding['default_action'] == 'accept_approximate' and 'none_there' in finding['actions']
    assert "the nearest independent drives' cross terms were kept there" in finding['effect']
    # one drive at 1.25 / 1.0625 = 1.176 of the first level: 0.71 dB over it, 5.31 under the second
    over, under = _db(1.25 / 1.0625), _db(1.25 / 1.0625 / 4)
    first, second = (finding['size']['controls'][name] for name in NAMES[:2])
    assert first['worst_db'] == first['band_rms_db'] == pytest.approx(over)
    assert second['worst_db'] == second['band_rms_db'] == pytest.approx(under)
    said = ' '.join(made.notes)
    assert f'{NAMES[1]} is off by {under:+.2f} dB at worst, at 55 Hz, and {under:+.2f} dB in rms' in said
    # the least drive keeps its own default
    least = from_levels(F[1:], levels, NAMES[:2], **{**given, 'cross': 'minimum_drive'})
    assert np.all(least.matrix[10:, 0, 1] == 0)
    assert least.findings[0]['default_action'] == 'none_there'


@pytest.mark.parametrize('second, person', [(1.02, False), (2.38, False), (2.43, True)])
def test_a_person_is_asked_where_the_nearest_drives_miss_by_over_3_db(second, person):
    levels = np.tile([1.0, second], (20, 1))
    given = {'cross': 'independent_drives', 'frf': np.ones((20, 2, 1))}
    made = from_levels(F[1:], levels, NAMES[:2], **given)
    # the reference holds the levels asked for, exactly, whatever the drives give
    assert np.array_equal(made.autospectra, levels)
    (finding,) = made.findings
    # one drive at x = (1 + 1/s) / (1 + 1/s^2) of the first level
    x = (1 + 1 / second) / (1 + 1 / second ** 2)
    worst = max((_db(x), _db(x / second)), key=abs)
    assert finding['size']['worst_db'] == pytest.approx(worst)
    assert (abs(worst) > 3.0) == person == finding['person_only']
    assert finding['size']['look_db'] == rm.NEAREST_DRIVES_DB == 3.0
    assert len(made.notes) == 2 and all('in rms over those lines' in n for n in made.notes)
    # none by name asks a person at any miss
    assert from_levels(F[1:], levels, NAMES[:2], unmet='none', **given).findings[0]['person_only']


def test_the_miss_in_rms_is_that_of_the_lines_missed_alone():
    f, levels = F[1:], np.ones((20, 2))
    levels[10:, 1] = np.linspace(2.0, 8.0, 10)
    made = from_levels(f, levels, NAMES[:2], cross='independent_drives', frf=np.ones((20, 2, 1)))
    x = np.sum(1 / levels[10:], axis=1) / np.sum(1 / levels[10:] ** 2, axis=1)
    each = made.findings[0]['size']['controls'][NAMES[1]]
    assert each['band_rms_db'] == pytest.approx(_db(x.sum() / levels[10:, 1].sum()), abs=1e-6)
    assert each['worst_db'] == pytest.approx(_db(x[-1] / 8.0)) and each['frequency'] == f[-1]


@pytest.mark.parametrize('unmet', ['none', 'approximate'])
def test_cross_terms_are_labeled_line_by_line_where_drives_miss_the_levels(unmet):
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


# ---- the least drive that gives the levels ------------------------------------

def _plant(seed, lines, controls, drives):
    rng = np.random.default_rng(seed)
    return rng.normal(size=(lines, controls, drives, 2)) @ np.array([1.0, 1j])


def _trace(drives):
    return np.real(np.einsum('kii->k', drives))


def _needed(frf, response):
    """The total drive power of a response matrix, for a square response: the
    drives put back by the inverse, apart from anything under test."""
    inverse = np.linalg.inv(frf)
    return _trace(np.conj(inverse) @ response @ np.swapaxes(inverse, 1, 2))


def test_the_least_drive_of_two_controls_is_the_closed_form():
    frf, levels = _plant(1, 40, 2, 2), np.random.default_rng(2).uniform(0.1, 10.0, (40, 2))
    c, drives, error = rm.minimum_drive_coherency(levels, frf)
    # trace = sum_ij A_ij R_ji with A = (H H^H)^-1 is least for one motion whose phase turns the
    # cross term against A_12
    a = np.linalg.inv(frf @ np.conj(np.swapaxes(frf, 1, 2)))
    want = (np.real(a[:, 0, 0]) * levels[:, 0] + np.real(a[:, 1, 1]) * levels[:, 1]
            - 2 * np.abs(a[:, 0, 1]) * np.sqrt(levels.prod(axis=1)))
    assert np.allclose(_trace(drives), want, rtol=1e-5)
    assert np.abs(error).max() < 1e-4
    assert np.allclose(np.abs(c[:, 0, 1]), 1.0, atol=1e-5)


def test_the_least_drive_of_three_controls_is_that_of_every_phase_tried():
    frf, levels = _plant(3, 6, 3, 3), np.random.default_rng(4).uniform(0.3, 3.0, (6, 3))
    _c, drives, _error = rm.minimum_drive_coherency(levels, frf)
    turn = np.exp(1j * np.linspace(0, 2 * np.pi, 361))
    b, d = (each.ravel() for each in np.meshgrid(turn, turn))
    for k in range(6):
        # one motion with the levels as magnitudes; the first phase is free
        x = np.sqrt(levels[k]) * np.stack([np.ones_like(b), b, d], axis=1)
        tried = np.sum(np.abs(np.linalg.solve(frf[k], x.T)) ** 2, axis=0).min()
        got = _trace(drives)[k]
        assert got <= tried * (1 + 1e-6) and tried == pytest.approx(got, rel=2e-3)


def test_no_valid_matrix_with_the_levels_needs_less_and_independent_drives_need_no_less():
    frf = _plant(5, 30, 3, 3)
    levels = np.einsum('kia,ka->ki', np.abs(frf) ** 2,
                       np.random.default_rng(6).uniform(0.2, 2.0, (30, 3)))
    c, drives, error = rm.minimum_drive_coherency(levels, frf)
    least = _trace(drives)
    root = np.sqrt(levels)
    for seed in range(200):
        x = _plant(100 + seed, 30, 3, 1 + seed % 3)
        other = coherency(x @ np.conj(np.swapaxes(x, 1, 2)) + 1e-12 * np.eye(3))
        assert (_needed(frf, other * root[:, :, None] * root[:, None, :])
                >= least * (1 - 1e-6)).all()
    _c, power, missed = independent_drive_coherency(levels, frf)
    assert np.abs(missed).max() < 0.01 and (power.sum(axis=1) >= least * (1 - 1e-6)).all()
    # the drives and the cross terms are one: conj(H) S H^T, in this project's convention
    response = np.conj(frf) @ drives @ np.swapaxes(frf, 1, 2)
    assert np.allclose(np.real(np.einsum('kii->ki', response)), levels, rtol=1e-4)
    assert np.allclose(coherency(response), c, atol=1e-10)
    assert np.abs(error).max() < 1e-3


@pytest.mark.parametrize('controls, drives', [(3, 2), (3, 1), (2, 3)])
def test_the_least_drive_against_a_general_minimizer(controls, drives):
    """More controls than drives, where levels may be out of reach, and fewer:
    the penalized problem solved over S = V V^H by a quasi-Newton search."""
    from scipy.optimize import minimize

    rng = np.random.default_rng(7)
    frf = _plant(8, 3, controls, drives)
    levels = rng.uniform(0.3, 3.0, (3, controls))
    _c, found, error = rm.minimum_drive_coherency(levels, frf)
    for k in range(3):
        g = np.conj(frf[k]) / np.sqrt(levels[k])[:, None]

        def cost(x, weight, g=g):
            v = (x[:drives ** 2] + 1j * x[drives ** 2:]).reshape(drives, drives)
            r = 1 - np.sum(np.abs(g @ v) ** 2, axis=1)
            return weight * np.sum(np.abs(v) ** 2) + 0.5 * r @ r

        # the misfit first, and then, where there is none, the drive
        tries = [minimize(cost, rng.normal(size=2 * drives ** 2), args=(1e-5,), method='BFGS',
                          options={'gtol': 1e-10}).x for _ in range(8)]
        best = min(tries, key=lambda x: cost(x, 1e-5))
        root = np.linalg.cholesky(found[k] + 1e-14 * np.trace(found[k]).real * np.eye(drives))
        ours = np.concatenate([root.real.ravel(), root.imag.ravel()])
        assert cost(ours, 1e-5) <= cost(best, 1e-5) + 1e-7
        miss = 1 - 10 ** (error[k] / 10)
        assert 0.5 * miss @ miss <= cost(best, 0.0) + 1e-7
        if controls <= drives:
            assert np.abs(error[k]).max() < 0.001


def test_a_reference_by_the_least_drive_is_one_that_can_be_with_the_levels_asked():
    frf = _plant(9, 20, 6, 4)
    x = _plant(10, 20, 4, 4)
    levels = np.real(np.einsum('kii->ki', np.conj(frf) @ x @ np.conj(np.swapaxes(x, 1, 2))
                               @ np.swapaxes(frf, 1, 2)))
    made = from_levels(F[1:], levels, [f'{k}X+' for k in range(6)], cross='minimum_drive',
                       frf=frf)
    assert not made.findings and made.cross_terms == rm.CROSS_MINIMUM
    assert np.array_equal(made.autospectra, levels) and made.realizability().realizable
    assert any('this frequency response alone' in note for note in made.notes)


@pytest.mark.parametrize('unmet', ['none', 'approximate'])
def test_levels_no_drives_can_give_take_the_policy_for_them(unmet):
    asked = np.tile([1.0, 4.0], (20, 1))
    asked[:10, 1] = 1.0
    made = from_levels(F[1:], asked, NAMES[:2], cross='minimum_drive',
                       frf=np.ones((20, 2, 1)), unmet=unmet)
    (finding,) = made.findings
    assert finding['kind'] == 'levels_out_of_reach' and finding['person_only']
    assert 'no drives, correlated or not' in finding['effect']
    assert 'at 10 of 20 lines' in finding['effect']
    assert 'accept_by_name' in finding['actions'] and finding['default_action'] == 'none_there'
    # one drive: the nearest is that of independent drives
    assert finding['size']['worst_db'] == pytest.approx(_db(1.25 / 1.0625 / 4), abs=1e-3)
    assert np.allclose(made.coherence(0, 1)[:10], 1.0)
    assert np.allclose(made.coherence(0, 1)[10:], 1.0 if unmet == 'approximate' else 0.0)
    assert np.allclose(made.autospectra, asked) and made.realizability().realizable
    assert f'{unmet} at 10 of 20 lines' in made.cross_terms


def test_two_channels_nearly_alike_are_still_answered():
    frf = _plant(11, 60, 6, 6)
    frf[:, 1] = frf[:, 0] + frf[:, 1] / 30
    levels = np.random.default_rng(12).uniform(0.5, 2.0, (60, 6))
    c, drives, error = rm.minimum_drive_coherency(levels, frf)
    assert np.isfinite(drives).all() and np.linalg.eigvalsh(c).min() > -1e-9
    assert np.abs(error).max() < 0.01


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


def test_a_repair_is_written_into_the_provenance():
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


# ---- the pattern a matrix holds ----

def test_the_channel_pattern_has_the_leads_the_signals_had():
    """The second channel leads the first by 60 degrees at twice its size, in records whose
    matrix the package makes itself."""
    from hertzforge.core.data import Psd, TimeHistory

    rate, count = 256, 2048
    x = np.random.default_rng(3).standard_normal(count)
    y = 2 * np.fft.irfft(np.fft.rfft(x) * np.exp(1j * np.pi / 3), count)
    psd = TimeHistory(np.arange(count) / rate, np.array([x, y]), response_dof=['1X+', '2X+'],
                      ordinate_dim='acceleration').compute_cpsds()
    matrix = psd.ordinate.T.reshape(-1, 2, 2)[10:-10]
    pattern, values = rm.channel_pattern(matrix)
    assert np.allclose(pattern[:, 1] / pattern[:, 0], 2 * np.exp(1j * np.pi / 3), rtol=1e-6)
    assert np.allclose(np.conj(pattern[:, :, None]) * pattern[:, None, :], matrix,
                       rtol=1e-6, atol=1e-12 * np.abs(matrix).max())
    assert np.allclose(values[:, 1], np.real(np.trace(matrix, axis1=1, axis2=2)))
    # the bare eigenvector is the mirror of it: the lead reads as a lag
    bare = np.linalg.eigh(matrix)[1][:, :, -1]
    assert np.allclose(np.angle(bare[:, 1] / bare[:, 0]), -np.pi / 3)
    # and a principal shape read off the spectra has the lead too
    lines = slice(10, -10)
    inside = Psd(psd.abscissa[lines], psd.ordinate[:, lines], response_dof=psd.response_dof,
                 reference_dof=psd.reference_dof, ordinate_dim='acceleration**2/frequency')
    _dofs, shapes, _quantity = inside.principal_shapes()
    assert np.allclose(np.angle(shapes[1] / shapes[0]), np.pi / 3)


# ---- what a coverage is a statement about ----

@pytest.mark.parametrize('statistic, states', [
    ('tolerance', True), ('envelope', False), ('mean_k', False)])
def test_a_coverage_is_said_to_hold_one_response_at_a_time(statistic, states):
    # an envelope is asked for by no coverage
    more = {'k': 2.0} if statistic == 'mean_k' else {}
    f = np.arange(10.0, 20.0)
    records = [RecordMatrix(f, np.broadcast_to(s * np.eye(2), (10, 2, 2)), ('1X+', '2X+'),
                            200.0, 1.0) for s in (1.0, 2.0, 3.0)]
    notes = ' '.join(rm.derive_limit_rebuild(records, statistic=statistic, **more).notes)
    assert ('at each control and each linear combination of them, one at a time' in notes) \
        == states
    assert ('not a statement about whole flights' in notes) == states


# ---- the buzz test ----

def _lab(channels=3, drives=2, lines=12, seed=5):
    rng = np.random.default_rng(seed)
    f = np.arange(20.0, 20.0 + lines)
    h = rng.normal(size=(lines, channels, drives)) + 1j * rng.normal(
        size=(lines, channels, drives))
    return f, h, rng.uniform(0.1, 9.0, (lines, channels)), NAMES[:channels]


def test_two_controls_and_two_drives_have_the_buzz_tests_closed_form():
    """h = [[1, 1], [j, 0]]: the response to equal drives is [[2, j], [-j, 1]], so the
    coherence is 1/2 and the second leads the first by 90 degrees; levels 8 and 2."""
    f = np.array([10.0, 11.0])
    h = np.broadcast_to(np.array([[1, 1], [1j, 0]]), (2, 2, 2))
    levels = np.broadcast_to([8.0, 2.0], (2, 2))
    made = from_levels(f, levels, NAMES[:2], cross='buzz_test', frf=h)
    assert np.allclose(made.matrix[0], [[8, 4j / np.sqrt(2)], [-4j / np.sqrt(2), 2]])
    assert np.allclose(made.coherence(0, 1), 0.5) and np.allclose(made.phase(0, 1), 90.0)
    # with the first drive alone the two move as one, and the pattern reads its lead
    alone = from_levels(f, levels, NAMES[:2], cross='buzz_test', frf=h, drive_levels=[3.0, 0.0])
    assert np.allclose(alone.coherence(0, 1), 1.0)
    pattern, _values = rm.channel_pattern(alone.matrix)
    assert np.allclose(pattern[:, 1] / pattern[:, 0], 0.5j)


def test_the_buzz_test_meets_the_levels_exactly_and_is_realizable():
    f, h, levels, names = _lab(channels=3, drives=2)
    made = from_levels(f, levels, names, cross='buzz_test', frf=h)
    assert np.array_equal(made.autospectra, levels)
    assert not made.realizability().failing.any()
    assert not made.findings and made.cross_terms.startswith(rm.CROSS_BUZZ)
    assert made.settings == {'low_level_input': 'frequency response',
                             'drive_levels': [1.0, 1.0]}
    assert 'equal' in ' '.join(made.notes)


def test_a_measured_low_level_run_gives_what_the_response_it_comes_from_gives():
    f, h, levels, names = _lab()
    drive = np.array([1.0, 5.0])
    run = np.einsum('kia,a,kja->kij', np.conj(h), drive, h)
    measured = from_levels(f, levels, names, cross='buzz_test', low_level=0.01 * run)
    unequal = from_levels(f, levels, names, cross='buzz_test', frf=h, drive_levels=drive)
    assert np.allclose(measured.matrix, unequal.matrix, rtol=1e-12)
    assert measured.settings == {'low_level_input': 'measured matrix', 'drive_levels': None}
    assert unequal.settings['drive_levels'] == [1.0, 5.0]
    # only the drives' levels against one another count, and they do count
    scaled = from_levels(f, levels, names, cross='buzz_test', frf=h, drive_levels=7 * drive)
    assert np.allclose(scaled.matrix, unequal.matrix, rtol=1e-12)
    equal = from_levels(f, levels, names, cross='buzz_test', frf=h)
    assert not np.allclose(equal.matrix, unequal.matrix, rtol=1e-2)
    assert np.array_equal(equal.autospectra, unequal.autospectra)


def test_a_line_the_low_level_run_says_nothing_at_is_named_and_not_filled_in_silence():
    f, h, levels, names = _lab(lines=40)
    h = h.copy()
    h[3, 1] = 0.0
    made = from_levels(f, levels, names, cross='buzz_test', frf=h)
    assert np.allclose(made.matrix[3, 1, [0, 2]], 0) and made.matrix[3, 0, 2] != 0
    assert np.array_equal(made.autospectra, levels)
    assert any(f'{names[1]} does not respond' in each and '(23 Hz)' in each
               for each in made.notes)
    assert not made.findings                                    # one line of forty
    run = np.einsum('kia,kja->kij', np.conj(h), h)
    run[10:14, 0, 1] *= 5.0                                     # a coherence above one
    run[10:14, 1, 0] *= 5.0
    run[20] = np.nan
    made = from_levels(f, levels, names, cross='buzz_test', low_level=run)
    off = ~np.eye(3, dtype=bool)
    assert (made.matrix[10:14][:, off] == 0).all() and (made.matrix[20][off] == 0).all()
    assert not made.realizability().failing.any()
    assert any('30 to 33 Hz, 40 Hz' in each for each in made.notes)
    (finding,) = made.findings
    assert finding['kind'] == 'low_level_unusable' and finding['where']['count'] == 6
    assert finding['size'] == {'share': 0.15, 'allowed': rm.LOW_LEVEL_SHARE}
    assert '6 of 40 lines' in made.cross_terms


def test_what_the_buzz_test_cannot_read_is_refused():
    f, h, levels, names = _lab()
    run = np.einsum('kia,kja->kij', np.conj(h), h)
    given = {'frequencies': f, 'levels': levels, 'channels': names}
    for more, words in (({}, 'needs'), ({'frf': h, 'low_level': run}, 'one of the two'),
                        ({'low_level': run, 'drive_levels': [1, 1]}, 'measured'),
                        ({'frf': h, 'drive_levels': [1.0]}, '1 drive level for 2 drives'),
                        ({'frf': h, 'drive_levels': [0.0, 0.0]}, 'above zero'),
                        ({'frf': h, 'drive_levels': [1.0, -1.0]}, 'below zero'),
                        ({'frf': h, 'unmet': 'none'}, 'unmet'),
                        ({'low_level': run[:, :2, :2]}, 'lines x channels x channels'),
                        ({'frf': 0 * h}, 'no line')):
        with pytest.raises(ValueError, match=words):
            from_levels(**given, cross='buzz_test', **more)
    for more in ({'low_level': run}, {'drive_levels': [1.0, 1.0]}):
        with pytest.raises(ValueError, match='buzz test'):
            from_levels(**given, cross='independent_drives', frf=h, **more)


def _modal_frf(lines=400, seed=0):
    """Three channels over three drives through six modes, response over drive."""
    rng = np.random.default_rng(seed)
    f = np.linspace(10.0, 500.0, lines)
    at, into = rng.standard_normal((3, 6)), rng.standard_normal((3, 6))
    fn = np.linspace(40.0, 450.0, 6)
    each = f[:, None] ** 2 / (fn ** 2 - f[:, None] ** 2 + 2j * 0.02 * fn * f[:, None])
    return f, np.einsum('im,km,jm->kij', at, each, into)


def test_whether_levels_can_be_given_does_not_depend_on_the_units_of_a_drive():
    f, h = _modal_frf()
    y = np.ones((f.size, 3))
    for factor in (1.0, 1e-4, 1e-2, 1e2, 1e4):
        units = np.array([1.0, factor, 1.0])
        c, drives, error = rm.minimum_drive_coherency(y, h * units)
        # square and of full rank, so every set of levels can be given
        assert np.abs(error).max() < rm.LEVELS_MET_DB, factor
        assert np.linalg.eigvalsh(c).min() > -1e-9 and np.linalg.eigvalsh(drives).min() >= -1e-9 * (
            np.real(np.trace(drives, axis1=1, axis2=2)).max())
        made = from_levels(f, y, NAMES, cross='minimum_drive', frf=h * units)
        assert not made.findings and np.allclose(made.autospectra, y)
    # one drive cannot give three channels levels that do not go with it, in any unit
    out = [np.abs(rm.minimum_drive_coherency(y, h[:, :, :1] * factor)[2]).max(axis=1)
           > rm.LEVELS_MET_DB for factor in (1e-4, 1.0, 1e4)]
    assert out[0].all() and all(np.array_equal(each, out[0]) for each in out)
    # nor two, whichever of them is in another unit
    two = [np.abs(rm.minimum_drive_coherency(y, h[:, :, :2] * np.array(units))[2]).max(axis=1)
           > rm.LEVELS_MET_DB for units in ((1.0, 1.0), (1.0, 1e-4), (1e4, 1.0), (1.0, 1e4))]
    assert two[0].any() and [int(np.sum(each != two[0])) for each in two] == [0, 0, 0, 0]


def _near_singular(controls, drives, lines=60, condition=1e6):
    """Responses whose singular values run evenly, in decibels, from one down to 1 / condition."""
    u, _values, v = np.linalg.svd(_plant(7, lines, controls, drives), full_matrices=False)
    return (u * np.geomspace(1.0, 1.0 / condition, controls)) @ v


@pytest.mark.parametrize('controls, drives', [(2, 2), (3, 3), (4, 4), (3, 5)])
def test_a_response_near_singular_still_gives_any_levels(controls, drives):
    """Solved for the drives, rounding hides the slope the solver has to bring to zero, and whether
    it stops hangs on the last digits: lines in one unit were called out of reach at random."""
    frf = _near_singular(controls, drives)
    levels = np.random.default_rng(8).uniform(0.1, 10.0, (60, controls))
    f, names = np.arange(1.0, 61.0), [f'{k}X+' for k in range(controls)]
    for unit in (1.0, 1e-4, 445.0):
        units = np.where(np.arange(drives) == 1, unit, 1.0)
        c, power, error = rm.minimum_drive_coherency(levels, frf * units)
        assert np.abs(error).max() < rm.LEVELS_MET_DB, unit
        assert np.linalg.eigvalsh(c).min() > -1e-9 and np.isfinite(power).all()
        made = from_levels(f, levels, names, cross='minimum_drive', frf=frf * units)
        assert not made.findings and (made.coherence(0, 1) > 0).any()


def test_the_least_drive_through_a_response_near_singular_is_the_closed_form():
    """On ten copies apart in the last digit, as another processor's arithmetic would be: drives
    that used up `LEVELS_MET_DB` for a tenth less power were the answer on some and not others."""
    rng = np.random.default_rng(8)
    frf, levels = np.tile(_near_singular(2, 2), (10, 1, 1)), rng.uniform(0.1, 10.0, (60, 2))
    frf, levels = frf * (1 + 2e-16 * rng.standard_normal(frf.shape)), np.tile(levels, (10, 1))
    for unit in (1.0, 1e-4, 445.0):
        units = np.array([1.0, unit])
        c, drives, _error = rm.minimum_drive_coherency(levels, frf * units)
        back = np.linalg.inv(np.conj(frf * units))
        a = np.conj(np.swapaxes(back, 1, 2)) @ back
        want = (np.real(a[:, 0, 0]) * levels[:, 0] + np.real(a[:, 1, 1]) * levels[:, 1]
                - 2 * np.abs(a[:, 0, 1]) * np.sqrt(levels.prod(axis=1)))
        assert np.allclose(_trace(drives), want, rtol=1e-4), unit
        # one motion, turned against the cross term of the cost
        assert np.allclose(c[:, 0, 1], -a[:, 0, 1] / np.abs(a[:, 0, 1]), atol=0.02), unit


def test_the_least_drive_of_pairs_all_but_alike_is_what_their_difference_takes():
    """Two pairs, each [[1, 0], [1, e]] over its own two drives: a pair takes y1 +
    (sqrt(y2) - sqrt(y1))^2 / e^2, and turning the drives by a unitary matrix changes nothing. The
    pair nearest alike has equal levels, so what it takes is lost beside what it could."""
    rng = np.random.default_rng(3)
    levels = rng.uniform(0.5, 2.0, (60, 4))
    levels[:, 1] = levels[:, 0] * rng.choice([0.5, 2.0], 60)
    levels[:, 3] = levels[:, 2]
    frf = np.zeros((60, 4, 4), dtype=complex)
    frf[:, [0, 1], 0] = frf[:, [2, 3], 2] = 1.0
    frf[:, 1, 1], frf[:, 3, 3] = 1e-5, 1e-7
    turn = np.linalg.qr(rng.normal(size=(60, 4, 4, 2)) @ np.array([1, 1j]))[0]
    _c, drives, error = rm.minimum_drive_coherency(levels, frf @ turn)
    apart = np.sqrt(levels[:, 1]) - np.sqrt(levels[:, 0])
    want = levels[:, 0] + levels[:, 2] + apart ** 2 / 1e-5 ** 2
    assert np.abs(error).max() < rm.LEVELS_MET_DB
    assert np.allclose(_trace(drives), want, rtol=0.01)


def test_no_other_penalty_finds_drives_of_less_power():
    """Six controls, where the least power is under the rounding of the response's own solve."""
    frf = _near_singular(6, 6, condition=1e7)
    _c, drives, error = rm.minimum_drive_coherency(np.ones((60, 6)), frf)
    assert np.abs(error).max() < rm.LEVELS_MET_DB
    g, tried = np.conj(frf), 0
    for power in 10.0 ** np.arange(6, 12):
        other = rm._least_drives(g, np.full(60, power))
        got = np.real(np.einsum('kia,kab,kib->ki', g, other, np.conj(g)))
        met = np.abs(_db(np.maximum(got, 1e-30))).max(axis=1) < 1e-3
        assert (_trace(other)[met] > 0.98 * _trace(drives)[met]).all(), power
        tried += int(met.sum())
    assert tried > 60


def test_the_least_drive_does_not_hang_on_the_last_digits_of_the_response():
    _f, h = _modal_frf()
    rng = np.random.default_rng(0)
    for unit in (1.0, 1e-4):
        copies = h[24] * np.array([1.0, unit, 1.0]) * (1 + 1e-15 * rng.standard_normal((300, 3, 3)))
        c, drives, error = rm.minimum_drive_coherency(np.ones((300, 3)), copies)
        assert np.abs(error).max() < rm.LEVELS_MET_DB, unit
        assert np.abs(c - c[0]).max() < 1e-3 and np.ptp(_trace(drives)) < 1e-3 * _trace(drives)[0]


def test_the_buzz_test_claims_what_was_shown_and_no_more():
    """In the note, the operation's help and the guide: better than none with a mounting like the
    field's, in simulation; never the best choice, a boundary it fails at or an error to accept."""
    from pathlib import Path

    from hertzforge.service import ops_specify_mimo as mimo

    (levels,) = [each for each in mimo.OPERATIONS if each.id == 'project.reference_from_levels']
    guide = (Path(__file__).parents[1] / 'docs' / 'specify.md').read_text(encoding='utf-8')
    (part,) = [each for each in guide.split('\n- **') if each.startswith('Buzz test**')]
    part = ' '.join(part.split('\n\n')[0].split())
    for said in (rm.BUZZ_HOLDS, levels.summary, part):
        for words in ('simplicity and its published use', 'in simulation on two model families',
                      'depended on the drive estimate', 'shrinks as the mounting departs'):
            assert words in said, words
        assert not re.search(r'No choice of cross|fair choice|best|revers|acceptable|\d ?%', said)
    for said in (levels.summary, part):
        assert 'minimum drive did better with a truncated inverse' in said
        assert 'exploratory' in said


# ---- a limit of the levels, from first principles ------------------------------------------

DRAWN_DB = 3.0


def _drawn(count, lines=4000, seed=11):
    """Records whose levels in decibels are drawn afresh at each line and channel from a normal of
    mean 0 and `DRAWN_DB`: a line and a channel is one trial of a limit."""
    rng = np.random.default_rng(seed)
    decibels = DRAWN_DB * rng.standard_normal((count, lines, 3))
    f = np.linspace(1.0, 2000.0, lines)
    records = [RecordMatrix(f, 10.0 ** (each[:, :, None] / 10.0) * np.eye(3), ('1Z+', '2Z+', '3Z+'),
                            100.0, 1.0, 'g', f'Run {k}', 'hardware')
               for k, each in enumerate(decibels)]
    return records, decibels


@pytest.mark.parametrize(('count', 'given'), [
    (3, {'coverage': 0.95, 'confidence': 0.5}), (5, {'coverage': 0.95, 'confidence': 0.9}),
    (12, {'coverage': 0.99, 'confidence': 0.9}),
    (4, {'coverage': 0.95, 'confidence': 0.9, 'sigma_db': DRAWN_DB})])
def test_a_tolerance_limit_covers_what_it_says_as_often_as_it_says(count, given):
    """Counted: at the stated share of trials the limit is over the level that the stated share of
    all records there could ever be is under."""
    from scipy.stats import nct, norm

    records, decibels = _drawn(count)
    made = derive_limit_rebuild(records, coherence_confidence=None, **given)
    limit = 10.0 * np.log10(made.autospectra)
    covers = (limit >= norm.ppf(given['coverage']) * DRAWN_DB).mean()
    assert covers == pytest.approx(given['confidence'], abs=5 * np.sqrt(0.25 / limit.size))
    mean, z = decibels.mean(axis=0), norm.ppf(given['coverage'])
    want = (mean + DRAWN_DB * (z + norm.ppf(given['confidence']) / np.sqrt(count))
            if 'sigma_db' in given else mean + decibels.std(axis=0, ddof=1) * nct.ppf(
                given['confidence'], count - 1, z * np.sqrt(count)) / np.sqrt(count))
    np.testing.assert_allclose(limit, want, atol=1e-6)


def test_a_distribution_free_limit_covers_at_least_as_often_as_it_says():
    from scipy.stats import norm

    records, decibels = _drawn(12)
    made = derive_limit_rebuild(records, statistic='distribution_free', coverage=0.8,
                                confidence=0.9, coherence_confidence=None)
    limit = 10.0 * np.log10(made.autospectra)
    # the highest of 12 is over the 80 percent point in all but 0.8 ** 12 of trials
    np.testing.assert_allclose(limit, decibels.max(axis=0), atol=1e-9)
    assert (limit >= norm.ppf(0.8) * DRAWN_DB).mean() == pytest.approx(1 - 0.8 ** 12, abs=0.01)


def test_the_limit_holds_for_a_combination_of_controls_where_records_differ_by_a_level():
    rng = np.random.default_rng(5)
    whole = _matrix(5, lines=40)
    up = np.array([0.0, 2.0, -1.0, 4.0, 1.5])
    f = np.linspace(20.0, 2000.0, 40)
    made = derive_limit_rebuild(
        [RecordMatrix(f, whole * 10 ** (each / 10), ('1Z+', '2Z+', '3Z+'), 100.0, 1.0, 'g',
                      f'Run {k}', 'hardware') for k, each in enumerate(up)],
        coverage=0.95, confidence=0.9, coherence_confidence=None)
    from scipy.stats import nct, norm

    factor = nct.ppf(0.9, 4, norm.ppf(0.95) * np.sqrt(5)) / np.sqrt(5)
    want = 10.0 ** ((up.mean() + factor * up.std(ddof=1)) / 10.0)
    for _k in range(5):
        w = rng.standard_normal(3) + 1j * rng.standard_normal(3)
        got = np.real(np.einsum('i,kij,j->k', w.conj(), made.matrix, w))
        np.testing.assert_allclose(got, want * np.real(np.einsum('i,kij,j->k', w.conj(), whole, w)),
                                   rtol=1e-6)
