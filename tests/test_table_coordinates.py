"""A reference in table coordinates: the kinematics against the
controller's convention, six motions recovered from sensors on a rigid
body, the states a motion can be in, and the check on rigidity."""

from __future__ import annotations

import json
from dataclasses import replace

import numpy as np
import pytest

from hertzforge.core.data import SIM
from hertzforge.core.reference_matrix import RecordMatrix
from hertzforge.core.table_coordinates import (
    CONDITION_LIMIT,
    GEOMETRY_FILE,
    MOTIONS,
    RigidGeometry,
    Sensor,
    derive_table_reference,
    derive_transformed_reference,
    fit_quality,
    fit_rigid,
    motion_states,
    point_change,
    to_motions,
)
from hertzforge.io import reference_convert

F = np.arange(0.0, 205.0, 5.0)
SAME = {'exponent': 7.0, 'service_seconds': 60.0, 'test_seconds': 60.0, 'margin_db': 0.0}
CORNERS = [(0.0, 0.0, 0.0), (0.4, 0.0, 0.0), (0.4, 0.3, 0.02), (0.0, 0.3, 0.0)]


def _plate(point=(0.2, 0.15, 0.0), unit='g', keep=None):
    """Four triaxial gauges, the geometry of the controller's own tests."""
    sensors = [Sensor(f'{k + 1}{"XYZ"[a]}+', p, tuple(np.eye(3)[a]))
               for k, p in enumerate(CORNERS) for a in range(3)]
    if keep is not None:
        sensors = [s for s in sensors if s.label in keep]
    return RigidGeometry(tuple(sensors), point, unit, 'm')


def _motions(seed=0):
    """Six correlated motions, complex cross terms, rotations large enough
    to matter at the corners."""
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(F.size, 6, 9)) + 1j * rng.normal(size=(F.size, 6, 9))
    x *= np.array([1.0, 0.5, 2.0, 4.0, 6.0, 3.0])[None, :, None]
    return np.einsum('kia,kja->kij', np.conj(x), x)


def _record(g6, geometry, extra=None, **more):
    a = geometry.kinematic_matrix()
    g = a @ g6 @ a.T
    if extra is not None:
        g = g + extra
    more.setdefault('averages', 1e6)
    return RecordMatrix(F, g, tuple(s.label for s in geometry.sensors), weight=1.0,
                        unit=geometry.sensor_unit, **more)


def _bent(geometry, gauge, level):
    """An independent motion of one gauge above 100 Hz: a panel that bends."""
    extra = np.zeros((F.size, len(geometry.sensors), len(geometry.sensors)))
    k = [s.label for s in geometry.sensors].index(gauge)
    extra[F > 100.0, k, k] = level
    return extra


def test_the_kinematic_row_is_the_controllers():
    """The case its own tests pin: r = (0, 2, 3) and n = (0, 0, 1), given
    twice as long, make (2, 0, 0) of r x n."""
    g = RigidGeometry((Sensor('s', (1, 2, 3), (0, 0, 2)),), (1, 0, 0), 'g', 'm')
    assert g.kinematic_matrix().tolist() == [[0, 0, 1, 2, 0, 0]]
    assert MOTIONS == ('X', 'Y', 'Z', 'RX', 'RY', 'RZ')
    assert _plate().units() == ('g', 'g', 'g', 'g/m', 'g/m', 'g/m')


def test_a_sensor_reads_the_acceleration_of_its_point():
    """Against rigid-body kinematics written out: a_p = a_o + alpha x r."""
    geometry = _plate()
    a0, alpha = np.array([1.0, -2.0, 0.5]), np.array([3.0, -1.5, 0.25])
    for row, s in zip(geometry.kinematic_matrix(), geometry.sensors):
        r = np.array(s.position) - np.array(geometry.reference_point)
        want = np.dot(s.direction, a0 + np.cross(alpha, r))
        assert row @ np.concatenate([a0, alpha]) == pytest.approx(want)


def test_six_known_motions_are_recovered_from_a_rigid_body():
    g6, geometry = _motions(), _plate()
    fit = fit_rigid(geometry)
    assert fit.rank == 6 and fit.resolved == MOTIONS and np.isfinite(fit.condition)
    assert np.allclose(fit.transformation @ fit.kinematic, np.eye(6), atol=1e-12)
    record = _record(g6, geometry)
    assert np.allclose(to_motions(record, fit).matrix, g6, rtol=1e-9, atol=1e-9)
    made = derive_table_reference([record], geometry, motion_states('6dof'),
                                  rigid_share=0.9, **SAME)
    assert np.allclose(made.reference.matrix, g6[1:], rtol=1e-9, atol=1e-9)
    assert made.reference.transform.rows == MOTIONS and made.findings == ()
    assert made.quality[0].band(0.9) == (5.0, 200.0)
    assert np.allclose(made.quality[0].explained, 1.0)


