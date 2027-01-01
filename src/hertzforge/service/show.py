"""What a selection in the project tree shows.

The window draws whatever is selected in its tree: one
object by its kind, records picked inside one, or several together when
the combination means something. `project.show` answers that from the
operations the service already has, so the shell draws a selection the
way a result is drawn.

Only the objects selected are drawn or read (`selection`): a shape set alone is
its mode table, and animates on the geometry selected with it; the arrows and
sensors on a geometry are those of a channel table selected with it.

One object: a geometry draws; a data object is its waterfall, or the
records picked as curves; a shape set is its mode table, its MAC against
itself or its values; a channel table and matched modes are their
tables. Together: data on a geometry animates it (a shape set's modes;
a time history played back sample by sample; an FRF's or a spectrum's
operating deflection shape at its loudest line; a PSD's envelope); a
channel table on a geometry marks its channels; two shape sets give their
MAC, which animates on their geometry selected with them; a measurement beside
its requirement gives the comparison's spectra; two PSDs overlay. Data objects on
one abscissa (frequency, time) are drawn together to be compared, the records
picked in each when any are. Anything else shows each object on its own, and the
note says what was left out.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable, Mapping
from typing import Any, NamedTuple

import numpy as np

from hertzforge.core import project_details
from hertzforge.core.ranges import low_to_high

from . import display_units
from . import views as v
from .mesh import drawn_mesh, shown_mesh
from .parsing import picks_text
from .protocol import ProtocolError, core_refusals, refused
from .selection import apart, linked_geometry, stage_for


def _run(project: Any, op_id: str, **params: Any) -> list[dict]:
    """Run an operation as the shell would, its other params at their
    defaults, and return its views."""
    from . import projects
    from .server import OPERATIONS

    op = next(o for o in OPERATIONS if o.id == op_id)
    values = op.resolve(params, objects={name: projects.kind_of(obj)
                                         for name, obj in project.items()},
                        verbs=projects.verbs_for(op, project))
    return op.run(project, values)

def _kind(obj: Any) -> str:
    from . import projects

    return projects.kind_of(obj)


def _is_data(obj: Any) -> bool:
    from hertzforge.core.data import DataArray

    return isinstance(obj, DataArray)


#: what a run record shows of its run, by the names its report reads (`report.run_records`)
RUN_FACTS = (('Test', 'test'), ('Run', 'run_id'), ('Source', 'source'), ('Operator', 'run_operator'),
             ('Article', 'article'), ('Specification', 'specification'), ('Started', 'run_start'),
             ('Levels', 'run_level_times'), ('At full level', 'run_full_level'), ('Outcome', 'outcome'), ('Against its tolerances', 'run_judgment'),
             ('What the record lacked', 'missing'))

#: how the window reads data, kept across selections: the stage or the flat plot, the
#: component of complex data, and what is drawn with it (a specification's limits, a
#: table's arrows and sensors). The axes' scales are chosen on the plot, not here.
PREFS = {'flat': False, 'component': 'magnitude', 'line': None,
         'projection': False, 'shape_view': None, 'limits': True,
         'values_dofs': 'all', 'values_form': 'shapes', 'arrows': False, 'arrow_role': 'all',
         'drive': None,
         'sensors': True,
         'averaging': None, 'truncation': None,
         'environment': None, 'table_view': 'channels', 'tone': None, 'sine_reading': 'curves',
         'quantity': None, 'coherence_reading': 'curves', 'every_pair': False,
         'element_color': 'stress:von_mises', 'element_max': None}

TABLE_VIEWS = ('channels', 'response', 'reference')


class _Asked:
    """A yes or no preference that remembers whether the drawing depended on it: the bar
    offers 3D and 2D, and Limits, only where each changes what is drawn. A measurement
    against its requirement is one plot whichever is chosen, and data on a geometry
    draws no limits."""

    def __init__(self, value: Any) -> None:
        self.value: bool = bool(value)
        self.asked: bool = False

    def __bool__(self) -> bool:
        self.asked = True
        return self.value


def _table_views(table: Any, prefs: dict[str, Any]) -> tuple[list[str], str | None, list[str], str]:
    """(environments, the one picked, the views it holds, the one picked)
    for a channel table: the picked
    environment while it still applies, else the first; the transformation
    views only when the loop holds them."""
    loops = list(table.environments)
    environment = prefs.get('environment')
    if environment not in loops:
        environment = loops[0] if loops else None
    forms = ['channels']
    if environment is not None:
        held = table.environments[environment]
        if held.response_transformation is not None:
            forms.append('response')
        if held.reference_transformation is not None:
            forms.append('reference')
    form = prefs.get('table_view') if prefs.get('table_view') in forms else 'channels'
    return loops, environment, forms, form

#: past this many shape values the table is not offered
SHAPE_VALUES_CELL_LIMIT = 1_000_000

#: a shape set's own DOFs are marked with arrows up to this many: a
#: measured set has a few dozen, a finite element set hundreds of thousands,
#: and an arrow on every node of a mesh says nothing
ARROW_DOF_LIMIT = 2_000

#: where a shape set's values are read: every DOF, or a channel choice of the
#: table selected with it
VALUES_CHOICES = {'all': 'All DOFs', 'control': 'Control channels', 'reference': 'References',
                  'response': 'Responses', 'monitor': 'Monitors'}

VALUES_FORMS = ('shapes', 'response', 'reference')


def _picked_table(project: Any, objects: list[str]) -> tuple[str, Any] | None:
    """(name, table) of the one channel table selected; None for none, or for several."""
    from hertzforge.core.channel_table import ChannelTable

    found = [name for name in objects if isinstance(project[name], ChannelTable)]
    return (found[0], project[found[0]]) if len(found) == 1 else None


def _of_type(project: Any, objects: list[str], cls: Any) -> list[str]:
    return [name for name in objects if isinstance(project[name], cls)]


def _home(project: Any, views: list[dict], objects: list[str]) -> None:
    """The stage geometry's own view (`Geometry.view`) as `home` on every `shape3d` the
    selection shows, so a model built with Y up opens upright; none when it has no view."""
    stages = [view for view in views if view.get('view') == 'shape3d' and 'home' not in view]
    name = _stage_geometry(project, objects) if stages else None
    own = getattr(project[name], 'view', None) if name is not None else None
    if own is None:
        return
    home = {'eye': [float(v) for v in own.eye], 'up': [float(v) for v in own.up]}
    for view in stages:
        view['home'] = home


def _stage_geometry(project: Any, objects: list[str]) -> str | None:
    """The geometry the selection's stage is drawn on: the one selected, or of several
    the one the first shape set goes with. None when no geometry is selected."""
    from hertzforge.core.geometry import Geometry
    from hertzforge.core.shapes import ShapeSet

    stages = _of_type(project, objects, Geometry)
    if len(stages) > 1:
        for name in _of_type(project, objects, ShapeSet):
            found = stage_for(project, name, objects)
            if found is not None:
                return found
    return stages[0] if stages else None


def _values_view(project: Any, name: str, shapes: Any, prefs: dict[str, Any],
                 table: str | None = None) -> tuple[dict | None, list[str]]:
    """A shape set's values table in the form the bar's drop-down says, at every DOF or, with
    the channel `table` selected beside it, at the choice of its channels the other says
    (`core.tables.shape_values` through `Project._shape_dofs`); or None and why."""
    from hertzforge.core.tables import shape_values

    choice, form = prefs['values_dofs'], prefs['values_form']
    if table is None or choice not in _values_choices(project[table]):
        choice = 'all'
    try:
        dofs = project._shape_dofs(name, None if choice == 'all' else choice, table)
        headers, rows = shape_values(shapes, dofs, form)
    except ValueError as why:
        return None, [f'shape values: {why}']
    title = {'shapes': f'{name}, shapes',
             'response': f'{name}, response transformation',
             'reference': f'{name}, reference transformation'}[form]
    notes: list[str] = []
    if dofs is not None:
        held = set(shapes.coordinate)
        missing = [dof for dof in dofs if dof not in held]
        notes.append(f'{len(dofs)} {VALUES_CHOICES.get(choice, choice).lower()}'
                     + (f', {len(missing)} not in the set' if missing else ''))
    return v.table(title, headers, rows), notes


def _values_choices(table: Any) -> list[str]:
    """Where a shape set's values can be read with this channel table selected beside it."""
    return ['all', *(c for c in table.choices() if c in VALUES_CHOICES and c != 'all')]


def _arrow_role(table: Any, prefs: dict[str, Any]) -> str:
    """The channel choice the arrows are drawn for: `prefs.arrow_role` while the table
    holds such channels, else every channel."""
    role = prefs.get('arrow_role', 'all')
    return role if role in table.choices() else 'all'


def _picked_channels(objects: list[str], records: dict[str, list[int]],
                     table: tuple[str, Any] | None) -> list[int] | None:
    """The rows of the channels picked inside a selected channel table, or None when
    the table is whole: only their arrows are drawn."""
    if table is None or table[0] not in objects:
        return None
    rows = sorted({int(i) for i in records.get(table[0], [])
                   if 0 <= int(i) < table[1].num_channels})
    return rows or None


def _arrow_dofs(project: Any, objects: list[str], table: tuple[str, Any] | None,
                role: str = 'all', only: list[int] | None = None
                ) -> tuple[list[str], list[bool]]:
    """The DOFs the arrows mark and whether each points in: the channel
    table's channels in `role` (`ChannelTable.chosen`), or the rows `only` when channels
    are picked inside it, a force or a drive pointing in,
    else the selected shape set's DOFs when it has no more than `ARROW_DOF_LIMIT` of them."""
    from hertzforge.core.report import EXCITATION_QUANTITIES
    from hertzforge.core.shapes import ShapeSet

    if table is not None:
        _name, obj = table
        strings, types = obj.dof_strings(), obj.types()
        rows = [i for i in (obj.chosen(role) if only is None else only)
                if str(obj['node'][i]).strip() and str(obj['direction'][i]).strip()]
        return [strings[i] for i in rows], [types[i] in EXCITATION_QUANTITIES for i in rows]
    sets = _of_type(project, objects, ShapeSet)
    if len(sets) == 1:
        dofs = project[sets[0]].coordinate
        if len(dofs) <= ARROW_DOF_LIMIT:
            return [str(dof) for dof in dofs], []
    return [], []


def _marks(project: Any, views: list[dict], objects: list[str], prefs: dict[str, Any],
           records: dict[str, list[int]] | None = None) -> list[str]:
    """DOF arrows and sensors over every stage the selection shows, in the
    geometry's coordinates: the arrows as solids that stay put (`arrows` on the
    `shape3d`) as `project.dof_arrows` draws them, the sensors as solids
    that move with their nodes (`bodies`) as `project.sensors` draws
    them, both for the channel table selected with the geometry. A table and a geometry
    selected and nothing else always have the arrows drawn, for the channels `prefs.arrow_role` chooses, or for the channels picked inside the table
    when some are. Returns the notes."""
    stages = [view for view in views if view.get('view') == 'shape3d']
    geometry_name = _stage_geometry(project, objects) if stages else None
    if geometry_name is None:
        return []
    table = _picked_table(project, objects)
    picked = table is not None and len(objects) == 2
    if not (prefs['arrows'] or picked or prefs['sensors']):
        return []
    from hertzforge.core.geometry import point_extent
    from hertzforge.drawing.viz.geometry import (
        dof_arrow_length,
        dof_arrow_solids,
        dof_arrow_vectors,
    )
    from hertzforge.drawing.viz.sensors import rows_of, sensor_bodies

    geometry = project[geometry_name]
    xyz = np.asarray(geometry.node_xyz, dtype=float).reshape(-1, 3)
    notes: list[str] = []
    if prefs['arrows'] or picked:
        only = _picked_channels(objects, records or {}, table)
        role = _arrow_role(table[1], prefs) if table is not None and only is None else 'all'
        dofs, into = _arrow_dofs(project, objects, table, role, only)
        into = into or [False] * len(dofs)
        if dofs or picked:
            hits = dof_arrow_vectors(geometry, dofs)
            drawn = [(i, hit) for i, hit in zip(into, hits, strict=True) if hit is not None]
            labels = [dof for dof, hit in zip(dofs, hits, strict=True) if hit is not None]
            if drawn:
                length = dof_arrow_length(xyz[[hit[0] for _i, hit in drawn]], point_extent(xyz))
                for stage in stages:
                    # each its own, since converting a stage's units writes into it; a
                    # stage that draws a force of its own keeps that arrow alone
                    if 'arrows' not in stage:
                        stage['arrows'] = dof_arrow_solids(xyz, drawn, length, labels)
            said = f'{len(drawn)} DOF arrow{"s" * (len(drawn) != 1)}'
            if only is not None:
                said += f' ({len(only)} channel{"s" * (len(only) != 1)} picked)'
            elif role != 'all':
                said += f' ({VALUES_CHOICES[role].lower()})'
            if len(drawn) < len(dofs):
                said += f', {len(dofs) - len(drawn)} with no node or direction on {geometry_name}'
            notes.append(said)
    if prefs['sensors'] and table is not None:
        try:
            placed, _said = project.sensors(table[0])
        except (TypeError, ValueError):
            placed = []
        if placed:
            for stage in stages:
                ids = stage.get('node_ids')
                stage['bodies'] = sensor_bodies(
                    placed, geometry, rows_of(geometry.node_id if ids is None else ids))[0]
            notes.append(f'{len(placed)} sensors')
    return notes


#: what `prefs.averaging` may hold: the Averaging form's fields
AVERAGING_FIELDS = ('frame_length', 'overlap', 'window', 'frames', 'start', 'detrend')


def statistics_said(averaging: Any) -> str:
    """What an averaging gives a spectrum's level, in words: the degrees of freedom shown as
    two a frame, the count discounted for the overlap (Welch's, `statistical_dof`) when the
    frames share samples, and the 90 % band about the estimate at that count, such as
    '238 DOF, 225.9 with the overlap; 90 % band -0.6 / +0.7 dB'. The overlap is what makes the
    two counts differ, so it is the setting the band turns on."""
    from hertzforge.core.averaging import chi_square_factors, dof_text

    dof = averaging.statistical_dof()
    low, high = chi_square_factors(dof.equivalent, 0.90)
    counted = f'{dof.nominal} DOF'
    if abs(dof.equivalent - dof.nominal) > 0.05:
        counted += f', {dof_text(dof.equivalent)} with the overlap'
    return (f'{counted}; 90 % band {10 * np.log10(low):+.1f} / {10 * np.log10(high):+.1f} dB')


