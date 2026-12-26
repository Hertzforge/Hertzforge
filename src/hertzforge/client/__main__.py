"""``hertzforge client``: the control and analysis services from the command line.

Each command opens one connection, does its work and closes it. Output is JSON by default, one
document per command (``watch`` and ``batch`` write one per line), for programs; ``--text``
writes lines for people. Arrays in a result or an event are written as their dtype and shape
unless ``--arrays full`` asks for their values.

Exit status:

- 0: done (``run``: the run ended ``completed``)
- 1: the service answered with an error (written as ``{"error": {...}}``)
- 2: the command line was wrong
- 3: the service could not be reached, did not greet as ``sds/1``, or the connection was lost
- 4: ``run``: the run ended, other than ``completed``
- 5: ``run``: the run is held at the review hold (no ``--proceed``)
- 6: no answer in time (``--timeout``, ``--run-timeout``), or the seat was not handed over in
  time, or (``run --request``) the request was not answered in time
- 7: ``run --request``: the request was declined, or voided before the run started
- 130: interrupted

A ``run`` that ends with its run still live (exit 5, 6 or 130) closes its connection, and a
clean close gives control back. The run is not stopped then; but unless a client takes control
within the service's timeout (``timeout_s`` of ``session.state``, 30 s by default), the service
ends it with its controlled stop, outcome ``safe_stop`` (``schema/PROTOCOL.md``, "Controller
and Observers").
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

from .approvals import NotApproved, request_approval, void_before_start, wait_for_seat
from .core import URLS, Client, ConnectionProblem, ServiceError, certificate_sha256, tls_context
from .runs import MODULES, run_module

OK, SERVICE_ERROR, USAGE, CONNECTION, RUN_NOT_COMPLETED, RUN_HELD, TIMED_OUT, NOT_APPROVED = \
    range(8)
INTERRUPTED = 130


class _Usage(Exception):
    pass


#: what happens to a run a `run` command leaves live, for --help
LEFT_RUNNING_HELP = ('A run that run leaves live (exit 5, 6 or 130) is not stopped by it, but the '
                     'command\'s connection closes, which gives control back: unless a client '
                     'takes control within the service\'s timeout (30 s by default), the '
                     'service ends the run with its controlled stop (safe_stop).')


def left_running(timeout_s: Any) -> str:
    """What happens to a run the command leaves live, with the service's timeout when known."""
    within = (f'{timeout_s:g} s' if isinstance(timeout_s, (int, float))
              else 'the service\'s timeout (30 s by default)')
    return ('This command closes its connection as it ends, which gives control back: the run '
            f'is not stopped now, but unless a client takes control within {within}, the '
            'service ends it with its controlled stop (outcome safe_stop).')


