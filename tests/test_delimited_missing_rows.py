"""Rows a recorder dropped are kept as missing samples: the record keeps its true
length, and the note says how much is missing and where. What the times cannot settle
is refused, and a time column taken as a channel says what was lost with it."""

import warnings

import numpy as np
import pytest

from hertzforge.io.delimited import read_delimited
from hertzforge.io.notes import ImportNote


def csv(tmp_path, times, places=4, columns=1, header='Time (s)', name='run.csv'):
    """A file of these times, each channel holding its row's own sample number."""
    path = tmp_path / name
    heads = ','.join([header, *(f'A{k + 1} (m/s**2)' for k in range(columns))])
    path.write_text(heads + '\n' + ''.join(
        f'{t:.{places}f}' + f',{i}' * columns + '\n' for i, t in enumerate(times)))
    return path


def read(path, **options):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        found = read_delimited(path, **options)
    return found, [str(w.message) for w in caught if issubclass(w.category, ImportNote)]


def without(samples, rate, *gaps):
    """The times left of an even record once each (first, count) is dropped, and
    which samples they were."""
    kept = np.delete(np.arange(samples),
                     np.concatenate([np.arange(a, a + n) for a, n in gaps]))
    return kept / rate, kept


def held(found, kept, samples, rate):
    assert found.abscissa.size == samples
    assert found.sample_rate == pytest.approx(rate, rel=1e-9)
    values = np.asarray(found.ordinate)
    np.testing.assert_array_equal(values[:, kept], np.tile(np.arange(kept.size), (len(values), 1)))
    lost = np.setdiff1d(np.arange(samples), kept)
    assert np.isnan(values[:, lost]).all() and np.isfinite(values[:, kept]).all()


def test_two_seconds_of_dropped_rows_come_in_as_missing_samples(tmp_path):
    times, kept = without(50000, 5000.0, (31000, 10000))
    found, notes = read(csv(tmp_path, times, columns=4), uneven='missing')
    held(found, kept, 50000, 5000.0)
    said = [n for n in notes if 'missing' in n]
    # said once, and not again of each channel
    assert len(said) == 1
    assert '2 s from 6.2 s' in said[0] and '10,000 samples' in said[0]
    assert '10 s' in said[0], 'the length the record keeps'


def test_many_gaps_are_each_kept_and_the_note_counts_them(tmp_path):
    gaps = [(500 + 700 * k, 3 + k) for k in range(7)]
    times, kept = without(6000, 1000.0, *gaps)
    found, notes = read(csv(tmp_path, times, places=3), uneven='missing')
    held(found, kept, 6000, 1000.0)
    said = next(n for n in notes if 'missing' in n)
    assert '42 samples' in said and '7 places' in said and '4 more' in said


@pytest.mark.parametrize('rate, places', [(5120.0, 6), (2048.0, 5), (51200.0, 7), (4096.0, 6)])
def test_times_rounded_when_written_still_place_every_row_after_the_gap(tmp_path, rate, places):
    # the usual step of these is not the true one: counted by it, a long gap is
    # samples out
    times, kept = without(40000, rate, (12000, 9000), (30000, 1))
    found, _ = read(csv(tmp_path, times, places=places), uneven='missing')
    held(found, kept, 40000, rate)


def test_a_record_that_does_not_start_at_zero_keeps_its_start(tmp_path):
    times, kept = without(2000, 1000.0, (700, 40))
    found, _ = read(csv(tmp_path, times + 12.5, places=3), uneven='missing')
    held(found, kept, 2000, 1000.0)
    assert found.abscissa[0] == pytest.approx(12.5, abs=1e-9)


def test_blank_cells_beside_dropped_rows_are_said_apart(tmp_path):
    path = tmp_path / 'run.csv'
    path.write_text('Time (s),A (g),B (g)\n' + ''.join(
        f'{k / 1000:.3f},{"" if k in (20, 21) else k},{k}\n' for k in range(200)
        if not 100 <= k < 110))
    found, notes = read(path, uneven='missing')
    assert np.isnan(found.ordinate[0]).sum() == 12
    assert any('10 samples' in n for n in notes)
    assert any('A has 2 missing samples' in n for n in notes)
    assert not any('B has' in n for n in notes)


