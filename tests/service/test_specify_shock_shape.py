"""A shock shaped with straight lines, over a band, with a tolerance a module can hold, and at each
control its own."""

import itertools

import numpy as np
import pytest

from hertzforge.core import shock_environment as se
from hertzforge.core.data import HARDWARE, Srs, TimeHistory
from hertzforge.core.field_limit import field_limit, gather
from hertzforge.io import seeds
from hertzforge.io import setup_convert as sc
from hertzforge.service import projects
from hertzforge.service.protocol import ProtocolError

from .test_specify_shock import WINDOWS, G, made_by, ring, run, service
from .test_specify_shock_words import GIVEN, said


def limit_like(levels_db, low=20.0, per=6):
    """A limit that is one spectrum, so that what is over it is known."""
    f = low * 2.0 ** (np.arange(len(levels_db)) / per)
    srs = Srs(f, 10.0 ** (np.asarray(levels_db, dtype=float)[None, :] / 20.0),
              response_dof=['1Z+'], ordinate_dim=['acceleration'], q=10.0, kind='maximax')
    return field_limit(gather([(srs, 0)]), 'envelope')


def fast(level):
    """Two events recorded at a rate whose spectrum is valid past 3000 Hz."""
    t = np.arange(61440) / 40960.0
    noise = np.random.default_rng(0).standard_normal((2, t.size)) * 0.002 * G
    slow = np.arange(30720) / 20480.0
    rows = noise + [level * a * np.interp(t, slow, ring(G) + ring(0.9 * G, at=1.0))
                    for a in (100.0, 80.0)]
    made = TimeHistory(t, rows, response_dof=['1Z+', '2Z+'],
                       ordinate_dim=['acceleration'] * 2, ordinate_unit=['g'] * 2)
    made.source, made.shocks = HARDWARE, WINDOWS
    return made


def limited(p, **given):
    return made_by(p, 'limit_shocks', **GIVEN, statistic='envelope', **given)[0]


def shaped(p, limit=None, **given):
    return made_by(p, 'shape_shock', **{'limit': limit or limited(p), 'tolerance': 'MIL-STD-810H',
                                        'dof': '1Z+', 'derivation': 'Record', **given})


def table(views, title):
    return next(view for view in views if view['view'] == 'table' and view['title'] == title)


# ---- straight lines --------------------------------------------------------------------------


def test_three_lines_that_make_a_limit_are_found_again():
    """Up 6 dB an octave for four octaves, flat for three, down 3 dB an octave for two: the
    corners are 24 and 42 lines up, and lines drawn by hand through them stand nowhere over it."""
    k = np.arange(55)
    y = np.where(k <= 24, k, np.where(k <= 42, 24.0, 24.0 - 0.5 * (k - 42)))
    shape = se.shape_srs(limit_like(y), points=4)
    np.testing.assert_allclose(shape.frequencies, 20.0 * 2.0 ** (np.array([0, 24, 42, 54]) / 6.0))
    np.testing.assert_allclose(20 * np.log10(shape.levels), [0, 24, 24, 18], atol=1e-6)
    assert shape.overshoot_db.max() < 1e-6
    np.testing.assert_allclose(shape.slopes, [6.0, 0.0, -3.0], atol=1e-6)
    # one slope and a plateau cannot come down again
    assert se.shape_srs(limit_like(y), 6.0).overshoot_db.max() == pytest.approx(6.0)


def test_more_points_never_stand_further_over_and_never_under():
    rng = np.random.default_rng(3)
    y = 6.0 * np.sin(np.arange(60) / 7.0) + np.cumsum(rng.normal(size=60))
    limit = limit_like(y)
    mean = []
    for points in (2, 3, 4, 6, 8):
        shape = se.shape_srs(limit, points=points)
        assert shape.frequencies.size <= points
        line = np.interp(np.log2(limit.frequencies), np.log2(shape.frequencies),
                         20 * np.log10(shape.levels))
        assert (line - y).min() > -1e-6
        mean.append(shape.mean_overshoot_db)
    assert all(b <= a + 1e-6 for a, b in itertools.pairwise(mean))


