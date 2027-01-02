"""The MCP server: the generated tools, each a call on one `hertzforge.client.Client`.

The client's service says which the tools are of: the control service, or the analysis service,
which has no seat to hand over and keeps the open project on the connection.

The adapter keeps one connection to the service for as long as it runs, so a person can
hand the seat to it and the approvals it asks for stay its own. A tool call sends its method with
the tool's arguments as params and answers the result as JSON text; an error answer is the
service's error (`{"code","reason","message","detail","method"}`) with the tool call marked as an
error.

When a person hands the seat to the adapter's connection, the adapter learns the seat's lease
(`session.claim` while it holds the seat, as the protocol has an agent do). When the connection
drops, it opens it again at once and resumes the seat with that lease, within the service's
timeout, without waiting for a tool call.

Beside the generated tools there is one of the adapter's own, `events_read`: the events the
connection has received, from a sequence number of the adapter's own, waiting for one when
asked, so an agent sees a person's approval or a run's end without asking again and again. Live
data (`*.live`, `*.data`) is kept apart from the rest, in a smaller ring, so it never pushes a
seat or approval event out.

Beside the tools, the adapter serves the agent playbook (`skills`), read-only: every file of each
skill as a `skill://` resource, and `skills/list` and `skills/get` as the MCP skills extension
has them, with the extension declared in the server's capabilities.

Every call, answer and event can be written to a transcript (`Transcript`), one JSON object per
line with the wall-clock time, as a record of what the agent asked and what the station
answered. Leases and other secrets are written as `[redacted]`, live data only as counts by
topic, and the file is rotated at a size.
"""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import json
import os
import sys
import time
from collections import Counter, deque
from collections.abc import AsyncIterator, Iterable, Mapping
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import IO, Any

from . import check_sdk

try:
    check_sdk(version('mcp'))
except PackageNotFoundError:
    pass                            # then the import below says the SDK is missing

from mcp import MCPError, types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from hertzforge.client import Client, ConnectionProblem, ServiceError
from hertzforge.client.__main__ import plain
from hertzforge.io.atomic import once_free

from . import skills as skill_files
from .tools import EVENTS_TOOL, MethodTool, analysis_tools, load, method_tools

#: events kept for `events_read`, other than live data; the oldest go first
EVENT_RING = 1000
#: live data events kept for `events_read`, apart from the others
LIVE_RING = 100
#: the topics of live data, sent many times a second
LIVE_TOPICS = ('*.live', '*.data')
#: the longest `events_read` waits, in seconds
EVENTS_WAIT_MAX_S = 60.0
#: how often a dropped connection is tried again, in seconds
RECONNECT_S = 0.25
#: the transcript's size at which it is rotated to `<file>.1`, in bytes
TRANSCRIPT_MAX_BYTES = 16 * 1024 * 1024
#: members written as `[redacted]` in the transcript, and the endings that mark one
SECRET_MEMBERS = frozenset({'lease', 'token', 'password', 'secret', 'api_key', 'authorization'})
SECRET_ENDINGS = ('_lease', '_token', '_password', '_secret')
REDACTED = '[redacted]'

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


def is_live(topic: str) -> bool:
    """Whether `topic` is live data (`LIVE_TOPICS`)."""
    return any(fnmatch.fnmatchcase(topic, p) for p in LIVE_TOPICS)


