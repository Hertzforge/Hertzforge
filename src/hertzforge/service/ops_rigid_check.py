"""Rigid Body Check: a time history against a geometry, each channel
scored by TRAC and sTRAC against the rigid motion the other channels
give it (`Project.rigid_body_check`, `core.rigid_check`).

The reading is a bar a channel of each score, the picked channel's
measured trace over what the others give it, the scores as a table, and
what was and was not judged. A row picked in the table draws that
channel. Nothing is added to the project.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from hertzforge.core.rigid_check import (
    GAIN_OFF,
    MEASURED,
    RIGID,
    TRAC_LOW,
    TURNS_LITTLE,
)

from . import views as v
from .descriptors import Operation, Param
from .ops_project import RECORDS, _source, picked_records
from .ops_time_compare import comparison_views
from .protocol import refused

GEOMETRY = Param('geometry', 'Geometry (blank: the one it is drawn on)', 'enum', default='',
                 options_from='objects:geometry')
LOW = Param('low', 'Band from (0: no lower edge)', 'number', default=0.0, unit='Hz', min=0.0)
HIGH = Param('high', 'Band to (0: no upper edge)', 'number', default=0.0, unit='Hz', min=0.0)
#: the channel drawn, from 1 among those scored: set by picking its row in the score table
STATION = Param('station', 'Channel', 'integer', default=1, min=1, step=1, in_view=True)

#: the channels said one by one in the reading, at most
SAID = 12


def _percent(value: float | None) -> str:
    return '' if value is None else f'{100.0 * value:.1f}'


def rigid_body_check(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.rigid_body_check`: the history's channels filtered to the
    band, taken to the six rigid motions of the geometry and back, and
    each scored against what the others give it. The views are the TRAC
    bars, the sTRAC bars, the picked channel's two traces with the part
    scored marked, the score table and the summary."""
    name = params['source']
    try:
        check = project.rigid_body_check(
            name, params['geometry'] or None, band=(params['low'], params['high']),
            records=picked_records(project, name, params['records']))
    except (TypeError, ValueError) as error:
        raise refused(str(error)) from None
    on = params['geometry'] or project.geometry_for(name)[0]
    scored = check.scored
    judged = [one for one in scored if not one.reason]
    wrong = [one for one in judged if one.off]
    low, high = check.band
    band = ('as it stands, not filtered' if low is None and high is None
            else f'above {low:g} Hz' if high is None else f'below {high:g} Hz' if low is None
            else f'{low:g} to {high:g} Hz')
    data = check.comparison

    # a channel that was not scored, or is not judged by its scores, draws no bar: a bar
    # under the line would say it was judged
    labels = [one.dof for one in check.channels]
    said = [one.off or one.reason or None for one in check.channels]
    drawn = [one.trac is not None and not one.reason for one in check.channels]
    trac = v.bars(f'TRAC of {name} against the rigid motion of {on}', 'TRAC', None, labels,
                  [one.trac if show else None
                   for one, show in zip(check.channels, drawn, strict=True)],
                  under=TRAC_LOW, notes=said, floor=0.0)
    strac = v.bars(f'sTRAC of {name} against the rigid motion of {on}', 'sTRAC', None, labels,
                   [one.strac if show else None
                    for one, show in zip(check.channels, drawn, strict=True)],
                   under=1.0 - GAIN_OFF, over=1.0 + GAIN_OFF, notes=said, baseline=1.0)

    select = {'op': 'project.rigid_body_check',
              'params': {key: value for key, value in params.items() if key != 'station'}}
    overlay = comparison_views(name, data, [params['station'] - 1], (MEASURED, RIGID))[0]
    cells = [[str(one.station + 1), one.dof, f'{one.trac:.4f}', f'{one.strac:.3f}',
              _percent(one.residual), _percent(one.level),
              '' if one.leverage is None else f'{one.leverage:.2f}',
              'yes' if one.fitted else 'no', one.off or one.reason]
             for one in scored]
    table = v.table(f'{name} on {on}: scores, {data.start:g} s to {data.stop:g} s',
                    ['Channel', 'DOF', 'TRAC', 'sTRAC', 'Not given [%]', 'Level [%]', 'Leverage',
                     'In the fit', 'Note'], cells)
    table['select'] = {**select, 'param': 'station', 'column': 0}

    rows = [v.row('Geometry', on, None, 'info'),
            v.row('Band', band, None, 'info'),
            v.row('Scored', f'{data.start:g} s to {data.stop:g} s'
                  + ('' if low is None and high is None
                     else ': the ends, where the filter settles, are left out'), None, 'info'),
            v.row('Channels', f'{len(judged)} judged of {len(check.channels)} on {on}', None,
                  'info' if len(judged) == len(check.channels) else 'warn'),
            v.row('Rigid motions read', f'{check.motions} of 6', None,
                  'info' if check.motions == 6 else 'warn'),
            v.row('Rigid part', f'{100.0 * check.rigid:.2f} % of the channels\' mean square', None,
                  'info'),
            v.row('Rotation', f'{100.0 * check.rotation:.1f} % of the rigid motion at the '
                  'sensors: what a sensor\'s position is checked by', None,
                  'info' if check.rotation >= TURNS_LITTLE else 'warn')]
    if not judged:
        rows.append(v.row('Result', 'no channel could be judged', None, 'warn'))
    else:
        lowest = min(judged, key=lambda one: one.trac)
        gains = np.array([one.strac for one in judged])
        rows += [v.row('Lowest TRAC', f'{lowest.trac:.4f} at {lowest.dof}', None, 'info'),
                 v.row('sTRAC', f'{gains.min():.3f} to {gains.max():.3f}', None, 'info'),
                 v.row('Result', f'{len(judged) - len(wrong)} of {len(judged)} channels judged '
                       'move with the others and read what they give'
                       + ('' if wrong else f': TRAC at least {TRAC_LOW:g}, sTRAC within '
                          f'{GAIN_OFF:g} of 1'), None, 'warn' if wrong else 'pass')]
    rows += [v.row(one.dof, one.off, None, 'warn') for one in wrong[:SAID]]
    if len(wrong) > SAID:
        rows.append(v.row('And', f'{len(wrong) - SAID} more, in the table', None, 'warn'))
    apart = [one for one in check.channels if one.reason]
    rows += [v.row(one.dof, ('not scored: ' if one.trac is None else 'not judged: ') + one.reason,
                   None, 'info') for one in apart[:SAID]]
    if len(apart) > SAID:
        rows.append(v.row('And', f'{len(apart) - SAID} more not judged', None, 'info'))
    rows += v.notes(check.notes, 'warn')
    return [trac, strac, overlay, table,
            v.reading(f'Rigid body check of {name} on {on}', rows)]


OPERATIONS = (
    Operation(
        id='project.rigid_body_check', title='Rigid Body Check', workspace='signals',
        summary='A geometry checked against the motion its sensors measured. Below its first '
                'elastic mode a structure moves as a rigid body: the channels, filtered to a '
                'band below that mode, are taken to the six rigid motions of the geometry and '
                'back, and each channel is scored against what the others give it. A low TRAC '
                'is a sensor in the wrong place or turned the wrong way, or a part that moves '
                'on its own. An sTRAC away from 1 with a TRAC near 1 is a channel that reads '
                'more or less than it should, as with a sensitivity entered wrong, and an '
                'sTRAC near -1 a reversed polarity. A sensor\'s position is checked only as '
                'far as the test turns the structure. Nothing is added to the project.',
        params=(_source('rigid_body_check', 'Time history'), GEOMETRY, LOW, HIGH, RECORDS,
                STATION),
        outputs=('bars', 'bars', 'spectrum', 'table', 'reading'), run=rigid_body_check),
)
