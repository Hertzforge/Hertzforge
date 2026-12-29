"""Shared fixtures: the contract's files and schema validators."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from hertzforge.service import frames

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / 'schema'
GOLDEN = SCHEMA_DIR / 'golden'


@pytest.fixture(scope='session')
def schema() -> dict:
    return json.loads((SCHEMA_DIR / 'protocol.schema.json').read_text(encoding='utf-8'))


@pytest.fixture(scope='session')
def validate(schema):
    """validate(instance, name): check against `#/$defs/<name>`, or against
    the whole protocol (any message) when `name` is None."""
    def make(name):
        if name is None:
            return jsonschema.Draft202012Validator(schema)
        return jsonschema.Draft202012Validator(
            {'$schema': schema['$schema'], '$defs': schema['$defs'],
             '$ref': f'#/$defs/{name}'})

    cache = {}

    def check(instance, name=None):
        if name not in cache:
            cache[name] = make(name)
        cache[name].validate(instance)

    return check


async def next_response(socket, events=None):
    """The next response on `socket`, decoded. The events that come before it are
    passed over, or added to `events`: the service names a request it is still
    working on every `WORKING_S`, so the frame after a request is its answer only
    when the request is quick."""
    while True:
        message = frames.decode(await socket.recv())
        if message['type'] == 'response':
            return message
        if events is not None:
            events.append(message)


def wire_views(views, validate):
    """The views as they travel, references in place, checked."""
    wire, arrays = frames.to_wire({'views': views})
    validate(wire['views'], 'views')
    return wire, arrays


def text_golden_matches(name, path, definition, validate):
    """The golden `<name>.json` is a message of the protocol, and its member `path` follows
    `definition`; the message alone when `path` is None."""
    message = frames.decode((GOLDEN / f'{name}.json').read_text(encoding='utf-8'))
    validate(message)
    if path is not None:
        validate(message[path], definition)


def binary_golden_matches(name, path, definition, validate):
    """The golden `<name>.bin` is a message of the protocol whose member `path` follows
    `definition`, and it decodes to `<name>.expected.json`, key order and array types
    included."""
    decoded = frames.decode((GOLDEN / f'{name}.bin').read_bytes())
    wire, _arrays = frames.to_wire(decoded)
    validate(wire)
    for key in path.split('.'):
        wire = wire[key]
    validate(wire, definition)
    expected = json.loads((GOLDEN / f'{name}.expected.json').read_text(encoding='utf-8'))

    def same(a, b, where):
        if isinstance(b, dict) and set(b) == {'dtype', 'shape', 'values'}:
            assert a.dtype.name == {'f64': 'float64', 'f32': 'float32', 'u32': 'uint32',
                                    'i32': 'int32', 'u8': 'uint8'}[b['dtype']], where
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
