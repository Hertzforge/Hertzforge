"""The MIMO TWR messages against the schema: every MIMO TWR golden validates as a
message and as its own payload, the binary ones decode to their expected JSON, the
play rows of the golden run folder follow the schema, and the schema refuses what the
contract says is wrong (PROTOCOL.md, "MIMO TWR")."""

from __future__ import annotations

import copy
import json

import jsonschema
import pytest

from hertzforge.service import frames

from .conftest import GOLDEN

#: text golden -> (path to its payload, the schema definition the payload follows)
TEXT = {
    'request_mimo_twr_configure': ('params', 'mimoTwrConfigureParams'),
    'event_mimo_twr_state': ('data', 'mimoTwrState'),
    'request_mimo_twr_subscribe': ('params', 'mimoTwrSubscribeParams'),
    'response_mimo_twr_subscribe': ('result', 'mimoTwrSubscribeResult'),
    'request_mimo_twr_level': ('params', 'mimoTwrLevelParams'),
    'response_mimo_twr_level': ('result', 'mimoTwrLevelResult'),
    'response_error_mimo_twr_level_not_available': ('error', None),
}

#: binary golden -> (path to its payload, the schema definition the payload follows)
BINARY = {
    'event_mimo_twr_live': ('data', 'mimoTwrLive'),
    'event_mimo_twr_data': ('data', 'mimoTwrData'),
}


def test_every_mimo_twr_golden_is_checked_here():
    # The Rust, TypeScript and Python suites read the same files in schema/golden/.
    names = {p.name.split('.')[0] for p in GOLDEN.iterdir()
             if '_mimo_twr_' in p.name and not p.name.endswith('.expected.json')}
    assert names == set(TEXT) | set(BINARY), sorted(names ^ (set(TEXT) | set(BINARY)))


def _text(name):
    return json.loads((GOLDEN / f'{name}.json').read_text(encoding='utf-8'))


def _wire(name):
    wire, _arrays = frames.to_wire(frames.decode((GOLDEN / f'{name}.bin').read_bytes()))
    return wire


def _at(message, path):
    for key in path.split('.'):
        message = message[key]
    return message


@pytest.mark.parametrize('name', sorted(TEXT))
def test_mimo_twr_text_golden_validates(name, validate):
    message = _text(name)
    validate(message)
    path, definition = TEXT[name]
    if definition:
        validate(_at(message, path), definition)


@pytest.mark.parametrize('name', sorted(BINARY))
def test_mimo_twr_binary_golden_validates_and_decodes_to_its_expected_json(name, validate):
    wire = _wire(name)
    validate(wire)
    path, definition = BINARY[name]
    validate(_at(wire, path), definition)
    decoded = frames.decode((GOLDEN / f'{name}.bin').read_bytes())
    expected = json.loads((GOLDEN / f'{name}.expected.json').read_text(encoding='utf-8'))

    def same(a, b, where):
        if isinstance(b, dict) and set(b) == {'dtype', 'shape', 'values'}:
            assert list(a.shape) == b['shape'], where
            assert a.reshape(-1).tolist() == b['values'], where
        elif isinstance(b, dict):
            assert list(a) == list(b), where
            for k in b:
                same(a[k], b[k], f'{where}.{k}')
        elif isinstance(b, list):
            assert len(a) == len(b), where
            for i, (u, v) in enumerate(zip(a, b)):
                same(u, v, f'{where}[{i}]')
        else:
            assert a == b, where

    same(decoded, expected, name)


def test_the_golden_run_rows_follow_the_schema(validate):
    lines = (GOLDEN / 'runs' / 'mimo_twr' / 'results' / 'plays.jsonl').read_text().splitlines()
    assert lines
    for k, line in enumerate(lines):
        entry = json.loads(line)
        # The record's line wraps the row: the row counts plays from 0, as the wire does.
        assert entry['row']['index'] == k == entry['play'] - 1
        validate(entry['row'], 'mimoTwrPlayRow')


def test_a_plot_names_its_channel_by_table_id_and_the_state_its_armed_law(validate):
    params = _text('request_mimo_twr_subscribe')['params']
    bad = copy.deepcopy(params)
    bad['plots'][0]['channel'] = 2
    with pytest.raises(jsonschema.ValidationError):
        validate(bad, 'mimoTwrSubscribeParams')
    state = _text('event_mimo_twr_state')['data']
    assert state['law']['name'] == 'matrix' and state['law']['sha256'] is None
    bad = copy.deepcopy(state)
    del bad['misses']
    with pytest.raises(jsonschema.ValidationError):
        validate(bad, 'mimoTwrState')


def test_the_unconfigured_state_carries_every_member_empty(validate):
    # As the service sends it before a run is configured (view::state_json(None)).
    state = _text('event_mimo_twr_state')['data']
    empty = {k: None for k in state}
    empty.update(state='unconfigured', phase='idle', title='', clock='unknown', controls=0,
                 drives=0, limits=0, monitors=0, mode='auto', levels_db=[], alarm=False,
                 misses=0, plays={'done': 0, 'at_rung': 0, 'of_rung': 0, 'repeats': 0,
                                  'of_repeats': None})
    validate(empty, 'mimoTwrState')
    del empty['levels_db']
    with pytest.raises(jsonschema.ValidationError):
        validate(empty, 'mimoTwrState')


def test_the_level_params_take_one_rung_step_or_a_rung(validate):
    for ok in ({'delta_db': 1}, {'delta_db': -1}, {'rung': 0}):
        validate(ok, 'mimoTwrLevelParams')
    for bad in ({'delta_db': 2}, {'rung': -1}, {'delta_db': 1, 'rung': 1}, {}):
        with pytest.raises(jsonschema.ValidationError):
            validate(bad, 'mimoTwrLevelParams')


def test_the_drive_limits_are_bounded_as_the_engine_bounds_them(validate):
    # Each rise at most 120 dB, the first drive ratio at most 10 (the engine's MAX_RISE_DB and
    # MAX_FIRST_DRIVE_RATIO); the bounds themselves are taken.
    config = _text('request_mimo_twr_configure')['params']['config']
    for key, most in (('max_peak_rise_db', 120), ('max_line_rise_db', 120), ('first_drive_ratio', 10)):
        ok = copy.deepcopy(config)
        ok.setdefault('limits', {})[key] = most
        validate(ok, 'mimoTwrConfig')
        bad = copy.deepcopy(ok)
        bad['limits'][key] = most * 1.01
        with pytest.raises(jsonschema.ValidationError):
            validate(bad, 'mimoTwrConfig')
