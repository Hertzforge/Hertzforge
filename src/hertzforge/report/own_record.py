"""What a run's own record says of its result, for a run of a module that has no report template of
its own yet: its verdict, the highest level it came to, and its controls one by one.

Everything here is what the control service wrote. Nothing is compared or judged again, so a
report made of it cannot say other than the run did."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from .run_readings import channel_name, full_level_span, judged_any, read, service_words
from .run_records import NOT_RECORDED, _array, _db, _number

#: a table: its caption's end, its headers and its rows
Table = tuple[str, list[str], list[list[str]]]


def _judged(record: Any) -> tuple[Mapping[str, Any], list[Mapping[str, Any]]]:
    summary = getattr(record, 'outcome_summary', None)
    summary = summary if isinstance(summary, Mapping) else {}
    return summary, [each for each in summary.get('judged') or [] if isinstance(each, Mapping)]


def _name(record: Any, judged: Mapping[str, Any]) -> str:
    index, label = judged.get('index'), str(judged.get('label') or '')
    if index is None:
        return label or 'the run'
    channel = channel_name(record, index)
    return f'{channel}, {label}' if label and label != channel else channel


def _where(record: Any, judged: list[Mapping[str, Any]]) -> str:
    """'101Z+ and 102Z+; the floor at 103Z+': the channels, and the channels of each part."""
    parts: dict[str, list[str]] = {}
    for each in judged:
        index, label = each.get('index'), str(each.get('label') or '')
        channel = '' if index is None else channel_name(record, index)
        held = parts.setdefault('' if label == channel else label, [])
        if channel and channel not in held:
            held.append(channel)
    said = []
    for part, channels in parts.items():
        names = ' and '.join(filter(None, (', '.join(channels[:-1]), *channels[-1:])))
        said.append(f'the {part} at {names}' if part and names else part or names or 'the run')
    return '; '.join(said)


def _all_within(judged: Mapping[str, Any]) -> bool:
    return judged.get('within') == judged.get('judged')


def verdict_text(record: Any) -> str:
    """The run's verdict against its tolerances as its outcome summary gives it, with what it was
    judged on; for a run that judged nothing, that, and that it did not reach full level."""
    summary, judged = _judged(record)
    if not summary:
        return f'the outcome summary is {NOT_RECORDED}'
    if summary.get('error'):
        return f'the outcome summary could not be made: {summary["error"]}'
    held = _number(summary.get('full_level_s'))
    if held is not None and (span := full_level_span(record)):
        # the summary counts from the change of level; the page's other times are of the hold
        held = span[1] - span[0]
    on = service_words(summary.get('judged_on'))
    if not any(map(judged_any, judged)):
        said = 'nothing was judged'
        if held is None:
            said += ', since the run did not reach full level'
        return said + (f'. The test judges {on}' if on else '')
    outside = [each for each in judged if judged_any(each) and not _all_within(each)]
    left = [each for each in judged if not judged_any(each)]
    said = (f'outside at {_where(record, outside)}' if outside else
            'within at every control' if summary.get('all_within') is True else
            'the record gives no verdict')
    if left:
        said += f'; nothing was judged at {_where(record, left)}'
    return (said + (f'; judged on {on}' if on else '')
            + ('' if held is None else f'; {held:.4g} s at full level'))


def level_reached_text(record: Any) -> str:
    """The highest level the run came to, by its log, else the level it ended at."""
    found = read(record)
    levels = [level for _at, level in (*found.levels, *found.fired)]
    if levels:
        return _db(max(levels))
    return NOT_RECORDED if found.level_db is None else _db(found.level_db)


def schedule_text(record: Any) -> str:
    """'a dwell at 62 Hz', 'a sweep from 20 to 2000 Hz': what a sine run was set up to run."""
    test = (record.setup.get('config') or {}).get('test')
    if not isinstance(test, Mapping) or not test.get('kind'):
        return NOT_RECORDED
    kind = str(test['kind']).replace('_', ' ')
    band, at = test.get('band_hz'), _number(test.get('freq_hz'))
    if at is not None:
        return f'a {kind} at {at:g} Hz'
    if isinstance(band, list) and len(band) == 2 and None not in map(_number, band):
        return f'a {kind} from {band[0]:g} to {band[1]:g} Hz'
    return f'a {kind}'


def judged_table(record: Any) -> Table | None:
    """What the run judged, a row a control (or a part at a control): how much of it was within its
    tolerance, the tolerance and the worst."""
    _summary, judged = _judged(record)
    rows = []
    for each in judged:
        band = each.get('tolerance_db')
        gate = _number((each.get('tolerance') or {}).get('gate_rms_error_pct')
                       if isinstance(each.get('tolerance'), Mapping) else None)
        if isinstance(band, list) and len(band) == 2:
            allowed = ' to '.join('no limit' if _number(b) is None else f'{b:+g} dB' for b in band)
        else:
            allowed = 'its own' if gate is None else f'{gate:g} % rms error'
        worst = next(iter(each.get('worst') or ()), {})
        error, hz = _number(worst.get('error_db')), _number(worst.get('hz'))
        percent = _number(worst.get('rms_error_pct'))
        said = (_signed(error) + ('' if hz is None else f' at {hz:g} Hz') if error is not None
                else f'{percent:.2f} % rms error' if percent is not None else NOT_RECORDED)
        count, within = _number(each.get('judged')), _number(each.get('within'))
        if not count:
            said = '-'
        rows.append([_name(record, each), 'not judged' if not judged_any(each) else
                     'within' if _all_within(each) else 'outside',
                     'none judged' if not count else NOT_RECORDED if within is None else
                     f'{within:g} of {count:g} {each.get("basis") or "items"}', allowed, said])
    return ('', ['Control', 'Verdict', 'Within', 'Tolerance', 'Worst'], rows) if rows else None


def _plays(record: Any) -> list[Mapping[str, Any]]:
    """The plays the run judged, in order, each with its number."""
    lines = (record.results.get('plays') or {}).get('records') or ()
    return [{**line['row'], 'number': line.get('play', k + 1)} for k, line in enumerate(lines)
            if isinstance(line, Mapping) and isinstance(line.get('row'), Mapping)
            and isinstance(line['row'].get('verdict'), Mapping)]


def _percent(value: Any) -> str:
    found = _number(value)
    return NOT_RECORDED if found is None else f'{found:.2f} %'


def _signed(error: float) -> str:
    return f'{round(float(error), 2) + 0.0:+.2f} dB'


def _passed(verdict: Mapping[str, Any]) -> str:
    return {True: 'passed', False: 'not passed'}.get(verdict.get('passed'), 'no verdict')


def plays_table(record: Any) -> Table | None:
    """Every play of a MIMO TWR run: its level, its verdict and its error over all controls."""
    rows = [[str(row['number']),
             NOT_RECORDED if _number(row.get('rung_db')) is None else _db(row['rung_db']),
             _passed(row['verdict']), _percent(row['verdict'].get('global_rms_error_pct'))]
            for row in _plays(record)]
    return ('', ['Play', 'Level', 'Verdict', 'Rms error, all controls'], rows) if rows else None


def last_play_table(record: Any) -> Table | None:
    """Each control in the last play at the highest level the run came to."""
    plays = _plays(record)
    levels = [_number(row.get('rung_db')) for row in plays]
    held = [level for level in levels if level is not None]
    if not held:
        return None
    last = plays[max(k for k, level in enumerate(levels) if level == max(held))]
    predicted = ((record.end or {}).get('engine') or {}).get('prediction') or {}
    gates = {str(each.get('channel')): _number(each.get('gate_pct'))
             for each in predicted.get('controls') or () if isinstance(each, Mapping)}
    rows = []
    for each in last['verdict'].get('controls') or ():
        gate = gates.get(str(each.get('channel')))
        rows.append([channel_name(record, each.get('channel')), _passed(each),
                     _percent(each.get('rms_error_pct')),
                     NOT_RECORDED if gate is None else f'{gate:g} %',
                     _percent(each.get('peak_error_pct'))])
    return (f' {last["number"]}, the last at {_db(max(held))}',
            ['Control', 'Verdict', 'Rms error', 'Rms error allowed', 'Peak error'],
            rows) if rows else None


def sine_table(record: Any) -> Table | None:
    """Each control of a MIMO Sine run over all of it, as its report at the end gives it."""
    report = (record.end or {}).get('report')
    held = report.get('controls') if isinstance(report, Mapping) else None
    rows = []
    for each in held or ():
        error, hz, phase, alarm = (_number(each.get(key)) for key in (
            'worst_error_db', 'worst_error_hz', 'worst_phase_error_deg', 'alarm_s'))
        rows.append([channel_name(record, each.get('channel')),
                     NOT_RECORDED if error is None else _signed(error),
                     '-' if hz is None else f'{hz:g} Hz',
                     'no phase specified' if phase is None else f'{phase:.2f} deg',
                     NOT_RECORDED if alarm is None else f'{alarm:g} s'])
    return ('', ['Control', 'Worst error', 'At', 'Worst phase error', 'Outside its alarm band'],
            rows) if rows else None


def _named_errors(names: Sequence[Any], errors: np.ndarray | None, control: int) -> str:
    """'t1 +0.10 dB, t2 -0.32 dB': each part's error at one control."""
    if errors is None:
        return 'none'
    said = [f'{names[k] if k < len(names) else k + 1} '
            + (_signed(errors[k, control]) if np.isfinite(errors[k, control]) else 'not read')
            for k in range(len(errors))]
    return ', '.join(said) or 'none'