def parser() -> argparse.ArgumentParser:
    """The command line's parser."""
    top = argparse.ArgumentParser(
        prog='hertzforge client',
        description='Talk to the Hertzforge control service (default) or analysis service over '
                    'the sds/1 protocol. Output is JSON unless --text is given.',
        epilog='Exit status: 0 done; 1 the service answered with an error; 2 usage; 3 not '
               'reached or connection lost; 4 a run ended other than completed; 5 a run held at '
               'review; 6 no answer in time; 7 a request declined or voided; 130 interrupted. '
               + LEFT_RUNNING_HELP)
    top.add_argument('--service', choices=sorted(URLS),
                     help='which service (default control); with --url, the service the '
                          'address must be')
    top.add_argument('--url', help='the service address (default: the service\'s own on '
                                   'this computer; wss://... for a TLS listener)')
    top.add_argument('--cert', help='this client\'s certificate (PEM), for a TLS listener')
    top.add_argument('--key', help='this client\'s private key (PEM), when not in --cert')
    top.add_argument('--server-cert', help='the listener\'s certificate (PEM): the only one '
                                           'trusted')
    top.add_argument('--timeout', type=float, default=120.0,
                     help='seconds to wait for each answer (default 120)')
    top.add_argument('--name', default='hertzforge client',
                     help='the name a claim gives this client (default "hertzforge client")')
    top.add_argument('--text', action='store_true', help='write lines for people, not JSON')
    top.add_argument('--arrays', choices=('summary', 'full'), default='summary',
                     help='write arrays as dtype and shape (summary, default) or in full')
    commands = top.add_subparsers(dest='command', required=True, metavar='COMMAND')

    commands.add_parser('state', help='the service\'s hello and, on the control service, '
                                      'who holds control (session.state)')
    call = commands.add_parser('call', help='send one request and write its result')
    call.add_argument('method', help='the method, such as random.state')
    _params(call)
    call.add_argument('--claim', action='store_true',
                      help='claim control first (needed for a method that changes the station, '
                           'the table or the run)')
    batch = commands.add_parser(
        'batch', help='send requests on one connection, one JSON object per line '
                      '({"method","params"}), and write each answer as a line')
    batch.add_argument('file', nargs='?', default='-', help='the lines (default: stdin)')
    batch.add_argument('--claim', action='store_true', help='claim control first')
    batch.add_argument('--keep-going', action='store_true',
                       help='go on after an error answer (default: stop at the first)')
    watch = commands.add_parser('watch', help='write events as they come, one JSON per line')
    watch.add_argument('topics', nargs='*', metavar='TOPIC',
                       help='topics or patterns such as random.* (default: every event)')
    watch.add_argument('--count', type=int, help='stop after this many events')
    watch.add_argument('--seconds', type=float, help='stop after this long')
    claim = commands.add_parser(
        'claim', help='claim control and hold it while the command runs (until interrupted '
                      'or --seconds), writing the answer and every session.changed event')
    claim.add_argument('--lease', help='the lease of an earlier claim, to resume it')
    claim.add_argument('--seconds', type=float, help='hold for this long, then let go')
    release = commands.add_parser(
        'release', help='give control back. Control belongs to a connection, so this resumes '
                        'the seat with --lease (a holder that dropped) and releases it')
    release.add_argument('--lease', help='the lease the holder was given')
    run = commands.add_parser(
        'run', help='configure a control module, start it, follow it to the end and write '
                    'its outcome summary')
    run.add_argument('module', choices=sorted(MODULES), metavar='MODULE',
                     help='the module: ' + ', '.join(sorted(MODULES)))
    run.add_argument('--setup', required=True,
                     help='the setup: a JSON file (the module\'s configuration), or @file')
    run.add_argument('--proceed', action='store_true',
                     help='proceed at the review hold (default: stop there and exit 5, the run '
                          'held; see the end of --help for what then happens to it)')
    run.add_argument('--no-claim', action='store_true',
                     help='do not claim control: wait for the seat to be handed to this '
                          'connection (see --seat-wait)')
    run.add_argument('--seat-wait', type=float, default=300.0,
                     help='with --no-claim or --request, seconds to wait for the seat '
                          '(default 300)')
    run.add_argument('--request', action='store_true',
                     help='an agent client\'s whole approved test on one connection: wait for '
                          'the seat to be handed over (as --no-claim), ask a person to approve '
                          'the run on this setup (seat.request), wait for the approval, then '
                          'run it. Exit 7 when the request is declined or voided')
    run.add_argument('--note', help='with --request, a note for the person who approves')
    run.add_argument('--approval-wait', type=float, default=600.0,
                     help='with --request, seconds to wait for the approval (default 600)')
    run.add_argument('--run-timeout', type=float,
                     help='seconds the run may take before the command stops following it and '
                          'exits 6; see the end of --help for what then happens to the run')
    commands.add_parser('ops', help='the analysis service\'s operations (catalog.list)')
    op = commands.add_parser('op', help='run one analysis operation (op.run) on this '
                                        'connection\'s project')
    op.add_argument('op', help='the operation id, as ops lists it')
    _params(op)
    op.add_argument('--preview', action='store_true', help='run it as a preview')
    mcp = commands.add_parser(
        'mcp', help='serve the control service\'s methods (with --service analysis, the '
                    'analysis service\'s) as MCP tools over stdio, one per '
                    'method of the protocol description, on one connection for as long as it '
                    'runs (needs the optional MCP extra: pip install \'hertzforge[mcp]\'). '
                    'It connects only to the agent listener: --url wss://..., --cert and --key '
                    'are required (or HERTZFORGE_URL, HERTZFORGE_CLIENT_CERT, '
                    'HERTZFORGE_CLIENT_KEY; HERTZFORGE_SERVER_CERT for --server-cert)')
    from hertzforge.mcp.__main__ import add_arguments as mcp_arguments

    mcp_arguments(mcp, connection=False)
    return top