@pytest.mark.parametrize('seed', range(4))
def test_no_count_of_points_stands_higher_than_a_smaller_one(seed):
    """Over random limits, neither the most the lines stand over the limit nor their average
    rises with the points allowed."""
    rng = np.random.default_rng(seed)
    y = np.cumsum(rng.normal(0.0, 2.0, int(rng.integers(12, 45))))
    y = y + rng.choice([0.0, 12.0], y.size, p=[0.9, 0.1])
    limit = limit_like(y)
    shapes = [se.shape_srs(limit, points=points) for points in range(2, 13)]
    for points, shape in enumerate(shapes, 2):
        assert shape.frequencies.size <= points
        line = np.interp(np.log2(limit.frequencies), np.log2(shape.frequencies),
                         20 * np.log10(shape.levels))
        assert (line - y).min() > -1e-6
    for held in ([shape.overshoot_db.max() for shape in shapes],
                 [shape.mean_overshoot_db for shape in shapes]):
        assert np.all(np.diff(held) <= 1e-6), held


def test_a_slope_and_a_number_of_points_are_not_both_given():
    with pytest.raises(ValueError, match='one or the other'):
        se.shape_srs(limit_like(np.arange(20)), 6.0, points=3)
    with pytest.raises(ValueError, match='two points or more'):
        se.shape_srs(limit_like(np.arange(20)), points=1)


def test_straight_lines_are_shaped_recorded_and_carried_through_a_margin():
    p = service()
    limit = limited(p)
    name, views = shaped(p, limit, slope='straight', points=5)
    entry = p['Record'].steps[-1]['quality'][0]
    assert 2 <= len(entry['breakpoints']) <= 5
    rows = table(views, 'Breakpoints')['rows']
    assert len(rows) == len(entry['breakpoints'])
    assert said(views, 'Shape')['Straight lines'] == len(rows) - 1
    assert 'Knee' not in said(views, 'Shape')
    slopes = [each['slope_db_per_octave'] for each in entry['breakpoints']]
    assert slopes[-1] is None and all(each is not None for each in slopes[:-1])
    added, _views = made_by(p, 'margin_shock', specification=name, margin_db=3.0,
                            derivation='Record')
    after = p['Record'].steps[-1]['quality'][0]['breakpoints']
    for was, now in zip(entry['breakpoints'], after, strict=True):
        assert now['frequency_hz'] == was['frequency_hz']
        assert now['level'] == pytest.approx(was['level'] * 10 ** (3 / 20))
    assert np.real(p[added].ordinate).min() > 0


def test_points_with_a_named_slope_are_refused():
    p = service()
    with pytest.raises(ProtocolError, match='Straight lines'):
        shaped(p, slope='6', points=8)


# ---- the band --------------------------------------------------------------------------------


def test_the_band_a_profile_covers_is_stated_and_said():
    p = service()
    limit = limited(p)
    name, views = shaped(p, limit, band_low=50.0, band_high=1000.0)
    f = np.asarray(p[name].abscissa)
    whole = np.asarray(p[limit].abscissa)
    assert f[0] == max(whole[whole <= 50.0]) and f[-1] == pytest.approx(min(whole[whole >= 1000.0]))
    assert p['Record'].steps[-1]['quality'][0]['covers_hz'] == pytest.approx([f[0], f[-1]])
    assert 'around the 50 to 1000 Hz asked for' in said(views, 'Shape')['Covers']
    made_by(p, 'margin_shock', specification=name, margin_db=3.0, derivation='Record')


def test_a_band_the_limit_does_not_hold_is_refused():
    p = service()
    limit = limited(p)
    for band in ((1.0, 500.0), (50.0, 50000.0)):
        with pytest.raises(ProtocolError, match='the limit holds'):
            shaped(p, limit, band_low=band[0], band_high=band[1])
    # an end left at 0 is the limit's own
    def of(**band):
        # a step done again takes the name of the one before, so each is read as it is made
        made = p[shaped(p, limit, **band)[0]]
        return made.abscissa.copy(), made.ordinate.copy()

    whole, _levels = of()
    lines, levels = of(band_low=200.0)
    typed, same = of(band_low=200.0, band_high=float(whole[-1]))
    assert lines[0] > whole[0] and lines[-1] == pytest.approx(whole[-1])
    np.testing.assert_allclose(lines, typed)
    np.testing.assert_allclose(levels, same)


