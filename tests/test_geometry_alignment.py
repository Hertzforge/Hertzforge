"""A layout read from motion set at the size and in the frame of a known
geometry (`core.geometry_alignment`). The layouts here are made from the
truth by a move and errors drawn at random, so no signal is in them."""

import dataclasses
import itertools

import numpy as np
import pytest
from scipy.spatial.transform import Rotation
from test_motion_geometry import FLAT, FRAMES, Layout

from hertzforge import Geometry, Project
from hertzforge.core import geometry_alignment as ga
from hertzforge.core import motion_geometry as mg

FOUR = (10, 20, 30, 40)
#: how far off the data places a sensor here, root mean square, meters
ERROR = 0.001


def found(layout, seed=0, *, error=ERROR, tilt=0.0, mirrored=False, reverse=False, clear=True,
          relied=True, sized=False, stretch=None):
    """`layout` as Infer Geometry would give it: the truth moved by a turn, a size and a shift
    of its own, each position off by `error` and each frame turned by about `tilt` degrees."""
    rng = np.random.default_rng(seed)
    turn = Rotation.random(random_state=rng).as_matrix()
    size = 1.0 if sized else 2.5
    shift = rng.normal(size=3)
    sensors = {}
    for node in layout.nodes:
        axes = layout.kinds[node]
        # three standard errors is where the data is taken to say otherwise, so none is drawn
        # near there
        off = np.clip(rng.normal(size=3), -1.5, 1.5) * error / np.sqrt(3)
        position = layout.position[node] + off
        if stretch is not None:
            position = position * stretch
        frame = (Rotation.from_rotvec(np.radians(tilt) * rng.normal(size=3)).as_matrix()
                 @ layout.frame[node].T).T
        if len(axes) == 1:
            position = position + 0.07 * frame['XYZ'.index(axes)]
        if reverse:
            frame = frame * np.array([[-1.0 if axis in axes else 1.0] for axis in 'XYZ'])
        sensors[str(node)] = {
            'axes': axes, 'reversed': '', 'frame': (frame @ turn.T).tolist(),
            'xyz': ((-1.0 if mirrored else 1.0) * size * turn @ position + shift).tolist(),
            'error': size * error if relied else None, 'misfit': 0.0}
    made = layout.geometry()
    made.length_unit = 'm' if sized else None
    made.inferred = {'sensors': sensors, 'sized': sized, 'image_open': True,
                     'sense_open': not any(len(axes) == 3 for axes in layout.kinds.values()),
                     'clear': clear, 'relied': relied}
    return made


def off(layout, aligned, nodes=None):
    """How far each sensor of two axes or more is from the truth, by node."""
    return {one.node: float(np.linalg.norm(one.position - layout.position[one.node]))
            for one in aligned.sensors
            if not one.slides and (nodes is None or one.node in nodes)}


def worst_angle(layout, aligned):
    return max(float(np.degrees(np.arccos(np.clip(
        one.reads_along(axis) @ layout.frame[one.node][axis], -1.0, 1.0))))
        for one in aligned.sensors for axis in one.axes)


def places(layout, nodes):
    """The nodes at their positions, measured along the global axes."""
    return Geometry(node_id=list(nodes), length_unit='m',
                    node_xyz=[layout.position[node] for node in nodes])


@pytest.fixture
def layout():
    return Layout()


# ---- the move ---------------------------------------------------------------------------------


@pytest.mark.parametrize('mirrored', [False, True])
@pytest.mark.parametrize('directions', [False, True])
def test_four_known_nodes_give_the_size_the_frame_and_the_image(layout, mirrored, directions):
    known = layout.geometry(FOUR) if directions else places(layout, FOUR)
    aligned = ga.align(found(layout, mirrored=mirrored), known)
    assert aligned.used == FOUR and aligned.left_out == () and not aligned.image_open
    assert abs(aligned.scale) == pytest.approx(1 / 2.5, rel=0.01)
    assert (aligned.scale < 0) is mirrored and aligned.length_unit == 'm'
    assert max(off(layout, aligned).values()) < 5 * ERROR
    assert worst_angle(layout, aligned) < 0.6
    assert aligned.turned_by == (12 if directions else 0)


