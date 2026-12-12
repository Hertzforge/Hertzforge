"""Whether an agent client holds the station's seat, asked of the control service.

On the control service an agent client that does not hold the seat may only read
(`schema/PROTOCOL.md`, "Agent Seat"). The analysis service holds no seat of its own, so it asks
the control service, on its people's listener on this computer, who holds the seat:
`session.state` names the holder (`controller.name`, the installed client's name) and, while an
agent holds it, `holder_kind` "agent" and the `level` it holds now (already at most the site's
and the client's ceilings). An agent holds the seat when the holder is an agent by its name.

The question is asked for each request an agent makes above Observe, over one connection kept
open, so a seat taken back is seen at the next request. When the control service cannot be
reached (it is not running, or does not answer within `timeout` seconds) nobody can say: the
answer is None, and the caller refuses what writes. A failed connection is tried again at most
once every `retry_s` seconds, so a request is never held for long when the control service is
away.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

log = logging.getLogger(__name__)

#: the control service's people's listener on this computer
CONTROL_URL = 'ws://127.0.0.1:8792/'


class SeatLease:
    """Asks the control service at `url` who holds the seat."""

    def __init__(self, url: str = CONTROL_URL, *, timeout: float = 2.0,
                 retry_s: float = 2.0) -> None:
        """Describe the question; nothing is opened until it is first asked."""
        self.url: str = url
        self.timeout: float = timeout
        self.retry_s: float = retry_s
        self._client: Any = None
        self._next_try = 0.0
        self._lock = asyncio.Lock()

    async def standing(self, name: str) -> tuple[bool | None, int | None]:
        """(holds, level) for the installed client `name`: whether it holds the seat and the
        level it holds it at; (None, None) when the control service cannot say."""
        from hertzforge.client import ConnectionProblem, ServiceError
        async with self._lock:
            client = await self._open()
            if client is None:
                return None, None
            try:
                state = await client.call('session.state', timeout=self.timeout)
            except (ConnectionProblem, ServiceError, TimeoutError, OSError) as error:
                log.info('the control service did not say who holds the seat: %s', error)
                await self._drop()
                return None, None
        if not isinstance(state, dict):
            return None, None
        controller = state.get('controller')
        level = state.get('level')
        if (state.get('holder_kind') == 'agent' and isinstance(controller, dict)
                and controller.get('name') == name and isinstance(level, int)
                and not isinstance(level, bool)):
            return True, level
        return False, None

    async def _open(self) -> Any:
        from hertzforge.client import Client, ConnectionProblem
        if self._client is not None and self._client.connected:
            return self._client
        await self._drop()
        if time.monotonic() < self._next_try:
            return None
        self._next_try = time.monotonic() + self.retry_s
        client = Client(self.url, service='control', timeout=self.timeout,
                        open_timeout=self.timeout)
        try:
            await client.open()
        except (ConnectionProblem, OSError, TimeoutError) as error:
            log.info('the control service at %s cannot be reached: %s', self.url, error)
            await client.close()
            return None
        self._client = client
        return client

    async def _drop(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            try:
                await client.close()
            except Exception as error:  # noqa: BLE001 - a connection already gone closes as it can
                log.debug('closing the connection to the control service: %s', error)

    async def close(self) -> None:
        """Close the connection to the control service."""
        async with self._lock:
            await self._drop()