def averaging_drawn(project: Any, name: str, draft: dict[str, Any]
                    ) -> tuple[list[dict] | None, str]:
    """(regions, note) for an averaging drawn on the time history `name`: what
    `draft` holds of the Averaging form's fields, the history's own for the rest
    (`ops_settings.averaging_regions`: each frame with its window and its row,
    then the span that drags them). No regions, and why, when it cannot be drawn."""
    from hertzforge.core.averaging import Averaging

    from .ops_settings import averaging_regions

    history = project[name]
    held = history.averaging
    stored = {} if held is None else {field: getattr(held, field) for field in AVERAGING_FIELDS}
    fields = {'frame_length': 4096, 'overlap': 0.5, 'window': 'hann', 'frames': 1,
              'start': 0.0, 'detrend': 'none', **stored, **draft}
    try:
        averaging = Averaging(int(fields['frame_length']), float(fields['overlap']),
                              fields['window'], int(fields['frames']), float(fields['start']),
                              fields['detrend'], start_set=True)
        rate = float(history.sample_rate)
    except (TypeError, ValueError) as error:
        return None, f'averaging not drawn: {error}'
    most = averaging.most_frames(len(history.abscissa), rate)
    # the line spacing is what the frame length is chosen for, and nothing else on the form
    # says it before the averaging is stored
    said = (f'{averaging.frames} frame{"s" * (averaging.frames != 1)} of '
            f'{averaging.frame_length / rate:g} s, lines {rate / averaging.frame_length:.4g} Hz '
            f'apart; {statistics_said(averaging)}')
    if averaging.frames > most:
        said += f'; only {most} fit from {averaging.start:g} s'
    return averaging_regions(name, history, averaging), said


def _averaging(project: Any, views: list[dict], objects: list[str], prefs: dict[str, Any]
               ) -> list[str]:
    """The averaging drawn on a lone time history's own plot, the stage or
    the flat one, while its form is open: `prefs.averaging` holds what the
    form holds, typed or stored, and the frames come as `regions`
    (`averaging_drawn`). Returns the notes."""
    from hertzforge.core.data import TimeHistory

    draft = prefs.get('averaging')
    if draft is None or len(objects) != 1 or not isinstance(project[objects[0]], TimeHistory):
        return []
    regions, said = averaging_drawn(project, objects[0], draft)
    if regions is not None:
        for view in views:
            if view.get('view') in ('spectrum', 'waterfall'):
                view['regions'] = [dict(region) for region in regions]
    return [said]


def _screened(project: Any, views: list[dict], objects: list[str],
              records: dict[str, list[int]]) -> list[str]:
    """What screening found in a lone time history, marked on its own plot (`finding_regions`),
    where no form draws its averaging or its truncation there. Returns the notes."""
    from hertzforge.core.data import TimeHistory

    from .ops_specify_screen import finding_regions

    if len(objects) != 1 or not isinstance(project[objects[0]], TimeHistory):
        return []
    regions, said = finding_regions(project[objects[0]], records.get(objects[0], ()))
    drawn = [view for view in views if view.get('view') in ('spectrum', 'waterfall')
             and view['x']['label'] == 'Time' and not view.get('regions')]
    if not regions or not drawn:
        return []
    for view in drawn:
        view['regions'] = [dict(region) for region in regions]
    return [said] if said else []


def _events_marked(project: Any, views: list[dict], objects: list[str]) -> None:
    """The events marked on a lone time history, on its own plot, as the operation that marks
    them draws them; none where a form draws its averaging or its truncation there."""
    from hertzforge.core.data import TimeHistory

    history = project[objects[0]] if len(objects) == 1 else None
    if not isinstance(history, TimeHistory) or not history.shocks:
        return
    begins = float(history.abscissa[0])
    for view in views:
        if view.get('view') in ('spectrum', 'waterfall') and view['x']['label'] == 'Time' and all(
                each['kind'] not in ('frame', 'cut', 'span') for each in view.get('regions') or ()):
            found = view.get('regions') or []
            above = 1 + max((each.get('level', 0) for each in found), default=-1)
            view['regions'] = [*found, *(
                v.region(begins + each.start, begins + each.stop, 'segment', f'Event {k}, marked',
                         level=above) for k, each in enumerate(history.shocks, 1))]


#: what `prefs.truncation` may hold: the Truncation form's fields
TRUNCATION_FIELDS = ('start', 'stop')


def truncation_drawn(project: Any, name: str, draft: dict[str, Any]
                     ) -> tuple[list[dict] | None, str]:
    """(regions, note) for a truncation drawn on the time history `name`:
    what `draft` holds of the Truncation form's fields, the history's own
    span for the rest, or the whole record when it has none
    (`ops_settings.truncation_regions`: the ends it cuts, then the span it
    keeps, which is dragged). No regions, and why, when it cannot be drawn."""
    from hertzforge.core.truncate import Truncation

    from .ops_settings import truncation_regions, truncation_said

    history = project[name]
    held = history.truncation or history.suggest_truncation()
    first, last = float(history.abscissa[0]), float(history.abscissa[-1])
    try:
        truncation = Truncation(float(draft.get('start', held.start)),
                                float(draft.get('stop', held.stop)))
    except (TypeError, ValueError) as error:
        return None, f'truncation not drawn: {error}'
    if truncation.start < first or truncation.stop > last:
        return None, (f'truncation not drawn: {name} runs from {low_to_high(first, last, ' s'):g} '
                      f's, and '
                      f'the span {low_to_high(truncation.start, truncation.stop):g} s is not '
                      f'inside it')
    return truncation_regions(name, history, truncation), truncation_said(history, truncation)


def _truncation(project: Any, views: list[dict], objects: list[str], prefs: dict[str, Any]
                ) -> list[str]:
    """The truncation drawn on a lone time history's own plot, the stage or
    the flat one, while its form is open: `prefs.truncation` holds what the
    form holds, typed or stored, and the cut ends and the kept span come as
    `regions` (`truncation_drawn`). Returns the notes."""
    from hertzforge.core.data import TimeHistory

    draft = prefs.get('truncation')
    if draft is None or len(objects) != 1 or not isinstance(project[objects[0]], TimeHistory):
        return []
    regions, said = truncation_drawn(project, objects[0], draft)
    if regions is not None:
        for view in views:
            if view.get('view') in ('spectrum', 'waterfall'):
                view['regions'] = [dict(region) for region in regions]
    return [said]


def _shapes_shown(project: Any, name: str, picks: list[int],
                  prefs: dict[str, Any] | None = None, geometry: str | None = None,
                  table: str | None = None) -> tuple[list[dict], list[str]]:
    """A shape set's views, one at a time, its verb in the action table choosing. Alone: the
    mode table, the auto-MAC or the values, which a channel `table` selected with it reads
    at its channels. On the `geometry` selected with it: the modes animated, or the auto-MAC
    with the stage its squares animate, which the shell draws once one is picked. Modes
    picked in the tree limit every view to those modes."""
    from .ops_project import _shape_view, mac_views

    obj = project[name]
    prefs = {**PREFS, **(prefs or {})}
    picked = sorted({int(i) for i in picks if 0 <= int(i) < obj.num_shapes})
    count = int(obj.num_shapes) * len(obj.coordinate)
    notes = [f'mode {picked[0] + 1} picked' if len(picked) == 1 else
             f'{len(picked)} modes picked'] if picked else []
    offered = ('animate', 'mac') if geometry else ('values',) if table else ('table', 'mac',
                                                                              'values')
    frame = prefs['shape_view'] if prefs['shape_view'] in offered else offered[0]
    if frame == 'animate':
        return [_shape_view(project, name, geometry, picked or None)], notes
    if frame == 'mac':
        paired = mac_views(project, name, name, picked or None, picked or None, geometry)
        selected = next((view for view in paired if view['view'] == 'shape3d'), None)
        matrix = [view for view in paired if view['view'] == 'matrix']
        if selected is None:
            return matrix, notes
        # a square picked animates its row mode with its column mode overlaid;
        # the shell leaves the overlay off on the diagonal
        stage = _shape_view(project, name, geometry, picked or None)
        stage['overlays'] = selected['overlays']
        stage['overlay_phase'] = selected['overlay_phase']
        return [stage, *matrix], notes
    if frame == 'values' and count > SHAPE_VALUES_CELL_LIMIT:
        notes.append(f'{count:,} shape values, too many for a table')
        frame = 'table'
    if frame == 'table':
        (listed,) = _run(project, 'project.table', object=name)
        if picked and len(listed['rows']) == obj.num_shapes:
            listed['rows'] = [listed['rows'][k] for k in picked]
            if 'edit' in listed:
                listed['edit']['rows'] = [k + 1 for k in picked]
        return [listed], notes
    values, said = _values_view(project, name, obj, prefs, table)
    notes += said
    if values is None:
        return [], notes
    if picked and len(values['columns']) == obj.num_shapes + 1:
        keep = [0] + [k + 1 for k in picked]
        values['columns'] = [values['columns'][i] for i in keep]
        values['rows'] = [[row[i] for i in keep] for row in values['rows']]
    elif picked and len(values['rows']) == obj.num_shapes:
        values['rows'] = [values['rows'][k] for k in picked]
    return [values], notes


def _matched_stages(project: Any, objects: list[str]) -> tuple[str, str, str] | None:
    """(the matched modes, the first set's geometry, the second's) when the selection is a
    Matched Modes object with every geometry its two sets are on; None for anything else."""
    from hertzforge.core.geometry import Geometry
    from hertzforge.core.matches import MatchedModes
    from hertzforge.core.shapes import ShapeSet

    matched, stages = (_of_type(project, objects, cls) for cls in (MatchedModes, Geometry))
    if len(matched) != 1 or not stages or len(objects) != 1 + len(stages):
        return None
    held = project[matched[0]]
    if not all(isinstance(project.get(name), ShapeSet) for name in (held.first, held.second)):
        return None
    homes = [stage_for(project, name, objects) for name in (held.first, held.second)]
    if None in homes or set(homes) != set(stages):
        return None
    return matched[0], homes[0], homes[1]


def _matched_shown(project: Any, name: str, picks: list[int],
                   homes: tuple[str, str] | None = None) -> tuple[list[dict], list[str]]:
    """Matched modes: the table of pairs, and on the geometries `homes` selected with them
    the pairs overlaid, each second-set mode over its first-set mode.
    Pairs picked in the tree are the ones drawn and listed."""
    from .mode_pairs import matched_stage

    obj = project[name]
    picked = sorted({int(i) for i in picks if 0 <= int(i) < len(obj.pairs)})
    table = _run(project, 'project.table', object=name)
    if picked and table and len(table[0]['rows']) == len(obj.pairs):
        table[0]['rows'] = [table[0]['rows'][k] for k in picked]
        if 'edit' in table[0]:
            table[0]['edit']['rows'] = [k + 1 for k in picked]
    notes = [f'pair {picked[0] + 1} picked' if len(picked) == 1 else
             f'{len(picked)} pairs picked'] if picked else []
    pairs = [obj.pairs[k] for k in picked] if picked else list(obj.pairs)
    if homes is None or not pairs:
        return table, notes
    # a second set on a geometry of its own is drawn there, laid over the first's
    two = homes[0] != homes[1]
    try:
        compared = project.compared_sets(obj.first, obj.second)[:2] if two else None
    except ValueError:
        compared = None
    stage = matched_stage(project[homes[0]], f'{obj.first} and {obj.second} matched',
                          project[obj.first], project[obj.second], pairs, obj.second,
                          column_geometry=project[homes[1]] if two else None,
                          compared=compared)
    return [stage, *table], notes


def _alone(project: Any, name: str, picks: list[int],
           prefs: dict[str, Any] | None = None) -> tuple[list[dict], list[str]]:
    """One object as the window shows it; (views, notes)."""
    from hertzforge.core.channel_table import ChannelTable
    from hertzforge.core.geometry import Geometry
    from hertzforge.core.matches import MatchedModes
    from hertzforge.core.shapes import ShapeSet

    obj = project[name]
    if isinstance(obj, Geometry):
        return _run(project, 'project.view_geometry', geometry=name), []
    if isinstance(obj, ShapeSet):
        return _shapes_shown(project, name, picks, prefs)
    if isinstance(obj, ChannelTable):
        # the table itself, typed into, with the Control column of the
        # picked loop, or one of that loop's transformations in its place
        from hertzforge.core.tables import transformation_table

        from .ops_sheets import channel_table

        prefs = {**PREFS, **(prefs or {})}
        _loops, environment, _forms, form = _table_views(obj, prefs)
        notes = [f'{len(picks)} channels picked'] if picks else []
        if form == 'channels':
            return [channel_table(project, name, environment=environment)], notes
        headers, rows = transformation_table(obj, environment, form)
        return [v.table(f'{name}: {environment}, {form} transformation', headers, rows)], notes
    if isinstance(obj, MatchedModes):
        return _matched_shown(project, name, picks)
    from hertzforge.core.photos import Photos
    from hertzforge.core.sine import SineLevelSet, SineSweepSpecification

    if isinstance(obj, Photos):
        # every photo, or the picked ones, stacked
        shown = [i for i in sorted(set(picks)) if i < obj.num_photos] or range(obj.num_photos)
        views = [v.image(obj.names[i], obj.formats[i], obj.images[i]) for i in shown]
        count = len(views)
        return views, [f'{count} photo{"s" * (count != 1)}'] if picks else []
    if isinstance(obj, SineSweepSpecification):
        return _sine(project, name, None, {name: picks}, {**PREFS, **(prefs or {})})
    if isinstance(obj, SineLevelSet):
        return _sine(project, None, name, {name: picks}, {**PREFS, **(prefs or {})})
    from hertzforge.core.data import TimeComparison

    if isinstance(obj, TimeComparison):
        return _comparison_shown(project, name, picks), []
    if _is_data(obj):
        prefs = {**PREFS, **(prefs or {})}
        component = prefs['component']
        if prefs['flat'] and prefs['coherence_reading'] == 'map' and _is_coherence(obj):
            return [_coherence_map(name, obj, picks)], []
        if picks and prefs['flat']:
            return _run(project, 'project.plot', data=name, records=picks_text(picks),
                        component=component, limits=bool(prefs['limits'])), _drive_notes(obj, picks)
        if picks:
            from .waterfalls import waterfall_view

            # the sub-items picked on the stage, as the whole object is: 3D is the choice
            # the bar shows, picks or none (Brandon, 2026-11-14)
            view = waterfall_view(name, obj, component=component,
                                  quantity=prefs['quantity'] or '', records=sorted(set(picks)),
                                  shade_limits=bool(prefs['limits']))
            _faced([view], obj)
            return [view], _drive_notes(obj, picks)
        if prefs['flat'] and prefs['every_pair'] and _is_whole_matrix(obj):
            return [_every_pair(name, obj, component)], []
        if prefs['flat']:
            # the flat plot draws every record
            return _run(project, 'project.plot', data=name,
                        records=picks_text(list(range(int(obj.num_records)))),
                        component=component, limits=bool(prefs['limits'])), []
        views = _run(project, 'project.waterfall', data=name, component=component,
                     quantity=prefs['quantity'] or '', limits=bool(prefs['limits']))
        _faced(views, obj)
        return views, []
    from hertzforge.core.article_model import ArticleModel
    from hertzforge.core.element_shapes import ElementShapeSet
    from hertzforge.core.element_stress import ElementStress, StressComparison
    from hertzforge.core.report import Report
    from hertzforge.core.run_record import RunRecord
    from hertzforge.core.test_setup import TestSetup

    if isinstance(obj, ElementShapeSet):
        return _element_table(name, obj, picks)
    if isinstance(obj, (ElementStress, StressComparison)):
        from .ops_element_stress import stress_views

        return stress_views(project, name), []
    if isinstance(obj, Report):
        blocks = len(getattr(obj, 'blocks', ()) or ())
        return [v.reading(name, [
            v.row('Report', getattr(obj, 'title', '') or name, None, 'info'),
            v.row('Blocks', float(blocks), '', 'info'),
            v.row('Edited in', 'the Report workspace', None, 'info')])], []
    if isinstance(obj, RunRecord):
        from hertzforge.report.run_records import field_value

        with project_details.reading(project.details):
            return [v.reading(name, [
                v.row(label, field_value(obj, field) or '', None,
                      'warn' if field == 'outcome' and obj.outcome != 'completed' else 'info')
                for label, field in RUN_FACTS])], []
    if isinstance(obj, ArticleModel):
        return [_article_model(name, obj)], []
    if isinstance(obj, TestSetup):
        origin = obj.origin.get('standing') or {}
        words = str(origin.get('words') or '') if isinstance(origin, Mapping) else ''
        held = obj.describe()
        return [v.reading(name, [
            v.row('Title', obj.title or name, None, 'info'),
            v.row('Holds', held[:1].upper() + held[1:], None, 'info'),
            *([v.row('Where it stands', words, None, 'info')] if words else []),
            *([v.row('Notes', obj.notes, None, 'info')] if obj.notes else []),
            v.row('Opened in', 'the setup of its test, in Acquire & Control', None, 'info')])], []
    from hertzforge.core.derivation import DerivationRecord
    from hertzforge.core.environment import Environment

    if isinstance(obj, Environment):
        return _environment(name, obj), []
    if isinstance(obj, DerivationRecord):
        return _derivation(name, obj), []
    of_component = _of_component(project, name, obj)
    if of_component:
        return of_component, []
    return [], [f'{name} ({_kind(obj).replace("_", " ")}) has no view of its own here yet']