def test_a_known_position_that_is_wrong_is_named_and_moves_no_other_sensor(layout):
    """Node 10 typed 5 cm off among six. Its sensor and every other are where they are with
    node 10 not known at all, to the last digit."""
    six = (*FOUR, 50, 60)
    known = places(layout, six)
    known.node_xyz[0] += [0.05, 0.0, 0.0]
    wrong = ga.align(found(layout), known)
    assert wrong.left_out == (10,) and wrong.used == six[1:]
    assert wrong.gap[10] == pytest.approx(0.05, abs=5 * ERROR)
    assert any(note.startswith('10: has no part in the move') for note in wrong.notes)
    without = ga.align(found(layout), places(layout, six[1:]))
    for one in without.sensors:
        np.testing.assert_allclose(wrong.sensor(one.node).position, one.position, atol=1e-12)
    assert max(off(layout, wrong).values()) < 5 * ERROR, 'the truth, not the typed position'


def test_the_others_are_placed_better_than_by_a_fit_to_every_known_node():
    """Four known nodes measured to 2 mm, one of them 5 cm off, over twenty layouts: the
    sensors that are not known are within millimeters, where one fit to all four puts them
    centimeters off. With none wrong, leaving out is no loss."""
    typical = {True: [], False: []}
    whole = []
    for seed in range(20):
        layout = Layout(seed=seed)
        rng = np.random.default_rng(100 + seed)
        for bad in (True, False):
            known = layout.geometry(FOUR)
            known.node_xyz += rng.normal(size=(4, 3)) * 0.002 / np.sqrt(3)
            if bad:
                away = rng.normal(size=3)
                known.node_xyz[0] += 0.05 * away / np.linalg.norm(away)
            aligned = ga.align(found(layout, seed), known)
            assert aligned.left_out == ((10,) if bad else ()), seed
            others = [node for node in layout.nodes if node not in FOUR]
            typical[bad].append(np.median(list(off(layout, aligned, others).values())))
            if bad:
                raw = found(layout, seed).inferred['sensors']
                there = np.array([raw[str(node)]['xyz'] for node in (*FOUR, 50, 60, 70, 80)])
                move = ga._fitted(there[:4], known.node_xyz, np.ones(4), 1.0, None, None, True)
                truth = np.array([layout.position[node] for node in (50, 60, 70, 80)])
                whole.append(np.median(np.linalg.norm(move.of(there[4:]) - truth, axis=1)))
    assert np.median(typical[False]) < 0.003 and np.median(typical[True]) < 0.004
    assert np.median(whole) > 0.010


def test_a_known_sensor_is_where_the_data_shows_it_and_else_at_its_known_position(layout):
    """Node 20 is known 6 mm off, inside the tolerance and six times what the data expects of
    itself, so the data's position is given. Node 30 is within that error and keeps its own."""
    known = layout.geometry((*FOUR, 50, 60))
    known.node_xyz[1] += [0.0, 0.006, 0.0]
    aligned = ga.align(found(layout), known)
    assert aligned.left_out == () and 20 not in aligned.at_known
    assert off(layout, aligned)[20] < 3 * ERROR < aligned.gap[20]
    assert 30 in aligned.at_known and aligned.sensor(30).error is None
    np.testing.assert_array_equal(aligned.sensor(30).position, known.node_xyz[2])
    assert aligned.sensor(20).error == pytest.approx(ERROR, rel=0.02), 'in the known unit'


def test_the_tolerance_says_how_far_apart_still_agrees(layout):
    known = places(layout, (*FOUR, 50, 60))
    known.node_xyz[0] += [0.03, 0.0, 0.0]
    assert ga.align(found(layout), known).left_out == (10,)
    assert ga.align(found(layout), known, tolerance=0.1).left_out == ()
    for tolerance in (0.0, 1.0, -0.1):
        with pytest.raises(ValueError, match='between 0 and 1'):
            ga.align(found(layout), known, tolerance=tolerance)