def test_an_even_column_reads_as_it_always_did(tmp_path):
    even = csv(tmp_path, np.arange(3000) / 5120.0, places=6)
    (one, first), (two, second) = read(even), read(even, uneven='missing')
    np.testing.assert_array_equal(one.abscissa, two.abscissa)
    assert first == second


def test_a_rounded_rate_is_not_taken_for_missing_rows(tmp_path):
    # 999 a second to the millisecond steps 2 ms once in a thousand rows
    found, _ = read(csv(tmp_path, np.arange(20000) / 999.0, places=3), uneven='missing')
    assert found.abscissa.size == 20000
    assert found.sample_rate == pytest.approx(999.0, rel=1e-5)


def test_rounding_and_dropped_rows_are_told_apart_by_the_rate_stated(tmp_path):
    # four rows lost among 204, which a rate 2 percent lower explains as well
    times, kept = without(204, 1000.0, (25, 1), (76, 1), (127, 1), (178, 1))
    path = csv(tmp_path, times, places=3)
    _, notes = read(path, uneven='missing')
    assert any('state the sample rate' in n for n in notes)
    found, _ = read(path, uneven='missing', sample_rate=1000.0)
    held(found, kept, 204, 1000.0)


def test_steps_that_are_no_whole_multiples_are_refused_without_the_old_advice(tmp_path):
    path = tmp_path / 'run.csv'
    path.write_text('Time (s),A (g)\n' + ''.join(
        f'{t},1.5\n' for t in ('0', '1', '2.5', '3', '7', '8')))
    with pytest.raises(ValueError, match='more than the digits') as said:
        read(path, uneven='missing')
    assert 'time_column' not in str(said.value)


def test_a_gap_too_long_to_count_by_the_digits_asks_for_the_rate(tmp_path):
    # eight rows either side of an hour: the step is known to a part in a
    # hundred, and an hour of it to no whole number
    rate = 700.0
    times = np.concatenate([np.arange(8), 2520000 + np.arange(8)]) / rate
    path = csv(tmp_path, times, places=4)
    with pytest.raises(ValueError, match='state the sample rate'):
        read(path, uneven='missing')


def test_a_clock_that_leaps_does_not_ask_for_all_the_memory(tmp_path):
    times = np.concatenate([np.arange(1000), 10 ** 12 + np.arange(1000)]) / 1000.0
    with pytest.raises(ValueError, match='split the record'):
        read(csv(tmp_path, times, places=3), uneven='missing')


def test_missing_refused_refuses_missing_rows_too(tmp_path):
    times, _ = without(300, 1000.0, (100, 5))
    with pytest.raises(ValueError, match='5 samples'):
        read(csv(tmp_path, times, places=3), uneven='missing', missing='refuse')


def test_the_refusal_says_the_gap_can_be_kept(tmp_path):
    times, _ = without(300, 1000.0, (100, 5))
    with pytest.raises(ValueError, match="uneven='missing'") as said:
        read(csv(tmp_path, times, places=3))
    assert 'time_column=False' not in str(said.value)


# ---- a time column read as a channel --------------------------------------------------------

def test_a_time_column_taken_as_a_channel_names_the_jump_it_lost(tmp_path):
    times, _ = without(5000, 1000.0, (3100, 1000))
    found, notes = read(csv(tmp_path, times, places=3), time_column=False, sample_rate=1000.0)
    assert found.num_records == 2
    said = next(n for n in notes if 'as a channel' in n)
    assert 'Time' in said and 'not kept as gaps' in said
    assert '1 s' in said and '3.1 s' in said and 'row 3,100' in said


def test_a_time_column_left_out_still_names_the_jump(tmp_path):
    times, _ = without(5000, 1000.0, (3100, 1000))
    _, notes = read(csv(tmp_path, times, places=3), time_column=False, sample_rate=1000.0,
                    columns=[1])
    assert any('left out' in n and '3.1 s' in n for n in notes)


def test_a_channel_that_is_no_clock_says_nothing_of_time(tmp_path):
    path = tmp_path / 'run.csv'
    rng = np.random.default_rng(3)
    path.write_text('A (g),B (g)\n' + ''.join(f'{a:.4f},{b:.4f}\n'
                                              for a, b in rng.normal(size=(300, 2))))
    _, notes = read(path, sample_rate=1000.0)
    assert not any('reads as time' in n or 'jump' in n for n in notes)
