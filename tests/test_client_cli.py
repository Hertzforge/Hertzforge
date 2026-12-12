"""``hertzforge client`` against the fake server of `test_client_protocol`: JSON out by default,
the error a service sent as JSON with exit status 1, and the other exit statuses the command
documents."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import threading

import numpy as np
import pytest
from test_client_protocol import Fake, FakeRun, running

from hertzforge.__main__ import main as hertzforge
from hertzforge.client.__main__ import main
from hertzforge.service import frames


class Talker(Fake):
    """The fake, sending `events` (topic, data) to each connection after its hello."""

    def __init__(self, events=()):
        super().__init__()
        self.events = list(events)

    async def handler(self, socket):
        async def later():
            await asyncio.sleep(0.2)
            for seq, (topic, data) in enumerate(self.events):
                await socket.send(frames.pack({'type': 'event', 'topic': topic, 'seq': seq,
                                               'data': data}))

        task = asyncio.create_task(later())
        try:
            await super().handler(socket)
        finally:
            task.cancel()


@contextlib.contextmanager
def serving(make):
    """(url, fake) of the fake `make()` builds, served on a thread of its own."""
    box, ready, stop = {}, threading.Event(), None

    def serve_it():
        async def body():
            nonlocal stop
            stop = asyncio.Event()
            box['fake'] = make()
            async with running(box['fake']) as url:
                box['url'] = url
                box['loop'] = asyncio.get_running_loop()
                ready.set()
                await stop.wait()

        asyncio.run(body())

    thread = threading.Thread(target=serve_it)
    thread.start()
    assert ready.wait(5)
    try:
        yield box['url'], box['fake']
    finally:
        box['loop'].call_soon_threadsafe(stop.set)
        thread.join(5)


@pytest.fixture
def served():
    """(url, fake) of a fake server that sends a few events to each connection."""
    with serving(lambda: Talker([('random.state', {'state': 'running'}),
                                 ('session.changed', {'role': 'observer'}),
                                 ('random.live', {'y': np.arange(3.0)}),
                                 ('random.state', {'state': 'finished'})])) as found:
        yield found


def run(capsys, *argv):
    code = main(list(argv))
    return code, capsys.readouterr()


def test_call_writes_the_result_as_json_from_params_inline_or_in_a_file(served, capsys,
                                                                         tmp_path):
    url, _ = served
    code, out = run(capsys, '--url', url, 'call', 'echo', '--params', '{"a": [1, 2]}')
    assert code == 0 and json.loads(out.out) == {'a': [1, 2]}
    (tmp_path / 'p.json').write_text('{"b": "from a file"}')
    code, out = run(capsys, '--url', url, 'call', 'echo', '--params', f'@{tmp_path}/p.json')
    assert code == 0 and json.loads(out.out) == {'b': 'from a file'}


def test_an_error_answer_is_written_as_json_with_its_reason_and_exit_status_1(served,
                                                                               capsys):
    url, _ = served
    error = {'code': 'refused', 'reason': 'not_controller', 'message': 'Take control first.',
             'detail': {'holder': None}}
    code, out = run(capsys, '--url', url, 'call', 'fail', '--params', json.dumps(error))
    assert code == 1
    assert json.loads(out.out) == {'error': {**error, 'method': 'fail'}}
    code, out = run(capsys, '--url', url, '--text', 'call', 'fail', '--params',
                    json.dumps(error))
    assert code == 1 and 'not_controller: Take control first.' in out.err


def test_call_with_claim_claims_on_the_same_connection_first(served, capsys):
    url, fake = served
    code, _ = run(capsys, '--url', url, '--name', 'Script', 'call', 'echo', '--claim')
    assert code == 0
    assert [r['method'] for r in fake.requests] == ['session.claim', 'echo']
    assert fake.claims == [{'name': 'Script'}]


def test_watch_writes_matching_events_one_json_per_line_arrays_as_dtype_and_shape(served,
                                                                                   capsys):
    url, _ = served
    code, out = run(capsys, '--url', url, 'watch', 'random.*', '--count', '3')
    assert code == 0
    lines = [json.loads(line) for line in out.out.splitlines()]
    assert [line['topic'] for line in lines] == ['random.state', 'random.live', 'random.state']
    assert lines[1]['data']['y'] == {'$array': {'dtype': 'float64', 'shape': [3]}}
    code, out = run(capsys, '--url', url, '--arrays', 'full', 'watch', 'random.live',
                    '--count', '1')
    assert json.loads(out.out)['data']['y'] == [0.0, 1.0, 2.0]


def test_batch_answers_line_by_line_and_stops_at_the_first_error_unless_told(served, capsys,
                                                                              tmp_path):
    url, _ = served
    lines = tmp_path / 'calls.jsonl'
    lines.write_text('\n'.join(json.dumps(x) for x in (
        {'method': 'echo', 'params': {'n': 1}},
        {'method': 'fail', 'params': {'code': 'refused', 'message': 'no'}},
        {'method': 'echo', 'params': {'n': 3}})))
    code, out = run(capsys, '--url', url, 'batch', str(lines))
    answers = [json.loads(line) for line in out.out.splitlines()]
    assert code == 1 and [a['method'] for a in answers] == ['echo', 'fail']
    code, out = run(capsys, '--url', url, 'batch', str(lines), '--keep-going')
    answers = [json.loads(line) for line in out.out.splitlines()]
    assert code == 1 and answers[2] == {'method': 'echo', 'result': {'n': 3}}


def test_a_service_that_is_not_there_exits_3_and_a_wrong_command_line_2(capsys):
    async def free_url():
        async with running(Fake()) as url:
            return url

    url = asyncio.run(free_url())
    code, out = run(capsys, '--url', url, 'state')
    assert code == 3 and json.loads(out.out)['error']['code'] == 'connection'
    with pytest.raises(SystemExit) as usage:
        main(['--url', url, 'call', 'echo', '--params', '[1]'])
    assert usage.value.code == 2
    with pytest.raises(SystemExit) as usage:
        main(['run', 'no_such_module', '--setup', 'x.json'])
    assert usage.value.code == 2


def test_the_hertzforge_command_line_has_the_client_subcommand(served, capsys):
    url, _ = served
    assert hertzforge(['client', '--url', url, 'call', 'echo', '--params', '{"z": 1}']) == 0
    assert json.loads(capsys.readouterr().out) == {'z': 1}
    with pytest.raises(SystemExit) as shown:
        hertzforge(['client', '--help'])
    assert shown.value.code == 0
    assert 'Exit status' in capsys.readouterr().out


@pytest.mark.parametrize('outcome, proceed, status', [
    ('completed', True, 0), ('aborted', True, 4), ('safe_stop', True, 4),
    ('completed', False, 5)])
def test_run_exits_by_how_the_run_ended_or_where_it_was_left(capsys, tmp_path, outcome, proceed,
                                                              status):
    (tmp_path / 'setup.json').write_text('{"title": "x"}')
    with serving(lambda: FakeRun(tmp_path / 'elsewhere', outcome=outcome)) as (url, fake):
        code = main(['--url', url, 'run', 'random', '--setup', str(tmp_path / 'setup.json'),
                     *(['--proceed'] if proceed else [])])
    out = json.loads(capsys.readouterr().out)
    assert code == status
    assert out['held'] is (not proceed)
    assert fake.claims == [{'name': 'hertzforge client'}]
    if proceed:
        assert out['end'] == {'outcome': outcome} and out['outcome_from'] == 'unreachable'


def test_a_run_that_never_held_full_level_says_no_full_level_time(capsys):
    # a shock run ends with no time at full level (null): the text leaves it out
    # rather than writing "at full level None s"
    from hertzforge.client.__main__ import _Out, _say_outcome
    out = _Out(argparse.Namespace(text=True, arrays='summary'))
    summary = {'all_within': None, 'judged_on': 'every pulse', 'duration_s': 4.06,
               'full_level_s': None}
    _say_outcome(out, {'checks': None, 'held': False, 'module': 'classical_shock',
                       'run_id': 's-1', 'end': {'outcome': 'aborted', 'message': 'x'},
                       'outcome': summary, 'outcome_from': 'end.json', 'record': None})
    _say_outcome(out, {'checks': None, 'held': False, 'module': 'random', 'run_id': 'r-1',
                       'end': {'outcome': 'completed', 'message': 'y'},
                       'outcome': {**summary, 'full_level_s': 15.0},
                       'outcome_from': 'end.json', 'record': None})
    text = capsys.readouterr().out
    assert 'None' not in text
    assert 'duration 4.06 s\n' in text
    assert 'duration 4.06 s, at full level 15.0 s' in text