def mixed_table(record: Any) -> Table | None:
    """Each control of a MIMO Mixed run at the last reading at the highest level it came to: the
    floor's error, and each tone's and band's, against their references at that level."""
    level, time, floor = (_array(record, 'drive_levels', key)
                          for key in ('level_db', 'time', 'floor_error_db'))
    if level is None or time is None or floor is None or floor.ndim != 3:
        return None
    # a block of points a record, the last of them filled only as far as the run went
    floor = np.moveaxis(floor, 1, 0).reshape(floor.shape[1], -1)
    level, time = level.ravel(), time.ravel()
    read = np.isfinite(level) & np.isfinite(time) & np.isfinite(floor).any(axis=0)
    if not read.any():
        return None
    top = float(level[read].max())
    at = int(np.flatnonzero(read & (level == top))[-1])

    def parts(result: str) -> np.ndarray | None:
        error, when = _array(record, result, 'error_db'), _array(record, result, 'time')
        if error is None or when is None or error.ndim != 4:
            return None
        same = np.flatnonzero(when.ravel() == time[at])
        held = np.moveaxis(error, 0, 2).reshape(*error.shape[1:3], -1)
        return held[:, :, same[-1]] if same.size else None

    tones, bands = parts('tone_levels'), parts('band_levels')
    described = {key: record.results.get(key) or {} for key in ('tone_levels', 'band_levels')}
    channels = ((record.results.get('drive_levels') or {}).get('channels') or {}).get('responses')
    channels = channels if channels and len(channels) == len(floor) else range(1, len(floor) + 1)
    folded = _array(record, 'band_levels', 'folded')
    names = [f'{name}{" (in the floor)" if folded is not None and np.nanmax(folded[:, k]) else ""}'
             for k, name in enumerate(described['band_levels'].get('bands') or ())]
    rows = [[channel_name(record, channel),
             _signed(floor[k, at]) if np.isfinite(floor[k, at]) else 'not read',
             _named_errors(described['tone_levels'].get('tones') or (), tones, k),
             _named_errors(names, bands, k)] for k, channel in enumerate(channels)]
    return (f': {time[at]:g} s from engage, at {_db(top)}, each against its reference at that level',
            ['Control', 'Floor error', 'Tones', 'Bands'], rows)


#: each module with no template of its own: what its report says it is, and its own tables as
#: (form, caption, the sentence that names it)
TABLES = {
    'mimo_twr': (('own_plays', 'Every play',
                  'Every play the run judged, with its verdict'),
                 ('own_last_play', 'Each control at play',
                  ('Each control in the last play at the highest level, with the error the run '
                   'measured'))),
    'mimo_sine': (('own_sine', 'Each control over the whole run',
                   ('The largest error the controller read at each control, at any level and in the '
                    'moments after a change of level, which the tolerance is not held to')),),
    'mimo_mixed': (('own_mixed', 'Each control as the controller last read it',
                    'The errors the controller read at the highest level the run came to'),),
}
READERS = {'own_judged': judged_table, 'own_plays': plays_table, 'own_last_play': last_play_table,
           'own_sine': sine_table, 'own_mixed': mixed_table}


def own_table(block: Mapping[str, Any], record: Any) -> dict[str, Any] | None:
    """The table block `block` drawn from `record`; None where the record does not hold it."""
    found = READERS[block['form']](record)
    if found is None:
        return None
    end, headers, rows = found
    return {'kind': 'table', 'caption': f'{block.get("caption", "")}{end}', 'headers': headers,
            'rows': rows}
