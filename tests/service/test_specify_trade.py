"""What Shape Profile says a count of breakpoints and a set of slopes cost, and what Derive
Specification says of a profile let down to keep the rms: a person's own numbers, three ways, and
no count offered as enough."""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest

from hertzforge.core.data import Psd
from hertzforge.core.field_limit import field_limit, gather
from hertzforge.core.profile_shape import breakpoint_trade, overshoot
from hertzforge.service import ops_specify_random as rnd
from hertzforge.service.protocol import ProtocolError

from . import test_specify_shock as shock
from .test_environment_ops import OPS
from .test_specify_random import combine, kinds, last, make, run
from .test_specify_random import project as project  # noqa: PLC0414  the fixture

TRADE = 'Breakpoints against what they add, '
CHOICES = {'shape_profile, flat segments': (rnd.SHAPE, 'flat segments and ramps', {}),
           'shape_profile, lines': (rnd.SHAPE, 'straight lines of any slope', {'shape': 'lines'}),
           'derive_specification': ('project.derive_specification', 'straight lines', {}),
           'derive_specification, rms kept': (
               'project.derive_specification', 'straight lines', {'rms': 'conserve'}),
           'field_limit': ('project.field_limit', 'straight lines', {})}
STATED = {'damage_b': 7.5, 'damage_q': 10.0}
SLOPES = 'What holding to these slopes costs'


def table(views, title):
    (found,) = [each for each in views if str(each.get('title')).startswith(title)]
    return found


def rows_of(view):
    return [[str(cell) for cell in row] for row in view['rows']]


def test_no_count_of_breakpoints_is_the_default():
    param = next(each for each in rnd.OPERATIONS if each.id == rnd.SHAPE).params
    count = next(each for each in param if each.name == 'max_breakpoints')
    assert count.default is None and count.required_when


@pytest.mark.parametrize('op', ['derive_specification', 'field_limit', 'shape_profile',
                                'shape_shock'])
def test_no_form_opens_with_a_count(op):
    params = {each.name: each for each in OPS[f'project.{op}'].params}
    count = params['points' if op == 'shape_shock' else 'max_breakpoints']
    assert 'default' not in count.to_json() and count.to_json()['blank_ok'] is True


@pytest.mark.parametrize('op', ['derive_specification', 'field_limit'])
def test_a_result_on_the_programs_count_says_so(project, op):
    said = 'The count of breakpoints, 12 at most, was the program\'s default and no judgment'
    given = {'source': 'Flight 1', 'statistic': 'envelope'}
    for inside in ({}, {'derivation': 'Record'}):
        assert said in str(run(project, f'project.{op}', **given, **inside))
    step = last(project)
    assert said in step['note']
    assert step['params']['max_breakpoints'] == 12
    assert step['chosen']['max_breakpoints']['by'] == 'default'
    views = run(project, f'project.{op}', **given, max_breakpoints=12, derivation='Record')
    assert said not in str(views) + last(project)['note']


def test_straight_lines_over_a_shock_need_a_count_of_points():
    p = shock.service()
    limit, _ = shock.shaped(p)
    with pytest.raises(ProtocolError, match='how many points'):
        shock.run(p, 'shape_shock', limit=limit, slope='straight', tolerance='MIL-STD-810H',
                  derivation='Record')


def test_without_a_count_the_trade_is_shown_and_nothing_can_be_kept(project):
    limit, _ = combine(project)
    views = run(project, rnd.SHAPE, limit=limit, derivation='Record', max_overshoot_db=1.0)
    # a row a count, or a range of them, with none left out
    ends = [[int(each) for each in row[0].split(' to ')] for row in rows_of(table(views, TRADE))]
    counts = [count for each in ends for count in range(each[0], each[-1] + 1)]
    assert len(counts) > 3 and counts == list(range(counts[0], counts[-1] + 1))
    before = list(project)
    with pytest.raises(ProtocolError, match='choose how many breakpoints'):
        run(project, rnd.SHAPE, limit=limit, derivation='Record', keep=True)
    assert list(project) == before


