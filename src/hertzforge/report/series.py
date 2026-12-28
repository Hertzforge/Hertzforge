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
import re
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path, PureWindowsPath
from typing import Any

import numpy as np

from hertzforge.core.report import Report
from hertzforge.core.wording import when_said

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
#: how a run starts, by the title the Series board gives it
STARTS = {'step': 'From the model', 'at_level': 'At level', 'conventional': 'Conventional'}
VERDICTS = {'current': 'Current', 'drifted': 'Drifted', 'changed': 'Changed',
            'compared_only': 'Compared only', 'not_judged_setup': 'Not judged (setup)',
            'not_judged_burst': 'Not judged (burst)', 'pass': 'Pass', 'fail': 'Fail',
            'not_judged': 'Not judged'}
#: what a person or an agent did, beside the rules
ACTS = frozenset({'signed_series', 'signed_setups', 'started', 'stop_asked', 'released',
                  'release_given', 'release_not_done', 'table_changed',
                  'declared_untouched', 'proposed', 'put_aside', 'declined', 'put_down',
                  'series_completed', 'series_ended'})


#: each rule, and each act of a person or an agent, by the title the Series board gives it
RULES = {
    'model_current': 'The Model Is Current',
    'model_other_unit': 'The Model Is of Another Unit',
    'model_closing': "The Model's Closing Check Is Not Current",
    'model_abrupt': 'A Step of the Climb Was Abrupt',
    'model_not_the_one': 'The Model Is Not the One Signed',
    'model_ended': 'Model Finder Ended Early',
    'tailored_inside': 'Tailored Inside the Policy',
    'tailored_for_person': 'The Tailored Revision Needs a Person',
    'tailored_refused': 'The Tailored Revision Is Not Allowed',
    'not_tailored': 'No Tailored Revision',
    'revision_as_signed': 'The Revision Is as Signed',
    'revision_changed': 'The Test Is Not as It Was Signed',
    'before_current': 'The Check Before Read Current',
    'before_drifted_step': 'Drifted Before the Test, Signed to Go On',
    'before_drifted': 'The Check Before Read Drifted',
    'before_compared_step': 'Compared Only Before the Test, Signed to Go On',
    'before_compared': 'The Check Before Could Only Compare',
    'before_alarm': 'The Check Before Raised an Alarm',
    'before_changed': 'The Article Had Changed Before the Test',
    'before_setup_fault': 'The Check Before Found a Fault in the Setup',
    'before_burst_again': 'The Check Before Is Repeated Once',
    'before_burst': 'The Check Before Could Not Be Judged',
    'before_not_this': 'The Check Before Is Not of This Test',
    'before_failed': 'The Check Before Could Not Be Carried Out',
    'run_completed': 'The Test Completed and Passed',
    'run_recipe': 'A Pass Condition Was Not Met',
    'run_not_judged': 'A Pass Condition Was Not Judged',
    'run_not_started': 'The Test Did Not Start',
    'run_held': 'The Test Is Held',
    'run_ended': 'The Test Ended Early',
    'run_above': 'The Test Started Higher Than Allowed',
    'after_current': 'The Check After Read Current',
    'after_drifted_step': 'Drifted After the Test, Signed to Go On',
    'after_drifted': 'The Check After Read Drifted',
    'after_compared_step': 'Compared Only After the Test, Signed to Go On',
    'after_compared': 'The Check After Could Only Compare',
    'after_alarm': 'The Check After Raised an Alarm',
    'after_changed': 'The Article Still Reads Changed After the Test',
    'after_changed_during': 'The Article Changed During the Test',
    'after_setup_fault': 'The Check After Found a Fault in the Setup',
    'after_burst_again': 'The Check After Is Repeated Once',
    'after_burst': 'The Check After Could Not Be Judged',
    'after_not_this': 'The Check After Is Not of This Test',
    'step_failed': 'The Step Could Not Be Carried Out',
    'person_stopped': 'Somebody Asked for a Stop',
    'seat_lost': 'Nobody Was in Control',
    'revision_declined': 'A Person Did Not Sign This Test',
    'signing_declined': 'A Person Did Not Sign the Tailored Revisions',
    'signed_series': 'First Signature',
    'signed_setups': 'Second Signature',
    'started': 'Started',
    'stop_asked': 'Stop Asked For',
    'released': 'Stop Released',
    'release_given': 'Release Given',
    'release_not_done': 'Release Not Carried Out',
    'table_changed': 'The Channel Table Changed',
    'declared_untouched': 'Setup Declared Untouched',
    'proposed': 'Proposed by an Agent',
    'put_aside': 'Proposal Put Aside',
    'declined': 'Not Signed',
    'put_down': 'Series Put Down',
    'series_completed': 'Series Completed',
    'series_ended': 'Series Ended',
}
#: each term of a series by its title, and each value a term may have
TERMS = {
    'on_drifted': 'If a Check Reads Drifted',
    'on_compared': 'If a Check Can Only Compare',
    'start_mode': 'How It Starts',
    'record_inputs': 'Recording of Its Inputs',
    'two_people': 'Who Gives the Second Signature',
}
_DIFFERENCE = ('A difference is the change of the response in its worst third-octave band, as a '
               'share of the response. It is read twice: for all gauges together, and for the '
               'one gauge that reads the most. The verdict is made on the larger of the two, '
               'which stands beside it; the other is shown as the other reading.')
