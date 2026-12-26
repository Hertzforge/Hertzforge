"""A still picture of a geometry with DOFs marked as arrows (`hertzforge still`).

The picture is drawn by the app's own 3-D view, as the recorder draws a video's frames
(`record`): the geometry's surface and mesh lines as the app shows it, in the light or dark
theme, with a solid arrow at each DOF the named objects measure, in its axis's color. A force
or a drive voltage points in and ends on its node; every other DOF points out from it. Each
object's arrows that point in, and those that point out, are sized to their own spacing, and a
few arrows have their DOFs written at their free ends. Free nodes, those no element is drawn
through, are left off: on a finite element model they are masses and spider centers that read
as specks. Drawn see-through, the surface keeps its element colors.

A test's DOFs name the nodes of the test geometry they were measured on, which are other nodes
of a finite element mesh, so the DOFs are placed by position when they are drawn on a geometry
other than their own (`drawing.viz.geometry.dof_arrows_on`): each at the nearest node of the
geometry drawn, as DOF Mapping matches a test to a model. A DOF with no node near enough is
refused by name, never guessed.
"""

from __future__ import annotations

import base64
import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .animation import AnimationError, framed, opening_camera, staged
from .record import RecordError

#: past this many arrows a still writes no DOF labels unless asked: they would cover the model,
#: as the report page's scenes judge it
LABEL_LIMIT = 40


class StillError(RecordError):
    """A picture that cannot be made, in words for the person making it."""


@dataclass
class Still:
    """What a still picture is made of, and how it is drawn.

    `geometry` is drawn, with an arrow at every DOF each object in `dofs` measures: every
    record's DOF of a data object (a frequency response's references as well as its
    responses), or every channel's of a channel table. `on` names the geometry their node ids
    belong to; when it is None each object's is the geometry linked with it, and an object
    linked with none is refused, since its ids then name no place. On a geometry other than
    `geometry` the DOFs are placed by position, no further than `distance` from a node of
    `geometry` (meters when the units are defined; the match distance DOF Mapping opens on
    when None). `opacity`, `view`, `eye`, `up`, `frame` and `theme` are the recorder's
    (`record.Recording`): how solid the surface is, the camera, the element groups it is
    framed on, and the light or dark look. `labels` writes each arrow's DOF at its free end; when
    None they are written for at most `LABEL_LIMIT` arrows.

    `stress` names an element stress (`Project.compute_element_stress`), whose elements of
    `geometry` are colored by their rms von Mises stress on a scale up to `color_max` or the
    largest of them, or a comparison of two (`Project.compare_element_stresses`), colored by their
    ratio in dB. The legend and a comparison's scores are drawn in. The stress is said in `units`. `alone` draws those elements
    without the rest of the model.
    """

    geometry: str
    dofs: Sequence[str] = field(default_factory=tuple)
    on: str | None = None
    distance: float | None = None
    width: int = 1920
    height: int = 1080
    opacity: float = 1.0
    view: str = 'iso'
    eye: Sequence[float] | None = None
    up: Sequence[float] | None = None
    frame: Sequence[str] | None = None
    theme: str = 'dark'
    labels: bool | None = None
    stress: str | None = None
    color_max: float | None = None
    units: str = 'm-kg-N-s'
    alone: bool = False


def measured_on(project: Any, name: str) -> str | None:
    """The geometry linked with `name` in its object group, or None. The active geometry is not
    a fallback here: a data object no geometry is linked with may name any nodes."""
    from .core.geometry import Geometry

    for member in project.object_group_of(name) or ():
        if isinstance(project.get(member), Geometry):
            return member
    return None


def marked_dofs(obj: Any, name: str) -> tuple[list[str], list[bool]]:
    """The DOFs `obj` measures and whether each points in (a force or a drive voltage): a data
    object's at every quantity it measures (`core.report.series_quantity_dofs`), a channel
    table's at every channel with a node and a direction."""
    from .core.channel_table import ChannelTable
    from .core.data import DataArray
    from .core.report import EXCITATION_QUANTITIES, series_dof_quantities, series_quantity_dofs

    if isinstance(obj, ChannelTable):
        strings, types = obj.dof_strings(), obj.types()
        rows = [i for i in range(obj.num_channels)
                if str(obj['node'][i]).strip() and str(obj['direction'][i]).strip()]
        return [strings[i] for i in rows], [types[i] in EXCITATION_QUANTITIES for i in rows]
    if not isinstance(obj, DataArray):
        raise StillError(f'{name} is not data or a channel table, so it measures no DOFs')
    series = [(name, obj, None)]
    quantities = series_dof_quantities(series)
    if not quantities:
        raise StillError(f'{name} measures no quantity at a DOF; declare its units first')
    dofs: list[str] = []
    into: list[bool] = []
    for quantity in quantities:
        found = series_quantity_dofs(series, quantity)
        dofs += [str(dof) for dof in found]
        into += [quantity in EXCITATION_QUANTITIES] * len(found)
    return dofs, into


def _stress_view(project: Any, still: Still) -> dict[str, Any]:
    """The still's stress on its geometry, in its units."""
    from .core.element_stress import ElementStress, StressComparison
    from .service import display_units
    from .service.element_maps import map_view

    stress = project[still.stress]
    if not isinstance(stress, (ElementStress, StressComparison)):
        raise StillError(f'{still.stress} is not an element stress or a comparison of two')
    if still.units not in display_units.systems():
        raise StillError(f'the units are one of {", ".join(display_units.systems())}; not '
                         f'{still.units!r}')
    if still.color_max is not None and not still.color_max > 0:
        raise StillError(f'the top of the color scale is above 0, not {still.color_max}')
    top = display_units.pressure_to_si(still.color_max or 0.0, still.units)
    try:
        view = map_view(project[still.geometry], still.geometry, stress, top, still.alone)
    except ValueError as error:
        raise StillError(str(error)) from None
    return display_units.element_map_in(view, still.units)