@pytest.mark.parametrize('shape', ['plateau', 'lines'])
def test_the_trade_gives_overshoot_level_and_damage_alike(project, shape):
    limit, _ = combine(project)
    views = run(project, rnd.SHAPE, limit=limit, derivation='Record', shape=shape,
                max_breakpoints=8, **STATED)
    trade = table(views, TRADE)
    said = [str(column) for column in trade['columns']]
    assert ['Most over [dB]', 'Area added [dB]', 'Damage added, narrow-band [dB]'] == [
        each for each in said if '[dB]' in each]
    assert 'Within' not in ' '.join(said)
    numbers = np.array([[float(cell) for cell in row[2:]] for row in rows_of(trade)])
    assert np.all(np.isfinite(numbers)) and np.all(np.diff(numbers[:, 0]) <= 0.0)


def test_what_was_shaped_shows_its_breakpoints_and_overall_level_and_each_profile_once(project):
    limit, _ = combine(project)
    for keep in (False, True):
        views = run(project, rnd.SHAPE, limit=limit, derivation='Record', max_breakpoints=8,
                    keep=keep)
        drawn = views[0]['series'][-1]
        points = table(views, 'Breakpoints of the profile')
        assert [float(row[0]) for row in rows_of(points)] == pytest.approx(
            list(drawn['x']), rel=1e-4)
        rows = {row['label']: row for row in views[-1]['rows']}
        assert float(rows['Overall rms']['value']) > 0.0 and rows['Overall rms']['unit']
        told = [row[1:] for row in rows_of(table(views, TRADE))]
        assert all(one != other for one, other in itertools.pairwise(told))


def test_the_slopes_say_what_they_cost_beside_a_free_fit(project):
    limit, _ = combine(project)
    views = run(project, rnd.SHAPE, limit=limit, derivation='Record', max_breakpoints=8)
    held, free, cost = rows_of(table(views, SLOPES))
    # the best straight lines of as many breakpoints, by the core's own trade
    fit = breakpoint_trade(rnd._limit_of(project, limit, 0.0, 0.0)[0], 3.0).rows[
        int(held[1]) - 2].fit
    assert free[1:4] == [str(fit.breakpoints), f'{fit.overshoot_db:.2f}', f'{fit.added_db:.2f}']
    assert float(cost[2]) == pytest.approx(float(held[2]) - float(free[2]), abs=0.011)
    assert float(cost[2]) >= 0.0
    lines = run(project, rnd.SHAPE, limit=limit, derivation='Record', shape='lines',
                max_breakpoints=8)
    assert SLOPES not in [each.get('title') for each in lines]


def test_the_damage_added_is_kept_with_the_step(project):
    limit, _ = combine(project)
    make(project, rnd.SHAPE, limit=limit, derivation='Record', max_breakpoints=8,
         damage_b=5.0, damage_q=10.0)
    (entry,) = [each for each in last(project)['quality'] if 'damage_added_db' in each]
    assert (entry['damage_b'], entry['damage_q']) == (5.0, 10.0)
    assert np.isfinite(entry['damage_added_db'])


@pytest.mark.parametrize('typed', [{}, {'damage_b': 7.5}, {'damage_q': 10.0}])
def test_no_damage_is_read_until_an_exponent_and_a_q_are_stated(project, typed):
    limit, _ = combine(project)
    _, views = make(project, rnd.SHAPE, limit=limit, derivation='Record', max_breakpoints=8,
                    **typed)
    columns = table(views, TRADE)['columns']
    assert not [each for each in columns if 'Damage' in str(each)]
    assert len(columns) == 4 and all(len(row) == 4 for row in table(views, TRADE)['rows'])
    assert 'state a fatigue exponent and a Q' in str(views)
    assert not [each for each in last(project)['quality'] if 'damage_added_db' in each]