def _params(command: argparse.ArgumentParser) -> None:
    command.add_argument('--params', default='{}',
                         help='the params: a JSON object, or @file holding one (default {})')


def _json_arg(text: str, what: str) -> Any:
    try:
        if text.startswith('@'):
            text = Path(text[1:]).read_text(encoding='utf-8')
        return json.loads(text)
    except OSError as error:
        raise _Usage(f'{what}: {error}') from None
    except ValueError as error:
        raise _Usage(f'{what} is not JSON: {error}') from None


def _object_arg(text: str, what: str) -> dict[str, Any]:
    value = _json_arg(text, what)
    if not isinstance(value, dict):
        raise _Usage(f'{what} must be a JSON object')
    return value


def plain(value: Any, arrays: str = 'summary') -> Any:
    """`value` as JSON can write it: a numpy array as `{"dtype","shape"}` (`summary`), with
    `arrays` itself beside them where it says how to read the values, or its values as lists
    (`full`), a numpy number as a Python one, a non-finite float as null."""
    if isinstance(value, np.ndarray):
        if arrays == 'full':
            return plain(value.tolist(), arrays)
        return {'$array': {'dtype': str(value.dtype), 'shape': list(value.shape),
                           **({} if arrays == 'summary' else {'values': arrays})}}
    if isinstance(value, np.generic):
        return plain(value.item(), arrays)
    if isinstance(value, float) and not np.isfinite(value):
        return None
    if isinstance(value, Mapping):
        return {str(k): plain(v, arrays) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v, arrays) for v in value]
    return value


class _Out:
    def __init__(self, args: argparse.Namespace) -> None:
        self.text: bool = args.text
        self.arrays: str = args.arrays

    def json(self, value: Any, indent: int | None = 1) -> None:
        print(json.dumps(plain(value, self.arrays), indent=indent, ensure_ascii=False),
              flush=True)

    def line(self, value: Any) -> None:
        self.json(value, indent=None)

    def say(self, text: str) -> None:
        print(text, flush=True)


def main(argv: list[str] | None = None) -> int:
    """Run ``hertzforge client`` on `argv` and return the exit status."""
    top = parser()
    args = top.parse_args(argv)
    out = _Out(args)
    if args.command == 'mcp':
        return _mcp(top, args)
    try:
        _check_tls(args)
        return asyncio.run(_command(args, out))
    except _Usage as error:
        top.error(str(error))
    except NotApproved as error:
        if out.text:
            print(f'hertzforge client: {error}', file=sys.stderr)
        else:
            out.json({'error': error.to_dict()})
        return NOT_APPROVED
    except KeyboardInterrupt:
        if args.command == 'run' and getattr(args, 'started', False):
            print(f'hertzforge client: interrupted. '
                  f'{left_running(getattr(args, "orphan_timeout_s", None))}', file=sys.stderr)
        return INTERRUPTED
    except ServiceError as error:
        if out.text:
            print(f'hertzforge client: {error}', file=sys.stderr)
        else:
            out.json({'error': error.to_dict()})
        return SERVICE_ERROR
    except TimeoutError as error:      # before OSError, which it is a kind of
        return _fail(out, 'timeout', str(error), TIMED_OUT)
    except (ConnectionProblem, OSError) as error:
        return _fail(out, 'connection', str(error), CONNECTION)
    return OK  # pragma: no cover - top.error exits