def redact(value: Any) -> Any:
    """`value` with every secret member's value (`SECRET_MEMBERS`, `SECRET_ENDINGS`) replaced by
    `[redacted]`, at any depth."""
    if isinstance(value, Mapping):
        return {k: (REDACTED if v is not None and _secret(str(k)) else redact(v))
                for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    return value


def _secret(name: str) -> bool:
    name = name.lower()
    return name in SECRET_MEMBERS or name.endswith(SECRET_ENDINGS)


class Transcript:
    """The transcript file: one JSON object per line, secrets redacted, rotated to
    `<file>.1` once it passes `max_bytes`."""

    def __init__(self, path: str | Path, max_bytes: int = TRANSCRIPT_MAX_BYTES) -> None:
        """Append to `path`."""
        self.path: Path = Path(path)
        self.max_bytes: int = max_bytes
        self._file: IO[str] = open(self.path, 'a', encoding='utf-8')  # noqa: SIM115 - kept

    def write(self, record: Mapping[str, Any]) -> None:
        """Write one record, with the time."""
        self._file.write(json.dumps(redact(plain({'at': time.time(), **record})),
                                    ensure_ascii=False) + '\n')
        self._file.flush()
        if self._file.tell() >= self.max_bytes:
            self._file.close()
            try:
                once_free(os.replace, self.path, self.path.with_name(self.path.name + '.1'))
            finally:                                   # refused, the next record still has a file
                self._file = once_free(open, self.path, 'a', encoding='utf-8')

    def close(self) -> None:
        """Close the file."""
        self._file.close()


class Adapter:
    """The connection, its events and the transcript, behind the tools."""

    def __init__(self, client: Client, tools: Iterable[MethodTool],
                 log: Transcript | None = None, interface: str | None = None) -> None:
        """Tools on `client`; `log`, when given, takes the transcript; `interface` is the
        interface version of the description the tools were made from."""
        self.client: Client = client
        self.tools: dict[str, MethodTool] = {t.name: t for t in tools}
        self.log: Transcript | None = log
        self.interface: str | None = interface
        self.events: deque[dict[str, Any]] = deque(maxlen=EVENT_RING)
        self.live: deque[dict[str, Any]] = deque(maxlen=LIVE_RING)
        self.live_counts: Counter[str] = Counter()
        self.seq: int = 0
        #: the role the service last gave this connection (`session.changed`)
        self.role: str | None = None
        self.closing: bool = False
        self._arrived = asyncio.Condition()
        self._lock = asyncio.Lock()
        self._subscription: Any = None
        self._keeper: asyncio.Task[None] | None = None

    def _write(self, record: dict[str, Any]) -> None:
        if self.log is None:
            return
        if self.live_counts:
            self.log.write({'live_events': dict(self.live_counts)})
            self.live_counts.clear()
        self.log.write(record)

    async def _event(self, event: Any) -> None:
        self.seq += 1
        record = {'n': self.seq, 'topic': event.topic, 'seq': event.seq,
                  'data': plain(event.data)}
        if is_live(event.topic):
            self.live.append(record)
            self.live_counts[event.topic] += 1
        else:
            self.events.append(record)
            self._write({'event': record})
        async with self._arrived:
            self._arrived.notify_all()
        if event.topic == 'session.changed' and isinstance(event.data, dict):
            await self._seat(event.data.get('role'))

    async def _seat(self, role: Any) -> None:
        """Follow this connection's role: on being handed the seat, learn its lease; on losing
        it, forget the lease."""
        was, self.role = self.role, role
        if role != 'controller':
            self.client.lease = None
        elif was != 'controller' and self.client.lease is None:
            try:
                await self.client.claim(resume=False)
                if self.role != 'controller':   # taken back while the claim was answered
                    self.client.lease = None
                else:
                    self._write({'seat': 'held; lease learned'})
            except (ServiceError, ConnectionProblem, OSError) as error:
                self._write({'seat': f'the lease could not be learned: {error}'})

    async def connect(self) -> None:
        """Open the connection (again, after a loss), resuming a seat it held; say on the
        standard error when the station's interface differs from the description's."""
        async with self._lock:
            if self.client.connected or self.closing:
                return
            if self._subscription is None:
                self._subscription = self.client.on((), self._event)
            if self.client.hello is None:
                hello = await self.client.open()
            else:
                try:
                    hello = await self.client.reconnect(resume=True)
                    self._write({'seat': 'resumed' if self.client.lease else 'reconnected'})
                except ServiceError as error:       # the lease is no longer good
                    self.client.lease = None
                    self._write({'seat': f'not resumed: {error}'})
                    assert self.client.hello is not None
                    hello = self.client.hello
            self._write({'connected': hello.raw})
            if (self.interface and hello.interface
                    and hello.interface.split('.')[0] != self.interface.split('.')[0]):
                print(f'hertzforge mcp: the station speaks interface {hello.interface}; the '
                      f'tools were made from {self.interface}', file=sys.stderr)
        if self.client.service == 'analysis':
            return                  # it has no seat of its own: it follows the control service's
        state = await self.client.session_state()
        await self._seat(state.get('role'))

    async def keep(self) -> None:
        """Open a dropped connection again at once, resuming the seat, until closed."""
        while not self.closing:
            await asyncio.sleep(RECONNECT_S)
            if self.closing or self.client.connected or self.client.hello is None:
                continue
            try:
                await self.connect()
            except (ConnectionProblem, OSError) as error:
                self._write({'reconnect': str(error)})

    def start(self) -> None:
        """Start keeping the connection (`keep`)."""
        self._keeper = asyncio.create_task(self.keep(), name='hertzforge mcp: keep connected')

    async def close(self) -> None:
        """Stop keeping the connection and close it (a clean close, which gives the seat
        back)."""
        self.closing = True
        if self._keeper is not None:
            self._keeper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._keeper
        await self.client.close()
        if self.log is not None and self.live_counts:
            self.log.write({'live_events': dict(self.live_counts)})
            self.live_counts.clear()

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
            kept = sorted([*self.events, *self.live], key=lambda e: e['n'])
            return [e for e in kept if e['n'] > since and (
                not patterns or any(fnmatch.fnmatchcase(e['topic'], p) for p in patterns))]

        with contextlib.suppress(ConnectionProblem, OSError):
            await self.connect()
        deadline = time.monotonic() + wait_s
        async with self._arrived:
            while not (events := found()) and (left := deadline - time.monotonic()) > 0:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._arrived.wait(), left)
        return {'events': events, 'next': self.seq, 'connected': self.client.connected}