# ---- a tolerance a module holds --------------------------------------------------------------


def test_a_widening_tolerance_offers_both_ways_and_seeds_either():
    p = service()
    _kept, views = shaped(p, tolerance='NASA-STD-7003A')
    # it widens at 3000 Hz, and this band ends under that
    assert 'widens' not in said(views, 'Shape')['Tolerance']
    p = service(fast(1.0), fast(1.3))
    limit = limited(p)
    kept, views = shaped(p, limit, tolerance='NASA-STD-7003A')
    words = said(views, 'Shape')['Tolerance']
    assert 'widens above 3000 Hz' in words and 'one band' in words
    over = np.asarray(p[kept].abscissa) > 3000.0
    ratio = 20 * np.log10(p[kept].limits['warning_upper'][0] / p[kept].ordinate[0])
    np.testing.assert_allclose(ratio, np.where(over, 9.0, 6.0))
    held = seeds.seed(p, kept, 'srs')
    sets = {each['path']: each['value'] for each in held['sets']}
    assert sets['envelope.alarm_db'] == [6.0, 6.0]
    assert any('tightest' in note and '9' in note for note in held['notes'])
    tight, views = shaped(p, limit, tolerance='NASA-STD-7003A', widening='tightest')
    ratio = 20 * np.log10(p[tight].limits['warning_upper'][0] / p[tight].ordinate[0])
    np.testing.assert_allclose(ratio, 6.0)
    assert 'the tightest' in said(views, 'Shape')['Tolerance']
    entry = p['Record'].steps[-1]['quality'][0]['tolerance_band']
    assert entry == {'name': 'NASA-STD-7003A', 'stated': '4.8: at 1/6 octave or finer',
                     'inner_db': [6.0, 6.0], 'inner_percent': 100.0, 'outer_db': None,
                     'above_hz': None, 'above_db': None, 'widening': 'tightest'}
    assert not any('tightest' in note for note in seeds.seed(p, tight, 'srs')['notes'])


# ---- the seed --------------------------------------------------------------------------------


def test_the_seed_has_the_lines_and_not_the_grid():
    p = service()
    name, _views = shaped(p)
    entry = p['Record'].steps[-1]['quality'][0]
    held = seeds.seed(p, name, 'srs')
    sets = {each['path']: each['value'] for each in held['sets']}
    points = sets['target']['points']
    want = [[each['frequency_hz'], each['level'] / G] for each in entry['breakpoints']]
    np.testing.assert_allclose(points, want, rtol=1e-6)
    assert sets['bands.bands_per_octave'] == 12 and sets['bands.q'] == 10.0


def test_the_points_of_a_table_that_is_no_line_are_all_kept():
    from hertzforge.core.data import ShockSpecification

    f, y = [100.0, 200.0, 400.0, 900.0], [10.0, 35.0, 42.0, 40.0]
    spec = ShockSpecification(np.asarray(f), np.asarray([y]), response_dof=['1Z+'],
                              ordinate_dim=['acceleration'], q=10.0, kind='maximax')
    np.testing.assert_allclose([each[0] for each in sc.srs_target(spec, corners=True)[
        'target']['points']], f, rtol=1e-6)


# ---- several controls ------------------------------------------------------------------------


