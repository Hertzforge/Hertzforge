"""What a map to a component gives of a matrix whose true motion is known, and that a file gives the
map back."""

from __future__ import annotations

from types import SimpleNamespace

import h5py
import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import component_map as cm
from hertzforge.core import table_coordinates as tc
from hertzforge.core.component import Region
from hertzforge.core.environment import PREDICTED, how_mapped, marks_of, rests_on_expansion
from hertzforge.io.native import STAMP

F = np.arange(5.0, 205.0, 5.0)
#: four spread gauge locations, and the point the motions are about, off all of them
SPOTS = np.array([(0.0, 0.0, 0.0), (0.4, 0.0, 0.05), (0.4, 0.3, 0.0), (0.0, 0.3, 0.12)])
POINT = (0.55, 0.10, -0.08)
GAUGES = [f'{k + 1}{axis}+' for k in range(4) for axis in 'XYZ']


def layout(point=POINT, spots=SPOTS, first=1):
    return tc.RigidGeometry(
        tuple(tc.Sensor(f'{k + first}{axis}+', tuple(spot), tuple(np.eye(3)[a]))
              for k, spot in enumerate(spots) for a, axis in enumerate('XYZ')), point, 'g', 'm')


def motions(seed=4):
    """Six motions of one rigid body from eight random causes, with phase between them, and the
    rotations of a size that matters at these arms: conj(X_a)·X_b, SI."""
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(F.size, 6, 8)) + 1j * rng.normal(size=(F.size, 6, 8))
    x[:, 3:] *= 4.0
    return np.conj(x) @ np.swapaxes(x, 1, 2)


def seen(true, geometry, noise=0.0):
    """What gauges on that body read, a = a_o + alpha x r along each, written out here and not as
    the package does it, with independent noise as a share of their mean density."""
    unit = np.eye(3)
    a = np.array([[*each.direction, *(np.dot(np.cross(unit[k], np.subtract(
        each.position, geometry.reference_point)), each.direction) for k in range(3))]
        for each in geometry.sensors])
    out = a @ true @ a.T
    level = np.real(np.trace(out, axis1=1, axis2=2)) / len(a)
    return out + noise * level[:, None, None] * np.eye(len(a))


def one_band(matrix, inputs=GAUGES, targets=tc.MOTIONS, low=0.0, high=None, **more):
    return cm.ComponentMap('interface' if targets == tc.MOTIONS else 'points', inputs, targets, [
        {'low': low, 'high': high, 'route': 'rigid', 'matrix': matrix}], **more)


def levels(density):
    return np.real(np.einsum('kii->ki', density))


def decibels(got, true):
    return np.abs(10.0 * np.log10(levels(got) / levels(true)))


def test_the_motions_of_a_rigid_body_are_recovered_about_its_reference_point_and_no_other():
    true = motions()
    read = seen(true, layout(), noise=1e-3)
    made = one_band(cm.rigid(layout(), tc.MOTIONS).matrix)
    error = decibels(made.apply(F, read).density, true)
    assert error.max() < 0.05, 'in dB, each motion and line, at a gauge noise of 0.001 of the density'
    clean = made.apply(F, seen(true, layout())).density
    np.testing.assert_allclose(clean, true, rtol=1e-9, atol=1e-9 * np.abs(true).max())
    # the same gauges about a point 100 mm off give other translations
    moved = one_band(cm.rigid(layout((0.55, 0.20, -0.08)), tc.MOTIONS).matrix)
    wrong = decibels(moved.apply(F, read).density, true)
    assert np.median(wrong[:, [0, 2]]) > 0.5 and wrong[:, 3:].max() < 0.05


def test_a_point_is_reached_as_the_body_carries_it():
    true = motions()
    points = layout(spots=np.array([(0.5, 0.1, 0.0), (0.7, 0.4, -0.2)]), first=11)
    targets = [each.label for each in points.sensors]
    reached = cm.rigid(layout(), targets, points)
    assert not reached.missed
    made = one_band(reached.matrix, targets=targets)
    np.testing.assert_allclose(made.apply(F, seen(true, layout())).density, seen(true, points),
                               rtol=1e-9, atol=1e-8)


def test_two_gauge_locations_say_which_motions_they_do_not_give_and_why():
    two = layout(spots=SPOTS[:2])
    reached = cm.rigid(two, tc.MOTIONS)
    assert set(reached.missed) == set(reached.conditions['unresolved']) and 'RX' in reached.missed
    assert 'it has 2 gauge locations' in reached.missed['RX']
    assert not reached.matrix[[tc.MOTIONS.index(each) for each in reached.missed]].any()
    # a point on the line through both is carried by what they do give
    spot = SPOTS[0] + 1.5 * (SPOTS[1] - SPOTS[0])
    on, off = (tc.RigidGeometry(tuple(tc.Sensor(f'9{a}+', at, tuple(np.eye(3)['XYZ'.index(a)]))
                                      for a in 'XYZ'), POINT, 'g', 'm')
               for at in (tuple(spot), (0.2, 0.5, 0.3)))
    assert not cm.rigid(two, ['9X+', '9Y+', '9Z+'], on).missed
    assert cm.rigid(two, ['9X+', '9Y+', '9Z+'], off).missed