def test_the_exponent_and_q_a_step_recorded_are_used_and_the_step_is_named(project):
    limit, _ = combine(project)
    shaped = {'limit': limit, 'derivation': 'Record', 'max_breakpoints': 8, 'max_overshoot_db': 1.0}
    make(project, rnd.SHAPE, **shaped, damage_b=5.0, damage_q=20.0)
    number = len(project['Record'].steps)
    views = run(project, rnd.SHAPE, **shaped)
    said = f'at Q 20 and b 5, b and Q from step {number}, Shape Profile, by the narrow-band method'
    assert said in str(views)
    stated = run(project, rnd.SHAPE, **shaped, damage_b=8.0, damage_q=20.0)
    assert 'at Q 20 and b 8, as stated here' in str(stated)
    assert table(stated, TRADE)['rows'] != table(views, TRADE)['rows']
    one = run(project, rnd.SHAPE, **shaped, damage_b=8.0)
    assert f'at Q 20 and b 8, Q from step {number}, Shape Profile' in str(one)
    assert table(one, TRADE)['rows'] == table(stated, TRADE)['rows']


def test_an_exponent_of_the_density_is_read_as_one_of_the_rms():
    held = {'exponent': 4.0, 'q': 10.0}
    assert rnd._stated_in({'params': {**held, 'convention': 'asd_exponent'}}) == (8.0, 10.0)
    assert rnd._stated_in({'params': {**held, 'convention': 'rms_exponent'}}) == (4.0, 10.0)
    assert rnd._stated_in({'params': {'exponent': 4.0}}) is None


@pytest.mark.parametrize('margin', [0.0, 3.0])
def test_keeping_the_rms_says_how_much_of_the_band_is_under_the_limit(project, margin):
    derive = 'project.derive_specification'
    given = {'source': 'Flight 1', 'statistic': 'envelope', 'max_breakpoints': 4,
             'derivation': 'Record', 'margin_db': margin}
    make(project, derive, **given)
    assert 'under_to_keep_rms' not in kinds(last(project))
    _, views = make(project, derive, **given, rms='conserve')
    (found,) = [f for entry in last(project)['quality'] for f in entry.get('findings', ())
                if f['kind'] == 'under_to_keep_rms']
    assert found['severity'] == 'look' and 0.0 < found['measured'] < 100.0
    assert ('margin' in found['measure']) == bool(margin)
    assert f'{found["measured"]:.0f} % of the band' in str(views)


def test_the_share_under_is_exact_between_the_lines():
    """A flat profile through the middle of a limit that rises 10 dB over the band is under it
    over the upper half, crossing between two lines."""
    f = np.array([20.0, 200.0, 2000.0])
    limit = field_limit(gather(Psd(f, np.array([[0.1, 0.5, 10.0]]), '1Z+',
                                   ordinate_dim='acceleration**2/frequency')), 'envelope')
    strip = overshoot((f[[0, -1]], np.array([1.0, 1.0])), 0.0, limit)
    crossed = np.log10(1.0 / 0.5) / np.log10(10.0 / 0.5)
    assert strip.share_under == pytest.approx((1.0 - crossed) / 2.0, abs=1e-5)


# ---- one list of counts, of the profile that is kept ------------------------------------------


def asked(project, what):
    op, called, given = CHOICES[what]
    if op == rnd.SHAPE:
        return op, called, {'limit': combine(project)[0], **given}
    return op, called, {'source': 'Flight 1', 'more': 'Flight 2', 'statistic': 'envelope',
                        **given} if op.endswith('specification') else {
                            'source': 'Flight 1', 'statistic': 'envelope', **given}


def costs_kept(project, op, given, views):
    """What a profile kept costs, read from what keeping it answers and records."""
    if op == rnd.SHAPE:
        rows = {row['label']: row['value'] for row in views[-1]['rows']}
        return [rows['Breakpoints'].split(' of ')[0], f"{rows['Most over the limit']:.2f}",
                f"{rows['Area added']:.2f}"]
    if op == 'project.field_limit':
        rows = {row['label']: row['value'] for row in views[-1]['rows']}
        return [rows['Breakpoints'].split(',')[0], f"{rows['Most over limit']:.2f}",
                f"{float(rows['Area added'].split()[0]):.2f}"]
    added = next(each['name'] for each in last(project)['produced'])
    return [str(len(project[added].abscissa))]


