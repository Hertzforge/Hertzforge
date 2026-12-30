"""`project.half_power`: Q read off one peak of an FRF or a spectrum by its half-power width,
as the app shows it and as a script draws it (`hertzforge.save_reading`)."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.data import Frf
from hertzforge.figure import FigureError, reading_views


def _frf(fn=180.0, zeta=0.02, top=1000.0):
    f = np.linspace(10.0, top, 2000)
    h = 1.0 / (1.0 - (f / fn) ** 2 + 2j * zeta * f / fn)
    return Frf(f, h[None, :], response_dof=['2Z+'], reference_dof=['1Z+'],
               ordinate_dim=['acceleration/acceleration'])


def _rows(views):
    (reading,) = [view for view in views if view['view'] == 'reading']
    return {row['label']: row for row in reading['rows']}


def test_q_of_one_mode_is_one_over_twice_its_damping():
    rows = _rows(reading_views('project.half_power', {'FRF': _frf()}, source='FRF'))
    assert rows['Peak']['value'] == pytest.approx(180.0, rel=2e-3)
    assert rows['Q']['value'] == pytest.approx(25.0, rel=0.01)
    assert rows['Damping ratio']['value'] == pytest.approx(0.02, rel=0.01)
    assert rows['Lines across the width']['status'] == 'pass'


def test_the_curve_is_drawn_with_its_line_and_its_width():
    spectrum = next(v for v in reading_views('project.half_power', {'FRF': _frf()},
                                             source='FRF') if v['view'] == 'spectrum')
    assert len(spectrum['series']) == 3
    (span,) = spectrum['regions']
    assert span['kind'] == 'span' and span['x0'] < 180.0 < span['x1']


def test_near_reads_the_peak_it_sits_on_and_a_band_the_tallest_inside_it():
    two = _frf()
    two.ordinate[0] += _frf(fn=400.0, zeta=0.01).ordinate[0] * 3
    near = _rows(reading_views('project.half_power', {'FRF': two}, source='FRF', near=170.0))
    band = _rows(reading_views('project.half_power', {'FRF': two}, source='FRF', low=300.0,
                               high=500.0))
    assert near['Peak']['value'] == pytest.approx(180.0, rel=0.01)
    assert band['Peak']['value'] == pytest.approx(400.0, rel=0.01)


def test_a_peak_whose_curve_ends_before_its_crossing_is_said():
    rows = _rows(reading_views('project.half_power', {'FRF': _frf(top=181.0)}, source='FRF'))
    assert rows['Upper crossing']['status'] == 'warn'
    assert 'Q' not in rows


def test_a_band_upside_down_is_refused():
    with pytest.raises(FigureError, match='its top is above its bottom'):
        reading_views('project.half_power', {'FRF': _frf()}, source='FRF', low=500.0, high=300.0)


@pytest.mark.parametrize('band', [{}, {'low': 100.0, 'high': 300.0}])
@pytest.mark.parametrize('value, reason', [(np.nan, 'has no finite value'),
                                           (0.0, 'is zero at every line')])
def test_a_record_with_no_peak_is_refused_with_its_cause(value, reason, band):
    dead = _frf()
    dead.ordinate[0] = value
    with pytest.raises(FigureError, match=rf'FRF, 2Z\+ {reason}'):
        reading_views('project.half_power', {'FRF': dead}, source='FRF', **band)


def test_a_band_over_lines_that_are_zero_is_refused():
    part = _frf()
    part.ordinate[0, part.abscissa > 500.0] = 0.0
    with pytest.raises(FigureError, match='is zero at .* no peak to read there'):
        reading_views('project.half_power', {'FRF': part}, source='FRF', low=600.0, high=900.0)
