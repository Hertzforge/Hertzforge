"""A control module's test run, from its setup to its end, through `Client`.

Every control module is driven the same way over the protocol: configure with the setup, start,
follow the state to the end, and read how it ended. `MODULES` names each module's methods (most
follow `<prefix>.configure {"config"}`, `<prefix>.start`, `<prefix>.state`; MIMO Random takes
`mimo_random.setup {"setup"}` and reports `mimo_random.status`).

At the review hold (state `review`) the run waits for a person or a program to proceed; the
pre-run checks are in the state's `feasibility.checks` there. `run_module` proceeds only when
asked to, and otherwise answers with the run still held.

The outcome summary is in the run folder's `end.json` (`docs/run-folder.md`, "The Outcome"),
which the service writes after the end. The client reads it when the folder the state names is
on this computer. From another computer it asks the service (`run.outcome`, which reads the
record's `end.json` on the station); a service without that method leaves the summary
unreachable, and the result says so.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .core import Client, Event, ServiceError


@dataclass(frozen=True)
class Module:
    """How one control module is driven: the prefix of its methods, its configure method and
    the param that carries the setup, and the method (and event topic) of its state."""

    name: str
    prefix: str
    configure: str = 'configure'
    setup_param: str = 'config'
    state: str = 'state'

    def method(self, verb: str) -> str:
        """The full name of one of the module's methods, such as `random.start`."""
        return f'{self.prefix}.{verb}'


#: every control module by the name its run's manifest gives its test
MODULES: dict[str, Module] = {m.name: m for m in (
    Module('random', 'random'),
    Module('sine', 'sine'),
    Module('mixed', 'mixed'),
    Module('classical_shock', 'shock'),
    Module('srs', 'srs'),
    Module('twr', 'twr'),
    Module('explorer', 'explorer'),
    Module('recorder', 'recorder'),
    Module('playback', 'playback'),
    Module('modal_test', 'modal_test'),
    Module('mimo_random', 'mimo_random', configure='setup', setup_param='setup',
           state='status'),
    Module('mimo_sine', 'mimo_sine'),
    Module('mimo_shock', 'mimo_shock'),
    Module('mimo_twr', 'mimo_twr'),
    Module('mimo_mixed', 'mimo_mixed'),
)}
#: the states of a run before its start
BEFORE_START = ('unconfigured', 'configured')
#: method prefixes that are not a module's name, so `shock` finds Classical Shock
ALIASES = {'shock': 'classical_shock'}


def module(name: str) -> Module:
    """The module named `name` (its manifest name, or its method prefix)."""
    found = MODULES.get(ALIASES.get(name, name))
    if found is None:
        raise ValueError(f'no control module {name!r}; the modules are '
                         f'{", ".join(sorted(MODULES))}')
    return found


def read_outcome(state: Mapping[str, Any], wait_s: float = 10.0) -> tuple[Any, str]:
    """(the outcome summary in the run folder's `end.json`, where it came from). `where` is
    `end.json` when it was read, `no_record` when the state names no folder, and `unreachable`
    when the folder is not on this computer or its `end.json` did not appear within
    `wait_s`."""
    folder = (state.get('record') or {}).get('folder')
    if not folder:
        return None, 'no_record'
    if not Path(folder).is_dir():
        return None, 'unreachable'          # another computer's folder: nothing to wait for
    path = Path(folder) / 'end.json'
    deadline = time.monotonic() + wait_s
    while True:
        try:
            return json.loads(path.read_text(encoding='utf-8')).get('outcome'), 'end.json'
        except (OSError, ValueError):
            if time.monotonic() >= deadline:
                return None, 'unreachable'
        time.sleep(0.1)


def checks_of(state: Mapping[str, Any]) -> list[Any] | None:
    """The pre-run checks the state carries (`feasibility.checks`), or None before them."""
    feasibility = state.get('feasibility')
    if isinstance(feasibility, Mapping):
        return feasibility.get('checks')
    return None


#: a decision at the review hold: called with the client and the held state, true to proceed
Proceed = Callable[[Client, dict[str, Any]], Awaitable[bool] | bool]


