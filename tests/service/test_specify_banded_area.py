"""The area a shaping step says it adds, over a limit of banded spectra: against the bands as they
are, over the band asked, in the step, its result and the sheet."""

from __future__ import annotations

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core.compliance import log_log_area
from hertzforge.core.data import HARDWARE
from hertzforge.core.field_limit import AREA_READ, band_edges
from hertzforge.report import derivation as told

from .conftest import wire_views
from .test_specify_random import DERIVE, SHAPE, combine, last, make, run
from .test_specify_random import project as at_lines  # noqa: F401 (a fixture)

FINE = np.arange(8.0, 2404.0, 4.0)


@pytest.fixture
def banded():
    """Three flights with one resonance of Q 25 near 310 Hz, in 1/6 octave bands."""
    from hertzforge.core.data import Psd

    r = FINE[None, :] / np.array([[310.0], [322.0], [298.0]])
    level = 1e-2 * (1.0 + 0.1 / ((1 - r**2) ** 2 + (r / 25.0) ** 2))
    psd = Psd(FINE, level, ['1Z+'] * 3, ['1Z+'] * 3, ordinate_dim='acceleration**2/frequency',
              ordinate_unit='(m/s**2)**2/Hz')
    psd.source = HARDWARE
    p = Project('Bands')
    p.add('Flights', psd)
    p.add('Bands', psd.to_octave(6))
    run(p, 'project.new_environment', name='Life')
    run(p, 'project.add_environment_event', event='Cruise', kind='random', duration_s=60.0)
    run(p, 'project.add_environment_source', event='Cruise', source='Bands', source_class='field')
    run(p, 'project.start_derivation', event='Cruise', name='Record')
    return p


def over_the_bands(limit, spec, low, high):
    left, right = limit.bin_bounds()
    left[0], right[-1] = min(left[0], low), max(right[-1], high)       # an end held out
    held = limit.ordinate[0].real @ (np.minimum(right, high) - np.maximum(left, low)).clip(0.0)
    return 10.0 * np.log10(log_log_area(spec.abscissa, spec.ordinate[0].real, low, high) / held)


@pytest.mark.parametrize('rule', ['mean_square', 'steps'])
@pytest.mark.parametrize('ends', [
    {}, {'low': 101.0, 'high': 902.0}, {'low': 99.0, 'high': 880.0}, {'low': 5.0, 'high': 2600.0},
    {'low': 300.0, 'high': 310.0}])
def test_the_area_a_profile_adds_is_over_the_bands_in_the_band_asked(
        banded, validate, ends, rule):
    limit, _ = make(banded, 'project.combine_sources', source='Bands', derivation='Record')
    given = {**ends, 'hold_ends': True} if ends else {}
    added, views = make(banded, SHAPE, limit=limit, shape='lines', derivation='Record',
                        max_breakpoints=12, band_rule=rule, **given)
    wire_views(views, validate)
    spec, step = banded[added], last(banded)
    entry = next(each for each in step['quality'] if 'area_added_db' in each)
    expected = over_the_bands(banded[limit], spec, spec.abscissa[0], spec.abscissa[-1])
    assert entry['area_added_db'] == pytest.approx(expected, abs=1e-6)
    assert entry['limit_area_read'] == 'bands' and AREA_READ['bands'] in step['note']
    assert expected > -1e-6
    # at the ends a profile that covers the steps holds the level of the band each is in
    _left, right = banded[limit].bin_bounds()
    for at, level in zip(spec.abscissa[[0, -1]], spec.ordinate[0].real[[0, -1]], strict=True):
        k = int(np.clip(np.searchsorted(right, at), 0, len(right) - 1))
        assert rule == 'mean_square' or level >= (
            banded[limit].ordinate[0].real[k] * (1.0 - 1e-6))
    rows = {row['label']: row['value'] for row in views[-1]['rows']}
    assert rows['Area added'] == pytest.approx(expected, abs=1e-6)
    assert 'bands' in rows['Area of the limit']


def test_part_of_a_banded_limit_says_the_share_of_its_bands(banded):
    limit, _ = make(banded, 'project.combine_sources', source='Bands', derivation='Record')
    make(banded, SHAPE, max_breakpoints=12, limit=limit, shape='lines', derivation='Record', low=250.0, high=400.0)
    left, right = banded[limit].bin_bounds()
    level = banded[limit].ordinate[0].real
    inside = level @ (np.minimum(right, 400.0) - np.maximum(left, 250.0)).clip(0.0)
    share = 100.0 * np.sqrt(inside / (level @ (right - left)))
    assert f'{share:.4g} % of its rms is inside' in last(banded)['note']


@pytest.mark.parametrize('rms', ['exceed', 'conserve'])
def test_a_specification_derived_in_one_step_says_the_same(banded, rms):
    added, _ = make(banded, DERIVE, source='Bands', derivation='Record', rms=rms, margin_db=3.0,
                    max_breakpoints=12)
    fit = banded.field_limit('Bands', rms=rms)
    entry = next(each for each in last(banded)['quality'] if 'area_added_db' in each)
    assert entry['area_added_db'] == pytest.approx(
        fit.added_db if rms == 'exceed' else 0.0, abs=1e-6)
    assert entry['limit_area_read'] == 'bands'
    accept_no_check(banded)
    banded.issue_derivation('Record', 'A. Person', specification=added)
    said = dict(told.sheet(banded['Record'], banded['Life'], banded)['facts'])['Area added']
    assert AREA_READ['bands'] in said
    assert fit.added_db > 0.0
    assert (f'{fit.added_db:+.2f} dB by the profile' if rms == 'exceed'
            else 'the rms of the limit is kept') in said


def test_a_limit_at_lines_is_said_to_be_read_between_them(at_lines):  # noqa: F811
    limit, _ = combine(at_lines)
    make(at_lines, SHAPE, max_breakpoints=12, limit=limit, derivation='Record')
    entry = next(each for each in last(at_lines)['quality'] if 'area_added_db' in each)
    assert entry['limit_area_read'] == 'lines' and AREA_READ['lines'] in last(at_lines)['note']


@pytest.mark.parametrize('off', [-1e-12, 0.0, 1e-12])
def test_a_cut_on_the_edge_of_a_band_takes_the_band_inside_it(banded, off):
    """The low end takes the band above the edge and the high end the band below: a band the cut
    does not reach into gives it no level."""
    from hertzforge.service.ops_specify_random import _cut

    limit, _ = make(banded, 'project.combine_sources', source='Bands', derivation='Record')
    data = banded[limit]
    level, edges = data.ordinate[0].real, band_edges(data)
    low, high = 8, int(np.argmax(level))        # up to the loud band, which is outside
    ends = edges[low] * (1.0 + off), edges[high] * (1.0 + off)
    cut = _cut(data, *ends)
    np.testing.assert_allclose(cut.data.ordinate[0].real,
                               level[[low, *range(low, high), high - 1]], rtol=1e-12)
    held = level[low:high] @ np.diff(edges[low:high + 1])
    assert cut.data.ordinate[0].real @ np.diff(cut.edges) == pytest.approx(held, rel=1e-9)
    # a whole hertz inside the loud band, it is reached
    reached = _cut(data, ends[0], edges[high] + 1.0)
    assert reached.data.ordinate[0].real[-1] == pytest.approx(level[high])