def _of_component(project: Any, name: str, obj: Any) -> list[dict]:
    """A component, a region or a map to one, as the operation that made it shows it; none for an
    object of another kind."""
    from hertzforge.core.component import Component, Region
    from hertzforge.core.component_map import ComponentMap

    from .ops_specify_component import _component_views, _region_views
    from .ops_specify_map import map_views

    views = {Component: _component_views, Region: _region_views, ComponentMap: map_views}
    return views[type(obj)](project, name) if type(obj) in views else []


def _environment(name: str, life: Any) -> list[dict]:
    """A service life to look at: its events, what describes each, and what was issued. It is
    changed in the Specify workspace."""
    from hertzforge.core.ranges import lasting_whole

    events = [[each['name'], each['kind'].replace('_', ' '), lasting_whole(each['duration_s']),
               str(each['occurrences']), each['location'] or 'not stated',
               ', '.join(source['object'] for source in each['sources']) or 'none yet']
              for each in life.events]
    issued = [[each['name'], each['event'], last['revision'], last['by'], last['specification']]
              for each in life.specifications for last in [each['revisions'][-1]]]
    views = [v.table(f'{name}: events of the life', (
        'Event', 'Kind', 'Lasts each time', 'Times in the life', 'Where', 'Sources'), events)]
    if issued:
        views.append(v.table(f'{name}: specifications issued', (
            'Specification', 'Event', 'Latest revision', 'Issued by', 'Object'), issued))
    rests = life.rests_on
    return [*views, v.reading(name, [
        *([v.row('Rests on', f'the environment {rests["environment"]}, the component '
                 f'{rests["component"]["name"]} and the map {rests["map"]["name"]}', None, 'info')]
          if rests else []),
        v.row('Edited in', 'the Specify workspace', None, 'info')])]


def _derivation(name: str, record: Any) -> list[dict]:
    """A derivation to look at: what each step did, in order."""
    from hertzforge.report.labels import title_of

    steps = [[str(k + 1), title_of(step['operation']) or 'Recorded by hand',
              ', '.join(each['name'] for each in step['produced']), step['note']]
             for k, step in enumerate(record.steps)]
    return [v.table(f'{name}: steps', ('Step', 'What was done', 'What it made', 'Note'), steps),
            v.reading(name, [
                v.row('Of', f'{record.environment}, event {record.event}', None, 'info'),
                v.row('State', f'Issued, revision {record.revision}' if record.frozen
                      else 'Not issued yet', None, 'info'),
                v.row('Edited in', 'the Specify workspace', None, 'info')])]


def _article_model(name: str, held: Any) -> dict:
    """An article model in a few rows; its own page reads it whole through the
    `article_model.*` requests. One that was altered is refused, and nothing
    else of it is said."""
    from hertzforge.core.article_model_reading import made_words, timeline

    if held.refusal is not None:
        return v.reading(name, [v.row('Refused', held.refusal, None, 'fail')])
    model = held.read()
    identity = model.header['identity']
    try:
        verdict = timeline(held.checks())['verdict_words'] or 'Not checked'
    except ValueError as error:
        verdict = f'The check ledger is refused: {error}'
    return v.reading(name, [
        v.row('Design', identity['design']['name'], None, 'info'),
        v.row('Unit', identity.get('unit', {}).get('serial', 'Not stated'), None, 'info'),
        v.row('Made', made_words(model), None, 'info'),
        v.row('Levels', float(len(model.levels)), '', 'info'),
        v.row('Last Check', verdict, None, 'info'),
        v.row('Content Hash', model.content_hash, None, 'info')])


def _comparison_shown(project: Any, name: str, picks: list[int], geometry: str = '',
                      fem: str = '') -> list[dict]:
    """A saved time comparison: the stations picked under it in the tree drawn over each
    other, every station on the stage, its scores, and on the test's `geometry` selected with
    it the scores there, over the model `fem` when that is selected too."""
    return _run(project, 'project.time_comparison', comparison=name, geometry=geometry, fem=fem,
                records=picks_text(sorted(set(picks))) if picks else '')


def _element_table(name: str, held: Any, picks: list[int]) -> tuple[list[dict], list[str]]:
    """A strain/stress set selected without its geometry: the modes it holds, those picked in
    the tree or every one, and how much it was read at."""
    from .ops_element_shapes import size_rows

    picked = sorted({int(i) for i in picks if 0 <= int(i) < held.num_shapes})
    rows = [[str(k + 1), f'{held.frequency[k]:.4f}', f'{100.0 * held.damping[k]:.3f}']
            for k in picked or range(held.num_shapes)]
    return [v.table(name, ['Mode', 'Frequency [Hz]', 'Damping [%]'], rows),
            v.reading(f'{name}: what it holds', size_rows(held))], []


def _sine(project: Any, spec_name: str | None, levels_name: str | None,
          records: dict[str, list[int]], prefs: dict[str, Any]) -> tuple[list[dict], list[str]]:
    """A sine specification, extracted levels, or both together: one tone at a time (the
    bar's drop-down,
    `prefs['tone']`), the levels at each control channel over the tone's
    requirement and limits, and with both objects the Level Error reading
    (`prefs['sine_reading']` 'bars'): each channel's signed RMS deviation
    in dB. The rows under either object are its control DOFs, and picks on
    them restrict the reading. Without `prefs['flat']` the reading is the
    stage: frequency across, time receding, amplitude up."""
    from hertzforge.core.compliance import SINE_ERROR_DB

    from .ops_sine_shock import sine_dofs, sine_error_rows, sine_lines

    spec = project[spec_name] if spec_name else None
    level_set = project[levels_name] if levels_name else None
    tones = [tone.name for tone in spec.tones] if spec is not None else list(level_set.tone_names)
    if not tones:
        return [], [f'{spec_name or levels_name} holds no tone']
    tone = prefs.get('tone') if prefs.get('tone') in tones else tones[0]
    picked: list[str] = []
    for name, obj in ((spec_name, spec), (levels_name, level_set)):
        if obj is None:
            continue
        dofs = sine_dofs(obj)
        picked += [dofs[i] for i in sorted(set(records.get(name, []))) if i < len(dofs)
                   and dofs[i] not in picked]
    dofs = picked or None
    levels = list(level_set.levels) if level_set is not None else []
    if spec is not None:
        levels = [level for level in levels if level.tone in tones]
    notes: list[str] = []
    if level_set is not None and spec is not None and not levels:
        notes.append(f'{levels_name} holds no tone of {spec_name} ({", ".join(tones)})')
    where = f' at {", ".join(dofs)}' if dofs else ''
    if not prefs.get('flat'):
        # The default reading of a sweep: the stage, frequency across, time
        # receding, amplitude up; the bar's Flat is the per-channel plot
        from .sine_stage import sine_stage

        if spec is not None and levels:
            shown = [level for level in levels if level.tone == tone]
            what = (f'{tone}{where}: {len(shown)} level{"s" * (len(shown) != 1)} against the '
                    f'requirement of {spec_name}')
        elif spec is not None:
            what = f'{tone}{where}: the requirement of {spec_name}'
        else:
            what = f'{tone}{where}: the extracted level'
        stage = sine_stage(spec, levels, tone, dofs, title=what)
        if stage is None:
            return [], notes + [f'nothing to draw for {tone}{where}']
        if prefs.get('sine_reading') == 'bars' and spec is not None and levels:
            try:
                rows = sine_error_rows(spec, levels, SINE_ERROR_DB, dofs)
            except ProtocolError as error:
                return [stage], notes + [str(error)]
            return [stage, v.reading(f'Level Error of {levels_name} against {spec_name}', rows)], notes
        return [stage], notes
    if spec is not None and levels and prefs.get('sine_reading') == 'bars':
        try:
            rows = sine_error_rows(spec, levels, SINE_ERROR_DB, dofs)
        except ProtocolError as error:
            return [], [str(error)]
        return [v.reading(f'Level Error of {levels_name} against {spec_name}', rows)], notes
    lines, unit = sine_lines(spec, tone, levels, dofs)
    if not lines:
        return [], notes + [f'nothing to draw for {tone}{where}']
    if spec is None:
        what = f'{tone}{where}: the extracted level'
    elif levels:
        shown = [level for level in levels if level.tone == tone]
        what = (f'{tone}{where}: {len(shown)} level{"s" * (len(shown) != 1)} against the '
                f'requirement of {spec_name}')
    else:
        what = f'{tone}{where}: the requirement of {spec_name}'
    view = v.spectrum(what, v.axis('Frequency', 'Hz', 'log'), v.axis('Amplitude', unit, 'log'),
                      lines, link='frequency')
    return [view], notes


def _sine_pair(project: Any, first: str, second: str) -> tuple[str, str] | None:
    """(specification, level set) when the two are one of each, else None."""
    from hertzforge.core.sine import SineLevelSet, SineSweepSpecification

    a, b = project[first], project[second]
    if isinstance(a, SineSweepSpecification) and isinstance(b, SineLevelSet):
        return first, second
    if isinstance(b, SineSweepSpecification) and isinstance(a, SineLevelSet):
        return second, first
    return None


def _is_coherence(obj: Any) -> bool:
    from hertzforge.core.data import Coherence, MultipleCoherence

    return isinstance(obj, (Coherence, MultipleCoherence))


def _is_whole_matrix(obj: Any) -> bool:
    """Whether this is a specification holding every pair of two or more controls, each once,
    as a reference matrix is stored."""
    from hertzforge.core.data import Specification

    if not isinstance(obj, Specification) or obj.reference_dof is None:
        return False
    rows, columns = [str(d) for d in obj.response_dof], [str(d) for d in obj.reference_dof]
    held = set(zip(rows, columns, strict=True))
    controls = set(rows)
    return (len(controls) > 1 and controls == set(columns)
            and len(rows) == len(held) == len(controls) ** 2)


def _every_pair(name: str, obj: Any, component: str) -> dict:
    """Every pair of a matrix on one flat view, for the grid that draws each in a cell of its
    own: the accelerations and the rotations of a table have no axis in common, and a plot
    leaves the smaller group out. The axis names a unit where all have one, and each curve
    carries its own."""
    import hertzforge as hz
    from hertzforge.drawing.viz.waterfall import waterfall_arrays, waterfall_groups

    from .ops_project import _curve
    from .waterfalls import axes

    lines: dict[int, dict] = {}
    units, across, up = [], None, None
    for key, records in waterfall_groups(obj):
        arrays = waterfall_arrays(obj, records, quantity=key, unit_system=hz.SI, exponents=False,
                                  component=component, scene_budget=sys.maxsize)
        x_axis, y_axis = axes(obj, records[0], component, arrays)
        across, up = across or x_axis, up or y_axis
        units.append(y_axis['unit'])
        for record, (x, y) in zip(arrays['drawn'], arrays['curves'], strict=True):
            lines[record] = {**_curve(obj.record_label(record), 'measured', obj, x, y, component),
                             'unit': y_axis['unit']}
    return v.spectrum(name, across, {**up, 'unit': units[0] if len(set(units)) == 1 else None},
                      [lines[k] for k in sorted(lines)])


def _coherence_map(name: str, obj: Any, picks: list[int]) -> dict:
    """A coherence on the flat plot as a map (`prefs['coherence_reading']`
    'map'): frequency across, a row per record (those picked, or every one),
    the coherence as color on 0 to 1, every line sent with the edges of its
    bin (`views.drawn_edges`, the object's own bands when it has them), so
    the shell draws each across its own bin on a linear or log axis. A
    single line has no bin and is sent without edges. What the report's coherence
    figure shows. A value outside 0 to 1 is estimation scatter and is held
    to the scale's ends; a NaN is left for the shell to leave blank."""
    import hertzforge as hz
    from hertzforge.drawing.viz.waterfall import waterfall_arrays

    from .waterfalls import axes

    rows = _picked_records(obj, picks)
    values = np.asarray(obj.ordinate, dtype=float)[rows].real
    # the frequency axis opens as the same records' curves do, and the Lin/Log choice made on
    # either is kept for both
    arrays = waterfall_arrays(obj, rows, unit_system=hz.SI, exponents=False,
                              component='magnitude')
    x_axis, _ = axes(obj, rows[0], 'magnitude', arrays)
    lines = np.asarray(obj.abscissa, dtype=float)
    return v.heatmap(name, 'Channel', [obj.record_label(i) for i in rows], x_axis,
                     lines, np.clip(values, 0.0, 1.0), 'Coherence', None,
                     edges=v.drawn_edges(obj, lines))


def _faced(views: list[dict], obj: Any) -> None:
    """A coherence opens on the map, the stage seen from above with the
    channels down and frequency across; the bar's
    Curves is the perspective."""
    from hertzforge.core.data import Coherence, MultipleCoherence

    if isinstance(obj, (Coherence, MultipleCoherence)):
        for view in views:
            if view.get('view') == 'waterfall':
                view['facing'] = 'top'


#: how many records a cross-object view draws before standing down: two whole
#: surveys together are thousands of curves, and each object is then shown alone
STACK_LIMIT = 500


