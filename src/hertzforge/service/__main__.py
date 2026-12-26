"""Start the analysis service.

    hertzforge serve --port 8791
    python -m hertzforge.service --port 8791

With `--watch-stdin` it serves until its standard input reaches its end:
a parent that starts the service (the desktop app) closes the pipe to stop
it, and the pipe closes by itself if the parent dies, so the service never
outlives it.

Ctrl-C and SIGTERM stop it as that does: the recovery copies of what was
changed are finished first. A second one stops it at once.
"""

import argparse
import asyncio
import contextlib
import logging
import os
import signal
import sys
import threading
from collections.abc import Callable, Iterator
from typing import Any


def main(argv: list[str] | None = None) -> int:
    """Parse the `hertzforge serve` arguments, set up logging to stderr and
    serve until interrupted. Ctrl-C ends it quietly; the return value is
    the exit status, always 0."""
    parser = argparse.ArgumentParser(
        prog='hertzforge serve',
        description='The analysis service of the structural dynamics suite '
                    '(protocol sds/1 over WebSocket).')
    parser.add_argument('--host', default='127.0.0.1',
                        help='address to listen on (default 127.0.0.1)')
    parser.add_argument('--port', type=int, default=8791,
                        help='port to listen on (default 8791; 0 picks one)')
    parser.add_argument('--log-level', default='INFO',
                        choices=('DEBUG', 'INFO', 'WARNING', 'ERROR'))
    parser.add_argument('--watch-stdin', action='store_true',
                        help='serve until standard input closes (for a parent '
                             'process that starts the service)')
    args = parser.parse_args(argv)
    logging.basicConfig(level=args.log_level, stream=sys.stderr,
                        format='%(asctime)s %(name)s %(levelname)s %(message)s')
    try:
        asyncio.run(_serve(args.host, args.port, watch_stdin=args.watch_stdin))
    except KeyboardInterrupt:
        pass
    return 0


def _stdin_closed(loop: asyncio.AbstractEventLoop) -> asyncio.Future:
    """A future that completes when standard input reaches its end, read on
    a thread of its own. A read that fails (a broken pipe, or no standard
    input at all) counts as the end."""
    closed = loop.create_future()

    def done() -> None:
        if not closed.done():
            closed.set_result(None)

    def watch() -> None:
        try:
            fd = sys.stdin.fileno()
            while os.read(fd, 256):
                pass
        except (AttributeError, OSError, ValueError):
            pass
        loop.call_soon_threadsafe(done)

    threading.Thread(target=watch, name='stdin-watch', daemon=True).start()
    return closed


async def _closed_for(service: Any, seconds: float, poll: float = 0.25) -> None:
    """Return once a client has come and gone and none has been connected
    for `seconds`: the browser tab of `hertzforge` with no command was
    closed. A reload reconnects within half a second, well inside it."""
    loop = asyncio.get_running_loop()
    while True:
        await asyncio.sleep(poll)
        left = service.last_closed
        if not service.connections and left is not None and loop.time() - left >= seconds:
            return


@contextlib.contextmanager
def _signalled(stop: Callable[[], None]) -> Iterator[None]:
    """Have the first Ctrl-C or SIGTERM ask the loop to `stop()`, and the next one end the process
    where it is: the recovery copies it is still writing would hold it for as long as they take.
    A thread other than the main one takes no signals, and is stopped by its caller."""
    loop, asked = asyncio.get_running_loop(), []

    def told(number: int, _frame: Any) -> None:
        if asked:
            os._exit(128 + number)
        asked.append(number)
        loop.call_soon_threadsafe(stop)

    before = {}
    with contextlib.suppress(ValueError):
        for number in (signal.SIGINT, signal.SIGTERM):
            before[number] = signal.signal(number, told)
    try:
        yield
    finally:
        for number, held in before.items():
            signal.signal(number, held)


async def _serve(host: str, port: int, *, watch_stdin: bool = False,
                 ready: Callable[[str, int], None] | None = None,
                 quit_when_closed: float | None = None, dialogs: bool = False) -> bool:
    """Serve on `host`:`port` until cancelled, until standard input
    closes with `watch_stdin`, or, with `quit_when_closed`, once no client
    has been connected for that many seconds after one was (`_closed_for`).
    The shell's built pages are served beside the protocol when the package
    carries them. `ready` is called with the bound address once the port is
    open. With `dialogs`, `files.choose` shows the system's file dialogs on this
    machine, for a browser on it. Returns whether a signal ended it (`_signalled`)."""
    from .server import SWITCH_INTERVAL, Service, preload, shell_folder, start

    # Process-wide setup, done here and not in start(), so a caller that
    # starts a server in its own process keeps its own settings. The heavy
    # imports (the core, numpy and scipy, what the operations reach)
    # load before the port opens: a launcher that waits for the line below
    # gets a service whose first project.open does not pay for them.
    preload()
    sys.setswitchinterval(SWITCH_INTERVAL)

    service = Service(dialogs=dialogs)
    server = await start(service, host, port, shell=shell_folder())
    bound = server.sockets[0].getsockname()
    # one line a launcher can wait for
    print(f'hertzforge analysis service listening on ws://{bound[0]}:{bound[1]}/',
          file=sys.stderr, flush=True)
    if ready is not None:
        ready(bound[0], bound[1])
    # the agent listener, while the station's seat setting is on (`agent_listener`); people's
    # listener above is the same with the seat on or off
    from .agent_listener import for_service
    seat = asyncio.ensure_future(for_service(service).watch())
    serving = asyncio.ensure_future(server.serve_forever())
    # what ends it besides its caller: a signal, the browser's tab or the parent's pipe
    closed = (asyncio.ensure_future(_closed_for(service, quit_when_closed))
              if quit_when_closed is not None else
              _stdin_closed(asyncio.get_running_loop()) if watch_stdin else None)
    if closed is not None:
        closed.add_done_callback(lambda _: serving.cancel())
    ended = []

    def stop() -> None:
        ended.append(True)
        # said when the signal comes, not once the clients have gone: that can take as long as
        # a recovery copy does, and a person who is told nothing does not know to stop it again
        with contextlib.suppress(OSError):               # its end of a pipe may have gone
            print('hertzforge analysis service: stopping; stop it again to end it at once',
                  file=sys.stderr, flush=True)
        serving.cancel()

    with _signalled(stop):
        try:
            try:
                await serving
            except asyncio.CancelledError:
                if not ended and (closed is None or not closed.done()):
                    raise
            finally:
                if closed is not None:
                    closed.cancel()
            # the parent may have gone, and its end of a pipe with it
            with contextlib.suppress(OSError):
                if not ended and watch_stdin and quit_when_closed is None:
                    print('hertzforge analysis service: standard input closed; stopping',
                          file=sys.stderr, flush=True)
        finally:
            seat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await seat
            # before the clients are waited for, and again for what they asked meanwhile
            await service.copies_written()
            server.close()
            await server.wait_closed()
            await service.copies_written()
            service.close()
    return bool(ended)


if __name__ == '__main__':
    sys.exit(main())
