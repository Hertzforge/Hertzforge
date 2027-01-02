"""The asynchronous client: one sds/1 connection to the control or the analysis service.

`Client` opens the WebSocket, reads the `hello` the server sends first and refuses any
protocol but `sds/1` (`schema/PROTOCOL.md`, "Transport"), then answers each `call` with the
response carrying its id. Frames are read and written by the analysis service's own codec
(`hertzforge.service.frames`), so a binary response arrives with its arrays as read-only numpy
arrays, and a request whose params hold numpy arrays goes out as a binary frame. An error
response is raised as `ServiceError`, carrying the `code`, `reason`, `message` and `detail`
the service sent.

Events reach every connection. `events(...)` is an asynchronous iterator over the ones whose
topic matches (a name, or a pattern such as `random.*`); `on(...)` calls a function for each.

The services ping each connection and count any inbound frame as a sign of life; the
WebSocket library answers those pings itself, so the client sends nothing for the heartbeat.
It pings the service in turn, so a service that has gone is noticed.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import fnmatch
import hashlib
import inspect
import itertools
import logging
import ssl as _ssl
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import EllipsisType
from typing import Any, Self

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI

from hertzforge.service import frames
from hertzforge.service.protocol import PROTOCOL

#: the control service's address on the station (people's listener)
CONTROL_URL = 'ws://127.0.0.1:8792/'
#: the analysis service's address
ANALYSIS_URL = 'ws://127.0.0.1:8791/'
log = logging.getLogger(__name__)

#: the address each service is found at by default
URLS = {'control': CONTROL_URL, 'analysis': ANALYSIS_URL}

#: the longest a call waits for its response by default, in seconds
CALL_TIMEOUT_S = 120.0
#: events kept for an iterator that is not read; the oldest go first, counted in `dropped`
EVENT_BUFFER = 1000


class ServiceError(Exception):
    """An error response from the service.

    `code` is one of the protocol's error codes (`bad_request`, `unknown_method`, `not_found`,
    `refused`, `internal`), `reason` the stable name a program branches on (None when the
    service gave none), `message` the words a person can act on, and `detail` the facts behind
    it (an empty dict when none). `method` is the method the request named."""

    def __init__(self, code: str, message: str, reason: str | None = None,
                 detail: Mapping[str, Any] | None = None, method: str | None = None) -> None:
        """Hold an error as the service sent it; `method` is the request's method."""
        super().__init__(message)
        self.code: str = code
        self.message: str = message
        self.reason: str | None = reason
        self.detail: dict[str, Any] = dict(detail or {})
        self.method: str | None = method

    def to_dict(self) -> dict[str, Any]:
        """The error as the protocol spells it, with the method it answered."""
        return {'code': self.code, 'reason': self.reason, 'message': self.message,
                'detail': self.detail, 'method': self.method}

    def __str__(self) -> str:
        """The message, with the reason (or the code) before it."""
        return f'{self.reason or self.code}: {self.message}'


class ConnectionProblem(ConnectionError):
    """The service could not be reached, did not greet as `sds/1`, or the connection was lost
    with requests outstanding."""


@dataclass(frozen=True)
class Hello:
    """The `hello` the server sent: `protocol` (always `sds/1` once accepted), `service`
    (`control` or `analysis`), `version`, and `interface` (the interface version, major.minor,
    or None from a service that does not send it). `raw` is the whole message, members the
    client does not know yet included."""

    protocol: str
    service: str
    version: str
    interface: str | None
    raw: dict[str, Any] = field(repr=False)


@dataclass(frozen=True)
class Event:
    """One event: its `topic`, its `seq` (None when the service sent none) and its `data`
    (numpy arrays in place when it came in a binary frame)."""

    topic: str
    seq: int | None
    data: Any


