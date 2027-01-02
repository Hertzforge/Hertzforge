"""A blocking face on `Client`, for scripts and notebooks that do not run an event loop.

`SyncClient` runs the asynchronous client on an event loop in a thread of its own and waits for
each call there. Its methods are the `Client`'s, with the same arguments and answers, and the
same exceptions. `events(...)` is a plain iterator; a function given to `on(...)` is called on
the client's own thread, so it should be quick and hand longer work elsewhere.
"""

from __future__ import annotations

import asyncio
import logging
import queue
import threading
from collections.abc import Callable, Coroutine, Iterator, Mapping
from types import EllipsisType
from typing import Any, Self, TypeVar

from .core import EVENT_BUFFER, Client, Event, Hello, Subscription
from .runs import run_module

T = TypeVar('T')
log = logging.getLogger(__name__)
_END = object()


class SyncEvents:
    """The events whose topics match, as a blocking iterator (`SyncClient.events`); it ends
    when closed or when the connection goes."""

    def __init__(self, client: SyncClient, topics: tuple[str, ...], buffer: int) -> None:
        """Collect `client`'s events whose topics match `topics`, keeping at most `buffer`."""
        self._queue: queue.Queue[Any] = queue.Queue(maxsize=buffer)
        self._client = client
        self.dropped: int = 0
        self._stream = client._run(_open_stream(client.client, topics, buffer))
        self._pump = client._submit(self._forward())

    async def _forward(self) -> None:
        async for event in self._stream:
            self._push(event)
        self._push(_END)

    def _push(self, item: Any) -> None:
        # the oldest goes when the reader has fallen behind; this thread never waits
        while True:
            try:
                self._queue.put_nowait(item)
                return
            except queue.Full:
                try:
                    self._queue.get_nowait()
                    self.dropped += 1
                except queue.Empty:
                    pass

    def next(self, timeout: float | None = None) -> Event | None:
        """The next matching event, or None when none comes within `timeout` seconds or the
        stream has ended."""
        try:
            item = self._queue.get(timeout=timeout)
        except queue.Empty:
            return None
        if item is _END:
            self._push(_END)
            return None
        return item

    def __iter__(self) -> Iterator[Event]:
        """Each matching event until the stream ends."""
        while True:
            item = self._queue.get()
            if item is _END:
                self._push(_END)
                return
            yield item

    def close(self) -> None:
        """Stop the stream."""
        self._client.loop.call_soon_threadsafe(self._stream.close)


async def _open_stream(client: Client, topics: tuple[str, ...], buffer: int) -> Any:
    return client.events(*topics, buffer=buffer)


class SyncSubscription:
    """A function called for each matching event (`SyncClient.on`), on a thread of its own:
    never on the client's event loop, so it may make blocking calls on the client. Events are
    handed over one at a time in the order they came; `cancel()` stops it."""

    def __init__(self, client: SyncClient, topics: tuple[str, ...],
                 callback: Callable[[Event], Any]) -> None:
        """Subscribe `callback` to `client`'s events whose topics match `topics`."""
        self.callback: Callable[[Event], Any] = callback
        self._queue: queue.Queue[Any] = queue.Queue()
        self._thread = threading.Thread(target=self._work, daemon=True,
                                        name='hertzforge client callback')
        self._thread.start()
        self._client = client
        self._inner = client._run(_subscribe(client.client, topics, self._queue.put_nowait))

    def _work(self) -> None:
        while (event := self._queue.get()) is not _END:
            try:
                self.callback(event)
            except Exception as error:     # a caller's function never ends its subscription
                log.exception('the function called for %s failed', event.topic)
                self._client.client.unreadable.append(
                    f'callback for {event.topic} failed: {error!r}')

    def cancel(self) -> None:
        """Stop calling the function; an event it is being called with is finished."""
        self._client.loop.call_soon_threadsafe(self._inner.cancel)
        self._queue.put(_END)


async def _subscribe(client: Client, topics: tuple[str, ...],
                     forward: Callable[[Event], Any]) -> Subscription:
    return client.on(topics, forward)


