"""The sensor library entry's file form against its schema.

`schema/golden/sensor_library_entry.json` is what the control side writes (the
crate hertzforge-calibration pins it byte for byte). The analysis side does not
read the library; this checks that the schema published for it accepts what the
writer writes and refuses what the writer refuses, and that the sensor record's
schema takes the due date an acceptance can carry."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / 'schema' / 'sensor-library.schema.json').read_text(encoding='utf-8'))
GOLDEN = json.loads((ROOT / 'schema' / 'golden' / 'sensor_library_entry.json')
                    .read_text(encoding='utf-8'))
RECORD_SCHEMA = json.loads((ROOT / 'schema' / 'sensor-calibration.schema.json')
                           .read_text(encoding='utf-8'))
RECORD = json.loads((ROOT / 'schema' / 'golden' / 'sensor_calibration_record.json')
                    .read_text(encoding='utf-8'))


def _errors(schema: dict, value: dict) -> list[str]:
    return [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(value)]


def test_the_golden_entry_is_valid():
    assert _errors(SCHEMA, GOLDEN) == []


def test_the_golden_entry_holds_a_value_and_its_history():
    # A schema that accepted an empty entry would pass the test above.
    assert GOLDEN['version'] == len(GOLDEN['history']) + 1 == 2
    assert GOLDEN['current']['record_id'] != GOLDEN['history'][0]['record_id']
    assert GOLDEN['current']['due_on'] > GOLDEN['current']['calibrated_on']


@pytest.mark.parametrize('change, field', [
    (lambda e: e.update(surprise=1), 'surprise'),
    (lambda e: e.update(format='hertzforge-sensor-library/2'), 'format'),
    (lambda e: e.update(serial=' '), 'serial'),
    (lambda e: e.update(version=0), 'version'),
    (lambda e: e.update(interface='charge'), 'interface'),
    (lambda e: e.pop('current'), 'current'),
    (lambda e: e['current'].update(sensitivity_mv_per_g=0), 'sensitivity'),
    (lambda e: e['current'].update(record_sha256='abc'), 'sha256'),
    (lambda e: e['current'].update(record_id='../escape'), 'record_id'),
    (lambda e: e['current'].update(due_on='12/15/2027'), 'due_on'),
    (lambda e: e['history'][0].update(kind='verification'), 'kind'),
])
def test_what_the_writer_refuses_the_schema_refuses(change, field):
    entry = copy.deepcopy(GOLDEN)
    change(entry)
    assert _errors(SCHEMA, entry), f'an entry with a bad {field} was accepted'


def test_a_record_acceptance_may_carry_a_due_date():
    record = copy.deepcopy(RECORD)
    record['acceptance']['due_on'] = '2027-12-15'
    assert _errors(RECORD_SCHEMA, record) == []
    record['acceptance']['due_on'] = 'next year'
    assert _errors(RECORD_SCHEMA, record)
