"""The reference mode of `hertzforge.io.drive_convert`: a MIMO TWR reference
set from one file, several files or a project's time histories, in
engineering units, resampled upward to one rate, with its polarity, segment
and conditioning recorded; each refusal by name."""

from __future__ import annotations

import hashlib
import json
import pathlib

import numpy as np
import pytest

from hertzforge.io import drive_convert as dc

RATE = 1000.0
N = 1001


@pytest.fixture(autouse=True)
def _data_root(tmp_path, monkeypatch):
    """New sets go under a data folder of the test's own."""
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path / 'data'))


def _burst(n: int, rate: float, hz: float, amp: float = 1.0) -> np.ndarray:
    """A sine under a Hann window: it starts and ends at rest."""
    t = np.arange(n) / rate
    w = 0.5 * (1 - np.cos(2 * np.pi * np.arange(n) / (n - 1)))
    return amp * np.sin(2 * np.pi * hz * t) * w


def _csv(path, columns, names, units, rate=RATE, time=True):
    head = (['Time (s)'] if time else []) + [f'{n} ({u})' for n, u in zip(names, units)]
    lines = [','.join(head)]
    for k in range(columns[0].shape[0]):
        cells = ([repr(k / rate)] if time else []) + [repr(float(c[k])) for c in columns]
        lines.append(','.join(cells))
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return path


def _three(tmp_path):
    cols = [_burst(N, RATE, 12), _burst(N, RATE, 20, 0.5), _burst(N, RATE, 31, 2.0)]
    return _csv(tmp_path / 'road.csv', cols, ['Front Z', 'Rear Z', 'Cab Z'],
                ['g', 'g', 'm/s^2']), cols


