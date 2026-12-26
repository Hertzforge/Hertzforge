"""An accelerometer's calibration record (`schema/sensor-calibration.schema.json`),
read and written out as a certificate.

The control service writes a record when a sensor comparison ends
(`calibrate.sensor.*`, `docs/sensor-calibration.md`), to `calibration/sensors/`
in the data folder, on the simulator to `calibration/sensors/simulated/`. This
module reads one back and draws it as a printable page beside the station's
(`core.station_record`): a summary of the sensor, the reference and its class,
the result's kind in words (Calibration or Check), the sensitivity at the
reference frequency with its expanded uncertainty and the overall result; a
figure of the deviation, with the tolerance band, and the phase against
frequency; each point with its uncertainty, TUR and result; linearity; what
held the two channels' mismatch; the mounting; the budget at the reference
point; the method; and the record's own statements.

The record is the evidence; the certificate only shows it. Nothing on it is
computed that the record does not hold, except whether the record passed, by
the station records' rule: every point's result a pass, a pass in the guard
band, or an indication. A result is always printed in words with its own shape
beside it, never by colour alone.

A record whose acceptance gives the date the sensor is due again (`due_on`)
has it printed as the next due date, and a report judges the sensor by it
against the test's dates. A record without one (written before it, or with no
sensitivity accepted) is said to state none; no due date is invented.

`read` and `check` refuse, by name, a record the schema refuses in the ways
that matter to a reader: another form, a missing member, a kind that does not
follow the reference's class, neither the station record nor the channel swap,
a point without its sensitivity, deviation, uncertainty or result, or a due date
not written YYYY-MM-DD or not after the record's date.
`find` lists the records of a data folder by sensor serial, for the report.
"""

from __future__ import annotations

import datetime as _datetime
import math
import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from .calibration import EXPIRED, LAPSES, DateSpan, judge
from .ranges import low_to_high
from .station_record import PASSING, VERDICTS, _e, _facts, _table, load, page

#: the record's file form
FORMAT = 'hertzforge-sensor-calibration/1'

#: the members a record cannot be read without
REQUIRED = ('format', 'record_id', 'kind', 'procedure', 'date', 'written_at', 'sensor',
            'mounting', 'reference', 'decision_rule', 'results')

#: the members a frequency point cannot be read without
POINT_REQUIRED = ('hz', 'level_g', 'ratio', 'ratio_phase_deg', 'reference_mv_per_g',
                  'sensitivity_mv_per_g', 'deviation_pct', 'deviation_db', 'result')

#: each reference class in words, and the kind of result it gives
CLASSES = {
    'reference_standard': ('reference standard, with an accredited calibration across the band',
                           'calibration'),
    'calibrated_gauge': ('calibrated gauge, with a current calibration card', 'check'),
    'working': ('working gauge, its sensitivity set by an earlier comparison', 'check'),
}

#: the record's kind as the certificate names it
KINDS = {'calibration': 'Calibration', 'check': 'Check'}

#: each mounting arrangement in words
ARRANGEMENTS = {
    'stacked_on_reference': 'stacked on the reference’s top face',
    'stacked_on_block': 'on a block or fixture the reference is also mounted to',
    'side_by_side': 'beside the reference on the shaker’s table',
}

#: where the control service keeps sensor records, under the data folder,
#: and the simulator's beneath it
RECORDS_FOLDER = ('calibration', 'sensors')
SIMULATED_FOLDER = 'simulated'

_DATE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_RECORD_ID = re.compile(r'^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,119}$')


class SensorRecordError(ValueError):
    """A sensor calibration record that cannot be read, in words."""


def read(path: str | os.PathLike) -> dict[str, Any]:
    """The sensor calibration record at `path`, as written.

    Raises `SensorRecordError` for a file that is not JSON, not a record of
    this form, or not whole.
    """
    return check(load(path, SensorRecordError), str(path))


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _point(point: Any, where: str) -> None:
    if not isinstance(point, Mapping):
        raise SensorRecordError(f'{where} is not an object')
    missing = [key for key in POINT_REQUIRED if key not in point]
    if missing:
        raise SensorRecordError(f'{where} has no {", ".join(missing)}')
    for key in ('hz', 'level_g', 'ratio', 'reference_mv_per_g', 'sensitivity_mv_per_g'):
        if not _number(point[key]) or point[key] <= 0:
            raise SensorRecordError(f'{where} has a {key} that is not a number above zero')
    for key in ('ratio_phase_deg', 'deviation_pct', 'deviation_db'):
        if not _number(point[key]):
            raise SensorRecordError(f'{where} has a {key} that is not a number')
    result = point['result']
    if not isinstance(result, Mapping):
        raise SensorRecordError(f'{where} has no result')
    lacking = [key for key in ('error_pct', 'terms', 'expanded_pct', 'verdict')
               if key not in result]
    if lacking:
        raise SensorRecordError(f'{where}: its result has no {", ".join(lacking)}')
    if result['verdict'] not in VERDICTS:
        raise SensorRecordError(f'{where}: its result {result["verdict"]!r} is not one of '
                                f'{", ".join(VERDICTS)}')
    if not _number(result['expanded_pct']) or result['expanded_pct'] < 0:
        raise SensorRecordError(f'{where}: its expanded uncertainty is not a number of zero '
                                'or more')
    if not isinstance(result['terms'], list):
        raise SensorRecordError(f'{where}: its budget is not a list of terms')


