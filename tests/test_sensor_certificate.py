"""An accelerometer's calibration record drawn as a certificate
(`core.sensor_record`), and the sensors' records in a report.

The certificate shows what the record holds: the kind of result in words
(Calibration or Check, from the reference's class), the sensitivity at the
reference frequency with its expanded uncertainty, each point's result in
words and a shape (never by colour alone), the response figure, linearity,
what held the channels' mismatch, the mounting, the budget, the method and the
record's own statements, and the next due date when the record gives one. A
record the schema refuses in a way a reader relies on is refused by name. In a
report, a channel whose serial has a sensor record gains a line under the
channel table's calibration paragraph, its due date judged against the test's
dates."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import jsonschema
import pytest

from hertzforge.__main__ import main
from hertzforge.core import sensor_record as sr
from hertzforge.core import station_record
from hertzforge.core.channel_table import ChannelTable
from hertzforge.core.run_record import RunRecord
from hertzforge.report import calibration as rc

ROOT = Path(__file__).resolve().parents[1]
GOLDEN_PATH = ROOT / 'schema' / 'golden' / 'sensor_calibration_record.json'
GOLDEN = json.loads(GOLDEN_PATH.read_text(encoding='utf-8'))
SCHEMA = json.loads((ROOT / 'schema' / 'sensor-calibration.schema.json')
                    .read_text(encoding='utf-8'))


def _calibration():
    # the same comparison against a reference standard is a calibration
    record = copy.deepcopy(GOLDEN)
    record['reference']['reference_class'] = 'reference_standard'
    record['kind'] = 'calibration'
    record['record_id'] = '2026-12-16_sensor_T-2291'
    record['date'] = '2026-12-16'
    record['statements'] = ['Traceable through the reference standard named.']
    return record


def _failing():
    record = copy.deepcopy(GOLDEN)
    record['results']['response'][1]['result']['verdict'] = 'fail'
    return record


def _undated():
    # a record written before the due date was kept
    record = copy.deepcopy(GOLDEN)
    record['acceptance'].pop('due_on')
    return record


def _valid(record):
    return [e.message for e in jsonschema.Draft202012Validator(SCHEMA).iter_errors(record)]


def test_the_golden_record_reads_and_passes_by_its_own_rule():
    record = sr.read(GOLDEN_PATH)
    assert record['record_id'] == '2026-12-15_sensor_T-2291'
    assert sr.kind_words(record) == 'Check'
    assert [p['hz'] for p in sr.points(record)] == [20.0, 100.0, 1000.0]
    assert sr.passed(record)
    assert not sr.passed(_failing())
    assert sr.kind_words(_calibration()) == 'Calibration'
    assert _valid(_calibration()) == []


def test_the_certificate_shows_a_check_in_words_and_shapes():
    page = sr.certificate_html(GOLDEN)
    assert '<h1>Accelerometer Check Record</h1>' in page
    assert 'data-testid="report-page"' in page
    assert 'Check: a comparison against a calibrated gauge' in page
    assert '<strong>Passed</strong>: 3 of 3 points' in page
    # the sensitivity at the reference frequency with its expanded uncertainty
    assert '10.0388 mV/g at 100 Hz and 1 g, expanded uncertainty ±2.47 % (k = 2.0)' in page
    assert '10.04 mV/g as left, 10.12 mV/g as found, by operator' in page
    assert '<tr><th>Next due</th><td>2027-12-15</td></tr>' in page
    assert 'Not stated by this record' not in page
    # each point's result in words with the shape beside it
    assert '<span class="mark" aria-hidden="true">✓</span> Pass' in page
    assert '<span class="mark" aria-hidden="true">◐</span> Pass (in guard band)' in page
    assert '100 (reference)' in page and '+1.20' in page and '6.28' in page
    # the figure: deviation with the tolerance band, and phase, on a log axis
    assert '<svg class="figure"' in page and '>tolerance</text>' in page
    assert 'Deviation (%)' in page and 'Phase (°)' in page and 'logarithmic' in page
    assert '20 Hz: Pass (in guard band)' in page
    # linearity, the channel match, the mounting, the budget and the method
    assert 'largest deviation from it 0.100 %' in page
    assert '2026-12-15_station' in page and 'gain ratio 1.004' in page
    assert 'beside the reference on the shaker’s table' in page and '2 N·m' in page
    assert 'repeatability over 3 mounts' in page and 'U = 2.473 %' in page
    assert 'ISO 16063-21' in page and 'The cables were swapped' in page
    assert 'Not an accredited certificate.' in page
    # nothing is told by colour: no hue names a result ("accredited" holds
    # the letters of one, so whole words are looked for)
    for hue in (r'\bred\b', r'\bgreen\b', '#c00', '#0a0'):
        assert not re.search(hue, page.lower()), hue


def test_a_calibration_and_a_failing_record_say_so():
    page = sr.certificate_html(_calibration())
    assert '<h1>Accelerometer Calibration Certificate</h1>' in page
    assert 'Calibration: a comparison against a reference standard' in page
    assert 'Not an accredited certificate.' not in page
    page = sr.certificate_html(_failing())
    assert '<strong>Did not pass</strong>: 2 of 3 points' in page
    assert '✗</span> Fail' in page
    record = copy.deepcopy(GOLDEN)
    record.pop('acceptance')
    page = sr.certificate_html(record)
    assert 'No sensitivity was accepted from this comparison' in page


def test_a_record_without_a_due_date_says_it_states_none():
    record = _undated()
    assert _valid(record) == []
    assert sr.due_on(record) is None and sr.due_on(GOLDEN) == '2027-12-15'
    page = sr.certificate_html(record)
    assert '<tr><th>Next due</th><td>Not stated by this record</td></tr>' in page
    assert sr.report_words(record).endswith('10.04 mV/g accepted, no due date stated by '
                                            'the record')


def test_a_working_gauge_with_one_response_point_and_no_swap_is_drawn():
    record = copy.deepcopy(GOLDEN)
    record['reference'].update(reference_class='working',
                               source_record='2026-11-20_sensor_R-0417')
    record['reference']['sensitivity'][0]['uncertainty'] = {
        'pct': 1.0, 'distribution': {'kind': 'normal', 'k': 2.0}}
    record['sensor']['teds'] = {'manufacturer': 'Generic', 'serial': 'T-2291'}
    record['mounting'] = {'arrangement': 'stacked_on_reference', 'relative_motion_pct': 0,
                          'relative_motion_statement': 'on the reference’s top face'}
    record.pop('channel_swap')
    record.pop('acceptance')
    response = record['results']['response'][:1]
    response[0]['phase_deg'] = 1.1
    record['results']['response'] = response
    record['results']['reference_point']['phase_deg'] = -0.2
    record['results'].pop('linearity')
    assert _valid(record) == []
    page = sr.certificate_html(record)
    assert 'Check: a comparison against a working gauge' in page
    assert '2026-11-20_sensor_R-0417' in page and 'normal, expanded at k = 2.0' in page
    assert 'TEDS as read' in page and 'stacked on the reference’s top face' in page
    assert 'Phase: of the sensor against the motion.' in page
    assert 'The cables were swapped' not in page and '<h2>Linearity</h2>' not in page
    assert '<strong>Passed</strong>: 2 of 2 points' in page
    assert 'Not stated: no sensitivity was accepted' in page
    assert sr.report_words(record).endswith('no sensitivity accepted, no due date stated by '
                                            'the record')


def _bad(change):
    record = copy.deepcopy(GOLDEN)
    change(record)
    return record


@pytest.mark.parametrize('change, words', [
    (lambda r: r.update(format='hertzforge-calibration/1'), 'format'),
    (lambda r: r.pop('results'), 'has no results'),
    (lambda r: r.update(kind='verification'), 'neither a calibration nor a check'),
    (lambda r: r.update(kind='calibration'), 'is a check'),
    (lambda r: r['reference'].update(reference_class='reference_standard'), 'is a calibration'),
    (lambda r: r['reference'].update(reference_class='working'), 'source_record'),
    (lambda r: r['reference'].update(source_record='2026-11-20_sensor_R-0417'), 'source_record'),
    (lambda r: r['reference'].update(sensitivity=[]), 'no sensitivity'),
    (lambda r: r['mounting'].update(arrangement='glued'), 'mounting'),
    (lambda r: r['results']['reference_point']['result'].update(verdict='ok'), "'ok'"),
    (lambda r: r['results']['reference_point'].update(sensitivity_mv_per_g=0), 'above zero'),
    (lambda r: r['results']['response'][0].pop('deviation_pct'), 'has no deviation_pct'),
    (lambda r: (r.pop('station_record'), r.pop('channel_swap')), 'neither the station'),
    (lambda r: r.update(record_id='../escape'), 'plain name'),
    (lambda r: r.update(date='12/15/2026'), 'YYYY-MM-DD'),
    (lambda r: r['acceptance'].update(due_on='12/15/2027'), 'due date .* not written'),
    (lambda r: r['acceptance'].update(due_on=20271215), 'due date .* not written'),
    (lambda r: r['sensor'].update(serial=''), 'serial'),
    (lambda r: r['reference'].update(reference_class='gauge'), 'class is not one of'),
    (lambda r: r['results'].update(response={}), 'not a list of points'),
    (lambda r: r['results']['response'][0]['result'].pop('terms'), 'result has no terms'),
    (lambda r: r['results']['response'][0]['result'].update(expanded_pct=-1),
     'expanded uncertainty'),
    (lambda r: r['results']['response'][0].update(ratio_phase_deg='x'), 'ratio_phase_deg'),
])
def test_a_malformed_record_is_refused_by_name_as_the_schema_refuses_it(change, words):
    record = _bad(change)
    assert _valid(record), 'the schema accepts the change, so it is no falsification'
    with pytest.raises(sr.SensorRecordError, match=words.replace('(', r'\(')):
        sr.check(record)


@pytest.mark.parametrize('due, words', [
    ('2026-12-15', 'not after its date'),
    ('2026-12-14', 'not after its date'),
    ('2027-13-40', 'not a day of the calendar'),
])
def test_a_due_date_the_schema_takes_but_a_reader_cannot_is_refused(due, words):
    record = _bad(lambda r: r['acceptance'].update(due_on=due))
    assert _valid(record) == [], 'the schema refuses it, so the reader is not what refuses it'
    with pytest.raises(sr.SensorRecordError, match=words):
        sr.check(record)
    # the day after the record's date is the first it may be due
    sr.check(_bad(lambda r: r['acceptance'].update(due_on='2026-12-16')))


def test_a_file_that_is_not_a_record_is_refused(tmp_path):
    bad = tmp_path / 'bad.json'
    bad.write_text('{not json', encoding='utf-8')
    with pytest.raises(sr.SensorRecordError, match='is not JSON'):
        sr.read(bad)
    with pytest.raises(sr.SensorRecordError, match='not an object'):
        sr.check([GOLDEN])


def test_the_command_tells_the_records_apart_and_says_why_not(tmp_path, capsys):
    out = tmp_path / 'sensor.html'
    assert main(['certificate', str(GOLDEN_PATH), '-o', str(out)]) == 0
    assert out.read_text(encoding='utf-8') == sr.certificate_html(GOLDEN)
    # the station's record still draws as the station's certificate
    station = ROOT / 'schema' / 'golden' / 'calibration_record.json'
    assert main(['certificate', str(station), '-o', str(tmp_path / 'station.html')]) == 0
    assert 'Station Calibration Certificate' in (tmp_path / 'station.html').read_text('utf-8')
    bad = tmp_path / 'bad.json'
    bad.write_text(json.dumps(_bad(lambda r: r.update(kind='calibration'))), encoding='utf-8')
    capsys.readouterr()
    assert main(['certificate', str(bad), '-o', str(out)]) == 1
    said = capsys.readouterr().out
    assert said.startswith('hertzforge certificate:') and 'is a check' in said


def _chrome():
    from hertzforge.record import RecordError, find_chrome

    try:
        return find_chrome()
    except RecordError:
        return None


@pytest.mark.skipif(_chrome() is None, reason='needs Chrome')
def test_the_sensor_certificate_prints_to_a_pdf(tmp_path):
    out = station_record.write_certificate(GOLDEN_PATH, tmp_path / 'sensor.pdf')
    assert out.read_bytes().startswith(b'%PDF')


# ---- the report -----------------------------------------------------------

def _store(root: Path, record, simulated=False):
    folder = sr.records_folder(root) / ('simulated' if simulated else '')
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{record["record_id"]}.json'
    path.write_text(json.dumps(record), encoding='utf-8')
    return path


def _table(serials):
    n = len(serials)
    return ChannelTable({'channel': list(range(1, n + 1)), 'node': [str(k) for k in range(n)],
                         'direction': ['Z+'] * n, 'unit': ['g'] * n, 'control': [True] * n,
                         'serial_number': serials, 'expiration': ['2027-01-01'] * n})


def _built(n):
    return {'kind': 'table', 'headers': ['Channel', 'Expiration'],
            'rows': [[str(k + 1), '2027-01-01'] for k in range(n)]}


def test_the_report_names_a_bound_serials_sensor_record(tmp_path, monkeypatch):
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path))
    _store(tmp_path, GOLDEN)
    table = _table(['T-2291', 'X-1'])
    block = {'kind': 'table', 'source': 'Channels', rc.START: '2026-12-16'}
    _shown, under = rc.apply(_built(2), block, {'Channels': table})
    line = ('- Sensor calibration for channel 1, serial T-2291: check record '
            '2026-12-15_sensor_T-2291, dated 2026-12-15, passed, 10.04 mV/g accepted, '
            'due 2027-12-15, in date for the test.')
    assert line in under['text']
    # beside the expiration check, which still judges every channel
    assert 'in date' in under['text']
    # a serial with no record adds no line
    assert 'X-1' not in under['text']
    # without a test date the sensors' lines are still given
    _shown, under = rc.apply(_built(2), {'kind': 'table', 'source': 'Channels'},
                             {'Channels': table})
    assert 'serial T-2291: check record' in under['text']
    assert '10.04 mV/g accepted, due 2027-12-15, not judged: no test date.' in under['text']


@pytest.mark.parametrize('start, end, words', [
    # in date through the due date, as the channel table's Expiration is
    ('2027-12-15', None, 'due 2027-12-15, in date for the test.'),
    ('2027-12-16', None, 'due 2027-12-15, expired 1 day before the test.'),
    ('2028-01-14', None, 'due 2027-12-15, expired 30 days before the test.'),
    ('2027-12-14', '2027-12-17', 'due 2027-12-15, lapses during the test.'),
    ('2027-12-10', '2027-12-15', 'due 2027-12-15, in date for the test.'),
])
def test_the_report_judges_the_due_date_against_the_test_dates(tmp_path, monkeypatch,
                                                              start, end, words):
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path))
    _store(tmp_path, GOLDEN)
    block = {'kind': 'table', 'source': 'Channels', rc.START: start}
    if end:
        block[rc.END] = end
    _shown, under = rc.apply(_built(1), block, {'Channels': _table(['T-2291'])})
    line = next(x for x in under['text'].splitlines() if 'serial T-2291' in x)
    assert line.endswith('10.04 mV/g accepted, ' + words), line


def test_the_report_says_a_record_without_a_due_date_states_none(tmp_path, monkeypatch):
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path))
    _store(tmp_path, _undated())
    block = {'kind': 'table', 'source': 'Channels', rc.START: '2026-12-16'}
    _shown, under = rc.apply(_built(1), block, {'Channels': _table(['T-2291'])})
    assert ('10.04 mV/g accepted, no due date stated by the record.' in under['text'])
    assert 'due 2027' not in under['text']


def test_a_newer_calibration_is_named_and_a_simulated_record_is_labelled(tmp_path):
    _store(tmp_path, GOLDEN)
    _store(tmp_path, _calibration(), simulated=True)
    found = sr.find(tmp_path)
    # a record made on the hardware stands before a newer simulated one
    assert [r['record_id'] for r, _sim in found['T-2291']] == [
        '2026-12-15_sensor_T-2291', '2026-12-16_sensor_T-2291']
    only_sim = tmp_path / 'only_sim'
    _store(only_sim, _calibration(), simulated=True)
    lines = rc.sensor_lines(_table(['T-2291']), {}, root=str(only_sim))
    assert lines == [('Sensor calibration for channel 1, serial T-2291: calibration record '
                     '2026-12-16_sensor_T-2291 (on the simulator), dated 2026-12-16, passed, '
                     '10.04 mV/g accepted, due 2027-12-15, not judged: no test date.')]


def test_a_record_a_run_cites_is_found_and_an_unreadable_one_states_nothing(tmp_path):
    elsewhere = _store(tmp_path / 'elsewhere', _calibration())
    run = RunRecord({'schema': 'hertzforge-run/1', 'test': 'calibrate_sensor',
                     'source': 'HARDWARE',
                     'sensor_record': {'record_id': '2026-12-16_sensor_T-2291',
                                       'path': str(elsewhere), 'sha256': 'ab' * 32}},
                    {'rows': []}, {})
    empty = tmp_path / 'empty_root'
    lines = rc.sensor_lines(_table(['T-2291']), {'Run': run}, root=str(empty))
    assert lines and 'calibration record 2026-12-16_sensor_T-2291, dated' in lines[0]
    (empty / 'calibration' / 'sensors').mkdir(parents=True)
    (empty / 'calibration' / 'sensors' / 'broken.json').write_text('{', encoding='utf-8')
    assert rc.sensor_lines(_table(['T-2291']), {}, root=str(empty)) == []
    # a table with no serials reads no folder and adds nothing
    assert rc.sensor_lines(_table(['', '']), {'Run': run}, root=str(empty)) == []