def test_a_span_keeps_the_layouts_size_and_says_what_the_known_nodes_make_it(layout):
    known = places(layout, FOUR)
    known.node_xyz *= 1.01
    aligned = ga.align(found(layout, sized=True), known)
    assert aligned.own_size and abs(aligned.scale) == 1.0
    assert aligned.size_ratio == pytest.approx(1.01, abs=0.01)
    bare = places(layout, FOUR)
    bare.length_unit = None
    with pytest.raises(ValueError, match='the other geometry has none: define its units'):
        ga.align(found(layout, sized=True), bare)


# ---- the directions ---------------------------------------------------------------------------


def test_known_directions_that_agree_help_the_turn_and_one_that_does_not_is_named(layout):
    known = layout.geometry(FOUR, frames={
        20: Rotation.from_euler('z', 90, degrees=True).as_matrix() @ layout.frame[20]})
    aligned = ga.align(found(layout), known)
    assert aligned.turned_by == 10 and worst_angle(layout, aligned) < 0.6
    assert aligned.off['20X+'] > 85.0 and aligned.off['10X+'] < 1.0
    assert '20X+ reads along 20Y+ of the geometry' in aligned.notes
    assert 'X reads along Y+' in aligned.sensor(20).note
    # the sensor keeps the direction the data gives it
    assert aligned.sensor(20).reads_along(0) @ layout.frame[20][0] > 0.9999


def test_directions_that_agree_on_no_turn_have_no_part(layout):
    none = {node: Rotation.random(random_state=node).as_matrix() for node in FOUR}
    aligned = ga.align(found(layout), layout.geometry(FOUR, frames=none))
    plain = ga.align(found(layout), places(layout, FOUR))
    assert aligned.turned_by == 0 and any('agree on no one turn' in one for one in aligned.notes)
    np.testing.assert_allclose(aligned.rotation, plain.rotation, atol=1e-12)


def test_where_the_motions_are_not_clear_the_directions_alone_turn_the_layout(layout):
    """Positions stretched by a fifth along X turn a fit to them by degrees. The directions,
    which rest on the strong motions, do not follow."""
    stretch = np.array([1.2, 1.0, 0.85])
    weak = found(layout, clear=False, stretch=stretch, error=0.03)
    turned = ga.align(weak, layout.geometry(FOUR))
    assert worst_angle(layout, turned) < 0.01
    assert worst_angle(layout, ga.align(weak, places(layout, FOUR))) > 2.0


def test_a_node_in_a_cylindrical_system_is_compared_along_the_cylinders_directions(layout):
    known = layout.geometry(FOUR)
    frame = np.asarray(layout.frame[20])
    known.cs_type = np.array([0, 0, 1, 0, 0])
    known.cs_matrix[2] = np.vstack([-frame[1], frame[0], frame[2],
                                    layout.position[20] - 0.1 * frame[0]])
    aligned = ga.align(found(layout), known)
    assert aligned.turned_by == 12 and aligned.off['20X+'] < 1.0


@pytest.mark.parametrize('reverse', [False, True])
def test_known_directions_settle_which_way_the_axes_point(reverse):
    flat = Layout(kinds=FLAT)
    aligned = ga.align(found(flat, reverse=reverse), flat.geometry(FOUR))
    assert not aligned.sense_open and worst_angle(flat, aligned) < 0.6
    assert all(np.linalg.det(one.frame) == pytest.approx(1.0) for one in aligned.sensors)
    # positions alone say nothing of it
    assert ga.align(found(flat, reverse=reverse), places(flat, FOUR)).sense_open


# ---- what is left open, and what is refused ----------------------------------------------------


def test_three_known_nodes_leave_the_image_open_and_mirror_takes_the_other(layout):
    known = places(layout, FOUR[:3])
    both = [ga.align(found(layout), known, mirror=mirror) for mirror in (False, True)]
    assert all(one.image_open for one in both)
    others = [max(off(layout, one, (40, 50, 60, 70, 80)).values()) for one in both]
    assert min(others) < 10 * ERROR and max(others) > 0.1
    with pytest.raises(ValueError, match='nothing for Mirror to choose'):
        ga.align(found(layout), places(layout, FOUR), mirror=True)


