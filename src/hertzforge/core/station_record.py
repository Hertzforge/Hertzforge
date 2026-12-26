"""A station's calibration record (`schema/calibration.schema.json`), read and
written out as a certificate.

The control service writes a record when a station calibration or
verification ends (`calibrate.*`, `docs/calibration-record.md`). This module
reads one back and draws it as a printable page: the station and its
devices, the reference instrument and its own calibration, the conditions,
the acknowledgment, the decision rule, each point as found and as left with
its tolerance, uncertainty and result, the corrections, the statements the
record carries, and the next due date.

The record is the evidence; the certificate only shows it. Nothing on it is
computed that the record does not hold, except whether the record passed,
which is the record's own rule: every point's standing result (as left where
there is one, else as found) a pass, a pass in the guard band, or an
indication. A result is always printed in words with its own shape beside
it, never by colour alone.
"""

from __future__ import annotations

import html
import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

#: the record's file form
FORMAT = 'hertzforge-calibration/1'

#: the members a record cannot be read without
REQUIRED = ('format', 'record_id', 'kind', 'date', 'written_at', 'procedure',
            'station', 'references', 'decision_rule', 'points', 'interval_days')

#: each result in words, and the shape printed beside it
VERDICTS = {
    'pass': ('Pass', '✓'),
    'conditional_pass': ('Pass (in guard band)', '◐'),
    'conditional_fail': ('Fail (in guard band)', '◑'),
    'fail': ('Fail', '✗'),
    'indication': ('Indication', '•'),
}

#: the results a record passes with
PASSING = frozenset({'pass', 'conditional_pass', 'indication'})


class StationRecordError(ValueError):
    """A calibration record that cannot be read, in words."""


def read(path: str | os.PathLike) -> dict[str, Any]:
    """The calibration record at `path`, as written.

    Raises `StationRecordError` for a file that is not JSON, not a record
    of this form, or missing a member a certificate needs.
    """
    return check(load(path), str(path))


def load(path: str | os.PathLike, error: type[ValueError] | None = None) -> Any:
    """The JSON at `path`, as parsed; `error` (`StationRecordError` by
    default), in words, for a file that cannot be read or is not JSON."""
    from ..io.refusals import json_words

    error = error or StationRecordError
    try:
        data = Path(path).read_bytes()
    except OSError as failed:
        raise error(f'{path}: {failed.strerror or failed}') from None
    try:
        return json.loads(data.decode('utf-8'))
    except (ValueError, RecursionError) as failed:
        raise error(f'{path} is not a calibration record: it is not JSON: '
                    f'{json_words(failed, data)}') from None


def check(record: Any, where: str = 'the record') -> dict[str, Any]:
    """`record` when it is a calibration record of this form; else
    `StationRecordError`, naming what is wrong."""
    if not isinstance(record, Mapping):
        raise StationRecordError(f'{where} is not a calibration record: it is not an object')
    if record.get('format') != FORMAT:
        raise StationRecordError(f'{where} is not a calibration record of the form {FORMAT} '
                                 f'(its format is {record.get("format")!r})')
    missing = [key for key in REQUIRED if key not in record]
    if missing:
        raise StationRecordError(f'{where} has no {", ".join(missing)}')
    if record['kind'] not in ('calibration', 'verification'):
        raise StationRecordError(f'{where} is of kind {record["kind"]!r}, neither a '
                                 'calibration nor a verification')
    if not isinstance(record['points'], list):
        raise StationRecordError(f'{where} has no list of points')
    return dict(record)


def standing(point: Mapping[str, Any]) -> str:
    """The result that stands for `point`: as left where it was measured
    again, else as found."""
    left = point.get('as_left')
    found = left if isinstance(left, Mapping) else point.get('as_found') or {}
    return str(found.get('verdict', ''))


def passed(record: Mapping[str, Any]) -> bool:
    """Whether the record passed: every point's standing result a pass, a
    pass in the guard band, or an indication."""
    return all(standing(p) in PASSING for p in record.get('points', ()))


def _e(value: Any) -> str:
    return html.escape('' if value is None else str(value))


def _channel(c: Any) -> str:
    if not isinstance(c, Mapping):
        return ''
    return f'{c.get("device_id", "")}/{c.get("channel", "")}'


def _volts(v: Any, rms: bool = False) -> str:
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return '-'
    return f'{v:.6f} V' + (' rms' if rms else '')


def _mv(v: Any, signed: bool = True) -> str:
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return '-'
    mv = v * 1000.0
    return f'{mv:+.3f} mV' if signed else f'{mv:.3f} mV'


def _verdict(m: Any) -> str:
    if not isinstance(m, Mapping):
        return '-'
    words, mark = VERDICTS.get(str(m.get('verdict')), (str(m.get('verdict', '-')), '?'))
    return (f'<span class="verdict"><span class="mark" aria-hidden="true">{mark}</span> '
            f'{_e(words)}</span>')