def _drive_notes(data: Any, picks: list[int]) -> list[str]:
    """What is wrong with the sign of the drive points among the FRFs picked."""
    from hertzforge.core.data import Frf
    from hertzforge.core.modal_fit import drive_point_signs, drive_point_warnings

    if not isinstance(data, Frf) or data.reference_dof is None:
        return []
    return drive_point_warnings(drive_point_signs(data, sorted(set(picks))))


def _picked_records(data: Any, picks: list[int]) -> list[int]:
    """The records of `data` picked in the tree, or all of them when none is."""
    picked = sorted({int(i) for i in picks if 0 <= int(i) < int(data.num_records)})
    return picked or list(range(int(data.num_records)))


def _picked_data(project: Any, names: list[str], records: dict[str, list[int]]) -> bool:
    """Whether records are picked in a selection of several objects, all of them data:
    what `_together` compares."""
    return (len(names) > 1 and all(_is_data(project[name]) for name in names)
            and any(records.get(name) for name in names))


def _together(project: Any, names: list[str], records: dict[str, list[int]],
              prefs: dict[str, Any]) -> tuple[list[dict], list[str]] | None:
    """Data objects on one abscissa drawn together to be compared: the
    records picked in each (all of an object picked whole) on one stage, or
    on one flat plot with `prefs['flat']`, each curve named by its object.
    The objects need not be one type or share their abscissa values, only
    its quantity (frequency, time). An object whose values do not share the
    first's axis (another quantity or unit) is left out, and the note says
    so. Nothing is merged or stored. None when fewer than two of the objects
    can be drawn this way, or they hold more than `STACK_LIMIT` records
    together, and the caller shows each on its own."""
    import hertzforge as hz
    from hertzforge.drawing.viz.waterfall import drawn_span, waterfall_arrays

    from .ops_project import _curve, _limit_lines
    from .waterfalls import axes, limit_zones

    objects = [project[name] for name in names]
    if len(objects) < 2 or not all(_is_data(obj) for obj in objects):
        return None
    if len({obj.abscissa_dim for obj in objects}) != 1:
        return None
    chosen = [_picked_records(obj, records.get(name, [])) for name, obj in zip(names, objects,
                                                                                 strict=True)]
    if sum(len(picks) for picks in chosen) > STACK_LIMIT:
        return None
    component, flat = prefs['component'], bool(prefs['flat'])
    first: Any = None
    x_axis: dict = {}
    z_axis: dict = {}
    z_labels: list[str] = []
    drawn_from: list[str] = []
    apart: list[str] = []
    other = paged = 0
    lines: list[dict] = []
    labels: list[str] = []
    curves: list[tuple[Any, Any]] = []
    zones: list[dict] = []
    for name, data, picks in zip(names, objects, chosen, strict=True):
        arrays = waterfall_arrays(data, picks, unit_system=hz.SI, exponents=False,
                                  component=component)
        if not arrays['drawn']:
            apart.append(name)
            continue
        x, z = axes(data, arrays['drawn'][0], component, arrays)
        if first is None:
            first, x_axis, z_axis = data, x, z
        elif (x['label'], x['unit'], z['unit']) != (x_axis['label'], x_axis['unit'],
                                                    z_axis['unit']):
            apart.append(name)
            continue
        drawn_from.append(name)
        if z['label'] not in z_labels:
            z_labels.append(z['label'])
        other += len(arrays['left_out'])
        paged += len(picks) - len(arrays['left_out']) - len(arrays['drawn'])
        if not flat and prefs['limits'] and component == 'magnitude':
            zones += limit_zones(data, arrays['drawn'], len(labels))
        for record, (cx, cz) in zip(arrays['drawn'], arrays['curves'], strict=True):
            label = f'{name}: {data.record_label(record)}'
            if flat:
                lines.append(_curve(label, 'measured', data, cx, cz, component))
            else:
                labels.append(label)
                curves.append((cx, cz))
        if flat and prefs['limits'] and component == 'magnitude':
            lines += [{**line, 'name': f'{name}: {line["name"]}'}
                      for line in _limit_lines(data, arrays['drawn'], project, name)]
    if len(drawn_from) < 2:
        return None
    z_axis = {**z_axis, 'label': ' / '.join(z_labels)}
    title = ' + '.join(dict.fromkeys(drawn_from))
    notes = [f'{len(drawn_from)} objects on one {"plot" if flat else "stage"}']
    if apart:
        notes.append(f'{", ".join(apart)} left out: not on the axis of {drawn_from[0]}')
    if other:
        notes.append(f'{other} record{"s" * (other != 1)} of another quantity left out')
    if paged:
        notes.append(f'{paged} record{"s" * (paged != 1)} past the first page left out')
    if flat:
        return [v.spectrum(title, x_axis, z_axis, lines)], notes
    limits = getattr(first, 'ordinate_limits', None)
    signed = component != 'magnitude' and any(obj.ordinate.dtype.kind == 'c' for obj in objects)
    view = v.waterfall(title, x_axis, z_axis, labels, curves, drawn_span(curves),
                       z_range=None if limits is None or z_axis['scale'] == 'log' or signed
                       else limits)
    if zones:
        view['zones'] = zones
    _faced([view], first)
    return [view], notes

def _column(data: Any, picks: list[int]) -> list[int] | None:
    """The picked records as one CPSD reference column, or None: a column
    against one reference carries each response's magnitude and phase
    relative to it (`reference_matrix.column_pattern`), an honest complex
    shape; a whole CPSD has no reference chosen and the diagonal is the autos."""
    from hertzforge.core.data import autospectrum, channel_quantities

    if len(picks) < 2 or data.reference_dof is None or not np.iscomplexobj(data.ordinate):
        return None
    quantities = [channel_quantities(data.known_dim(i)) for i in picks]
    references = {(data.reference_dof[i], quantities[k][1]) for k, i in enumerate(picks)}
    if len(references) != 1:
        return None
    if all(autospectrum(data, i) for i in picks):
        return None
    kinds = [response for response, _reference in quantities]
    wanted = max(set(kinds), key=kinds.count)
    return [i for i, kind in zip(picks, kinds, strict=True) if kind == wanted]


def _matched(project: Any, first: str, second: str) -> tuple[str, Any] | None:
    """The Matched Modes object between these two sets, (name, object), or
    None."""
    from hertzforge.core.matches import MatchedModes

    return next(((name, obj) for name, obj in project.items()
                 if isinstance(obj, MatchedModes) and obj.first == first
                 and obj.second == second), None)


def _none_matched(first: str, second: str, homes: Any, error: Any
                  ) -> tuple[list[dict], list[str]]:
    """Two sets whose geometries share no node within the tolerance: how far off they
    are, said in the window and not refused. The tolerance is set beside what is shown,
    and a refusal shows nothing to set it beside."""
    from .ops_modal_plan import _report_rows

    both = homes[0][1].units_defined and homes[1][1].units_defined
    return ([v.reading(f'No node of {first} and {second} matched',
                       _report_rows(error.report, both))],
            [f'{error}. Project sets the node match tolerance'])


def _mac_stages(project: Any, sets: list[str], stages: list[str]) -> tuple[str, ...] | None:
    """The geometries two shape sets are compared on, of the `stages` selected with them:
    none for two sets on one geometry, or that one, to draw the pairs on; and for sets on
    two, both, since the comparison is made through them. None when what is selected is not
    what the two are on."""
    if apart(project, *sets):
        homes = tuple(project.geometry_for(name)[0] for name in sets)
        return homes if set(homes) == set(stages) else None
    if not stages:
        return ()
    if len(stages) > 1 or any(stage_for(project, name, [*sets, *stages]) is None
                              for name in sets):
        return None
    return (stages[0],)


def _mac(project: Any, first: str, second: str, stages: tuple[str, ...],
         prefs: dict[str, Any], records: dict[str, list[int]] | None = None
         ) -> tuple[list[dict], list[str]]:
    """Two shape sets: their MAC, of the modes picked under each (every mode
    of a set picked whole), each axis ticked by its own frequencies,
    and on the geometry selected with them (`stages`) the stage the matrix selects a pair on, the column
    mode overlaid on the row mode (`mode_pairs.paired`). Sets on two
    geometries compare after projection onto the first's DOFs
    (`Project.comparison_mac`), and `prefs['projection']` animates the
    projection on the basis geometry instead of both sets by DOF name.
    Pairs already committed to a Matched Modes object ride on the matrix
    as `matched`."""
    from hertzforge.core.correlate import NoNodeMatched

    from .mode_pairs import matched_cells, mode_axis, opening_pair, paired, picked_modes

    records = records or {}
    rows, columns = project[first], project[second]
    if not rows.num_shapes or not columns.num_shapes:
        raise refused(f'{first if not rows.num_shapes else second} has no modes')
    row_modes = picked_modes(rows, records.get(first))
    column_modes = picked_modes(columns, records.get(second))
    homes = [(name, project[name]) for name in stages]
    two = len(stages) == 2
    notes: list[str] = []
    # how the pair is projected, and how far a node may be from its match, are Project's
    # (`Project.set_projection`): the MAC is drawn the way Project sets it
    if two and prefs.get('projection'):
        try:
            views = _run(project, 'project.projection_overlay', first=first, second=second,
                         first_modes=picks_text(records.get(first) or []),
                         second_modes=picks_text(records.get(second) or []))
        except ProtocolError as error:
            if not isinstance(error.__cause__, NoNodeMatched):
                raise
            # nothing to animate: answered as the comparison answers it, with how far off
            return _mac(project, first, second, stages, {**prefs, 'projection': False},
                        records)
    else:
        from hertzforge.core.shapes import cross_mac

        with core_refusals():
            try:
                # the two sets as they are compared: one projected onto the other's DOFs
                # when they are on two geometries, for the MAC and for each pair's alignment
                ours, theirs, said, report = ((rows, columns, '', None) if first == second
                                              else project.compared_sets(first, second))
                values = rows.auto_mac() if first == second else cross_mac(ours, theirs)
            except NoNodeMatched as error:
                return _none_matched(first, second, homes, error)
        # the whole matrix is computed and the picked rows and columns read from it: a
        # pair's MAC does not depend on which other modes are compared
        values = np.asarray(values)[np.ix_(row_modes, column_modes)]
        title = (f'Auto-MAC of {first}' if first == second
                 else f'MAC of {first} Against {second}')
        matrix = v.matrix(title, mode_axis(first, rows, row_modes),
                          mode_axis(second, columns, column_modes), values, 'MAC', (0.0, 1.0))
        if two:
            # each set on its own geometry, the second's laid over the first's, both moving from
            # the start on the pair `opens` names
            views = paired(homes[0][1], matrix, rows, row_modes, columns, column_modes,
                           column_geometry=homes[1][1], compared=(ours, theirs))
            cell, opening = opening_pair(values, first, rows, row_modes, second, columns,
                                         column_modes)
            if cell is not None:
                matrix['opens'] = cell
            notes.append(f'the MAC with {said}; {first} drawn on '
                         f'{homes[0][0]} and {second} on {homes[1][0]}, Projection animates '
                         'the projection')
            notes.append(opening)
            if report is not None:
                # the projection behind the MAC is made whether or not it is animated: what
                # it matched is shown with it, as beside the Projection view
                from .ops_modal_plan import _report_rows
                views.append(v.reading(said, _report_rows(
                    report, homes[0][1].units_defined and homes[1][1].units_defined)))
        else:
            views = paired(homes[0][1] if homes else None, matrix, rows,
                           row_modes, columns, column_modes)
    for name, shapes, modes in ((first, rows, row_modes), (second, columns, column_modes)):
        if len(modes) < shapes.num_shapes and not (name == second and first == second):
            notes.append(f'{len(modes)} of the {shapes.num_shapes} modes of {name}')
    found = _matched(project, first, second)
    if found is not None:
        views[0]['matched'] = matched_cells(found[1].pairs, row_modes, column_modes)
        notes.append(f'{len(found[1].pairs)} pairs matched in {found[0]}')
    return views, notes


