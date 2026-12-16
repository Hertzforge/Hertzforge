"""The station instrument list's reference meter entries against the schema.

The control service's reader (crates/sds-instruments, `list::parse`) is the
authority; these cases mirror its tests in `crates/sds-instruments/tests/meter.rs`
so the schema accepts what it accepts and refuses what it refuses."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = json.loads((ROOT / 'schema' / 'protocol.schema.json').read_text(encoding='utf-8'))

SCPI_METER = {
    'name': 'meter', 'driver': 'scpi_meter', 'timeout_s': 1,
    'transport': {'usb': '1234:5678'},
    'before': ['*CLS'],
    'functions': {
        'dc_voltage': {
            'setup': ['CONF:VOLT:DC', 'VOLT:DC:RANG {range}', 'VOLT:DC:NPLC {nplc}'],
            'autorange': ['VOLT:DC:RANG:AUTO 1'],
            'read': 'READ?',
        },
    },
    'reference': {'calibrated_on': '2026-03-01', 'due_on': '2027-03-01',
                  'certificate': 'C-0001', 'spec': 'meter.json'},
}


def _valid(entry: dict) -> bool:
    schema = {'$schema': PROTOCOL.get('$schema'), '$defs': PROTOCOL['$defs'],
              '$ref': '#/$defs/instrumentList'}
    v = jsonschema.Draft202012Validator(schema)
    return v.is_valid({'format': 'hertzforge-instruments/1', 'instruments': [entry]})


def _with(path: list[str], value) -> dict:
    e = copy.deepcopy(SCPI_METER)
    at = e
    for k in path[:-1]:
        at = at[k]
    at[path[-1]] = value
    return e


@pytest.mark.parametrize('entry', [
    SCPI_METER,
    {'name': 'm', 'driver': 'simulated_meter', 'gain': 1.001, 'noise': 1e-6},
    {'name': 'm', 'driver': 'manual_meter',
     'reference': {'calibrated_on': '2026-03-01', 'due_on': '2027-03-01'}},
])
def test_a_good_meter_entry_is_valid(entry):
    assert _valid(entry)


@pytest.mark.parametrize('entry', [
    _with(['functions', 'resistance'], {'read': 'READ?'}),
    _with(['functions', 'dc_voltage', 'setup'], ['CONF:VOLT:DC;*RST']),
    _with(['functions', 'dc_voltage'], {'setup': ['CONF:VOLT:DC']}),
    _with(['functions'], {}),
    _with(['reference'], {'calibrated_on': '2026-03-01'}),
    _with(['reference'], {'calibrated_on': '2026-03-01', 'due_on': '2027-03-01', 'by': 'x'}),
    {'name': 'm', 'driver': 'simulated_meter', 'gain': 0},
    {'name': 'm', 'driver': 'simulated_meter', 'noise': -1},
    {'name': 'm', 'driver': 'manual_meter', 'transport': {'usb': '1:2'}},
])
def test_a_bad_meter_entry_is_refused(entry):
    assert not _valid(entry)
