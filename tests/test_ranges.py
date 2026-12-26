"""How a range is printed: `hertzforge.core.ranges`."""

import pytest

from hertzforge.core.ranges import digits, hertz, lasting, low_to_high


@pytest.mark.parametrize(('low', 'high', 'spec', 'said'), [
    (20.0, 2000.0, 'g', '20 to 2000'), (20.0, 20.0, 'g', '20'),
    # the same at the precision asked for, and not at a finer one
    (0.0871, 0.0943, '.2f', '0.09'), (0.0871, 0.0943, '.3f', '0.087 to 0.094'),
    (-3.0, 3.0, '+g', '-3 to +3'), (12.0, 12.0004, '.4g', '12')])
def test_a_range_prints_one_value_where_both_ends_print_the_same(low, high, spec, said):
    assert format(low_to_high(low, high), spec) == said


def test_a_range_of_texts_and_one_that_repeats_its_unit():
    assert f'{low_to_high("0.09", "0.09")}' == '0.09'
    assert f'{low_to_high(0.1, 0.3, " s"):g} s' == '0.1 s to 0.3 s'
    assert f'{low_to_high(0.1, 0.1, " s"):g} s' == '0.1 s'


@pytest.mark.parametrize(('value', 'said'), [
    (1902.73, '1903'), (52.9732, '52.97'), (755.099, '755.1'), (2000.0, '2000'), (20.0, '20'),
    (25600.0, '25600'), (12345.6, '12346'), (0.00219851, '0.002199'), (9.9996, '10'),
    (52.199999999999946, '52.2'), (0.0, '0'), (-3.14159, '-3.142')])
def test_a_number_in_words_has_four_figures_and_no_exponent(value, said):
    assert digits(value) == said


@pytest.mark.parametrize('value', [1902.73, 52.9732, 755.099, 9.9996, 20.0, 12345.6, 0.0123456])
def test_an_end_typed_back_as_it_was_said_stays_inside(value):
    up, down = digits(value, 1), digits(value, -1)
    assert float(down) <= value <= float(up)
    assert (up == down) == (float(digits(value)) == value)
    assert len(up.replace('.', '').lstrip('0')) <= 5


@pytest.mark.parametrize(('ends', 'said'), [
    ((1902.73,), '1903 Hz'), ((44.5449, 897.97), '44.54 to 898 Hz'), ((25600.0,), '25600 Hz'),
    ((20.0, 20.001), '20 Hz')])
def test_a_frequency_is_worded_with_its_unit(ends, said):
    assert hertz(*ends) == said


@pytest.mark.parametrize(('seconds', 'said'), [
    (0.0114, '0.0114 s'), (90.0, '90 s'), (119.0, '119 s'), (120.0, '2 min'), (300.0, '5 min'),
    (5400.0, '1.5 h'), (36000.0, '10 h'), (3700.0, '1 h 1 min 40 s'), (0.0, '0 s')])
def test_a_duration_is_worded_in_the_largest_unit_it_is_round_in(seconds, said):
    assert lasting(seconds) == said