class SyncClient:
    """A blocking `Client`. Takes the same arguments; opens at once unless `open` is false.
    Use it as `with SyncClient(url) as c:` or call `close()` when done."""

    def __init__(self, *args: Any, open: bool = True, **kwargs: Any) -> None:
        """Start the client's thread and, with `open`, connect."""
        self.loop: asyncio.AbstractEventLoop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self.loop.run_forever, daemon=True,
                                        name='hertzforge client')
        self._thread.start()
        self.client: Client = self._run(_make(args, kwargs))
        if open:
            self.open()

    def _submit(self, coroutine: Coroutine[Any, Any, T]) -> Any:
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop)

    def _run(self, coroutine: Coroutine[Any, Any, T]) -> T:
        return self._submit(coroutine).result()

    @property
    def hello(self) -> Hello | None:
        """The server's `hello`, once open."""
        return self.client.hello

    @property
    def lease(self) -> str | None:
        """The lease of the last claim."""
        return self.client.lease

    def open(self) -> Hello:
        """Connect and check the `hello` (`Client.open`)."""
        return self._run(self.client.open())

    def close(self) -> None:
        """Close the connection and stop the client's thread."""
        if self.loop.is_closed():
            return
        try:
            self._run(self.client.close())
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self._thread.join(5)
            self.loop.close()

    def reconnect(self, resume: bool = True) -> Hello:
        """Connect again, resuming a held seat with its lease (`Client.reconnect`)."""
        return self._run(self.client.reconnect(resume))

    def __enter__(self) -> Self:
        """The client, open."""
        return self

    def __exit__(self, *exc: object) -> None:
        """Close."""
        self.close()

    def call(self, method: str, params: Mapping[str, Any] | None = None, *,
             timeout: float | None | EllipsisType = ...) -> Any:
        """One request's result (`Client.call`)."""
        return self._run(self.client.call(method, params, timeout=timeout))

    def events(self, *topics: str, buffer: int = EVENT_BUFFER) -> SyncEvents:
        """A blocking iterator over matching events (`Client.events`)."""
        return SyncEvents(self, topics, buffer)

    def on(self, topics: str | tuple[str, ...],
           callback: Callable[[Event], Any]) -> SyncSubscription:
        """Call `callback(event)` for each matching event, one at a time in order, on a thread
        of its own for this subscription, so it may call this client (`SyncSubscription`)."""
        return SyncSubscription(self, (topics,) if isinstance(topics, str) else tuple(topics),
                                callback)

    def session_state(self) -> dict[str, Any]:
        """`session.state` (`Client.session_state`)."""
        return self._run(self.client.session_state())

    def claim(self, name: str | None = None, lease: str | None = None, *,
              resume: bool = True) -> dict[str, Any]:
        """`session.claim`, resuming with the kept lease (`Client.claim`)."""
        return self._run(self.client.claim(name, lease, resume=resume))

    def release(self) -> dict[str, Any]:
        """`session.release` (`Client.release`)."""
        return self._run(self.client.release())

    def seat_hand_off(self, to: str, level: int, scope: str,
                      stop_on: list[str] | None = None) -> dict[str, Any]:
        """`seat.hand_off` (`Client.seat_hand_off`)."""
        return self._run(self.client.seat_hand_off(to, level, scope, stop_on))

    def seat_take_back(self, name: str | None = None) -> dict[str, Any]:
        """`seat.take_back`, keeping the lease (`Client.seat_take_back`)."""
        return self._run(self.client.seat_take_back(name))

    def seat_request(self, module: str | None = None, config: Mapping[str, Any] | None = None,
                     note: str | None = None,
                     runs: list[Mapping[str, Any]] | None = None,
                     table: Mapping[str, Any] | None = None, act: str | None = None,
                     params: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """`seat.request` (`Client.seat_request`)."""
        return self._run(self.client.seat_request(module, config, note, runs, table, act, params))

    def seat_approve(self, request_id: str) -> dict[str, Any]:
        """`seat.approve` (`Client.seat_approve`)."""
        return self._run(self.client.seat_approve(request_id))

    def seat_decline(self, request_id: str, reason: str | None = None) -> dict[str, Any]:
        """`seat.decline` (`Client.seat_decline`)."""
        return self._run(self.client.seat_decline(request_id, reason))

    def seat_why(self, request_id: str, question: str) -> dict[str, Any]:
        """`seat.why` (`Client.seat_why`)."""
        return self._run(self.client.seat_why(request_id, question))

    def seat_answer(self, request_id: str, text: str) -> dict[str, Any]:
        """`seat.answer` (`Client.seat_answer`)."""
        return self._run(self.client.seat_answer(request_id, text))

    def seat_setup_ready(self, ready: bool = True) -> dict[str, Any]:
        """`seat.setup_ready` (`Client.seat_setup_ready`)."""
        return self._run(self.client.seat_setup_ready(ready))

    def run_outcome(self, module: str) -> dict[str, Any]:
        """`run.outcome` (`Client.run_outcome`)."""
        return self._run(self.client.run_outcome(module))

    def run_judge(self, *, module: str | None = None, folder: str | None = None,
                  parameters: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """`run.judge` (`Client.run_judge`)."""
        return self._run(self.client.run_judge(module=module, folder=folder,
                                               parameters=parameters))

    def series_read(self, test: str | None = None) -> dict[str, Any]:
        """`series.read` (`Client.series_read`)."""
        return self._run(self.client.series_read(test))

    def series_list(self) -> dict[str, Any]:
        """`series.list` (`Client.series_list`)."""
        return self._run(self.client.series_list())

    def series_propose(self, choice: str, reason: str) -> dict[str, Any]:
        """`series.propose` (`Client.series_propose`)."""
        return self._run(self.client.series_propose(choice, reason))

    def catalog(self) -> list[dict[str, Any]]:
        """`catalog.list` on the analysis service (`Client.catalog`)."""
        return self._run(self.client.catalog())

    def run_op(self, op: str, params: Mapping[str, Any] | None = None, *,
               preview: bool | None = None, span: Any = None,
               timeout: float | None | EllipsisType = ...) -> dict[str, Any]:
        """`op.run` on the analysis service (`Client.run_op`)."""
        return self._run(self.client.run_op(op, params, preview=preview, span=span,
                                            timeout=timeout))

    def run(self, module: str, setup: Mapping[str, Any], **options: Any) -> dict[str, Any]:
        """Configure, start and follow a control module's run to its end
        (`runs.run_module`)."""
        return self._run(run_module(self.client, module, setup, **options))


async def _make(args: tuple[Any, ...], kwargs: dict[str, Any]) -> Client:
    # made on the client's own loop, so its futures and events belong to it
    return Client(*args, **kwargs)
