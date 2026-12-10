"""The MCP server: the generated tools, each a call on one `hertzforge.client.Client`.

The adapter keeps one connection to the control service for as long as it runs, so a person can
hand the seat to it and the approvals it asks for stay its own. A tool call sends its method with
the tool's arguments as params and answers the result as JSON text; an error answer is the
service's error (`{"code","reason","message","detail","method"}`) with the tool call marked as an
error. A connection that has gone is opened again at the next call, and a seat this adapter held
is resumed with its lease (`Client.reconnect`).

Beside the generated tools there is one of the adapter's own, `events_read`: the events the
connection has received, from a sequence number of the adapter's own, waiting for one when
asked, so an agent sees a person's approval or a run's end without asking again and again.

Every call, answer and event can be written to a transcript, one JSON object per line with the
wall-clock time (`log`), as a record of what the agent asked and what the station answered.
"""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import json
import sys
import time
from collections import deque
from collections.abc import AsyncIterator, Iterable
from pathlib import Path
from typing import IO, Any

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from hertzforge.client import Client, ConnectionProblem, ServiceError
from hertzforge.client.__main__ import plain

from .tools import EVENTS_TOOL, MethodTool, load, method_tools

#: events kept for `events_read`; the oldest go first
EVENT_RING = 1000
#: the longest `events_read` waits, in seconds
EVENTS_WAIT_MAX_S = 60.0

EVENTS_SCHEMA: dict[str, Any] = {
    'type': 'object', 'additionalProperties': False,
    'properties': {
        'since': {'type': 'integer', 'minimum': 0,
                  'description': 'answer the events after this sequence number (default 0: '
                                 'every event kept)'},
        'topics': {'type': 'array', 'items': {'type': 'string'},
                   'description': 'topics or patterns such as seat.* (default: every event)'},
        'wait_s': {'type': 'number', 'minimum': 0, 'maximum': EVENTS_WAIT_MAX_S,
                   'description': 'when none is there yet, wait this long for one (default 0)'},
    }}


class Adapter:
    """The connection, its events and the transcript, behind the tools."""

    def __init__(self, client: Client, tools: Iterable[MethodTool],
                 log: IO[str] | None = None, interface: str | None = None) -> None:
        """Tools on `client`; `log`, when given, takes the transcript; `interface` is the
        interface version of the description the tools were made from."""
        self.client = client
        self.tools: dict[str, MethodTool] = {t.name: t for t in tools}
        self.log = log
        self.interface = interface
        self.events: deque[dict[str, Any]] = deque(maxlen=EVENT_RING)
        self.seq = 0
        self._arrived = asyncio.Condition()
        self._subscription: Any = None

    def _write(self, record: dict[str, Any]) -> None:
        if self.log is not None:
            self.log.write(json.dumps(plain({'at': time.time(), **record}),
                                      ensure_ascii=False) + '\n')
            self.log.flush()

    async def _event(self, event: Any) -> None:
        self.seq += 1
        record = {'n': self.seq, 'topic': event.topic, 'seq': event.seq,
                  'data': plain(event.data)}
        self.events.append(record)
        self._write({'event': record})
        async with self._arrived:
            self._arrived.notify_all()

    async def connect(self) -> None:
        """Open the connection (again, after a loss), resuming a seat it held; say on the
        standard error when the station's interface differs from the description's."""
        if self.client.connected:
            return
        if self.client.hello is None:
            hello = await self.client.open()
        else:
            hello = await self.client.reconnect(resume=True)
        if self._subscription is None:
            self._subscription = self.client.on((), self._event)
        self._write({'connected': hello.raw})
        if (self.interface and hello.interface
                and hello.interface.split('.')[0] != self.interface.split('.')[0]):
            print(f'hertzforge mcp: the station speaks interface {hello.interface}; the tools '
                  f'were made from {self.interface}', file=sys.stderr)

    async def call(self, name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        """Run the tool `name` with `arguments`."""
        if name == EVENTS_TOOL:
            return _text(await self.read_events(**arguments))
        tool = self.tools.get(name)
        if tool is None:
            return _text({'code': 'unknown_tool', 'message': f'no tool {name}'}, error=True)
        self._write({'call': tool.method, 'params': arguments})
        try:
            await self.connect()
            if tool.method == 'session.claim':
                # through the library, so the lease is kept for a resume after a loss
                result = await self.client.claim(arguments.get('name'), arguments.get('lease'))
            else:
                result = await self.client.call(tool.method, arguments)
        except ServiceError as error:
            self._write({'error': error.to_dict()})
            return _text(error.to_dict(), error=True)
        except (ConnectionProblem, OSError) as error:
            answer = {'code': 'connection', 'reason': None, 'message': str(error),
                      'detail': {}, 'method': tool.method}
            self._write({'error': answer})
            return _text(answer, error=True)
        self._write({'result': plain(result), 'method': tool.method})
        return _text(result)

    async def read_events(self, since: int = 0, topics: list[str] | None = None,
                          wait_s: float = 0.0) -> dict[str, Any]:
        """The events kept after `since` whose topics match, waiting up to `wait_s` for one;
        `next` is the sequence number to ask from next time."""
        patterns = tuple(topics or ())
        wait_s = max(0.0, min(float(wait_s), EVENTS_WAIT_MAX_S))

        def found() -> list[dict[str, Any]]:
            return [e for e in self.events if e['n'] > since and (
                not patterns or any(fnmatch.fnmatchcase(e['topic'], p) for p in patterns))]

        with contextlib.suppress(ConnectionProblem, OSError):
            await self.connect()
        deadline = time.monotonic() + wait_s
        async with self._arrived:
            while not (events := found()) and (left := deadline - time.monotonic()) > 0:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._arrived.wait(), left)
        return {'events': events, 'next': self.seq, 'connected': self.client.connected}


