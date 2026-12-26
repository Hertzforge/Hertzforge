"""The analysis service's agent listener and its watch on the station's seat setting
(docs/agent-seat.md, "The Analysis Service").

People reach the analysis service on its loopback listener, unchanged. Agent clients reach it
only here: a second listener that exists only while the station's seat setting is on, speaking
the same sds/1 over TLS 1.3 with the station's certificate, a client certificate required and
accepted only if its SHA-256 fingerprint is installed in the setting. It binds the setting's
address on the next port up (`seat_setting.analysis_address`).

`AgentSeat.watch` reads the setting every `POLL_S`. A change takes effect at once: the listener
binds, rebinds on a new address or closes, and an agent connection whose client is no longer
installed as it was (removed, its name or ceiling changed, or the seat off) is closed.

The setting pins a client by its certificate's fingerprint alone, as the control service does,
and Python's own TLS cannot accept a certificate no authority signed, so the TLS here is
pyOpenSSL's, over memory buffers, beneath the same WebSocket connection the people's listener
runs (`_TlsBridge`).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import ipaddress
import logging
import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from websockets.asyncio.server import ServerConnection, serve
from websockets.server import ServerProtocol

from . import agent_levels, seat_setting
from .protocol import refused
from .seat_lease import SeatLease
from .seat_setting import InstalledClient, SeatPaths, SeatSummary

log = logging.getLogger('hertzforge.service.agent')

#: how often the setting is read
POLL_S = 2.0
#: how long a connection has to finish its TLS handshake
HANDSHAKE_S = 10.0
#: how many connections may be in their TLS handshake at once, and from one address
MAX_HANDSHAKES = 16
MAX_HANDSHAKES_PER_PEER = 4
#: the close code and words for a connection whose client the setting no longer installs
DROPPED = 1008


class AgentClient:
    """An installed client on a connection: its name, fingerprint, own ceiling and the level it
    may work at here (its ceiling, never above the site's). What it may do at a request also
    depends on the station's seat (`standing`)."""

    def __init__(self, client: InstalledClient, site_ceiling: int,
                 folder: Path | None = None, lease: SeatLease | None = None) -> None:
        self.name: str = client.name
        self.sha256: str = client.sha256
        self.ceiling: int = client.ceiling
        self.level: int = min(client.ceiling, site_ceiling)
        #: the seat setting's folder, which no request of this client may name
        self.folder: Path | None = folder
        #: who to ask whether this client holds the station's seat
        self.lease: SeatLease = lease if lease is not None else SeatLease()

    async def standing(self, method: str, params: Any) -> tuple[int, bool | None]:
        """(level, holds) for a request: the level this client works at for it and whether it
        holds the seat (None when the control service cannot say). A request that only reads,
        or that `agent_levels.admit` refuses whatever the seat, asks nothing of the control
        service. Holding the seat, the client works at the lower of its level here and the
        level it holds the seat at."""
        try:
            need = agent_levels.level_of(method, params)
        except KeyError:
            return self.level, None
        if need is None or need == agent_levels.OBSERVE:
            return self.level, None
        holds, seat_level = await self.lease.standing(self.name)
        if holds and seat_level is not None:
            return min(self.level, seat_level), True
        return self.level, holds

    def guard(self, params: Any) -> None:
        """Refuse (`refused`) a request any of whose texts names the seat setting's folder or a
        file in it, by its path or another path to the same file (links followed), or a
        descriptor or process path: the station's key is there, readable by the service."""
        if self.folder is None:
            return
        for text in _texts(params):
            if reaches(self.folder, text):
                raise refused('a request from an agent may not name the station\'s seat '
                              'setting folder or anything in it', 'seat_folder')

    def admitted(self, summary: SeatSummary) -> bool:
        """Whether the setting still installs this client as it was, at the same level."""
        now = summary.client(self.sha256)
        return (now is not None and now.name == self.name and now.ceiling == self.ceiling
                and min(now.ceiling, summary.site_ceiling) == self.level)


def _texts(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [t for v in value.values() for t in _texts(v)]
    if isinstance(value, (list, tuple)):
        return [t for v in value for t in _texts(v)]
    return []


def reaches(folder: Path, text: str) -> bool:
    """Whether `text`, read as a path, is the seat folder, inside it, the same file as one of
    its entries, or a descriptor or process path."""
    if not text or '\x00' in text:
        return False
    if text.startswith(('/dev/fd', '/dev/stdin', '/proc/', '/dev/std')):
        return True
    try:
        real = os.path.realpath(os.path.expanduser(text))
        root = os.path.realpath(folder)
    except (OSError, ValueError):
        return True
    if real == root or real.startswith(root.rstrip(os.sep) + os.sep):
        return True
    try:
        seen = os.stat(real)
    except (OSError, ValueError):
        return False
    try:
        ids = {(m.st_dev, m.st_ino) for m in [os.stat(root)] + [
            os.stat(os.path.join(root, name)) for name in os.listdir(root)]}
    except OSError:
        # the folder cannot be listed: every path that exists is refused
        return True
    return (seen.st_dev, seen.st_ino) in ids


def _ssl_module() -> Any:
    try:
        from OpenSSL import SSL
    except ImportError:  # pragma: no cover - a declared dependency
        return None
    return SSL


def tls_context(paths: SeatPaths, installed: Callable[[str], bool]) -> Any:
    """The listener's TLS: 1.3 only, the station's certificate and key, a client certificate
    required and verified by its fingerprint being `installed` and its dates (`in_date`). No session
    tickets or cache, so every connection presents its certificate again. ValueError says why it cannot be made."""
    SSL = _ssl_module()
    if SSL is None:
        raise ValueError('pyOpenSSL is not installed, so the agent listener cannot verify a '
                         'client certificate by its fingerprint')
    context = SSL.Context(SSL.TLS_METHOD)
    context.set_min_proto_version(SSL.TLS1_3_VERSION)
    context.set_options(SSL.OP_NO_TICKET)
    context.set_session_cache_mode(SSL.SESS_CACHE_OFF)
    try:
        context.use_certificate_chain_file(str(paths.cert))
    except (SSL.Error, OSError) as error:
        raise ValueError(f'the station certificate {paths.cert} cannot be read ({error}); '
                         '`sds-control seat enable` makes it') from None
    try:
        context.use_privatekey_file(str(paths.key))
        context.check_privatekey()
    except (SSL.Error, OSError) as error:
        raise ValueError(f'the station key {paths.key} cannot be read or does not match the '
                         f'certificate ({error}); it must be readable by the account that runs '
                         'the service') from None

    def verify(_connection: Any, certificate: Any, _errno: int, depth: int, _ok: int) -> bool:
        # the chain is not checked against an authority: the certificate the client presents
        # is accepted when its fingerprint is installed, and its key is proven by the handshake
        if depth != 0:
            return True
        return in_date(certificate) and installed(fingerprint(certificate))

    context.set_verify(SSL.VERIFY_PEER | SSL.VERIFY_FAIL_IF_NO_PEER_CERT, verify)
    return context


def out_of_dates(begins: dt.datetime, ends: dt.datetime) -> str:
    """What to say of a certificate used outside its dates, and how it is renewed."""
    return (f'it is valid from {begins:%Y-%m-%d} to {ends:%Y-%m-%d}. Make a new certificate on the '
            'agent box and have it installed with `sds-control seat add-client <name> <cert.pem>`')


def in_date(certificate: Any) -> bool:
    """Whether now is within a pyOpenSSL certificate's dates, by this computer's clock; a line in
    the service's log where it is not."""
    dated = certificate.to_cryptography()
    begins, ends = dated.not_valid_before_utc, dated.not_valid_after_utc
    if begins <= dt.datetime.now(dt.UTC) <= ends:
        return True
    log.warning('a client certificate was refused: %s', out_of_dates(begins, ends))
    return False


def fingerprint(certificate: Any) -> str:
    """The SHA-256 of a pyOpenSSL certificate's DER bytes, 64 lowercase hex digits."""
    from OpenSSL import crypto
    return hashlib.sha256(crypto.dump_certificate(crypto.FILETYPE_ASN1, certificate)).hexdigest()


class _Gate:
    """The places for pending handshakes: `total` in all, `per_peer` for each address."""

    def __init__(self, total: int, per_peer: int) -> None:
        self.total, self.per_peer = total, per_peer
        self.all: int = 0
        self.by: dict[str, int] = {}

    def admit(self, peer: str) -> bool:
        if self.all >= self.total or self.by.get(peer, 0) >= self.per_peer:
            return False
        self.all += 1
        self.by[peer] = self.by.get(peer, 0) + 1
        return True

    def give_back(self, peer: str) -> None:
        self.all -= 1
        self.by[peer] -= 1
        if not self.by[peer]:
            del self.by[peer]


def _canonical(host: str) -> str:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    mapped = getattr(address, 'ipv4_mapped', None)
    return str(mapped or address)


class _Shim(asyncio.Transport):
    """What the WebSocket connection writes to and reads from: the TLS connection's plain side.
    Writes are encrypted into the bridge's raw transport; flow control is the raw transport's."""

    def __init__(self, bridge: _TlsBridge) -> None:
        super().__init__({'agent': bridge.agent})
        self.bridge: _TlsBridge = bridge
        self.closing: bool = False

    def get_extra_info(self, name: str, default: Any = None) -> Any:
        if name == 'agent':
            return self.bridge.agent
        if name == 'peer_sha256':
            return self.bridge.agent.sha256 if self.bridge.agent is not None else default
        return self.bridge.raw.get_extra_info(name, default)

    def write(self, data: bytes | bytearray | memoryview) -> None:
        if self.closing or self.bridge.raw.is_closing():
            return
        self.bridge.send(bytes(data))

    def writelines(self, chunks: Any) -> None:
        self.write(b''.join(chunks))

    def can_write_eof(self) -> bool:
        return False

    def write_eof(self) -> None:
        raise NotImplementedError('a TLS connection is closed, not half closed')

    def is_closing(self) -> bool:
        return self.closing or self.bridge.raw.is_closing()

    def close(self) -> None:
        if not self.closing:
            self.closing = True
            self.bridge.close()

    def abort(self) -> None:
        self.closing = True
        self.bridge.raw.abort()

    def pause_reading(self) -> None:
        self.bridge.raw.pause_reading()

    def resume_reading(self) -> None:
        self.bridge.raw.resume_reading()

    def is_reading(self) -> bool:
        return self.bridge.raw.is_reading()

    def set_write_buffer_limits(self, high: int | None = None, low: int | None = None) -> None:
        self.bridge.raw.set_write_buffer_limits(high, low)

    def get_write_buffer_size(self) -> int:
        return self.bridge.raw.get_write_buffer_size()

    def get_write_buffer_limits(self) -> tuple[int, int]:
        return self.bridge.raw.get_write_buffer_limits()

    def set_protocol(self, protocol: asyncio.BaseProtocol) -> None:
        self.bridge.inner = protocol  # type: ignore[assignment]

    def get_protocol(self) -> asyncio.BaseProtocol:
        return self.bridge.inner  # type: ignore[return-value]


class _TlsBridge(asyncio.Protocol):
    """One agent connection's TCP side: the TLS handshake over memory buffers, the client's
    fingerprint looked up, then the decrypted bytes handed to a WebSocket connection."""

    def __init__(self, listener: _Listener) -> None:
        self.listener: _Listener = listener
        self.SSL: Any = _ssl_module()
        self.raw: asyncio.Transport = None  # type: ignore[assignment]
        self.tls: Any = None
        self.peer: str = ''
        self.held: bool = False
        self.timer: asyncio.TimerHandle | None = None
        self.agent: AgentClient | None = None
        self.inner: ServerConnection | None = None

    # ---- the raw side ----------------------------------------------------------------------

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.raw = transport  # type: ignore[assignment]
        peer = transport.get_extra_info('peername') or ('?', 0)
        self.peer = f'{peer[0]}:{peer[1]}'
        if not self.listener.gate.admit(_canonical(str(peer[0]))):
            log.warning('agent connection from %s refused: %s handshakes are pending', self.peer,
                        'too many')
            transport.abort()
            return
        self.held = True
        self.tls = self.SSL.Connection(self.listener.context, None)
        self.tls.set_accept_state()
        self.timer = asyncio.get_running_loop().call_later(HANDSHAKE_S, self._no_handshake)

    def _give_back(self) -> None:
        if self.held:
            self.held = False
            self.listener.gate.give_back(_canonical(self.peer.rsplit(':', 1)[0]))
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def _no_handshake(self) -> None:
        log.warning('agent connection from %s refused: no handshake', self.peer)
        self._give_back()
        self.raw.abort()

    def _refuse(self, why: str) -> None:
        log.warning('agent connection from %s refused: %s', self.peer, why)
        self._give_back()
        self._flush()
        self.raw.abort()

    def data_received(self, data: bytes) -> None:
        if self.tls is None:
            return
        self.tls.bio_write(data)
        if self.inner is None:
            try:
                self.tls.do_handshake()
            except self.SSL.WantReadError:
                self._flush()
                return
            except self.SSL.Error as error:
                self._refuse(f'TLS handshake failed ({error})')
                return
            self._flush()
            self._give_back()
            if not self._handshaken():
                return
        self._read_plain()

    def _handshaken(self) -> bool:
        if self.tls.get_protocol_version_name() != 'TLSv1.3':
            self._refuse('not TLS 1.3')
            return False
        certificate = self.tls.get_peer_certificate()
        summary = self.listener.seat.summary
        installed = (summary.client(fingerprint(certificate)) if certificate is not None
                     else None)
        if installed is None:
            self._refuse('not installed')
            return False
        self.agent = AgentClient(installed, summary.site_ceiling, self.listener.seat.paths.folder,
                                 self.listener.seat.lease)
        self.inner = self.listener.connection()
        self.inner.connection_made(_Shim(self))
        log.info('agent "%s" connected from %s at level %d', self.agent.name, self.peer,
                 self.agent.level)
        return True

    def _read_plain(self) -> None:
        while self.inner is not None:
            try:
                chunk = self.tls.recv(65536)
            except self.SSL.WantReadError:
                break
            except self.SSL.ZeroReturnError:
                self.inner.eof_received()
                self.raw.close()
                break
            except self.SSL.Error as error:
                log.warning('agent connection from %s broke: %s', self.peer, error)
                self.raw.abort()
                break
            if not chunk:
                break
            self.inner.data_received(chunk)
        self._flush()

    def _flush(self) -> None:
        if self.tls is None or self.raw.is_closing():
            return
        while True:
            try:
                out = self.tls.bio_read(65536)
            except self.SSL.WantReadError:
                return
            if not out:
                return
            self.raw.write(out)

    def eof_received(self) -> bool | None:
        if self.inner is not None:
            self.inner.eof_received()
        return None

    def connection_lost(self, exc: Exception | None) -> None:
        self._give_back()
        self.listener.bridges.discard(self)
        if self.inner is not None:
            self.inner.connection_lost(exc)

    def pause_writing(self) -> None:
        if self.inner is not None:
            self.inner.pause_writing()

    def resume_writing(self) -> None:
        if self.inner is not None:
            self.inner.resume_writing()

    # ---- the plain side --------------------------------------------------------------------

    def send(self, data: bytes) -> None:
        try:
            self.tls.sendall(data)
        except self.SSL.Error as error:
            log.warning('agent connection from %s broke: %s', self.peer, error)
            self.raw.abort()
            return
        self._flush()

    def close(self) -> None:
        try:
            self.tls.shutdown()
        except self.SSL.Error:
            pass
        self._flush()
        self.raw.close()


class _Listener:
    """One bound agent listener."""

    def __init__(self, seat: AgentSeat, context: Any) -> None:
        self.seat: AgentSeat = seat
        self.context: Any = context
        self.gate: _Gate = _Gate(MAX_HANDSHAKES, MAX_HANDSHAKES_PER_PEER)
        self.bridges: set[_TlsBridge] = set()
        self.server: asyncio.Server | None = None
        # the WebSocket server whose connection handler runs each agent connection, as the
        # people's listener runs its own (`server.start`); it never listens itself
        self.ws: serve = serve(seat.handler, compression=None, max_size=seat.max_size,
                        ping_interval=seat.ping_interval, ping_timeout=seat.ping_timeout,
                        close_timeout=seat.close_timeout)

    def connection(self) -> ServerConnection:
        """A WebSocket connection for the agent listener, made as `serve` makes one."""
        protocol = ServerProtocol(max_size=self.seat.max_size, logger=self.ws.logger)
        return ServerConnection(protocol, self.ws, ping_interval=self.seat.ping_interval,
                                ping_timeout=self.seat.ping_timeout,
                                close_timeout=self.seat.close_timeout)

    def bridge(self) -> _TlsBridge:
        one = _TlsBridge(self)
        self.bridges.add(one)
        return one

    async def close(self) -> None:
        if self.server is not None:
            self.server.close()
        for bridge in list(self.bridges):
            if bridge.inner is not None:
                await self.seat.drop(bridge.inner, 1001, 'the agent listener closed')
            else:
                bridge.raw.abort()
        if self.server is not None:
            await self.server.wait_closed()


class AgentSeat:
    """The seat setting as last read, and the agent listener it calls for.

    `handler(socket)` runs one agent connection (the service's `Connection.serve`, its agent
    read from `socket.transport.get_extra_info('agent')`)."""

    def __init__(self, paths: SeatPaths, handler: Callable[[ServerConnection], Any], *,
                 max_size: int, ping_interval: float, ping_timeout: float,
                 close_timeout: float, lease: SeatLease | None = None) -> None:
        self.paths: SeatPaths = paths
        #: who to ask whether an agent holds the station's seat
        self.lease: SeatLease = lease if lease is not None else SeatLease()
        self.handler: Callable[[ServerConnection], Any] = handler
        self.max_size: int = max_size
        self.ping_interval: float = ping_interval
        self.ping_timeout: float = ping_timeout
        self.close_timeout: float = close_timeout
        self.summary: SeatSummary = SeatSummary()
        self.listener: _Listener | None = None
        #: where the listener is bound, as asked and as bound
        self.wanted: tuple[str, int] | None = None
        self.address: tuple[str, int] | None = None
        self.last_error: str | None = None

    async def refresh(self) -> None:
        """Read the setting once and act on it."""
        summary = await asyncio.to_thread(seat_setting.summary, self.paths)
        if summary != self.summary:
            self.summary = summary
            log.info('%s', summary.words())
            if summary.problem:
                log.warning('%s', summary.problem)
            await self._drop_uninstalled()
        want = None
        if summary.enabled and summary.listen is not None:
            try:
                want = seat_setting.analysis_address(summary.listen)
            except ValueError as error:
                self._error(str(error))
        if want != self.wanted:
            await self._unbind()
            if want is not None:
                await self._bind(want)

    async def watch(self, poll: float = POLL_S) -> None:
        """Read the setting every `poll` seconds until cancelled; the listener closes with it."""
        try:
            while True:
                try:
                    await self.refresh()
                except Exception:  # one bad read never ends the watch
                    log.exception('the seat setting could not be acted on')
                await asyncio.sleep(poll)
        finally:
            await self._unbind()

    def _error(self, why: str) -> None:
        if why != self.last_error:
            log.warning('the analysis agent listener is not open: %s', why)
            self.last_error = why

    async def _bind(self, want: tuple[str, int]) -> None:
        try:
            context = tls_context(self.paths, lambda fp: self.summary.client(fp) is not None)
        except ValueError as error:
            self._error(str(error))
            return
        listener = _Listener(self, context)
        try:
            listener.server = await asyncio.get_running_loop().create_server(
                listener.bridge, want[0], want[1])
        except OSError as error:
            self._error(f'cannot listen on {want[0]}:{want[1]}: {error.strerror or error}')
            return
        # the WebSocket server answers 503 to a connection opening once this one stops serving
        listener.ws.server = listener.server
        self.listener, self.wanted = listener, want
        self.address = listener.server.sockets[0].getsockname()[:2]
        self.last_error = None
        log.info('analysis agent listener on wss://%s:%d/ (TLS 1.3, installed client '
                 'certificates only)', *self.address)

    async def _unbind(self) -> None:
        if self.listener is not None:
            listener, self.listener = self.listener, None
            await listener.close()
            log.info('the analysis agent listener on %s:%d closed', *self.address)
        self.wanted = self.address = None
        # no agent is connected: the question to the control service waits for the next one
        await self.lease.close()

    async def drop(self, socket: ServerConnection, code: int, reason: str) -> None:
        """Close an agent connection with `code` and `reason`; abort it if that does not finish."""
        try:
            await asyncio.wait_for(socket.close(code, reason), timeout=self.close_timeout)
        except Exception:  # noqa: BLE001 - any failure to close cleanly ends in an abort
            socket.transport.abort()

    async def _drop_uninstalled(self) -> None:
        if self.listener is None:
            return
        for bridge in list(self.listener.bridges):
            if bridge.agent is not None and bridge.inner is not None and \
                    not bridge.agent.admitted(self.summary):
                log.warning('agent "%s" dropped: the seat setting no longer installs it as it '
                            'was', bridge.agent.name)
                await self.drop(bridge.inner, DROPPED,
                                'the station seat setting no longer installs this client')


def for_service(service: Any, paths: SeatPaths | None = None,
                lease: SeatLease | None = None) -> AgentSeat:
    """The agent seat of an analysis service (`server.Service`): each agent connection runs as a
    person's does (`server.Connection`), with its agent client, so every request is checked
    against the client's level first. Agent connections do not count as the people's
    (`Service.connections`), so a browser closing still ends `hertzforge` with no command."""
    from .server import CLOSE_TIMEOUT_S, MAX_INCOMING, PING_INTERVAL_S, PING_TIMEOUT_S, Connection

    async def handler(socket: ServerConnection) -> None:
        agent = socket.transport.get_extra_info('agent')
        await Connection(service, socket, agent=agent).serve()
        log.info('agent "%s" disconnected', agent.name)

    return AgentSeat(paths if paths is not None else SeatPaths.system(), handler,
                     max_size=MAX_INCOMING, ping_interval=PING_INTERVAL_S,
                     ping_timeout=PING_TIMEOUT_S, close_timeout=CLOSE_TIMEOUT_S, lease=lease)
