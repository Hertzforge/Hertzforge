"""The MCP adapter's tools are made from the protocol description: one per control method, with
the method's params definition as a self-contained input schema. The end-to-end tests over the
agent listener are in `test_agent_clients.py`."""

from __future__ import annotations

import asyncio
import copy
import json
import os
from pathlib import Path

import pytest
from test_atomic_saves import refusing

from hertzforge.io import atomic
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
    check = made['laws.check'].input_schema         # a oneOf of two definitions, flattened
    assert {'id', 'path', 'params', 'world', 'mixed'} <= set(check['properties'])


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


def test_every_input_schema_is_a_plain_object_at_the_top(described):
    """Some agent hosts refuse a tool whose input schema is not an object at the top or has a
    combinator there; the forms are flattened and said in the description instead."""
    interface, schema = described
    flattened = 0
    for tool in tools.method_tools(interface, schema):
        found = tool.input_schema
        assert found.get('type') == 'object', tool.method
        assert not set(tools.COMBINATORS) & set(found), tool.method
        if 'Send exactly one of these forms' in tool.description:
            flattened += 1
    assert flattened >= 20      # the forms the description defines with a top-level oneOf


def test_a_flattened_schema_keeps_every_form(described):
    interface, schema = described
    made = {t.method: t for t in tools.method_tools(interface, schema)}
    level = made['shock.level']
    assert set(level.input_schema['properties']) == {'delta_db', 'rung'}
    assert level.input_schema['additionalProperties'] is False
    assert 'with delta_db; with rung' in level.description
    check = jsonschema.Draft202012Validator(level.input_schema)
    assert not list(check.iter_errors({'delta_db': -1}))
    assert not list(check.iter_errors({'rung': 2}))
    assert list(check.iter_errors({'delta_db': -1, 'other': 1}))


def test_a_member_two_forms_define_differently_takes_either_definition():
    flat = tools.flatten({'oneOf': [
        {'type': 'object', 'properties': {'to': {'type': 'number'}}, 'required': ['to'],
         'additionalProperties': False},
        {'type': 'object', 'properties': {'to': {'type': 'string'}, 'why': {'type': 'string'}},
         'required': ['to', 'why'], 'additionalProperties': False}]})
    assert not {'oneOf', 'anyOf', 'allOf'} & set(flat)
    assert flat['properties']['to'] == {'anyOf': [{'type': 'number'}, {'type': 'string'}]}
    assert flat['required'] == ['to']
    check = jsonschema.Draft202012Validator(flat)
    assert not list(check.iter_errors({'to': 1}))
    assert not list(check.iter_errors({'to': 'x', 'why': 'y'}))
    assert list(check.iter_errors({'to': True}))
    assert list(check.iter_errors({'why': 'y'}))


def test_the_packaged_description_is_found(tmp_path, monkeypatch):
    """An installed package carries the description in `hertzforge/mcp/schema/` (the release
    build copies it there); with no checkout, that copy is used."""
    monkeypatch.delenv(tools.INTERFACE_ENV, raising=False)
    packaged = tmp_path / 'schema'
    packaged.mkdir()
    for name in ('interface.json', 'protocol.schema.json'):
        (packaged / name).write_bytes((ROOT / 'schema' / name).read_bytes())
    monkeypatch.setattr(tools, 'CHECKOUT_SCHEMA', tmp_path / 'no checkout')
    monkeypatch.setattr(tools, 'PACKAGED_SCHEMA', packaged)
    assert tools.find_interface() == packaged / 'interface.json'
    interface, schema = tools.load()
    assert len(tools.method_tools(interface, schema)) == len(interface['control']['methods'])
    monkeypatch.setattr(tools, 'PACKAGED_SCHEMA', tmp_path / 'none')
    with pytest.raises(FileNotFoundError):
        tools.find_interface()


# -- the adapter's own parts, with no station --------------------------------------------------

@pytest.fixture
def server_module():
    pytest.importorskip('mcp')
    from hertzforge.mcp import server
    return server


