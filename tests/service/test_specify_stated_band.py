"""Combine takes its limit over the band stated at Screen: lines under the lowest frequency of
interest are the recorders' own noise, made only when a person asks, and then said."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.service import stated_band

from . import test_specify_mimo as mimo
from . import test_specify_random as rnd
from . import test_specify_shock as shock
from . import test_specify_sine as sine
from .test_specify_mimo import project as matrices  # noqa: F401 (a fixture)
from .test_specify_random import project as flights  # noqa: F401 (a fixture)


@pytest.fixture
def stated(monkeypatch):
    """The words of a Screen that stated 100 Hz as step 1, for records that hold lower lines."""
    def at(low, high=0.0):
        monkeypatch.setattr(stated_band, 'lowest_stated', lambda _p, name: (
            (low, 1) if name else None))
        monkeypatch.setattr(stated_band, 'highest_stated', lambda _p, name: high if name else 0.0)
    return at


def lines(project, name):
    return np.asarray(project[name].abscissa)


def said(project):
    return [each for entry in project['Record'].steps[-1]['quality']
            for each in entry.get('findings', ()) if each['kind'] == 'under_stated_lowest']


RANDOM = pytest.mark.parametrize('op', ['project.combine_sources', 'project.derive_specification'])


def limited(p, op, **given):
    name, views = rnd.make(p, op, source='Flight 1', more='Flight 2', derivation='Record',
                           **({'max_breakpoints': 12} if 'derive' in op else {}), **given)
    return name, views


@RANDOM
def test_a_random_limit_starts_at_the_frequency_stated(flights, op, stated):  # noqa: F811
    stated(100.0)
    p = flights
    name, views = limited(p, op)
    assert lines(p, name)[0] >= 100.0 > rnd.LINES[0]
    assert p['Record'].steps[-1]['params']['low'] == 100.0
    assert 'the lowest frequency of interest stated at step 1' in str(views)
    assert not said(p)
    # the plot's axis is the limit's: no source is drawn under it
    drawn = [np.nanmin(np.asarray(curve['x'])) for view in views
             if view['view'] == 'spectrum' for curve in view['series']]
    assert drawn and min(drawn) >= 90.0


@RANDOM
def test_a_lower_frequency_typed_is_taken_and_its_lines_are_said(flights, op, stated):  # noqa: F811
    stated(100.0)
    p = flights
    name, _views = limited(p, op, low=20.0)
    assert lines(p, name)[0] == pytest.approx(20.0)
    found, = said(p)
    under = int(((rnd.LINES >= 20.0) & (rnd.LINES < 100.0)).sum())
    if op == 'project.combine_sources':
        assert found['details']['facts'] == {'lines': under, 'records': 6}
    assert '100 Hz stated at Screen' in found['effect'] and '6 records' in found['effect']


@RANDOM
def test_a_limit_with_nothing_stated_is_over_the_band_shared(flights, op):  # noqa: F811
    p = flights
    name, _views = limited(p, op)
    assert lines(p, name)[0] == pytest.approx(rnd.LINES[0])
    assert not said(p)


def test_a_limit_from_the_frequency_stated_replays_to_the_same(flights, stated, monkeypatch):  # noqa: F811
    stated(100.0)
    limited(flights, 'project.combine_sources')
    monkeypatch.undo()
    assert rnd.replayed(flights)


@pytest.mark.parametrize('op', ['derive_reference_matrix', 'derive_limit_rebuild'])
def test_a_reference_starts_at_the_frequency_stated(matrices, op, stated):  # noqa: F811
    p, names = matrices, ['Run 1', 'Run 2']
    own = lines(p, names[0])
    low = float(own[own > 0][len(own) // 3])
    stated(low)
    name, _views = mimo.made_by(p, f'project.{op}', source=names[0], more=names[1],
                                **({'exponent': 8.0, 'service_seconds': 600.0,
                                    'test_seconds': 600.0, 'margin_db': 0.0}
                                   if 'matrix' in op else {}))
    level = np.real(np.asarray(p[name].ordinate))
    written = lines(p, name)[np.any(np.abs(level) > 0.0, axis=0)]
    assert written[0] == pytest.approx(low)
    assert p['Record'].steps[-1]['params']['low'] == low


def test_a_sine_limit_starts_at_the_frequency_stated(stated):
    stated(20.0)
    p = sine.service()
    given = {'source': 'Report', 'more': 'Model', 'statistic': 'envelope', 'derivation': 'Record'}
    name, _views = sine.made_by(p, 'limit_sines', **given)
    assert lines(p, name)[0] == pytest.approx(20.0) and not said(p)
    p = sine.service()
    name, _views = sine.made_by(p, 'limit_sines', band_low=5.0, band_high=500.0, **given)
    assert lines(p, name)[0] == pytest.approx(5.0) and len(said(p)) == 1


def test_a_shock_limit_is_over_the_band_stated(stated):
    stated(50.0, 1500.0)
    p = shock.service()
    read = {key: value for key, value in shock.READ.items() if key not in ('low', 'high')}
    before = set(p)
    shock.run(p, 'limit_shocks', **read, statistic='envelope', derivation='Record')
    name, = [each for each in set(p) - before if type(p[each]).__name__ == 'Srs']
    f = lines(p, name)
    assert 49.0 <= f[0] and f[-1] <= 1500.0 * 2 ** (1 / 12)
    params = p['Record'].steps[-1]['params']
    assert (params['low'], params['high']) == (50.0, 1500.0)
