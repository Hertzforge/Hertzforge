"""A layout read from motion set at the size and in the frame of another
geometry.

Infer Geometry finds the shape of a sensor layout from the signals alone
(`core.motion_geometry`): its size, its frame and which of two mirror
images it is stay open. A geometry that holds some of the nodes settles
them here. Nothing in this module reads a signal: it takes two geometries
and moves one onto the other as a whole.

The other geometry is not taken to be right. The move is fitted to the
nodes that agree on one, so a node typed wrong does not pull the layout,
and it is named. Each sensor is then where the data puts it, a known one
too, unless its known position is within what the data can tell: a layout
from a test that hardly turns the structure says little of where a sensor
is, and a measured position is then the better one.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import numpy as np

from .motion_geometry import (
    AGREES,
    Channel,
    Sensor,
    _carried,
    _completed,
    _disagreements,
    _most_agree,
    slid_toward,
)

if TYPE_CHECKING:
    from .geometry import Geometry

#: a known node further than this part of the distance between the two farthest sensors from
#: where the others put it has no part in the move
TOLERANCE = 0.02
#: the data shows a sensor to be elsewhere when it puts it further than this many times its
#: expected error from its known position
SHOWS = 3.0
#: how good a known position is taken to be, as a part of that distance: it keeps a sensor
#: the data places to a hair from outweighing the rest
MEASURED = 0.005
#: how good a known coordinate system is taken to be, degrees, where the turn is weighed between
#: them and the known positions
MOUNTED = 2.0
#: how good a position is taken to be where the data gives no error for it, which is a guess
GUESSED = 0.1
#: a layout that is a guess is given at most this many times the width of the known nodes: where
#: it has those at nearly one point, the size they give means nothing
WIDEST_GUESS = 3.0
#: the most sets of three known nodes a move is started from
TRIOS = 500


@dataclass(frozen=True)
class Aligned:
    """A layout set in a known geometry's frame. `sensors` are its
    sensors there, in `length_unit`. `gap` is how far the data puts each
    known sensor from its known position, across its axis for a sensor of
    one, and `used` the known nodes the move was fitted to; `left_out` are
    the ones that did not agree with them. `at_known` are the sensors
    given at their known position, which the data does not contradict.
    `off` is how far each channel of a known sensor reads from its
    direction in the known geometry, degrees by DOF, and `turned_by` how
    many of those directions helped to turn the layout.

    `rotation`, `scale` and `shift` are the move: a position goes to
    scale * rotation @ position + shift, and a direction to rotation @
    direction. A negative scale is the mirror image."""

    sensors: tuple[Sensor, ...]
    rotation: np.ndarray
    scale: float
    shift: np.ndarray
    length_unit: str | None
    used: tuple[int, ...]
    left_out: tuple[int, ...]
    at_known: tuple[int, ...]
    gap: Mapping[int, float]
    span: float
    off: Mapping[str, float] = field(default_factory=dict)
    turned_by: int = 0
    image_open: bool = False
    sense_open: bool = False
    #: whether the size is the layout's own, and what the known nodes would have made it
    #: times that
    own_size: bool = False
    size_ratio: float = 1.0
    relied: bool = True
    slid: Mapping[int, float] = field(default_factory=dict)
    notes: tuple[str, ...] = ()

    def sensor(self, node: int) -> Sensor:
        """The sensor at `node`."""
        return next(one for one in self.sensors if one.node == node)

    @property
    def channels(self) -> tuple[Channel, ...]:
        """A channel along each axis its sensor measures."""
        return tuple(_channel(one, axis) for one in self.sensors for axis in one.axes)

    def reads_along(self, channel: Channel) -> np.ndarray:
        """The direction `channel` reads along."""
        return self.sensor(channel.node).reads_along(channel.axis, channel.sign)


def _channel(one: Sensor, axis: int) -> Channel:
    return Channel((f'{one.node}{"XYZ"[axis]}+', '', None), one.node, axis, 1.0)


def sensors_of(layout: Geometry) -> tuple[Sensor, ...]:
    """The sensors of a layout Infer Geometry made, where the data put them
    and not where an earlier alignment did (`Geometry.inferred`).

    Raises
    ------
    ValueError
        If the geometry was not made by Infer Geometry, holds none of its
        sensors any more, or holds other nodes besides, which nothing says
        how to move.
    """
    if layout.inferred is None:
        raise ValueError('it is not a layout Infer Geometry made, and only such a layout can be '
                         'aligned. One made by an earlier version is made again from its time '
                         'histories')
    nodes = {int(node) for node in layout.node_id}
    kept = {int(node): one for node, one in layout.inferred['sensors'].items()
            if int(node) in nodes}
    if not kept:
        raise ValueError('it holds none of the sensors Infer Geometry placed')
    others = sorted(nodes - set(kept))
    if others:
        raise ValueError(f'it also holds {"node" if len(others) == 1 else "nodes"} '
                         f'{_names(others)}, which Infer Geometry did not place. Align the '
                         'layout before other nodes are added to it')
    return tuple(Sensor(
        node=node, axes=tuple('XYZ'.index(axis) for axis in one['axes']),
        frame=np.array(one['frame'], dtype=float), position=np.array(one['xyz'], dtype=float),
        misfit=one['misfit'], reversed=tuple('XYZ'.index(axis) for axis in one['reversed']),
        error=one['error']) for node, one in kept.items())


@dataclass(frozen=True)
class _Move:
    rotation: np.ndarray
    scale: float
    shift: np.ndarray
    gaps: np.ndarray
    near: np.ndarray

    def of(self, points: np.ndarray) -> np.ndarray:
        return self.scale * points @ self.rotation.T + self.shift


def _fitted(found: np.ndarray, truth: np.ndarray, weight: np.ndarray, sign: float,
            directions: np.ndarray | None, size: float | None, clear: bool) -> _Move:
    """The move, of `sign`, that takes `found` nearest `truth`, each point
    counted by `weight`. `directions`, the sum of the products of known
    and found directions that agree, turns it as well, both counted as
    squares of an angle over how well it is known. In a layout that is not
    `clear` it turns the move alone: the directions rest on the strong
    motions, and what is wrong with the positions is not the scatter their
    expected errors tell of. `size` fixes the scale."""
    share = weight / weight.sum()
    a, b = sign * (found - share @ found), truth - share @ truth
    long_a, long_b = (float(np.sqrt(weight @ np.sum(x * x, axis=1))) for x in (a, b))
    pull = (b * weight[:, None]).T @ a
    if directions is not None:
        pull = (pull * long_b / long_a if clear else 0.0) + directions / np.radians(MOUNTED) ** 2
    u, _s, vt = np.linalg.svd(pull)
    rotation = u @ np.diag([1.0, 1.0, np.linalg.det(u @ vt)]) @ vt
    scale = float(weight @ np.sum(b * (a @ rotation.T), axis=1)) / long_a ** 2
    if size is not None and scale > 0.0:
        scale = size
    shift = share @ truth - sign * scale * rotation @ (share @ found)
    gaps = np.linalg.norm(sign * scale * found @ rotation.T + shift - truth, axis=1)
    return _Move(rotation, sign * scale, shift, gaps, weight > 0.0)


def _agreed(found: np.ndarray, truth: np.ndarray, weight: np.ndarray, limit: np.ndarray,
            sign: float, directions: np.ndarray | None, size: float | None, clear: bool,
            fewest: int) -> tuple[tuple[int, float], _Move] | None:
    """The move of `sign` the most known nodes agree on, each within its
    `limit`, fitted to those, with how many and how well; None where the
    layout has no size of that sign, or every such move turns it away from
    `directions`: known nodes in a plane fit both mirror images, and the
    wrong one half a turn from its directions. It is started from every
    node and from sets of three, since one bad node among a few pulls the
    move fitted to all of them onto itself."""
    count = len(found)
    starts = [np.ones(count, dtype=bool)]
    if count > 3:
        trios: Any = itertools.combinations(range(count), 3)
        if count * (count - 1) * (count - 2) // 6 > TRIOS:
            rng = np.random.default_rng(0)
            trios = (rng.choice(count, 3, replace=False) for _ in range(TRIOS))
        starts += [np.isin(np.arange(count), list(trio)) for trio in trios]
    best: tuple[tuple[int, float], _Move] | None = None
    for near in starts:
        move = _fitted(found, truth, weight * near, sign, directions, size, clear)
        for _ in range(10):
            now = move.gaps <= limit
            if np.count_nonzero(now) < fewest or np.array_equal(now, near):
                break
            near = now
            move = _fitted(found, truth, weight * near, sign, directions, size, clear)
        if move.scale * sign <= 0.0 or not _turned_alike(move.rotation, directions):
            continue
        # a node that does not agree counts as far off, and no further
        score = (int(np.count_nonzero(move.gaps <= limit)),
                 -float(np.sum(np.minimum(move.gaps / limit, 1.0) ** 2)))
        if best is None or score > best[0]:
            best = score, move
    return best


def _turned_alike(rotation: np.ndarray, directions: np.ndarray | None) -> bool:
    """Whether `rotation` brings the directions found within `AGREES` degrees
    of the known ones, on average."""
    if directions is None:
        return True
    most = float(np.linalg.svd(directions, compute_uv=False).sum())
    return float(np.sum(rotation * directions)) >= np.cos(np.radians(AGREES)) * most


def _far(points: np.ndarray) -> float:
    """The distance between the two of `points` farthest apart."""
    return float(max(np.linalg.norm(points - each, axis=1).max() for each in points))


def _reversed(one: Sensor) -> Sensor:
    """`one` with every axis it measures the other way."""
    if one.slides:
        return replace(one, frame=_completed(one.axes[0], -one.frame[one.axes[0]]))
    frame = one.frame.copy()
    frame[list(one.axes)] *= -1.0
    return replace(one, frame=frame)


def _directions(sensors: Sequence[Sensor], frames: Mapping[int, np.ndarray], sense_open: bool
                ) -> tuple[np.ndarray | None, int, bool]:
    """What the known directions say of the turn: the sum of the products
    of known and found directions that agree under one turn, how many do,
    and whether they agree with every axis reversed. None where fewer than
    half of them agree on a turn: they are then not the sensors' axes."""
    pairs = [(_channel(one, axis), one.reads_along(axis), frames[one.node][axis])
             for one in sensors if one.node in frames for axis in one.axes]
    if len(pairs) < 2:
        return None, 0, False
    listed = [(channel, along) for channel, along, _known in pairs]
    truth = np.array([known for _channel_, _along, known in pairs])
    if np.linalg.svd(truth, compute_uv=False)[1] < 1e-6:
        return None, 0, False
    best = None
    for sign in ((1.0, -1.0) if sense_open else (1.0,)):
        found = sign * np.array([along for _channel_, along in listed])
        agreeing, rotation, _proper = _most_agree(listed, found, truth, (True,))
        if best is None or agreeing > best[0]:
            near = np.sum((found @ rotation.T) * truth, axis=1) >= np.cos(np.radians(AGREES))
            best = agreeing, truth[near].T @ found[near], sign < 0.0
    assert best is not None
    if 2 * best[0] < len(pairs):
        return None, 0, False
    return best[1], best[0], best[2]


