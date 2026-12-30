"""One axis at a time from a component's mapped records: what each way of taking an axis gives, what
testing one axis at a time leaves out, and the route from there to a random specification. Every
matrix here is simulated, and the truth cases are worked by hand."""

from __future__ import annotations

import copy
import re

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import single_axis as sa
from hertzforge.core import table_coordinates as tc
from hertzforge.core.component_environment import axes_of
from hertzforge.core.data import HARDWARE
from hertzforge.core.derivation import open_findings
from hertzforge.core.environment import content_hash, how_mapped
from hertzforge.core.specify_findings import KINDS, severity_of

from .specify_states import RECORD, ask, done, state
from .test_specify_component_map import KEPT
from .test_specify_derive_component import louder, record, rows, weigh
from .test_specify_mimo import F, G, density, psd_of

DERIVE = 'derive_single_axis'
OWN = 'Box in Life'
LINES = np.arange(20.0, 1001.0, 20.0)
SQUARE = {'A': (0.3, 0.2, 0.0), 'B': (-0.3, 0.2, 0.0), 'C': (-0.3, -0.2, 0.0), 'D': (0.3, -0.2, 0.0)}
KINDS_HERE = ('axis_way', 'rotations_left_out', 'axes_run_apart', 'interface_not_rigid',
              'axis_tests_not_predicted', 'cross_axis_of_test')


def moving(**amplitudes):
    """The interface of `SQUARE` whose six motions are fully coherent, with these amplitudes."""
    x = np.array([amplitudes.get(m, 0.0) for m in tc.MOTIONS], dtype=complex)
    return sa.Interface.from_motions(LINES, np.tile(np.outer(x.conj(), x), (LINES.size, 1, 1)),
                                     tc.MOTIONS, SQUARE)


def at_points(places, motion):
    """An interface told by its points in three directions, whose channels move as `motion`."""
    sensors = [tc.Sensor(f'{name}{axis}', place, tuple(np.eye(3)[k]))
               for name, place in places.items() for k, axis in enumerate('XYZ')]
    x = np.array(motion, dtype=complex)
    return sa.Interface.from_points(
        LINES, np.tile(np.outer(x.conj(), x), (LINES.size, 1, 1)),
        tc.RigidGeometry(tuple(sensors), (0.0, 0.0, 0.0), 'g', 'm'),
        [name for name in places for _axis in 'XYZ'], places)


# ---- by hand arithmetic -------------------------------------------------------------------------


@pytest.mark.parametrize('axis', 'XYZ')
def test_an_interface_that_only_translates_gives_one_line_by_every_way(axis):
    held = moving(**{axis: 2.0})
    for way in ('reference_point', 'envelope', 'average', 'zone'):
        got = held.level(axis, way)
        assert len(got) == (4 if way == 'zone' else 1)
        for line in got.values():
            np.testing.assert_allclose(line, 4.0, rtol=1e-12)
    assert all(each.rotations == pytest.approx(0.0, abs=1e-12) for each in sa.left_out(held))


def test_an_interface_that_rocks_about_its_center_moves_its_points_and_not_its_center():
    # 10 g/m about Y: a point 0.3 m out along X rises 3 g, whose square is 9
    held = moving(RY=10.0)
    for way in ('envelope', 'average'):
        np.testing.assert_allclose(*held.level('Z', way).values(), 9.0, rtol=1e-12)
    np.testing.assert_allclose(held.motions[2] @ held.matrix[0] @ held.motions[2], 0.0, atol=1e-12)
    with pytest.raises(ValueError, match='reference point stands still while the points move'):
        held.level('Z', 'reference_point')
    assert all(each.rotations == pytest.approx(1.0) for each in sa.left_out(held))


