"""What an object's fingerprint holds, and what a comparison by one sees."""

import json

import numpy as np
import pytest

from hertzforge.core.data import Psd, TimeHistory
from hertzforge.core.environment import content_hash
from hertzforge.core.fingerprint import (
    DIFFERS,
    IDENTICAL,
    SAMPLES,
    UNCONFIRMED,
    WITHIN,
    _apart,
    _summary,
    _tolerance,
    _weights,
    compare,
    take,
)


def spectrum(values, dof='1Z+'):
    values = np.asarray(values)
    return Psd(np.arange(values.size) + 1.0, [values], response_dof=[dof],
               ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')


def history(values):
    values = np.atleast_2d(values)
    return TimeHistory(np.arange(values.shape[1]) / 1000.0, values,
                       response_dof=[f'{k + 1}Z+' for k in range(len(values))],
                       ordinate_dim='acceleration', ordinate_unit='m/s**2')


NOISE = np.random.default_rng(5).normal(size=5000)


def test_the_hash_is_the_content_hash_and_json_holds_the_rest():
    obj = history(NOISE)
    sha256, held = take(obj, 'Run')
    assert sha256 == content_hash(obj)
    assert json.loads(json.dumps(held, allow_nan=False)) == held
    assert take(obj, 'Run')[1] == held and take(obj, 'Other')[1] != held
    field = held['fields']['data/ordinate']
    assert field['shape'] == [1, 5000] and len(field['sampled']) <= SAMPLES
    # some 40 bytes to a value: the size does not follow the record's length
    assert len(json.dumps(held)) < 5000


def test_the_places_sampled_do_not_move():
    """They come from SHA-256, so every platform and numpy samples the same."""
    held = take(history(np.arange(1000.0)), 'Run')[1]['fields']['data/ordinate']['sampled']
    assert held[0] == 0.0 and held[-1] == 999.0
    assert held[1:4] == [7.0, 85.0, 88.0]


@pytest.mark.parametrize('how', ['summary', 'values'])
@pytest.mark.parametrize('values', [
    NOISE, 1e-9 * np.abs(NOISE), np.zeros(100),
    np.r_[np.nan, np.inf, -np.inf, NOISE]], ids=['noise', 'small', 'zero', 'not finite'])
def test_a_last_bit_is_the_same_and_a_part_in_a_thousand_is_not(values, how):
    first = history(values)
    recorded = take(first, 'Run')[1]
    held = first if how == 'values' else None
    assert compare(recorded, first, held=first)['verdict'] == IDENTICAL
    one = np.asarray(first.ordinate)
    moved = history(np.where(np.isfinite(one), np.nextafter(one, one.dtype.type(np.inf)), one))
    if values.any():
        said = compare(recorded, moved, held=held)
        assert said['verdict'] == WITHIN and said['by'] == how
        assert 0 < said['difference'] <= said['tolerance']
        said = compare(recorded, history(one * 1.001), held=held)
        assert said['verdict'] == DIFFERS and 'data/ordinate' in said['where'][0]
        assert said['difference'] == pytest.approx(1e-3, rel=0.02)
    else:
        assert compare(recorded, history(one + 1.0), held=held)['verdict'] == DIFFERS


def test_single_precision_is_held_to_its_own_last_bits():
    one = NOISE.astype(np.float32)
    recorded = _summary(one, 'Run')
    apart, _said = _apart('x', recorded, _summary(np.nextafter(one, np.float32(9)), 'Run'))
    assert 1e-9 < apart <= _tolerance('float32', 1e-9) < 1e-6
    assert _apart('x', recorded, _summary(one * np.float32(1.00001), 'Run'))[0] \
        > _tolerance('float32', 1e-9)


def test_one_value_changed_where_none_was_sampled_moves_the_sum():
    recorded = take(history(NOISE), 'Run')[1]
    sampled = set(recorded['fields']['data/ordinate']['sampled'])
    changed = NOISE.copy()
    at = next(k for k in range(NOISE.size) if NOISE[k] not in sampled and abs(NOISE[k]) < 1)
    changed[at] *= 1.01
    said = compare(recorded, history(changed))
    assert said['verdict'] == DIFFERS and 'a sum over all its values' in said['where'][0]
    said = compare(recorded, history(changed), held=history(NOISE))
    assert f'data/ordinate at [0, {at}]' in said['where'][0]
    assert said['difference'] == pytest.approx(0.01 / 1.01, rel=1e-6)


def test_a_small_value_is_not_hidden_by_a_large_one():
    """A floor 120 dB under a peak that doubles is a real change; one that is only the
    rounding of the peak is not."""
    values = np.r_[1.0, np.full(9, 1e-12)]
    recorded = take(spectrum(values), 'Run')[1]
    assert compare(recorded, spectrum(np.r_[1.0, np.full(9, 2e-12)]))['verdict'] == DIFFERS
    values = np.r_[1.0, np.full(9, 1e-17)]
    recorded = take(spectrum(values), 'Run')[1]
    assert compare(recorded, spectrum(np.r_[1.0, np.full(9, 3e-17)]))['verdict'] == WITHIN


def test_a_complex_change_of_phase_alone_is_seen():
    from hertzforge.core.data import Spectrum

    def made(turn):
        values = np.exp(1j * np.arange(200.0)) * turn
        return Spectrum(np.arange(200.0) + 1, [values], response_dof=['1Z+'],
                        ordinate_dim='acceleration', ordinate_unit='m/s**2')

    recorded = take(made(1.0), 'Run')[1]
    assert compare(recorded, made(np.exp(1e-14j)))['verdict'] == WITHIN
    assert compare(recorded, made(np.exp(1e-3j)))['verdict'] == DIFFERS


def test_a_text_a_shape_and_a_kind_are_the_same_or_not():
    recorded = take(spectrum(np.ones(50)), 'Run')[1]
    said = compare(recorded, spectrum(np.ones(50), dof='2Z+'))
    assert said['verdict'] == DIFFERS and said['difference'] is None
    assert said['where'] == ["data/response_dof: was ['1Z+'] and is ['2Z+']"]
    said = compare(recorded, spectrum(np.ones(51)))
    assert any('its shape was [1, 50] and is [1, 51]' in each for each in said['where'])
    assert compare(recorded, history(np.ones(50)))['verdict'] == DIFFERS


def test_what_a_later_release_adds_is_said_and_is_no_difference():
    obj = spectrum(np.ones(50))
    recorded = take(obj, 'Run')[1]
    recorded['fields'].pop('data@interpolation')
    said = compare(recorded, obj)
    assert said['verdict'] == WITHIN and said['added'] == ['data@interpolation']
    recorded['fields']['data/gone'] = {'text': 'was here'}
    said = compare(recorded, obj)
    assert said['verdict'] == DIFFERS and said['where'] == ['data/gone is not there now']


def test_the_weights_do_not_move():
    """Whole-number arithmetic from the seed and the position alone: a record made on another
    platform or by another numpy is read with the weights it was made with."""
    assert _weights(1, 0, 3).tolist() == [
        [0.8623199462890625, -0.9234466552734375, 0.833465576171875],
        [-0.535186767578125, 0.896697998046875, -0.981231689453125],
        [0.67938232421875, -0.5532379150390625, -0.636444091796875],
        [-0.566558837890625, -0.7457733154296875, -0.9709930419921875]]
    assert np.array_equal(_weights(7, 100, 50), _weights(7, 0, 150)[:, 100:])
    size = np.abs(_weights(3, 0, 100000))
    assert size.min() >= 0.5 and size.max() < 1.0
    assert np.abs(_weights(3, 0, 100000).mean(axis=1)).max() < 0.01


def unsampled(recorded, values):
    """The places of `values` that a sample of it did not hold and that are no extreme."""
    held = set(recorded['fields']['data/ordinate']['sampled'])
    return [k for k, value in enumerate(np.ravel(values))
            if value not in held and np.min(values) < value < np.max(values)]


def shaped_spectrum():
    """Three records of 1981 lines falling over ten decades, as a measured density does."""
    drawn = np.random.default_rng(11)
    f = np.arange(20.0, 2001.0)
    return np.array([scale * (f / 20.0) ** -5 * drawn.chisquare(20, f.size) / 20
                     for scale in (1.0, 1.3, 1.7)])


def three(values):
    return Psd(np.arange(20.0, 2001.0), values, response_dof=['1Z+', '2Z+', '3Z+'],
               ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')


def test_a_rearranged_spectrum_is_not_the_same():
    """Two records exchanged at every line that held no sampled value or extreme: the count, the
    smallest, the largest, the sums and the sample are all as they were."""
    values = shaped_spectrum()
    recorded = take(three(values), 'Run')[1]
    free = np.zeros(values.size, bool)
    free[unsampled(recorded, values)] = True
    free = free.reshape(values.shape)
    lines = free[0] & free[2]
    assert lines.sum() > 1900
    moved = values.copy()
    moved[0, lines], moved[2, lines] = values[2, lines], values[0, lines]
    said = compare(recorded, three(moved))
    assert said['verdict'] == DIFFERS and 'data/ordinate' in said['where'][0]


def test_a_sorted_history_is_not_the_same():
    values = np.random.default_rng(3).normal(size=200_000)
    recorded = take(history(values), 'Run')[1]
    free = unsampled(recorded, values)
    moved = values.copy()
    moved[free] = np.sort(values[free])
    assert compare(recorded, history(moved))['verdict'] == DIFFERS


def test_a_reversed_segment_is_not_the_same():
    drawn = np.random.default_rng(4)
    values = drawn.normal(size=100_000)
    recorded = take(history(values), 'Run')[1]
    for _ in range(30):
        at = int(drawn.integers(values.size - 100))
        moved = values.copy()
        moved[at:at + 100] = moved[at:at + 100][::-1]
        assert compare(recorded, history(moved))['verdict'] == DIFFERS


def test_one_value_changed_anywhere_is_never_the_same():
    """200 trials: a place drawn at random in a spectrum over ten decades, changed by a part in
    a hundred to a part in ten thousand, up or down. None may be called the same, and where the
    value is not a quiet one the answer is that it differs."""
    drawn = np.random.default_rng(6)
    values = shaped_spectrum()
    recorded = take(three(values), 'Run')[1]
    verdicts = []
    for _ in range(200):
        at = tuple(drawn.integers(values.shape))
        moved = values.copy()
        moved[at] *= 1.0 + drawn.choice([-1, 1]) * 10 ** drawn.uniform(-4, -2)
        said = compare(recorded, three(moved))['verdict']
        verdicts.append(said)
        assert said in (DIFFERS, UNCONFIRMED), at
        if values[at] > 1e-3 * values.max():
            assert said == DIFFERS, at
    assert len(verdicts) == 200


@pytest.mark.parametrize('seed', range(4))
def test_one_sample_changed_anywhere_in_a_history_is_never_the_same(seed):
    drawn = np.random.default_rng(seed)
    values = drawn.normal(size=20_000)
    recorded = take(history(values), f'Run {seed}')[1]
    for _ in range(50):
        moved = values.copy()
        at = int(drawn.integers(values.size))
        moved[at] += drawn.choice([-1, 1]) * 10 ** drawn.uniform(-3, 0)
        assert compare(recorded, history(moved))['verdict'] == DIFFERS, at


def test_a_loud_channel_does_not_hide_a_quiet_one():
    values = np.random.default_rng(8).normal(size=(2, 100_000)) * [[1e5], [1.0]]
    recorded = take(history(values), 'Run')[1]
    moved = values.copy()
    moved[1, 500:510] = 0.0
    said = compare(recorded, history(moved))
    assert said['verdict'] == DIFFERS and 'part 2 of 2' in said['where'][0]


def test_a_quiet_value_that_changed_is_not_confirmed():
    values = np.r_[np.ones(500), np.full(500, 1e-11)]
    recorded = take(spectrum(values), 'Run')[1]
    values[700] *= 1.5
    said = compare(recorded, spectrum(values))
    assert said['verdict'] == UNCONFIRMED and 'small ones may not' in said['where'][0]


def test_a_sample_that_agrees_is_not_a_confirmation():
    """A record from before projections were kept."""
    obj = history(NOISE)
    recorded = json.loads(json.dumps(take(obj, 'Run')[1]))
    for field in recorded['fields'].values():
        field.pop('projections', None)
    del recorded['weights']
    said = compare(recorded, obj)
    assert said['verdict'] == UNCONFIRMED and said['by'] == 'sample'
    assert 'the sample of its values that was recorded agrees' in said['where'][0]
    assert compare(recorded, obj, held=obj)['verdict'] == IDENTICAL
    other = {**take(obj, 'Run')[1], 'weights': 'another/1'}
    assert compare(other, obj)['verdict'] == UNCONFIRMED


def test_whole_numbers_are_the_same_or_not():
    values = np.arange(1000, dtype=np.int64) + 10**12
    recorded = _summary(values, 'Run')
    assert _apart('x', recorded, _summary(values.copy(), 'Run'))[0] == 0.0
    values[[400, 401]] = values[[401, 400]]
    assert _apart('x', recorded, _summary(values, 'Run'))[0] == np.inf


def test_a_gap_that_moved_is_seen():
    values = NOISE.copy()
    values[1000] = np.nan
    recorded = take(history(values), 'Run')[1]
    assert compare(recorded, history(values))['verdict'] == WITHIN
    values[[1000, 1001]] = values[[1001, 1000]]
    assert compare(recorded, history(values))['verdict'] == DIFFERS


def test_very_large_and_very_small_values_have_projections():
    for scale in (1e300, 1e-300):
        recorded = take(history(NOISE * scale), 'Run')[1]
        json.dumps(recorded, allow_nan=False)
        assert compare(recorded, history(NOISE * scale))['verdict'] == WITHIN
        assert compare(recorded, history(NOISE[::-1] * scale))['verdict'] == DIFFERS


@pytest.mark.parametrize('size', [1e200, 1e307, 1.7e308])
def test_numbers_near_the_largest_there_is_have_a_fingerprint(size):
    values = size * (NOISE / np.abs(NOISE).max())
    _digest, print_ = take(history(values))
    json.dumps(print_, allow_nan=False)
    assert compare(print_, history(values))['verdict'] in (IDENTICAL, WITHIN)
    assert compare(print_, history(values * 0.5))['verdict'] == DIFFERS