def test_the_reach_is_to_the_interface_over_the_spread_and_counts_a_location_once():
    square = np.array([(1.0, 0, 0), (-1.0, 0, 0), (0, 1.0, 0), (0, -1.0, 0)])
    conditions = cm.rigid(layout(spots=square), tc.MOTIONS, center=(0.0, 0.0, 0.5)).conditions
    assert conditions['reach'] == pytest.approx(0.5) and conditions['rank'] == 6


def test_the_phase_of_a_cross_term_is_the_one_the_package_holds():
    """The second gauge lags the first by a quarter turn, so conj(X_1)·X_2 is -i, and an element
    that turns the second by another quarter gives -1: the other convention gives +1."""
    f = np.array([10.0, 20.0])
    s = np.tile(np.array([[1.0, -1j], [1j, 1.0]]), (2, 1, 1))
    turned = cm.ComponentMap('points', ['1X+', '2X+'], ['5X+', '6X+'], [
        {'low': 0.0, 'high': None, 'route': 'rigid',
         'matrix': np.tile(np.array([[1.0, 0.0], [0.0, -1j]]), (2, 1, 1))}])
    np.testing.assert_allclose(turned.apply(f, s).density[:, 0, 1], -1.0, atol=1e-12)
    straight = cm.ComponentMap('points', ['1X+', '2X+'], ['2X+', '1X-'], [
        {'low': 0.0, 'high': None, 'route': 'direct',
         'matrix': cm.direct(['1X+', '2X+'], ['2X+', '1X-']).matrix}])
    np.testing.assert_allclose(straight.apply(f, s).density[0], [[1.0, -1j], [1j, 1.0]])


def mixed(**more):
    """Direct to 50 Hz, a gauge's level doubled to 100 Hz, and a level above, over two gauges."""
    return cm.ComponentMap('points', ['1X+', '2X+'], ['2X+', '1X+'], [
        {'low': 100.0, 'high': 150.0, 'route': 'stated', 'basis': 'As the last program',
         'stated': [{'level': 0.01, 'unit': 'g^2/Hz'}], 'chosen': {'by': 'person'}},
        {'low': 10.0, 'high': 50.0, 'route': 'direct',
         'matrix': cm.direct(['1X+', '2X+'], ['2X+', '1X+']).matrix},
        {'low': 50.0, 'high': 100.0, 'route': 'stated', 'basis': 'Twice, for the bracket',
         'stated': [{'factor': 2.0, 'channel': '1X+'}]}], **more)


def test_each_band_gives_its_own_and_a_line_in_none_is_left_out_and_said():
    rng = np.random.default_rng(2)
    x = rng.normal(size=(F.size, 2, 3)) + 1j * rng.normal(size=(F.size, 2, 3))
    s = np.conj(x) @ np.swapaxes(x, 1, 2)
    out = mixed().apply(F, s)
    f = out.frequency
    assert f[0] == 10.0 and f[-1] == 150.0
    assert len(out.notes) == 2
    assert '5 Hz' in out.notes[0] and '1 line' in out.notes[0]
    assert '155 to 200 Hz' in out.notes[1] and '10 lines' in out.notes[1]
    own = s[out.kept]
    np.testing.assert_array_equal(out.density[f < 50], own[f < 50][:, ::-1, ::-1])
    middle, top = (f >= 50) & (f < 100), f >= 100
    np.testing.assert_allclose(levels(out.density[middle]),
                               2.0 * np.repeat(levels(own[middle])[:, :1], 2, axis=1))
    np.testing.assert_allclose(levels(out.density[top]), 0.01 * 9.80665 ** 2)
    assert not out.density[f >= 50][:, 0, 1].any() and out.density[f < 50][:, 0, 1].all()


def test_the_mark_names_the_route_of_each_band_and_a_direct_map_has_none():
    said = mixed().reached()
    assert said == ('reached by a stated factor 50 to 100 Hz, reached by a stated level 100 to 150 '
                    'Hz')
    assert mixed().reached(top=45.0) == ''
    made = SimpleNamespace(comment=[f'{PREDICTED}: {said}: Run 1'])
    assert marks_of(made)['predicted'] and rests_on_expansion(made) and how_mapped(made) == said