_BESIDES = {'resonance': ', and a resonance came or went, which reads Changed at any difference',
            'gauge_not_judged': ', and a gauge could not be judged, so it does not read Current'}
CONDITIONS = {'pass': 'Met', 'fail': 'Not met', 'not_judged': 'Not judged'}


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
    return datetime.fromtimestamp(at).astimezone().strftime('%Y-%m-%d %H:%M:%S %z')


def _title(rule: str) -> str:
    return RULES.get(rule, rule.replace('_', ' ').capitalize())


def _percent(share: float | None) -> str | None:
    return None if share is None else f'{100 * share:.3g}%'


def _in_words(words: str) -> str:
    """The words of a term, its values by the names the board has for them."""
    return re.sub(r'`([^`]*)`', lambda m: f'"{STARTS.get(m[1], m[1])}"', words)


def _readings(saw: dict[str, Any]) -> tuple[str | None, str | None, str | None, str | None]:
    """What a check's verdict was made on, what that is of and at which frequency, and the
    other reading, each as it is written."""
    entry, on = saw['entry'], saw.get('decided')
    if not on:
        return None, None, None, None
    reading = entry['reading']
    whole, one = reading['worst_third_octave'], reading.get('worst_gauge')
    names = {g['channel']: g.get('label') for g in (saw.get('shown') or {}).get('gauges') or []}
    alone = one and (names.get(one['channel']) or f'the gauge on channel {one["channel"]}')
    if on.get('gauge'):
        of, other = f'{on["gauge"]} by itself', (whole, 'all gauges together')
    else:
        of, other = 'All gauges together', (one, f'{alone} by itself, the most of any one gauge')
    return (_percent(on['value']) + _BESIDES.get(on['by'], ''), of, f'{on["center_hz"]:g}',
            other[0] and f'{_percent(other[0]["value"])} at {other[0]["center_hz"]:g} Hz, {other[1]}')


def _name_of(folder: str | None) -> str | None:
    """A folder by its own name, however the station writes a path."""
    return PureWindowsPath(folder).name if folder else None


def _plain(value: Any) -> Any:
    """A measured value or a limit, as a cell says it."""
    if isinstance(value, bool) or value is None:
        return {True: 'Yes', False: 'No', None: None}[value]
    if isinstance(value, float):
        return f'{value:.4g}'
    if isinstance(value, dict):
        return ', '.join(f'{k.replace("_", " ")} {_plain(v)}' for k, v in value.items())
    if isinstance(value, list):
        return ', '.join(str(_plain(v)) for v in value)
    return value


def _same_person(signatures: Sequence[dict[str, Any]]) -> bool:
    names = [s['by'].strip().casefold() for s in signatures if not s.get('void')]
    return len(names) > 1 and len(set(names)) == 1