def test_known_directions_settle_the_image_where_the_known_nodes_are_flat():
    """Four nodes 4 mm off one plane, on a layout 0.6 m across, fit both images to what the
    data can tell. The wrong image is half a turn from the known directions."""
    layout = Layout(seed=35)
    flat = np.array([layout.position[node] for node in FOUR])
    assert np.linalg.svd(flat - flat.mean(axis=0), compute_uv=False)[2] < 0.005
    for seed in range(10):
        for mirrored in (False, True):
            aligned = ga.align(found(layout, seed, error=0.004, mirrored=mirrored),
                               layout.geometry(FOUR))
            assert not aligned.image_open and (aligned.scale < 0) is mirrored
            assert max(off(layout, aligned).values()) < 0.03 and worst_angle(layout, aligned) < 3.0
    assert ga.align(found(layout, error=0.004), places(layout, FOUR)).image_open


def test_positions_and_directions_that_turn_it_two_ways_leave_it_to_the_positions(layout):
    turned = Rotation.from_euler('z', 60, degrees=True).as_matrix()
    known = layout.geometry(FOUR, frames={node: layout.frame[node] @ turned for node in FOUR})
    aligned = ga.align(found(layout), known)
    assert aligned.turned_by == 0 and max(off(layout, aligned).values()) < 5 * ERROR
    assert any('have no part in the move' in note for note in aligned.notes)


def test_the_more_nodes_are_known_the_smaller_the_error_that_is_found():
    """One node 20 mm off on layouts 0.6 m across: rarely told among four, and the others are
    then millimeters off. At 30 mm it is nearly always told among six."""
    def told(nodes, distance):
        count, others = 0, []
        for seed in range(20):
            layout, rng = Layout(seed=seed), np.random.default_rng(100 + seed)
            known = layout.geometry(nodes)
            away = rng.normal(size=3)
            known.node_xyz[0] += distance * away / np.linalg.norm(away)
            aligned = ga.align(found(layout, seed), known)
            count += aligned.left_out == (10,)
            others.append(np.median([far for node, far in off(layout, aligned).items()
                                     if node not in nodes]))
        return count / 20, float(np.median(others))
    few, moved = told(FOUR, 0.02)
    assert few < 0.25 and 0.003 < moved < 0.012
    many, still = told((*FOUR, 50, 60), 0.03)
    assert many > 0.8 and still < 0.003


def test_two_known_nodes_do_where_they_have_the_sensors_own_coordinate_systems(layout):
    aligned = ga.align(found(layout), layout.geometry((10, 20)))
    assert aligned.used == (10, 20)
    assert not aligned.image_open and max(off(layout, aligned).values()) < 0.02
    with pytest.raises(ValueError, match='share 2 nodes of sensors of two axes or more. Three'):
        ga.align(found(layout), places(layout, (10, 20)))


@pytest.mark.parametrize('nodes, said', [((10,), 'share 1 node of'), ((90, 100, 110), 'share 0 nodes'),
                                         ((), 'share 0 nodes')])
def test_too_few_shared_nodes_are_refused_by_their_count(layout, nodes, said):
    known = places(layout, nodes) if nodes else Geometry(node_id=[999], node_xyz=[[0, 0, 0]],
                                                         length_unit='m')
    with pytest.raises(ValueError, match=said):
        ga.align(found(layout), known)


def test_three_known_nodes_in_a_line_are_refused(layout):
    for k, node in enumerate(FOUR[:3]):
        layout.position[node] = np.array([0.1 * k, 0.2 * k, 0.0])
    with pytest.raises(ValueError, match='in a line'):
        ga.align(found(layout), places(layout, FOUR[:3]))