def test_the_envelope_is_the_highest_point_and_the_average_is_of_power():
    # 1 g along Z with 10 g/m about Y: one side moves 1 - 3 g and the other 1 + 3 g
    held = moving(Z=1.0, RY=10.0)
    np.testing.assert_allclose(*held.level('Z', 'envelope').values(), 16.0, rtol=1e-12)
    np.testing.assert_allclose(*held.level('Z', 'average').values(), (16.0 + 4.0) / 2, rtol=1e-12)
    np.testing.assert_allclose(*held.level('Z', 'reference_point').values(), 1.0, rtol=1e-12)
    # A and D are out along +X, where a turn about +Y goes down
    assert {name: round(float(line[0])) for name, line in held.level('Z', 'zone').items()} == {
        'A': 4, 'B': 16, 'C': 16, 'D': 4}
    # 9 of the points' 10 g^2 is the rotation's
    assert all(each.rotations == pytest.approx(0.9) for each in sa.left_out(held))


def test_equal_coherent_motion_in_three_axes_is_4p8_db_over_each_along_its_direction():
    for each in sa.left_out(moving(X=1.0, Y=1.0, Z=1.0)):
        assert each.strongest_db == pytest.approx(10.0 * np.log10(3.0)) == pytest.approx(4.8, abs=0.05)
        assert each.coherence == pytest.approx(1.0)
    apart = sa.Interface.from_motions(LINES, np.tile(np.eye(6), (LINES.size, 1, 1)), tc.MOTIONS, SQUARE)
    for each in sa.left_out(apart):
        assert each.strongest_db == pytest.approx(0.0, abs=1e-9)
        assert each.coherence == pytest.approx(0.0, abs=1e-12)


def test_the_strongest_direction_is_one_real_direction_for_the_whole_band():
    """Two axes a quarter turn apart go round, and no direction is over either. Nor is one where X moves
    on every other line and Y on those between."""
    for each in sa.left_out(moving(X=1.0, Y=1.0j)):
        assert each.strongest_db == pytest.approx(0.0, abs=1e-9)
        assert each.coherence == pytest.approx(1.0)
    turns = np.zeros((LINES.size, 6, 6))
    turns[::2, 0, 0] = turns[1::2, 1, 1] = 1.0
    apart = sa.Interface.from_motions(LINES, turns, tc.MOTIONS, SQUARE)
    for each in sa.left_out(apart):
        assert each.strongest_db == pytest.approx(0.0, abs=1e-9)
    # an eighth of a turn apart: the largest of 1 and 1 +- cos 45 degrees, by hand
    (first, *_rest) = sa.left_out(moving(X=1.0, Y=np.exp(0.25j * np.pi)))
    assert first.strongest_db == pytest.approx(10.0 * np.log10(1.0 + np.cos(np.pi / 4)))


def test_points_that_move_against_each_other_have_nothing_a_rigid_motion_holds():
    # two points on the X axis, one going out as the other does: no rigid motion stretches the line
    apart = at_points({'A': (0.3, 0.0, 0.0), 'B': (-0.3, 0.0, 0.0)}, [1, 0, 0, -1, 0, 0])
    assert all(each.not_rigid == pytest.approx(1.0) for each in sa.left_out(apart))
    together = at_points({'A': (0.3, 0.0, 0.0), 'B': (-0.3, 0.0, 0.0)}, [1, 0, 0, 1, 0, 0])
    assert all(each.not_rigid == pytest.approx(0.0, abs=1e-12) for each in sa.left_out(together))


def test_points_a_rigid_map_reached_are_never_said_to_be_rigid():
    places = {'A': (0.3, 0.0, 0.0), 'B': (-0.3, 0.0, 0.0)}
    held = at_points(places, [1, 0, 0, 1, 0, 0])
    bands = sa.left_out(held, [(20.0, 100.0)])
    assert bands[0].not_rigid is None and bands[-1].not_rigid == pytest.approx(0.0, abs=1e-12)
    # and one with no channel to spare passes through anything
    alone = at_points({'A': (0.3, 0.0, 0.0)}, [1, 0, 0])
    assert 'no more channels than rigid motions' in alone.not_rigid()


