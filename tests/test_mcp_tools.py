"""The MCP adapter's tools are made from the protocol description: one per control method, with
the method's params definition as a self-contained input schema. The end-to-end tests over the
agent listener are in `test_agent_clients.py`."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from hertzforge.mcp import tools

ROOT = Path(__file__).resolve().parent.parent
jsonschema = pytest.importorskip('jsonschema')


@pytest.fixture(scope='module')
def described():
    return tools.load(ROOT / 'schema' / 'interface.json')


def test_a_tool_for_every_described_method(described):
    interface, schema = described
    methods = [m['name'] for m in interface['control']['methods']]
    made = tools.method_tools(interface, schema)
    assert [t.method for t in made] == methods
    assert len({t.name for t in made}) == len(methods)
    assert all(t.name == m.replace('.', '_') for t, m in zip(made, methods, strict=True))
    assert tools.EVENTS_TOOL not in {t.name for t in made}


def test_each_input_schema_is_whole_and_valid(described):
    interface, schema = described
    for tool in tools.method_tools(interface, schema):
        found = tool.input_schema
        assert found['type'] == 'object', tool.method
        jsonschema.Draft202012Validator.check_schema(found)
        text = json.dumps(found)
        assert 'protocol.schema.json' not in text, tool.method
        for name in _refs(found):
            assert name in found.get('$defs', {}), (tool.method, name)


def _refs(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == '$ref':
                yield value.split('/')[2]
            else:
                yield from _refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from _refs(value)


def test_the_input_schema_checks_as_the_definition_does(described):
    interface, schema = described
    made = {t.method: t for t in tools.method_tools(interface, schema)}
    request = jsonschema.Draft202012Validator(made['seat.request'].input_schema)
    assert not list(request.iter_errors({'kind': 'run', 'module': 'random'}))
    assert list(request.iter_errors({'kind': 'run', 'module': 'random', 'extra': 1}))
    configure = jsonschema.Draft202012Validator(made['random.configure'].input_schema)
    assert list(configure.iter_errors({}))          # config is required
    check = made['laws.check'].input_schema         # a oneOf of two definitions
    assert len(check['oneOf']) == 2 and set(check['$defs']) >= {
        'lawsCheckParams', 'lawsCheckRoleParams'}


def test_the_tools_follow_the_description(described):
    """A method added to the description is a tool at the next start; nothing is listed by
    hand."""
    interface, schema = described
    drifted = copy.deepcopy(interface)
    drifted['control']['methods'].append({
        'name': 'probe.new_method', 'class': 'read', 'min_level': 0, 'person_only': False,
        'mutates': False, 'params': {'$ref': 'protocol.schema.json#/$defs/ignoredParams'},
        'result': {}, 'agent_refusals': []})
    made = {t.name: t for t in tools.method_tools(drifted, schema)}
    assert made['probe_new_method'].read_only
    assert 'probe.new_method' in made['probe_new_method'].description


def test_only_and_name_clashes(described):
    interface, schema = described
    only = tools.method_tools(interface, schema, ['seat.*'])
    assert only and all(t.method.startswith('seat.') for t in only)
    clash = copy.deepcopy(interface)
    clash['control']['methods'].append({**clash['control']['methods'][0],
                                        'name': clash['control']['methods'][0]['name']
                                        .replace('.', '_')})
    with pytest.raises(ValueError, match='would both be'):
        tools.method_tools(clash, schema)


def test_the_description_is_found(tmp_path, monkeypatch):
    monkeypatch.delenv(tools.INTERFACE_ENV, raising=False)
    assert tools.find_interface() == ROOT / 'schema' / 'interface.json'
    with pytest.raises(FileNotFoundError):
        tools.find_interface(tmp_path / 'missing.json')
    monkeypatch.setenv(tools.INTERFACE_ENV, str(tmp_path / 'missing.json'))
    with pytest.raises(FileNotFoundError):
        tools.find_interface()