def test_a_node_with_a_blank_coordinate_is_not_a_known_one(layout):
    known = places(layout, (*FOUR, 50))
    known.set_node_coordinate(0, 1, None)
    aligned = ga.align(found(layout), known)
    assert aligned.used == (20, 30, 40, 50) and 10 not in aligned.gap


def test_only_a_layout_infer_geometry_made_is_aligned(layout):
    with pytest.raises(ValueError, match='not a layout Infer Geometry made'):
        ga.align(layout.geometry(), places(layout, FOUR))
    more = found(layout)
    more.add_node([0.0, 0.0, 0.0], node_id=500)
    with pytest.raises(ValueError, match='also holds node 500, which Infer Geometry did not'):
        ga.align(more, places(layout, FOUR))


# ---- a guess ----------------------------------------------------------------------------------


def test_a_guess_is_never_refused_and_keeps_every_known_position(layout):
    """Positions the data does not give contradict nothing: a known node 20 cm off has its part,
    since nothing says it is wrong, and the result says so."""
    known = layout.geometry(FOUR)
    known.node_xyz[0] += [0.2, 0.0, 0.0]
    aligned = ga.align(found(layout, relied=False, clear=False, error=0.3), known)
    assert not aligned.relied and aligned.left_out == () and aligned.at_known == FOUR
    np.testing.assert_array_equal([aligned.sensor(node).position for node in FOUR], known.node_xyz)
    assert any('nothing in it says whether a known position is wrong' in one
               for one in aligned.notes)
    assert worst_angle(layout, aligned) < 0.01, 'the directions are good in it'


def test_a_guess_with_the_known_nodes_at_one_point_does_not_run_off(layout):
    weak = found(layout, relied=False, clear=False)
    for node in FOUR[1:]:
        weak.inferred['sensors'][str(node)]['xyz'] = [
            value + 1e-4 * node for value in weak.inferred['sensors']['10']['xyz']]
    aligned = ga.align(weak, layout.geometry(FOUR))
    across = ga._far(np.array([layout.position[node] for node in FOUR]))
    assert max(off(layout, aligned).values()) < 2 * ga.WIDEST_GUESS * across


# ---- a sensor of one axis ----------------------------------------------------------------------


def test_a_one_axis_sensor_is_put_nearest_its_known_node_and_has_no_part_in_the_move(layout):
    plain = ga.align(found(layout), layout.geometry(FOUR))
    told = ga.align(found(layout), layout.geometry((*FOUR, 90)))
    assert told.used == FOUR and 90 in told.at_known
    np.testing.assert_allclose(told.sensor(50).position, plain.sensor(50).position, atol=1e-3)
    np.testing.assert_array_equal(told.sensor(90).position, layout.position[90])
    # the axes it does not measure are the geometry's
    np.testing.assert_allclose(told.sensor(90).frame, layout.frame[90], atol=0.01)
    assert np.linalg.norm(plain.sensor(90).position - layout.position[90]) > 0.05


def test_a_one_axis_sensor_is_slid_along_its_axis_and_no_other(layout):
    """Where it sits along its axis is the one thing the motion never gives, so it is slid
    there: by a distance along the direction its channel reads, the distances adding up."""
    placed = ga.align(found(layout), layout.geometry(FOUR))
    once = ga.slide(placed, {90: 0.05})
    before, after = placed.sensor(90), once.sensor(90)
    assert np.allclose(after.position - before.position, 0.05 * before.reads_along(2))
    assert np.array_equal(after.frame, before.frame) and once.slid == {90: 0.05}
    assert all(np.array_equal(one.position, placed.sensor(one.node).position)
               for one in once.sensors if one.node != 90)
    twice = ga.slide(once, {90: -0.02, 100: 0.01})
    assert twice.slid == {90: pytest.approx(0.03), 100: 0.01} and placed.slid == {}
    with pytest.raises(ValueError, match='node 999 is not one of the sensors'):
        ga.slide(placed, {999: 0.1})
    with pytest.raises(ValueError, match='sensor 10 has 3 axes, and the data gives its place'):
        ga.slide(placed, {10: 0.1})
    with pytest.raises(ValueError, match='the distance sensor 90 is slid by is not a number'):
        ga.slide(placed, {90: float('nan')})


