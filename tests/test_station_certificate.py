"""A station's calibration record drawn as a certificate
(`core.station_record`), and a run's station calibration in a report.

The certificate shows what the record holds: each point as found and as
left with its result in words and a shape (never by colour alone), the
acknowledgment, the reference, the corrections and the record's own
statements, and whether the record passed by its own rule. A record of
another form, or missing a member, is refused by name. In a report, a run
that states its station's calibration adds a line under the channel
table's calibration paragraph; a run that states none adds nothing and is
never read as in calibration."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from hertzforge.__main__ import main
from hertzforge.core import station_record as sr
from hertzforge.core.channel_table import ChannelTable
from hertzforge.core.run_record import RunRecord
from hertzforge.report import calibration as rc
from hertzforge.report import run_records as rr

ROOT = Path(__file__).resolve().parents[1]
GOLDEN_PATH = ROOT / 'schema' / 'golden' / 'calibration_record.json'
GOLDEN = json.loads(GOLDEN_PATH.read_text(encoding='utf-8'))

STAMP = {'state': 'current', 'record_id': 'CAL-20261215-120000', 'due_on': '2027-12-15',
         'words': 'In calibration until 2027-12-15', 'sha256': 'ab' * 32,
         'corrections_applied': True,
         'corrections': [{'channel': {'device_id': 'Mod1', 'channel': 'ai0',
                                      'direction': 'input'},
                          'range_v': 5.0, 'coupling': 'dc', 'gain': 1.0004, 'offset_v': 0.0005}]}


def _failing():
    record = copy.deepcopy(GOLDEN)
    record['points'][0]['as_left']['verdict'] = 'fail'
    record['points'][0]['as_left']['error'] = 0.0071
    return record


def test_the_golden_record_reads_and_passes_by_its_own_rule():
    record = sr.read(GOLDEN_PATH)
    assert record['record_id'] == '2026-12-15_station'
    assert sr.passed(record)
    assert sr.standing(record['points'][0]) == 'pass'
    assert not sr.passed(_failing())
    # an indication stands as a pass; a fail in the guard band does not
    record = copy.deepcopy(GOLDEN)
    record['points'][0]['as_left']['verdict'] = 'indication'
    assert sr.passed(record)
    record['points'][0]['as_left']['verdict'] = 'conditional_fail'
    assert not sr.passed(record)


def test_the_standing_result_is_as_found_where_nothing_was_measured_again():
    point = copy.deepcopy(GOLDEN['points'][0])
    point.pop('as_left')
    point['as_found']['verdict'] = 'conditional_pass'
    assert sr.standing(point) == 'conditional_pass'


def test_the_certificate_shows_the_record_in_words_and_shapes():
    page = sr.certificate_html(GOLDEN)
    assert '<h1>Station Calibration Certificate</h1>' in page
    assert 'data-testid="report-page"' in page
    assert '<strong>Passed</strong>: 1 of 1 points' in page
    assert '2026-12-15_station' in page and '2027-12-15' in page
    # the point: its channel, nominal, tolerance, error, and its result
    # in words with the shape beside it
    assert 'in1/ai0' in page and '4.000000 V' in page and '±4.824 mV' in page
    assert '+2.100 mV' in page and '+0.013 mV' in page
    assert '<span class="mark" aria-hidden="true">✓</span> Pass' in page
    # the acknowledgment, the reference, the correction and the statement
    assert 'The drive outputs are disconnected from the amplifier.' in page
    assert 'EXAMPLE,METER,0001,1.0' in page and 'C-1' in page
    assert '1.000500' in page and '+0.100 mV' in page
    assert 'Traceable through the reference instrument named.' in page
    # nothing is told by colour: no hue names a result
    for hue in ('red', 'green', '#c00', '#0a0'):
        assert hue not in page.lower()


def test_a_failing_record_and_a_verification_say_so():
    page = sr.certificate_html(_failing())
    assert '<strong>Did not pass</strong>: 0 of 1 points' in page
    assert '✗</span> Fail' in page
    record = copy.deepcopy(GOLDEN)
    record['kind'] = 'verification'
    record.pop('corrections')
    page = sr.certificate_html(record)
    assert '<h1>Station Verification Record</h1>' in page
    assert 'None: the station’s corrections were not changed.' in page


def test_a_record_of_another_form_or_missing_a_member_is_refused_by_name(tmp_path):
    with pytest.raises(sr.StationRecordError, match='format'):
        sr.check({**GOLDEN, 'format': 'hertzforge-run/1'})
    with pytest.raises(sr.StationRecordError, match='has no points, interval_days'):
        sr.check({k: v for k, v in GOLDEN.items() if k not in ('points', 'interval_days')})
    with pytest.raises(sr.StationRecordError, match='neither'):
        sr.check({**GOLDEN, 'kind': 'audit'})
    bad = tmp_path / 'bad.json'
    bad.write_text('{not json', encoding='utf-8')
    with pytest.raises(sr.StationRecordError, match='is not JSON'):
        sr.read(bad)


def test_the_command_writes_the_page_or_says_why_not(tmp_path, capsys):
    out = tmp_path / 'cert.html'
    assert main(['certificate', str(GOLDEN_PATH), '-o', str(out)]) == 0
    assert out.read_text(encoding='utf-8') == sr.certificate_html(GOLDEN)
    assert main(['certificate', str(tmp_path / 'none.json'), '-o', str(out)]) == 1
    assert 'hertzforge certificate:' in capsys.readouterr().out


def test_a_runs_station_calibration_in_words():
    assert sr.run_words(None).startswith('not judged')
    assert sr.run_words(STAMP) == ('In calibration until 2027-12-15, record '
                                   'CAL-20261215-120000, 1 correction applied')
    expired = {'state': 'expired', 'record_id': 'cal-1', 'due_on': '2026-01-01',
               'corrections_applied': False}
    assert sr.run_words(expired) == ('calibration expired, record cal-1, due 2026-01-01, '
                                     'corrections not applied')


def _run(station):
    manifest = {'schema': 'hertzforge-run/1', 'test': 'random', 'source': 'HARDWARE'}
    if station is not None:
        manifest['station'] = station
    return RunRecord(manifest, {'rows': []}, {})


def test_the_report_names_the_station_calibration_beside_the_sensors():
    table = ChannelTable({'channel': [1, 2], 'node': ['1', '2'], 'direction': ['Z+', 'Z+'],
                          'unit': ['g', 'g'], 'control': [True, False],
                          'expiration': ['2027-01-01', '2027-01-01']})
    block = {'kind': 'table', 'source': 'Channels', rc.START: '2026-12-16'}

    def built():
        return {'kind': 'table', 'headers': ['Channel', 'Expiration'],
                'rows': [['1', '2027-01-01'], ['2', '2027-01-01']]}

    objects = {'Channels': table, 'Run A': _run({'kind': 'ni', 'calibration': STAMP}),
               'Run B': _run({'kind': 'sim'})}
    _table, under = rc.apply(built(), block, objects)
    assert ('- Station calibration for Run A: In calibration until 2027-12-15, record '
            'CAL-20261215-120000, 1 correction applied.') in under['text']
    # the simulator's run states nothing and adds nothing
    assert 'Run B' not in under['text']
    # without a test date the station's line is still given
    _table, under = rc.apply(built(), {'kind': 'table', 'source': 'Channels'}, objects)
    assert 'Station calibration for Run A' in under['text']
    # with no run stating one, the paragraph is as it was
    _table, under = rc.apply(built(), block, {'Channels': table, 'Run B': _run({'kind': 'sim'})})
    assert 'Station calibration' not in under['text']
    # and a template's text can name it
    assert rr.field_value(objects['Run A'], 'station_calibration') == sr.run_words(STAMP)
    assert rr.field_value(objects['Run B'], 'station_calibration').startswith('not judged')


def _chrome():
    from hertzforge.record import RecordError, find_chrome

    try:
        return find_chrome()
    except RecordError:
        return None


@pytest.mark.skipif(_chrome() is None, reason='needs Chrome')
def test_the_certificate_prints_to_a_pdf(tmp_path):
    out = sr.write_certificate(GOLDEN_PATH, tmp_path / 'cert.pdf')
    assert out.read_bytes().startswith(b'%PDF')