def test_the_axis_a_point_is_on_needs_no_rotation_about_it():
    held = moving(X=1.0)
    # the points are in the plane of X and Y: X is reached by RZ alone, and Z by RX and RY
    assert held.rests_on('X') == pytest.approx({'X': 1.0, 'RY': 0.0, 'RZ': 0.2})
    assert held.rests_on('Z') == pytest.approx({'Z': 1.0, 'RX': 0.2, 'RY': 0.3})
    some = [m for m in tc.MOTIONS if m != 'RX']
    lacking = sa.Interface.from_motions(LINES, np.tile(np.eye(5), (LINES.size, 1, 1)), some, SQUARE)
    assert lacking.lacks('Z') == ['RX'] and lacking.lacks('X') == []
    with pytest.raises(ValueError, match='rests on RX'):
        lacking.level('Z', 'envelope')
    assert lacking.level('Z', 'reference_point') and lacking.level('X', 'envelope')


def test_a_matrix_with_no_number_or_no_motion_gives_none():
    broken = np.tile(np.eye(6), (LINES.size, 1, 1))
    broken[3, 2, 2] = np.nan
    with pytest.raises(ValueError, match='not a number'):
        sa.Interface.from_motions(LINES, broken, tc.MOTIONS, SQUARE)
    still = moving()
    with pytest.raises(ValueError, match='no motion along X'):
        still.level('X', 'envelope')
    assert {(each.rotations, each.strongest_db) for each in sa.left_out(still)} == {(None, None)}


def test_the_published_bound_changes_at_500_hz_and_no_band_is_across_it():
    ones = np.ones(LINES.size)
    found = sa.cross_axis(LINES, ones, {'Y': 0.6 * ones})
    assert {(each.bound, each.over) for each in found if each.high <= 500.0} == {(0.5, True)}
    assert {(each.bound, each.over) for each in found if each.low >= 500.0} == {(1.0, False)}
    assert all(each.high <= 500.0 or each.low >= 500.0 for each in found)
    assert all(each.ratio == pytest.approx(0.6) for each in found)


@pytest.mark.parametrize('held', [moving(X=1.0, RY=3.0), moving(), at_points(
    {'A': (0.3, 0.0, 0.0), 'B': (-0.3, 0.0, 0.0)}, [1, 0, 0, -1, 0, 0])],
                         ids=['moves', 'still', 'bends'])
def test_no_line_of_what_is_left_out_passes_or_reads_as_small(held):
    found = sa.findings(held, sa.left_out(held), 'Run', 'X', 'envelope')
    assert [each.kind for each in found] == [
        each for each in KINDS_HERE if each != 'cross_axis_of_test']
    for each in found:
        said = f'{each.describe()} {each.details["sheet"]}'
        assert not re.search(r'\b(little|small|negligible|pass(?:es|ed)?|fine|OK)\b', said,
                             re.IGNORECASE), said
        assert not each.person_only and severity_of(each.kind, False) == 'note'
        assert each.details['sheet'].endswith('.')
    assert '1.6 dB' in found[2].details['sheet'] and 'simulat' in found[2].details['sheet']
    assert not set(KINDS_HERE) - set(KINDS)


# ---- in a project -------------------------------------------------------------------------------


@pytest.fixture(scope='module')
def _flown():
    """A component whose interface is told by its points, with two records of Cruise."""
    p, _names = state('map')
    p.add('Run 2', record(5))
    done(p, 'add_environment_source', environment='Life', event='Cruise', source='Run 2',
         source_class='field', uncertainty_db=1.5)
    done(p, 'derive_for_component', environment='Life', map='Map', keep=True)
    return p


@pytest.fixture
def flown(_flown):
    return copy.deepcopy(_flown)


@pytest.fixture
def six():
    """The same, with the interface told by its six motions."""
    p, _names = state('map')
    done(p, 'make_component_map', give='interface', bands='rigid', name='Six', **KEPT)
    done(p, 'derive_for_component', environment='Life', map='Six', keep=True)
    return p


def single(p, agent=None, **given):
    said = ask(p, DERIVE, agent, **{'environment': OWN, 'keep': True, **given})
    assert said.kind == 'ok', said.said
    return said