def test_the_sensor_nearest_a_place_is_the_one_slid_to_it(layout):
    placed = ga.align(found(layout), layout.geometry(FOUR))
    for node in (90, 100, 110):
        nearest, along = ga.nearest_slide(placed, layout.position[node])
        assert nearest == node
        put = ga.slide(placed, {nearest: along}).sensor(node)
        assert np.linalg.norm(put.position - layout.position[node]) < 5 * ERROR
        assert ga.nearest_slide(ga.slide(placed, {node: along}), layout.position[node]) == (
            node, pytest.approx(0.0, abs=1e-9))
    triads = Layout(kinds=('XYZ',) * 4)
    with pytest.raises(ValueError, match='no sensor of one axis'):
        ga.nearest_slide(ga.align(found(triads), triads.geometry(FOUR)), (0.0, 0.0, 0.0))


# ---- the project's verb and the record a layout keeps -------------------------------------------


@pytest.fixture(scope='module')
def history():
    return Layout().history()


def test_the_layout_is_moved_in_place_stays_linked_and_can_be_aligned_again(layout, history):
    """The second time gives what the first would have: it starts from what the data gave, not
    from sensors already put at known positions."""
    project = Project()
    project.add('Run', history)
    made = project.geometry_from_motion('Run')
    project.add('Bad', layout.geometry(FOUR))
    project['Bad'].node_xyz *= 1.3
    project.add('Good', layout.geometry(FOUR))
    before = project[made].node_xyz.copy()
    reading = project.geometry_alignment(made, 'Good')
    assert np.array_equal(project[made].node_xyz, before), 'reading it moves nothing'
    assert project.align_layout(made, 'Bad') == made
    assert project.align_layout(made, 'Good', slides={90: 0.05}) == made
    assert project.journal[-1].startswith(f"project.align_layout('{made}', 'Good'")
    assert project.object_group_of('Run') == ['Run', made]
    geometry = project[made]
    assert geometry.length_unit == 'm' and list(project) == ['Run', made, 'Bad', 'Good']
    where = dict(zip(geometry.node_id.tolist(), geometry.node_xyz, strict=True))
    for one in reading.sensors:
        slid = 0.05 * one.reads_along(2) if one.node == 90 else 0.0
        np.testing.assert_allclose(where[one.node], one.position + slid, atol=1e-12)
        for axis in one.axes:
            np.testing.assert_allclose(geometry.dof_direction(f'{one.node}{"XYZ"[axis]}+'),
                                       one.frame[axis], atol=1e-12)
    assert max(np.linalg.norm(where[node] - layout.position[node]) for node in (50, 60, 70, 80)
               ) < 2e-3
    with pytest.raises(TypeError, match='Run is not a geometry'):
        project.align_layout(made, 'Run')
    with pytest.raises(ValueError, match='not to itself'):
        project.align_layout(made, made)


def test_it_is_offered_on_a_layout_infer_geometry_made(layout):
    from hertzforge.service import projects

    project = Project()
    project.add('Layout', found(layout))
    project.add('Known', layout.geometry(FOUR))
    assert 'align_layout' in projects.verbs_of(project, 'Layout')
    assert 'align_layout' not in projects.verbs_of(project, 'Known')


def test_what_the_data_gave_is_saved_and_is_all_the_align_step_needs(layout, tmp_path):
    """A layout opened from a file with no history beside it is aligned to the same digits."""
    path = str(tmp_path / 'layout.hforge')
    made = found(layout)
    made.save(path)
    again = Geometry.load(path)
    assert again == made and again.inferred == made.inferred
    first, second = (ga.align(one, layout.geometry(FOUR)) for one in (made, again))
    for one in first.sensors:
        np.testing.assert_array_equal(second.sensor(one.node).position, one.position)
    # a file from before it was kept, and every other geometry, has none
    plain = str(tmp_path / 'plain.hforge')
    layout.geometry().save(plain)
    assert Geometry.load(plain).inferred is None and Geometry.load(plain) != again