def check(record: Any, where: str = 'the record') -> dict[str, Any]:
    """`record` when it is a sensor calibration record of this form; else
    `SensorRecordError`, naming what is wrong."""
    if not isinstance(record, Mapping):
        raise SensorRecordError(f'{where} is not a sensor calibration record: it is not an '
                                'object')
    if record.get('format') != FORMAT:
        raise SensorRecordError(f'{where} is not a sensor calibration record of the form '
                                f'{FORMAT} (its format is {record.get("format")!r})')
    missing = [key for key in REQUIRED if key not in record]
    if missing:
        raise SensorRecordError(f'{where} has no {", ".join(missing)}')
    if not isinstance(record['record_id'], str) or not _RECORD_ID.match(record['record_id']):
        raise SensorRecordError(f'{where} has a record id {record["record_id"]!r} that is not '
                                'a plain name')
    if not isinstance(record['date'], str) or not _DATE.match(record['date']):
        raise SensorRecordError(f'{where} has a date {record["date"]!r} not written YYYY-MM-DD')
    accepted = record.get('acceptance')
    if isinstance(accepted, Mapping) and 'due_on' in accepted:
        due = accepted['due_on']
        if not isinstance(due, str) or not _DATE.match(due):
            raise SensorRecordError(f'{where} has a due date {due!r} not written YYYY-MM-DD')
        try:
            after = _datetime.date.fromisoformat(due) > \
                _datetime.date.fromisoformat(record['date'])
        except ValueError:
            raise SensorRecordError(f'{where} has a due date {due!r} or a date '
                                    f'{record["date"]!r} that is not a day of the calendar'
                                    ) from None
        if not after:
            raise SensorRecordError(f'{where} has a due date {due} that is not after its '
                                    f'date, {record["date"]}')
    if record['kind'] not in KINDS:
        raise SensorRecordError(f'{where} is of kind {record["kind"]!r}, neither a calibration '
                                'nor a check')
    sensor = record['sensor']
    if not isinstance(sensor, Mapping) or not sensor.get('serial') or not sensor.get('model'):
        raise SensorRecordError(f'{where} does not name the sensor’s model and serial')
    mounting = record['mounting']
    if not isinstance(mounting, Mapping) or mounting.get('arrangement') not in ARRANGEMENTS:
        raise SensorRecordError(f'{where} has a mounting that is not one of '
                                f'{", ".join(ARRANGEMENTS)}')
    reference = record['reference']
    if not isinstance(reference, Mapping) or reference.get('reference_class') not in CLASSES:
        raise SensorRecordError(f'{where} has a reference whose class is not one of '
                                f'{", ".join(CLASSES)}')
    follows = CLASSES[reference['reference_class']][1]
    if record['kind'] != follows:
        raise SensorRecordError(f'{where} is of kind {record["kind"]!r}, but a comparison '
                                f'against a {reference["reference_class"].replace("_", " ")} '
                                f'is a {follows}')
    if (reference['reference_class'] == 'working') != bool(reference.get('source_record')):
        raise SensorRecordError(f'{where}: a working gauge, and only a working gauge, names the '
                                'record its sensitivity came from (source_record)')
    if not isinstance(reference.get('sensitivity'), list) or not reference['sensitivity']:
        raise SensorRecordError(f'{where} has a reference with no sensitivity')
    if not isinstance(record.get('station_record'), Mapping) \
            and not isinstance(record.get('channel_swap'), Mapping):
        raise SensorRecordError(f'{where} names neither the station record in force nor the '
                                'channel swap, so the channels’ mismatch was not held')
    results = record['results']
    if not isinstance(results, Mapping) or 'reference_point' not in results:
        raise SensorRecordError(f'{where} has no result at the reference frequency')
    _point(results['reference_point'], f'{where}: the reference point')
    response = results.get('response', [])
    if not isinstance(response, list):
        raise SensorRecordError(f'{where} has a response that is not a list of points')
    for k, point in enumerate(response):
        _point(point, f'{where}: response point {k + 1}')
    return dict(record)