def test_a_gauge_on_a_part_that_bends_is_named_and_the_band_stops_there():
    geometry = _plate()
    record = _record(_motions(), geometry, _bent(geometry, '3Z+', 200.0), label='run 1')
    made = derive_table_reference([record], geometry, motion_states('6dof'),
                                  rigid_share=0.9, **SAME)
    quality = made.quality[0]
    assert quality.flagged[0] == '3Z+'
    assert quality.band(0.9) == (5.0, 100.0)
    k = quality.gauges.index('3Z+')
    above = quality.frequencies > 100.0
    # an independent level e at one gauge stands at P_ii e in its
    # standardized residual, against the gauges' mean
    pii = made.fit.projector[k, k]
    mean = np.real(np.einsum('kii->k', record.matrix))[1:] / 12
    assert np.allclose(quality.relative[above, k], pii * 200.0 / mean[above])
    assert np.all(np.argmax(quality.relative[above], axis=1) == k)
    # what the fit leaves of the gauge itself: P_ii^2 e of its own level
    own = np.real(record.matrix[1:, k, k])
    assert np.allclose(quality.explained[above, k], 1 - pii ** 2 * 200.0 / own[above])
    (finding,) = made.findings
    assert set(finding) == {'kind', 'where', 'size', 'effect', 'sheet', 'default_action',
                            'actions', 'person_only'}
    assert finding['where']['gauge'] == '3Z+' and finding['where']['bands'] == [(105.0, 200.0)]
    assert finding['size']['band_held'] == (5.0, 100.0)
    assert finding['default_action'] == 'limit_fit_band'
    # the fit holds to a share only where it explains that share overall
    assert (quality.explained_total[quality.holds(0.9)] >= 0.9).all()


def test_three_translations_are_not_contaminated_by_rotations_left_free():
    g6 = _motions(1)
    # gauges to one side, so a rotation does not average out
    geometry = _plate(point=(0.0, 0.0, 0.0))
    record = _record(g6, geometry)
    made = derive_table_reference([record], geometry, motion_states('3dof'),
                                  rigid_share=0.9, **SAME)
    assert made.reference.channels == ('X', 'Y', 'Z')
    assert np.allclose(made.reference.matrix, g6[1:, :3, :3], rtol=1e-9, atol=1e-9)
    t = made.reference.transform.matrix
    assert t.shape == (3, 12) and np.linalg.matrix_rank(t) == 3
    # a fit of the three translations alone reads the rotations as motion
    alone = np.linalg.pinv(geometry.kinematic_matrix()[:, :3])
    wrong = np.real(np.einsum('kii->ki', alone @ record.matrix @ alone.T))[1:]
    assert (wrong[:, 2] / np.real(g6[1:, 2, 2])).max() > 1.2
    # and the free rotations are reported, not dropped unsaid
    assert set(made.free) == {'RX', 'RY', 'RZ'}
    assert np.allclose(made.free['RY'], np.real(g6[1:, 4, 4]))


def test_fewer_sensors_report_what_they_resolve():
    five = _plate(keep={'1X+', '1Y+', '1Z+', '2Z+', '3Z+'})
    fit = fit_rigid(five)
    assert fit.rank == 5 and 'rank 5' in fit.describe()
    # three heights out of line give Z, RX and RY; the X and Y at the
    # origin corner see RZ too
    assert fit.resolved == ('Z', 'RX', 'RY')
    with pytest.raises(ValueError, match='do not resolve X, Y'):
        derive_table_reference([_record(_motions(), five)], five, motion_states('3dof'),
                               rigid_share=0.9, **SAME)
    g6 = _motions()
    made = derive_table_reference(
        [_record(g6, five)], five, motion_states('3dof', X='free', Y='free'),
        rigid_share=0.9, **SAME)
    assert np.allclose(made.reference.matrix[:, 0, 0], g6[1:, 2, 2])
    kinds = {f['kind']: f for f in made.findings}
    assert kinds['motions_unresolved']['where'] == {'motions': ['X', 'Y', 'RZ']}
    assert set(made.free) == {'RX', 'RY'}
    # at the corner itself all of X and Y are read by its own gauges
    assert fit_rigid(_plate(point=CORNERS[0], keep={'1X+', '1Y+', '1Z+', '2Z+', '3Z+'})
                     ).resolved == ('X', 'Y', 'Z', 'RX', 'RY')


