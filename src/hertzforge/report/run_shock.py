"""A recorded shock run's pulses: each fired pulse over the one required with its tolerance band,
and every pulse as the controller judged it.

A classical shock is judged in time, by its peak, its band and its velocity change; its shock
response spectrum is counted for information. The figure is of what was judged, from the pulse and
the band the run itself was judged against (`pulse_reference`)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from .run_figures import _lines, level_words
from .run_records import NOT_RECORDED, _array, _number, record_of

#: the most pulses one figure overlays: more alike and none is told from another
MOST_PULSES = 6

#: the standards a classical shock is set up to, as they are cited
STANDARDS = {'mil_std_810_516': 'MIL-STD-810 Method 516', 'iec_60068_2_27': 'IEC 60068-2-27'}


def required_text(record: Any) -> str:
    """The pulse required and what it is judged by: 'a half sine of 2 g for 11 ms, positive; to
    MIL-STD-810 Method 516, ...'."""
    pulse, tolerance = (record.resolved.get(key) for key in ('pulse', 'tolerance'))
    if not isinstance(pulse, Mapping):
        return f'the pulse required is {NOT_RECORDED}'
    shape = str(pulse.get('shape') or 'pulse').replace('_', ' ')
    peak, wide = _number(pulse.get('amplitude_g')), _number(pulse.get('duration_ms'))
    said = f'a {shape}' + ('' if peak is None else f' of {peak:.4g} g peak') + (
        '' if wide is None else f' for {wide:.4g} ms') + (
        f', {pulse["polarity"]}' if pulse.get('polarity') else '')
    if not isinstance(tolerance, Mapping):
        return said
    held = _number(tolerance.get('amplitude_frac_of_peak'))
    change = _number(tolerance.get('velocity_change_frac'))
    parts = [*([f'within {100 * held:g} % of its peak at every point of the band']
               if held is not None else []),
             *([f'its velocity change within {100 * change:g} %'] if change is not None else [])]
    name = STANDARDS.get(str(tolerance.get('standard') or ''))
    return said + ('' if name is None else f', to {name}') + (
        f': {" and ".join(parts)}' if parts else '')


def _fired(record: Any) -> list[tuple[int, float]]:
    """(pulse from 1, level in dB) of each pulse fired, in order."""
    return [(k + 1, level) for k, line in enumerate(_lines(record, 'pulses'))
            if (level := _number(line.get('level_db'))) is not None]


def highest_fired(record: Any) -> tuple[float, tuple[int, ...]] | None:
    """The highest level the run fired at and its pulses there, from 1; None where it fired none."""
    fired = _fired(record)
    if not fired:
        return None
    top = max(level for _n, level in fired)
    return top, tuple(n for n, level in fired if level == top)