def _mcp(top: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    """The MCP adapter on the service named, or the control service (`hertzforge.mcp`); its standard output is the
    MCP channel."""
    from hertzforge.mcp.__main__ import connection, run

    return run(args, timeout=args.timeout, **connection(args))


def _check_tls(args: argparse.Namespace) -> None:
    """Refuse, as a usage error, TLS options that cannot make a context."""
    if not (args.cert or args.key or args.server_cert):
        return
    if not args.url or not args.url.startswith('wss://'):
        raise _Usage('--cert, --key and --server-cert are for a TLS listener: give its '
                     'address with --url wss://...')
    try:
        tls_context(args.cert, args.key, args.server_cert)
        if args.server_cert:
            certificate_sha256(args.server_cert)
    except (OSError, ValueError) as error:          # ssl.SSLError is an OSError
        raise _Usage(f'the TLS options cannot be used: {error}') from None


def _fail(out: _Out, kind: str, message: str, code: int) -> int:
    if out.text:
        print(f'hertzforge client: {message}', file=sys.stderr)
    else:
        out.json({'error': {'code': kind, 'reason': None, 'message': message, 'detail': {},
                            'method': None}})
    return code


async def _command(args: argparse.Namespace, out: _Out) -> int:
    url = args.url or URLS[args.service or 'control']
    setup = None
    if args.command == 'run':
        setup = _object_arg(args.setup if args.setup.startswith('@') else '@' + args.setup,
                            '--setup')
    params = _object_arg(args.params, '--params') if hasattr(args, 'params') else None
    client = Client(url, cert=args.cert, key=args.key, server_cert=args.server_cert,
                    service=args.service or (None if args.url else 'control'),
                    timeout=args.timeout)
    await client.open()
    try:
        return await COMMANDS[args.command](client, args, out, params=params, setup=setup)
    finally:
        await client.close()


async def _state(client: Client, args: argparse.Namespace, out: _Out, **_: Any) -> int:
    hello = client.hello
    assert hello is not None
    found: dict[str, Any] = {'hello': hello.raw}
    if hello.service == 'control':
        found['session'] = await client.session_state()
    if out.text:
        out.say(f'{hello.service} service {hello.version} at {client.url}, {hello.protocol}'
                + (f', interface {hello.interface}' if hello.interface else ''))
        session = found.get('session')
        if session is not None:
            holder = session.get('controller')
            out.say('control: ' + ('nobody' if holder is None else
                                   f'{holder.get("name")}'
                                   + ('' if holder.get('present') else ' (absent)')))
    else:
        out.json(found)
    return OK


async def _call(client: Client, args: argparse.Namespace, out: _Out, *,
                params: dict[str, Any], **_: Any) -> int:
    if args.claim:
        await client.claim(args.name)
    out.json(await client.call(args.method, params))
    return OK


async def _batch(client: Client, args: argparse.Namespace, out: _Out, **_: Any) -> int:
    if args.claim:
        await client.claim(args.name)
    if args.file == '-':
        lines = await asyncio.to_thread(sys.stdin.readlines)
    else:
        try:
            lines = (await asyncio.to_thread(Path(args.file).read_text,
                                             encoding='utf-8')).splitlines()
        except OSError as error:
            raise _Usage(f'{args.file}: {error}') from None
    status = OK
    for number, raw in enumerate(lines, 1):
        if not raw.strip():
            continue
        request = _object_arg(raw, f'line {number}')
        method = request.get('method')
        if not isinstance(method, str):
            raise _Usage(f'line {number} names no "method"')
        try:
            out.line({'method': method, 'result': await client.call(
                method, request.get('params') or {})})
        except ServiceError as error:
            out.line({'method': method, 'error': error.to_dict()})
            status = SERVICE_ERROR
            if not args.keep_going:
                break
    return status


async def _watch(client: Client, args: argparse.Namespace, out: _Out, **_: Any) -> int:
    stream = client.events(*args.topics)
    deadline = None if args.seconds is None else time.monotonic() + args.seconds
    seen = 0
    while args.count is None or seen < args.count:
        wait = None if deadline is None else deadline - time.monotonic()
        if wait is not None and wait <= 0:
            break
        event = await stream.next(wait)
        if event is None:
            if not client.connected:
                raise ConnectionProblem(f'the connection to {client.url} closed')
            break
        seen += 1
        record = {'topic': event.topic, 'seq': event.seq, 'data': event.data}
        if out.text:
            out.say(f'{event.seq} {event.topic} '
                    + json.dumps(plain(event.data, out.arrays), ensure_ascii=False))
        else:
            out.line(record)
    return OK


async def _claim(client: Client, args: argparse.Namespace, out: _Out, **_: Any) -> int:
    stream = client.events('session.changed')
    answer = await client.claim(args.name, args.lease)
    if out.text:
        out.say(f'holding control as {args.name}, lease {answer.get("lease")}'
                + (' (resumed)' if answer.get('resumed') else ''))
    else:
        out.line({'claimed': answer})
    deadline = None if args.seconds is None else time.monotonic() + args.seconds
    while True:
        wait = None if deadline is None else deadline - time.monotonic()
        if wait is not None and wait <= 0:
            return OK
        event = await stream.next(wait)
        if event is None:
            if not client.connected:
                raise ConnectionProblem(f'the connection to {client.url} closed')
            continue
        out.line({'topic': event.topic, 'seq': event.seq, 'data': event.data})


async def _release(client: Client, args: argparse.Namespace, out: _Out, **_: Any) -> int:
    if args.lease:
        await client.claim(args.name, args.lease)
    out.json(await client.release())
    return OK


async def _run(client: Client, args: argparse.Namespace, out: _Out, *,
               setup: dict[str, Any], **_: Any) -> int:
    request = None
    if args.no_claim or args.request:
        await wait_for_seat(client, args.seat_wait)
        args.orphan_timeout_s = (await client.session_state()).get('timeout_s')
        if args.request:
            if out.text:
                out.say(f'holding the seat; asking for a run of {args.module}')
            request = await request_approval(
                client, args.module, setup, note=args.note, seconds=args.approval_wait,
                on_request=lambda r: out.say(f'request {r.get("id")}: waiting for a person\'s '
                                             'approval') if out.text else None)
            if out.text:
                out.say(f'request {request.get("id")}: approved by '
                        f'{request.get("approved_by")}')
    else:
        args.orphan_timeout_s = (await client.claim(args.name)).get('timeout_s')

    def progress(state: dict[str, Any]) -> None:
        if out.text:
            out.say(f'{state.get("run_id")}: {state.get("state")} ({state.get("phase")})')

    args.started = True
    try:
        result = await run_module(client, args.module, setup, proceed=args.proceed,
                                  timeout_s=args.run_timeout, on_state=progress)
    except TimeoutError as error:
        raise TimeoutError(f'{error}. {left_running(args.orphan_timeout_s)}') from None
    except ServiceError as error:
        # an approval voided, or the seat taken back, before the run started: exit 7
        raise (void_before_start(error, request) if request is not None else None) or error \
            from None
    if out.text:
        _say_outcome(out, result)
        if result['held']:
            out.say(left_running(args.orphan_timeout_s))
    else:
        found = {key: result[key] for key in ('module', 'run_id', 'held', 'end', 'checks',
                                              'record', 'outcome', 'outcome_from')}
        if request is not None:
            found['request'] = request
        if result['held']:
            found['left_running'] = {'orphan_timeout_s': args.orphan_timeout_s,
                                     'message': left_running(args.orphan_timeout_s)}
        out.json(found)
    if result['held']:
        return RUN_HELD
    return OK if (result['end'] or {}).get('outcome') == 'completed' else RUN_NOT_COMPLETED


def _say_outcome(out: _Out, result: dict[str, Any]) -> None:
    for check in result['checks'] or ():
        out.say(f'pre-run check {check.get("code")} ({check.get("severity")}): '
                f'{check.get("message")}')
    if result['held']:
        out.say(f'{result["module"]} {result["run_id"]}: held at the review hold; nothing '
                'drives at test level until it proceeds')
        return
    end = result['end'] or {}
    out.say(f'{result["module"]} {result["run_id"]}: {end.get("outcome")}: '
            f'{end.get("message")}')
    summary = result['outcome']
    if isinstance(summary, dict) and 'error' not in summary:
        within = summary.get('all_within')
        verdict = {True: 'all within', False: 'not all within', None: 'nothing judged'}
        out.say(f'against its tolerances: {verdict.get(within, within)}; '
                f'{summary.get("judged_on")}')
        full = summary.get('full_level_s')
        out.say(f'duration {summary.get("duration_s")} s'
                + ('' if full is None else f', at full level {full} s'))
    elif result['outcome_from'] == 'unreachable':
        out.say('the outcome summary is in the run folder\'s end.json, which is not on this '
                'computer')
    if result['record']:
        out.say(f'record: {result["record"]}')


async def _ops(client: Client, args: argparse.Namespace, out: _Out, **_: Any) -> int:
    operations = await client.catalog()
    if out.text:
        for operation in operations:
            out.say(f'{operation.get("id")}: {operation.get("title")}')
    else:
        out.json(operations)
    return OK


async def _op(client: Client, args: argparse.Namespace, out: _Out, *,
              params: dict[str, Any], **_: Any) -> int:
    out.json(await client.run_op(args.op, params, preview=True if args.preview else None))
    return OK


COMMANDS = {'state': _state, 'call': _call, 'batch': _batch, 'watch': _watch, 'claim': _claim,
            'release': _release, 'run': _run, 'ops': _ops, 'op': _op}


if __name__ == '__main__':
    sys.exit(main())
