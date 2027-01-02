"""The calibration record's file form against its schema.

`schema/golden/calibration_record.json` is what the control side writes (the
crate hertzforge-calibration pins it byte for byte); this checks that the
schema the analysis side reads records by accepts it, refuses what the writer
refuses, and accepts the specification files that ship."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / 'schema' / 'calibration.schema.json').read_text(encoding='utf-8'))
GOLDEN = json.loads((ROOT / 'schema' / 'golden' / 'calibration_record.json')
                    .read_text(encoding='utf-8'))
SPECS = sorted((ROOT / 'crates' / 'hertzforge-calibration' / 'specs').glob('*.json'))


def _validator(definition: str | None = None) -> jsonschema.Draft202012Validator:
    schema = SCHEMA if definition is None else {
        '$schema': SCHEMA['$schema'], '$defs': SCHEMA['$defs'],
        '$ref': f'#/$defs/{definition}'}
    return jsonschema.Draft202012Validator(schema)


def test_the_golden_record_is_valid():
    errors = [e.message for e in _validator().iter_errors(GOLDEN)]
    assert errors == []


def test_the_golden_record_holds_a_point_and_a_correction():
    # A schema that accepted an empty record would pass the test above.
    assert len(GOLDEN['points']) == 1
    assert GOLDEN['points'][0]['as_left']['verdict'] == 'pass'
    assert GOLDEN['corrections'][0]['correction']['gain'] > 0


@pytest.mark.parametrize('change, field', [
    (lambda r: r.update(surprise=1), 'surprise'),
    (lambda r: r.update(date='12/15/2026'), 'date'),
    (lambda r: r.update(kind='adjustment'), 'kind'),
    (lambda r: r['points'][0]['as_found'].update(verdict='ok'), 'verdict'),
    (lambda r: r['corrections'][0]['correction'].update(gain=0), 'gain'),
    (lambda r: r['station'].update(devices=[]), 'devices'),
    (lambda r: r.update(record_id='../escape'), 'record_id'),
])
def test_what_the_writer_refuses_the_schema_refuses(change, field):
    record = copy.deepcopy(GOLDEN)
    change(record)
    errors = list(_validator().iter_errors(record))
    assert errors, f'a record with a bad {field} was accepted'


def test_a_correction_may_keep_its_rate_and_how_its_gain_moves():
    record = copy.deepcopy(GOLDEN)
    record['station']['rate_hz'] = 46875
    record['corrections'][0].update(rate_hz=46875, gain_per_hz=-2.42e-7)
    _validator().validate(record)
    record['corrections'][0]['rate_hz'] = 0
    assert not _validator().is_valid(record)


@pytest.mark.parametrize('path', SPECS, ids=lambda p: p.name)
def test_the_specifications_that_ship_are_valid(path):
    assert SPECS, 'no specification files found'
    spec = json.loads(path.read_text(encoding='utf-8'))
    errors = [e.message for e in _validator('spec').iter_errors(spec)]
    assert errors == []
