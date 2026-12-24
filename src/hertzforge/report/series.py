"""The report of a test series run by rules (docs/series.md, "The Report of a Series").

The control service keeps a series in a folder of its own (docs/run-folder.md, "Series
records"): the series as it was given, its state, and a record in which every line carries the
SHA-256 of the line before it and of itself. `read` checks all of that and refuses a folder
that was edited, so a report never says a changed record is the series'. `build` writes the
report from what it read: what was signed and by whom, each step with its rule and outcome,
each check's verdict, each run, each stop with its release, reason and name, the model by its
hash, and the times. It judges nothing itself.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hertzforge.core.report import Report

#: the formats this reads, as the control service writes them
RECORD_FORMAT = 'hertzforge-series-record/1'
STATE_FORMAT = 'hertzforge-series-state/1'

STEPS = {'model': 'Article Model', 'tailor': 'Tailor', 'sign': 'Sign the Tailored Revisions',
         'check_before': 'Check Before', 'run': 'Run', 'check_after': 'Check After'}
MARKS = {'pending': 'Not reached', 'running': 'Under way', 'done': 'Done',
         'stopped': 'Stopped for a person', 'left_out': 'Left out'}
CHOICES = {'end': 'End the Series', 'leave_out': 'Leave the Test Out',
           'tailor_again': 'Tailor Again', 'again': 'Do the Step Again', 'resume': 'Resume',
           'go_on': 'Go On'}
VERDICTS = {'current': 'Current', 'drifted': 'Drifted', 'changed': 'Changed',
            'compared_only': 'Compared only', 'not_judged_setup': 'Not judged (setup)',
            'not_judged_burst': 'Not judged (burst)', 'pass': 'Pass', 'fail': 'Fail',
            'not_judged': 'Not judged'}
#: what a person or an agent did, beside the rules
ACTS = frozenset({'signed_series', 'signed_setups', 'started', 'stop_asked', 'released',
                  'declared_untouched', 'proposed', 'put_aside', 'declined', 'put_down',
                  'series_completed', 'series_ended'})


def _refuse(path: Path, why: str) -> ValueError:
    return ValueError(f'{path}: {why}. No report is made of it')


def read(folder: str | os.PathLike) -> dict[str, Any]:
    """A series' folder, checked.

    Parameters
    ----------
    folder : str or os.PathLike
        The folder the control service keeps the series in.

    Returns
    -------
    dict
        `given`, the series as it was given; `memory`, what the runner kept; `decisions`,
        every entry of the record; `digest`, the series' own; `opened` and `saved`, when it
        was loaded and last saved; `resumed`, who took it up again and when.

    Raises
    ------
    ValueError
        When a line of the record, or the state it names, was changed, a line is missing, or
        the folder is of another format.
    OSError
        When a file is not there or cannot be read.
    """
    folder = Path(folder)
    record = folder / 'record.jsonl'
    # A write cut short leaves a last line without its end, which is no line yet.
    lines = record.read_bytes().split(b'\n')[:-1]
    head: dict[str, Any] = {}
    named: dict[str, Any] = {}
    decisions: list[dict[str, Any]] = []
    resumed: list[dict[str, Any]] = []
    previous, at = '', None
    for n, line in enumerate(lines, 1):
        body, mark, tail = line.rpartition(b',"sha256":"')
        body += b'}'
        sha = hashlib.sha256(body).hexdigest()
        try:
            entry = json.loads(body)
        except ValueError:
            entry = {}
        if (not mark or tail != sha.encode() + b'"}' or entry.get('n') != n
                or entry.get('previous') != previous):
            raise _refuse(record, f'line {n} is not as it was written')
        previous, at = sha, entry['at_unix']
        if entry['kind'] == 'opened':
            head = {**entry['data'], 'at_unix': at}
        elif entry['kind'] == 'saved':
            decisions += entry['data']['decisions']
            named = entry['data']['state']
        elif entry['kind'] == 'resumed':
            resumed.append({**entry['data'], 'at_unix': at})
    if head.get('format') != RECORD_FORMAT or not named:
        raise _refuse(record, f'it is not a record of the format {RECORD_FORMAT}')
    path = folder / Path(named['file']).name
    state = path.read_bytes()
    if hashlib.sha256(state).hexdigest() != named['sha256']:
        raise _refuse(path, 'it is not as it was written')
    held = json.loads(state)
    if held['format'] != STATE_FORMAT:
        raise _refuse(path, f'it is not a state of the format {STATE_FORMAT}')
    if json.loads((folder / 'series.json').read_bytes()) != held['given']:
        raise _refuse(folder / 'series.json', 'it is not the series that was loaded')
    return {'given': held['given'], 'memory': held['memory'], 'decisions': decisions,
            'digest': head['digest'], 'opened': head['at_unix'], 'saved': at,
            'folder': folder.name, 'resumed': resumed}


# ---- the words ---------------------------------------------------------------------------

def _cell(value: Any) -> str:
    """`value` as one cell of a table: its own characters, on one line, and no markup."""
    if value is None or value == '':
        return '-'
    text = ' '.join(str(value).split())
    # A name or a reason somebody typed is shown as typed, so nothing in it formats it.
    for mark, plain in (('|', '\\|'), ('*', '\u2217'), ('`', '\u02cb'), ('{{', '{ {')):
        text = text.replace(mark, plain)
    return text


def _table(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    lines = ['| ' + ' | '.join(headers) + ' |', '|' + ' --- |' * len(headers)]
    lines += ['| ' + ' | '.join(_cell(value) for value in row) + ' |' for row in rows]
    return '\n'.join(lines)


def _time(at: float | None) -> str:
    if at is None:
        return '-'
    return datetime.fromtimestamp(at, UTC).strftime('%Y-%m-%d %H:%M:%S UTC')


def _who(by: Any) -> str:
    if by == 'rules':
        return 'The rules'
    return by['person'] if 'person' in by else f'{by["agent"]} (agent)'


def _number(value: Any, form: str = '.3g') -> str | None:
    return None if value is None else format(value, form)


def _change(change: dict[str, Any]) -> str:
    if change['class'] == 'notches':
        return (f'Notch {change["start_hz"]:g} to {change["stop_hz"]:g} Hz, '
                f'{change["depth_db"]:g} dB deep')
    band = f'{change["low_hz"]:g} to {change["high_hz"]:g} Hz'
    if change['class'] == 'reshape':
        return (f'{change["gauge"]} reshaped {band}, up to {change["up_db"]:g} dB up and '
                f'{change["down_db"]:g} dB down')
    coherence, phase = change['coherence'], change['phase_deg']
    return (f'Cross terms {band}, coherence {coherence[0]:g} to {coherence[1]:g}, '
            f'phase {phase[0]:g} to {phase[1]:g} deg')


def _outcome(memory: dict[str, Any], decisions: Sequence[dict[str, Any]]) -> str:
    # The words are the record's own: what each test came to is not worked out twice.
    if memory['completed'] or memory['ended']:
        last = next((d for d in reversed(decisions)
                     if d['rule'] in ('series_completed', 'series_ended')), None)
        return last['did'] if last else 'Ended by a person'
    return 'Stopped for a person' if memory['stop'] else 'Not finished'


def _stops(decisions: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each stop with the proposals made at it and its release. A stop is the last entry of the
    rules before the release or the proposal that names its rule."""
    out: list[dict[str, Any]] = []
    for at, d in enumerate(decisions):
        if d['rule'] in ('released', 'proposed', 'put_aside'):
            if not out or out[-1]['release']:
                found = next(e for e in reversed(decisions[:at]) if e['rule'] == d['saw']['rule'])
                out.append({'stop': found, 'proposals': [], 'release': None})
            if d['rule'] == 'released':
                out[-1]['release'] = d
            else:
                out[-1]['proposals'].append(d)
    return out