def tls_context(cert: str | Path | None = None, key: str | Path | None = None,
                server_cert: str | Path | None = None) -> _ssl.SSLContext:
    """A TLS 1.3 client context for a `wss://` listener.

    `cert` and `key` are this client's certificate and private key (PEM), presented when the
    listener asks for one; `key` may be left out when the key is in the `cert` file.
    `server_cert` pins the listener's own certificate (PEM): only that certificate is trusted,
    the system's authorities are not, and `Client` also checks after the handshake that the
    certificate presented is that very one. A pinned certificate names no host name the client
    can rely on (an agent computer reaches a station by its address), so host names are not
    checked when one is pinned. Without `server_cert` the system's authorities and the host
    name are checked as usual."""
    if server_cert is not None:
        context = _ssl.SSLContext(_ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = _ssl.CERT_REQUIRED
        context.load_verify_locations(cafile=str(server_cert))
    else:
        context = _ssl.create_default_context()
    context.minimum_version = _ssl.TLSVersion.TLSv1_3
    if cert is not None:
        context.load_cert_chain(str(cert), str(key) if key is not None else None)
    elif key is not None:
        raise ValueError('a client key was given without its certificate')
    return context


def _out_of_dates(path: str | Path | None) -> str:
    """What to add to a refused connection where this client's own certificate is outside its
    dates by this computer's clock, which the analysis service refuses; '' where it is not, or
    cannot be read."""
    if path is None:
        return ''
    try:
        from OpenSSL import crypto

        content = Path(path).read_bytes()
    except (ImportError, OSError):
        return ''
    try:
        held = crypto.load_certificate(crypto.FILETYPE_PEM, content).to_cryptography()
    except (crypto.Error, ValueError):
        return ''
    begins, ends = held.not_valid_before_utc, held.not_valid_after_utc
    if begins <= dt.datetime.now(dt.UTC) <= ends:
        return ''
    return (f'. This client\'s certificate {path} is valid from {begins:%Y-%m-%d} to '
            f'{ends:%Y-%m-%d}, and the analysis service refuses one outside its dates: make a new '
            'one and have it installed with `sds-control seat add-client <name> <cert.pem>`')


def certificate_sha256(path: str | Path) -> str:
    """The SHA-256 of the first certificate in a PEM file, over its DER bytes, as hex."""
    text = Path(path).read_text(encoding='ascii')
    begin = text.find('-----BEGIN CERTIFICATE-----')
    end = text.find('-----END CERTIFICATE-----', begin)
    if begin < 0 or end < 0:
        raise ValueError(f'{path} holds no PEM certificate')
    der = _ssl.PEM_cert_to_DER_cert(text[begin:end + len('-----END CERTIFICATE-----')])
    return hashlib.sha256(der).hexdigest()


def topic_matches(topic: str, patterns: tuple[str, ...]) -> bool:
    """Whether `topic` is one of `patterns` (shell-style: `random.*` matches every Random
    topic); no patterns match every topic."""
    return not patterns or any(fnmatch.fnmatchcase(topic, p) for p in patterns)


class EventStream:
    """The events whose topics match, as an asynchronous iterator; it ends when the stream is
    closed or the connection goes. Events not read yet are kept, at most `EVENT_BUFFER`; past
    that the oldest are dropped and counted in `dropped`."""

    def __init__(self, client: Client, patterns: tuple[str, ...],
                 buffer: int = EVENT_BUFFER) -> None:
        """A stream of `client`'s events whose topics match `patterns`."""
        self._client = client
        self.patterns: tuple[str, ...] = patterns
        self._queue: deque[Event] = deque()
        self._buffer = buffer
        self._ready = asyncio.Event()
        self._closed = False
        self.dropped: int = 0

    def _put(self, event: Event) -> None:
        if len(self._queue) >= self._buffer:
            self._queue.popleft()
            self.dropped += 1
        self._queue.append(event)
        self._ready.set()

    def close(self) -> None:
        """Stop the stream: the iterator ends once the events already kept are read."""
        self._closed = True
        self._ready.set()
        self._client._streams.discard(self)

    def __aiter__(self) -> EventStream:
        """The stream is its own iterator."""
        return self

    async def __anext__(self) -> Event:
        """The next matching event, waiting for it."""
        while not self._queue:
            if self._closed:
                raise StopAsyncIteration
            self._ready.clear()
            await self._ready.wait()
        return self._queue.popleft()

    async def next(self, timeout: float | None = None) -> Event | None:
        """The next matching event, or None when none comes within `timeout` seconds or the
        stream has ended."""
        try:
            return await asyncio.wait_for(self.__anext__(), timeout)
        except (TimeoutError, StopAsyncIteration):
            return None

    async def __aenter__(self) -> Self:
        """Use the stream in `async with`; it closes on leaving."""
        return self

    async def __aexit__(self, *exc: object) -> None:
        """Close the stream."""
        self.close()


class Subscription:
    """A function called for each matching event (`Client.on`); `cancel()` stops it.

    The function runs in a task of its own, never in the client's reader, so it may call the
    client (await `session_state()` from a `session.changed` handler) without holding up the
    answers it waits for. It is called with one event at a time, in the order they came;
    events that come while it runs wait for it, the latest `EVENT_BUFFER` kept and the rest
    counted in `dropped`."""

    def __init__(self, client: Client, patterns: tuple[str, ...],
                 callback: Callable[[Event], Any], buffer: int = EVENT_BUFFER) -> None:
        """Call `callback` with each of `client`'s events whose topic matches `patterns`."""
        self._client = client
        self.patterns: tuple[str, ...] = patterns
        self.callback: Callable[[Event], Any] = callback
        self.dropped: int = 0
        self._queue: deque[Event | None] = deque()
        self._buffer = buffer
        self._ready: asyncio.Event | None = None
        self._worker: asyncio.Task[None] | None = None

    def _put(self, event: Event | None) -> None:
        # on the client's loop, from its reader: never waits
        if event is not None and len(self._queue) >= self._buffer:
            self._queue.popleft()
            self.dropped += 1
        self._queue.append(event)
        if self._worker is None:
            self._ready = asyncio.Event()
            self._worker = asyncio.create_task(self._work(), name='sds/1 event callback')
        assert self._ready is not None
        self._ready.set()

    async def _work(self) -> None:
        assert self._ready is not None
        while True:
            while not self._queue:
                self._ready.clear()
                await self._ready.wait()
            event = self._queue.popleft()
            if event is None:
                if self._queue:          # events after a reconnect: go on with them
                    continue
                self._worker = None
                return
            try:
                done = self.callback(event)
                if inspect.isawaitable(done):
                    await done
            except Exception as error:    # a caller's function never ends its subscription
                log.exception('the function called for %s failed', event.topic)
                self._client.unreadable.append(f'callback for {event.topic} failed: {error!r}')

    def _end(self) -> None:
        # the events already come are still handed over, then the worker ends
        if self._worker is not None:
            self._put(None)

    def cancel(self) -> None:
        """Stop calling the function; an event it is being called with is finished."""
        self._client._callbacks.discard(self)
        self._queue.clear()
        if self._worker is not None:
            self._put(None)


class Client:
    """One sds/1 connection, to the control service (default) or the analysis service.

    Use it as `async with Client(url) as c:` or call `await c.open()` and `await c.close()`.
    `ssl` is a context for a `wss://` address (`tls_context`); `cert`, `key` and `server_cert`
    build one in its place, `server_cert` also pinning the listener's certificate.
    `service`, when given, is the service the `hello` must name (`control` or `analysis`).
    `timeout` is how long each call waits for its response, in seconds, unless a call says
    otherwise."""

    def __init__(self, url: str = CONTROL_URL, *, ssl: _ssl.SSLContext | None = None,
                 cert: str | Path | None = None, key: str | Path | None = None,
                 server_cert: str | Path | None = None, service: str | None = None,
                 timeout: float | None = CALL_TIMEOUT_S, open_timeout: float = 10.0) -> None:
        """Describe the connection; nothing is opened until `open`."""
        if ssl is None and (cert is not None or key is not None or server_cert is not None):
            ssl = tls_context(cert, key, server_cert)
        if ssl is not None and not url.startswith('wss://'):
            raise ValueError(f'a TLS context needs a wss:// address, not {url}')
        self.url: str = url
        self.ssl: _ssl.SSLContext | None = ssl
        #: this client's own certificate, said to be out of its dates where that is why
        self.cert: str | Path | None = cert
        #: the SHA-256 of the pinned listener certificate, checked after the handshake
        self.pin: str | None = (certificate_sha256(server_cert) if server_cert is not None
                                else None)
        self.service: str | None = service
        self.timeout: float | None = timeout
        self.open_timeout: float = open_timeout
        self.hello: Hello | None = None
        #: the lease of the last claim this client made, presented again to resume it
        self.lease: str | None = None
        #: the name the last claim gave
        self.name: str | None = None
        self._socket: ClientConnection | None = None
        self._reader: asyncio.Task[None] | None = None
        self._ids = itertools.count(1)
        self._pending: dict[int, tuple[str, asyncio.Future[Any]]] = {}
        self._streams: set[EventStream] = set()
        self._callbacks: set[Subscription] = set()
        self._lost: str | None = None
        #: frames the client could not read (FrameError text), kept for a caller to look at
        self.unreadable: list[str] = []

    # -- the connection --------------------------------------------------------------------

    async def open(self) -> Hello:
        """Connect, read the server's `hello` and check it. Refused (`ConnectionProblem`)
        when the service cannot be reached, when its first message is not a `hello`, when its
        protocol is not exactly `sds/1`, when it is not the service asked for, or when a pinned
        certificate does not match the one presented."""
        try:
            self._socket = await connect(self.url, ssl=self.ssl, max_size=None,
                                         compression=None, open_timeout=self.open_timeout)
        except (OSError, InvalidHandshake, InvalidURI, TimeoutError) as error:
            raise ConnectionProblem(f'could not connect to {self.url}: {error}'
                                    f'{_out_of_dates(self.cert)}') from error
        try:
            self._check_pin()
            try:
                first = await asyncio.wait_for(self._socket.recv(), self.open_timeout)
            except ConnectionClosed as closed:
                raise ConnectionProblem(f'{self.url} closed the connection before its hello '
                                        f'({closed}){_out_of_dates(self.cert)}') from None
            except TimeoutError:
                raise ConnectionProblem(f'{self.url} sent no hello in {self.open_timeout:g} s'
                                        ) from None
            try:
                self.hello = self._check_hello(frames.decode(first))
            except frames.FrameError as error:
                raise ConnectionProblem(f'{self.url} sent an unreadable hello: {error}'
                                        ) from None
        except BaseException:
            await self._socket.close()
            self._socket = None
            raise
        self._lost = None
        self._reader = asyncio.create_task(self._read(self._socket),
                                           name=f'sds/1 reader {self.url}')
        return self.hello

    def _check_pin(self) -> None:
        if self.pin is None:
            return
        assert self._socket is not None
        tls = self._socket.transport.get_extra_info('ssl_object')
        der = tls.getpeercert(binary_form=True) if tls is not None else None
        seen = hashlib.sha256(der).hexdigest() if der else None
        if seen != self.pin:
            raise ConnectionProblem(
                f'{self.url} presented a certificate (SHA-256 {seen}) that is not the pinned one '
                f'({self.pin})')

    def _check_hello(self, message: dict[str, Any]) -> Hello:
        if message.get('type') != 'hello':
            raise ConnectionProblem(f'{self.url} did not greet with hello; its first message '
                                    f'was of type {message.get("type")!r}')
        if message.get('protocol') != PROTOCOL:
            raise ConnectionProblem(f'{self.url} speaks {message.get("protocol")!r}; this '
                                    f'client speaks {PROTOCOL} only')
        if self.service is not None and message.get('service') != self.service:
            raise ConnectionProblem(f'{self.url} is the {message.get("service")} service, not '
                                    f'the {self.service} service')
        interface = message.get('interface')
        return Hello(protocol=message['protocol'], service=str(message.get('service')),
                     version=str(message.get('version')),
                     interface=None if interface is None else str(interface), raw=message)

    async def close(self) -> None:
        """Close the connection (a clean close, which the control service takes as a
        goodbye: a seat this client held is free at once)."""
        socket, self._socket = self._socket, None
        if socket is not None:
            await socket.close()
        reader, self._reader = self._reader, None
        if reader is not None:
            try:
                await reader
            except asyncio.CancelledError:
                pass
            except Exception as error:
                # the reader's own failure, surfaced once here rather than raised from close
                log.exception('the reader of %s failed', self.url)
                self.unreadable.append(f'the reader failed: {error!r}')

    async def reconnect(self, resume: bool = True) -> Hello:
        """Open a new connection to the same address; with `resume`, a seat this client held
        is claimed again with its lease (`session.claim`), which the control service accepts
        within its timeout after a drop."""
        await self.close()
        hello = await self.open()
        if resume and self.lease is not None:
            await self.claim(self.name, resume=True)
        return hello

    @property
    def connected(self) -> bool:
        """Whether the connection is open."""
        return self._socket is not None and self._lost is None

    async def __aenter__(self) -> Self:
        """Open on entering `async with`."""
        await self.open()
        return self

    async def __aexit__(self, *exc: object) -> None:
        """Close on leaving."""
        await self.close()

    async def _read(self, socket: ClientConnection) -> None:
        why = 'the connection closed'
        try:
            async for frame in socket:
                try:
                    message = frames.decode(frame)
                except frames.FrameError as error:
                    self.unreadable.append(str(error))
                    continue
                kind = message.get('type')
                if kind == 'response':
                    try:
                        self._answer(message)
                    except Exception as error:      # one bad answer never ends the reader
                        log.exception('an answer from %s could not be read', self.url)
                        self.unreadable.append(f'an answer could not be read: {error!r}')
                elif kind == 'event':
                    self._dispatch(Event(str(message.get('topic')), message.get('seq'),
                                         message.get('data')))
        except ConnectionClosed as closed:
            why = f'the connection closed ({closed})'
        finally:
            self._lost = why
            for method, future in self._pending.values():
                if not future.done():
                    future.set_exception(ConnectionProblem(
                        f'{method}: {why} before the service answered'))
            self._pending.clear()
            for stream in list(self._streams):
                stream.close()
            for subscription in list(self._callbacks):
                subscription._end()

    def _answer(self, message: dict[str, Any]) -> None:
        entry = self._pending.pop(message.get('id'), None)
        if entry is None:
            return
        method, future = entry
        if future.done():
            return
        error = message.get('error')
        if error is not None and not isinstance(error, Mapping):
            # a broken answer fails its own call, and nothing else
            future.set_exception(ServiceError(
                'internal', f'the service answered {method} with an error that is not an '
                f'object: {error!r}', None, {'error': error}, method))
        elif error is not None:
            detail = error.get('detail')
            future.set_exception(ServiceError(
                str(error.get('code', 'internal')), str(error.get('message', '')),
                error.get('reason'), detail if isinstance(detail, Mapping) else
                ({} if detail is None else {'detail': detail}), method))
        else:
            future.set_result(message.get('result', {}))

    def _dispatch(self, event: Event) -> None:
        for stream in list(self._streams):
            if topic_matches(event.topic, stream.patterns):
                stream._put(event)
        for subscription in list(self._callbacks):
            if topic_matches(event.topic, subscription.patterns):
                subscription._put(event)

    # -- requests and events ---------------------------------------------------------------

    async def call(self, method: str, params: Mapping[str, Any] | None = None, *,
                   timeout: float | None | EllipsisType = ...) -> Any:
        """Send one request and return its `result`. An error response raises
        `ServiceError`; a connection that is not open or goes before the answer raises
        `ConnectionProblem`; no answer within `timeout` seconds (the client's own when left
        out, none when None) raises `TimeoutError`. Params holding numpy arrays go in a binary
        frame."""
        if self._socket is None or self._lost is not None:
            raise ConnectionProblem(f'{method}: not connected to {self.url}'
                                    + (f' ({self._lost})' if self._lost else ''))
        ident = next(self._ids)
        # pack first: params a frame cannot carry (NaN, an object JSON has no form for)
        # raise here, before a request is left waiting for an answer that never comes
        frame = frames.pack({'type': 'request', 'id': ident, 'method': method,
                             'params': dict(params or {})})
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[ident] = (method, future)
        try:
            await self._socket.send(frame)
        except ConnectionClosed as closed:
            self._pending.pop(ident, None)
            raise ConnectionProblem(f'{method}: the connection closed ({closed})') from None
        wait = self.timeout if timeout is ... else timeout
        try:
            return await asyncio.wait_for(future, wait)
        except TimeoutError:
            self._pending.pop(ident, None)
            raise TimeoutError(f'{method}: no answer from {self.url} in {wait:g} s') from None

    def events(self, *topics: str, buffer: int = EVENT_BUFFER) -> EventStream:
        """An asynchronous iterator over the events whose topics match `topics` (every event
        when none is given). Events are kept from this call on, so subscribe before the call
        that causes them."""
        stream = EventStream(self, tuple(topics), buffer)
        self._streams.add(stream)
        if self._lost is not None:
            stream.close()
        return stream

    def on(self, topics: str | tuple[str, ...],
           callback: Callable[[Event], Awaitable[Any] | Any]) -> Subscription:
        """Call `callback(event)` for each event whose topic matches `topics` (a name, a
        pattern, or a tuple of them; an empty tuple matches every event). An async function is
        awaited. The function runs in a task of its own, one event at a time in order, so it
        may call the client; a plain function runs on the event loop and should be quick
        (`Subscription`). A function that raises is noted in `unreadable` and keeps its
        subscription."""
        patterns = (topics,) if isinstance(topics, str) else tuple(topics)
        subscription = Subscription(self, patterns, callback)
        self._callbacks.add(subscription)
        return subscription

    # -- the control seat (Controller and Observers) ---------------------------------------

    async def session_state(self) -> dict[str, Any]:
        """`session.state`: this connection's role, who holds control, the orphan countdown
        and the heartbeat and timeout in seconds."""
        return await self.call('session.state')

    async def claim(self, name: str | None = None, lease: str | None = None, *,
                    resume: bool = True) -> dict[str, Any]:
        """`session.claim`: take control under `name`. With `resume` and no `lease` given, the
        lease of this client's last claim is presented, so a claim after a drop resumes the
        seat (`resumed` true in the answer). The lease the service answers with is kept."""
        params: dict[str, Any] = {}
        if name is not None:
            params['name'] = name
        if lease is None and resume:
            lease = self.lease
        if lease is not None:
            params['lease'] = lease
        result = await self.call('session.claim', params)
        self.lease = result.get('lease', lease)
        self.name = name
        return result

    async def release(self) -> dict[str, Any]:
        """`session.release`: give control back; the lease is forgotten."""
        result = await self.call('session.release')
        self.lease = None
        return result

    # -- the agent seat --------------------------------------------------------------------
    # The agent seat's methods (the protocol description's "Agent Seat" and "Approvals"),
    # with the params it names; the service checks them. They are answered on a station with
    # the agent seat; any other station answers `unknown_method`.

    async def seat_hand_off(self, to: str, level: int, scope: str,
                            stop_on: list[str] | None = None) -> dict[str, Any]:
        """`seat.hand_off` (the person holding the seat): hand it to the connected agent
        client named `to` at `level` (0 to 3) for `scope` (`run`, `series` or
        `until_taken_back`), stopping on `stop_on` (`warning`, `hold`) when given. Answers
        this connection's `session.state`."""
        params: dict[str, Any] = {'to': to, 'level': level, 'scope': scope}
        if stop_on is not None:
            params['stop_on'] = stop_on
        return await self.call('seat.hand_off', params)

    async def seat_take_back(self, name: str | None = None) -> dict[str, Any]:
        """`seat.take_back` (any person's connection, while an agent client holds the seat):
        take it back under `name`. Answers as `session.claim` does; the lease it answers with
        is kept, as `claim` keeps one."""
        params: dict[str, Any] = {}
        if name is not None:
            params['name'] = name
        result = await self.call('seat.take_back', params)
        self.lease = result.get('lease', self.lease)
        if name is not None:
            self.name = name
        return result

    async def seat_request(self, module: str | None = None,
                           config: Mapping[str, Any] | None = None, note: str | None = None,
                           runs: list[Mapping[str, Any]] | None = None,
                           table: Mapping[str, Any] | None = None,
                           act: str | None = None,
                           params: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """`seat.request` (an agent client): ask a person to approve a run of `module`, on
        `config` when given (else the setup it is configured with now), or, with `runs` (each
        `{"module","config"}`), a series. `table` (`{"revision","channels"}`, as `channels.set`
        takes it) is a channel table for the person to verify, with the runs that use it or by
        itself: approved, it is applied exactly as sent. `act` is a person's own method, with the
        `params` to send it with (`'laws.import'`, `'station.select'`, an answer at a review hold):
        approved, it is carried out as that person's call. Answers the request, with its `id`."""
        if act is not None:
            if not (module is None and config is None and runs is None and table is None):
                raise ValueError('an act is proposed by itself')
            sent: dict[str, Any] = {'kind': 'act', 'method': act, 'params': dict(params or {})}
            if note is not None:
                sent['note'] = note
            return await self.call('seat.request', sent)
        if params is not None:
            raise ValueError('params are those of an act')
        request: dict[str, Any]
        if runs is not None:
            if module is not None or config is not None:
                raise ValueError('a series request names its modules in runs')
            request = {'kind': 'series', 'runs': [dict(r) for r in runs]}
        elif module is not None:
            request = {'kind': 'run', 'module': module}
            if config is not None:
                request['config'] = dict(config)
        elif table is not None:
            request = {'kind': 'table'}
        else:
            raise ValueError('a request names a module, runs for a series, or a channel table')
        if table is not None:
            request['table'] = dict(table)
        if note is not None:
            request['note'] = note
        return await self.call('seat.request', request)

    async def seat_approve(self, request_id: str) -> dict[str, Any]:
        """`seat.approve` (a person): approve the request `request_id`. Answers the
        `seat.approved` event's data."""
        return await self.call('seat.approve', {'id': request_id})

    async def seat_decline(self, request_id: str, reason: str | None = None) -> dict[str, Any]:
        """`seat.decline` (a person): decline the request `request_id`, saying why when
        `reason` is given. Answers the `seat.declined` event's data."""
        params: dict[str, Any] = {'id': request_id}
        if reason is not None:
            params['reason'] = reason
        return await self.call('seat.decline', params)

    async def seat_why(self, request_id: str, question: str) -> dict[str, Any]:
        """`seat.why` (a person): ask the agent a question about the request `request_id`.
        Answers the `seat.why` event's data."""
        return await self.call('seat.why', {'id': request_id, 'question': question})

    async def seat_answer(self, request_id: str, text: str) -> dict[str, Any]:
        """`seat.answer` (the agent client): answer the questions on the request
        `request_id`. Answers the `seat.answer` event's data."""
        return await self.call('seat.answer', {'id': request_id, 'text': text})

    async def seat_setup_ready(self, ready: bool = True) -> dict[str, Any]:
        """`seat.setup_ready` (a person): set or clear Gate 2, "Setup is ready". Answers the
        `seat.setup_ready` event's data, or `{"ready","changed":false}` when it already stood
        so."""
        return await self.call('seat.setup_ready', {'ready': ready})

    async def run_outcome(self, module: str) -> dict[str, Any]:
        """`run.outcome` (any level): the last run of the module whose methods begin with
        `module` (`random`, `shock`, `mimo_random`): `{"module","state","folder","complete",
        "end"}`, `end` being the record's `end.json` (null until the record has ended), read on
        the station."""
        return await self.call('run.outcome', {'module': module})

    async def run_judge(self, *, module: str | None = None, folder: str | None = None,
                        parameters: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """`run.judge` (any level): one finished run, the last of `module` or the one in
        `folder`, judged against the pass conditions `parameters` name (docs/series.md,
        "Judging a Run"): the `verdict`, every check with what was measured, and what could not
        be judged."""
        given = {'module': module, 'folder': folder, 'parameters': dict(parameters or {})}
        return await self.call('run.judge', {k: v for k, v in given.items() if v is not None})

    async def series_read(self, test: str | None = None) -> dict[str, Any]:
        """`series.read` (any level): the test series run by rules, whole, with every stop and
        how it was released; or one `test`'s reference as issued and as tailored."""
        return await self.call('series.read', {} if test is None else {'test': test})

    async def series_list(self) -> dict[str, Any]:
        """`series.list` (any level): the test series prepared in the service's data folder, and
        those loaded before with where each stood."""
        return await self.call('series.list')

    async def series_propose(self, choice: str, reason: str) -> dict[str, Any]:
        """`series.propose` (an agent only): propose how to release the stop a series waits
        at, with the reason. It releases nothing: a person takes it or puts it aside."""
        return await self.call('series.propose', {'choice': choice, 'reason': reason})

    # -- the analysis service --------------------------------------------------------------

    async def catalog(self) -> list[dict[str, Any]]:
        """`catalog.list` (analysis service): the descriptor of every operation it offers."""
        return (await self.call('catalog.list'))['operations']

    async def run_op(self, op: str, params: Mapping[str, Any] | None = None, *,
                     preview: bool | None = None, span: Any = None,
                     timeout: float | None | EllipsisType = ...) -> dict[str, Any]:
        """`op.run` (analysis service): run the operation `op` on this connection's project
        with `params`; `preview` and `span` as the protocol has them. Answers `{"views",
        "project"}`, the views' arrays as numpy arrays."""
        request: dict[str, Any] = {'op': op, 'params': dict(params or {})}
        if preview is not None:
            request['preview'] = preview
        if span is not None:
            request['span'] = span
        return await self.call('op.run', request, timeout=timeout)