@pytest.mark.parametrize('argv', [
    [],
    ['--url', 'ws://127.0.0.1:8792/'],
    ['--url', 'ws://127.0.0.1:8792/', '--cert', 'c.pem', '--key', 'k.pem'],
    ['--url', 'wss://127.0.0.1:8794/', '--cert', 'c.pem'],
    ['--url', 'wss://127.0.0.1:8794/', '--key', 'k.pem'],
])
def test_the_adapter_starts_only_on_the_agent_listener(argv, monkeypatch, capsys):
    """An adapter acts for an agent: it never falls back on the people's listener, where it
    would take a person's seat, and it needs its own certificate and key."""
    from hertzforge.client.__main__ import main as client_main
    from hertzforge.mcp.__main__ import main

    for name in ('HERTZFORGE_URL', 'HERTZFORGE_CLIENT_CERT', 'HERTZFORGE_CLIENT_KEY',
                 'HERTZFORGE_SERVER_CERT'):
        monkeypatch.delenv(name, raising=False)
    assert main(argv) == 2
    said = capsys.readouterr().err
    assert 'hertzforge mcp:' in said and ('wss://' in said or 'certificate' in said), said
    assert client_main([*argv, 'mcp']) == 2
    assert 'hertzforge mcp:' in capsys.readouterr().err


def test_the_adapter_takes_the_agent_listener_from_the_environment(monkeypatch, capsys):
    from hertzforge.mcp.__main__ import main

    monkeypatch.setenv('HERTZFORGE_URL', 'ws://127.0.0.1:8792/')
    monkeypatch.setenv('HERTZFORGE_CLIENT_CERT', 'c.pem')
    monkeypatch.setenv('HERTZFORGE_CLIENT_KEY', 'k.pem')
    assert main([]) == 2
    assert 'not the agent listener' in capsys.readouterr().err


@pytest.mark.parametrize('old', ['1.26.0', '2.2.9'])
def test_the_adapter_refuses_an_mcp_sdk_older_than_2_3(old, monkeypatch, capsys):
    """The extra names the SDK with no version (principle 12); the adapter says it needs 2.3 or
    later, and exits 2, rather than failing on a missing API."""
    pytest.importorskip('mcp')
    import importlib.metadata
    import sys

    from hertzforge.mcp.__main__ import main

    real = importlib.metadata.version
    monkeypatch.setattr(importlib.metadata, 'version',
                        lambda name: old if name == 'mcp' else real(name))
    monkeypatch.delitem(sys.modules, 'hertzforge.mcp.server', raising=False)
    assert main(['--url', 'wss://127.0.0.1:8794/', '--cert', 'c.pem', '--key', 'k.pem']) == 2
    said = capsys.readouterr().err
    assert f'needs mcp 2.3 or later; mcp {old} is installed' in said, said
    assert 'hertzforge mcp:' in said
    assert 'not installed' not in said, said


def test_the_adapter_takes_mcp_2_3_and_later():
    from hertzforge.mcp import check_sdk

    for good in ('2.3.0', '2.10', '3.0.0'):
        check_sdk(good)


def test_the_transcript_redacts_secrets_counts_live_data_and_rotates(server_module, tmp_path):
    server = server_module
    path = tmp_path / 'transcript.jsonl'
    log = server.Transcript(path, max_bytes=4000)
    adapter = server.Adapter(_Connected(), [], log)

    async def feed() -> None:
        adapter._write({'result': {'role': 'controller', 'lease': 'L-SECRET-1',
                                   'nested': [{'api_token': 'T-SECRET-2'}], 'lease_s': None}})
        for n in range(50):
            await adapter._event(_Event('random.live', n, {'level_db': -6}))
        await adapter._event(_Event('seat.approved', 51, {'id': 'q1', 'by': 'Bench person'}))

    asyncio.run(feed())
    log.close()
    written = path.read_text(encoding='utf-8')
    assert 'L-SECRET-1' not in written and 'T-SECRET-2' not in written
    assert written.count('[redacted]') == 2 and '"lease_s": null' in written
    assert '"random.live"' in written and '"topic": "random.live"' not in written
    assert '"live_events": {"random.live": 50}' in written
    log = server.Transcript(path, max_bytes=200)
    log.write({'call': 'x' * 300})
    log.close()
    assert path.with_name('transcript.jsonl.1').is_file() and path.stat().st_size == 0