def _text(value: Any, error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type='text', text=json.dumps(plain(value),
                                                                ensure_ascii=False))],
        is_error=error)


def tool_list(adapter: Adapter) -> list[types.Tool]:
    """The tools as MCP lists them: the generated ones, then `events_read`."""
    tools = [types.Tool(name=t.name, title=t.method, description=t.description,
                        input_schema=t.input_schema,
                        annotations=types.ToolAnnotations(read_only_hint=t.read_only))
             for t in adapter.tools.values()]
    tools.append(types.Tool(
        name=EVENTS_TOOL, title='events',
        description='The events this connection has received (seat requests and approvals, '
                    'run states, session changes), each with a sequence number n of the '
                    'adapter\'s own; answers {"events","next","connected"}. Ask again from '
                    'next to see only new ones.',
        input_schema=EVENTS_SCHEMA, annotations=types.ToolAnnotations(read_only_hint=True)))
    return tools


def build(client: Client, interface_path: str | Path | None = None, only: Iterable[str] = (),
          log: IO[str] | None = None) -> tuple[Server[Any], Adapter]:
    """The MCP server on `client`, with its tools made from the description, and its
    `Adapter`. The connection opens when the server starts (and at the first call if it could
    not then)."""
    interface, schema = load(interface_path)
    adapter = Adapter(client, method_tools(interface, schema, only), log,
                      interface=interface.get('interface'))
    listed = tool_list(adapter)

    @contextlib.asynccontextmanager
    async def lifespan(_: Server[Any]) -> AsyncIterator[dict[str, Any]]:
        try:
            await adapter.connect()
        except (ConnectionProblem, OSError) as error:
            print(f'hertzforge mcp: {error}; trying again at the first call', file=sys.stderr)
        try:
            yield {}
        finally:
            await client.close()

    async def list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
        return types.ListToolsResult(tools=listed)

    async def call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        return await adapter.call(params.name, dict(params.arguments or {}))

    server: Server[Any] = Server(
        'hertzforge', title='Hertzforge control service',
        instructions='Each tool sends one sds/1 method to the Hertzforge control service and '
                     'answers its result. An agent client never claims the seat: a person hands '
                     'it over, and a run starts only after a person approves it (seat_request).',
        lifespan=lifespan, on_list_tools=list_tools, on_call_tool=call_tool)
    return server, adapter


async def serve(client: Client, interface_path: str | Path | None = None,
                only: Iterable[str] = (), log: IO[str] | None = None) -> None:
    """Serve the tools over this process's standard input and output until the input ends."""
    server, _ = build(client, interface_path, only, log)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())