def test_resolved_motions_do_not_depend_on_the_length_unit():
    metres = _plate()
    mm = RigidGeometry(
        tuple(Sensor(s.label, tuple(1000 * v for v in s.position), s.direction)
              for s in metres.sensors), tuple(1000 * v for v in metres.reference_point),
        'g', 'mm')
    assert fit_rigid(mm).resolved == fit_rigid(metres).resolved == MOTIONS
    assert np.allclose(fit_rigid(mm).rows(MOTIONS, 'rad/s**2'),
                       fit_rigid(metres).rows(MOTIONS, 'rad/s**2'), atol=1e-9)


def test_six_sensors_cannot_check_themselves_and_that_is_said():
    six = _plate(keep={'1X+', '1Y+', '1Z+', '2Y+', '2Z+', '3Z+'})
    assert fit_rigid(six).rank == 6
    quality = fit_quality(_record(_motions(), six), fit_rigid(six))
    assert not quality.checkable.any() and quality.band(0.9) is None
    assert quality.finding(0.9)['kind'] == 'rigid_fit_unchecked'


def test_a_limited_motion_is_beside_the_reference_with_its_ceiling():
    g6, geometry = _motions(2), _plate()
    records = [_record(g6, geometry), _record(2 * g6, geometry)]
    states = motion_states('3dof', RX='limited', RY='limited')
    made = derive_table_reference(records, geometry, states, rigid_share=0.9,
                                  ceilings={'RX': 7.0}, **{**SAME, 'margin_db': 1.0})
    assert made.reference.channels == ('X', 'Y', 'Z')
    assert np.allclose(made.ceilings['RX'], 7.0) and made.ceilings['RX'].size == 40
    # not named: the method's own level, 1 dB over the average of 1.5
    assert np.allclose(made.ceilings['RY'], 1.5 * 10 ** 0.1 * np.real(g6[1:, 4, 4]))
    assert set(made.free) == {'RZ'}
    with pytest.raises(ValueError, match='RZ, which is not limited'):
        derive_table_reference(records, geometry, states, rigid_share=0.9,
                               ceilings={'RZ': 1.0}, **SAME)


def test_states_are_all_said():
    assert motion_states('3dof')['RX'] == 'free'
    with pytest.raises(ValueError, match='Y, Z, RX, RY, RZ has no state'):
        motion_states(X='specified')
    with pytest.raises(ValueError, match='a motion is specified, limited, free'):
        motion_states('6dof', X='off')
    with pytest.raises(ValueError, match='no motion is specified'):
        derive_table_reference([], _plate(), dict.fromkeys(MOTIONS, 'free'), rigid_share=0.9)


def test_rotations_in_angular_acceleration_travel_with_their_transformation():
    g6, geometry = _motions(3), _plate()
    record = _record(g6, geometry)
    made = derive_table_reference([record], geometry, motion_states('6dof'), rigid_share=0.9,
                                  rotations='rad/s**2', **SAME)
    # g/m is 9.80665 (m/s^2)/m, which is rad/s^2
    assert np.allclose(made.reference.matrix[:, 4, 4], g6[1:, 4, 4] * 9.80665 ** 2)
    assert np.allclose(made.reference.matrix[:, 0, 4], g6[1:, 0, 4] * 9.80665)
    assert made.units['RY'] == 'rad/s**2' and made.units['Y'] == 'g'
    t = made.reference.transform.matrix
    assert np.allclose(t @ record.matrix[1:] @ t.T, made.reference.matrix)
    # the specification is in SI either way
    plain = derive_table_reference([record], geometry, motion_states('6dof'),
                                   rigid_share=0.9, **SAME)
    a, b = made.reference.to_specification(), plain.reference.to_specification()
    assert np.allclose(a.ordinate, b.ordinate)
    assert a.ordinate_dim == b.ordinate_dim
    assert a.ordinate_dim[-1] == 'angular_acceleration**2/frequency'
    with pytest.raises(ValueError, match='angular accelerations only'):
        _plate(unit='').rotation_scale('rad/s**2')


