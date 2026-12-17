"""A run's station calibration (`run.json` `station.calibration`) as the run
record reads it: what the station stated is given back as it was, and a run
whose manifest states nothing is reported as unjudged, never in calibration."""

from __future__ import annotations

from hertzforge.core.run_record import RunRecord

STAMP = {'state': 'expired', 'record_id': 'cal-1', 'due_on': '2027-12-15',
         'days_to_due': -3, 'matched_by': 'serial',
         'words': 'Calibration expired 2027-12-15', 'sha256': 'ab' * 32,
         'enforce': 'warn', 'corrections_applied': True,
         'corrections': [{'channel': {'device_id': 'Mod1', 'channel': 'ai0',
                                      'direction': 'input'},
                          'range_v': 5.0, 'coupling': 'dc', 'gain': 1.0004,
                          'offset_v': 0.0005}]}


def _run(station: object) -> RunRecord:
    manifest = {'schema': 'hertzforge-run/1', 'test': 'random', 'source': 'HARDWARE'}
    if station is not None:
        manifest['station'] = station
    return RunRecord(manifest, {'rows': []}, {})


def test_the_station_calibration_is_read_as_the_station_stated_it():
    cal = _run({'kind': 'ni', 'calibration': STAMP}).station_calibration
    assert cal == STAMP
    assert cal['state'] == 'expired'


def test_a_run_that_states_no_calibration_is_unjudged():
    assert _run({'kind': 'sim'}).station_calibration is None
    assert _run(None).station_calibration is None
    assert _run({'kind': 'ni', 'calibration': 'current'}).station_calibration is None