async def run_module(client: Client, name: str, setup: Mapping[str, Any], *,
                     proceed: bool | Proceed = False, poll_s: float = 1.0,
                     timeout_s: float | None = None,
                     on_state: Callable[[dict[str, Any]], Any] | None = None,
                     outcome_wait_s: float = 10.0) -> dict[str, Any]:
    """Configure module `name` with `setup`, start it and follow it to its end.

    The connection must hold control. At the review hold the run proceeds when `proceed` is
    true, or when it is a function (`Proceed`) and answers true for the held state; otherwise
    the call answers there, with the run still held (`held` true). `on_state`
    is called with each new state. The state is followed by its event, and read every `poll_s`
    seconds as well, so a missed event costs no more than that. `timeout_s` bounds the whole
    follow (`TimeoutError`). Neither a hold nor a timeout stops the run, and this call does not
    close the connection; when the caller closes it, control goes back, and unless a client
    takes control within the service's timeout (`timeout_s` of `session.state`), the service
    ends a live run with its controlled stop (`safe_stop`).

    Answers `{"module","run_id","configured","state","end","held","checks","record",
    "outcome","outcome_from"}`: the configure result, the last state, its `end`, whether the
    run was left at the review hold, the pre-run checks, the run folder, and the outcome
    summary with where it came from (`read_outcome`; when the folder is on another computer,
    `outcome_from_service`, which asks the service, and `outcome_from` is `run.outcome`)."""
    m = module(name)
    stream = client.events(m.method(m.state))
    try:
        configured = await client.call(m.method(m.configure), {m.setup_param: dict(setup)})
        state = await client.call(m.method('start'))
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        proceeded = False
        last_seen: tuple[Any, Any] | None = None
        while True:
            key = (state.get('state'), state.get('phase'))
            if key != last_seen and on_state is not None:
                on_state(state)
            last_seen = key
            if state.get('state') == 'finished':
                break
            if state.get('state') == 'review' and not proceeded:
                if not await _decide(proceed, client, state):
                    return _result(m, configured, state, held=True, outcome=(None, 'held'))
                proceeded = True
                state = await client.call(m.method('proceed'))
                continue
            if deadline is not None and time.monotonic() > deadline:
                raise TimeoutError(f'{m.name}: the run had not ended after {timeout_s:g} s '
                                   f'(state {state.get("state")}, phase {state.get("phase")})')
            event: Event | None = await stream.next(poll_s)
            if (event is not None and isinstance(event.data, dict)
                    and event.data.get('run_id') == state.get('run_id')
                    and event.data.get('state') not in BEFORE_START
                    and not (proceeded and event.data.get('state') == 'review')):
                # events sent before an answer can arrive after it: the configure's after the
                # start's, the hold's after a poll that saw it. A started run never goes back
                # to being configured (a reset is a new run), nor to a hold it has left.
                state = event.data
            else:
                state = await client.call(m.method(m.state))
        outcome = await asyncio.to_thread(read_outcome, state, outcome_wait_s)
        if outcome[1] == 'unreachable':
            outcome = await outcome_from_service(client, m, state, outcome_wait_s)
        return _result(m, configured, state, held=False, outcome=outcome)
    finally:
        stream.close()


async def _decide(proceed: bool | Proceed, client: Client, state: dict[str, Any]) -> bool:
    if not callable(proceed):
        return bool(proceed)
    answer = proceed(client, state)
    if inspect.isawaitable(answer):
        answer = await answer
    return bool(answer)


async def outcome_from_service(client: Client, m: Module, state: Mapping[str, Any],
                               wait_s: float = 10.0) -> tuple[Any, str]:
    """(the outcome summary, where it came from) as the service reads the record's `end.json`
    on the station (`run.outcome`), for a run folder this computer cannot reach: `run.outcome`
    when the record of the run `state` names has ended within `wait_s`, else `unreachable`
    (as also from a service without `run.outcome`)."""
    folder = (state.get('record') or {}).get('folder')
    deadline = time.monotonic() + wait_s
    while True:
        try:
            answer = await client.run_outcome(m.prefix)
        except ServiceError:
            return None, 'unreachable'
        if answer.get('folder') == folder and answer.get('complete'):
            return (answer.get('end') or {}).get('outcome'), 'run.outcome'
        if time.monotonic() >= deadline:
            return None, 'unreachable'
        await asyncio.sleep(0.1)


def _result(m: Module, configured: Any, state: dict[str, Any], *, held: bool,
            outcome: tuple[Any, str]) -> dict[str, Any]:
    return {'module': m.name, 'run_id': state.get('run_id'), 'configured': configured,
            'state': state, 'end': state.get('end'), 'held': held, 'checks': checks_of(state),
            'record': (state.get('record') or {}).get('folder'), 'outcome': outcome[0],
            'outcome_from': outcome[1]}