@pytest.mark.parametrize('rotations', ['sensor', 'rad/s**2'])
def test_moving_the_point_is_what_the_sensors_give_there_and_comes_back(rotations):
    geometry, there = _plate(), (0.5, -0.2, 0.3)
    record = _record(_motions(4), geometry)
    settings = dict(rigid_share=0.9, rotations=rotations, **SAME)
    made = derive_table_reference([record], geometry, motion_states('6dof'), **settings)
    moved = made.moved(there)
    direct = derive_table_reference([record], _plate(point=there), motion_states('6dof'),
                                    **settings)
    scale = np.abs(direct.reference.matrix).max()
    assert np.allclose(moved.reference.matrix, direct.reference.matrix, atol=1e-10 * scale)
    m = point_change(geometry.reference_point, there, geometry.rotation_scale(rotations))
    assert np.allclose(m @ made.reference.transform.matrix, moved.reference.transform.matrix)
    back = moved.moved(geometry.reference_point)
    assert np.allclose(back.reference.matrix, made.reference.matrix, atol=1e-10 * scale)
    assert not np.allclose(moved.reference.matrix, made.reference.matrix, rtol=0.01)
    three = derive_table_reference([record], geometry, motion_states('3dof'), **settings)
    with pytest.raises(ValueError, match='needs all six motions'):
        three.moved(there)


def test_both_methods_run_on_the_motions():
    g6, geometry = _motions(5), _plate()
    records = [_record(s * g6, geometry) for s in (1.0, 2.0, 4.0)]
    made = derive_table_reference(records, geometry, motion_states('6dof'), rigid_share=0.9,
                                  method='limit_rebuild', statistic='envelope')
    assert made.reference.proposed
    assert np.allclose(made.reference.matrix, 4 * g6[1:], rtol=1e-9, atol=1e-8)
    by_motion = derive_table_reference(
        records, geometry, motion_states('3dof', RX='limited'), rigid_share=0.9,
        **{**SAME, 'service_seconds': 120.0,
           'exponent': {'X': 7.0, 'Y': 7.0, 'Z': 5.0, 'RX': 5.0}})
    assert by_motion.reference.levels[2]['exponent'] == 5.0
    assert np.allclose(by_motion.ceilings['RX'],
                       7 / 3 * 2 ** (2 / 5) * np.real(g6[1:, 3, 3]))
    with pytest.raises(TypeError, match='exponent'):
        derive_table_reference(records, geometry, motion_states('3dof'), rigid_share=0.9,
                               service_seconds=1.0, test_seconds=1.0, margin_db=0.0)


def test_the_damage_weighted_sum_runs_on_the_motions_and_on_a_ceiling():
    g6, geometry = _motions(5), _plate()
    records = [_record(s * g6, geometry) for s in (1.0, 4.0)]
    rule = {**SAME, 'service_seconds': 120.0, 'accept_above_cap': 'to see it unheld'}
    made = derive_table_reference(records, geometry, motion_states('3dof', RX='limited'),
                                  rigid_share=0.9, method='damage_weighted', **rule)
    # each record stands for the test's own time, so each factor is one
    assert np.allclose(made.reference.matrix, 5 * g6[1:, :3, :3], rtol=1e-9, atol=1e-8)
    assert np.allclose(made.ceilings['RX'], 5 * np.real(g6[1:, 3, 3]))
    assert 'not the procedure' in made.reference.standing
    with pytest.raises(TypeError, match='exponent'):
        derive_table_reference(records, geometry, motion_states('3dof'), rigid_share=0.9,
                               method='damage_weighted', service_seconds=1.0, test_seconds=1.0,
                               margin_db=0.0)


def test_a_callers_own_complex_transformation_against_transformed_signals():
    """The matrix of y = T x from the signals themselves, which a real T
    could not tell from its conjugate."""
    rng = np.random.default_rng(6)
    x = rng.normal(size=(F.size, 3, 50)) + 1j * rng.normal(size=(F.size, 3, 50))
    t = np.array([[0.5, 0.5, 0.0], [1.0, -1.0j, 0.3]])
    y = np.einsum('ij,kja->kia', t, x)
    record = RecordMatrix(F, np.einsum('kia,kja->kij', np.conj(x), x),
                          ('1X+', '2X+', '3X+'), 1e6, 1.0, 'g')
    made = derive_transformed_reference([record], t, ['mean', 'difference'], 'g', **SAME)
    assert np.allclose(made.matrix, np.einsum('kia,kja->kij', np.conj(y), y)[1:])
    ref = made.to_native(df_hz=5.0, lines=41)
    # the file's own rule, G_v = T G T^H with G = E[X X^H]
    physical = np.einsum('kia,kja->kij', x, np.conj(x))[1:]
    tr = ref.response_transformation.matrix[0]
    assert np.allclose(tr @ physical @ tr.conj().T, ref.sdm[1:])
    with pytest.raises(ValueError, match='rank 1 and 2 rows'):
        derive_transformed_reference([record], [[1, 1, 0], [2, 2, 0]], ['a', 'b'], 'g', **SAME)