def event_of(p, axis, own=OWN):
    return p[f'{own} along {axis}'].event(f'Cruise along {axis}')


def taken(p, axis):
    """{the record of the component's: what was taken of it along an axis}."""
    return {each['mapped']['record']: each['object'] for each in event_of(p, axis)['sources']}


def derivation(p, axis):
    return next(name for name, each in p.items() if type(each).__name__ == 'DerivationRecord'
                and each.environment == f'{OWN} along {axis}')


def still_open(p, axis):
    own = p[f'{OWN} along {axis}']
    return open_findings(p, p[derivation(p, axis)], own, event_of(p, axis))


def held(said):
    return {(each['Axis'], each['Record']): each['What Is Done'] for each in rows(said)}


def test_each_axis_has_an_environment_and_each_record_a_spectrum_that_says_how_it_came(flown):
    single(flown)
    assert axes_of(flown, OWN) == {axis: f'{OWN} along {axis}' for axis in 'XYZ'}
    for axis in 'XYZ':
        own, event = flown[f'{OWN} along {axis}'], event_of(flown, axis)
        assert own.rests_on['environment'] == OWN and own.rests_on['axis']['axis'] == axis
        assert event['original']['event'] == 'Cruise' and event['duration_s'] == 60.0
        assert event['kind'] == 'random' and event['occurrences'] == 10
        assert len(event['sources']) == 2
        assert sorted(each['uncertainty_db'] for each in event['sources']) == [0.0, 1.5]
        for each in event['sources']:
            made = flown[each['object']]
            assert list(made.response_dof) == [f'{axis}+'] and made.source == HARDWARE
            assert each['mapped']['reached'] == how_mapped(made) == \
                'reached by a rigid-body map 20 to 200 Hz'
            assert each['class'] == 'model' and each['predicted']
            assert 'envelope over the interface points' in made.comment[0]


def test_the_levels_are_the_points_own_and_the_same_from_the_six_motions(flown, six):
    matrix = flown['Table at Box']
    levels = [np.real(matrix.ordinate[k]) for k, (a, b) in enumerate(zip(
        matrix.response_dof, matrix.reference_dof, strict=True)) if a == b and a.endswith('Z+')]
    assert len(levels) == 4
    single(flown, axes='Z')
    single(six, axes='Z')
    for p in (flown, six):
        made = p[taken(p, 'Z')['Table at Box']]
        np.testing.assert_allclose(np.real(made.ordinate[0]), np.max(levels, axis=0), rtol=1e-9)
    said = [each.details['sheet'] for each in still_said(six, 'Z')]
    assert any('computed from the six motions' in each for each in said)
    assert not any('computed from the six motions' in each.details['sheet']
                   for each in still_said(flown, 'Z'))


def still_said(p, axis):
    """What the step of an axis found, as findings."""
    from hertzforge.core.specify_findings import SpecifyFinding

    return [SpecifyFinding.from_dict(each) for entry in p[derivation(p, axis)].steps[0]['quality']
            for each in entry.get('findings', ()) if each['kind'] in KINDS_HERE]


def test_the_other_ways_are_taken_as_asked_and_a_zone_is_one_record_a_point(flown):
    single(flown, axes='Z', way='zone')
    made = flown[taken(flown, 'Z')['Table at Box']]
    assert list(made.response_dof) == ['Z+'] * 4
    points = np.real(made.ordinate)
    (limit,) = done(flown, 'combine_sources', source=taken(flown, 'Z')['Table at Box'],
                    more=taken(flown, 'Z')['Run 2 at Box'], keep=True,
                    derivation=derivation(flown, 'Z'))
    step = flown[derivation(flown, 'Z')].steps[-1]
    assert '8 records' in step['note'], 'four points of two records, with the statistics there are'
    assert limit in flown
    for way, want in (('average', points.mean(axis=0)), ('envelope', points.max(axis=0))):
        single(flown, axes='Z', way=way)
        np.testing.assert_allclose(np.real(flown[taken(flown, 'Z')['Table at Box']].ordinate[0]),
                                   want, rtol=1e-9)


