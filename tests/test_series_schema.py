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
PARAMS = {'series.build': 'seriesBuildParams', 'series.load': 'seriesLoadParams', 'series.sign': 'seriesSignParams',
          'series.decline': 'seriesDeclineParams', 'series.unload': 'seriesUnloadParams',
          'series.release': 'seriesReleaseParams', 'series.record': 'seriesRecordParams',
          'series.read': 'seriesReadParams', 'series.list': 'seriesListParams', 'series.propose': 'seriesProposeParams',
          'series.put_aside': 'seriesPutAsideParams', 'run.judge': 'runJudgeParams'}
CARRIES = {'response_build': 'seriesBuildResult', 'response_list': 'seriesListResult', 'response_record': 'seriesRecordResult', 'response_read': 'seriesWhole',
           'response_read_test': 'seriesCurves', 'response_judge': 'runJudgeResult'}


def _errors(value: object, name: str) -> list[str]:
    schema = {'$ref': f'#/$defs/{name}', '$defs': SCHEMA['$defs']}
    return [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(value)]


def test_every_method_of_the_contract_has_a_frame():
    methods = set(re.findall(r'^\| `((?:series|run)\.\w+)`', CONTRACT, re.MULTILINE))
    asked = {f['method'] for f in FRAMES.values() if f['type'] == 'request'}
    assert methods == asked and len(methods) == 15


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
    # a person signs and releases by their own name; the seat's is never the client's to say
    sign = {'digest': '0' * 64, 'operator': 'A. Engineer'}
    assert not _errors(sign, 'seriesSignParams')
    assert _errors({'digest': '0' * 64}, 'seriesSignParams')
    assert _errors({**sign, 'operator': ' '}, 'seriesSignParams')
    assert _errors({**sign, 'seat': 'Station 1'}, 'seriesSignParams')
    release = {'choice': 'go_on', 'reason': 'x', 'operator': 'A. Engineer'}
    assert not _errors(release, 'seriesReleaseParams')
    assert not _errors({'choice': 'resume'}, 'seriesReleaseParams')
    for name in ('reason', 'operator'):
        assert _errors({k: v for k, v in release.items() if k != name}, 'seriesReleaseParams')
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
        rows.append((rule.strip('`'), step, re.findall(r'`(\w+)`', may)))
        assert does.startswith('Stops') == bool(may), rule
    held = json.loads((ROOT / 'schema' / 'golden' / 'series_rules.json').read_text(encoding='utf-8'))
    assert rows == [(r['rule'], r['step'], r['choices']) for r in held]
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
    assert words == {(t, v): w for t, v, w in held} and len(words) == 10


def test_a_prepared_series_keeps_to_its_definition():
    series = json.loads((ROOT / 'schema' / 'golden' / 'series_run.json').read_text(encoding='utf-8'))
    assert not _errors(series, 'seriesRun')
    series['source'] = 'HARDWARE'
    assert _errors(series, 'seriesRun')


def _made() -> dict[str, set[str]]:
    """Every reason the control service names a refusal with, by the files that do, found where
    the refusals are made, and what `schema/interface.json` says an agent is refused with."""
    control = ROOT / 'crates' / 'sds-control' / 'src'
    made: dict[str, set[str]] = {}
    for path in sorted(control.rglob('*.rs')):
        text = re.split(r'#\[cfg\(test\)\]\s*mod ', path.read_text(encoding='utf-8'))[0]
        for reason in re.findall(r'(?:\brefused?|Refused::new)\(\s*"(\w+)"', text) + re.findall(
                r'MethodError::named\(\s*[\w:.]+\s*,\s*"(\w+)"', text) + re.findall(
                r'\breason:\s*Some\("(\w+)"\)', text):
            made.setdefault(reason, set()).add(path.relative_to(control).as_posix())
    agent = json.loads((ROOT / 'schema' / 'interface.json').read_text(encoding='utf-8'))
    for method in agent['control']['methods']:
        for reason in method['agent_refusals']:
            made.setdefault(reason, set()).add(method['name'])
    return made


def test_every_refusal_of_the_control_service_is_in_the_schema():
    """The list is taken from the code, so a reason added there and not to the schema fails
    here."""
    made = _made()
    assert {'bad_sequence', 'series_running', 'not_offered', 'no_meter', 'note_limit',
            'above_site_ceiling', 'simulator_speed', 'approval_void'} <= set(made)
    assert len(made) > 150
    # the runner's own fault, a step's outcome of another step's kind: it never reaches a client
    known = {*SCHEMA['$defs']['reason']['enum'], 'wrong_outcome'}
    assert not {reason: files for reason, files in made.items() if reason not in known}


def test_the_schema_lists_no_refusal_twice():
    reasons = SCHEMA['$defs']['reason']['enum']
    assert len(reasons) == len(set(reasons))