def test_the_written_folder_reads_back_with_its_transformation_and_sensors(tmp_path):
    geometry = _plate()
    record = _record(_motions(7), geometry, label='run 1', source=SIM)
    made = derive_table_reference([record], geometry, motion_states('3dof', RZ='limited'),
                                  rigid_share=0.9, **SAME)
    digest = made.write(tmp_path / 'ref', df_hz=5.0, lines=64, created_unix_secs=1)
    ref = reference_convert.read(tmp_path / 'ref')
    assert ref.labels == ['X', 'Y', 'Z'] and ref.band == (1, 41) and ref.unit == 'g'
    t = ref.response_transformation
    assert t.matrix.shape == (1, 3, 12) and t.col_labels[0] == '1X+'
    assert np.allclose(t.matrix[0] @ np.conj(record.matrix[1:]) @ t.matrix[0].T, ref.sdm[1:41])
    said = ref.provenance['assumptions']
    assert any('rotations in g/m' in a for a in said)
    assert any(a.startswith('sensor 3Z+ at (0.4, 0.3, 0.02) m') for a in said)
    assert 'limited, not in the reference: RZ' in said
    assert ref.provenance['source'].startswith('SIMULATED')
    beside = json.loads((tmp_path / 'ref' / GEOMETRY_FILE).read_text())
    assert beside['content_hash'] == digest and beside['source'] == SIM
    assert len(beside['sensors']) == 12 and len(beside['ceilings_psd']['RZ']) == 40


def test_records_that_do_not_match_the_geometry_are_refused():
    geometry = _plate()
    record = _record(_motions(), geometry)
    with pytest.raises(ValueError, match='in one order'):
        to_motions(record, fit_rigid(_plate(keep={'1X+'})))
    with pytest.raises(ValueError, match='its sensors read m/s'):
        to_motions(record, fit_rigid(_plate(unit='m/s**2')))
    with pytest.raises(ValueError, match='direction must not be zero'):
        Sensor('s', (0, 0, 0), (0, 0, 0))


# ---- layouts that resolve a motion badly ------------------------------------------

def _line(e, point=(1.5, 0.0, 0.0)):
    """Four triaxial gauges nearly on a line, `e` meters off it."""
    places = [(0, 0, 0), (1, e, 0), (2, 0, e), (3, e, e)]
    return RigidGeometry(tuple(Sensor(f'{k + 1}{"XYZ"[a]}+', p, tuple(np.eye(3)[a]))
                               for k, p in enumerate(places) for a in range(3)),
                         point, 'g', 'm')


@pytest.mark.parametrize('e', [0.01, 0.001, 0.0001])
def test_a_layout_near_a_line_does_not_resolve_the_roll_about_it(e):
    """Unit motions and gauge noise of 0.001 of them: the roll about the
    line reads 7 to 47 dB high, with a kinematic matrix of rank six."""
    geometry = _line(e)
    noise = 1e-3 * np.eye(12)
    record = _record(np.tile(np.eye(6, dtype=complex), (F.size, 1, 1)), geometry, noise)
    asked = dict(rigid_share=0.9, **SAME)
    with pytest.raises(ValueError, match='do not resolve RX well enough'):
        derive_table_reference([record], geometry, motion_states('6dof'), **asked)
    made = derive_table_reference([record], geometry, motion_states('6dof'),
                                  accept_poorly_resolved=['RX'], **asked)
    level = 10 * np.log10(made.reference.autospectra)
    assert level[:, 3].min() > 7.0 and np.delete(level, 3, axis=1).max() < 0.05
    (finding,) = made.findings
    assert finding['kind'] == 'motions_poorly_resolved'
    assert finding['where'] == {'motions': ['RX'], 'accepted': ['RX']}
    assert finding['size']['condition'] > 100 and finding['size']['limit'] == CONDITION_LIMIT
    # the noise it adds is the gain squared times its density
    raised = np.real(np.diag(made.fit.transformation @ noise @ made.fit.transformation.T))[3]
    assert np.allclose(made.reference.autospectra[:, 3], 1 + raised)
    # left free it is reported and does not stop the others
    free = derive_table_reference([record], geometry, motion_states('6dof', RX='free'), **asked)
    assert free.findings[0]['where'] == {'motions': ['RX'], 'accepted': []}
    assert any(a.startswith('motions_poorly_resolved') for a in free.assumptions())
    # the limit is the caller's
    derive_table_reference([record], geometry, motion_states('6dof'), condition_limit=1e9,
                           **asked)
    with pytest.raises(ValueError, match="'roll' is not a motion"):
        derive_table_reference([record], geometry, motion_states('6dof'),
                               accept_poorly_resolved=['roll'], **asked)