def _own_axes(known: Geometry, nodes: Iterable[int]) -> dict[int, np.ndarray]:
    """The X, Y and Z `known` measures each of `nodes` along, as rows, where
    it says how a sensor there is turned. The global axes, which are what a
    geometry of positions alone has, do not. A node in a cylindrical or
    spherical system has that system's directions at the node."""
    out = {}
    for node in nodes:
        rows = [known.dof_direction(f'{node}{axis}+') for axis in 'XYZ']
        if any(row is None for row in rows):
            continue
        axes = np.array(rows, dtype=float)
        if not np.allclose(axes, np.eye(3), rtol=0.0, atol=1e-9):
            out[node] = axes
    return out


def _names(nodes: Sequence[int]) -> str:
    return ', '.join(str(node) for node in nodes[:6]) + (' and others' if len(nodes) > 6 else '')


def _ranked(found: np.ndarray, truth: np.ndarray, weight: np.ndarray, limit: np.ndarray,
            directions: np.ndarray | None, size: float | None, kept: Mapping[str, Any],
            fewest: int) -> list[tuple[tuple[int, float], _Move]]:
    """The best move of each mirror image that has one, the better first."""
    fits = (_agreed(found, truth, weight, limit, sign, directions, size, kept['clear'], fewest)
            for sign in ((1.0, -1.0) if kept['image_open'] else (1.0,)))
    return sorted((fit for fit in fits if fit is not None), key=lambda fit: fit[0], reverse=True)