def _table(head: Sequence[str], rows: Sequence[Sequence[str]], numeric: Sequence[int] = ()) -> str:
    cells = ''.join(f'<th{" class=num" if i in numeric else ""}>{_e(h)}</th>'
                    for i, h in enumerate(head))
    body = ''.join('<tr>' + ''.join(f'<td{" class=num" if i in numeric else ""}>{c}</td>'
                                    for i, c in enumerate(row)) + '</tr>' for row in rows)
    return f'<table><thead><tr>{cells}</tr></thead><tbody>{body}</tbody></table>'


def _facts(pairs: Sequence[tuple[str, Any]]) -> str:
    rows = ''.join(f'<tr><th>{_e(k)}</th><td>{_e(v)}</td></tr>' for k, v in pairs
                   if v not in (None, ''))
    return f'<table class="facts"><tbody>{rows}</tbody></table>'


def certificate_html(record: Mapping[str, Any]) -> str:
    """The record as a printable page (HTML, letter paper), each result in
    words and a shape."""
    record = check(record)
    calibration = record['kind'] == 'calibration'
    title = 'Station Calibration Certificate' if calibration else 'Station Verification Record'
    ok = passed(record)
    result = ('Passed' if ok else 'Did not pass')
    result_mark = VERDICTS['pass'][1] if ok else VERDICTS['fail'][1]
    proc = record.get('procedure') or {}
    station = record.get('station') or {}
    rule = record.get('decision_rule') or {}
    parts: list[str] = []
    parts.append(f'<h1>{_e(title)}</h1>')
    parts.append(f'<p class="result"><span class="mark" aria-hidden="true">{result_mark}</span> '
                 f'<strong>{result}</strong>: {sum(standing(p) in PASSING for p in record["points"])} '
                 f'of {len(record["points"])} points stand as passes or indications.</p>')
    parts.append(_facts([
        ('Record', record.get('record_id')),
        ('Date', record.get('date')),
        ('Next due', record.get('due_on')),
        ('Interval', f'{record.get("interval_days")} days'),
        ('Operator', record.get('operator')),
        ('Ambient', f'{record["ambient_c"]} °C' if 'ambient_c' in record else None),
        ('Warm-up', f'{record["warm_up_min"]} min' if 'warm_up_min' in record else None),
        ('Procedure', (f'{proc.get("name", "")}, version {proc.get("version", "")} '
                       f'({proc.get("software", "")})')),
        ('Written', record.get('written_at')),
    ]))
    parts.append('<h2>Station</h2>')
    parts.append(_facts([('Backend', station.get('backend')), ('Driver', station.get('driver'))]))
    parts.append(_table(['Device', 'Product', 'Serial'],
                        [[_e(d.get('device_id')), _e(d.get('product')), _e(d.get('serial'))]
                         for d in station.get('devices') or []]))
    parts.append('<h2>Reference Instruments</h2>')
    refs = record.get('references') or []
    if refs:
        parts.append(_table(['Identity', 'Model', 'Serial', 'Calibrated', 'Due', 'Certificate'],
                            [[_e(r.get('identity')), _e(r.get('model')), _e(r.get('serial')),
                              _e(r.get('calibrated_on', 'not entered')), _e(r.get('due_on')),
                              _e(r.get('certificate'))] for r in refs]))
    else:
        parts.append('<p>No reference instrument is named: the record is not traceable.</p>')
    ack = record.get('acknowledgment')
    if isinstance(ack, Mapping):
        parts.append('<h2>Acknowledgment</h2>')
        parts.append(f'<p>Given by {_e(ack.get("by"))} at {_e(ack.get("at"))}, before anything '
                     'was driven:</p><ul>'
                     + ''.join(f'<li>{_e(s)}</li>' for s in ack.get('statements') or [])
                     + '</ul>')
    parts.append('<h2>Decision Rule</h2>')
    parts.append(f'<p>Expanded uncertainty at k = {_e(rule.get("coverage_k"))}. Below a test '
                 f'uncertainty ratio of {_e(rule.get("guard_band_below_tur"))}, a result within '
                 'the uncertainty of a tolerance limit is a pass or a fail in the guard band.</p>')
    parts.append('<h2>Points</h2>')
    legend = ', '.join(f'{mark} {words}' for words, mark in VERDICTS.values())
    parts.append(f'<p class="small">Results: {_e(legend)}. Errors are station minus reference.</p>')
    rows = []
    for p in record['points']:
        ac = p.get('quantity') == 'ac_voltage'
        tol = p.get('tolerance') if isinstance(p.get('tolerance'), Mapping) else None
        found = p.get('as_found') if isinstance(p.get('as_found'), Mapping) else {}
        left = p.get('as_left') if isinstance(p.get('as_left'), Mapping) else None
        rows.append([
            _e(_channel(p.get('channel'))),
            f'AC {_e(p.get("hz", 1000))} Hz' if ac else 'DC',
            _e(f'{p.get("range_v")} V'),
            _e(_volts(p.get('nominal'), ac)),
            _e('±' + _mv((tol['upper'] - tol['lower']) / 2, False)) if tol else 'none',
            _e(_mv(found.get('error'))), _e(_mv(found.get('expanded'), False)),
            _e(f'{found["tur"]:.1f}') if isinstance(found.get('tur'), (int, float)) else '-',
            _verdict(found),
            _e(_mv(left.get('error'))) if left else '-',
            _verdict(left) if left else '-',
        ])
    parts.append(_table(['Channel', 'Quantity', 'Range', 'Nominal', 'Tolerance', 'As Found',
                         'Uncertainty', 'TUR', 'Result', 'As Left', 'Result'], rows,
                        numeric=(3, 4, 5, 6, 7, 9)))
    corrections = record.get('corrections') or []
    parts.append('<h2>Corrections</h2>')
    if corrections:
        crows = []
        for c in corrections:
            new = c.get('correction') or {}
            old = c.get('replaces') or {}
            crows.append([_e(_channel(c.get('channel'))), _e(f'{c.get("range_v")} V'),
                          _e(c.get('coupling', '')), _e(f'{new.get("gain", 0):.6f}'),
                          _e(_mv(new.get('offset_v'))),
                          _e(f'gain {old["gain"]:.6f}, offset {_mv(old.get("offset_v"))}')
                          if old else 'none'])
        parts.append(_table(['Channel', 'Range', 'Coupling', 'Gain', 'Offset', 'Replaces'], crows))
    else:
        parts.append('<p>None: the station’s corrections were not changed.</p>')
    statements = record.get('statements') or []
    if statements:
        parts.append('<h2>Statements</h2><ul>' + ''.join(f'<li>{_e(s)}</li>' for s in statements)
                     + '</ul>')
    return page(f'{title} {record["record_id"]}', '\n'.join(parts))