def test_the_transcript_is_rotated_once_another_program_lets_it_go(
        server_module, tmp_path, monkeypatch):
    path = tmp_path / 'transcript.jsonl'
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 30.0)
    monkeypatch.setattr(os, 'replace', refusing(os.replace, 3))
    log = server_module.Transcript(path, max_bytes=200)
    log.write({'call': 'x' * 300})
    log.close()
    assert path.with_name('transcript.jsonl.1').is_file() and path.stat().st_size == 0


def test_a_transcript_that_cannot_be_rotated_is_still_written(
        server_module, tmp_path, monkeypatch):
    path = tmp_path / 'transcript.jsonl'
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 0.0)
    log = server_module.Transcript(path, max_bytes=200)
    with monkeypatch.context() as patch:
        patch.setattr(os, 'replace', refusing(os.replace, 10**6))
        for said in ('first', 'second'):
            with pytest.raises(PermissionError):
                log.write({'call': said * 60})
    written = path.read_text(encoding='utf-8')
    assert 'first' in written and 'second' in written
    log.write({'call': 'third'})
    log.close()
    assert 'third' in path.with_name('transcript.jsonl.1').read_text(encoding='utf-8')


def test_live_data_never_pushes_a_seat_event_out(server_module):
    server = server_module
    adapter = server.Adapter(_Connected(), [])

    async def feed() -> dict:
        await adapter._event(_Event('seat.approved', 1, {'id': 'q1'}))
        for n in range(server.EVENT_RING * 3):
            await adapter._event(_Event('random.data' if n % 2 else 'random.live', n, {}))
        return await adapter.read_events(topics=['seat.*'])

    found = asyncio.run(feed())
    assert [e['data']['id'] for e in found['events']] == ['q1']
    assert len(adapter.live) == server.LIVE_RING and len(adapter.events) == 1


class _Connected:
    """A connected client stand-in: the adapter's ring and transcript need no station."""

    connected = True
    hello = None
    lease = None


class _Event:
    def __init__(self, topic, seq, data):
        self.topic, self.seq, self.data = topic, seq, data


def test_the_analysis_service_has_a_tool_for_each_request_an_agent_may_send(described):
    interface, schema = described
    made = {t.method: t for t in tools.analysis_tools(interface, schema)}
    methods = {m['name']: m['min_level'] for m in interface['analysis']['agent_methods']}
    assert set(made) == {name for name, level in methods.items() if level is not None}
    assert not {'project.claim', 'report.issue', 'runs.delete'} & set(made)
    for tool in made.values():
        assert tool.input_schema['type'] == 'object', tool.method
        assert not set(tools.COMBINATORS) & set(tool.input_schema), tool.method
        jsonschema.Draft202012Validator.check_schema(tool.input_schema)
    run = jsonschema.Draft202012Validator(made['op.run'].input_schema)
    assert not list(run.iter_errors({'op': 'project.shape_profile', 'params': {}}))
    assert list(run.iter_errors({'params': {}}))
    assert [t.method for t in tools.analysis_tools(interface, schema, ['recipe.r*'])] == [
        'recipe.report', 'recipe.run']


def test_each_analysis_tool_names_its_params(described):
    """A request with no definition lists the names `PROTOCOL.md` gives it, or says it takes
    none."""
    made = {t.method: t for t in tools.analysis_tools(*described)}
    bare = [t.method for t in made.values()
            if not t.input_schema.get('properties') and 'takes no params' not in t.description]
    assert not bare
    assert list(made['fit.find'].input_schema['properties']) == ['low', 'high']
    assert set(made['project.delete_parts'].input_schema['properties']) == {'parts'}
    # a form's values are the params of the operations the form is of
    assert 'derivation' in made['project.suggest_tone_band'].input_schema['properties']