def _drawn_rows(geometry: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """The mesh as the shape view draws it, and each geometry node's drawn
    index (-1 when it is not drawn)."""
    drawn_rows, triangles, lines = shown_mesh(geometry)
    drawn = np.full(geometry.num_nodes, -1, dtype=np.int64)
    drawn[drawn_rows] = np.arange(drawn_rows.size)
    return drawn_rows, triangles, lines, drawn


def _played(data: Any, picks: list[int]) -> tuple[list[int], str, list[str]]:
    """The records an animation plays (`deform.animation_records`): one
    quantity, one record per DOF; the notes say what was left out."""
    from hertzforge.deform import animation_records, quantity_records

    records, quantity, other = quantity_records(data, picks or None)
    records, repeated = animation_records(data, records)
    notes = []
    if other:
        notes.append(f'{other} records of another quantity are not shown')
    if repeated:
        notes.append(repeated.lstrip(' —'))
    return records, quantity, notes


def _enveloped(data: Any, picks: list[int]) -> tuple[list[int], list[str]]:
    """The records a PSD envelope shows (`deform.envelope_records`, then
    `deform.animation_records`): autospectra of one quantity, one per DOF;
    the notes say what was left out."""
    from hertzforge.deform import animation_records, envelope_records

    records, _quantity, crossed, other = envelope_records(data, picks or None)
    records, repeated = animation_records(data, records)
    notes = []
    if crossed:
        notes.append(f'{crossed} cross records are not part of an envelope')
    if other:
        notes.append(f'{other} records of another quantity are not shown')
    if repeated:
        notes.append(repeated.lstrip(' —'))
    return records, notes


#: points each record's trace under an animation is drawn with, its peaks kept
MOTION_TRACE_POINTS = 4000
#: points the traces under an animation share when the records are many
MOTION_PLOT_POINTS = 240_000
#: the most values an animation is sent (32 MB as f32). A page played 18 million, a
#: 5-minute record of 12 channels, and died on 74 million, the same record at 20 minutes
MOTION_VALUES = 8_000_000


def _played_traces(data: Any, played: Any, abscissa: np.ndarray, values: np.ndarray) -> list[dict]:
    """The records an animation plays as the curves of the plot under it: each thinned to
    the points a plot draws, every peak kept, and inside a zoomed plot's span the samples
    themselves (`hertzforge.decimate`). Sent whole, a long record was hundreds of megabytes
    in one message and millions of points a curve, which a page cannot draw."""
    from hertzforge.decimate import peak_decimate_rows

    budget = max(64, min(MOTION_TRACE_POINTS, MOTION_PLOT_POINTS // max(1, len(played))))
    return [v.series(data.record_label(i), 'measured', x, y)
            for i, (x, y) in zip(played, peak_decimate_rows(abscissa, values, budget))]


def _frames(data_name: str, abscissa: np.ndarray, values: np.ndarray
            ) -> tuple[float, np.ndarray, list[str]]:
    """What an animation is sent of `values` (records, samples): (the time between the
    samples sent, the samples as f32, what to say about it). A clip of more than
    `MOTION_VALUES` values is sent as one sample in every few, evenly, so each frame is
    still the record at an instant, and the note says how many are left out."""
    step = float(abscissa[1] - abscissa[0]) if abscissa.size > 1 else 0.0
    every = -(-values.size // MOTION_VALUES)
    if every <= 1:
        return step, np.ascontiguousarray(values, np.float32), []
    return (step * every, np.ascontiguousarray(values[:, ::every], np.float32),
            [(f'the animation plays 1 sample in {every}: {data_name} has {values.shape[1]:,} '
              f'samples of {values.shape[0]} records, more than an animation is sent. The plot '
              'under it draws every sample where it is zoomed in, and a part of the record '
              'cut out with Truncation plays sample by sample')])


def _three_played(project: Any, objects: list[str], records: dict[str, list[int]]
                  ) -> tuple[list[dict], list[str]] | None:
    """A geometry, a shape set and modal coordinates selected together: the coordinates
    played through that set. None for any other three."""
    from hertzforge.core.data import TimeHistory
    from hertzforge.core.geometry import Geometry
    from hertzforge.core.shapes import ShapeSet

    def only(cls: Any) -> str | None:
        found = [name for name in objects if isinstance(project[name], cls)]
        return found[0] if len(found) == 1 else None

    geometry, shapes, history = only(Geometry), only(ShapeSet), only(TimeHistory)
    if not (geometry and shapes and history):
        return None
    return modal_motion_of(project, geometry, history, records.get(history, []), shapes)


def _holds_modal(project: Any, name: str) -> bool:
    """Whether a data object holds modal coordinates, which play through a shape set."""
    from hertzforge.core.validate import modal_coordinate

    return any(modal_coordinate(dof) is not None for dof in project[name].response_dof)


class _ElementPick(NamedTuple):
    """An element shape set among the objects selected, and what it is drawn with
    (`_element_pick`)."""

    name: str
    #: the modal coordinates it plays, None to swing its own modes
    history: str | None
    #: the element groups colored, as text; '' for every one it was read at
    groups: str


def _element_pick(project: Any, objects: list[str], part: dict[str, Any] | None
                  ) -> _ElementPick | None:
    """The element shape set a selection draws on its geometry selected with it, with modal
    coordinates to play when they are too, or element groups of the geometry picked to color
    those alone. It names the modes it was read at, so the shape set need not be picked,
    and picking it changes nothing. None when the selection draws something else."""
    from hertzforge.core.data import TimeHistory
    from hertzforge.core.element_shapes import ElementShapeSet
    from hertzforge.core.geometry import Geometry
    from hertzforge.core.shapes import ShapeSet

    from .verbs import part_key, picked_ids

    by_type: dict[Any, list[str]] = {}
    for name in objects:
        kind = next((cls for cls in (ElementShapeSet, TimeHistory, Geometry, ShapeSet)
                     if isinstance(project[name], cls)), None)
        by_type.setdefault(kind, []).append(name)
    if (None in by_type or len(by_type.get(ElementShapeSet, ())) != 1
            or any(len(names) > 1 for names in by_type.values())):
        return None
    name = by_type[ElementShapeSet][0]
    history = by_type.get(TimeHistory, [None])[0]
    if ShapeSet in by_type and (history is None
                                or by_type[ShapeSet][0] != _element_source(project, name)):
        # mode shapes beside the set: each is drawn on its own
        return None
    found = project.geometry_for(name)
    if found is None or found[0] != by_type.get(Geometry, [None])[0]:
        return None
    picked = picked_ids(part) if part and part_key(part) == 'group' else []
    return _ElementPick(name, history, ', '.join(str(i) for i in picked))


def _coloring_of(name: str, prefs: dict[str, Any], groups: str = '') -> dict[str, Any]:
    """`element_coloring` as the window's choices ask: `prefs.element_color`, and the top of
    the scale typed beside it, in the unit it was typed in (`prefs.element_max`)."""
    from .display_units import stress_to_si

    quantity, component = str(prefs['element_color']).split(':', 1)
    stated = prefs.get('element_max')
    top = 0.0
    if stated is not None:
        unit = str(stated.get('unit') or '')
        if quantity == 'strain' and unit:
            raise refused(f'a strain has no unit: the top of its scale is not in {unit}')
        top = float(stated['value'])
        if quantity == 'stress':
            with core_refusals():
                top = stress_to_si(top, unit)
    return element_coloring(name, quantity, component, groups, top)


def _element_stage(project: Any, name: str, picks: list[int], coloring: dict[str, Any]
                   ) -> tuple[list[dict], list[str]]:
    """An element shape set on its model, the modes picked in the tree or every one, with
    what it was read at beside it."""
    from .ops_element_shapes import element_view, read_rows

    found = project.geometry_for(name)
    if found is None:
        return [], [f'{name} has no geometry to be drawn on: link it with its model']
    held = project[name]
    picked = sorted({int(i) for i in picks if 0 <= int(i) < held.num_shapes})
    notes = [f'mode {picked[0] + 1} picked' if len(picked) == 1 else
             f'{len(picked)} modes picked'] if picked else []
    stage = element_view(project, name, picked or None, coloring['quantity'],
                         coloring['component'], f'{name} on {found[0]}',
                         color_groups=coloring['groups'], color_max=coloring['color_max'])
    return [_with_choices(stage, coloring),
            v.reading(f'{name}: what it holds', read_rows(found[1], held))], notes


def _with_choices(stage: dict, coloring: dict[str, Any]) -> dict:
    """A view's `element_values` with what its menu offers, and the one chosen."""
    from .ops_element_shapes import color_choices

    stage['element_values']['choices'] = color_choices()
    stage['element_values']['choice'] = f'{coloring["quantity"]}:{coloring["component"]}'
    return stage


def _element_source(project: Any, name: str) -> str | None:
    """The shape set an element shape set was read from, None when it is gone."""
    source = ((getattr(project, 'provenance', {}) or {}).get(name) or {}).get('source')
    return source if source in project else None


def _elements_shown(project: Any, picked: _ElementPick, records: dict[str, list[int]],
                    prefs: dict[str, Any]) -> tuple[list[dict], list[str]]:
    """What a selection with an element shape set draws (`_element_pick`): no views, with a
    note saying why, when it cannot play the history picked."""
    from .ops_element_shapes import colored_elements, groups_text

    name, history = picked.name, picked.history
    coloring = _coloring_of(name, prefs, picked.groups)
    if history is None:
        return _element_stage(project, name, records.get(name, []), coloring)
    found, source = project.geometry_for(name), _element_source(project, name)
    if found is None or source is None:
        gone = ('has no geometry to be drawn on' if found is None
                else 'was read from a shape set that is gone, so nothing plays through it')
        return [], [f'{name} {gone}']
    played = modal_motion_of(project, found[0], history, records.get(history, []), source,
                             coloring)
    if played is None:
        return [], [f'{history} holds no modal coordinates to play {name} by']
    views, notes = played
    if views and 'element_values' in views[0]:
        _with_choices(views[0], coloring)
        if picked.groups:
            mask = colored_elements(found[1], name, project[name], picked.groups)
            notes = [f'colored: {groups_text(found[1], project[name].elements[mask])}', *notes]
    return views, notes


def element_values(project: Any, objects: list[str], records: dict[str, list[int]],
                   part: dict[str, Any] | None, prefs: dict[str, Any] | None = None
                   ) -> dict[str, Any]:
    """The colors alone of what `show` draws for an element shape set, for another choice of
    stress or strain or another top of the scale: `element_values` without its faces, and the
    `motion_unit` its modal coordinates were sent in, None for modes. The window puts them on
    the drawing it has, so the model is not sent again and keeps moving. Refused for a
    selection `show` draws another way (two sets, a history the set cannot play)."""
    from hertzforge.core.validate import modal_coordinate

    from .ops_element_shapes import colored_elements, element_colors

    picked = _element_pick(project, objects, part)
    if picked is None:
        raise refused('the selection draws no element shape set')
    name = picked.name
    held, found = project[name], project.geometry_for(name)
    if found is None:
        raise refused(f'{name} has no geometry to be drawn on: link it with its model')
    coloring = _coloring_of(name, {**PREFS, **(prefs or {})}, picked.groups)
    unit = None
    with core_refusals():
        if picked.history is None:
            rows = sorted({int(i) for i in records.get(name, []) if 0 <= int(i) < held.num_shapes})
            colors = element_colors(
                held, rows or list(range(held.num_shapes)), coloring['quantity'],
                coloring['component'],
                colored_elements(found[1], name, held, coloring['groups']),
                coloring['color_max'])
        else:
            basis = _element_source(project, name)
            if basis is None:
                raise refused(f'the shape set {name} was read from is gone')
            data = project[picked.history]
            chosen, _quantity, _notes = _played(data, records.get(picked.history, []))
            modal = [i for i in chosen if modal_coordinate(data.response_dof[i]) is not None]
            played, values, dim = _modes_played(data, modal, project[basis].num_shapes)
            colors = _element_field(project, found[1], basis, picked.history, played, dim,
                                    values, coloring, faces=False)
            unit = display_units.MOTION
    return {'element_values': _with_choices({'element_values': colors}, coloring)[
        'element_values'], 'motion_unit': unit}


def _modes_played(data: Any, modal: list[int], num_shapes: int) -> tuple[list[int], Any, str]:
    """The modal coordinates among the records `modal` that a set of `num_shapes` modes can
    play, their values, and what they are: the modal factors cancel, since a mass-normalized
    shape times its coordinate is the motion."""
    from hertzforge.core.validate import modal_coordinate

    played = [i for i in modal if modal_coordinate(data.response_dof[i]) <= num_shapes]
    return (played, np.asarray(data.ordinate)[played].real,
            data.known_dim(played[0]).removeprefix('modal_') if played else '')


def element_coloring(name: str, quantity: str = 'stress', component: str = 'von_mises',
                     groups: str = '', color_max: float = 0.0) -> dict[str, Any]:
    """How a modal motion colors the elements of the element shape set `name`: by
    `component` of its `quantity` (`ops_element_shapes.color_scalar`), the elements of
    the element groups `groups` (all for blank), on a scale up to `color_max` in SI (the
    clip's largest value for 0)."""
    return {'name': name, 'quantity': quantity, 'component': component, 'groups': groups,
            'color_max': float(color_max)}


def modal_motion_of(project: Any, geometry_name: str, data_name: str, picks: list[int],
                    shapes_name: str | None = None, coloring: dict[str, Any] | None = None
                    ) -> tuple[list[dict], list[str]] | None:
    """`_modal_motion`, with the elements colored as `coloring` (`element_coloring`) says, and
    the geometry's own view as its camera, as `show` gives it."""
    played = _modal_motion(project, geometry_name, data_name, picks, shapes_name, coloring)
    if played is not None:
        _home(project, played[0], [geometry_name])
    return played


def _modal_motion(project: Any, geometry_name: str, data_name: str, picks: list[int],
                  shapes_name: str | None = None, coloring: dict[str, Any] | None = None
                  ) -> tuple[list[dict], list[str]] | None:
    """Modal coordinates played on a geometry through the shape set selected with them. Each frame is the modes' shapes scaled by their values at that
    sample and summed, by the shell, so the physical response is never formed
    (`deform.modal_deflection`). With `coloring` (`element_coloring`), an element shape
    set's elements are colored the same way: each mode's tensor is sent once, and the shell
    sums them and forms the scalar each frame (`element_values`). None when the records are
    not modal coordinates."""
    from hertzforge.core.validate import modal_coordinate
    from hertzforge.decimate import drawing_span
    from hertzforge.deform import modal_deflection

    from .ops_element_shapes import with_rows
    from .waterfalls import unit_text

    geometry, data = project[geometry_name], project[data_name]
    records, quantity, notes = _played(data, picks)
    modal = [i for i in records if modal_coordinate(data.response_dof[i]) is not None]
    if not modal:
        return None
    basis = shapes_name
    if basis is None:
        said = (f'{data_name}: its records are modal coordinates; select their shape set too, '
                'to play them')
        return [], [said]
    try:
        deflection = modal_deflection(geometry, project[basis], data, modal)
    except ValueError as error:
        return [], [f'{data_name}: {error}']
    played, values, dim = _modes_played(data, modal, project[basis].num_shapes)
    drawn_rows, triangles, lines, drawn = _drawn_rows(geometry)
    field = None
    # a zoomed plot asks for its samples again and takes the plot alone from the answer
    spanned = drawing_span() is not None
    if coloring is not None and not spanned:
        try:
            field = _element_field(project, geometry, basis, data_name, played, dim, values,
                                   coloring)
        except ValueError as error:
            return [], [f'{coloring["name"]}: {error}']
        drawn_rows, triangles, lines, drawn = with_rows(
            drawn_rows, triangles, lines, field['triangles'], geometry.num_nodes)
        field['triangles'] = np.ascontiguousarray(drawn[field['triangles']], np.uint32)
    shown = drawn[deflection.rows] >= 0
    if not shown.any():
        return [], [f'{basis} has no DOF on {geometry_name}']
    fields = deflection.fields.reshape(len(played), -1, 3)[:, shown, :]
    abscissa = np.asarray(data.abscissa, dtype=float)
    title = f'{data_name} on {geometry_name}'
    spoken = quantity.removeprefix('modal_').replace('_', ' ')
    plot = v.spectrum(title, v.axis('Time', 's', 'linear'),
                      v.axis(f'Modal {spoken}', unit_text(data.known_dim(played[0])) or None,
                             'linear'),
                      _played_traces(data, played, abscissa, values), link='time')
    if spanned:
        return [_mesh_alone(title, geometry, drawn_rows, triangles, lines), plot], notes
    step, sent, said = _frames(data_name, abscissa, values)
    stage = v.shape3d(
        title, 'm' if geometry.units_defined else 'undefined',
        np.asarray(geometry.node_xyz, dtype=float)[drawn_rows], [], triangles=triangles,
        lines=lines, node_ids=np.asarray(geometry.node_id)[drawn_rows], link='time',
        motion={'label': 'Time', 'unit': 's', 'start': float(abscissa[0]), 'step': step,
                'quantity': dim.capitalize(), 'value_unit': unit_text(dim) or '',
                'node': drawn[deflection.rows[shown]].astype(np.uint32),
                'direction': np.empty((0, 3), dtype=np.float32),
                'modes': np.ascontiguousarray(fields, np.float32),
                'values': sent,
                'peak': deflection.peak_magnitude})
    notes.append(f'{len(played)} mode shapes of {basis} scaled by the record and summed')
    notes += said
    if field is not None:
        stage['element_values'] = field
        # what they are colored by is the legend's to say: it is chosen on the drawing, which
        # this note stays under
        notes.append(f'{field["elements"]:,} elements of {coloring["name"]} colored by the '
                     'strain or stress chosen, summed over the modes at each instant')
        if not field.get('stated') and not field['max'][0] > 0:
            notes.append(f'{data_name} never strains these elements: they are drawn at zero')
    return [stage, plot], notes


def _element_field(project: Any, geometry: Any, basis: str, data_name: str, played: list[int],
                   dim: str, values: Any, coloring: dict[str, Any], faces: bool = True) -> dict:
    """The `element_values` of a modal motion (`ops_element_shapes.element_field`): the
    element shape set's tensors for the modes the records play, in their order, scaled by the
    clip; without `faces`, the colors alone (`element_colors`). ValueError saying why the set
    cannot color this clip."""
    from hertzforge.core.validate import modal_coordinate

    from .ops_element_shapes import colored_elements, element_colors, element_field, played_rows

    name = coloring['name']
    held = project[name]
    if dim not in ('length', 'displacement'):
        raise ValueError(f'strain and stress follow modal displacement, and {data_name} holds '
                         f'modal {dim or "values of no stated quantity"}')
    data = project[data_name]
    sources = [modal_coordinate(data.response_dof[i]) - 1 for i in played]
    rows = played_rows(project, name, basis, sources)
    mask = colored_elements(geometry, name, held, coloring.get('groups', ''))
    how = (coloring['quantity'], coloring['component'], mask, coloring.get('color_max', 0.0),
           values)
    if not faces:
        return element_colors(held, rows, *how)
    return element_field(geometry, name, held, rows, *how)


def _motion(project: Any, geometry_name: str, data_name: str, picks: list[int]
            ) -> tuple[list[dict], list[str]]:
    """A time history played back on a geometry, sample by sample, with
    the records it plays as a plot under it, the two sharing the `time`
    link (as `modal_run.motion` plays a survey's capture)."""
    from hertzforge.decimate import drawing_span
    from hertzforge.deform import TimeDeflection, dof_directions

    from .waterfalls import unit_text

    geometry, data = project[geometry_name], project[data_name]
    records, quantity, notes = _played(data, picks)
    dofs = [data.response_dof[i] for i in records]
    rows, directions, used = dof_directions(geometry, dofs)
    drawn_rows, triangles, lines, drawn = _drawn_rows(geometry)
    shown = drawn[rows] >= 0
    played = np.asarray(records)[used][shown]
    values = np.asarray(data.ordinate)[played].real
    if not values.shape[0]:
        return [], [f'none of {data_name}\'s {quantity} records lands on {geometry_name}']
    if not np.all(used) or not np.all(shown):
        notes.append(f'{len(dofs) - values.shape[0]} records have no node on the geometry')
    abscissa = np.asarray(data.abscissa, dtype=float)
    value_unit = unit_text(data.known_dim(records[0])) or ''
    title = f'{data_name} on {geometry_name}'
    plot = v.spectrum(title, v.axis('Time', 's', 'linear'),
                      v.axis(quantity.capitalize(), value_unit or None, 'linear'),
                      _played_traces(data, played, abscissa, values), link='time')
    if drawing_span() is not None:
        # a zoomed plot asks for its samples again and takes the plot alone from the answer
        return [_mesh_alone(title, geometry, drawn_rows, triangles, lines), plot], notes
    step, sent, said = _frames(data_name, abscissa, values)
    extra: dict[str, Any] = {'link': 'time', 'motion': {
        'label': 'Time', 'unit': 's', 'start': float(abscissa[0]), 'step': step,
        'quantity': quantity.capitalize(), 'value_unit': value_unit,
        'node': drawn[rows[shown]].astype(np.uint32),
        'direction': np.asarray(directions, dtype=np.float32)[shown],
        'values': sent,
        'peak': TimeDeflection(geometry, list(np.asarray(dofs)[used][shown]),
                               values).peak_magnitude}}
    stage = v.shape3d(title, 'm' if geometry.units_defined else 'undefined',
                      np.asarray(geometry.node_xyz, dtype=float)[drawn_rows], [],
                      triangles=triangles, lines=lines,
                      node_ids=np.asarray(geometry.node_id)[drawn_rows], **extra)
    return [stage, plot], notes + said


def _mesh_alone(title: str, geometry: Any, drawn_rows: Any, triangles: Any, lines: Any) -> dict:
    """The stage of an animation with nothing to play, which stands in its place in the
    answer to a zoomed plot's request: the shell takes the plot from that answer and keeps
    the stage it has, so the record's samples are not sent again with every zoom."""
    return v.shape3d(title, 'm' if geometry.units_defined else 'undefined',
                     np.asarray(geometry.node_xyz, dtype=float)[drawn_rows], [],
                     triangles=triangles, lines=lines,
                     node_ids=np.asarray(geometry.node_id)[drawn_rows])


def _swept(deflection: Any) -> np.ndarray:
    """A swept pattern as one complex shape, nodes × 3: its offsets at phase zero and a
    quarter turn on. `offsets` answers in one buffer it writes again on every call, so
    the first answer is copied before the second is asked for; read in one expression,
    both were the quarter-turn offsets and the pattern at phase zero was lost."""
    at_zero = deflection.offsets(0.0).copy()
    return at_zero - 1j * deflection.offsets(np.pi / 2)


def _true_shape(dimension: str) -> dict[str, Any]:
    """A `shape3d` view's `true_shape` for shapes whose values are of `dimension`, in SI:
    their unit, what they are (`label`, as the color legend names them), and `length` when they are lengths (per a unit of their reference, as a
    displacement per unit force), drawn as they are at a magnification of 1."""
    import hertzforge as hz

    quantity = dimension.split('/')[0]
    out: dict[str, Any] = {'unit': hz.SI.label_text(dimension),
                           'label': 'Displacement' if quantity == 'length' else quantity.capitalize()}
    if quantity == 'length':
        out['length'] = True
    return out


#: what a modal coordinate per unit force answers in, as the dimension of the response it gives
_PER_FORCE = {'length': 'length/force', 'velocity': 'velocity/force',
              'acceleration': 'acceleration/force'}


def _modal_frf_records(data: Any, picks: list[int]) -> list[int] | None:
    """The records of modal FRFs a selection reads, every one when none is picked; None
    when `data` is not an FRF or a record read is not a mode against a mode."""
    from hertzforge.core.data import Frf
    from hertzforge.core.validate import modal_coordinate

    if not isinstance(data, Frf) or data.reference_dof is None:
        return None
    records = list(picks) or list(range(int(data.num_records)))
    if not records or any(modal_coordinate(data.response_dof[i]) is None
                          or modal_coordinate(data.reference_dof[i]) is None for i in records):
        return None
    return records


def _driven_selection(project: Any, objects: list[str], records: dict[str, list[int]]
                      ) -> tuple[str, str, str, list[int]] | None:
    """(geometry, modal FRFs, channel table, the records read) when the selection is modal
    FRFs, the shape set they are of, the geometry it is drawn on and one channel table: what
    shows the response to a force at the table's force reference. A table linked with another
    geometry reads its force there, so that one is selected too. None for anything else."""
    from hertzforge.core.channel_table import ChannelTable
    from hertzforge.core.data import Frf
    from hertzforge.core.geometry import Geometry
    from hertzforge.core.shapes import ShapeSet

    def only(cls: Any) -> str | None:
        found = [name for name in objects if isinstance(project[name], cls)]
        return found[0] if len(found) == 1 else None

    modal, table, shapes = only(Frf), only(ChannelTable), only(ShapeSet)
    if not (modal and table and shapes):
        return None
    read = _modal_frf_records(project[modal], records.get(modal, []))
    if read is None or shapes != project.modal_basis(modal, read):
        return None
    geometry, home = stage_for(project, shapes, objects), linked_geometry(project, table)
    stages = _of_type(project, objects, Geometry)
    if geometry is None or set(stages) != {geometry, home or geometry}:
        return None
    return (geometry, modal, table, read) if len(objects) == 3 + len(stages) else None


def _undriven(project: Any, objects: list[str], records: dict[str, list[int]]
              ) -> tuple[list[dict], list[str]] | None:
    """The note for modal FRFs, their shape set and its geometry selected with no channel
    table: what is left to select for the response to a force. None for anything else."""
    from hertzforge.core.data import Frf
    from hertzforge.core.shapes import ShapeSet

    data, sets = _of_type(project, objects, Frf), _of_type(project, objects, ShapeSet)
    if len(objects) != 3 or len(data) != 1 or len(sets) != 1:
        return None
    read = _modal_frf_records(project[data[0]], records.get(data[0], []))
    if (read is None or sets[0] != project.modal_basis(data[0], read)
            or stage_for(project, sets[0], objects) is None):
        return None
    return [], [(f'{data[0]}: select a channel table with a force reference too, to see the '
                 'response to that force')]


def _on_the_one_geometry(project: Any, objects: list[str]) -> tuple[str | None, list[str]]:
    """For a selection with no reading of its own: the one geometry selected, and the objects
    drawn on it, so that each shape or strain set, matched modes or comparison is still on
    the geometry picked for it. (None, []) with none or several geometries selected."""
    from hertzforge.core.element_shapes import ElementShapeSet
    from hertzforge.core.element_stress import ElementStress, StressComparison
    from hertzforge.core.geometry import Geometry
    from hertzforge.core.shapes import ShapeSet

    stages = _of_type(project, objects, Geometry)
    if len(stages) != 1:
        return None, []
    held = [name for name in objects
            if isinstance(project[name], (ShapeSet, ElementShapeSet))
            and stage_for(project, name, stages) is not None
            or isinstance(project[name], (ElementStress, StressComparison))
            and not _stress_apart(project, [name, *stages])]
    return (stages[0], held) if held else (None, [])


def _stress_apart(project: Any, objects: list[str]) -> str:
    """Why a stress or a comparison is not drawn on the one geometry selected with it: it
    belongs to another. '' when it is drawn there, or the selection is something else."""
    from hertzforge.core.element_stress import ElementStress, StressComparison
    from hertzforge.core.geometry import Geometry

    from .ops_element_stress import not_its_model, read_from

    stages = _of_type(project, objects, Geometry)
    if len(stages) != 1:
        return ''
    held = [name for name in objects if isinstance(project[name], (ElementStress, StressComparison))]
    return next(filter(None, (not_its_model(project, read_from(project, name), stages[0])
                              for name in held)), '')


def _driven(project: Any, objects: list[str], records: dict[str, list[int]],
            prefs: dict[str, Any], residual: Iterable[str] = ()
            ) -> tuple[list[dict], list[str]] | None:
    """Modal FRFs, a channel table with a force reference and a geometry: the operating
    deflection shape of a force at that reference. At the line the plot's frequency line stands on, each
    mode's shape scaled by its modal FRF and its shape value at the drive, summed
    (`Project.driven_modes`), at every DOF the shape set has on the geometry, so no FRF
    is made for any of them (`deform.ModalOdsDeflection`). The records picked are the
    modes included: without the rigid-body modes, displacement at 0 Hz is the elastic
    static deflection of the modes kept. Modal FRFs that carry their set's residual add it,
    picked whole or with their Residual (`residual` names those whose Residual is picked):
    one more row of the deflection, the residual column at the drive, whose coordinate is
    (i omega)^p in the modal FRFs' quantity, so at 0 Hz in displacement the shape is the
    whole model's static deflection. `prefs.drive` picks among several force references.
    None for any other selection."""
    from hertzforge.core.geometry import point_extent
    from hertzforge.core.modal_frf import MOTION_POWERS
    from hertzforge.deform import ModalOdsDeflection, modal_ods_deflection
    from hertzforge.drawing.viz.geometry import (
        dof_arrow_length,
        dof_arrow_solids,
        dof_arrow_vectors,
    )

    chosen = _driven_selection(project, objects, records)
    if chosen is None:
        return _undriven(project, objects, records)
    geometry_name, modal, table, read = chosen
    points = project.drive_points(table)
    if not points:
        return [], [(f'{table} has no reference channel measuring force: the response of '
                    f'{modal} to a force needs one')]
    drive = prefs.get('drive') if prefs.get('drive') in points else points[0]
    geometry, data = project[geometry_name], project[modal]
    picked = records.get(modal) or None
    try:
        basis, driven = project.driven_modes(modal, drive, table=table, records=picked)
        deflection = modal_ods_deflection(geometry, project[basis], driven)
    except (TypeError, ValueError) as refusal:
        return [], [f'{modal}: {refusal}']
    with_residual = (project.modal_residual(modal) == basis
                     and (picked is None or modal in set(residual)))
    left_out = ''
    if with_residual:
        try:
            kept, column = project._residual_columns(basis, table, [drive])
        except ValueError as refusal:
            kept, left_out = [], f'the residual is not added: {refusal}'
        if kept:
            shapes = project[basis]
            turn = (2j * np.pi * np.asarray(driven.lines, dtype=float)) ** MOTION_POWERS[
                driven.quantity]
            deflection = ModalOdsDeflection(
                geometry, shapes.coordinate,
                np.vstack([np.real(np.asarray(shapes.shape_matrix))[driven.modes],
                           column[:, 0][np.newaxis, :]]),
                np.vstack([driven.coordinates, turn[np.newaxis, :]]))
        elif not left_out:
            left_out = f'the residual is not added: {drive} matched no node of the model'
        with_residual = bool(kept)
    if not len(deflection.rows):
        return [], [f'{modal}: {basis} has no DOF on {geometry_name}']
    if deflection.peak == 0.0:
        return [], [f'{modal}: a force at {drive} moves none of its modes']
    abscissa = np.asarray(data.abscissa, dtype=float)
    if prefs.get('line') is not None:
        line = int(np.argmin(np.abs(abscissa - float(prefs['line']))))
    else:
        line = deflection.strongest_line
    deflection.line = line
    frequency = float(abscissa[line])
    drawn_rows, triangles, lines, drawn = _drawn_rows(geometry)
    shape = np.zeros((drawn_rows.size, 3), dtype=complex)
    at = drawn[deflection.rows]
    kept = at >= 0
    # the true response per unit force: the drawing is scaled on the view, the values are not
    true = (driven.known and geometry.units_defined and deflection.line_defined
            and driven.quantity in _PER_FORCE)
    shape[at[kept]] = _swept(deflection)[kept] * (deflection.scale if true else 1.0)
    label = f'ODS at {frequency:.4g} Hz'
    count = len(driven.modes)
    notes = [(f'the response to a force at {drive}: {count} mode shape{"s" * (count != 1)} of '
             f'{basis} scaled by their modal FRFs and summed'
             + (', with the residual of the modes it does not hold' if with_residual else ''))]
    if left_out:
        notes.append(left_out)
    if not deflection.line_defined:
        # displacement at 0 Hz with a rigid-body mode among the modes is unbounded
        label += ': no shape, a mode is unbounded here'
        notes.append(f'no shape at {frequency:.4g} Hz: a mode is unbounded there')
    elif true and frequency == 0.0 and driven.quantity == 'length' and with_residual:
        notes.append(f'the static deflection of the whole model: the {count} '
                     f'mode{"s" * (count != 1)} kept and the residual of the modes not solved')
    elif true and frequency == 0.0 and driven.quantity == 'length':
        # each mode left out adds φ_k²/(m ω²) ≥ 0 at the force's own DOF
        notes.append(f'the static deflection of the {count} mode{"s" * (count != 1)} kept: a '
                     f'mode left out would add to it, and at {drive} itself only make it larger')
    if not np.all(kept):
        notes.append(f'{int((~kept).sum())} moving nodes are not drawn')
    title = f'{modal} on {geometry_name}'
    stage = v.shape3d(title, 'm' if geometry.units_defined else 'undefined',
                      np.asarray(geometry.node_xyz, dtype=float)[drawn_rows],
                      [v.mode(1, frequency, None, shape, label=label)],
                      triangles=triangles, lines=lines, normalization='unscaled',
                      node_ids=np.asarray(geometry.node_id)[drawn_rows],
                      cursor='frequency')
    if true:
        stage['true_shape'] = _true_shape(_PER_FORCE[driven.quantity])
    # the one arrow is the force: modal coordinates are at no node. The drive is a DOF of
    # the table's geometry: when the table is linked to one, the shapes were read at its
    # node's place (`Project.channel_shapes`), so the arrow is that node's place and
    # coordinate system, not the node with the same number on the geometry drawn (a table
    # on a sparse test geometry over a finite element model put it at the model's node of
    # that number, or nowhere). It is drawn at the drawn node nearest that place and
    # rides it (`follow`).
    home = linked_geometry(project, table)
    on = geometry if home is None else project[home]
    hit = dof_arrow_vectors(on, [drive])[0]
    xyz = np.asarray(geometry.node_xyz, dtype=float).reshape(-1, 3)
    if hit is not None and drawn_rows.size:
        place = np.asarray(on.node_xyz, dtype=float).reshape(-1, 3)[hit[0]]
        row = int(np.argmin(np.linalg.norm(xyz[drawn_rows] - place, axis=1)))
        at_node = xyz[drawn_rows][[row]]
        stage['arrows'] = dof_arrow_solids(at_node, [(True, (0, hit[1], hit[2]))],
                                 dof_arrow_length(at_node, point_extent(xyz)), [drive])
        stage['arrows']['follow'] = np.array([row], dtype=np.uint32)
    else:
        notes.append(f'{drive} is not a node of {geometry_name if home is None else home}: '
                     'the force is not drawn')
    curves = _run(project, 'project.plot', data=modal, records=picks_text(read),
                  component=prefs['component'])
    for curve in curves:
        if curve.get('view') == 'spectrum':
            curve['link'] = 'frequency'
    return [stage, *curves], notes


def _drives(project: Any, objects: list[str], records: dict[str, list[int]] | None
            ) -> list[str]:
    """The force references a driven selection (`_driven`) can be driven at."""
    chosen = _driven_selection(project, objects, records or {})
    return project.drive_points(chosen[2]) if chosen is not None else []


def _pattern(project: Any, geometry_name: str, data_name: str, picks: list[int],
             prefs: dict[str, Any] | None = None) -> tuple[list[dict], list[str]]:
    """Frequency data on a geometry: the operating deflection shape of
    complex data (`deform.OdsDeflection`); a CPSD's principal shape, the
    cross-spectral matrix's dominant eigenvector per line, or, with one
    reference column picked, the shape relative to that reference; a PSD's
    envelope (`deform.EnvelopeDeflection`). At the line the plot's frequency
    line is dragged or clicked to (`prefs['line']`, Hz), else the loudest. One shape the
    view sweeps, beside the records as curves, drawn at that line."""
    from hertzforge.core.data import Psd, autospectrum
    from hertzforge.core.reference_matrix import column_pattern
    from hertzforge.deform import EnvelopeDeflection, OdsDeflection

    prefs = {**PREFS, **(prefs or {})}
    geometry, data = project[geometry_name], project[data_name]
    if _modal_frf_records(data, picks) is not None:
        return [], [(f'{data_name}: its records are modal FRFs; select their shape set and a '
                    'channel table with a force reference too, to see the response to that '
                    'force')]
    notes: list[str] = []
    flavor = 'ODS'
    envelope = False
    column = _column(data, picks) if isinstance(data, Psd) else None
    if column is not None:
        records = column
        dofs = [data.response_dof[i] for i in records]
        ordinate = column_pattern(np.asarray(data.ordinate)[records])
        notes.append(f'relative to reference {data.reference_dof[records[0]]}')
    elif isinstance(data, Psd) and data.reference_dof is not None:
        try:
            dofs, ordinate, used = data.principal_shapes()
            records = [i for i in range(int(data.num_records)) if autospectrum(data, i)]
            flavor = f'Principal {used} shape'
        except ValueError as why:
            records, notes = _enveloped(data, picks)
            dofs = [data.response_dof[i] for i in records]
            ordinate = np.asarray(data.ordinate)[records]
            envelope = True
            notes.append(f'the envelope: {why}')
    else:
        records, _quantity, notes = _played(data, picks)
        dofs = [data.response_dof[i] for i in records]
        ordinate = np.asarray(data.ordinate)[records]
        envelope = isinstance(data, Psd)
    drawn_rows, triangles, lines, drawn = _drawn_rows(geometry)
    deflection = (EnvelopeDeflection if envelope else OdsDeflection)(geometry, dofs, ordinate)
    if not len(deflection.rows) or not deflection.num_lines:
        return [], [f'none of {data_name}\'s records lands on {geometry_name}']
    abscissa = np.asarray(data.abscissa, dtype=float)
    if prefs.get('line') is not None:
        line = int(np.argmin(np.abs(abscissa - float(prefs['line']))))
    else:
        line = deflection.strongest_line
    deflection.line = line
    frequency = float(abscissa[line])
    shape = np.zeros((drawn_rows.size, 3), dtype=complex)
    at = drawn[deflection.rows]
    kept = at >= 0
    # an ODS of one quantity, in units, is sent at its true values: the drawing is scaled
    # on the view. An envelope, a principal shape or a shape relative to a reference has no
    # one true scale, and stays a picture
    dimensions = {str(data.ordinate_dim[i]) for i in records}
    true = (not envelope and flavor == 'ODS' and column is None and geometry.units_defined
            and len(dimensions) == 1 and 'unknown' not in dimensions)
    if envelope:
        shape[at[kept]] = deflection.offsets(0.0)[kept]
        label = f'Envelope at {frequency:.4g} Hz'
    else:
        shape[at[kept]] = _swept(deflection)[kept] * (deflection.scale if true else 1.0)
        label = f'{flavor} at {frequency:.4g} Hz'
    if not np.all(kept):
        notes.append(f'{int((~kept).sum())} moving nodes are not drawn')
    title = f'{data_name} on {geometry_name}'
    stage = v.shape3d(title, 'm' if geometry.units_defined else 'undefined',
                      np.asarray(geometry.node_xyz, dtype=float)[drawn_rows],
                      [v.mode(1, frequency, None, shape, label=label)],
                      triangles=triangles, lines=lines, normalization='unscaled',
                      node_ids=np.asarray(geometry.node_id)[drawn_rows],
                      cursor='frequency')
    if true:
        stage['true_shape'] = _true_shape(dimensions.pop())
    curves = _run(project, 'project.plot', data=data_name, records=picks_text(records),
                  component=prefs['component'])
    for curve in curves:
        if curve.get('view') == 'spectrum':
            curve['link'] = 'frequency'
    return [stage, *curves], notes


def _overlaid(project: Any, first: str, second: str) -> dict:
    """Two geometries in one scene, as a test geometry is laid over the
    model it was built from: one mesh of both, the second's nodes after
    the first's, each keeping its own units."""
    views = []
    ids = []
    for name in (first, second):
        geometry = project[name]
        rows, triangles, lines = drawn_mesh(geometry)
        views.append((np.asarray(geometry.node_xyz, dtype=float)[rows], triangles, lines,
                      geometry.units_defined))
        ids.append(np.asarray(geometry.node_id)[rows])
    (nodes_a, tri_a, lines_a, defined_a), (nodes_b, tri_b, lines_b, defined_b) = views
    offset = len(nodes_a)
    triangles = [t for t in (tri_a, None if tri_b is None or not len(tri_b) else tri_b + offset)
                 if t is not None and len(t)]
    lines = [t for t in (lines_a, None if lines_b is None or not len(lines_b) else lines_b + offset)
             if t is not None and len(t)]
    from . import scans

    # the nodes neither geometry draws a line or a face through, as points: measured points
    # laid over a scan of the same part, or over the model
    points = [layer for name in (first, second) for layer in scans.layers(project[name])[0]]
    return v.shape3d(f'{second} over {first}',
                     'm' if defined_a and defined_b else 'undefined',
                     np.vstack([nodes_a, nodes_b]), [],
                     triangles=np.vstack(triangles) if triangles else None,
                     lines=np.vstack(lines) if lines else None,
                     node_ids=np.concatenate(ids),
                     **({'points': points} if points else {}))


def _pair(project: Any, first: str, second: str, records: dict[str, list[int]],
          prefs: dict[str, Any] | None = None) -> tuple[list[dict], list[str]] | None:
    """What two objects show together, or None when the pair has no joint
    reading."""
    sine = _sine_pair(project, first, second)
    if sine is not None:
        return _sine(project, sine[0], sine[1], records, {**PREFS, **(prefs or {})})
    from hertzforge.core.channel_table import ChannelTable
    from hertzforge.core.data import (
        Frf,
        Psd,
        ShockSpecification,
        Specification,
        Srs,
        TimeHistory,
        TransientSpecification,
    )
    from hertzforge.core.element_stress import ElementStress, StressComparison
    from hertzforge.core.geometry import Geometry
    from hertzforge.core.shapes import ShapeSet

    a, b = project[first], project[second]

    def of(cls: Any) -> str | None:
        for name, obj in ((first, a), (second, b)):
            if isinstance(obj, cls):
                return name
        return None

    geometry = of(Geometry)
    if isinstance(a, Geometry) and isinstance(b, Geometry):
        return [_overlaid(project, first, second)], []
    if geometry is not None:
        other = second if geometry == first else first
        obj = project[other]
        picks = records.get(other, [])
        if isinstance(obj, ShapeSet):
            if stage_for(project, other, [geometry]) is None:
                # not where the set's DOFs are: nothing is drawn there by number
                return [_not_its_stage(project, other, geometry)], []
            return _shapes_shown(project, other, picks, prefs, geometry)
        from hertzforge.core.data import TimeComparison

        if isinstance(obj, TimeComparison):
            return _comparison_shown(project, other, picks, geometry), []
        if isinstance(obj, (ElementStress, StressComparison)):
            from .ops_element_stress import stress_views

            # on another geometry than its own nothing is drawn there, and `_why_apart` says so
            return None if _stress_apart(project, [first, second]) else (
                stress_views(project, other, geometry), [])
        if (matched := _matched_stages(project, [first, second])) is not None:
            return _matched_shown(project, other, picks, matched[1:])
        if isinstance(obj, ChannelTable):
            # the geometry alone; `_marks` draws the table's arrows over it
            return _run(project, 'project.view_geometry', geometry=geometry), []
        if isinstance(obj, TimeHistory):
            return (_modal_motion(project, geometry, other, picks)
                    or _motion(project, geometry, other, picks))
        if _is_data(obj):
            abscissa = getattr(obj, 'abscissa_dim', '')
            if isinstance(obj, Psd) or (abscissa == 'frequency'
                                        and np.iscomplexobj(obj.ordinate)):
                return _pattern(project, geometry, other, picks, prefs)
        return None
    if isinstance(a, ShapeSet) and isinstance(b, ShapeSet):
        stages = _mac_stages(project, [first, second], [])
        if stages is None:
            return None
        return _mac(project, first, second, stages, {**PREFS, **(prefs or {})}, records)
    table, shapes = of(ChannelTable), of(ShapeSet)
    if table is not None and shapes is not None:
        if apart(project, shapes, table):
            return None
        return _shapes_shown(project, shapes, records.get(shapes, []), prefs, table=table)
    frf_name, set_name = of(Frf), of(ShapeSet)
    if frf_name is not None and set_name is not None:
        return _resynthesis(project, frf_name, set_name, records, {**PREFS, **(prefs or {})})
    spec = of(Specification)
    if spec is not None and all(isinstance(o, Psd) for o in (a, b)):
        measured = second if spec == first else first
        if not isinstance(project[measured], Specification):
            return _limits_as_asked(_run(project, 'project.spec_spectra', spectrum=measured,
                                         specification=spec), prefs), []
    shock = of(ShockSpecification)
    if shock is not None and all(isinstance(o, Srs) for o in (a, b)):
        measured = second if shock == first else first
        if not isinstance(project[measured], ShockSpecification):
            return _limits_as_asked(_run(project, 'project.srs_spectra', srs=measured,
                                         requirement=shock), prefs), []
    transient = of(TransientSpecification)
    if transient is not None and all(isinstance(o, TimeHistory) for o in (a, b)):
        measured = second if transient == first else first
        if not isinstance(project[measured], TransientSpecification):
            return _limits_as_asked(_run(project, 'project.replication_waveforms', history=measured,
                                         reference=transient), prefs), []
    if all(type(o) is Psd for o in (a, b)):
        try:
            return _run(project, 'project.psd_overlay', first=first, second=second), []
        except ProtocolError:
            # two densities on different lines, or with no channel in common, have no
            # channel-by-channel overlay; they are still drawn together
            pass
    return _together(project, [first, second], records, {**PREFS, **(prefs or {})})


def _limits_as_asked(views: list[dict], prefs: dict[str, Any] | None) -> list[dict]:
    """A comparison's views with the requirement's alarm and abort limits, or without them
    as the bar's Limits asks; what is read off them stays."""
    if {**PREFS, **(prefs or {})}['limits']:
        return views
    return [{**view, 'series': [line for line in view['series']
                                if line.get('role') not in ('tolerance', 'abort')]}
            if view['view'] == 'spectrum' else view for view in views]


def _not_its_stage(project: Any, shapes: str, geometry: str) -> dict:
    """A shape set and a geometry it is not linked with, picked together: why it is not drawn
    there, and what to pick to bring it there."""
    home = linked_geometry(project, shapes)
    return v.reading(f'{shapes} is on {home}, not {geometry}', [
        v.row('Not drawn', f'its DOFs are the nodes of {home}, and are not drawn on another '
              'geometry by number', None, 'warn'),
        v.row('To map it there', f'pick {home} too', None, 'info'),
        v.row('If they go together', 'Link them', None, 'info')])


def _on_geometries(project: Any, objects: list[str], records: dict[str, list[int]],
                   prefs: dict[str, Any]) -> tuple[list[dict], list[str]] | None:
    """What a selection of three or more with a geometry draws when it is not data to stack:
    two shape sets and their geometry or geometries, their MAC and the pair it selects; a
    shape set, its geometry and another, what Reduce would add on the other; matched modes
    or a time comparison and two geometries. None for anything else."""
    from hertzforge.core.data import TimeComparison
    from hertzforge.core.geometry import Geometry
    from hertzforge.core.shapes import ShapeSet

    stages, sets = _of_type(project, objects, Geometry), _of_type(project, objects, ShapeSet)
    if len(sets) == 2 and len(objects) == 2 + len(stages):
        found = _mac_stages(project, sets, stages)
        return None if found is None else _mac(project, *sets, found, prefs, records)
    if len(sets) == 1 and len(stages) == 2 and len(objects) == 3:
        from .ops_project import projection_views

        own = linked_geometry(project, sets[0])
        if own not in stages:
            return None
        other = next(name for name in stages if name != own)
        return projection_views(project, sets[0], other), []
    if (matched := _matched_stages(project, objects)) is not None:
        name, *homes = matched
        return _matched_shown(project, name, records.get(name, []), (homes[0], homes[1]))
    comparisons = _of_type(project, objects, TimeComparison)
    if len(comparisons) == 1 and len(stages) == 2 and len(objects) == 3:
        from .ops_time_compare import test_and_model

        name = comparisons[0]
        return _comparison_shown(project, name, records.get(name, []),
                                 *test_and_model(project, name, stages)), []
    return None


def _resynthesis(project: Any, frf_name: str, set_name: str, records: dict[str, list[int]],
                 prefs: dict[str, Any]) -> tuple[list[dict], list[str]]:
    """An FRF beside a shape set: the modal model's prediction of the
    picked records (every record when the FRF is picked whole)
    (`core.shapes.synthesize_overlay`, the Resynthesis reading); picked
    modes limit the synthesis to them. On the flat plot each synthesis
    follows its measurement dashed in its color; on the stage each record
    is a station, the measurement colored by level and the synthesis in
    the reference gray at the same depth. The measurements set the level
    range on both, and a synthesis below it (no rigid-body modes) is
    clipped. Edit Fit is the act beside it."""
    import hertzforge as hz
    from hertzforge.core.shapes import synthesize_overlay
    from hertzforge.drawing.viz.waterfall import waterfall_arrays

    from .waterfalls import axes

    frf, shapes = project[frf_name], project[set_name]
    # an object picked whole stands for all of it, as on every other plot
    picks = records.get(frf_name, []) or list(range(int(frf.num_records)))
    modes = records.get(set_name) or None
    with core_refusals():
        synth = synthesize_overlay(shapes, frf, records=picks, modes=modes)
    if synth is None:
        raise refused(f'no picked record of {frf_name} is at a DOF {set_name} has')
    component = prefs['component']
    used = shapes.num_shapes if modes is None else len(modes)
    if not prefs['flat']:
        return _resynthesis_stage(frf_name, set_name, frf, synth, picks, component, used)
    arrays = waterfall_arrays(frf, picks, unit_system=hz.SI, exponents=False,
                              component=component)
    lines = []
    for record, (x, y) in zip(arrays['drawn'], arrays['curves'], strict=True):
        lines.append(v.drawable(frf.record_label(record), 'measured', x, y))
    pairs = {(frf.response_dof[r], frf.reference_dof[r]): k
             for k, r in enumerate(arrays['drawn'])}
    synth_arrays = waterfall_arrays(synth, list(range(int(synth.num_records))),
                                    unit_system=hz.SI, exponents=False, component=component)
    followed = 0
    for record, (x, y) in zip(synth_arrays['drawn'], synth_arrays['curves'], strict=True):
        k = pairs.get((synth.response_dof[record], synth.reference_dof[record]))
        if k is None:
            continue
        lines.append(v.series(f'{lines[k]["name"]}, synthesized', 'measured',
                              *v.drawable_points(x, y), follows=k, autoscale=False))
        followed += 1
    view = v.spectrum(f'{frf_name} with {set_name} resynthesized',
                      *axes(frf, arrays['drawn'][0], component, arrays), lines)
    return [view], [_resynthesis_note(followed, len(arrays['drawn']), used, set_name)]


def _resynthesis_note(followed: int, drawn: int, used: int, set_name: str) -> str:
    note = f'{followed} of {drawn} records resynthesized from {used} mode{"s" * (used != 1)}'
    if followed < drawn:
        note += f'; the others are at a DOF {set_name} has no shape for'
    return note


def _resynthesis_stage(frf_name: str, set_name: str, frf: Any, synth: Any, picks: list[int],
                       component: str, used: int) -> tuple[list[dict], list[str]]:
    """The Resynthesis reading on the 3-D stage: one station a record, its
    synthesis beside it at the same depth. A record at a DOF the set has no
    shape for stands alone at its station. The page holds half the records
    a stage of one curve a record would, since each station draws two."""
    import hertzforge as hz
    from hertzforge.drawing.viz.waterfall import SCENE_BUDGET, drawn_span, waterfall_arrays

    from .ops_stages import _pages
    from .waterfalls import axes

    arrays = waterfall_arrays(frf, picks, unit_system=hz.SI, exponents=False,
                              component=component, scene_budget=SCENE_BUDGET // 2)
    index = {(synth.response_dof[k], synth.reference_dof[k]): k
             for k in range(int(synth.num_records))}
    wanted = [index.get((frf.response_dof[r], frf.reference_dof[r])) for r in arrays['drawn']]
    found = [k for k in wanted if k is not None]
    synth_arrays = (waterfall_arrays(synth, found, unit_system=hz.SI, exponents=False,
                                     component=component, scene_budget=SCENE_BUDGET // 2)
                    if found else {'drawn': [], 'curves': []})
    synthesized = dict(zip(synth_arrays['drawn'], synth_arrays['curves'], strict=True))
    stations, labels, curves, depths, roles = [], [], [], [], []
    for depth, (record, curve, k) in enumerate(zip(arrays['drawn'], arrays['curves'], wanted,
                                                   strict=True)):
        label = frf.record_label(record)
        stations.append(label)
        if k in synthesized:
            labels.append(f'{label}, synthesized')
            curves.append(synthesized[k])
            depths.append(depth)
            roles.append('reference')
        labels.append(label)
        curves.append(curve)
        depths.append(depth)
        roles.append('measured')
    x, z = axes(frf, arrays['drawn'][0], component, arrays)
    view = v.waterfall(f'{frf_name} with {set_name} resynthesized', x, z, labels, curves,
                       drawn_span(curves), page=_pages(arrays))
    return ([v.staged(view, stations, depths, roles,
                      autoscale=[role == 'measured' for role in roles])],
            [_resynthesis_note(roles.count('reference'), len(arrays['drawn']), used, set_name)])


def _offers(project: Any, objects: list[str], prefs: dict[str, Any],
            records: dict[str, list[int]] | None = None) -> dict[str, Any]:
    """Which of the bar's choices the selection can take: the stage or the
    flat plot for a data object, a component for complex frequency data.
    A frequency axis is made linear or log on the plot itself."""
    from hertzforge.core.data import TimeComparison
    from hertzforge.core.geometry import Geometry
    from hertzforge.core.shapes import ShapeSet

    # a time comparison draws its overlay and its stage together, so it takes neither the bar's
    # 3D and 2D nor a component
    data = [project[name] for name in objects if _is_data(project[name])
            and not isinstance(project[name], TimeComparison)]
    sets = [name for name in objects if isinstance(project[name], ShapeSet)]
    table = _picked_table(project, objects)
    stage = _stage_geometry(project, objects)
    stages = _of_type(project, objects, Geometry)
    # one shape set, alone or with what its views are drawn on or read at
    alone = len(sets) == 1 and (len(objects) == 1 or len(objects) == 2 and bool(stages or table))
    drives = _drives(project, objects, records)
    choices = _values_choices(table[1]) if alone and table is not None else ['all']
    from hertzforge.core.channel_table import ChannelTable

    loops: list[str] = []
    forms: list[str] = []
    if len(objects) == 1 and isinstance(project[objects[0]], ChannelTable):
        loops, _environment, forms, _form = _table_views(project[objects[0]], prefs)
    picked = stage is not None and table is not None and len(objects) == 2
    marked = stage is not None and bool(_arrow_dofs(project, objects, table)[0])
    placed: list = []
    if table is not None and stage is not None:
        try:
            placed = project.sensors(table[0])[0]
        except (TypeError, ValueError):
            placed = []
    from hertzforge.core.sine import SineLevelSet, SineSweepSpecification

    specs = [project[name] for name in objects if isinstance(project[name], SineSweepSpecification)]
    level_sets = [project[name] for name in objects if isinstance(project[name], SineLevelSet)]
    sine = (len(objects) == len(specs) + len(level_sets) and len(specs) <= 1
            and len(level_sets) <= 1 and objects)
    if sine:
        data = [*specs, *level_sets]
    tones: list[str] = []
    if sine:
        tones = ([tone.name for tone in specs[0].tones] if specs
                 else list(level_sets[0].tone_names))
    return {
        'tones': tones,
        # a coherence alone reads on the flat plot as curves or as a map
        'coherence_map': len(objects) == 1 and _is_coherence(project[objects[0]]),
        'sine_readings': bool(sine and specs and level_sets and any(
            level.tone in tones for level in level_sets[0].levels)),
        'shapes': alone,
        'values_dofs': choices,
        'environments': loops,
        'table_views': forms,
        # modal FRFs driven at a force draw that force alone
        'arrows': marked and not picked and not drives,
        # the force references modal FRFs can be driven at (`prefs.drive`)
        'drives': drives,
        # channels picked inside the table are the choice, so no role is offered
        'arrow_roles': (table[1].choices() if table is not None and stage is not None
                        and (marked or picked)
                        and not drives
                        and _picked_channels(objects, records or {}, table) is None else []),
        'sensors': bool(placed),
        'projection': len(sets) == len(stages) == 2 and apart(project, *sets),
        # an object with alarm and abort limits to shade on the plot and the stage, or leave off
        'limits': any(bool(getattr(obj, 'limits', None)) for obj in data),
        'complex': any(getattr(obj, 'abscissa_dim', '') == 'frequency'
                       and np.iscomplexobj(obj.ordinate) for obj in data),
        # what the selection opens as where the bar has not been touched
        **({'opens_as': 'matrix_grid'} if len(objects) == 1 and not (records or {}).get(objects[0])
           and _is_whole_matrix(project[objects[0]]) else {}),
    }


def _without_table(project: Any, objects: list[str]) -> list[str] | None:
    """The other two of a geometry, something drawn on it and a channel table; None for
    anything else."""
    from hertzforge.core.geometry import Geometry

    table = _picked_table(project, objects)
    if len(objects) != 3 or table is None or len(_of_type(project, objects, Geometry)) != 1:
        return None
    return [name for name in objects if name != table[0]]


def _why_apart(project: Any, objects: list[str]) -> str:
    """For two shape sets on two geometries, what else to select to compare them; for a
    set and a channel table on two, that nothing reads them together; for a stress and a
    geometry that is not its own, which one is; '' otherwise."""
    from hertzforge.core.shapes import ShapeSet

    sets = _of_type(project, objects, ShapeSet)
    table = _picked_table(project, objects)
    if len(sets) == 1 and table is not None and apart(project, sets[0], table[0]):
        homes = [project.geometry_for(name)[0] for name in (sets[0], table[0])]
        return (f'{sets[0]} is on {homes[0]} and {table[0]} on {homes[1]}, so the channels '
                'are not at its nodes')
    if len(sets) != 2 or not apart(project, *sets):
        return _stress_apart(project, objects)
    homes = [project.geometry_for(name)[0] for name in sets]
    return (f'{sets[0]} is on {homes[0]} and {sets[1]} on {homes[1]}: select both geometries '
            'too to compare them')


def show(project: Any, objects: list[str], records: dict[str, list[int]],
         part: dict[str, Any] | None, prefs: dict[str, Any] | None = None,
         residual: Iterable[str] = ()) -> dict[str, Any]:
    """What `objects` show together: `{'title', 'views', 'note', 'offers'}`,
    read as `prefs` ask (`PREFS`). `residual` names the objects whose Residual item is
    picked, taken out of `records` (`tree.residual_picks`)."""
    prefs = {**PREFS, **(prefs or {})}
    prefs['flat'] = flat = _Asked(prefs['flat'])
    prefs['limits'] = limits = _Asked(prefs['limits'])
    notes: list[str] = []
    views: list[dict] = []
    picked_data = _picked_data(project, objects, records)
    try:
        if picked_data:
            # records picked across data objects are what is compared: no reading of the
            # whole objects (an overlay of every shared channel, a check against a
            # specification) stands in for them
            views, notes = _together(project, objects, records, prefs) or ([], [])
        elif (elements := _element_pick(project, objects, part)) is not None:
            views, notes = _elements_shown(project, elements, records, prefs)
        elif len(objects) == 2:
            paired = _pair(project, objects[0], objects[1], records, prefs)
            if paired is not None:
                views, notes = paired
        elif len(objects) == 3 and (played := _three_played(project, objects, records)):
            views, notes = played
        elif (driven := _driven(project, objects, records, prefs, residual)) is not None:
            views, notes = driven
        elif (staged := _on_geometries(project, objects, records, prefs)) is not None:
            views, notes = staged
        elif (rest := _without_table(project, objects)) is not None:
            # what the other two draw, with the table's arrows and sensors over it (`_marks`)
            paired = _pair(project, rest[0], rest[1], records, prefs)
            if paired is not None:
                views, notes = paired
        if len(objects) > 2 and not views and not picked_data:
            together = _together(project, objects, records, prefs)
            if together is not None:
                views, notes = together
        if not views:
            stage, staged_here = _on_the_one_geometry(project, objects)
            for name in objects:
                if name == stage:
                    continue  # drawn under what is on it
                if name in staged_here:
                    held = _element_pick(project, [stage, name], part)
                    more, said = (_elements_shown(project, held, records, prefs) if held
                                  else _pair(project, stage, name, records, prefs) or ([], []))
                else:
                    more, said = _alone(project, name, records.get(name, []), prefs)
                views += more
                notes += [note for note in said if note not in notes]
            if len(objects) > 1 and views:
                notes.append(_why_apart(project, objects) or 'each object on its own')
    except ProtocolError as error:
        raise refused(str(error)) from None
    notes += _marks(project, views, objects, prefs, records)
    notes += _averaging(project, views, objects, prefs)
    notes += _truncation(project, views, objects, prefs)
    notes += _screened(project, views, objects, records)
    _events_marked(project, views, objects)
    _home(project, views, objects)
    if part and part.get('kind') and len(objects) == 1:
        from .ops_geometry import part_entities
        from .ops_solids import part_solids
        from .verbs import part_key, picked_ids

        held = project[objects[0]]
        entities = part_entities(objects[0], held, part) if hasattr(held, 'elem_group') else None
        if entities is None and part_key(part) in ('solids', 'solid'):
            moved = [int(i) for i in picked_ids(part)] if part_key(part) == 'solid' else None
            entities = part_solids(objects[0], held, moved)
        if entities is not None:
            views = entities
        else:
            notes.append(f'{part["kind"]} {part.get("id", "")} picked; the whole geometry is drawn'.strip())
    offers = _offers(project, objects, prefs, records)
    title = ' and '.join(objects) if len(objects) <= 3 else f'{objects[0]} and {len(objects) - 1} more'
    return {'title': title, 'views': views, 'note': '; '.join(n for n in notes if n),
            'offers': {**offers, 'flat': flat.asked,
                       'limits': offers['limits'] and limits.asked}}
