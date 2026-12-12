"""The station's agent seat setting, as the analysis service reads it (docs/agent-seat.md).

The control service's admin command (`sds-control seat ...`) is the only writer of the setting;
the analysis service only reads it, with the same rules the control service applies, so one
setting turns the seat on or off for both services:

- no setting file: the seat is off;
- a file that is a link, not a plain file, or whose file or folder is owned by anyone but root
  or can be written by its group or by others: not honoured, the seat is off with the reason;
- a file that is not the format (unknown members included): not honoured, the same;
- enabled but with no admin password file (owned by root, a plain file, readable by root alone):
  not honoured;
- otherwise the setting: on or off, the site's ceiling, the agent listener's address and the
  installed clients with their certificate fingerprints and own ceilings.

The analysis service's agent listener binds the setting's address on the next port up
(`analysis_address`), so the two listeners never share a port.

On Windows the control service checks the folder's owner and access list through the system's
security calls; the analysis service does not read access lists, so there it honours no setting
and says so (the seat stays off for the analysis service).
"""

from __future__ import annotations

import ipaddress
import json
import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: the setting's file name, in the station's system folder
FILE = 'seat.json'
#: the admin password's hash, root's alone; only its presence is checked here
PASSWORD = 'seat_admin_password'
#: the station's certificate and key for the agent listeners (PEM)
CERT = 'seat_cert.pem'
KEY = 'seat_key.pem'
#: the file format's version
VERSION = 1
#: the highest seat level
MAX_LEVEL = 3
#: the longest installed client name
MAX_NAME = 64
#: the members the file holds; any other is refused
KNOWN = ('version', 'enabled', 'site_ceiling', 'listen', 'clients')


def system_folder() -> Path:
    """The station's system configuration folder, fixed (not read from the environment, which
    the user who starts the service sets): as the control service has it."""
    if sys.platform == 'darwin':
        return Path('/Library/Application Support/Hertzforge')
    if sys.platform == 'win32':
        return Path(r'C:\ProgramData\Hertzforge')
    return Path('/etc/hertzforge')


@dataclass(frozen=True)
class SeatPaths:
    """Where the setting lives, and whom its files may belong to: root alone on a station; a
    test names its own folder and its own account."""
    folder: Path
    owners: tuple[int, ...] = (0,)

    @classmethod
    def system(cls) -> SeatPaths:
        """The station's own setting folder."""
        return cls(system_folder())

    @property
    def file(self) -> Path:
        """The setting file."""
        return self.folder / FILE

    @property
    def password(self) -> Path:
        """The administrator password's hash file."""
        return self.folder / PASSWORD

    @property
    def cert(self) -> Path:
        """The station's certificate."""
        return self.folder / CERT

    @property
    def key(self) -> Path:
        """The station's private key."""
        return self.folder / KEY


@dataclass(frozen=True)
class InstalledClient:
    """An installed agent client: its name, its certificate's SHA-256 (64 lowercase hex
    digits) and its own ceiling level."""
    name: str
    sha256: str
    ceiling: int


@dataclass(frozen=True)
class Setting:
    """A setting file read and checked: on or off, the site ceiling, the address, the clients."""
    enabled: bool
    site_ceiling: int
    listen: tuple[str, int]
    clients: tuple[InstalledClient, ...]


@dataclass(frozen=True)
class SeatSummary:
    """The setting as the service honours it."""
    enabled: bool = False
    site_ceiling: int = 0
    listen: tuple[str, int] | None = None
    clients: tuple[InstalledClient, ...] = ()
    #: why a setting file there is not honoured, in words
    problem: str | None = None
    present: bool = False

    def client(self, sha256: str) -> InstalledClient | None:
        """The installed client a certificate's fingerprint names, while on."""
        if not self.enabled:
            return None
        return next((c for c in self.clients if c.sha256 == sha256), None)

    def words(self) -> str:
        """The log line's words for the setting."""
        if self.enabled:
            n = len(self.clients)
            return (f'agent seat: on, site ceiling {self.site_ceiling}, {n} installed '
                    f'client{"" if n == 1 else "s"}')
        return f'agent seat: off ({self.problem})' if self.problem else 'agent seat: off'


