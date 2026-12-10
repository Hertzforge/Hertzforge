"""The reference client: an agent client with no model, for a whole approved Random test.

It connects to the station's agent listener with its own certificate, waits for a person to hand
it the seat, asks for a run of the setup it was given and waits for a person's approval, then
runs it. At the review hold after system identification it reads the identification's coherence
and proceeds only when its mean over the band reaches the threshold; otherwise, or when no
coherence comes, it stops the run there, before anything drives at test level. It ends by reading
the run's outcome. It runs Random setups only, and only with the review hold on: a setup that
would go to test level without the hold is refused before anything is asked.

    python reference_client.py --setup random.json --coherence 0.9 \\
        --url wss://<station>:8794/ --cert agent_cert.pem --key agent_key.pem \\
        --server-cert station_cert.pem

The address and the certificates fall back on HERTZFORGE_URL, HERTZFORGE_CLIENT_CERT,
HERTZFORGE_CLIENT_KEY and HERTZFORGE_SERVER_CERT. It connects only to the agent listener: with no
wss:// address, certificate and key it refuses to start, and it never falls back on the people's
listener. It writes one JSON document to the standard
output, and its progress to the standard error. Exit status: 0 the run completed; 1 the service
answered with an error; 2 usage; 3 not reached or the connection was lost; 4 the run ended other
than completed (also when it went on past the hold with no decision, which this client then
stops); 5 the coherence was under the threshold, so the run was stopped at the hold; 6 no answer
in time (no coherence at the hold: the run was stopped there); 7 the request was declined or
voided.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import sys
from pathlib import Path
from typing import Any

import numpy as np

from hertzforge.client import (
    Client,
    ConnectionProblem,
    NotApproved,
    ServiceError,
    check_agent_listener,
    run_approved,
)
from hertzforge.client.__main__ import plain

OK, SERVICE_ERROR, USAGE, CONNECTION, NOT_COMPLETED, LOW_COHERENCE, TIMED_OUT, NOT_APPROVED = \
    range(8)
#: the module this client runs
MODULE = 'random'
#: how long to wait for the identification's coherence at the hold, in seconds
COHERENCE_WAIT_S = 30.0
#: a Random setup's members (the service refuses any other), and those it must have
RANDOM_MEMBERS = frozenset({'title', 'profile', 'acquisition', 'schedule', 'control', 'limits',
                            'feasibility', 'record', 'article', 'operator', 'notes',
                            'specification'})
RANDOM_REQUIRED = ('title', 'profile', 'acquisition', 'schedule')
#: phases of a run driving at test level
TEST_LEVEL = ('engaged', 'full_level')


def check_setup(setup: Any) -> None:
    """Refuse (`ValueError`) a setup this client must not run: one that is not a Random setup,
    or one with the review hold after identification switched off, which would go to test
    level without the coherence gate."""
    if not isinstance(setup, dict):
        raise ValueError('the setup is not a JSON object')  # noqa: TRY004 - a usage error
    missing = [m for m in RANDOM_REQUIRED if m not in setup]
    other = sorted(set(setup) - RANDOM_MEMBERS)
    if missing or other or not isinstance(setup.get('profile'), dict) or (
            'breakpoints' not in setup['profile']):
        said = '; '.join(filter(None, [
            f'missing {", ".join(missing)}' if missing else '',
            f'members Random has not: {", ".join(other)}' if other else '',
            'no profile breakpoints' if not missing and not other else '']))
        raise ValueError(f'the setup is not a Random setup ({said}); this client runs Random '
                         'tests only')
    control = setup.get('control') or {}
    if control.get('review_after_sysid', True) is not True:
        raise ValueError('the setup switches the review hold off (control.review_after_sysid '
                         'false); this client proceeds only from the hold, on its coherence '
                         'gate, so it does not run a setup without it')


def say(text: str) -> None:
    """Progress, on the standard error."""
    print(f'reference client: {text}', file=sys.stderr, flush=True)


async def coherence_at_hold(client: Client, wait_s: float = COHERENCE_WAIT_S
                            ) -> dict[str, Any]:
    """The identification's coherence at the review hold: `{"mean","min","lines"}` over the
    band's lines that have a value. It subscribes this connection to the coherence plot (the
    service sends one frame at once when the run has streamed), reads it, and returns the
    connection to its default subscription."""
    stream = client.events('random.data')
    try:
        await client.call('random.subscribe',
                          {'rate_hz': 2, 'plots': [{'id': 'coherence', 'quantity': 'coherence'}]})
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait_s
        while (left := deadline - loop.time()) > 0:
            event = await stream.next(left)
            if event is None:
                break
            values = _measured(event.data)
            if values is not None and values.size:
                return {'mean': float(values.mean()), 'min': float(values.min()),
                        'lines': int(values.size)}
        raise TimeoutError(f'no coherence came within {wait_s:g} s at the review hold')
    finally:
        stream.close()
        await client.call('random.subscribe', {'default': True})


def _measured(data: Any) -> np.ndarray | None:
    """The measured coherence series of a `random.data` frame, finite values only."""
    for plot in (data or {}).get('plots') or ():
        if plot.get('id') != 'coherence':
            continue
        for view in plot.get('views') or ():
            for series in view.get('series') or ():
                if series.get('role') == 'measured' and series.get('y') is not None:
                    y = np.asarray(series['y'], dtype=float)
                    return y[np.isfinite(y)]
    return None


async def run(client: Client, setup: dict[str, Any], threshold: float, *, note: str | None,
              seat_wait_s: float, approval_wait_s: float,
              run_timeout_s: float | None) -> tuple[int, dict[str, Any]]:
    """The whole test on `client`'s connection; answers (the exit status, the summary)."""
    found: dict[str, Any] = {'threshold': threshold, 'coherence': None, 'proceeded': False}

    async def decide(c: Client, state: dict[str, Any]) -> bool:
        found['decided'] = True
        try:
            found['coherence'] = await coherence_at_hold(c)
        except TimeoutError as error:
            found['coherence_error'] = str(error)
            say(f'held for review; {error}: stopping the run')
            return False
        found['proceeded'] = found['coherence']['mean'] >= threshold
        say(f'held for review; mean coherence {found["coherence"]["mean"]:.3f} on '
            f'{found["coherence"]["lines"]} lines, threshold {threshold:g}: '
            + ('proceeding' if found['proceeded'] else 'stopping the run'))
        return found['proceeded']

    stops: list[asyncio.Task[Any]] = []

    def follow(state: dict[str, Any]) -> None:
        say(f'{state.get("run_id")}: {state.get("state")} ({state.get("phase")})')
        if (state.get('phase') in TEST_LEVEL and not found.get('decided') and not stops):
            # past the hold with no decision of this client's: never at test level unasked
            found['stopped'] = 'the run went on past the review hold before it was decided'
            say(found['stopped'] + ': stopping it')
            stops.append(asyncio.ensure_future(client.call(f'{MODULE}.stop')))

    def asked(request: dict[str, Any]) -> None:
        say(f'request {request.get("id")} sent; waiting for a person\'s approval')

    say('waiting for a person to hand over the seat')
    result = await run_approved(
        client, MODULE, setup, note=note, seat_wait_s=seat_wait_s,
        approval_wait_s=approval_wait_s, proceed=decide, on_request=asked,
        timeout_s=run_timeout_s, on_state=follow)
    for stop in stops:
        with contextlib.suppress(ServiceError):
            await stop
    found['request'] = (result.get('request') or {}).get('id')
    if result['held']:
        # under the threshold: stop at the hold, where nothing drives at test level
        await client.call('random.stop')
        state = await _until_finished(client, run_timeout_s)
        found.update(run_id=state.get('run_id'), end=state.get('end'),
                     record=(state.get('record') or {}).get('folder'), outcome=None)
        return (TIMED_OUT if found['coherence'] is None else LOW_COHERENCE), found
    found.update(run_id=result['run_id'], end=result['end'], record=result['record'],
                 outcome=result['outcome'], outcome_from=result['outcome_from'])
    completed = (result['end'] or {}).get('outcome') == 'completed'
    return (OK if completed and not stops else NOT_COMPLETED), found