def test_the_condition_judged_is_the_layouts_and_not_the_units_or_the_points():
    metres, far = _plate(), _plate(point=(3.0, -2.0, 5.0))
    mm = RigidGeometry(
        tuple(Sensor(s.label, tuple(1000 * v for v in s.position), s.direction)
              for s in metres.sensors), tuple(1000 * v for v in metres.reference_point),
        'g', 'mm')
    want = fit_rigid(metres).scaled_condition
    assert want < 5
    for other in (mm, far):
        assert fit_rigid(other).scaled_condition == pytest.approx(want)
        assert fit_rigid(other).poorly_resolved() == ()
    assert fit_rigid(mm).condition > 100 * want
    # off the line, the roll it cannot see is in the translations as well
    assert fit_rigid(_line(0.001)).poorly_resolved() == ('RX',)
    assert fit_rigid(_line(0.001, point=(1.5, 0.0, 1.0))).poorly_resolved() == ('Y', 'RX')


def _corners(away, spread=0.1):
    """Four triaxial gauges at the corners of a small square, one off its
    plane, and a reference point `away` meters over it."""
    places = [(spread, spread, 0), (-spread, spread, 0), (-spread, -spread, 0),
              (spread, -spread, spread / 2)]
    return RigidGeometry(tuple(Sensor(f'{k + 1}{"XYZ"[a]}+', p, tuple(np.eye(3)[a]))
                               for k, p in enumerate(places) for a in range(3)),
                         (0.0, 0.0, away), 'g', 'm')


def test_a_reference_point_far_from_a_sound_layout_is_found():
    """The condition number and the relative gain are the same at any
    distance, and the noise read at the point rises with it: a translation as
    large as the gauges' own reads over 2 dB high at 5 m from a 0.2 m layout."""
    near, far = fit_rigid(_corners(0.5)), fit_rigid(_corners(5.0))
    assert far.scaled_condition == pytest.approx(near.scaled_condition) and far.scaled_condition < 2
    assert max(far.noise_gain.values()) < 1.0
    noise = 1e-3 * (far.transformation @ far.transformation.T)
    assert 10 * np.log10(1 + noise[0, 0]) > 2.0
    assert far.noise_raised['X'] == pytest.approx(np.sqrt(noise[0, 0] / 1e-3))
    assert near.far_off() == ()
    assert far.poorly_resolved() == () and far.far_off() == ('X', 'Y')
    # the unit of length has no part in it
    mm = RigidGeometry(tuple(Sensor(s.label, tuple(1000 * v for v in s.position), s.direction)
                             for s in _corners(5.0).sensors), (0.0, 0.0, 5000.0), 'g', 'mm')
    assert fit_rigid(mm).noise_raised == pytest.approx(far.noise_raised)


def test_a_translation_specified_at_a_far_point_is_a_finding_to_look_at():
    record = _record(np.tile(np.eye(6, dtype=complex), (F.size, 1, 1)), _corners(5.0),
                     1e-3 * np.eye(12))

    def found(away, **states):
        made = derive_table_reference([record], _corners(away), motion_states('6dof', **states),
                                      rigid_share=0.5, **SAME)
        return [each for each in made.findings if each['kind'] == 'motions_poorly_resolved']

    (finding,) = found(5.0)
    assert finding['where'] == {'motions': ['X', 'Y'], 'accepted': []}
    assert not finding['person_only']
    assert finding['effect'].startswith('the reference point is 4.99 m from the middle of gauges '
                                        'that spread 0.143 m about it')
    assert found(0.5) == found(5.0, X='free', Y='free') == []


