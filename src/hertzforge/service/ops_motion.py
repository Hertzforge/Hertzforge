"""Infer Geometry and Infer Orientations: the sensors of time histories
read from the rigid motion they measured, and shown before a geometry is
made of them. Infer Geometry places and turns them, from data that turns
the structure. Infer Orientations reads how they are turned alone, from
tests that move the structure along three axes and hardly turn it."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Any

import numpy as np

from hertzforge.core.motion_geometry import (
    AGREES,
    CLEAR,
    POOR_MISFIT,
    POOR_POSITION,
    NotClear,
)
from hertzforge.core.ranges import low_to_high
from hertzforge.drawing.viz.geometry import dof_arrow_solids

from . import views as v
from .descriptors import Operation, Param
from .mesh import SEE_THROUGH, drawn_mesh
from .ops_project import MORE, MORE_RECORDS, RECORDS, _more_picks, _source, more_histories
from .ops_scan import _colors
from .parsing import parse_picks
from .protocol import core_refusals

LOW = Param('low', 'Band from', 'number', default=0.0, unit='Hz', min=0.0)
HIGH = Param('high', 'Band to (0 with from 0: chosen)', 'number', default=0.0, unit='Hz',
             min=0.0)
SPAN = Param('span', 'Span of the two farthest sensors (0: not known)', 'number',
             default=0.0, unit='m', min=0.0, length=True)
MIRROR = Param('mirror', 'The other mirror image', 'boolean', default=False)
NODES = Param('known', 'Geometry holding some or all of the nodes', 'enum', default='',
              options_from='objects:geometry')
KEEP = Param('keep', 'Create the geometry', 'boolean', default=False)
#: a one-axis sensor's line, which it may sit anywhere along (sRGB)
SLIDE = (139, 148, 158)
#: the amplitudes drawn are cut off this far under the strongest, so a motion
#: that is exactly zero still has a place on a log axis
FLOOR = 1e-6


def _read_settings(params: dict[str, Any], project: Any) -> dict[str, Any]:
    """The band and the records, which both operations take."""
    name = params['source']
    more = more_histories(params)
    text = params['records'].strip()
    records = parse_picks(text, project[name].num_records, 'record') if text else None
    picks = _more_picks(project, name, records, more, params.get('more_records', ''))
    low, high = params['low'], params['high']
    return {'band': (low, high) if low or high else None, 'records': picks or None}


def _settings(params: dict[str, Any], project: Any) -> dict[str, Any]:
    """The keywords `Project.motion_sensors` takes, from the form's values."""
    return {**_read_settings(params, project), 'span': params['span'] or None,
            'mirror': params['mirror']}