async def _until_finished(client: Client, timeout_s: float | None) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    deadline = None if timeout_s is None else loop.time() + timeout_s
    while True:
        state = await client.call(f'{MODULE}.state')
        if state.get('state') == 'finished':
            return state
        if deadline is not None and loop.time() > deadline:
            raise TimeoutError(f'the run had not ended {timeout_s:g} s after its stop')
        await asyncio.sleep(0.2)


def parser() -> argparse.ArgumentParser:
    """The command line."""
    top = argparse.ArgumentParser(
        prog='reference_client',
        description='A scripted agent client with no model: a whole approved Random test, '
                    'proceeding at the review hold when the identification\'s coherence '
                    'reaches a threshold.')
    top.add_argument('--setup', required=True, help='the Random setup, a JSON file')
    top.add_argument('--coherence', type=float, default=0.9,
                     help='the mean coherence the identification must reach to proceed '
                          '(0 to 1, default 0.9)')
    top.add_argument('--note', default='Requested by the reference client.',
                     help='a note for the person who approves')
    top.add_argument('--url', help='the agent listener, wss://... (default $HERTZFORGE_URL; '
                                   'required)')
    top.add_argument('--cert', help='this client\'s certificate (default '
                                    '$HERTZFORGE_CLIENT_CERT; required)')
    top.add_argument('--key', help='its key (default $HERTZFORGE_CLIENT_KEY; required)')
    top.add_argument('--server-cert', help='the station\'s certificate, the only one trusted '
                                           '(default $HERTZFORGE_SERVER_CERT)')
    top.add_argument('--seat-wait', type=float, default=300.0,
                     help='seconds to wait for the seat (default 300)')
    top.add_argument('--approval-wait', type=float, default=600.0,
                     help='seconds to wait for the approval (default 600)')
    top.add_argument('--run-timeout', type=float, help='seconds the run may take')
    return top


