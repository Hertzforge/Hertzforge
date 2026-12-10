"""An agent client's approved run, in one connection: wait for the seat, ask, wait for a person's
approval, run.

An agent client never claims the seat; a person hands it over (`seat.hand_off`), and the
approvals it asks for belong to that hand-off of that connection, so the whole path runs on one
connection (`schema/PROTOCOL.md`, "Approvals"). `run_approved` does it end to end:
`wait_for_seat`, then `request_approval` (a `seat.request` naming the setup, then the person's
answer), then `runs.run_module` on the same setup, which passes as the person approved it.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any

from .core import Client, ConnectionProblem, Event
from .runs import Proceed, module, run_module


class NotApproved(Exception):
    """The request was not approved: `reason` is `declined` (a person said no, `detail` has
    their reason) or `void` (the approvals were voided: the setup, the table or the station
    changed, or the hand-off ended), and `request` is the request as it was asked."""

    def __init__(self, reason: str, message: str, request: Mapping[str, Any],
                 detail: Mapping[str, Any] | None = None) -> None:
        """Say why the request `request` was not approved."""
        super().__init__(message)
        self.reason: str = reason
        self.message: str = message
        self.request: dict[str, Any] = dict(request)
        self.detail: dict[str, Any] = dict(detail or {})

    def to_dict(self) -> dict[str, Any]:
        """The refusal as `ServiceError.to_dict` spells an error."""
        return {'code': 'not_approved', 'reason': self.reason, 'message': self.message,
                'detail': {**self.detail, 'request': self.request.get('id')}, 'method': None}


async def wait_for_seat(client: Client, seconds: float) -> dict[str, Any]:
    """Wait until this connection holds the seat (a person handed it over), at most `seconds`;
    answers its `session.state`. `TimeoutError` when it is not handed over in time,
    `ConnectionProblem` when the connection goes."""
    stream = client.events('session.changed')
    try:
        state = await client.session_state()
        deadline = time.monotonic() + seconds
        while state.get('role') != 'controller':
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError(f'the seat was not handed to this connection in {seconds:g} s')
            event = await stream.next(left)
            if event is None and not client.connected:
                raise ConnectionProblem(f'the connection to {client.url} closed')
            if event is not None and (event.data or {}).get('role') == 'controller':
                state = await client.session_state()
        return state
    finally:
        stream.close()


async def request_approval(client: Client, name: str, setup: Mapping[str, Any], *,
                           note: str | None = None, seconds: float = 600.0,
                           on_request: Callable[[dict[str, Any]], Any] | None = None,
                           poll_s: float = 1.0) -> dict[str, Any]:
    """Ask a person to approve a run of the module `name` (as `runs.module` names it) on
    `setup` (`seat.request`) and wait for the
    answer, at most `seconds`. Answers the approved request. `on_request` is called with the
    request as the service answered it (its `id` is what a person approves). Raises
    `NotApproved` when it is declined or voided, `TimeoutError` when nobody answers in time.
    The answer is followed by its event, and `session.state`'s `requests` read every `poll_s`
    seconds as well."""
    stream = client.events('seat.approved', 'seat.declined', 'seat.approval_void')
    try:
        # the service names a module by the prefix of its methods (`shock`, not
        # `classical_shock`)
        request = await client.seat_request(module(name).prefix, setup, note)
        if on_request is not None:
            on_request(request)
        rid = request['id']
        deadline = time.monotonic() + seconds
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError(f'request {rid} was not answered in {seconds:g} s')
            event = await stream.next(min(left, poll_s))
            if event is not None:
                answered = _answer(event, rid, request)
                if answered is not None:
                    return answered
                continue
            if not client.connected:
                raise ConnectionProblem(f'the connection to {client.url} closed')
            # a missed event: the request's state as the session has it
            state = await client.session_state()
            found = [r for r in state.get('requests') or () if r.get('id') == rid]
            if found and found[0].get('state') == 'approved':
                return found[0]
            if not found:
                raise NotApproved('void', f'request {rid} is no longer standing', request)
    finally:
        stream.close()


def _answer(event: Event, rid: str, request: dict[str, Any]) -> dict[str, Any] | None:
    data = event.data if isinstance(event.data, dict) else {}
    if event.topic == 'seat.approved' and data.get('id') == rid:
        return data.get('request') or request
    if event.topic == 'seat.declined' and data.get('id') == rid:
        raise NotApproved('declined', f'request {rid} was declined by {data.get("by")}'
                          + (f': {data["reason"]}' if data.get('reason') else ''),
                          request, {'by': data.get('by'), 'why': data.get('reason')})
    if event.topic == 'seat.approval_void' and rid in (data.get('ids') or ()):
        raise NotApproved('void', f'request {rid} was voided: {data.get("reason")}', request,
                          {'by': data.get('by'), 'why': data.get('reason')})
    return None


async def run_approved(client: Client, name: str, setup: Mapping[str, Any], *,
                       note: str | None = None, seat_wait_s: float = 300.0,
                       approval_wait_s: float = 600.0, proceed: bool | Proceed = False,
                       on_request: Callable[[dict[str, Any]], Any] | None = None,
                       **run_options: Any) -> dict[str, Any]:
    """A whole approved run on one connection: wait for the seat (`seat_wait_s`), ask for a
    run of the module `name` on `setup` and wait for a person's approval (`approval_wait_s`),
    then configure, start and follow it (`runs.run_module`, with `proceed` and `run_options`).
    Answers `run_module`'s result with `request`, the approved request, added."""
    await wait_for_seat(client, seat_wait_s)
    approved = await request_approval(client, name, setup, note=note,
                                      seconds=approval_wait_s, on_request=on_request)
    result = await run_module(client, name, setup, proceed=proceed, **run_options)
    return {**result, 'request': approved}
