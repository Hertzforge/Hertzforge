"""The report of a test series run by rules (`hertzforge.report.series`), from the folder the
runner's own test writes (`schema/golden/series_folder`, crates/sds-control/tests/series_rules.rs)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

import pytest

from hertzforge import Project
from hertzforge.report import render_html, series
from hertzforge.service.ops_report import OPERATIONS
from hertzforge.service.protocol import ProtocolError

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = Path(__file__).resolve().parents[1] / 'schema' / 'golden' / 'series_folder'


@pytest.fixture
def folder(tmp_path):
    return Path(shutil.copytree(GOLDEN, tmp_path / 'series'))


def rewrite(folder, change):
    """The folder with `change` made to its state and decisions, every hash worked out again."""
    lines = [json.loads(line) for line in (folder / 'record.jsonl').read_text(encoding='utf-8').splitlines()]
    state = next(folder.glob('state-*.json'))
    held = json.loads(state.read_text(encoding='utf-8'))
    change(held, lines)
    state.write_text(json.dumps(held))
    previous, out = '', []
    for line in lines:
        line.pop('sha256')
        if line['kind'] == 'saved':
            line['data']['state'] = {'file': state.name,
                                     'sha256': hashlib.sha256(state.read_bytes()).hexdigest()}
        body = json.dumps({**line, 'previous': previous})
        previous = hashlib.sha256(body.encode()).hexdigest()
        out.append(f'{body[:-1]},"sha256":"{previous}"}}\n')
    # A line ends in one byte on every system, as the service writes it.
    (folder / 'record.jsonl').write_bytes(''.join(out).encode())
    (folder / 'series.json').write_text(json.dumps(held['given']))


def sections(folder):
    blocks = series.build(series.read(folder)).blocks
    assert all(b['kind'] == 'text' for b in blocks)
    return {b['text'].splitlines()[0].removeprefix('## '): b['text'] for b in blocks}


def rows(text):
    """The first table of a section, a dict a row."""
    lines = [line.strip('| ').split(' | ') for line in text.splitlines() if line.startswith('|')]
    return [dict(zip(lines[0], line, strict=True)) for line in lines[2:]]


def test_a_policy_without_its_basis_or_date_is_reported(folder):
    """The control service loads such a policy, and the report of its series ended in a
    KeyError."""
    about = rows(sections(folder)['The Series'])
    assert {r['Item']: r['Value'] for r in about}['Policy'].count(', ') == 2

    def bare(held, lines):
        for name in ('basis', 'at'):
            del held['given']['policy'][name]

    rewrite(folder, bare)
    about = rows(sections(folder)['The Series'])
    assert {r['Item']: r['Value'] for r in about}['Policy'] == 'by A. Engineer'


def test_the_report_says_who_signed_what_was_decided_and_how_each_stop_was_released(folder):
    said = sections(folder)
    assert list(said) == ['The Series', 'The Article Model', 'Signatures',
                          'Issued and Tailored Curves', 'Tailored Revisions', 'Steps', 'Checks',
                          'Runs', 'Stops', 'Every Decision']
    about = {r['Item']: r['Value'] for r in rows(said['The Series'])}
    assert about['Outcome'] == 'Completed: 1 of 1 test completed and passed.' and about['Unit'] == 'SN 7'
    assert 'No hardware was driven.' in said['The Series']
    first, second = rows(said['Signatures'])
    # The first signature is on the series and the channel table together.
    held = json.loads(next(folder.glob('state-*.json')).read_text(encoding='utf-8'))
    signed = held['memory']['signatures'][0]
    assert signed['covered']['series'] == about['Digest'] and 'table' in signed['covered']
    assert (first['By'], first['Seat'], first['Digest']) == (
        'A. Engineer', 'Station 1', signed['digest'])
    assert second['Signed'] == 'The exact tailored revisions'
    assert rows(said['The Article Model'])[0]['Hash'] == 'aaaa'
    (revision,) = rows(said['Tailored Revisions'])
    assert revision['Changes'] == 'Notch 350 to 450 Hz, 3.1 dB deep'
    steps = rows(said['Steps'])
    assert [s['What'] for s in steps] == ['Article Model', 'Tailor',
                                          'Sign the Tailored Revisions', 'Check Before', 'Run',
                                          'Check After']
    assert steps[2]['Rule'] == 'Second Signature' and steps[2]['Time'] == second['Time']
    assert steps[3]['Rule'] == 'The Article Had Changed Before the Test' and 'went on' in steps[3]['Outcome']
    assert [(c['Check'], c['Verdict'], c['Difference It Was Made On'], c['At (Hz)'],
             c['Current Under'], c['Changed Over']) for c in rows(said['Checks'])] == [
        ('Check Before', 'Changed', '30%', '400', '5%', '10%'),
        ('Check After', 'Current', '2%', '400', '5%', '10%')]
    (ran,) = rows(said['Runs'])
    assert (ran['Pass Conditions'], ran['Started']) == ('Met', 'From the model')
    (stop,) = rows(said['Stops'])
    assert (stop['Rule'], stop['Release'], stop['By'], stop['Seat'], stop['Reason']) == (
        'The Article Had Changed Before the Test', 'Go On', 'A. Engineer', 'Station 1', 'A bolt was tightened')
    assert 'Bench agent (agent) proposed Do the Step Again' in stop['Proposed by an Agent']
    assert 'A. Engineer put Do the Step Again aside: The bolt is tight' in stop[
        'Proposed by an Agent']
    decided = rows(said['Every Decision'])
    assert [int(d['Entry']) for d in decided] == list(range(1, len(decided) + 1))
    assert decided[-1]['Rule or Act'] == 'Series Completed'


@pytest.mark.parametrize('name, was, now', [
    ('record.jsonl', b'A bolt was tightened', b'Nothing was tightened'),
    ('record.jsonl', b'"current"', b'"changed"'),
    ('state-4.json', b'"A. Engineer"', b'"B. Engineer"'),
    ('series.json', b'"SN 7"', b'"SN 8"'),
])
def test_a_folder_that_was_edited_gets_no_report(folder, name, was, now):
    path = folder / name
    assert was in path.read_bytes()
    path.write_bytes(path.read_bytes().replace(was, now))
    with pytest.raises(ValueError, match='No report is made of it'):
        series.read(folder)


def test_a_line_edited_with_its_own_hash_made_again_gets_no_report(folder):
    path = folder / 'record.jsonl'
    lines = path.read_bytes().splitlines(keepends=True)
    at = next(k for k, line in enumerate(lines[:-1]) if b'Engineer' in line)
    body = lines[at].rpartition(b',"sha256":"')[0].replace(b'Engineer', b'Someone') + b'}'
    sha = hashlib.sha256(body).hexdigest().encode()
    assert body[:-1] not in lines[at]
    path.write_bytes(b''.join([*lines[:at], body[:-1] + b',"sha256":"' + sha + b'"}\n',
                               *lines[at + 1:]]))
    with pytest.raises(ValueError, match=f'line {at + 2} is not as it was written'):
        series.read(folder)


def test_a_state_edited_outside_what_was_loaded_gets_no_report(folder):
    path = next(folder.glob('state-*.json'))
    held = json.loads(path.read_bytes())
    held['memory'] = {**held['memory'], 'added': True}
    path.write_text(json.dumps(held))
    with pytest.raises(ValueError, match='it is not as it was written'):
        series.read(folder)


def test_a_record_with_a_line_taken_out_or_another_format_gets_no_report(folder):
    path = folder / 'record.jsonl'
    lines = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(b''.join(lines[:1] + lines[2:]))
    with pytest.raises(ValueError, match='line 2 is not as it was written'):
        series.read(folder)
    path.write_bytes(b'')
    with pytest.raises(ValueError, match='not a record of the format'):
        series.read(folder)
    # a last line cut short by the service's end is dropped, as the service drops it
    path.write_bytes(b''.join(lines) + lines[-1][:40])
    assert series.read(folder)['decisions'][-1]['rule'] == 'series_completed'


def test_a_series_still_stopped_and_one_nobody_signed_say_so(folder):
    def stopped(held, lines):
        memory = held['memory']
        cut = next(i for i, d in enumerate(memory['decisions']) if d['rule'] == 'before_changed')
        del memory['decisions'][cut + 1:]
        memory.update(completed=False, stop={'rule': 'before_changed'})
        saved = [line for line in lines if line['kind'] == 'saved']
        for line in saved:
            line['data']['decisions'] = []
        saved[-1]['data']['decisions'] = memory['decisions']

    rewrite(folder, stopped)
    said = sections(folder)
    assert 'Stopped for a person: The Article Had Changed Before the Test' in said['The Series']
    (stop,) = rows(said['Stops'])
    assert stop['Release'] == 'Not released' and stop['Reason'] == '-'

    def unsigned(held, lines):
        held['memory'].update(signatures=[], decisions=[], model=None, kept=[None], stop=None)
        for line in lines:
            if line['kind'] == 'saved':
                line['data']['decisions'] = []

    rewrite(folder, unsigned)
    said = sections(folder)
    assert 'Not finished' in said['The Series'] and 'Nobody signed it.' in said['Signatures']
    assert 'It never stopped for a person.' in said['Stops']
    assert 'No test was run.' in said['Runs'] and 'No check was made.' in said['Checks']


def test_a_series_that_ended_is_reported_in_the_words_of_its_record(folder):
    said = 'Ended: 0 of 1 test completed. 1 did not leave its check.'

    def ended(held, lines):
        held['memory'].update(completed=False, ended=True)
        for line in lines:
            for d in line['data'].get('decisions', []):
                if d['rule'] == 'series_completed':
                    d.update(rule='series_ended', did=said)

    rewrite(folder, ended)
    about = {r['Item']: r['Value'] for r in rows(sections(folder)['The Series'])}
    assert about['Outcome'] == said


def test_what_somebody_typed_is_shown_as_typed_and_formats_nothing(folder):
    typed = 'a | b *c* `d` {{figure:1}} <i>e</i>\nf'

    def reason(held, lines):
        for line in lines:
            for d in line['data'].get('decisions', []):
                if d['rule'] == 'released':
                    d['reason'] = typed

    rewrite(folder, reason)
    project = Project()
    html = render_html(series.build(series.read(folder)), project)
    assert html.count('<table>') >= 9
    # the page carries its blocks as JSON, ASCII only
    shown = json.dumps('a | b \u2217c\u2217 \u02cbd\u02cb { {figure:1}} &lt;i&gt;e&lt;/i&gt; f')
    assert shown.strip('"') in html


def test_the_operation_puts_the_report_into_the_project(folder):
    op = next(op for op in OPERATIONS if op.id == 'project.series_report')
    project = Project()
    (reading,) = op.run(project, op.resolve({'path': str(folder)}, objects={}))
    made = reading['rows'][0]['value']
    assert project[made].title == 'Test Series: Bracket, vertical'
    for path, why in [('', 'name the series'), (str(folder / 'none'), 'No such file')]:
        with pytest.raises(ProtocolError, match=why):
            op.run(project, op.resolve({'path': path}, objects={}))


def test_the_curves_say_what_tailoring_changed_and_are_drawn(folder):
    """The issued and the tailored reference at each control gauge, in words and as a figure."""
    (first, _) = rows(sections(folder)['Issued and Tailored Curves'])
    assert first['Control Gauge'] == '1Z' and first['Largest Change'] == '-3.01 dB at 400 Hz'

    def in_g(held, lines):
        for line in lines:
            for d in line['data'].get('decisions', []):
                for gauge in ((d['saw'] or {}).get('prediction') or {}).get('gauges', []):
                    gauge['unit'] = 'g'

    rewrite(folder, in_g)
    op = next(op for op in OPERATIONS if op.id == 'project.series_report')
    project = Project()
    (reading,) = op.run(project, op.resolve({'path': str(folder)}, objects={}))
    report = project[reading['rows'][0]['value']]
    (plot,) = [b for b in report.blocks if b['kind'] == 'plot']
    kept = series.read(folder)
    issued, tailored = project[plot['specification']], project[plot['source']]
    assert issued.ordinate[0] == pytest.approx(kept['given']['tests'][0]['issued'][0]['psd'])
    assert tailored.ordinate[0][2] == pytest.approx(0.02)
    assert plot['caption'] in render_html(report, project)
    assert report.marking == '', 'nobody chose a marking'


def test_what_was_signed_and_what_was_measured_are_in_it(folder):
    """A reader can judge the tests from the report: levels, terms, pass conditions, values."""
    sheet = json.loads((ROOT / 'schema' / 'golden' / 'series_sheet.json').read_text(encoding='utf-8'))
    sheet['terms'] = [{'term': 'on_drifted', 'value': 'person', 'test': None,
                       'words': 'A Drifted reading stops the series for a person.'}]
    path = '/data/runs/2026-12-23_r1'

    def signed(held, lines):
        for s in held['memory']['signatures']:
            s['sheet'] = sheet
        for line in lines:
            for d in line['data'].get('decisions', []):
                if d['rule'] == 'run_completed':
                    d['saw']['folder'] = path
                    d['saw']['verdicts'][0]['checks'] = [{
                        'criterion': 'lines in tolerance', 'channel': 1, 'label': '1Z',
                        'measure': 'percent of lines', 'test': 'at least', 'limit': 95.0,
                        'measured': 99.25, 'result': 'pass', 'why': None}]

    rewrite(folder, signed)
    said = sections(folder)
    assert 'Both signatures are by the same person.' in said['Signatures']
    assert 'under 70 percent' in said['What Was Signed']
    assert 'If a Check Reads Drifted' in said['What Was Signed']
    test = {r['Item']: r['Value'] for r in rows(said['Life 1, as Last Signed'])}
    assert '2.6 g rms' in test['Full Level'] and 'Passes If' in test
    (one,) = rows(said['Pass Conditions and What Was Measured'])
    assert (one['Gauge'], one['Asked'], one['Measured'], one['Result']) == (
        '1Z', 'at least 95', '99.25', 'Met')
    assert rows(said['Runs'])[0]['Run Folder'] == '2026-12-23_r1'
    whole = '\n'.join(said.values())
    assert path not in whole
    # a recipe is named as the series names it; nothing else keeps a program's spelling
    assert not re.search(r'\b[a-z]+_[a-z_]+\b', whole.replace('random.within_tolerance', '')), 'an internal name shows'


def test_the_number_beside_a_verdict_is_the_one_it_was_made_on(folder):
    """One gauge can read far more than all of them together: the verdict is made on the larger."""
    one = {'channel': 2, 'center_hz': 400.0, 'value': 0.12}
    whole = {'center_hz': 500.0, 'value': 0.0201}

    def alone(held, lines):
        for line in lines:
            for d in line['data'].get('decisions', []):
                if (d.get('saw') or {}).get('outcome') == 'checked':
                    d['saw']['entry']['reading'].update(worst_gauge=one, worst_third_octave=whole)
                    d['saw']['decided'] = {'by': 'value', **one, 'gauge': '2X+'}

    rewrite(folder, alone)
    for r in rows(sections(folder)['Checks']):
        assert (r['Difference It Was Made On'], r['Of'], r['At (Hz)']) == ('12%', '2X+ by itself', '400')
        assert r['The Other Reading'] == '2.01% at 500 Hz, all gauges together'

    def together(held, lines):
        for line in lines:
            for d in line['data'].get('decisions', []):
                if (d.get('saw') or {}).get('outcome') == 'checked':
                    d['saw']['entry']['reading']['worst_gauge'] = {**one, 'value': 0.01}
                    d['saw']['decided'] = {'by': 'resonance', **whole, 'channel': None, 'gauge': None}

    rewrite(folder, together)
    r = rows(sections(folder)['Checks'])[0]
    assert r['Of'] == 'All gauges together' and r['Difference It Was Made On'].startswith('2.01%')
    assert 'resonance' in r['Difference It Was Made On']
    assert r['The Other Reading'].startswith('1% at 400 Hz') and 'by itself' in r['The Other Reading']


def test_the_report_names_each_rule_and_term_as_the_board_does():
    board = (ROOT / 'ui/src/lib/acquire/series/seriesWords.ts').read_text(encoding='utf-8')
    said = {k: a or b for k, a, b in re.findall(
        r"^\t(\w+): (?:'([^'\n]*)'|\"([^\"\n]*)\")", board, re.MULTILINE)}
    assert len(series.RULES) > 50
    for name, title in series.RULES.items():
        assert said[name] == title, name
    for name, title in series.TERMS.items():
        assert f"{name}: '{title}'" in board, name
    protocol = (ROOT / 'ui/src/lib/protocol/series.ts').read_text(encoding='utf-8')
    rules = re.search(r'SERIES_RULES = \[(.*?)\]', protocol, re.DOTALL)[1]
    assert set(re.findall(r"'(\w+)'", rules)) <= set(series.RULES)
