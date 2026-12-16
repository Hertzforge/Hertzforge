"""The sensor calibration record's file form against its schema.

`schema/golden/sensor_calibration_record.json` is what the control side writes
(the crate hertzforge-calibration pins it byte for byte); this checks that the
schema the analysis side reads records by accepts it, refuses what the writer
refuses, and accepts the sensor specification files that ship."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / 'schema' / 'sensor-calibration.schema.json')
                    .read_text(encoding='utf-8'))
GOLDEN = json.loads((ROOT / 'schema' / 'golden' / 'sensor_calibration_record.json')
                    .read_text(encoding='utf-8'))
SPECS = sorted((ROOT / 'crates' / 'hertzforge-calibration' / 'specs' / 'sensors').glob('*.json'))


def _validator(definition: str | None = None) -> jsonschema.Draft202012Validator:
    schema = SCHEMA if definition is None else {
        '$schema': SCHEMA['$schema'], '$defs': SCHEMA['$defs'],
        '$ref': f'#/$defs/{definition}'}
    return jsonschema.Draft202012Validator(schema)


def test_the_golden_record_is_valid():
    errors = [e.message for e in _validator().iter_errors(GOLDEN)]
    assert errors == []


def test_the_golden_record_holds_a_whole_comparison():
    # A schema that accepted an empty record would pass the test above.
    results = GOLDEN['results']
    assert GOLDEN['kind'] == 'check'
    assert GOLDEN['reference']['reference_class'] == 'calibrated_gauge'
    assert results['reference_point']['result']['verdict'] == 'pass'
    assert len(results['response']) == 2
    assert len(results['reference_point']['result']['terms']) == 7
    assert len(results['linearity']['levels']) == 3
    assert GOLDEN['acceptance']['as_left_mv_per_g'] > 0


@pytest.mark.parametrize('change, field', [
    (lambda r: r.update(surprise=1), 'surprise'),
    (lambda r: r.update(date='12/15/2026'), 'date'),
    (lambda r: r.update(kind='verification'), 'kind'),
    (lambda r: r.update(kind='calibration'), 'kind against a calibrated gauge'),
    (lambda r: r['reference'].update(reference_class='reference_standard'),
     'reference class against a check'),
    (lambda r: r['reference'].update(reference_class='working'), 'working with no source'),
    (lambda r: r['reference'].update(source_record='2026-11-20_sensor_R-0417'),
     'source for a gauge with a card'),
    (lambda r: r['reference'].update(sensitivity=[]), 'sensitivity'),
    (lambda r: r['reference']['uncertainty'].update(pct=0), 'uncertainty'),
    (lambda r: r['mounting'].update(arrangement='glued'), 'arrangement'),
    (lambda r: r['sensor'].update(interface='charge'), 'interface'),
    (lambda r: r['results']['reference_point']['result'].update(verdict='ok'), 'verdict'),
    (lambda r: r['results']['reference_point'].update(sensitivity_mv_per_g=0), 'sensitivity'),
    (lambda r: r['station_record'].update(sha256='abc'), 'sha256'),
    (lambda r: (r.pop('station_record'), r.pop('channel_swap')), 'station and swap'),
    (lambda r: r.update(record_id='../escape'), 'record_id'),
])
def test_what_the_writer_refuses_the_schema_refuses(change, field):
    record = copy.deepcopy(GOLDEN)
    change(record)
    errors = list(_validator().iter_errors(record))
    assert errors, f'a record with a bad {field} was accepted'


def test_a_reference_standard_comparison_is_a_calibration():
    record = copy.deepcopy(GOLDEN)
    record['reference']['reference_class'] = 'reference_standard'
    record['kind'] = 'calibration'
    assert [e.message for e in _validator().iter_errors(record)] == []


def test_either_the_station_record_or_the_swap_is_enough():
    for key in ('station_record', 'channel_swap'):
        record = copy.deepcopy(GOLDEN)
        record.pop(key)
        assert [e.message for e in _validator().iter_errors(record)] == []


@pytest.mark.parametrize('path', SPECS, ids=lambda p: p.name)
def test_the_sensor_specifications_that_ship_are_valid(path):
    spec = json.loads(path.read_text(encoding='utf-8'))
    errors = [e.message for e in _validator('sensor_spec').iter_errors(spec)]
    assert errors == []


def test_sensor_specifications_ship():
    assert len(SPECS) == 2


def test_a_response_limit_gives_pct_or_db_not_both():
    spec = json.loads(SPECS[0].read_text(encoding='utf-8'))
    spec['response'][0]['db'] = 3
    spec['response'][0]['pct'] = 5
    assert list(_validator('sensor_spec').iter_errors(spec))