def test_every_motion_is_recovered_within_1_db_under_the_condition_limit():
    """The experiment the limit was chosen by, at a smaller size: gauges at
    random in a box squashed toward a plane or a line, six independent
    motions at their centroid (rotations times the rms radius) of unit
    density, and noise of 0.001 of it at every gauge. The levels are
    expected values. In 20000 layouts the lowest condition number with an
    error over 1 dB was 28; over the limit, the motions not named were off
    by no more than a few tenths."""
    rng = np.random.default_rng(16)
    under = over = 0
    for _ in range(600):
        squash = 10 ** rng.uniform(-3, 0, 3)
        squash[rng.integers(3)] = 1.0
        places = rng.uniform(-0.5, 0.5, (rng.integers(3, 7), 3)) * squash
        geometry = RigidGeometry(
            tuple(Sensor(f'{k}{a}', tuple(p), tuple(np.eye(3)[a]))
                  for k, p in enumerate(places) for a in range(3)),
            tuple(rng.uniform(-1, 1, 3)), 'g', 'm')
        fit = fit_rigid(geometry)
        assert fit.resolved == MOTIONS
        center = places.mean(axis=0)
        radius = np.sqrt(((places - center) ** 2).sum(axis=1).mean())
        move = point_change(center, geometry.reference_point)
        truth = move @ np.diag([1.0] * 3 + [radius ** -2] * 3) @ move.T
        noisy = truth + 1e-3 * fit.transformation @ fit.transformation.T
        error = 10 * np.log10(np.diag(noisy) / np.diag(truth))
        poor = [m in fit.poorly_resolved() for m in MOTIONS]
        if fit.scaled_condition <= CONDITION_LIMIT:
            under += 1
            assert error.max() < 1.0 and not any(poor)
        else:
            over += 1
            assert error[~np.array(poor)].max() < 1.0
    assert under > 100 and over > 100


# ---- gauges no other gauge checks ---------------------------------------------------

def _seven():
    """Seven single gauges of rank six: three at the origin, two at (1, 0,
    0), and a Z at (0, 1, 0) and at (1, 1, 0). Only the four Z gauges check
    one another."""
    made = [('1X+', (0, 0, 0), 0), ('1Y+', (0, 0, 0), 1), ('1Z+', (0, 0, 0), 2),
            ('2Y+', (1, 0, 0), 1), ('2Z+', (1, 0, 0), 2), ('3Z+', (0, 1, 0), 2),
            ('4Z+', (1, 1, 0), 2)]
    return RigidGeometry(tuple(Sensor(n, p, tuple(np.eye(3)[a])) for n, p, a in made),
                         (0, 0, 0), 'g', 'm')


def test_every_gauge_that_cannot_be_checked_is_a_finding_with_its_motions():
    geometry, g6 = _seven(), _motions()
    extra = np.zeros((F.size, 7, 7))
    extra[:, 1, 1] = extra[:, 3, 3] = 1000.0           # both Y gauges are wrong
    made = derive_table_reference([_record(g6, geometry, extra)], geometry,
                                  motion_states('6dof'), rigid_share=0.9, **SAME)
    # nothing in the residual can show it
    assert made.quality[0].holds(0.9).all()
    assert np.median(made.reference.autospectra[:, 1] / np.real(g6[1:, 1, 1])) > 10
    found = {f['where']['gauge']: f for f in made.findings}
    assert set(found) == {'1X+', '1Y+', '2Y+'}
    assert all(f['kind'] == 'gauge_unchecked' and f['person_only'] for f in found.values())
    assert found['1Y+']['where']['motions'] == ['Y', 'RZ']
    assert found['1X+']['where']['motions'] == ['X']
    assert made.unchecked_motions == {'X': ('1X+',), 'Y': ('1Y+',), 'RZ': ('1Y+', '2Y+')}
    assert any('Y rests on 1Y+' in a for a in made.assumptions())
    assert made.as_dict()['unchecked_motions']['RZ'] == ['1Y+', '2Y+']
    json.dumps(made.as_dict())
    # moved, Z still rests on the gauges that check one another; X and Y both
    # take the rotation about Z
    there = made.moved((0.5, 0.5, 0.0))
    assert set(there.unchecked_motions) == {'X', 'Y', 'RZ'}
    assert there.unchecked_motions['X'] == ('1X+', '1Y+', '2Y+')