def test_a_multi_column_file_keeps_its_units_polarity_and_sha256(tmp_path):
    path, cols = _three(tmp_path)
    done = dc.convert_reference(path, ['Rear Z', {'name': 'Front Z', 'polarity': -1}, 'Cab Z'],
                                remove_mean=False, fix_ends=False)
    back = dc.read_reference(done.folder)
    assert back.rate_hz == RATE
    assert back.names == ['Rear Z', 'Front Z', 'Cab Z']
    # engineering units, never volts
    assert back.units == ['g', 'g', 'm/s^2']
    np.testing.assert_allclose(back.values[:, 0], cols[1], atol=1e-12)
    np.testing.assert_allclose(back.values[:, 1], -cols[0], atol=1e-12)
    assert [c['polarity'] for c in done.sidecar['columns']] == [1, -1, 1]
    assert done.sha256 == hashlib.sha256(
        (pathlib.Path(done.folder) / 'reference_set.bin').read_bytes()).hexdigest()
    assert len(done.sha256) == 64
    side = json.loads((pathlib.Path(done.folder) / 'reference_set.json').read_text())
    assert side['format'] == 'hertzforge-twr-reference' and side['frames'] == N
    assert side['sources'][0]['sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert side['segment'] is None


def test_columns_are_offered_by_name_then_by_order(tmp_path):
    path, cols = _three(tmp_path)
    # one by name, the other two by order among the signals left
    done = dc.convert_reference(path, ['Cab Z', 'first', 'second'], remove_mean=False,
                                fix_ends=False)
    back = dc.read_reference(done.folder)
    assert back.names == ['Cab Z', 'first', 'second']
    np.testing.assert_allclose(back.values[:, 1], cols[0], atol=1e-12)
    np.testing.assert_allclose(back.values[:, 2], cols[1], atol=1e-12)


def test_a_column_count_that_does_not_match_the_assignment_is_refused(tmp_path):
    path, _cols = _three(tmp_path)
    with pytest.raises(ValueError, match='column count does not match the assignment'):
        dc.convert_reference(path, ['a', 'b'])
    with pytest.raises(ValueError, match='column count does not match the assignment'):
        dc.convert_reference(path, ['a', 'b', 'c', 'd'])
    assert not (tmp_path / 'data' / 'mimo_twr_references').exists() or not any(
        (tmp_path / 'data' / 'mimo_twr_references').iterdir())


def test_several_files_make_one_set(tmp_path):
    a = _burst(N, RATE, 15)
    b = _burst(N, RATE, 25, 0.3)
    fa = _csv(tmp_path / 'front.csv', [a], ['Front'], ['g'])
    fb = _csv(tmp_path / 'rear.csv', [b], ['Rear'], ['g'])
    done = dc.convert_reference([fa, fb], [{'name': 'Front', 'source': 0},
                                           {'name': 'Rear', 'source': 1}],
                                remove_mean=False, fix_ends=False)
    back = dc.read_reference(done.folder)
    np.testing.assert_allclose(back.values, np.stack([a, b], axis=1), atol=1e-12)
    assert [s['path'] for s in done.sidecar['sources']] == [str(fa), str(fb)]


def test_a_projects_time_history_in_its_declared_unit(tmp_path):
    from hertzforge.core.data import TimeHistory

    values = np.stack([_burst(N, RATE, 10, 2.0), _burst(N, RATE, 17, 1.0)])
    history = TimeHistory(np.arange(N) / RATE, values.copy(), response_dof=['1Z+', '2Z+'])
    history.define_units(['g', 'g'])
    done = dc.convert_reference({'Road': history, 'Note': 'not a history'},
                                [{'name': 'Front', 'signal': 'object:Road:record:1'},
                                 {'name': 'Rear', 'signal': 'object:Road:record:2'}],
                                remove_mean=False, fix_ends=False,
                                project_file='/somewhere/road.hforge')
    back = dc.read_reference(done.folder)
    # the values come back in g, the unit the project declares, not in SI
    np.testing.assert_allclose(back.values, values.T, atol=1e-9)
    assert back.units == ['g', 'g']
    assert done.sidecar['sources'][0]['format'] == 'project'


def test_a_resample_upward_matches_the_known_sine(tmp_path):
    rate, hz = 1024.0, 25.0
    n = 2049
    x = _burst(n, rate, hz)
    other = _burst(4 * (n - 1) + 1, 4 * rate, 40.0, 0.5)
    low = _csv(tmp_path / 'low.csv', [x], ['Low'], ['g'], rate=rate)
    high = _csv(tmp_path / 'high.csv', [other], ['High'], ['g'], rate=4 * rate)
    done = dc.convert_reference([low, high], [{'name': 'Low', 'source': 0},
                                              {'name': 'High', 'source': 1}],
                                remove_mean=False, fix_ends=False)
    back = dc.read_reference(done.folder)
    assert back.rate_hz == 4 * rate
    frames = back.values.shape[0]
    expected = _burst(n, rate, hz)
    # the known sine at the new rate: the same burst evaluated on the finer grid
    t = np.arange(frames) / (4 * rate)
    w = np.where(t <= (n - 1) / rate, 0.5 * (1 - np.cos(2 * np.pi * t * rate / (n - 1))), 0.0)
    truth = np.sin(2 * np.pi * hz * t) * w
    err = np.max(np.abs(back.values[:, 0] - truth)) / np.max(np.abs(expected))
    assert err < 2e-3, err
    col = done.sidecar['columns'][0]
    assert col['resampled']['up'] == 4 and col['resampled']['down'] == 1
    assert 'Kaiser window' in col['resampled']['filter']
    assert done.sidecar['columns'][1]['resampled'] is None


def test_a_set_is_never_resampled_down_unless_asked(tmp_path):
    a = _csv(tmp_path / 'a.csv', [_burst(N, RATE, 10)], ['A'], ['g'])
    b = _csv(tmp_path / 'b.csv', [_burst(2 * N - 1, 2 * RATE, 10)], ['B'], ['g'], rate=2 * RATE)
    with pytest.raises(ValueError, match='resampled upward only'):
        dc.convert_reference([a, b], [{'name': 'A', 'source': 0}, {'name': 'B', 'source': 1}],
                             rate_hz=RATE)
    done = dc.convert_reference([a, b], [{'name': 'A', 'source': 0},
                                         {'name': 'B', 'source': 1}],
                                rate_hz=RATE, downsample=True)
    assert done.sidecar['columns'][1]['resampled']['down'] == 2


def test_mixed_rates_it_cannot_resolve_are_refused(tmp_path):
    a = _csv(tmp_path / 'a.csv', [_burst(N, RATE, 10)], ['A'], ['g'])
    odd = 1000.0 * 2 ** 0.5
    b = _csv(tmp_path / 'b.csv', [_burst(1415, odd, 10)], ['B'], ['g'], rate=odd)
    with pytest.raises(ValueError, match='cannot be resolved'):
        dc.convert_reference([a, b], [{'name': 'A', 'source': 0}, {'name': 'B', 'source': 1}])


def test_a_value_that_is_not_finite_is_refused_by_name(tmp_path):
    x = _burst(N, RATE, 10)
    x[300] = np.nan
    path = _csv(tmp_path / 'nan.csv', [x], ['Front'], ['g'])
    with pytest.raises(ValueError, match=r'Front: sample 301 .* not a finite number'):
        dc.convert_reference(path, ['Front'])


def test_a_record_over_the_size_cap_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(dc, 'REFERENCE_MAX_FRAMES', 1000)
    path = _csv(tmp_path / 'long.csv', [_burst(N, RATE, 10)], ['Front'], ['g'])
    with pytest.raises(ValueError, match='over the cap of 1000'):
        dc.convert_reference(path, ['Front'])
    # a segment brings it under
    done = dc.convert_reference(path, ['Front'], segment={'start_s': 0.1, 'end_s': 0.9})
    assert done.sidecar['segment']['start_frame'] == 100
    assert done.sidecar['segment']['frames'] == 800


def test_the_ends_are_at_rest_after_conditioning(tmp_path):
    rate = 2048.0
    n = 4096
    t = np.arange(n) / rate
    # an offset, a slow drift and a tone that do not start or end at rest
    x = 0.4 + 0.2 * t + np.sin(2 * np.pi * 37 * t + 0.7) + 0.3 * np.sin(2 * np.pi * 0.3 * t)
    path = _csv(tmp_path / 'field.csv', [x], ['Front'], ['g'], rate=rate)
    with pytest.raises(ValueError, match='ends are not at rest'):
        dc.convert_reference(path, ['Front'], fix_ends=False)
    done = dc.convert_reference(path, ['Front'], highpass_hz=2.0)
    back = dc.read_reference(done.folder)
    y = back.values[:, 0]
    peak = np.max(np.abs(y))
    # the control service's check: first and last within a thousandth of the peak
    assert abs(y[0]) <= 1e-3 * peak and abs(y[-1]) <= 1e-3 * peak
    # and, taken as an acceleration, its velocity and displacement end at rest
    v, d = dc._integrals(y, 1 / rate)
    assert abs(v[-1]) <= 1e-9 * np.max(np.abs(v))
    assert abs(d[-1]) <= 1e-9 * np.max(np.abs(d))
    cond = done.sidecar['conditioning']
    assert cond['remove_mean'] and cond['fix_ends'] and cond['highpass_hz'] == 2.0
    assert 'Butterworth' in cond['highpass']
    assert cond['channels'][0]['mean'] == pytest.approx(np.mean(x))


def test_a_folder_is_never_written_over_and_a_changed_set_is_refused(tmp_path):
    path, _cols = _three(tmp_path)
    out = tmp_path / 'set'
    done = dc.convert_reference(path, ['Front Z', 'Rear Z', 'Cab Z'], out=out)
    with pytest.raises(ValueError, match='already exists'):
        dc.convert_reference(path, ['Front Z', 'Rear Z', 'Cab Z'], out=out)
    binary = pathlib.Path(done.folder) / 'reference_set.bin'
    raw = bytearray(binary.read_bytes())
    raw[-1] ^= 1
    binary.write_bytes(bytes(raw))
    with pytest.raises(ValueError, match='does not match the SHA-256'):
        dc.read_reference(done.folder)


def test_a_column_with_no_unit_is_refused_unless_one_is_given(tmp_path):
    x = _burst(N, RATE, 10)
    path = tmp_path / 'plain.npy'
    np.save(path, x)
    with pytest.raises(ValueError, match='states no rate'):
        dc.convert_reference(path, ['Front'])
    with pytest.raises(ValueError, match='states no unit'):
        dc.convert_reference(path, ['Front'], rates=RATE)
    done = dc.convert_reference(path, [{'name': 'Front', 'unit': 'g'}], rates=RATE)
    assert done.sidecar['columns'][0]['unit'] == 'g'