def test_the_reference_point_is_the_fits_and_says_what_share_is_rigid(flown, six):
    for p in (flown, six):
        single(p, axes='X', way='reference_point')
    got, want = (np.real(p[taken(p, 'X')['Table at Box']].ordinate[0]) for p in (flown, six))
    np.testing.assert_allclose(got, want, rtol=1e-9)
    assert 'from a rigid fit of the points' in still_said(flown, 'X')[0].details['sheet']


def test_a_way_with_nothing_behind_it_says_what_it_needs(flown):
    before = list(flown)
    said = ask(flown, DERIVE, environment=OWN, way='response', keep=True)
    assert said.kind == 'refused' and 'the component on its test fixture' in said.said
    assert list(flown) == before
    listed = rows(ask(flown, DERIVE, environment=OWN), 'Ways of Taking an Axis')
    assert len(listed) == 5 and 'not available here' in listed[-1]['Way']
    assert ['6.0 dB' in listed[0]['In the Simulated Study'], '6.5 dB' in listed[1][
        'In the Simulated Study'], '11 dB' in listed[-1]['In the Simulated Study']] == [True] * 3
    assert 'does not single out a way' in ask(flown, DERIVE, environment=OWN).said


def test_an_axis_that_cannot_be_given_is_listed_and_the_others_go_ahead(six):
    # the reference point stands still along X, and its other motions are as they were
    data = six['Table at Box']
    still = np.array(['X+' in pair for pair in zip(data.response_dof, data.reference_dof, strict=True)])
    data.ordinate = np.where(still[:, None], 0.0, np.asarray(data.ordinate))
    said = single(six, way='reference_point')
    got = {each['Axis']: each for each in rows(said)}
    assert got['X']['What Is Done'] == 'Cannot be given' and 'stands still' in got['X'][
        'Why, or What to Do']
    assert set(axes_of(six, OWN)) == {'Y', 'Z'}


def test_a_systems_environment_is_told_what_to_make_first(flown):
    said = ask(flown, DERIVE, environment='Life', keep=True)
    assert said.kind == 'refused' and 'Derive for a Component' in said.said
    said = ask(flown, DERIVE, environment=OWN, axes='W', keep=True)
    assert said.kind == 'refused' and 'X, Y or Z' in said.said


def test_it_is_shown_with_what_is_left_out_before_anything_is_made(flown):
    before = {name: content_hash(each) for name, each in flown.items()}
    for preview in (False, True):
        shown = ask(flown, DERIVE, environment=OWN, preview=preview)
        assert shown.kind == 'ok', shown.said
        assert {name: content_hash(each) for name, each in flown.items()} == before
    assert 'the default and not a finding' in shown.said
    left = rows(shown, 'What One Axis at a Time Leaves Out')
    assert len(left) >= 2 and all(each['Motion Not Rigid'] == 'not known' for each in left)
    assert all(each["Points' Motion by the Rotations"].endswith('percent') for each in left)
    assert [each['Motions'].split(',')[0] for each in rows(shown, 'What Each Axis Rests On')][:3] == [
        *'XYZ']
    assert rows(shown) == rows(single(flown))


def test_the_other_axes_are_limited_at_the_mapped_level_or_free(flown):
    single(flown, axes='X')
    entry = flown[derivation(flown, 'X')].steps[0]['quality'][0]
    assert entry['limited'] == ['Y', 'Z'] and entry['free'] == ['RX', 'RY', 'RZ']
    single(flown, axes='Y')
    # the ceiling along Y is the level its own test would have, taken the same way
    level = flown[taken(flown, 'Y')[entry['record']]]
    want = float(np.sqrt(np.trapezoid(np.real(level.ordinate[0]), level.abscissa)))
    assert entry['ceilings']['Y']['rms'] == pytest.approx(want, rel=0.05)
    single(flown, axes='X', cross_axis='free')
    entry = flown[derivation(flown, 'X')].steps[0]['quality'][0]
    assert not entry['limited'] and not entry['ceilings'] and 'Y' in entry['free']
    (said,) = [each for each in still_said(flown, 'X') if each.kind == 'cross_axis_of_test'
               and each.record_name == entry['record']]
    assert 'left free' in said.details['sheet']
    assert 'MIL-STD-810H, Method 514.8, Table 514.8-II' in said.details['sheet']