def align(layout: Geometry, known: Geometry, *, tolerance: float = TOLERANCE,
          mirror: bool = False) -> Aligned:
    """`layout`, made by Infer Geometry, moved as a whole onto the nodes
    it shares with `known`.

    One turn, one shift and one size are fitted, to the known nodes that
    agree on them: those within `tolerance` of the distance between the
    two farthest sensors, or within three times the error the data
    expects of the sensor where that is more. A node outside that is
    named and has no part in it. A sensor of one axis is not used, since
    its place along the axis is open. The coordinate systems `known`
    measures its nodes in turn the layout too, where they are not the
    global axes and most of them agree, and settle its mirror image where
    the known nodes are in a plane. A layout that has a
    length unit, from a span, keeps its size.

    A known sensor the data puts further than three times its expected
    error from its known position is left where the data puts it. Within
    that, the data does not tell the two apart and the sensor is given at
    the known position. Its directions are the data's either way. The
    positions of the sensors `known` does not hold follow from the one
    move alone.

    Parameters
    ----------
    layout : Geometry
        The layout to move (`Geometry.inferred`).
    known : Geometry
        A geometry that holds some of its nodes, by number. A node with a
        blank coordinate has no part.
    tolerance : float, default 0.02
        How far a known node may be from where the others put it, as a
        part of the distance between the two farthest sensors.
    mirror : bool, default False
        Take the other mirror image, where the known nodes leave it open.

    Returns
    -------
    Aligned
        The sensors where they were moved to, and what agreed.

    Raises
    ------
    ValueError
        If `layout` was not made by Infer Geometry, the two share too few
        nodes to settle a size and a frame, or `mirror` is asked for when
        the image is settled.
    """
    if not 0.0 < tolerance < 1.0:
        raise ValueError('the tolerance is a part of the distance between the two farthest '
                         f'sensors, between 0 and 1, not {tolerance:g}')
    sensors = sensors_of(layout)
    kept = layout.inferred
    assert kept is not None
    blank = set(known.without_position())
    points = {int(node): np.asarray(xyz, dtype=float)
              for node, xyz in zip(known.node_id, known.node_xyz, strict=True)
              if int(node) not in blank}
    held = {one.node for one in sensors} & set(points)
    frames = _own_axes(known, held)
    directions, turned_by, reverse = _directions(sensors, frames, kept['sense_open'])
    if reverse:
        sensors = tuple(_reversed(one) for one in sensors)

    shared = [one for one in sensors if one.node in points and not one.slides]
    found = np.array([one.position for one in shared]).reshape(-1, 3)
    truth = np.array([points[one.node] for one in shared]).reshape(-1, 3)
    spread = (np.linalg.svd(truth - truth.mean(axis=0), compute_uv=False)
              if len(shared) > 1 else np.zeros(3))
    in_line = len(shared) < 3 or spread[1] < 1e-6 * spread[0]
    if not spread[0] > 0.0 or (in_line and directions is None):
        raise ValueError(
            f'the two geometries share {len(shared)} node{"s" * (len(shared) != 1)} of sensors of '
            'two axes or more'
            + (', in a line' if len(shared) > 2 and spread[0] > 0.0 else '')
            + '. Three that are not in a line give the size and the frame, and two do where the '
              'geometry measures them in the sensors\' own coordinate systems')
    unit = known.length_unit
    size = None
    if kept['sized']:
        # both are held in meters where they have a unit at all
        if not known.units_defined:
            raise ValueError('the layout has a length unit and the other geometry has none: '
                             'define its units')
        size = 1.0

    apart = [(np.linalg.norm(a - b), np.linalg.norm(p - q))
             for (a, p), (b, q) in itertools.combinations(zip(found, truth, strict=True), 2)]
    ratio = float(np.median([long / short for short, long in apart if short > 0.0]))
    everywhere = np.array([one.position for one in sensors])
    span = (size or ratio) * _far(everywhere)
    error = np.array([GUESSED * span if one.error is None or not np.isfinite(one.error)
                      else one.error * (size or ratio) for one in shared])
    # a guess contradicts nothing, so every known node has its part
    limit = (np.maximum(SHOWS * error, tolerance * span) if kept['relied']
             else np.full(len(shared), np.inf))
    weight = 1.0 / (error ** 2 + (MEASURED * span) ** 2)
    fewest = 2 if directions is not None else 3
    ranked = _ranked(found, truth, weight, limit, directions, size, kept, fewest)
    if not ranked and directions is not None and not in_line:
        # the known positions and the known coordinate systems turn it two ways: the positions do
        directions, turned_by, fewest = None, 0, 3
        ranked = _ranked(found, truth, weight, limit, None, size, kept, fewest)
    if not ranked:
        raise ValueError('no size takes the layout onto the known nodes: check that the two '
                         'geometries number the same sensors alike')
    # the same nodes agree on both images: nothing chose, so the nearer one of all of them does
    image_open = len(ranked) == 2 and ranked[0][0][0] == ranked[1][0][0]
    if image_open:
        ranked.sort(key=lambda fit: float(np.sum(fit[1].gaps)))
    if mirror and not image_open:
        raise ValueError('the known nodes settle which mirror image it is; there is nothing '
                         'for Mirror to choose')
    _score, move = ranked[1 if mirror else 0]
    widest = WIDEST_GUESS * _far(truth) / _far(everywhere)
    if not kept['relied'] and size is None and abs(move.scale) > widest:
        move = _fitted(found, truth, weight, float(np.sign(move.scale)), directions, widest,
                       kept['clear'])
    agrees = move.gaps <= limit
    used = tuple(one.node for one, near in zip(shared, agrees, strict=True) if near)
    left_out = tuple(one.node for one, near in zip(shared, agrees, strict=True) if not near)
    if len(used) < fewest:
        raise ValueError(f'only {len(used)} of the {len(shared)} known nodes agree on where the '
                         'layout goes: check that the two geometries number the same sensors '
                         'alike, or widen the tolerance')

    placed, gap, at_known = [], {}, []
    scale = abs(move.scale)
    for one in sensors:
        frame = one.frame @ move.rotation.T
        position = move.of(one.position)
        expected = None if one.error is None else scale * one.error
        if one.node in points:
            target = points[one.node]
            if one.slides:
                position = slid_toward(position, frame[one.axes[0]], target)
            gap[one.node] = float(np.linalg.norm(position - target))
            if not kept['relied'] or (one.node not in left_out and gap[one.node] <= SHOWS * (
                    GUESSED * span if expected is None else expected)):
                position, expected = target.copy(), None
                at_known.append(one.node)
        if one.slides and one.node in frames:
            frame = _carried(frames[one.node], one.axes[0], frame[one.axes[0]])
        placed.append(replace(one, frame=frame, position=position, error=expected))

    out = Aligned(tuple(placed), move.rotation, move.scale, move.shift, unit, used, left_out,
                  tuple(at_known), gap, _far(move.of(everywhere)), turned_by=turned_by,
                  image_open=image_open, sense_open=kept['sense_open'] and directions is None,
                  own_size=size is not None, size_ratio=ratio, relied=kept['relied'])
    listed = [(_channel(one, axis), one.reads_along(axis)) for one in out.sensors
              if one.node in frames for axis in one.axes]
    notes = []
    if left_out:
        notes.append(f'{_names(left_out)}: {"has" if len(left_out) == 1 else "have"} no part in '
                     'the move, and the data\'s position is given: the known position does not '
                     'agree with the others')
    if not kept['relied']:
        notes.append('the layout is a guess, so nothing in it says whether a known position is '
                     'wrong: the known sensors are given as they are known, and the others are '
                     'not to be relied on')
    if left_out and len(used) < 4:
        notes.append(f'the size and the frame rest on {len(used)} known nodes. With more, a '
                     'wrong one is easier to tell from the right ones')
    if listed and directions is not None:
        angles = np.array([np.degrees(np.arccos(np.clip(along @ frames[channel.node][channel.axis],
                                                        -1.0, 1.0)))
                           for channel, along in listed])
        off, said, short = _disagreements(listed, angles, np.eye(3), frames)
        notes += said
        out = replace(out, off=off, sensors=tuple(
            replace(one, note='; '.join(short.get(one.node, []))) for one in out.sensors))
    elif frames:
        notes.append('the coordinate systems of the known nodes agree on no one turn with the '
                     'directions the data gives, so they have no part in the move')
    return replace(out, notes=tuple(notes))