def still_view(project: Any, still: Still) -> dict[str, Any]:
    """The `shape3d` view the picture is drawn from: the app's view of the geometry alone, its
    free nodes left off, with the DOF arrows, opening at the still's opacity and camera and
    framed on its element groups; StillError saying why it cannot be drawn."""
    from .core.geometry import Geometry, point_extent
    from .drawing.viz.geometry import dof_arrow_length, dof_arrow_solids, dof_arrows_on
    from .service import show
    from .service.protocol import ProtocolError

    names = [still.geometry, *still.dofs, *([still.on] if still.on else []),
             *([still.stress] if still.stress else [])]
    missing = [name for name in names if name not in project]
    if missing:
        raise StillError(f'the project has no object named {missing[0]!r}')
    for name in (still.geometry, still.on):
        if name and not isinstance(project[name], Geometry):
            raise StillError(f'{name} is not a geometry')
    geometry = project[still.geometry]
    try:
        shown = show.show(project, [still.geometry], {}, None,
                          {**show.PREFS, 'arrows': False, 'sensors': False})
    except ProtocolError as error:
        raise StillError(error.message) from None
    view = next((v for v in shown['views'] if v.get('view') == 'shape3d'), None)
    if view is None:
        raise StillError(f'{still.geometry} draws nothing in 3-D')
    if still.stress is not None:
        home = view.get('home')
        view = _stress_view(project, still)
        if home is not None:
            view['home'] = home
    elif still.alone or still.color_max is not None or still.units != Still.units:
        raise StillError('a color scale, units and drawing elements alone need a stress to draw')
    view.pop('points', None)
    view.pop('arrows', None)
    view.pop('bodies', None)
    hits: list[tuple[bool, tuple[int, np.ndarray, int]]] = []
    labels: list[str] = []
    #: each arrow's set: the object it is of, and whether it points in
    sets: list[tuple[str, bool]] = []
    for name in still.dofs:
        dofs, into = marked_dofs(project[name], name)
        if not dofs:
            raise StillError(f'{name} has no channel with a node and a direction')
        on = still.on or measured_on(project, name)
        if on is None:
            raise StillError(
                f'{name} is linked with no geometry, so its node ids name no place on '
                f'{still.geometry}; link it with the geometry it was measured on, or name that '
                'geometry (on)')
        try:
            placed = dof_arrows_on(geometry, dofs, project[on], still.distance)
        except ValueError as error:
            raise StillError(f'{name} on {still.geometry}: {error}') from None
        hits += list(zip(into, placed, strict=True))
        labels += dofs
        sets += [(name, inward) for inward in into]
    if hits:
        # each set's arrows are sized to their own spacing (`dof_arrow_length`): one length for
        # all held a corner's forces, 0.7 in. apart, to the 0.45 in. that a pair of triaxes
        # 0.5 in. apart allows, and drawn solid most of each force was lost behind the plate
        xyz = np.asarray(geometry.node_xyz, dtype=float).reshape(-1, 3)
        extent = point_extent(xyz)
        rows = np.array([hit[0] for _into, hit in hits])
        keys = np.array([f'{name}\0{inward}' for name, inward in sets])
        lengths = np.zeros(len(hits))
        for key in set(keys.tolist()):
            lengths[keys == key] = dof_arrow_length(xyz[rows[keys == key]], extent)
        view['arrows'] = dof_arrow_solids(xyz, hits, lengths, labels)
    try:
        return staged(view, still.opacity, opening_camera(still.view, still.eye, still.up),
                      framed(project, still.geometry, view, still.frame))
    except AnimationError as error:
        raise StillError(str(error)) from None


def still_page(project: Any, still: Still) -> str:
    """The report viewer's page with the picture's view on it, ready for a browser to draw."""
    from .record import stage_page

    if still.width < 16 or still.height < 16:
        raise StillError('the picture is at least 16 by 16 pixels')
    view = still_view(project, still)
    count = len(view['arrows']['labels']) if 'arrows' in view else 0
    if still.labels and not count:
        raise StillError('labels name the DOF arrows, and the picture has none; name objects '
                         'whose DOFs to draw')
    labels = count <= LABEL_LIMIT if still.labels is None else bool(still.labels)
    return stage_page(view, {'width': int(still.width), 'height': int(still.height),
                             'labels': bool(labels and count)}, still.theme)


def write_still(project: Any, still: Still, output: str | os.PathLike) -> Path:
    """The picture drawn in headless Chrome and written to `output`, a PNG; its path."""
    from .record import _Chrome, find_chrome, opened

    page = still_page(project, still)
    chrome = find_chrome()
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='hertzforge-still-') as folder:
        path = Path(folder) / 'still.html'
        path.write_text(page, encoding='utf-8')
        browser = _Chrome(chrome, still.width, still.height)
        try:
            opened(browser, path)
            url = browser.evaluate('window.__hertzforgeRecorder.frame(0)')
        finally:
            browser.close()
    output.write_bytes(base64.b64decode(url.split(',', 1)[1]))
    return output