def _said(d: dict[str, Any]) -> str:
    """One entry about a proposal, as a sentence."""
    choice = CHOICES[d['saw']['choice']]
    if d['rule'] == 'proposed':
        return f'{_who(d["by"])} proposed {choice}: {d["reason"]}'
    return f'{_who(d["by"])} put {choice} aside{": " + d["reason"] if d["reason"] else ""}'


# ---- the report --------------------------------------------------------------------------

def build(series: dict[str, Any]) -> Report:
    """The report of a series `read` gave.

    Parameters
    ----------
    series : dict
        What `read` returned.

    Returns
    -------
    Report
        One text block to a section, its tables drawn.
    """
    given, memory, decisions = series['given'], series['memory'], series['decisions']
    tests = [test['name'] for test in given['tests']]
    report = Report(f'Test Series: {given["name"]}')

    def section(title: str, *parts: str) -> None:
        report.blocks.append({'kind': 'text', 'tables': True,
                              'text': '\n\n'.join([f'## {title}', *parts])})

    policy = given['policy']
    outcome = _outcome(memory, decisions)
    if memory['stop']:
        outcome += f' ({memory["stop"]["rule"]})'
    section('The Series',
            'Carried out by the rules of the series runner on the simulator. No hardware was '
            'driven.' if given['source'] == 'SIM' else '',
            _table(('Item', 'Value'), [
                ('Series', given['name']), ('Design', given['design']), ('Unit', given['unit']),
                ('Outcome', outcome),
                ('Tests', ', '.join(tests)),
                # The control service asks a policy for its writer, not its basis or its date.
                ('Policy', ', '.join(str(part) for part in (
                    policy.get('basis'), f'by {policy["by"]}', policy.get('at')) if part)),
                ('Digest', series['digest']),
                ('Loaded', _time(series['opened'])), ('Last saved', _time(series['saved'])),
                *(('Taken up again', f'{_who(r["by"])}, {_time(r["at_unix"])}')
                  for r in series['resumed']),
                ('Folder', series['folder'])]))

    model = memory['model']
    section('The Article Model', 'No model was measured or opened.' if model is None else _table(
        ('Hash', 'Unit', 'Closing Check', 'Highest Level Measured (dB)'),
        [(model['content_hash'], model['unit'],
          VERDICTS.get(model['closing'], model['closing']), _number(model['highest_db']))]))

    covers = {'series': 'The series, its terms and its policy',
              'setups': 'The exact tailored revisions'}
    section('Signatures', _table(('Signed', 'By', 'Seat', 'Time', 'Digest'), [
        (covers[s['phase']], s['by'], s['seat'], _time(s['at_unix']), s['digest'])
        for s in memory['signatures']]) if memory['signatures'] else 'Nobody signed it.')

    revisions = [(test, kept['tailored'], kept.get('accepted_by'))
                 for test, kept in zip(tests, memory['kept'], strict=True) if kept]
    if revisions:
        section('Tailored Revisions', _table(
            ('Test', 'Revision', 'Changes', 'Accepted By', 'Specification SHA-256'),
            [(test, t['revision'], '; '.join(map(_change, t['changes'])) or 'None', who,
              t['specification_sha256']) for test, t, who in revisions]))

    rows = []
    for at, place in enumerate(memory['steps']):
        step = place['at']
        ruled = [d for d in decisions if d['step'] == at and d['rule'] not in ACTS]
        if step['step'] == 'sign':
            ruled = [d for d in decisions if d['rule'] == 'signed_setups']
        last = ruled[-1] if ruled else None
        rows.append((at + 1, STEPS[step['step']],
                     tests[step['test']] if step.get('test') is not None else None,
                     MARKS[place['done']], last and last['rule'], place['detail'],
                     _time(last['at_unix']) if last else None))
    section('Steps', _table(('Step', 'What', 'Test', 'State', 'Rule', 'Outcome', 'Time'), rows))

    checks, runs = [], []
    for d in decisions:
        saw = d['saw'] or {}
        if d['kind'] in ('check_before', 'check_after') and saw.get('entry'):
            entry = saw['entry']
            reading = entry.get('reading') or {}
            checks.append((d['test'], STEPS[d['kind']],
                           VERDICTS.get(entry.get('verdict'), entry.get('verdict')),
                           _number(reading.get('whole_band_median')), d['rule'],
                           saw.get('model_hash'), _time(d['at_unix'])))
        elif d['kind'] == 'run' and 'outcome' in saw and d['rule'] not in ACTS:
            judged = '; '.join(
                f'{r["recipe"]["id"]}: {VERDICTS.get(r["verdict"], r["verdict"])}'
                + (f' ({"; ".join(map(str, r["reasons"]))})' if r.get('reasons') else '')
                for r in saw.get('verdicts') or [])
            runs.append((d['test'], saw.get('folder'), saw.get('started'), saw['outcome'],
                         judged or 'No judgment', d['rule'], _time(d['at_unix'])))
    section('Checks', _table(
        ('Test', 'Check', 'Verdict', 'Whole-Band Median', 'Rule', 'Model', 'Time'), checks)
        if checks else 'No check was made.')
    section('Runs', _table(
        ('Test', 'Run Folder', 'Started', 'Ended', 'Judged', 'Rule', 'Time'), runs)
        if runs else 'No test was run.')

    stops = _stops(decisions)
    if memory['stop'] and (not stops or stops[-1]['release']):
        found = next(d for d in reversed(decisions) if d['rule'] == memory['stop']['rule'])
        stops.append({'stop': found, 'proposals': [], 'release': None})
    rows = []
    for one in stops:
        d, release = one['stop'], one['release']
        rows.append((d['test'], d['rule'], d['did'], '; '.join(map(_said, one['proposals'])),
                     CHOICES[release['saw']['choice']] if release else 'Not released',
                     release and _who(release['by']), release and release['seat'],
                     release and release['reason'], _time(d['at_unix']),
                     _time(release['at_unix']) if release else None))
    section('Stops', _table(
        ('Test', 'Rule', 'What Was Found', 'Proposed by an Agent', 'Release', 'By', 'Seat',
         'Reason', 'Stopped', 'Released'), rows) if rows else 'It never stopped for a person.')

    section('Every Decision',
            'Each line of the record carries the hash of the line before it and of itself, and '
            'every one was checked when this report was made. The hashes show an edit; they are '
            'no signature.',
            _table(('Entry', 'Time', 'Test', 'Rule or Act', 'By', 'What Was Done', 'Reason'), [
                (d['seq'], _time(d['at_unix']), d['test'], d['rule'], _who(d['by']), d['did'],
                 d['reason']) for d in decisions]))
    return report