def points(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every frequency point of `record`, the reference point among them, in
    order of frequency."""
    results = record.get('results') or {}
    held = [results.get('reference_point'), *(results.get('response') or [])]
    return sorted((dict(p) for p in held if isinstance(p, Mapping)),
                  key=lambda p: float(p.get('hz', 0)))


def passed(record: Mapping[str, Any]) -> bool:
    """Whether the record passed: every point's result a pass, a pass in the
    guard band, or an indication."""
    return all(str((p.get('result') or {}).get('verdict')) in PASSING for p in points(record))


def kind_words(record: Mapping[str, Any]) -> str:
    """'Calibration' or 'Check', as the record's kind names it."""
    return KINDS.get(str(record.get('kind')), str(record.get('kind', '')))


# ---- finding a sensor's records -----------------------------------------

def records_folder(root: str | os.PathLike) -> Path:
    """Where the control service keeps sensor records under the data
    folder `root`."""
    return Path(root).joinpath(*RECORDS_FOLDER)


def find(root: str | os.PathLike | None = None, cited: Iterable[tuple[str, bool]] = ()
         ) -> dict[str, list[tuple[dict[str, Any], bool]]]:
    """The sensor records held, by sensor serial, each with whether it was
    made on the simulator; those not made on the simulator first, each set
    newest first.

    `root` is a data folder: its `calibration/sensors/` and the simulator's
    `calibration/sensors/simulated/`. `cited` adds records by path, each with
    whether the run that cited it was simulated. A file that is not a sensor
    record is passed over: a record that cannot be read states nothing.
    """
    paths: list[tuple[Path, bool]] = []
    if root is not None:
        held = records_folder(root)
        for folder, simulated in ((held, False), (held / SIMULATED_FOLDER, True)):
            if folder.is_dir():
                paths.extend((p, simulated) for p in sorted(folder.glob('*.json')))
    paths.extend((Path(p), bool(s)) for p, s in cited)
    found: dict[str, list[tuple[dict[str, Any], bool]]] = {}
    seen: set[tuple[str, bool]] = set()
    for path, simulated in paths:
        try:
            record = read(path)
        except SensorRecordError:
            continue
        key = (record['record_id'], simulated)
        if key in seen:
            continue
        seen.add(key)
        found.setdefault(str(record['sensor']['serial']), []).append((record, simulated))
    for held in found.values():
        held.sort(key=lambda r: (not r[1], str(r[0].get('date')), str(r[0].get('written_at'))),
                  reverse=True)
    return found


def due_on(record: Mapping[str, Any]) -> str | None:
    """The date the record's acceptance says the sensor is due again
    (YYYY-MM-DD), or None when it states none."""
    accepted = record.get('acceptance')
    due = accepted.get('due_on') if isinstance(accepted, Mapping) else None
    return due if isinstance(due, str) else None


def due_words(due: str, span: DateSpan | None) -> str:
    """The due date `due` judged against the test's dates `span` as the
    channel table's expiration is judged (`core.calibration.judge`): the
    sensor is in date through its due date."""
    if span is None:
        return f'due {due}, not judged: no test date'
    status, days = judge(_datetime.date.fromisoformat(due), span)
    if status == EXPIRED:
        return f'due {due}, expired {days} day{"s" * (days != 1)} before the test'
    if status == LAPSES:
        return f'due {due}, lapses during the test'
    return f'due {due}, in date for the test'


def report_words(record: Mapping[str, Any], simulated: bool = False,
                 span: DateSpan | None = None) -> str:
    """A sensor record in a report's words: its kind, its id, its date, its
    result, the sensitivity accepted, and its due date judged against the
    test's dates `span` (`due_words`), or that it states none."""
    parts = [f'{kind_words(record).lower()} record {record.get("record_id")}'
             + (' (on the simulator)' if simulated else ''),
             f'dated {record.get("date")}',
             'passed' if passed(record) else 'did not pass']
    accepted = record.get('acceptance')
    if isinstance(accepted, Mapping) and _number(accepted.get('as_left_mv_per_g')):
        parts.append(f'{accepted["as_left_mv_per_g"]:.4g} mV/g accepted')
    else:
        parts.append('no sensitivity accepted')
    due = due_on(record)
    parts.append(due_words(due, span) if due else 'no due date stated by the record')
    return ', '.join(parts)


# ---- the certificate ----------------------------------------------------

def _fmt(value: Any, digits: int = 4, unit: str = '', signed: bool = False) -> str:
    if not _number(value):
        return '-'
    text = f'{value:+.{digits}g}' if signed else f'{value:.{digits}g}'
    return f'{text} {unit}'.rstrip()


def _fixed(value: Any, places: int, unit: str = '', signed: bool = False) -> str:
    if not _number(value):
        return '-'
    text = f'{value:+.{places}f}' if signed else f'{value:.{places}f}'
    return f'{text} {unit}'.rstrip()


def _verdict_of(point: Mapping[str, Any]) -> str:
    result = point.get('result') if isinstance(point.get('result'), Mapping) else {}
    words, mark = VERDICTS.get(str(result.get('verdict')), (str(result.get('verdict', '-')), '?'))
    return (f'<span class="verdict"><span class="mark" aria-hidden="true">{mark}</span> '
            f'{_e(words)}</span>')


def _distribution(d: Any) -> str:
    if not isinstance(d, Mapping):
        return '-'
    kind = d.get('kind')
    if kind == 'rectangular':
        return 'rectangular, half-width'
    if kind == 'standard':
        return 'standard uncertainty'
    if kind == 'normal':
        return f'normal, expanded at k = {d.get("k")}'
    return str(kind)


def _phase(point: Mapping[str, Any]) -> Any:
    return point.get('phase_deg', point.get('ratio_phase_deg'))


def _hz(value: float) -> str:
    return f'{value / 1000:g} k' if value >= 1000 else f'{value:g}'


def _nice_step(span: float, ticks: int = 5) -> float:
    raw = span / max(ticks, 1)
    power = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1.0
    for factor in (1, 2, 2.5, 5, 10):
        if raw <= factor * power:
            return factor * power
    return 10 * power


def _axis(low: float, high: float) -> tuple[float, float, list[float]]:
    if high - low < 1e-9:
        low, high = low - 1, high + 1
    step = _nice_step(high - low)
    start = math.floor(low / step) * step
    stop = math.ceil(high / step) * step
    count = round((stop - start) / step)
    return start, stop, [start + k * step for k in range(count + 1)]


def response_svg(record: Mapping[str, Any]) -> str:
    """The record's response as an SVG figure: above, each point's deviation
    in percent with its expanded uncertainty and the tolerance band; below,
    its phase; both against frequency on a logarithmic axis. Each point's
    result is its shape, named in words under the figure; shades of grey
    only."""
    held = points(record)
    reference_hz = float((record.get('results') or {}).get('reference_point', {}).get('hz', 0))
    width, left, right = 680, 64, 16
    top_h, gap, low_h, top, bottom = 200, 34, 120, 14, 34
    height = top + top_h + gap + low_h + bottom
    plot_w = width - left - right
    hz = [float(p['hz']) for p in held]
    # a fifth of a decade either side, so no point sits on the frame
    log_lo, log_hi = math.log10(min(hz)) - 0.2, math.log10(max(hz)) + 0.2
    if log_hi - log_lo < 1:
        mid = (log_lo + log_hi) / 2
        log_lo, log_hi = mid - 0.5, mid + 0.5
    lo, hi = 10 ** log_lo, 10 ** log_hi

    def x(f: float) -> float:
        return left + (math.log10(f) - log_lo) / (log_hi - log_lo) * plot_w

    # the deviation panel's range holds every point with its U and every limit
    response = [p for p in held if float(p['hz']) != reference_hz]
    values = [0.0]
    for p in held:
        u = float(p['result'].get('expanded_pct', 0))
        dev = float(p['deviation_pct'])
        values += [dev - u, dev + u]
    for p in response:
        tol = p['result'].get('tolerance')
        if isinstance(tol, Mapping):
            values += [float(tol['lower']), float(tol['upper'])]
    d_lo, d_hi, d_ticks = _axis(min(values), max(values))
    phases = [float(_phase(p)) for p in held if _number(_phase(p))]
    p_lo, p_hi, p_ticks = _axis(min(phases or [0.0]), max(phases or [0.0]))

    def y_dev(v: float) -> float:
        return top + (d_hi - v) / (d_hi - d_lo) * top_h

    low_top = top + top_h + gap

    def y_phase(v: float) -> float:
        return low_top + (p_hi - v) / (p_hi - p_lo) * low_h

    out: list[str] = []
    a = out.append
    # the tolerance band over the response points, each point's own limits
    banded = [p for p in response if isinstance(p['result'].get('tolerance'), Mapping)]
    edges: list[list[tuple[float, float]]] = []
    if banded:
        upper = [(x(float(p['hz'])), y_dev(float(p['result']['tolerance']['upper'])))
                 for p in banded]
        lower = [(x(float(p['hz'])), y_dev(float(p['result']['tolerance']['lower'])))
                 for p in banded]
        if len(banded) == 1:
            (ux, uy), (lx, ly) = upper[0], lower[0]
            upper = [(ux - 12, uy), (ux + 12, uy)]
            lower = [(lx - 12, ly), (lx + 12, ly)]
        ring = ' '.join(f'{px:.1f},{py:.1f}' for px, py in [*upper, *reversed(lower)])
        a(f'<polygon points="{ring}" fill="#ececec" stroke="none"/>')
        edges = [upper, lower]
    # the frequency grid: every decade named, the steps between them faint
    decade = 10 ** math.floor(log_lo)
    while decade <= hi:
        for step in range(1, 10):
            f = decade * step
            if f > hi:
                break
            if f < lo:
                continue
            xs = f'{x(f):.1f}'
            stroke = '#bdbdbd' if step == 1 else '#e4e4e4'
            for y0, y1 in ((top, top + top_h), (low_top, low_top + low_h)):
                a(f'<line x1="{xs}" y1="{y0}" x2="{xs}" y2="{y1}" stroke="{stroke}" '
                  'stroke-width="0.6"/>')
            if step == 1:
                a(f'<text x="{xs}" y="{low_top + low_h + 13}" text-anchor="middle">'
                  f'{_e(_hz(f))}</text>')
        decade *= 10
    a(f'<text x="{left + plot_w / 2}" y="{height - 4}" text-anchor="middle">'
      'Frequency (Hz), logarithmic</text>')
    for v in d_ticks:
        ys = f'{y_dev(v):.1f}'
        a(f'<line x1="{left}" y1="{ys}" x2="{left + plot_w}" y2="{ys}" '
          f'stroke="{"#9e9e9e" if v == 0 else "#e4e4e4"}" stroke-width="0.6"/>')
        a(f'<text x="{left - 5}" y="{float(ys) + 3:.1f}" text-anchor="end">{v:g}</text>')
    for v in p_ticks:
        ys = f'{y_phase(v):.1f}'
        a(f'<line x1="{left}" y1="{ys}" x2="{left + plot_w}" y2="{ys}" stroke="#e4e4e4" '
          'stroke-width="0.6"/>')
        a(f'<text x="{left - 5}" y="{float(ys) + 3:.1f}" text-anchor="end">{v:g}</text>')
    a(f'<text transform="translate(13 {top + top_h / 2}) rotate(-90)" text-anchor="middle">'
      'Deviation (%)</text>')
    a(f'<text transform="translate(13 {low_top + low_h / 2}) rotate(-90)" '
      'text-anchor="middle">Phase (°)</text>')
    for edge in edges:
        line = ' '.join(f'{px:.1f},{py:.1f}' for px, py in edge)
        a(f'<polyline points="{line}" fill="none" stroke="#555" stroke-width="1" '
          'stroke-dasharray="5 3"/>')
    if edges:
        a(f'<text x="{edges[0][0][0] + 4:.1f}" y="{edges[0][0][1] - 3:.1f}">tolerance</text>')
    # each point: its U as a bar, its result as its shape
    for p in held:
        px = x(float(p['hz']))
        dev = float(p['deviation_pct'])
        u = float(p['result'].get('expanded_pct', 0))
        y0, y1 = y_dev(dev + u), y_dev(dev - u)
        a(f'<line x1="{px:.1f}" y1="{y0:.1f}" x2="{px:.1f}" y2="{y1:.1f}" stroke="#222" '
          'stroke-width="1"/>')
        for yc in (y0, y1):
            a(f'<line x1="{px - 4:.1f}" y1="{yc:.1f}" x2="{px + 4:.1f}" y2="{yc:.1f}" '
              'stroke="#222" stroke-width="1"/>')
        if float(p['hz']) == reference_hz:
            mark, words = '□', 'reference frequency'
        else:
            words, mark = VERDICTS.get(str(p['result'].get('verdict')), ('', '?'))
        a(f'<rect x="{px - 7:.1f}" y="{y_dev(dev) - 7:.1f}" width="14" height="14" '
          'fill="#ffffff" stroke="none"/>')
        a(f'<text class="mark" x="{px:.1f}" y="{y_dev(dev) + 4.5:.1f}" text-anchor="middle">'
          f'<title>{_e(_hz(float(p["hz"])))} Hz: {_e(words)}</title>{mark}</text>')
    # the phase: a line through the points, each a dot
    traced = [(x(float(p['hz'])), y_phase(float(_phase(p)))) for p in held
              if _number(_phase(p))]
    if len(traced) > 1:
        a('<polyline points="' + ' '.join(f'{px:.1f},{py:.1f}' for px, py in traced)
          + '" fill="none" stroke="#444" stroke-width="1"/>')
    for px, py in traced:
        a(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="2.6" fill="#222"/>')
    for y0, h in ((top, top_h), (low_top, low_h)):
        a(f'<rect x="{left}" y="{y0}" width="{plot_w}" height="{h}" fill="none" '
          'stroke="#666" stroke-width="0.8"/>')
    label = ('Response of the sensor: deviation from its sensitivity at the reference frequency, '
             'and phase, against frequency')
    return (f'<svg class="figure" role="img" aria-label="{_e(label)}" '
            f'viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
            'xmlns="http://www.w3.org/2000/svg" font-size="9">'
            + ''.join(out) + '</svg>')


def _sensor_name(s: Mapping[str, Any]) -> str:
    return ' '.join(str(s[k]) for k in ('make', 'model') if s.get(k)) + \
        (f', serial {s["serial"]}' if s.get('serial') else '')


_STYLE = """svg.figure { display: block; max-width: 100%; height: auto; margin: 6pt 0 2pt; }
svg.figure text { font-family: inherit; fill: #1a1a1a; }
svg.figure text.mark { font-size: 12px; font-weight: 700; }
.summary { break-after: page; }
"""


def certificate_html(record: Mapping[str, Any]) -> str:
    """The record as a printable page (HTML, letter paper): a summary page,
    the response figure and the details, each result in words and a shape."""
    record = check(record)
    kind = kind_words(record)
    title = ('Accelerometer Calibration Certificate' if record['kind'] == 'calibration'
             else 'Accelerometer Check Record')
    ok = passed(record)
    held = points(record)
    sensor = record['sensor']
    reference = record['reference']
    results = record['results']
    rp = results['reference_point']
    rr = rp['result']
    proc = record.get('procedure') or {}
    rule = record.get('decision_rule') or {}
    accepted = record.get('acceptance') if isinstance(record.get('acceptance'), Mapping) else None
    class_words = CLASSES[reference['reference_class']][0]
    standing = sum(str(p['result'].get('verdict')) in PASSING for p in held)
    mark = VERDICTS['pass'][1] if ok else VERDICTS['fail'][1]
    parts: list[str] = ['<section class="summary">', f'<h1>{_e(title)}</h1>']
    parts.append(f'<p class="result"><span class="mark" aria-hidden="true">{mark}</span> '
                 f'<strong>{"Passed" if ok else "Did not pass"}</strong>: {standing} of '
                 f'{len(held)} points stand as passes or indications.</p>')
    tol = rr.get('tolerance') if isinstance(rr.get('tolerance'), Mapping) else None
    parts.append(_facts([
        ('Kind', f'{kind}: a comparison against a {class_words}'),
        ('Sensor', _sensor_name(sensor)),
        ('Reference', f'{_sensor_name(reference)}; {class_words}'),
        ('Sensitivity', (f'{_fmt(rp["sensitivity_mv_per_g"], 6, "mV/g")} at '
                         f'{_hz(float(rp["hz"]))} Hz and {_fmt(rp["level_g"], 4, "g")}, '
                         f'expanded uncertainty ±{_fixed(rr["expanded_pct"], 2, "%")} '
                         f'(k = {rule.get("coverage_k", "-")})')),
        ('Against nominal', (f'{_fixed(rr["error_pct"], 2, "%", True)} from '
                             f'{_fmt(results.get("nominal_mv_per_g"), 6, "mV/g")}'
                             + (f', tolerance {_fixed(tol["lower"], 1, "%", True)} to '
                                f'{_fixed(tol["upper"], 1, "%", True)}' if tol else '')
                             + f'; TUR {_fixed(rr.get("tur"), 1)}')),
        ('Result at the reference frequency',
         VERDICTS.get(str(rr['verdict']), (str(rr['verdict']), ''))[0]),
        ('Accepted', (f'{_fmt(accepted["as_left_mv_per_g"], 6, "mV/g")} as left'
                      + (f', {_fmt(accepted["as_found_mv_per_g"], 6, "mV/g")} as found'
                         if _number(accepted.get('as_found_mv_per_g')) else '')
                      + f', by {accepted.get("by")} at {accepted.get("at")}')
         if accepted else 'No sensitivity was accepted from this comparison'),
        ('Next due', (due_on(record) or 'Not stated by this record') if accepted
         else 'Not stated: no sensitivity was accepted'),
        ('Record', record.get('record_id')),
        ('Date', record.get('date')),
        ('Operator', record.get('operator')),
        ('Ambient', f'{record["ambient_c"]} °C' if 'ambient_c' in record else None),
        ('Procedure', (f'{proc.get("name", "")}, version {proc.get("version", "")} '
                       f'({proc.get("software", "")})')),
        ('Written', record.get('written_at')),
    ]))
    statements = record.get('statements') or []
    if statements:
        parts.append('<h2>Statements</h2><ul>' + ''.join(f'<li>{_e(s)}</li>' for s in statements)
                     + '</ul>')
    parts.append('</section>')

    parts.append('<h2>Response</h2>')
    parts.append(response_svg(record))
    legend = ', '.join(f'{m} {w}' for w, m in VERDICTS.values())
    parts.append(f'<p class="small">Markers: □ the reference frequency, where the deviation is '
                 f'zero by definition; at each other frequency its result, {_e(legend)}. Bars: '
                 'the expanded uncertainty. Dashed lines and the grey band: the tolerance. '
                 'Phase: ' + ('of the sensor against the motion.' if all(
                     _number(p.get('phase_deg')) for p in held)
                     else 'of the test sensor against the reference (the ratio’s phase).')
                 + '</p>')

    parts.append('<h2>Points</h2>')
    rows = []
    for p in held:
        r = p['result']
        t = r.get('tolerance') if isinstance(r.get('tolerance'), Mapping) else None
        rows.append([
            _e(_fmt(p['hz'], 6)) + (' (reference)' if p['hz'] == rp['hz'] else ''),
            _e(_fmt(p['level_g'], 4)),
            _e(_fmt(p['sensitivity_mv_per_g'], 6)),
            _e(_fixed(p['deviation_pct'], 2, signed=True)),
            _e(_fixed(p['deviation_db'], 3, signed=True)),
            _e(_fixed(_phase(p), 2, signed=True)),
            _e(f'{low_to_high(*(_fixed(t[end], 1, signed=True) for end in ("lower", "upper")))}')
            if t else 'none',
            _e(_fixed(r.get('expanded_pct'), 2)),
            _e(_fixed(r.get('tur'), 1)),
            _verdict_of(p),
        ])
    parts.append(_table(['Frequency (Hz)', 'Level (g)', 'Sensitivity (mV/g)', 'Deviation (%)',
                         'Deviation (dB)', 'Phase (°)', 'Tolerance (%)', 'U (%)', 'TUR',
                         'Result'], rows, numeric=(0, 1, 2, 3, 4, 5, 7, 8)))
    parts.append('<p class="small">The reference point is judged on its error from the nominal '
                 'sensitivity; each other point on its deviation from the reference point’s '
                 'sensitivity. U is expanded at k = '
                 f'{_e(rule.get("coverage_k"))}; TUR is the tolerance half-width over U.</p>')

    linearity = results.get('linearity')
    if isinstance(linearity, Mapping):
        parts.append('<h2>Linearity</h2>')
        parts.append(f'<p>At {_e(_hz(float(linearity["hz"])))} Hz: mean '
                     f'{_e(_fmt(linearity.get("mean_mv_per_g"), 6, "mV/g"))}, largest deviation '
                     f'from it {_e(_fixed(linearity.get("max_deviation_pct"), 3, "%"))}.</p>')
        parts.append(_table(['Level (g)', 'Sensitivity (mV/g)'],
                            [[_e(_fmt(v.get('level_g'), 4)),
                              _e(_fmt(v.get('sensitivity_mv_per_g'), 6))]
                             for v in linearity.get('levels') or []], numeric=(0, 1)))

    parts.append('<h2>Reference</h2>')
    parts.append(_facts([
        ('Accelerometer', _sensor_name(reference)),
        ('Class', class_words),
        ('From record', reference.get('source_record')),
        ('Certificate', reference.get('certificate')),
        ('Calibrated', reference.get('calibrated_on', 'not entered')),
        ('Due', reference.get('due_on', 'not entered')),
        ('Uncertainty', (f'{_fixed(reference["uncertainty"]["pct"], 2, "%")}, '
                         f'{_distribution(reference["uncertainty"].get("distribution"))}')
         if isinstance(reference.get('uncertainty'), Mapping) else None),
        ('Response limit', _fixed(reference['response_pct'], 2, '%')
         if 'response_pct' in reference else None),
        ('Specification', reference.get('spec')),
    ]))
    parts.append(_table(['Frequency (Hz)', 'Sensitivity (mV/g)', 'Phase (°)', 'Uncertainty'],
                        [[_e(_fmt(s.get('hz'), 6)), _e(_fmt(s.get('mv_per_g'), 6)),
                          _e(_fixed(s.get('phase_deg'), 2, signed=True)),
                          _e(f'{_fixed(s["uncertainty"]["pct"], 2, "%")}, '
                             f'{_distribution(s["uncertainty"].get("distribution"))}')
                          if isinstance(s.get('uncertainty'), Mapping) else 'as above']
                         for s in reference['sensitivity']], numeric=(0, 1, 2)))

    parts.append('<h2>Sensor</h2>')
    parts.append(_facts([
        ('Accelerometer', _sensor_name(sensor)),
        ('Interface', {'iepe': 'IEPE', 'voltage': 'voltage'}.get(sensor.get('interface'),
                                                                 sensor.get('interface'))),
        ('Specification', sensor.get('spec')),
        ('Nominal', _fmt(results.get('nominal_mv_per_g'), 6, 'mV/g')
         if 'nominal_mv_per_g' in results else None),
    ]))
    teds = sensor.get('teds')
    if isinstance(teds, Mapping) and teds:
        parts.append('<p>TEDS as read:</p>' + _facts(list(teds.items())))

    parts.append('<h2>Channel Match</h2>')
    matched = []
    station = record.get('station_record')
    if isinstance(station, Mapping):
        matched.append(f'<p>The station calibration in force: record '
                       f'{_e(station.get("record_id"))} (SHA-256 {_e(station.get("sha256"))}).'
                       '</p>')
    swap = record.get('channel_swap')
    if isinstance(swap, Mapping):
        matched.append(f'<p>The channel swap, at {_e(_hz(float(swap["hz"])))} Hz: gain ratio '
                       f'{_e(_fmt(swap.get("channel_gain_ratio"), 6))}, phase '
                       f'{_e(_fixed(swap.get("channel_phase_deg"), 2, "°", True))}, residual '
                       f'{_e(_fixed(swap.get("residual_pct"), 3, "%"))}. The two connections’ '
                       'ratios are combined, which cancels the channels’ mismatch.</p>')
    parts.extend(matched)

    mounting = record['mounting']
    parts.append('<h2>Mounting</h2>')
    parts.append(_facts([
        ('Arrangement', ARRANGEMENTS[mounting['arrangement']]),
        ('Torque', _fmt(mounting.get('torque_nm'), 4, 'N·m') if 'torque_nm' in mounting
         else None),
        ('Stud or adapter', mounting.get('adapter')),
        ('Relative motion', _fixed(mounting['relative_motion_pct'], 2, '%')
         if 'relative_motion_pct' in mounting else None),
        ('', mounting.get('relative_motion_statement')),
        ('Shaker', record.get('shaker')),
    ]))

    parts.append('<h2>Uncertainty at the Reference Point</h2>')
    parts.append(_table(['Term', 'Value (%)', 'As'],
                        [[_e(t.get('name')), _e(_fmt(t.get('value'), 4)),
                          _e(_distribution(t.get('distribution')))]
                         for t in rr.get('terms') or []], numeric=(1,)))
    parts.append(f'<p>Combined root-sum-square and expanded at k = '
                 f'{_e(rule.get("coverage_k"))}: U = '
                 f'{_e(_fixed(rr["expanded_pct"], 3, "%"))}.</p>')

    parts.append('<h2>Method</h2>')
    parts.append(f'<p>Comparison with a reference accelerometer on one shaker (ISO 16063-21): '
                 'both are read at once and the sensor’s sensitivity is the reference’s times '
                 'the ratio of the two channels at each frequency. '
                 f'{"The cables were swapped and the two ratios combined. " if swap else ""}'
                 f'Procedure {_e(proc.get("name"))}, version {_e(proc.get("version"))}, by '
                 f'{_e(proc.get("software"))}. Decision rule: expanded uncertainty at k = '
                 f'{_e(rule.get("coverage_k"))}; below a test uncertainty ratio of '
                 f'{_e(rule.get("guard_band_below_tur"))}, a result within the uncertainty of '
                 'a tolerance limit is a pass or a fail in the guard band.</p>')
    return page(f'{title} {record["record_id"]}', '\n'.join(parts), _STYLE)