# ---- to a random specification ------------------------------------------------------------------


def test_the_random_route_takes_an_axis_to_a_specification_as_it_takes_any_record(flown):
    single(flown, axes='Z')
    name, sources = derivation(flown, 'Z'), list(taken(flown, 'Z').values())
    where = {'derivation': name}
    (limit,) = done(flown, 'combine_sources', source=sources[0], more=sources[1], keep=True, **where)
    (spec,) = done(flown, 'shape_profile', limit=limit, max_breakpoints=8, keep=True, **where)
    done(flown, 'add_margin', specification=spec, margin_db=3.0, reason='Program', **where)
    record_ = flown[name]
    done(flown, 'set_test_duration', specification=spec, preset='nasa_qualification', **where)
    made = record_.steps[-1]['produced'][0]['name'] if record_.steps[-1]['produced'] else spec
    assert type(flown[made]).__name__ == 'Specification' and 'along Z' in limit and 'along Z' in made
    # the mark of the map follows it: the step that shaped the specification says how it was reached
    assert flown.rests_on_mapping(made)
    shaped = next(each for each in record_.steps if each['operation'] == 'project.shape_profile')
    (mark,) = [each for entry in shaped['quality'] for each in entry.get('findings', ())
               if each['kind'] == 'rests_on_mapping']
    assert 'It was reached by a rigid-body map 20 to 200 Hz' in mark['effect']
    # and what one axis at a time leaves out is in the record it is issued from
    said = [each for step in record_.steps for entry in step.get('quality', ())
            for each in entry.get('findings', ()) if each['details'].get('sheet')]
    assert {each['kind'] for each in said} >= set(KINDS_HERE)
    own = flown[f'{OWN} along Z']
    left = open_findings(flown, record_, own, event_of(flown, 'Z'), made)
    assert not [each for each in left if each.severity == 'blocks' and each.kind in KINDS_HERE]
    # the limit is over the two records of this axis
    step = next(each for each in record_.steps if each['operation'] == 'project.combine_sources')
    assert {each['name'] for each in step['reads']} == set(sources)
    # an input of the specification is followed down to the system's own records
    from hertzforge.core.derivation import _first_reads
    first = {each for _r, _k, each in _first_reads(flown, record_, made, set())}
    assert {'Table', 'Run 2'} <= first


def test_an_uncertainty_is_asked_for_where_it_is_spent_and_blocks_nothing_below(flown):
    single(flown, axes='Z')
    unspent = [each for each in still_open(flown, 'Z') if each.kind == 'terms_unspent']
    assert len(unspent) == 1 and '1.5 dB of uncertainty' in unspent[0].finding
    assert unspent[0].accepts
    assert not [each for each in still_open(flown, 'Z') if each.kind == 'input_blocked']


# ---- run again ----------------------------------------------------------------------------------


def since(p, axis):
    return [each for each in still_open(p, axis) if each.kind == 'mapped_since']


def test_nothing_changed_is_nothing_done(flown):
    single(flown)
    before = {name: content_hash(each) for name, each in flown.items()}
    assert not any(since(flown, axis) for axis in 'XYZ')
    # the records of the system, two environments below, are known to be listed there
    assert not [each for axis in 'XYZ' for each in still_open(flown, axis)
                if each.kind == 'not_listed']
    assert set(held(single(flown)).values()) == {'As it is'}
    assert {name: content_hash(each) for name, each in flown.items()} == before