def test_a_limit_for_each_channel_is_shaped_into_a_line_for_each_control():
    p = service()
    limit = limited(p, limits='each')
    assert list(p[limit].response_dof) == ['1Z+', '2Z+']
    alone = {}
    for dof in ('1Z+', '2Z+'):
        q = service()
        alone[dof] = q[made_by(q, 'limit_shocks', **GIVEN, statistic='envelope', dofs=dof)[0]]
    for i, dof in enumerate(('1Z+', '2Z+')):
        np.testing.assert_allclose(p[limit].ordinate[i], alone[dof].ordinate[0])
    name, views = shaped(p, limit, dof='')
    spec = p[name]
    drawn = {each['name']: each['y'] for view in views if view['view'] == 'spectrum'
             for each in view['series']}
    for i, dof in enumerate(('1Z+', '2Z+')):
        # every control's line is drawn and named, and so are its bands
        np.testing.assert_allclose(drawn[f'{name}, {dof}'], spec.ordinate[i], rtol=1e-3)
        np.testing.assert_allclose(drawn[f'Outer band, upper, {dof}'],
                                   spec.limits['abort_upper'][i], rtol=1e-3)
    assert list(spec.response_dof) == ['1Z+', '2Z+']
    assert set(spec.limits) == {'warning_lower', 'warning_upper', 'abort_lower', 'abort_upper'}
    assert not np.allclose(spec.ordinate[0], spec.ordinate[1])
    held = p['Record'].steps[-1]['quality'][0]['breakpoints']
    assert {each['channel'] for each in held} == {'1Z+', '2Z+'}
    added, _views = made_by(p, 'margin_shock', specification=name, margin_db=3.0,
                            derivation='Record')
    np.testing.assert_allclose(p[added].ordinate, spec.ordinate * 10 ** (3 / 20))
    assert not seeds.offers(p, 'mimo_shock')[-1].get('refused')
    assert seeds.seed(p, added, 'mimo_shock')['controls'] == ['1Z+', '2Z+']


def test_a_line_for_each_control_is_written_at_its_own_channel():
    p = service()
    with pytest.raises(ProtocolError, match='its own'):
        shaped(p, limited(p, limits='each'), dof='1Z+')


def test_channels_taken_as_one_are_named_in_the_result_and_the_record():
    p = service()
    limit, views = made_by(p, 'limit_shocks', **GIVEN, statistic='envelope')
    assert 'one limit' in said(views, 'Shock limit')['Channels']
    assert p['Record'].steps[-1]['quality'][0]['channels_pooled'] == {'1Z+': 4, '2Z+': 4}
    _name, views = shaped(p, limit)
    assert p['Record'].steps[-1]['quality'][0]['channels_pooled'] == {'1Z+': 4, '2Z+': 4}
    assert '1Z+, 2Z+' in said(views, 'Shape')['Channels']


# ---- the picker, and the names ----------------------------------------------------------------


def test_only_a_limit_can_be_shaped():
    p = service()
    limit = limited(p)
    raw, _views = made_by(p, 'reduce_shocks', source='Drop A', per_octave='12')
    assert 'shape_shock' in projects.verbs_of(p, limit)
    assert 'shape_shock' not in projects.verbs_of(p, raw)


@pytest.mark.parametrize('verb, given', [
    ('shape_shock', {}), ('shape_shock', {'band_low': 50.0}), ('shape_shock', {'slope': 'straight'}),
    ('shape_shock', {'slope': 'straight', 'points': 4}), ('margin_shock', {}),
    ('synthesize_shock_pulse', {})])
def test_a_record_that_is_gone_is_named_with_what_to_do(verb, given):
    """In a project that holds a limit without its records, whatever the form asks first."""
    p = service()
    limit = limited(p)
    name, _ = shaped(p, limit)
    del p['Drop A'], p['Drop B']
    asked = {'shape_shock': {'limit': limit, 'tolerance': 'MIL-STD-810H', 'dof': '1Z+'},
             'margin_shock': {'specification': name, 'margin_db': 3.0, 'why': 'Spread'},
             'synthesize_shock_pulse': {'specification': name}}[verb]
    with pytest.raises(ProtocolError, match='rests on Drop A and Drop B, which are not in the '
                       'project. Import each again under its name, or run again the step'):
        run(p, verb, derivation='Record', **{**asked, **given})


def test_a_name_says_shock_once_and_nothing_of_its_marks():
    p = service()
    p.rename('Drop A', 'Stage Shock with shocks')
    given = {**GIVEN, 'source': 'Stage Shock with shocks', 'more': ''}
    limit, _views = made_by(p, 'limit_shocks', **given, statistic='envelope')
    assert limit == 'Stage Shock limit'
    name, _views = made_by(p, 'shape_shock', limit=limit, tolerance='MIL-STD-810H', dof='1Z+')
    assert name == 'Stage Shock specification'
    _added, _views = made_by(p, 'reduce_shocks', **given)
    assert _added == 'Stage Shock SRS'