def main(argv: list[str] | None = None) -> int:
    """Run the reference client on `argv`; answers the exit status."""
    top = parser()
    args = top.parse_args(argv)
    if not 0 <= args.coherence <= 1:
        top.error('--coherence is from 0 to 1')
    try:
        setup = json.loads(Path(args.setup).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        top.error(f'--setup: {error}')
    try:
        check_setup(setup)
    except ValueError as error:
        top.error(str(error))
    env = os.environ.get
    tls = {'cert': args.cert or env('HERTZFORGE_CLIENT_CERT') or None,
           'key': args.key or env('HERTZFORGE_CLIENT_KEY') or None,
           'server_cert': args.server_cert or env('HERTZFORGE_SERVER_CERT') or None}
    try:
        url = check_agent_listener(args.url or env('HERTZFORGE_URL'), tls['cert'], tls['key'])
    except ValueError as error:
        top.error(str(error))

    async def whole() -> tuple[int, dict[str, Any]]:
        async with Client(url, service='control', **tls) as client:
            return await run(client, setup, args.coherence, note=args.note,
                             seat_wait_s=args.seat_wait, approval_wait_s=args.approval_wait,
                             run_timeout_s=args.run_timeout)

    try:
        code, found = asyncio.run(whole())
    except NotApproved as error:
        code, found = NOT_APPROVED, {'error': error.to_dict()}
    except ServiceError as error:
        code, found = SERVICE_ERROR, {'error': error.to_dict()}
    except TimeoutError as error:
        code, found = TIMED_OUT, {'error': {'code': 'timeout', 'message': str(error)}}
    except (ConnectionProblem, OSError) as error:
        code, found = CONNECTION, {'error': {'code': 'connection', 'message': str(error)}}
    except ValueError as error:          # TLS options that cannot make a connection
        code, found = USAGE, {'error': {'code': 'usage', 'message': str(error)}}
    print(json.dumps(plain(found), indent=1, ensure_ascii=False), flush=True)
    return code


if __name__ == '__main__':
    sys.exit(main())