def test_a_changed_record_is_told_once_and_followed_through_both_environments(flown):
    from hertzforge.service.ops_environment import opens_of

    single(flown, axes='Z')
    was = np.real(flown[taken(flown, 'Z')['Run 2 at Box']].ordinate).copy()
    louder(flown, 'Run 2')
    (told,) = since(flown, 'Z')
    assert told.finding.startswith('Cruise at Box Derivation: ') and 'Run 2 changed' in told.finding
    (link,) = opens_of(derivation(flown, 'Z'), flown[derivation(flown, 'Z')], told)
    assert link['operation'] == 'project.derive_for_component'
    said = single(flown, axes='Z')
    assert 'Box in Life is itself behind' in said.said
    done(flown, 'derive_for_component', keep=True, **link['params'])
    (told,) = since(flown, 'Z')
    assert 'Run 2 at Box was mapped again' in told.finding and told.severity == 'look'
    assert not [each for each in still_open(flown, 'Z') if each.kind in (
        'input_changed', 'link_changed', 'source_changed')]
    (link,) = opens_of(derivation(flown, 'Z'), flown[derivation(flown, 'Z')], told)
    assert link['operation'] == f'project.{DERIVE}'
    many = len(flown[derivation(flown, 'Z')].steps)
    got = held(single(flown, **link['params']))
    (again,) = [name for name in taken(flown, 'Z') if name != 'Table at Box']
    assert got == {('Z', 'Table at Box'): 'As it is', ('Z', again): 'Take again'}
    assert not since(flown, 'Z') and len(flown[derivation(flown, 'Z')].steps) == many
    np.testing.assert_allclose(np.real(flown[taken(flown, 'Z')[again]].ordinate), 2.0 * was,
                               rtol=1e-9)
    assert len(event_of(flown, 'Z')['sources']) == 2


def test_a_matrix_changed_in_its_place_is_taken_again_in_its_place(flown):
    single(flown, axes='Z')
    named = taken(flown, 'Z')
    was = np.real(flown[named['Run 2 at Box']].ordinate).copy()
    louder(flown, 'Run 2 at Box')
    (told,) = since(flown, 'Z')
    assert 'Run 2 at Box changed' in told.finding
    assert held(single(flown, axes='Z')) == {
        ('Z', 'Table at Box'): 'As it is', ('Z', 'Run 2 at Box'): 'Take again'}
    assert taken(flown, 'Z') == named
    np.testing.assert_allclose(np.real(flown[named['Run 2 at Box']].ordinate), 2.0 * was, rtol=1e-9)


def test_what_a_person_did_along_an_axis_stays(flown):
    single(flown, axes='Z')
    named = taken(flown, 'Z')
    own, event = f'{OWN} along Z', 'Cruise along Z'
    weigh(flown, own, event, named['Run 2 at Box'], 0.25)
    done(flown, 'remove_environment_source', environment=own, event=event, name=named['Table at Box'])
    done(flown, 'edit_environment_event', environment=own, event=event, duration_s=99.0)
    said = single(flown, axes='Z')
    assert held(said)['Z', 'Table at Box'] == 'Left'
    (source,) = event_of(flown, 'Z')['sources']
    assert source['weight'] == 0.25 and event_of(flown, 'Z')['duration_s'] == 99.0
    # changed by hand, a spectrum is no longer the step's
    louder(flown, named['Run 2 at Box'], 1.5)
    louder(flown, 'Run 2 at Box')
    kept = content_hash(flown[named['Run 2 at Box']])
    assert held(single(flown, axes='Z'))['Z', 'Run 2 at Box'] == 'Left'
    assert content_hash(flown[named['Run 2 at Box']]) == kept


def test_another_way_takes_the_axis_again_and_the_later_steps_after_it(flown):
    single(flown, axes='Z')
    where = {'derivation': derivation(flown, 'Z')}
    sources = list(taken(flown, 'Z').values())
    (limit,) = done(flown, 'combine_sources', source=sources[0], more=sources[1], keep=True, **where)
    before = np.real(flown[limit].ordinate).copy()
    said = single(flown, axes='Z', way='average')
    assert 'the later steps of' in said.said and set(held(said).values()) == {'Take again'}
    assert np.all(np.real(flown[limit].ordinate) < before)
    # and the way stays where nobody asks for another
    assert set(held(single(flown, environment=f'{OWN} along Z')).values()) == {'As it is'}
    assert flown[f'{OWN} along Z'].rests_on['axis']['way'] == 'average'