def _sheets(memory: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """What was shown at the first signature, and each test as it was last signed."""
    shown = [s['sheet'] for s in memory['signatures'] if s.get('sheet')]
    tests = {test['test']: test['rows'] for sheet in shown for test in sheet['tests']}
    return (shown[-1] if shown else {}), tests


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


def curves(series: dict[str, Any]) -> list[dict[str, Any]]:
    """Each test's reference at each control gauge, as issued and as tailored.

    Parameters
    ----------
    series : dict
        What `read` returned.

    Returns
    -------
    list of dict
        `test`, `gauge`, `unit` of the gauge or None, `frequency_hz`, `issued` and `tailored`;
        `tailored` is None for a test that was not tailored.
    """
    kept = {}
    for d in series['decisions']:
        prediction = (d['saw'] or {}).get('prediction')
        if prediction and d['rule'] != 'tailored_refused':
            kept[d['test']] = prediction
    out = []
    for test in series['given']['tests']:
        predicted = kept.get(test['name'], {})
        after = {c['gauge']: c for c in predicted.get('reference', ())}
        units = {g['name']: g.get('unit') for g in predicted.get('gauges', ())}
        for one in test['issued']:
            new = after.get(one['gauge'])
            same = new and new['frequency_hz'] == one['frequency_hz']
            out.append({'test': test['name'], 'gauge': one['gauge'],
                        'unit': units.get(one['gauge']), 'frequency_hz': one['frequency_hz'],
                        'issued': one['psd'], 'tailored': new['psd'] if same else None})
    return out


def _largest(curve: dict[str, Any]) -> str:
    if curve['tailored'] is None:
        return 'Not tailored'
    with np.errstate(divide='ignore', invalid='ignore'):
        db = 10 * np.log10(np.asarray(curve['tailored']) / np.asarray(curve['issued']))
    db = np.where(np.isfinite(db), db, 0.0)
    at = int(np.argmax(np.abs(db)))
    if db[at] == 0:
        return 'None: the same at every line'
    return f'{db[at]:+.2f} dB at {curve["frequency_hz"][at]:g} Hz'


def draw_curves(report: Report, project: Any, series: dict[str, Any]) -> None:
    """Put each test's issued and tailored reference into `project`, and a figure of them
    after the report's section on the curves.

    Parameters
    ----------
    report : Report
        What `build` returned.
    project : Project
        Where the spectra go; a figure reads its data from there.
    series : dict
        What `read` returned.
    """
    from hertzforge.core.data import Psd, Specification

    at = next(k for k, block in enumerate(report.blocks)
              if block['text'].startswith('## Issued and Tailored Curves')) + 1
    whole = curves(series)
    for test in dict.fromkeys(c['test'] for c in whole):
        mine = [c for c in whole if c['test'] == test]
        # One figure has one set of lines, and a spectrum without its unit has no axis.
        if any(c['tailored'] is None or c['unit'] != 'g'
               or c['frequency_hz'] != mine[0]['frequency_hz'] for c in mine):
            continue
        layout = {'abscissa': np.asarray(mine[0]['frequency_hz'], dtype=float),
                  'response_dof': [c['gauge'] for c in mine],
                  'ordinate_dim': 'acceleration**2/frequency', 'ordinate_unit': 'g**2/Hz'}
        name = f'{series["given"]["name"]}, {test}'
        issued = project.add(f'{name}, as issued', Specification(
            ordinate=np.array([c['issued'] for c in mine], dtype=float), **layout))
        tailored = project.add(f'{name}, as tailored', Psd(
            ordinate=np.array([c['tailored'] for c in mine], dtype=float), **layout))
        report.blocks.insert(at, {
            'kind': 'plot', 'source': tailored, 'specification': issued, 'mode': 'curves',
            'select': '', 'component': 'magnitude', 'grid': len(mine) > 1,
            'caption': f'{test}: the reference as tailored, against the one issued'})
        at += 1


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
    # Nobody chose a marking for it, so it has none until somebody does.
    report = Report(f'Test Series: {given["name"]}', marking='')

    def section(title: str, *parts: str) -> None:
        report.blocks.append({'kind': 'text', 'tables': True,
                              'text': '\n\n'.join([f'## {title}', *parts])})

    policy = given['policy']
    outcome = _outcome(memory, decisions)
    if memory['stop']:
        outcome += f': {_title(memory["stop"]["rule"])}'
    section('The Series',
            'Carried out by the rules of the series runner on the simulator. No hardware was '
            'driven.' if given['source'] == 'SIM' else '',
            _table(('Item', 'Value'), [
                ('Series', given['name']), ('Design', given['design']), ('Unit', given['unit']),
                ('Outcome', outcome),
                ('Tests', ', '.join(tests)),
                # The control service asks a policy for its writer, not its basis or its date.
                ('Policy', ', '.join(str(part) for part in (
                    policy.get('basis'), f'by {policy["by"]}', when_said(policy.get('at') or '')) if part)),
                ('Digest', series['digest']),
                ('Loaded', _time(series['opened'])), ('Last saved', _time(series['saved'])),
                *(('Taken up again', f'{_who(r["by"])}, {_time(r["at_unix"])}')
                  for r in series['resumed']),
                ('Folder', series['folder'])]),
            'Times are those of the computer this report was made on, each with its distance '
            'from UTC.')

    model = memory['model']
    section('The Article Model', 'No model was measured or opened.' if model is None else _table(
        ('Hash', 'Unit', 'Closing Check', 'Highest Level Measured (dB)'),
        [(model['content_hash'], model['unit'],
          VERDICTS.get(model['closing'], model['closing']), _number(model['highest_db']))]))

    covers = {'series': 'The series, its terms and its policy',
              'setups': 'The exact tailored revisions'}
    section('Signatures', _table(('Signed', 'By', 'Seat', 'Time', 'Stands', 'Digest'), [
        (covers[s['phase']], s['by'], s['seat'], _time(s['at_unix']),
         'No: the channel table was changed' if s.get('void') else 'Yes', s['digest'])
        for s in memory['signatures']]) if memory['signatures'] else 'Nobody signed it.',
        *(['Both signatures are by the same person.'] if _same_person(memory['signatures'])
          else []),
        'A typed name is a statement by a person. It is no proof of who typed it.')

    sheet, signed = _sheets(memory)
    if sheet:
        policy_rows = [(c['name'], c['who'], '; '.join(c['within']))
                       for c in sheet['policy']['changes']]
        section('What Was Signed', 'The channel table, with what ends a run.',
                _table(('Channel',), [(line,) for line in sheet.get('table', ())]),
                'What tailoring may change.',
                _table(('Change', 'Allowed', 'Within'), policy_rows),
                *sheet['policy']['always'], 'The terms.',
                _table(('Term', 'Test', 'In Words'),
                       [(TERMS.get(t['term'], t['term']), t['test'], _in_words(t['words']))
                        for t in sheet.get('terms', ())]),
                *sheet['gates'], 'What always stops the series.',
                _table(('It Stops When',), [(line,) for line in sheet['stops']]))
    for test, lines in signed.items():
        section(f'{test}, as Last Signed', _table(('Item', 'Value'), [
            (line['name'], '; '.join(line['words'])) for line in lines]))
    shown = curves(series)
    section('Issued and Tailored Curves', _table(
        ('Test', 'Control Gauge', 'From (Hz)', 'To (Hz)', 'Largest Change'),
        [(c['test'], c['gauge'], f'{c["frequency_hz"][0]:g}', f'{c["frequency_hz"][-1]:g}',
          _largest(c)) for c in shown]) if shown else 'The series kept no curves.')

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
                     MARKS[place['done']], last and _title(last['rule']), place['detail'],
                     _time(last['at_unix']) if last else None))
    section('Steps', _table(('Step', 'What', 'Test', 'State', 'Rule', 'Outcome', 'Time'), rows))

    checks, runs, measured = [], [], []
    for d in decisions:
        saw = d['saw'] or {}
        if d['kind'] in ('check_before', 'check_after') and saw.get('entry'):
            entry = saw['entry']
            gates = entry.get('gates') or {}
            checks.append((d['test'], STEPS[d['kind']],
                           VERDICTS.get(entry.get('verdict'), entry.get('verdict')),
                           *_readings(saw),
                           _percent(gates.get('current_below')),
                           _percent(gates.get('changed_above')), _title(d['rule']),
                           _time(d['at_unix'])))
        elif d['kind'] == 'run' and 'outcome' in saw and d['rule'] not in ACTS:
            verdicts = saw.get('verdicts') or []
            judged = '; '.join(
                CONDITIONS.get(r['verdict'], r['verdict'])
                + (f' ({"; ".join(map(str, r["reasons"]))})' if r.get('reasons') else '')
                for r in verdicts)
            reached = saw.get('reached') or {}
            runs.append((d['test'], _name_of(saw.get('folder')),
                         STARTS.get(saw.get('started'), saw.get('started')),
                         _title(d['rule']), _number(reached.get('level_db'), 'g'),
                         _number(reached.get('full_level_s'), '.3g'), judged or 'No judgment',
                         _time(d['at_unix'])))
            measured += [
                (d['test'], c['criterion'], c.get('label'), c.get('measure'),
                 f'{c.get("test") or ""} {_plain(c.get("limit")) or ""}'.strip(),
                 _plain(c.get('measured')), CONDITIONS.get(c['result'], c['result']))
                for r in verdicts for c in r.get('checks') or []]
    section('Checks', _table(
        ('Test', 'Check', 'Verdict', 'Difference It Was Made On', 'Of', 'At (Hz)',
         'The Other Reading', 'Current Under', 'Changed Over', 'What Followed', 'Time'), checks)
        if checks else 'No check was made.',
        *([_DIFFERENCE] if checks else []))
    section('Runs', _table(
        ('Test', 'Run Folder', 'Started', 'Ended', 'Ended Early At (dB)',
         'Time at Full Level Then (s)', 'Pass Conditions', 'Time'), runs)
        if runs else 'No test was run.')
    if measured:
        section('Pass Conditions and What Was Measured', _table(
            ('Test', 'Condition', 'Gauge', 'Measure', 'Asked', 'Measured', 'Result'), measured))

    stops = _stops(decisions)
    if memory['stop'] and (not stops or stops[-1]['release']):
        found = next(d for d in reversed(decisions) if d['rule'] == memory['stop']['rule'])
        stops.append({'stop': found, 'proposals': [], 'release': None})
    rows = []
    for one in stops:
        d, release = one['stop'], one['release']
        rows.append((d['test'], _title(d['rule']), d['did'], '; '.join(map(_said, one['proposals'])),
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
                (d['seq'], _time(d['at_unix']), d['test'], _title(d['rule']), _who(d['by']), d['did'],
                 d['reason']) for d in decisions]))
    return report