def pulses_figure(block: Mapping[str, Any], history: Any, objects: Mapping[str, Any], us: Any,
                  object_groups: Sequence[Mapping[str, Any]] | None) -> dict[str, Any] | None:
    """The pulses of the highest level fired, over the pulse required at that level and its band.
    None where the run kept no pulse or no reference."""
    from ..decimate import shared_peak_indices
    from . import MAX_POINTS_PER_CURVE, _compacted, _finite

    record = record_of(objects, str(block.get('source') or ''), object_groups)
    fired = None if record is None else highest_fired(record)
    held = {name: None if record is None else _array(record, 'pulse_reference', name)
            for name in ('time', 'reference', 'band_low', 'band_high')}
    labels = getattr(history, 'block', None)
    if fired is None or labels is None or any(each is None for each in held.values()):
        return None
    level, numbers = fired
    dof = next((str(d) for d in getattr(objects.get(str(block.get('specification') or '')),
                                        'response_dof', None) or ()), str(history.response_dof[0]))
    rows = {int(label.split()[-1]): i for i, label in enumerate(labels)
            if str(history.response_dof[i]) == dof and history.known_dim(i) == 'acceleration'
            and label.startswith('pulse ')}
    shown = [n for n in numbers if n in rows][-MOST_PULSES:]
    if not shown:
        return None
    # the run's reference is in g; the figure is in the unit the pulses are drawn in
    in_g = 9.80665 * 10.0 ** (level / 20.0) / us.transform('acceleration')[0]
    wanted = {name: np.asarray(held[name], dtype=float) * in_g
              for name in ('reference', 'band_low', 'band_high')}
    at = np.asarray(held['time'], dtype=float)
    band = at[np.isfinite(wanted['band_low'])]
    first, last = (band[0], band[-1]) if band.size else (at[0], at[-1])
    around = [first - 0.5 * (last - first), last + 1.5 * (last - first)]

    def curve(x, ys):
        """`ys` on `x` in the window drawn, thinned alike to what a figure holds."""
        inside = np.flatnonzero((x >= around[0]) & (x <= around[1]))
        ys = [y[inside] for y in ys]
        kept = (shared_peak_indices(np.array(ys), MAX_POINTS_PER_CURVE)
                if inside.size > MAX_POINTS_PER_CURVE else np.arange(inside.size))
        return _compacted(x[inside][kept]), [_finite(y[kept]) for y in ys]

    scale = us.transform('time')[0]
    x, (nominal, low, high) = curve(at, list(wanted.values()))
    x = [value / scale for value in x]
    curves = [{'label': 'Required pulse', 'x': x, 'y': nominal, 'gray': True, 'role': 'reference'},
              *({'label': f'Tolerance, {side}', 'x': x, 'y': y, 'color': 1, 'role': 'tolerance',
                 'dash': 'dashed'} for side, y in (('upper', high), ('lower', low)))]
    measured = np.real(np.asarray(history.display_ordinate(us, [rows[n] for n in shown])))
    own, ys = curve(np.asarray(history.abscissa, dtype=float), list(measured))
    curves += [{'label': f'Pulse {n}', 'color': k + (k > 0), 'x': [value / scale for value in own], 'y': y}
               for k, (n, y) in enumerate(zip(shown, ys, strict=True))]
    said = level_words(level)
    count = len(numbers)
    caption = (f'{block.get("caption", "")} — '
               + (f'{count} pulse{"s" * (count != 1)} fired {said}' if len(shown) == count
                  else f'the last {len(shown)} of {count} pulses fired {said}')
               + ('' if not level else ', over the pulse required at that level'))
    return {'kind': 'plot', 'caption': caption, 'logy': False, 'logx': False,
            'x': curves[0]['x'], 'xlabel': f'time [{us.label_text("time")}]',
            'ylabel': f'acceleration [{us.label_text("acceleration")}]', 'curves': curves,
            'xrange': [around[0] / scale, around[1] / scale]}


def _mark(value: Any) -> str:
    number = _number(value if value is None else float(value))
    return 'not judged' if number is None else 'within' if number else 'outside'


def judged_table(record: Any) -> tuple[list[str], list[list[str]]] | None:
    """Every pulse of a Classical Shock or an SRS run as the controller judged it at its level."""
    lines = _lines(record, 'pulses')

    def held(name: str) -> Any:
        found = _array(record, 'pulses', name)
        return None if found is None or len(found) != len(lines) else np.ravel(found)

    if not lines:
        return None
    rows = []
    if record.test == 'classical_shock':
        headers = ['Pulse', 'Level', 'Peak, of the required', 'Velocity change, of the required',
                   'Tolerance band', 'Velocity change', 'Substitution', 'Verdict']
        columns = [held(name) for name in ('peak_ratio', 'velocity_change_ratio', 'envelope_pass',
                                           'velocity_pass', 'substitution_pass', 'passed')]
        if any(each is None for each in columns):
            return None
        for (n, level), values in zip(_fired(record), zip(*columns, strict=True), strict=True):
            rows.append([str(n), level_words(level)[3:],
                         *(NOT_RECORDED if _number(float(each)) is None else f'{100 * each:.1f} %'
                           for each in values[:2]), *map(_mark, values[2:])])
        return headers, rows
    headers = ['Pulse', 'Level', 'Largest error', 'Bands outside alarm', 'Bands outside abort',
               'Verdict']
    columns = [held(name) for name in ('worst_error', 'worst_band', 'alarm_bands', 'abort_bands',
                                       'passed')]
    if any(each is None for each in columns):
        return None
    for (n, level), (error, at, alarm, abort, passed) in zip(
            _fired(record), zip(*columns, strict=True), strict=True):
        rows.append([str(n), level_words(level)[3:],
                     NOT_RECORDED if not np.isfinite(error) else f'{error:+.2f} dB at {at:.4g} Hz',
                     *(NOT_RECORDED if not np.isfinite(each) else f'{each:g}'
                       for each in (alarm, abort)), _mark(passed)])
    return headers, rows
