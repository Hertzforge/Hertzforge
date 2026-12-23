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
    WITHIN,
    _apart,
    _summary,
    _tolerance,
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
    assert said['verdict'] == DIFFERS and 'its sum was' in said['where'][0]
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