def slide(aligned: Aligned, along: Mapping[int, float]) -> Aligned:
    """One-axis sensors moved along their own axes.

    Where a sensor of one axis sits along that axis is the one thing the
    motion never gives: sliding it changes nothing it reads. `along` is
    {node: distance}, in the positions' unit, along the direction the
    sensor's channel reads, from where the sensor stands; the distances
    add to any it was slid before (`Aligned.slid`).

    Raises
    ------
    ValueError
        If a node is not a sensor here, has more than one axis, whose
        place the data gives, or has no position, or a distance is not a
        finite number.
    """
    moved = {int(node): float(distance) for node, distance in along.items()}
    known = {one.node: one for one in aligned.sensors}
    for node, distance in moved.items():
        one = known.get(node)
        if one is None:
            raise ValueError(f'node {node} is not one of the sensors')
        if not one.slides:
            raise ValueError(f'sensor {node} has {len(one.axes)} axes, and the data gives its '
                             'place: only a sensor of one axis is slid along it')
        if not one.placed:
            raise ValueError(f'sensor {node} has no position to slide from')
        if not np.isfinite(distance):
            raise ValueError(f'the distance sensor {node} is slid by is not a number')
    sensors = tuple(replace(one, position=one.position + moved[one.node]
                            * one.reads_along(one.axes[0]))
                    if one.node in moved else one for one in aligned.sensors)
    slid = {**aligned.slid}
    for node, distance in moved.items():
        slid[node] = slid.get(node, 0.0) + distance
    return replace(aligned, sensors=sensors, slid=slid)