def test_the_gauges_that_can_be_checked_still_are():
    geometry = _seven()
    extra = np.zeros((F.size, 7, 7))
    extra[:, 5, 5] = 1000.0
    made = derive_table_reference([_record(_motions(), geometry, extra)], geometry,
                                  motion_states('6dof'), rigid_share=0.9, **SAME)
    assert not made.quality[0].holds(0.9).any()
    assert [f['kind'] for f in made.findings] == ['rigid_fit'] + ['gauge_unchecked'] * 3


def test_a_gauge_the_others_hardly_check_counts_as_unchecked():
    """A third Y gauge 0.1 m from the one at the origin checks that one, and
    hardly the one 1 m away, which alone gives the rotation: a departure of
    that gauge as large as the gauges' mean level shows at P_ii, 0.005, of
    it, and turns the fit instead."""
    geometry = _seven()
    lever = replace(geometry, sensors=(*geometry.sensors,
                                       Sensor('9Y+', (-0.1, 0, 0), (0, 1, 0))))
    fit = fit_rigid(lever)
    pii = np.diag(fit.projector)
    named = fit.unchecked(0.9)
    assert 0 < pii[3] < 0.1 and set(named) == {'1X+', '2Y+'}
    assert named['2Y+'] == pytest.approx(pii[3]) and '2Y+' not in fit.unchecked(0.999)
    made = derive_table_reference([_record(_motions(), lever)], lever, motion_states('6dof'),
                                  rigid_share=0.9, **SAME)
    (hardly,) = [f for f in made.findings if f['where']['gauge'] == '2Y+']
    assert hardly['size'] == {'redundancy': pytest.approx(pii[3]), 'needed': pytest.approx(0.1)}


def test_six_sensors_say_that_every_motion_is_unchecked():
    six = _plate(keep={'1X+', '1Y+', '1Z+', '2Y+', '2Z+', '3Z+'})
    made = derive_table_reference([_record(_motions(), six)], six, motion_states('6dof'),
                                  rigid_share=0.9, **SAME)
    assert [f['kind'] for f in made.findings] == ['rigid_fit_unchecked']
    assert set(made.unchecked_motions) == set(MOTIONS)


# ---- what a result says of itself ----------------------------------------------------

def test_a_moved_reference_says_where_its_cross_terms_were_set():
    """Cross terms kept from 20 to 40 Hz alone at the first point: at the
    second the translations hold the rotations, and every line has them."""
    geometry = _plate()
    made = derive_table_reference([_record(_motions(), geometry)], geometry,
                                  motion_states('6dof'), rigid_share=0.9,
                                  cross_bands=[(20.0, 40.0)], **SAME)
    assert made.reference.cross_terms.endswith('none outside') and made.reference.zeroed
    line = made.reference.frequencies == 100.0
    assert np.count_nonzero(made.reference.matrix[line]) == 6
    moved = made.moved((1.0, 2.0, 3.0))
    assert np.count_nonzero(moved.reference.matrix[line]) > 6
    said = moved.reference.cross_terms
    assert not said.endswith('none outside')
    assert 'as set with the motions at (0.2, 0.15, 0) m' in said and 'every line' in said
    assert moved.reference.zeroed == ()
    # a second move still names the point the reference was derived at
    twice = moved.moved((0.0, 0.0, 0.0))
    assert twice.reference.cross_terms == said
    assert twice.derived_at == moved.derived_at == geometry.reference_point
    notes = [n for n in twice.reference.notes if 'were set with the motions at' in n]
    assert len(notes) == 1 and '(0.2, 0.15, 0) m' in notes[0]


def test_a_ceiling_held_to_the_cap_says_so():
    geometry = _plate()
    asked = {**SAME, 'margin_db': 6.0}
    made = derive_table_reference([_record(_motions(), geometry)], geometry,
                                  motion_states('3dof', RX='limited'), rigid_share=0.9, **asked)
    record = np.real(_motions()[1:, 3, 3])
    assert np.allclose(made.ceilings['RX'], record * 10 ** 0.3)
    held = [n for n in made.reference.notes if 'RX was held to 3 dB' in n]
    assert len(held) == 1 and held[0].startswith('ceiling: ')
    # what is said of the whole reference is not said twice
    assert sum('margin is above' in n for n in made.reference.notes) == 1
    # a ceiling the caller gave was held to nothing
    given = derive_table_reference([_record(_motions(), geometry)], geometry,
                                   motion_states('3dof', RX='limited'), rigid_share=0.9,
                                   ceilings={'RX': 1.0}, **asked)
    assert not any('RX' in n for n in given.reference.notes)