#: what an array's place in an answer says: a host shows text, and a long array is not that
READ_VALUES = ('not sent here; for a spectrum in the project, op.run "project.table" with its name '
               'as "object" lists them')


def _text(value: Any, error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type='text', text=json.dumps(plain(value, READ_VALUES),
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


class GetSkillParams(types.RequestParams):
    """The params of `skills/get`: the `uri` of a skill's `SKILL.md`."""

    uri: str


def _unknown(message: str) -> MCPError:
    return MCPError(code=types.INVALID_PARAMS, message=message)


def serve_skills(server: Server[Any], catalog: skill_files.Catalog) -> None:
    """Serve `catalog`'s skills on `server`, read-only: each file as a resource, and
    `skills/list` and `skills/get`, with the extension declared in its capabilities. With no
    skills, nothing is served or declared."""
    if not catalog.skills:
        return
    resources = []
    for skill in catalog.skills.values():
        for file in skill.files:
            main = file.uri == skill.uri
            resources.append(types.Resource(
                uri=file.uri, name=skill.name if main else f'{skill.name}/{file.path}',
                description=skill.frontmatter['description'] if main else None,
                mime_type=file.mime_type, size=file.size))
    cache = {'ttlMs': skill_files.TTL_MS, 'cacheScope': 'public'}

    async def list_resources(ctx: Any, params: Any) -> types.ListResourcesResult:
        return types.ListResourcesResult(resources=resources)

    async def read_resource(ctx: Any,
                            params: types.ReadResourceRequestParams) -> types.ReadResourceResult:
        file = catalog.files.get(str(params.uri))
        if file is None:
            raise _unknown(f'No resource is served at {params.uri}')
        return types.ReadResourceResult(contents=[types.TextResourceContents(
            uri=file.uri, mime_type=file.mime_type, text=file.data.decode('utf-8'))])

    async def list_skills(ctx: Any, params: types.PaginatedRequestParams) -> dict[str, Any]:
        if params.cursor is not None:
            raise _unknown('skills/list gives every skill on one page; there is no cursor')
        return {'skills': [s.entry() for s in catalog.skills.values()], **cache}

    async def get_skill(ctx: Any, params: GetSkillParams) -> dict[str, Any]:
        skill = catalog.skills.get(params.uri)
        if skill is None:
            raise _unknown(f'No skill is served at {params.uri}')
        return {'skill': skill.entry(), **cache}

    server.add_request_handler('resources/list', types.PaginatedRequestParams, list_resources)
    server.add_request_handler('resources/read', types.ReadResourceRequestParams, read_resource)
    server.add_request_handler('skills/list', types.PaginatedRequestParams, list_skills)
    server.add_request_handler('skills/get', GetSkillParams, get_skill)
    server.extensions[skill_files.EXTENSION] = {}


def build(client: Client, interface_path: str | Path | None = None, only: Iterable[str] = (),
          log: Transcript | None = None,
          skills: skill_files.Catalog | None = None) -> tuple[Server[Any], Adapter]:
    """The MCP server on `client`, with its tools made from the description, the skills of
    `skills` (by default those `skills.load` finds), and its `Adapter`. The connection opens
    when the server starts (and at the first call, or as the adapter tries again, if it could
    not then)."""
    catalog = skill_files.load() if skills is None else skills
    interface, schema = load(interface_path)
    analysis = client.service == 'analysis'
    adapter = Adapter(client, (analysis_tools if analysis else method_tools)(
        interface, schema, only), log,
        interface=(interface['analysis'] if analysis else interface).get('interface'))
    listed = tool_list(adapter)

    @contextlib.asynccontextmanager
    async def lifespan(_: Server[Any]) -> AsyncIterator[dict[str, Any]]:
        try:
            await adapter.connect()
        except (ConnectionProblem, OSError) as error:
            print(f'hertzforge mcp: {error}; trying again at the first call', file=sys.stderr)
        adapter.start()
        try:
            yield {}
        finally:
            await adapter.close()

    async def list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
        return types.ListToolsResult(tools=listed)

    async def call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        return await adapter.call(params.name, dict(params.arguments or {}))

    instructions = ('Each tool sends one sds/1 method to the Hertzforge control service and '
                    'answers its result. An agent client never claims the seat: a person hands '
                    'it over, and a run starts only after a person approves it (seat_request). '
                    'To change the channel table, send the whole table in seat_request: a person '
                    'verifies it and it is applied, with nothing for them to load. '
                    'To have a person do what only a person may (import a law, choose the '
                    'station, answer a review hold), propose it in seat_request with kind '
                    '"act": they approve it and it is done. '
                    'Before you plan a test, call station_list: it says which stations the scan '
                    'found, which one is selected, and what its hardware can do.')
    if analysis:
        instructions = ('Each tool sends one sds/1 method to the Hertzforge analysis service and '
                        'answers its result; op_run runs an operation on the project this '
                        'connection has open. A person accepts findings, approves what an agent '
                        'chose and issues a specification; an agent is refused.')
        specify = f'{skill_files.SCHEME}hertzforge-specify/SKILL.md'
        if specify in catalog.skills:
            instructions += f' To derive a specification, read the skill {specify}.'
    first = f'{skill_files.SCHEME}{skill_files.FIRST}/SKILL.md'
    if first in catalog.skills:
        instructions += f' Before any call that changes the station, read the skill {first}.'
    server: Server[Any] = Server(
        'hertzforge', title=f'Hertzforge {"analysis" if analysis else "control"} service', instructions=instructions,
        lifespan=lifespan, on_list_tools=list_tools, on_call_tool=call_tool)
    serve_skills(server, catalog)
    return server, adapter


async def serve(client: Client, interface_path: str | Path | None = None,
                only: Iterable[str] = (), log: Transcript | None = None) -> None:
    """Serve the tools over this process's standard input and output until the input ends."""
    server, _ = build(client, interface_path, only, log)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())