def test_the_record_follows_a_node_renumbered_or_deleted_and_no_unit(layout):
    made = found(layout)
    made.renumber_node(0, 11)
    made.delete_nodes([50])
    assert '11' in made.inferred['sensors'] and '10' not in made.inferred['sensors']
    assert '50' not in made.inferred['sensors']
    known = layout.geometry(FOUR)
    known.renumber_node(0, 11)
    aligned = ga.align(made, known)
    assert set(aligned.used) == {11, 20, 30, 40}
    # its lengths are its own, whatever unit its coordinates are declared in
    inches = found(layout)
    inches.define_units('in')
    np.testing.assert_array_equal(ga.align(inches, layout.geometry(FOUR)).sensor(60).position,
                                  ga.align(found(layout), layout.geometry(FOUR)).sensor(60).position)


# ---- the directions of a layout read from motions that do not stand clear -------------------------


def test_weak_rotation_leaves_the_directions_to_the_three_strong_motions():
    """At 0.1 % rocking the layout fitted to six motions has its axes off by about a degree, and the
    three translations alone have them to a few hundredths. Every sensor of two axes or more
    is still where the six put it; one of one axis is on its line, which turns with its axis."""
    layout = Layout(seed=2)
    tests = [layout.table_test(axis, rocking=0.001, own=1.0) for axis in range(3)]
    given = mg.recover(tests, averagings=[FRAMES] * 3)
    six = mg.fit_weak(given.motion)
    assert given.unclear and layout.apart(six)[0] > 0.5 and layout.apart(given)[0] < 0.1
    held = [(one.position, six.sensor(one.node).position) for one in given.sensors
            if not one.slides]
    assert len(held) == 8
    for a, b in itertools.combinations(held, 2):
        assert np.linalg.norm(a[0] - b[0]) == pytest.approx(np.linalg.norm(a[1] - b[1]), rel=1e-9)
    assert any('read from the three strongest motions alone' in note for note in given.notes)


def test_directions_are_the_layouts_own_where_the_two_agree_to_what_the_three_leave():
    layout = Layout()
    sensors = [mg.Sensor(node, tuple('XYZ'.index(axis) for axis in layout.kinds[node]),
                         layout.frame[node], layout.position[node]) for node in layout.nodes]
    tilted = [dataclasses.replace(one, frame=one.frame @ Rotation.from_rotvec(
        np.radians(0.5) * np.random.default_rng(one.node).normal(size=3)).as_matrix())
        for one in sensors]
    turned = mg.Recovered(tuple(tilted), None, np.radians(2.0), 1, image_open=False,
                          turned_only=True)
    assert mg._better_turned(sensors, turned, relied=True) is None
    # a guess has no directions of its own worth keeping
    assert mg._better_turned(sensors, turned, relied=False) is not None
    sharp = dataclasses.replace(turned, misfit=np.radians(0.05))
    better = mg._better_turned(sensors, sharp, relied=True)
    assert better is not None
    for after, before in zip(better, sensors, strict=True):
        if before.slides:
            # anywhere on the line the layout gave it, and nowhere off it
            off = np.cross(after.position - before.position, before.frame[before.axes[0]])
            assert np.linalg.norm(off) < 1e-12
        else:
            np.testing.assert_array_equal(after.position, before.position)


def test_a_guess_keeps_a_sensor_that_runs_off_near_the_others():
    places_ = [np.array([float(k), 0.0, 0.0]) for k in range(6)] + [np.array([1e4, 0.0, 0.0])]
    guess = mg.Recovered(tuple(mg.Sensor(k, (0, 1, 2), np.eye(3), xyz)
                               for k, xyz in enumerate(places_)), None, 0.0, 1)
    kept = mg._kept_near(guess)
    # the median distance from the middle, node 3, is two
    assert kept.sensor(6).position == pytest.approx([3.0 + 2.0 * mg.GUESS_REACH, 0.0, 0.0])
    assert all(np.array_equal(kept.sensor(k).position, places_[k]) for k in range(6))