@pytest.mark.parametrize('what', CHOICES)
def test_the_counts_listed_are_of_the_profile_that_is_kept(project, what):
    op, called, given = asked(project, what)
    before, steps = list(project), len(project['Record'].steps)
    views = run(project, op, **given, keep=False, derivation='Record')
    listed = table(views, TRADE)
    assert listed['title'] == TRADE + called
    assert (list(project), len(project['Record'].steps)) == (before, steps)
    rows = rows_of(listed)
    assert all(one[1:] != other[1:] for one, other in itertools.pairwise(rows)), \
        'counts given the same profile are one row'
    for row in (rows[0], rows[len(rows) // 2], rows[-1]):
        # a range of counts is of one profile: both its ends are kept as it says
        for count in {row[0].split(' to ')[0], row[0].split(' to ')[-1]}:
            views = run(project, op, **given, keep=True, max_breakpoints=int(count),
                        derivation='Record')
            costs = costs_kept(project, op, given, views)
            assert row[1:1 + len(costs)] == costs


def test_a_shaped_profile_lists_its_breakpoints_and_its_overall_level(project):
    limit, _ = combine(project)
    views = run(project, rnd.SHAPE, limit=limit, derivation='Record', max_breakpoints=8, keep=True)
    made = project[last(project)['produced'][0]['name']]
    points = [[float(cell) for cell in row[:2]] for row in rows_of(table(views, 'Breakpoints of the profile'))]
    assert points == [pytest.approx([f, level], rel=1e-3)
                      for f, level in zip(made.abscissa, np.abs(made.ordinate[0]), strict=True)]
    # by hand: under a line of slope m between two points on log axes the area is
    # (f2 G2 - f1 G1) / (m + 1), and f1 G1 ln(f2 / f1) where m is -1
    area = 0.0
    for (f1, g1), (f2, g2) in itertools.pairwise(points):
        m = math.log(g2 / g1) / math.log(f2 / f1)
        area += f1 * g1 * math.log(f2 / f1) if abs(m + 1) < 1e-6 else (f2 * g2 - f1 * g1) / (m + 1)
    (overall,) = [row for row in views[-1]['rows'] if row['label'] == 'Overall rms']
    assert overall['unit'] == 'm/s²'
    assert overall['value'] == pytest.approx(math.sqrt(area), rel=2e-3)


@pytest.mark.parametrize('what', CHOICES)
def test_a_form_that_keeps_is_refused_without_a_count(project, what):
    op, _called, given = asked(project, what)
    before, steps = list(project), len(project['Record'].steps)
    with pytest.raises(ProtocolError, match='choose how many breakpoints'):
        run(project, op, **given, keep=True, derivation='Record')
    assert (list(project), len(project['Record'].steps)) == (before, steps)
    count = next(each for each in OPS[op].params if each.name == 'max_breakpoints')
    assert OPS[op].commits == 'keep' and OPS[op].previews and count.required_when


@pytest.mark.parametrize('op', ['derive_specification', 'field_limit'])
def test_looking_with_a_count_draws_the_profile_and_keeps_nothing(project, op):
    given = {'source': 'Flight 1', 'statistic': 'envelope', 'margin_db': 3.0,
             'max_breakpoints': 6, 'derivation': 'Record'}
    before, steps = list(project), len(project['Record'].steps)
    views = run(project, f'project.{op}', **given, keep=False)
    assert table(views, TRADE)['rows']
    assert (list(project), len(project['Record'].steps)) == (before, steps)
    run(project, f'project.{op}', **given, keep=True)
    assert 'keep' not in last(project)['params'] | last(project)['chosen']
    if op == 'derive_specification':
        made = project[last(project)['produced'][0]['name']]
        drawn = next(each for each in views[0]['series'] if '3 dB' in each['name'])
        np.testing.assert_allclose(drawn['x'][0], made.abscissa[0])
        np.testing.assert_allclose(max(drawn['y']), np.max(np.abs(made.ordinate)))
