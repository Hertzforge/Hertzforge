"""`project.tracking_band`: a tracking filter's band drawn on the record it reads."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.data import TimeHistory
from hertzforge.core.sine import LOG, SineSweepSpecification, SineTone
from hertzforge.figure import FigureError, reading_views


def _sweep():
    rate, dof = 4096.0, '101Z+'
    tone = SineTone('Sine Tone 1', 0.5, [20.0, 320.0], [[10.0], [10.0]], [LOG], [60.0])
    spec = SineSweepSpecification([tone], [dof], ordinate_unit='m/s**2')
    t = np.arange(int((0.5 + tone.duration() + 0.25) * rate)) / rate
    local = np.clip(t - 0.5, 0.0, None)
    inside = (t >= 0.5) & (local <= tone.duration())
    x = np.where(inside, 10.0 * np.cos(tone.phase_at(local)), 0.0)
    x = x + 2.0 * np.random.default_rng(7).standard_normal(t.size)
    return {'History': TimeHistory(t, x[None], response_dof=[dof], ordinate_dim=['acceleration']),
            'Spec': spec}


def _run(**params):
    views = reading_views('project.tracking_band', _sweep(), history='History',
                          specification='Spec', **params)
    rows = {row['label']: row for row in views[-1]['rows']}
    return views, rows


def test_a_proportional_band_is_its_share_of_the_drive_wide_where_it_is_shown():
    views, rows = _run(proportional=50.0, at=100.0)
    assert [view['view'] for view in views] == ['spectrum', 'spectrum', 'spectrum', 'reading']
    assert rows['Shown at']['value'] == pytest.approx(100.0, rel=0.01)
    assert rows['Width there']['value'] == pytest.approx(50.0, rel=0.01)
    # the band passes the tone at its own level, under noise a fifth of it
    assert rows['Level there']['value'] == pytest.approx(10.0, rel=0.1)


def test_the_band_is_3_db_down_at_its_edges():
    views, _ = _run(fixed=5.0, proportional=0.0, at=100.0)
    shape = views[2]
    (span,) = shape['regions']
    band = shape['series'][0]
    f, db = np.asarray(band['x']), np.asarray(band['y'])
    assert span['x1'] - span['x0'] == pytest.approx(5.0, rel=0.02)
    assert np.interp(span['x1'], f, db) == pytest.approx(-3.0, abs=0.2)


def test_the_ridge_of_the_record_is_inside_the_corridor():
    views, _ = _run(proportional=50.0)
    ridge, _drive, low, high = views[1]['series']
    t = np.asarray(ridge['x'])
    middle = (t > 1.5) & (t < 3.5)
    f = np.asarray(ridge['y'])[middle]
    assert np.all(f > np.interp(t[middle], low['x'], low['y']))
    assert np.all(f < np.interp(t[middle], high['x'], high['y']))


@pytest.mark.parametrize('params', [{'proportional': 0.0, 'fixed': 0.0},
                                    {'proportional': 50.0, 'fixed': 5.0}])
def test_one_width_and_only_one_is_set(params):
    with pytest.raises(FigureError, match='proportional or fixed'):
        _run(**params)


def _low_sweep(first, last, scale=1.0, offset=0.0):
    """A clean sweep of two octaves in 2 s, and the drive's frequency at each time of it."""
    rate, dof = 4096.0, '101Z+'
    tone = SineTone('Sine Tone 1', 0.5, [first, last], [[10.0], [10.0]], [LOG], [60.0])
    spec = SineSweepSpecification([tone], [dof], ordinate_unit='m/s**2')
    t = np.arange(int((0.5 + tone.duration() + 0.25) * rate)) / rate
    local = np.clip(t - 0.5, 0.0, None)
    inside = (t >= 0.5) & (local <= tone.duration())
    x = scale * np.where(inside, 10.0 * np.cos(tone.phase_at(local)), 0.0) + offset
    views = reading_views('project.tracking_band', {
        'History': TimeHistory(t, x[None], response_dof=[dof], ordinate_dim=['acceleration']),
        'Spec': spec}, history='History', specification='Spec')
    curves = {line['name']: line for line in views[1]['series']}
    return curves, {row['label']: row for row in views[-1]['rows']}["The record's ridge"]


def test_the_ridge_of_a_short_low_sweep_is_the_drive():
    """Read on lines that began at 24 over the seconds swept, 12 Hz here, the ridge sat on the
    lowest of them while the drive passed 10 Hz."""
    curves, said = _low_sweep(5.0, 20.0)
    ridge, drive = curves["the record's ridge"], curves['drive']
    t, f = np.asarray(ridge['x']), np.asarray(ridge['y'])
    true = np.interp(t, drive['x'], drive['y'])
    assert true.min() < 8.0 and true.max() > 15.0, 'most of the sweep has a ridge'
    assert np.all(np.abs(f / true - 1.0) < 0.06)
    assert said['value'].startswith('drawn from ')


def test_the_ridge_follows_a_drive_near_the_record_s_top_frequency():
    """The lines stopped at 1638 Hz of this record's 2048, below where the drive goes."""
    curves, _said = _low_sweep(450.0, 1800.0)
    assert max(curves["the record's ridge"]['y']) == pytest.approx(1790.0, rel=0.02)


@pytest.mark.parametrize('sweep, reason', [
    ({'first': 1.0, 'last': 4.0}, 'holds too few cycles of the tone'),
    ({'first': 5.0, 'last': 20.0, 'scale': 0.0}, 'the record is zero throughout'),
    ({'first': 5.0, 'last': 20.0, 'scale': 0.0, 'offset': 3.0}, 'the record is one value')])
def test_a_record_with_no_ridge_to_read_has_none_drawn_and_says_why(sweep, reason):
    curves, said = _low_sweep(**sweep)
    assert "the record's ridge" not in curves and 'drive' in curves
    assert said['value'].startswith('not drawn: ') and reason in said['value']
    assert said['status'] == 'warn'