def _level(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_LEVEL:
        raise ValueError(f'"{what}" is not a level from 0 to {MAX_LEVEL}')
    return value


def _address(text: str) -> tuple[str, int]:
    """'127.0.0.1:8794' or '[::1]:8794' as (host, port), as Rust's SocketAddr parses it."""
    host, sep, port = text.rpartition(':')
    if not sep or not port.isdigit() or not 0 <= int(port) <= 65535:
        raise ValueError(f'"listen" ({text}) is not an address and port')
    if host.startswith('[') and host.endswith(']'):
        host = host[1:-1]
        if ipaddress.ip_address(host).version != 6:
            raise ValueError(f'"listen" ({text}) is not an address and port')
    else:
        try:
            if ipaddress.ip_address(host).version != 4:
                raise ValueError
        except ValueError:
            raise ValueError(f'"listen" ({text}) is not an address and port') from None
    return host, int(port)


def check_name(name: str) -> None:
    """Refuse (ValueError) a client name the station would refuse."""
    if not name.strip() or len(name) > MAX_NAME:
        raise ValueError(f'a client name has 1 to {MAX_NAME} characters')
    if any(ord(c) < 32 or 127 <= ord(c) < 160 for c in name):
        raise ValueError('a client name has no control characters')


def parse(text: str) -> Setting:
    """The setting a file's text holds, every member checked; unknown members are refused,
    so nothing the service does not read can ride in the file. Every fault is a ValueError
    (a type fault too): the caller reports one kind of fault, as the station does."""
    try:
        value = json.loads(text)
    except ValueError as error:
        raise ValueError(f'it is not readable JSON: {error}') from None
    if not isinstance(value, dict):
        raise ValueError('it is not a JSON object')  # noqa: TRY004
    extra = next((k for k in value if k not in KNOWN), None)
    if extra is not None:
        raise ValueError(f'it has a member this version does not read: "{extra}"')
    if value.get('version') != VERSION or isinstance(value.get('version'), bool):
        raise ValueError(f'its version is not {VERSION}')
    enabled = value.get('enabled')
    if not isinstance(enabled, bool):
        raise ValueError('"enabled" is not true or false')  # noqa: TRY004
    site_ceiling = _level(value.get('site_ceiling'), 'site_ceiling')
    listen = value.get('listen')
    if not isinstance(listen, str):
        raise ValueError('"listen" is not an address')  # noqa: TRY004
    address = _address(listen)
    clients: list[InstalledClient] = []
    if not isinstance(value.get('clients'), list):
        raise ValueError('"clients" is not a list')  # noqa: TRY004
    for c in value['clients']:
        if not isinstance(c, dict):
            raise ValueError('a client is not an object')  # noqa: TRY004
        extra = next((k for k in c if k not in ('name', 'sha256', 'ceiling')), None)
        if extra is not None:
            raise ValueError(f'a client has a member this version does not read: "{extra}"')
        name = c.get('name')
        if not isinstance(name, str):
            raise ValueError('a client has no name')  # noqa: TRY004
        check_name(name)
        sha = c.get('sha256')
        if not isinstance(sha, str):
            raise ValueError(f'client "{name}" has no sha256')  # noqa: TRY004
        if len(sha) != 64 or any(ch not in '0123456789abcdef' for ch in sha):
            raise ValueError(f'client "{name}": sha256 is not 64 lowercase hex digits')
        ceiling = _level(c.get('ceiling'), 'ceiling')
        if any(x.name == name for x in clients):
            raise ValueError(f'client "{name}" is installed twice')
        if any(x.sha256 == sha for x in clients):
            raise ValueError(f'client "{name}": its certificate is installed twice')
        clients.append(InstalledClient(name, sha, ceiling))
    return Setting(enabled, site_ceiling, address, tuple(clients))


def _rules(paths: SeatPaths, path: Path, what: str, private: bool) -> None:
    """Refuse (ValueError, the reason) a file or folder the rules do not allow: a link, an
    owner other than root (or a test's own account), writable by its group or others, and for
    a `private` file readable by them."""
    try:
        m = os.lstat(path)
    except OSError as error:
        raise ValueError(f'its {what} {path} cannot be read: {error.strerror}') from None
    if stat.S_ISLNK(m.st_mode):
        raise ValueError(f'its {what} {path} is a link')
    if m.st_uid not in paths.owners:
        raise ValueError(f'its {what} {path} is owned by user {m.st_uid}, not by root')
    mode = stat.S_IMODE(m.st_mode)
    if mode & 0o022:
        raise ValueError(f'its {what} {path} can be written by its group or by others '
                         f'(mode {mode:o})')
    if private and mode & 0o077:
        raise ValueError(f'its {what} {path} can be read by its group or by others '
                         f'(mode {mode:o})')


def _plain_file(path: Path) -> bool:
    """Whether `path` is there: False when it is not; ValueError when it is there but is a
    link or not a plain file."""
    try:
        m = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError as error:
        raise ValueError(f'{path} cannot be read: {error.strerror}') from None
    if stat.S_ISLNK(m.st_mode) or not stat.S_ISREG(m.st_mode):
        raise ValueError(f'{path} is not a plain file')
    return True


def read(paths: SeatPaths) -> tuple[Setting, bool] | None:
    """The setting and whether the admin password file is there, if the setting file is there
    and passes the rules. None: no file (the seat is off). ValueError: a file that is not
    honoured, and why."""
    if not _plain_file(paths.file):
        return None
    if sys.platform == 'win32':
        raise ValueError('the analysis service does not read the folder\'s access list on '
                         'Windows, so it honours no seat setting there')
    _rules(paths, paths.folder, 'folder', False)
    _rules(paths, paths.file, 'file', False)
    try:
        text = paths.file.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f'{paths.file} cannot be read: {error}') from None
    try:
        setting = parse(text)
    except ValueError as error:
        raise ValueError(f'{paths.file} is not a seat setting: {error}') from None
    password = _plain_file(paths.password)
    if password:
        _rules(paths, paths.password, 'password file', True)
    return setting, password


def summary(paths: SeatPaths) -> SeatSummary:
    """The setting as the service honours it (`read`, then the on rules)."""
    try:
        got = read(paths)
    except ValueError as error:
        return SeatSummary(problem=f"the station's seat setting is not honoured: {error}",
                           present=True)
    if got is None:
        return SeatSummary()
    setting, password = got
    if not setting.enabled:
        return SeatSummary(present=True)
    if not password:
        return SeatSummary(problem="the station's seat setting is not honoured: it is enabled "
                                   'but has no admin password', present=True)
    return SeatSummary(enabled=True, site_ceiling=setting.site_ceiling, listen=setting.listen,
                       clients=setting.clients, present=True)


def analysis_address(listen: tuple[str, int]) -> tuple[str, int]:
    """The analysis service's agent listener: the setting's host, the port after the control
    service's (8795 beside the default 8794). Port 0 stays 0 (a free port, for tests)."""
    host, port = listen
    if port == 0:
        return host, 0
    if port >= 65535:
        raise ValueError(f'the setting\'s port {port} leaves no port after it for the analysis '
                         'service')
    return host, port + 1