def test_a_rigid_band_past_its_suggested_end_is_said_and_never_refused():
    matrix = cm.rigid(layout(), tc.MOTIONS).matrix
    typed = one_band(matrix, high=150.0, elastic=cm.Elastic(200.0, 'estimate'))
    assert typed.past(typed.bands[0], 90.0) == '' and '1.50 times' in typed.past(typed.bands[0])
    model = one_band(matrix, high=150.0, elastic=cm.Elastic(200.0, 'model'))
    assert '62 Hz' in model.past(model.bands[0], 90.0)
    unknown = one_band(matrix)
    assert 'not judged' in unknown.past(unknown.bands[0])
    assert unknown.apply(F, seen(motions(), layout())).frequency.size == F.size
    (said,) = [each for each in unknown.findings('Map', 5.0, 90.0) if each.kind == 'rigid_band_not_judged']
    assert said.severity == 'note' and 'was not judged' in said.details['sheet']
    assert not [each for each in typed.findings('Map', 5.0, 90.0) if each.kind == 'rigid_band_not_judged']


@pytest.mark.parametrize('change, said', [
    ({'basis': ' '}, 'its basis in words'),
    ({'stated': [{'level': 0.01, 'unit': 'dB'}]}, 'a stated level is in'),
    ({'stated': [{'factor': 2.0, 'channel': '9X+'}]}, '9X'),
    ({'stated': []}, 'one level or factor'),
    ({'low': 40.0}, 'overlap'),
    ({'high': 100.0}, 'from a lower frequency'),
])
def test_a_band_that_cannot_be_read_one_way_is_refused(change, said):
    bands = [dict(each) for each in mixed().bands]
    bands[-1].update(change)
    with pytest.raises(ValueError, match=said):
        cm.ComponentMap('points', ['1X+', '2X+'], ['2X+', '1X+'], bands)


def whole() -> cm.ComponentMap:
    return mixed(made_from=[{'as': 'component', 'name': 'Box', 'sha256': 'ab' * 32},
                            {'as': 'region', 'name': 'Face', 'sha256': 'cd' * 32}],
                 reference_point=POINT, left_out={'3X+': 'no gauge'},
                 elastic=cm.Elastic(180.0, 'model'), chosen={'bands': {'by': 'person'}})


def test_a_file_gives_the_same_map_and_the_same_result(tmp_path):
    line = np.exp(1j * np.arange(F.size * 6 * 12)).reshape(F.size, 6, 12)
    project = Project('P')
    project.add('Map', whole())
    project.add('Lines', one_band(line))
    project.save(tmp_path / 'p.hforge')
    held = Project.open(tmp_path / 'p.hforge')
    assert held['Map'] == project['Map'] and held['Map'].sha256 == project['Map'].sha256
    assert held['Map'].elastic == cm.Elastic(180.0, 'model')
    s = seen(motions(), layout())
    np.testing.assert_array_equal(held['Lines'].apply(F, s).density,
                                  project['Lines'].apply(F, s).density)
    with h5py.File(tmp_path / 'p.hforge') as file:
        assert int(file.attrs[STAMP]) == 12
        groups = []
        file.visititems(lambda name, each: groups.append((name, each.dtype.kind))
                        if name.endswith('matrix_0') else None)
    assert sorted(kind for _name, kind in groups) == ['c', 'f'], 'a matrix is an array in the file'


def test_a_matrix_that_is_not_the_one_the_map_names_is_refused():
    held = whole()
    arrays = {name: np.array(each) for name, each in held.arrays().items()}
    assert cm.ComponentMap.from_dict(held.as_dict(), arrays) == held
    arrays['matrix_0'][0, 0] += 1e-12
    with pytest.raises(ValueError, match='not the one the map says'):
        cm.ComponentMap.from_dict(held.as_dict(), arrays)
    with pytest.raises(ValueError, match="'colour'"):
        cm.ComponentMap.from_dict({**held.as_dict(), 'colour': 'red'}, held.arrays())


def test_a_target_some_band_does_not_reach_is_left_out_with_why():
    targets = [*tc.MOTIONS]
    level = cm.stated([{'level': 0.01, 'unit': 'g^2/Hz'}], targets)
    kept, left = cm.across([((0.0, 60.0), cm.rigid(layout(), targets)), ((60.0, None), level)],
                           targets)
    assert kept == [0, 1, 2] and set(left) == {'RX', 'RY', 'RZ'}
    assert left['RX'].startswith('from 60 Hz up') and 'rad/s^2' in left['RX']


def test_a_renamed_object_is_followed():
    project = Project('P')
    project.add('Face', Region(['1X+', '2X+']))
    project.add('Map', whole())
    project.rename('Face', 'Mounting face')
    assert project['Map'].read('region')['name'] == 'Mounting face'
