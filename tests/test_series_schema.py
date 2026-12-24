"""The contract for running a series by rules (`schema/PROTOCOL.md`, "Series Run by Rules")
against the frames the runner writes, `schema/golden/series/`.

The Rust test `the_golden_frames_are_what_the_runner_says` holds those frames to the runner; this
holds them, and the guide's table of rules, to the schema."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / 'schema' / 'golden' / 'series'
SCHEMA = json.loads((ROOT / 'schema' / 'protocol.schema.json').read_text(encoding='utf-8'))
CONTRACT = ((ROOT / 'schema' / 'PROTOCOL.md').read_text(encoding='utf-8')
            .split('### Series Run by Rules\n')[1].split('\n### ')[0])
FRAMES = {path.stem: json.loads(path.read_text(encoding='utf-8'))
          for path in sorted(GOLDEN.glob('*.json'))}
#: the definition of each request's params, and of what each response and event carries
PARAMS = {'series.load': 'seriesLoadParams', 'series.sign': 'seriesSignParams',
          'series.release': 'seriesReleaseParams', 'series.record': 'seriesRecordParams'}
CARRIES = {'response_record': 'seriesRecordResult'}


def _errors(value: object, name: str) -> list[str]:
    schema = {'$ref': f'#/$defs/{name}', '$defs': SCHEMA['$defs']}
    return [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(value)]


def test_every_method_of_the_contract_has_a_frame():
    methods = set(re.findall(r'^\| `(series\.\w+)`', CONTRACT, re.MULTILINE))
    asked = {f['method'] for f in FRAMES.values() if f['type'] == 'request'}
    assert methods == asked and len(methods) == 7


@pytest.mark.parametrize('name', FRAMES)
def test_a_frame_keeps_to_its_definition(name):
    frame = FRAMES[name]
    if frame['type'] == 'request':
        if frame['method'] in PARAMS:
            assert not _errors(frame['params'], PARAMS[frame['method']])
        else:
            assert frame['params'] == {}
    elif 'error' in frame:
        assert not _errors(frame, 'response')
        assert f"`{frame['error']['reason']}`" in CONTRACT
    else:
        held = frame['result'] if frame['type'] == 'response' else frame['data']
        assert not _errors(held, CARRIES.get(name, 'seriesStatus'))


def test_the_schema_refuses_what_the_contract_does():
    stopped = copy.deepcopy(FRAMES['event_changed']['data'])
    stopped['stop']['choices'].append('acknowledge')
    assert _errors(stopped, 'seriesStatus')
    # who signs or releases is the seat's to say, never the client's
    assert _errors({'digest': '0' * 64, 'by': 'A. Engineer'}, 'seriesSignParams')
    assert _errors({'choice': 'go_on', 'reason': 'x', 'by': 'A. Engineer'}, 'seriesReleaseParams')
    assert _errors({}, 'seriesLoadParams')
    assert _errors({'path': 'a', 'resume': 'b'}, 'seriesLoadParams')


def test_the_guides_table_is_the_runners():
    """`series_rules.json` is written by the Rust test that plays every row: each rule, the step
    it was made at and the releases offered."""
    guide = (ROOT / 'docs' / 'series.md').read_text(encoding='utf-8')
    table = guide.split('\n## The Rules\n')[1].split('\n## ')[0]
    rows = []
    for line in re.findall(r'^\| `.*', table, re.MULTILINE):
        rule, step, _when, does, may = (c.strip() for c in line.strip('|').split('|'))
        rows.append((rule.strip('`'), step, set(re.findall(r'`(\w+)`', may))))
        assert does.startswith('Stops') == bool(may), rule
    held = json.loads((ROOT / 'schema' / 'golden' / 'series_rules.json').read_text(encoding='utf-8'))
    assert rows == [(r['rule'], r['step'], set(r['choices'])) for r in held]
    assert [r['rule'] for r in held] == SCHEMA['$defs']['seriesRule']['enum']



def test_the_words_signed_are_the_guides():
    """The words the service sends a client to show, against those of the guide."""
    guide = (ROOT / 'docs' / 'series.md').read_text(encoding='utf-8')
    told = guide.split('\n## The Terms a Person Signs\n')[1].split('\n## ')[0]
    words = {}
    for name, text in re.findall(r'^- \*\*`([^`]+)`\.\*\* (.*?)(?=\n- |\n\n)', told, re.DOTALL | re.MULTILINE):
        term, _, value = name.rpartition(': ')
        words[term or 'start_mode', value] = ' '.join(text.split()).strip('"')
    held = json.loads((ROOT / 'schema' / 'golden' / 'series_terms.json').read_text(encoding='utf-8'))
    assert words == {(t, v): w for t, v, w in held} and len(words) == 7


def test_a_prepared_series_keeps_to_its_definition():
    series = json.loads((ROOT / 'schema' / 'golden' / 'series_run.json').read_text(encoding='utf-8'))
    assert not _errors(series, 'seriesRun')
    series['source'] = 'HARDWARE'
    assert _errors(series, 'seriesRun')


def test_every_refusal_of_a_sequence_and_a_series_is_in_the_schema():
    """What `sequence.*` and `series.*` refuse with is found where the refusals are made, so a
    reason added there and not to the schema fails here."""
    control = ROOT / 'crates' / 'sds-control' / 'src'
    made = set()
    for name in ('server_sequence.rs', 'server_series.rs', 'series/runner.rs', 'series/signing.rs'):
        text = (control / name).read_text(encoding='utf-8').split('#[cfg(test)]')[0]
        made |= set(re.findall(r'(?:\brefused|Refused::new)\(\s*"(\w+)"', text))
    assert {'bad_sequence', 'no_sequence', 'series_running', 'not_offered'} <= made
    agent = json.loads((ROOT / 'schema' / 'interface.json').read_text(encoding='utf-8'))
    for method in agent['control']['methods']:
        if method['name'].startswith(('sequence.', 'series.')):
            made |= set(method['agent_refusals'])
    # the runner's own fault, a step's outcome of another step's kind: it never reaches a client
    assert made - {'wrong_outcome'} <= set(SCHEMA['$defs']['reason']['enum'])