def page(title: str, body: str, style: str = '') -> str:
    """A certificate's printable page (HTML, letter paper) around `body`;
    `style` adds rules to the page's own."""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{_e(title)}</title>
<style>
@page {{ size: letter; margin: 0.6in; }}
body {{ font-family: -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif; font-size: 10pt;
       color: #1a1a1a; margin: 0; }}
h1 {{ font-size: 16pt; margin: 0 0 6pt; }}
h2 {{ font-size: 11.5pt; margin: 14pt 0 4pt; border-bottom: 1px solid #999; }}
table {{ border-collapse: collapse; width: 100%; margin: 4pt 0; }}
th, td {{ text-align: left; padding: 2pt 5pt; border-bottom: 1px solid #ddd; vertical-align: top; }}
th {{ font-weight: 600; }}
.num {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
table.facts {{ width: auto; }}
table.facts th {{ padding-right: 14pt; }}
.mark {{ font-weight: 700; }}
.verdict {{ white-space: nowrap; }}
.result {{ font-size: 11pt; }}
.small {{ font-size: 8.5pt; color: #444; }}
tr {{ break-inside: avoid; }}
{style}</style></head>
<body><main data-testid="report-page">
{body}
</main></body></html>
"""


def write_certificate(record_path: str | os.PathLike, output: str | os.PathLike) -> Path:
    """The record at `record_path` written as a certificate to `output`: a
    PDF printed in headless Chrome when `output` ends in .pdf, else the HTML
    page. Its path. A station record or a sensor record
    (`core.sensor_record`), told apart by its format."""
    record = load(record_path)
    if isinstance(record, Mapping) and record.get('format') != FORMAT:
        from . import sensor_record

        if record.get('format') == sensor_record.FORMAT:
            html_page = sensor_record.certificate_html(sensor_record.check(record,
                                                                           str(record_path)))
            return _write(html_page, output)
    return _write(certificate_html(check(record, str(record_path))), output)


def _write(html_page: str, output: str | os.PathLike) -> Path:
    output = Path(output)
    if output.suffix.lower() == '.pdf':
        from ..figure import print_pdf

        return print_pdf(html_page, output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html_page, encoding='utf-8')
    return output


def run_words(stamp: Mapping[str, Any] | None) -> str:
    """A run's station calibration (`RunRecord.station_calibration`) in a
    report's words: what the station stated when the run was built. A run
    that states none was not judged, which is not in calibration."""
    if not stamp:
        return 'not judged: the run states no station calibration (a simulator run, or no data folder)'
    state = str(stamp.get('state', ''))
    words = str(stamp.get('words') or '').strip()
    states = {'current': 'in calibration', 'due_soon': 'in calibration, due soon',
              'expired': 'calibration expired', 'out_of_tolerance': 'out of tolerance',
              'not_calibrated': 'not calibrated',
              'does_not_match': 'the record does not match this station'}
    head = words or states.get(state, state.replace('_', ' ') or 'not stated')
    parts = [head]
    if stamp.get('record_id'):
        parts.append(f'record {stamp["record_id"]}')
    if stamp.get('due_on') and str(stamp['due_on']) not in head:
        parts.append(f'due {stamp["due_on"]}')
    applied = stamp.get('corrections_applied')
    if applied is True:
        n = len(stamp.get('corrections') or [])
        parts.append(f'{n} correction{"s" * (n != 1)} applied')
    elif applied is False:
        parts.append('corrections not applied')
    return ', '.join(parts)