def scene(title: str, sensors: Sequence[Any], channels: Sequence[tuple[Any, np.ndarray]],
          unit: str | None, *, lines: Collection[int] = (), model: Any = None,
          marks: Sequence[tuple[Any, Any, tuple[int, int, int]]] = ()) -> dict:
    """Sensors where they were placed: a point each, colored by how much
    of its motion the fit leaves unexplained, an arrow along each of
    `channels`, given with the direction it reads along, and through each
    one-axis sensor in `lines`, by node, the line it may sit anywhere
    along. `marks` are other lines to draw, each two points and a color.

    Sensors that were turned and not placed are drawn at the origin. Where
    none is placed they would all be there, one on another, so they are
    set out on a grid, one apart, in the order of their channels, so each
    one's arrows can be read.

    `model` is a geometry in the sensors' frame, drawn behind them: its
    nodes follow the sensors' in the scene, with its faces and lines, and
    the view opens see-through so a sensor inside it shows."""
    centers = np.array([one.position if one.placed else np.zeros(3) for one in sensors])
    length = None
    if not any(one.placed for one in sensors):
        side = int(np.ceil(np.sqrt(len(sensors))))
        centers = np.array([[k % side, -(k // side), 0.0] for k in range(len(sensors))])
        length = 0.4
    reach = float(np.linalg.norm(np.ptp(centers, axis=0))) or 1.0
    nodes, ids, mesh = centers, np.array([one.node for one in sensors]), {}
    if model is not None:
        rows, triangles, edges = drawn_mesh(model)
        nodes = np.vstack([centers, np.asarray(model.node_xyz, dtype=float)[rows]])
        ids = np.concatenate([ids, np.asarray(model.node_id)[rows]])
        mesh = {'triangles': triangles + len(centers), 'lines': edges + len(centers),
                'opacity': SEE_THROUGH}
    view = v.shape3d(title, 'm' if unit else 'undefined', nodes, [], node_ids=ids, **mesh)
    view['points'] = [{'xyz': np.ascontiguousarray(centers, np.float32),
                       'colors': _colors(np.array([one.misfit for one in sensors]),
                                         POOR_MISFIT / 2),
                       'size': 8.0}]
    rows = {one.node: row for row, one in enumerate(sensors)}
    view['arrows'] = dof_arrow_solids(
        centers, [(False, (rows[channel.node], along, channel.axis)) for channel, along in channels],
        length or 0.08 * reach, [channel.dof for channel, _along in channels])
    ends = [end for one in sensors if one.slides and one.node in lines
            for end in (one.position - 0.25 * reach * one.frame[one.axes[0]],
                        one.position + 0.25 * reach * one.frame[one.axes[0]])]
    drawn = [{'xyz': np.ascontiguousarray(ends, np.float32), 'color': list(SLIDE)}] if ends else []
    drawn += [{'xyz': np.ascontiguousarray([a, b], np.float32), 'color': list(color)}
              for a, b, color in marks]
    if drawn:
        view['segments'] = drawn
    return view


def _reading_channels(recovered: Any) -> list[tuple[Any, np.ndarray]]:
    """The channels with the direction each reads along, as the data has it: a sensor that is
    left-handed as labeled is drawn left-handed, and a channel left out of its node's sensor
    has no arrow."""
    nodes = {one.node for one in recovered.sensors}
    return [(channel, along) for channel in recovered.motion.channels
            if channel.node in nodes and (along := recovered.reads_along(channel)) is not None]


def singular_values(title: str, bands: Any, values: Any, count: int,
                    regions: list[dict]) -> dict:
    """The eight largest singular values of the channels' spectra in each
    narrow band, as the response data's own mode indicator function,
    relative to the largest, each drawn flat across its band, with
    `regions` behind them. Six stand above the rest where the structure
    moves as a rigid body, three where it only translates, and a mode
    shows where the first one rises; the `count` read are drawn as
    measured."""
    edges = np.asarray(bands, dtype=float)
    density = np.asarray(values) / np.sqrt(np.diff(edges))[:, None]
    top = float(density.max()) or 1.0
    centers = (edges[:-1] + edges[1:]) / 2.0
    lines = [v.series(f'Singular value {k + 1}', 'measured' if k < count else 'other', centers,
                      np.maximum(density[:, k] / top, FLOOR), 'steps', edges)
             for k in range(density.shape[1])]
    return v.spectrum(title, v.axis('Frequency', 'Hz', 'log'),
                      v.axis('Singular value, of the largest', None, 'log'), lines,
                      regions=regions)


def _motions(title: str, bands: Any, values: Any, count: int,
             band: tuple[float, float] | None, label: str, spacing: float, op: str) -> dict:
    """The evidence the band rests on (`singular_values`), with `band`
    marked as `label`, for the form of the operation `op`.

    The band is dragged on the plot, an edge or the whole of it: the
    form's Band from and Band to take the new edges and the preview is
    drawn again from them. An edge stops only midway between two lines
    `spacing` apart, where the band's edges are taken
    (`motion_geometry.line_edges`), so the band drawn is the lines read."""
    drag = v.dragging(op, {}, 'low', 'high')
    grid = (spacing / 2, spacing) if spacing > 0 else None
    regions = [] if band is None else [v.region(band[0], band[1], 'span', label, drag, grid=grid)]
    return singular_values(title, bands, values, count, regions)


def _not_clear(title: str, error: NotClear, op: str, what: str, bands: str) -> list[dict]:
    """A preview that cannot read the sensors: the motions in each band, so a band that holds
    the motions needed, if any, can be seen and typed, and why, with nothing made. `what` is
    the reading's title and `bands` what to look for on the plot."""
    label = f'Band, {error.count} stood clear' if error.count else 'Band judged'
    said = str(error)
    return [_motions(f'Singular values of {title}', error.bands, error.values, error.count, error.band,
                     label, error.spacing, op),
            v.reading(f'{what} from the motion of {title}', [
                v.row('Sensors', said[0].upper() + said[1:], None, 'fail'),
                v.row('Bands', f'the singular values of the channels\' spectra are drawn: {bands}, '
                      'and a band dragged on the plot, or typed in Band from and Band to, is read '
                      'there', None, 'info'),
                v.row('Not created', 'nothing is made until the sensors can be read', None,
                      'info')])]


def _turned_table(title: str, recovered: Any) -> dict:
    """Sensors that were turned and not placed: the direction each
    channel reads along, as the data has it, and, against a known
    geometry, the most any of the sensor's channels is off its direction
    there."""
    compared = recovered.agree is not None
    rows = []
    for one in recovered.sensors:
        # rounded before it is written, so a zero is not written as minus zero
        along = ['(' + ', '.join(f'{round(float(value), 3) + 0.0:.3f}'
                                 for value in one.reads_along(axis)) + ')'
                 if axis in one.axes else '' for axis in range(3)]
        off = [recovered.off[channel.dof] for channel in recovered.motion.channels
               if channel.node == one.node and channel.dof in recovered.off]
        rows.append([str(one.node), ' '.join('XYZ'[axis] for axis in one.axes), *along,
                     f'{100 * one.misfit:.2f}',
                     *([f'{max(off):.1f}' if off else ''] if compared else []), one.note])
    return v.table(title, ['Node', 'Axes', 'X reads along', 'Y reads along', 'Z reads along',
                           'Misfit [%]', *(['Off [deg]'] if compared else []), 'Note'], rows)


def _turned_readings(recovered: Any, names: list[str], settings: dict[str, Any]) -> list[dict]:
    """What was and was not settled of sensors that were turned and not
    placed."""
    motion = recovered.motion
    counts = [sum(len(one.axes) == axes for one in recovered.sensors) for axes in (3, 2, 1)]
    kinds = ', '.join(f'{count} of {word}' for count, word in
                      zip(counts, ('three axes', 'two axes', 'one axis'), strict=True) if count)
    low, high = motion.band
    labeled = not any(one.note for one in recovered.sensors)
    placed = sum(one.placed for one in recovered.sensors)
    known = settings['known']
    rows = [v.row('Sensors', f'{len(recovered.sensors)} turned, not placed: {kinds}', None,
                  'pass' if labeled else 'warn'),
            v.row('Histories', ', '.join(names), None, 'info'),
            v.row('Band', f'{low_to_high(low, high):.4g} Hz'
                  + (_between_lines(motion.spacing) if settings['band'] else
                     ', the lowest in which three motions stand '
                     f'{CLEAR:g} times above the fourth and stay the same three'), None, 'info'),
            v.row('Lines in the band', str(motion.lines), None, 'info'),
            # what is left is the shear a rotation in step with the table gives a sensor's
            # axes, and it turns them by about as much. About the drive's own axis it is a
            # turn of the sensor and no shear, so no size of what is left can warn of it
            v.row('Motion not explained', f'{100 * recovered.misfit:.2f} %: most directions '
                  f'are within about {np.degrees(recovered.misfit):.1f} degrees, and the worst '
                  'about twice that. A turn about the axis each test moves along tilts them and '
                  'does not show here', None,
                  'pass' if recovered.misfit <= POOR_MISFIT else 'warn'),
            v.row('Positions', 'not in the data, which holds three translations and no rotation: '
                  + (f'{placed} of {len(recovered.sensors)} sensors are at their nodes in {known}'
                     + (', and the others have blank coordinates' if placed < len(recovered.sensors)
                        else '') if known else
                     'every sensor has blank coordinates. A geometry that holds the nodes gives them'),
                  None, 'info' if placed == len(recovered.sensors) else 'warn')]
    if recovered.agree is not None:
        agreeing, compared = recovered.agree
        rows.append(v.row('Frame', f'fitted to {known}: {agreeing} of {compared} channels read '
                          f'within {AGREES:g} degrees of their directions there', None,
                          'pass' if agreeing == compared else 'warn'))
    else:
        first = max(recovered.sensors, key=lambda one: len(one.axes))
        rows.append(v.row('Frame', f'not known: the axes of sensor {first.node} are taken as the '
                          'global ones. A geometry that holds the nodes gives it', None, 'warn'))
    rows.append(v.row('Mirror image',
                      'open: with no sensor of three axes, the directions and their mirror '
                      'image fit the data alike' if recovered.image_open
                      else 'settled', None, 'warn' if recovered.image_open else 'pass'))
    return rows + v.notes(recovered.notes, 'warn')


def _table(title: str, recovered: Any) -> dict:
    """The sensors as placed, with how far each position is expected to be off."""
    unit = ' [m]' if recovered.length_unit else ''
    guess = '' if recovered.relied else 'a guess'
    estimated = any(one.error is not None for one in recovered.sensors)
    rows = []
    for one in recovered.sensors:
        axes = ' '.join('XYZ'[axis] for axis in one.axes)
        note = '; '.join(filter(None, [guess, f'anywhere along its {axes}' if one.slides else '',
                                       one.note]))
        rows.append([str(one.node), axes, *(f'{value:.6g}' for value in one.position),
                     *(['' if one.error is None else f'{one.error:.2g}'] if estimated else []),
                     f'{100 * one.misfit:.2f}', note])
    return v.table(title, ['Node', 'Axes', f'X{unit}', f'Y{unit}', f'Z{unit}',
                           *([f'Expected error{unit}'] if estimated else []), 'Misfit [%]',
                           'Note'], rows)


def _between_lines(spacing: float) -> str:
    """Where a band given is read: its edges are taken midway between lines."""
    return f', each edge midway between two lines {spacing:.4g} Hz apart'


def expected(sensors: Sequence[Any], rough: bool = False) -> list[dict]:
    """How far the positions are expected to be off, as a part of the distance between the
    two sensors farthest apart, so it reads the same with no size known. No row where no
    position was placed from the data. `rough` says it is read from few channels."""
    off = {one.node: one.error for one in sensors if one.error is not None}
    if not off:
        return []
    centers = np.array([one.position for one in sensors])
    span = float(max(np.linalg.norm(centers - each, axis=1).max() for each in centers))
    typical = float(np.median(list(off.values()))) / span
    node = max(off, key=off.__getitem__)
    if not np.isfinite(typical):
        return [v.row('Position error', 'not known: there are too few channels to tell', None,
                      'warn')]
    return [v.row('Position error', f'expected to be about {100 * typical:.2g} % of the distance '
                  f'between the two farthest sensors, and {100 * off[node] / span:.2g} % at node '
                  f'{node}, the most'
                  + ('. It is read from few channels and may be several times that'
                     if rough else ''), None,
                  'warn' if typical > POOR_POSITION or rough else 'pass')]


def _readings(recovered: Any, names: list[str], settings: dict[str, Any]) -> list[dict]:
    motion = recovered.motion
    counts = [sum(len(one.axes) == axes for one in recovered.sensors) for axes in (3, 2, 1)]
    kinds = ', '.join(f'{count} of {word}' for count, word in
                      zip(counts, ('three axes', 'two axes', 'one axis'), strict=True) if count)
    low, high = motion.band
    # placed, but not as labeled: the notes below say which DOFs
    labeled = not recovered.left_out and not any(one.note for one in recovered.sensors)
    rows = [v.row('Sensors', f'{len(recovered.sensors)} placed: {kinds}', None,
                  'pass' if labeled else 'warn'),
            v.row('Histories', ', '.join(names), None, 'info'),
            v.row('Band', f'{low_to_high(low, high):.4g} Hz'
                  + (_between_lines(motion.spacing) if settings['band'] else
                     ', the lowest the data moves in'
                     if recovered.unclear else ', the lowest in which six motions stand '
                     f'{CLEAR:g} times above the seventh'), None, 'info'),
            v.row('Lines in the band', str(motion.lines), None, 'info'),
            v.row('Motion not explained', f'{100 * recovered.misfit:.2f} %', None,
                  'pass' if recovered.misfit <= POOR_MISFIT else 'warn')]
    if recovered.unclear:
        # placed all the same: what the placing rests on is said where it is read
        rows += [v.row('Six motions', recovered.unclear[0].upper() + recovered.unclear[1:]
                       + ' The sensors are placed on the six strongest all the same', None,
                       'warn'),
                 v.row('Positions', (f'rest on the three weaker motions, '
                          f'{100 * recovered.weak_rigid:.1f} % of which is rigid motion of this '
                          'layout' if recovered.relied else 'a guess, not to be relied on: the '
                          'notes say why'),
                       None, 'info' if recovered.relied else 'warn')]
    rows += expected(recovered.sensors, recovered.errors_rough)
    pair = recovered.span_nodes
    between = f'nodes {pair[0]} and {pair[1]}' if pair else 'the farthest two'
    if settings['span']:
        rows.append(v.row('Size', f'the span typed, between {between}', None, 'pass'))
    else:
        rows.append(v.row('Size', f'not known: {between} are one apart. Give the span '
                          'between those two, or use Align Layout on the geometry made and one that '
                          'holds some of the nodes', None, 'warn'))
    rows.append(v.row('Mirror image', 'open: the other image fits the data as well. Align '
                      'Layout settles it with four known nodes that are not in a plane', None,
                      'warn'))
    if recovered.sense_open:
        rows.append(v.row('Direction of the axes', 'open: every axis of every sensor may be '
                          'reversed at once, which fits the data as well. A sensor of three axes '
                          'settles it, or Align Layout with a geometry that measures some of the '
                          'nodes in the sensors\' own coordinate systems', None, 'warn'))
    if any(one.slides for one in recovered.sensors):
        rows.append(v.row('One-axis sensors', 'each is somewhere on the line drawn through it. '
                          'Align Layout sets where', None, 'info'))
    return rows + v.notes(recovered.notes, 'warn')


def geometry_from_motion(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.geometry_from_motion`: the sensors of one or several time
    histories, placed and turned by the rigid motion in their low band
    (`Project.motion_sensors`). The first view is the sensors where they
    were placed, each channel an arrow; the second the singular values of
    the channels' spectra, with the band read marked on it to be dragged; then the sensors
    as a table and what was and was not settled.
    Apply adds the geometry (`Project.geometry_from_motion`); without it
    nothing changes. `project.align_layout` then sets it at the size
    and in the frame of another."""
    names = [params['source'], *more_histories(params)]
    settings = _settings(params, project)
    title = ', '.join(names)
    with core_refusals():
        try:
            recovered = project.motion_sensors(*names, **settings)
        except NotClear as error:
            # the preview draws what the refusal was judged on; Apply has nothing to make
            if params['keep']:
                raise
            return _not_clear(title, error, 'project.geometry_from_motion', 'Geometry',
                              f'six that stand {CLEAR:g} times above the rest place the sensors')
    readings = _readings(recovered, names, settings)
    if params['keep']:
        with core_refusals():
            added = project.geometry_from_motion(*names, **settings)
        readings.append(v.row('Created', added, None, 'info'))
    else:
        readings.append(v.row('Not created', 'Apply adds the geometry', None, 'info'))
    return [scene(f'Sensors of {title} from their motion', recovered.sensors,
                  _reading_channels(recovered), recovered.length_unit,
                  lines={one.node for one in recovered.sensors}),
            _motions(f'Singular values of {title}', recovered.motion.bands, recovered.motion.values,
                     # placed on six all the same, whichever way the band was read
                     6 if recovered.unclear else recovered.motion.count, recovered.motion.band,
                     'Band, chosen' if settings['band'] is None else 'Band',
                     recovered.motion.spacing, 'project.geometry_from_motion'),
            _table(f'Sensors of {title}', recovered),
            v.reading(f'Geometry from the motion of {title}', readings)]


def orientations_from_motion(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.orientations_from_motion`: how the sensors of one or
    several time histories are turned, read from tests that move the
    structure along three axes and hardly turn it
    (`Project.motion_orientations`). The first view is each channel's
    direction as an arrow, at its sensor's node in the known geometry or
    the origin where it holds none, or on a grid with no geometry; the second the singular values with the band
    read; then each channel's direction as a table, with how far it is
    from its direction in the known geometry, and what was and was not
    settled. Apply adds a geometry of them all
    (`Project.orientations_from_motion`): the data places no sensor, so
    one the known geometry does not hold is at the origin."""
    names = [params['source'], *more_histories(params)]
    settings = {**_read_settings(params, project), 'known': params['known'] or None}
    title = ', '.join(names)
    with core_refusals():
        try:
            recovered = project.motion_orientations(*names, **settings)
        except NotClear as error:
            if params['keep']:
                raise
            return _not_clear(title, error, 'project.orientations_from_motion', 'Orientations',
                              f'three that stand {CLEAR:g} times above the rest turn the sensors')
    readings = _turned_readings(recovered, names, settings)
    if params['keep']:
        with core_refusals():
            added = project.orientations_from_motion(*names, **settings)
        readings.append(v.row('Created', added, None, 'info'))
    else:
        readings.append(v.row('Not created', 'Apply adds the geometry', None, 'info'))
    drawn = (f'Sensors of {title} as they are turned, '
             + (f'at their nodes in {settings["known"]}'
                if any(one.placed for one in recovered.sensors)
                else 'set out on a grid to be read'))
    motion = recovered.motion
    return [scene(drawn, recovered.sensors, _reading_channels(recovered), recovered.length_unit),
            _motions(f'Singular values of {title}', motion.bands, motion.values, motion.count,
                     motion.band, 'Band, chosen' if settings['band'] is None else 'Band',
                     motion.spacing, 'project.orientations_from_motion'),
            _turned_table(f'Sensors of {title}', recovered),
            v.reading(f'Orientations from the motion of {title}', readings)]


def _kept(params: dict[str, Any]) -> bool:
    return params['keep']


OPERATIONS = (
    Operation(
        id='project.geometry_from_motion', title='Infer Geometry', workspace='signals',
        summary='Where the sensors are and how they are turned, read from the rigid motion in '
                'the data. Pick several histories of the same sensors to read tests that shook '
                'the structure different ways together. Drag the band on the singular values. '
                'Align Layout then sets the size and the frame.',
        params=(_source('geometry_from_motion', 'Time history'), LOW, HIGH, SPAN, MIRROR,
                RECORDS, MORE, MORE_RECORDS, KEEP),
        outputs=('shape3d', 'spectrum', 'table', 'reading'),
        run=geometry_from_motion, edits_when=_kept, commits='keep', opens_previewed=True),
    Operation(
        id='project.orientations_from_motion', title='Infer Orientations', workspace='signals',
        summary='How the sensors are turned, read from tests that move the structure along '
                'three axes and hardly turn it, as on a vibration table. Pick the histories of '
                'the tests together. A geometry that holds the nodes gives the positions, and '
                'the directions are checked against it; a sensor in no geometry is put at the '
                'origin. Drag the band on the singular values.',
        params=(_source('orientations_from_motion', 'Time history'), LOW, HIGH, NODES, RECORDS,
                MORE, MORE_RECORDS, KEEP),
        outputs=('shape3d', 'spectrum', 'table', 'reading'),
        run=orientations_from_motion, edits_when=_kept, commits='keep', opens_previewed=True),
)