def test_a_components_environment_is_not_mistaken_for_one_of_its_axes(flown):
    single(flown, axes='Z')
    before = list(flown)
    said = done(flown, 'derive_for_component', environment=f'{OWN} along Z', keep=True)
    assert said == [] and list(flown) == before


def test_it_is_held_by_a_file_and_follows_a_rename(flown, tmp_path):
    single(flown, axes='Z', way='average')
    flown.save(tmp_path / 'one.hforge')
    back = Project.open(tmp_path / 'one.hforge')
    own = f'{OWN} along Z'
    assert back[own] == flown[own] and content_hash(back[own]) == content_hash(flown[own])
    for old, new in ((OWN, 'Unit Life'), ('Run 2 at Box', 'Second')):
        back.rename(old, new)
    assert back[own].rests_on['environment'] == 'Unit Life' and not [
        each for each in open_findings(back, back[derivation(back, 'Z')], back[own],
                                       back[own].events[0]) if each.kind == 'mapped_since']
    assert set(held(single(back, environment=own)).values()) == {'As it is'}
    back.rename('Box', 'Unit')
    assert back[own].rests_on['component']['name'] == 'Unit'


# ---- by an agent --------------------------------------------------------------------------------


def chose(p, axis='Z'):
    return {each: value['by'] for each, value in p[derivation(p, axis)].steps[0]['chosen'].items()}


def test_the_way_is_recorded_as_whoever_chose_it(flown):
    others = [copy.deepcopy(flown) for _ in range(2)]
    single(flown, axes='Z')
    assert chose(flown)['way'] == 'default' and chose(flown)['cross_axis'] == 'default'
    single(others[0], axes='Z', way='envelope')
    assert chose(others[0])['way'] == 'person'
    single(others[1], agent='Helper', axes='Z', way='average')
    assert chose(others[1])['way'] == 'agent'
    assert others[1][f'{OWN} along Z'].rests_on['axis']['chosen']['way']['name'] == 'Helper'
    # brought up to date by a person, it is still the agent's
    louder(others[1], 'Run 2 at Box')
    single(others[1], axes='Z')
    assert chose(others[1])['way'] == 'agent'


def test_an_agent_leaves_the_way_a_person_chose(flown):
    single(flown, axes='Z', way='average')
    said = single(flown, agent='Helper', axes='Z', way='envelope')
    assert 'which a person chose' in said.said
    assert flown[f'{OWN} along Z'].rests_on['axis']['way'] == 'average'


def test_a_step_by_hand_reads_a_matrix_no_map_made():
    """Six motions somebody measured: the points' motion is computed, and says it is."""
    p, _names = state('map')
    dofs = [f'{each}+' for each in tc.MOTIONS]
    made = psd_of(F, density(6, 3), dofs, HARDWARE)
    made.ordinate_dim = [('angular_acceleration' if a[0] == 'R' else 'acceleration') + (
        '**2' if a == b else f'*{"angular_acceleration" if b[0] == "R" else "acceleration"}')
        + '/frequency' for a in dofs for b in dofs]
    p.add('Measured', made)
    (name,) = done(p, 'take_axis', source='Measured', component='Box', axis='X', way='reference_point',
                   **RECORD)
    assert not how_mapped(p[name])
    np.testing.assert_allclose(np.real(p[name].ordinate[0]), G ** 2 * density(6, 3)[:, 0, 0].real,
                               rtol=1e-9)
    # another axis of the same matrix is beside the first, and not in its place
    (name,) = done(p, 'take_axis', source='Measured', component='Box', axis='Y', **RECORD)
    assert 'six motions taken as a rigid body' in how_mapped(p[name])