def nearest_slide(aligned: Aligned, point: Sequence[float]) -> tuple[int, float]:
    """The one-axis sensor whose line passes nearest `point`, and how far
    along its axis it is from there to the place on the line nearest the
    point: what `slide` takes to put the sensor where it was pointed at.

    Raises
    ------
    ValueError
        If no sensor of one axis has a position.
    """
    where = np.asarray(point, dtype=float)
    best: tuple[float, int, float] | None = None
    for one in aligned.sensors:
        if not (one.slides and one.placed):
            continue
        axis = one.reads_along(one.axes[0])
        away = where - one.position
        along = float(away @ axis)
        off = float(np.linalg.norm(away - along * axis))
        if best is None or off < best[0]:
            best = (off, one.node, along)
    if best is None:
        raise ValueError('no sensor of one axis has a position to slide along its axis')
    return best[1], best[2]


def moved_onto(layout: Geometry, aligned: Aligned) -> None:
    """Put the nodes of `layout` where `aligned` has its sensors, each
    measured in its sensor's own coordinate system. What the data gave
    stays with it (`Geometry.inferred`), so it can be aligned again."""
    rows = {int(node): row for row, node in enumerate(layout.node_id)}
    systems = {int(cs): row for row, cs in enumerate(layout.cs_id)}
    for one in aligned.sensors:
        row = rows[one.node]
        layout.node_xyz[row] = one.position
        layout.cs_matrix[systems[int(layout.node_disp_cs[row])]] = [*one.frame, one.position]
        layout.blank_xyz.pop(one.node, None)
    layout.length_unit = aligned.length_unit
