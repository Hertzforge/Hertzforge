"""Names the sds/1 protocol fixes (`schema/PROTOCOL.md`)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _version
from typing import Any

PROTOCOL = 'sds/1'
SERVICE = 'analysis'
#: the interface version in `hello`, major.minor: the minor raised for an additive change, the
#: major for a breaking one (`schema/PROTOCOL.md`, "Interface Version")
INTERFACE = '1.4'

try:
    VERSION = _version('hertzforge')
except PackageNotFoundError:            # pragma: no cover - source tree only
    VERSION = '0.0.0'

#: the error codes a response may carry
ERROR_CODES = ('bad_request', 'unknown_method', 'not_found', 'refused',
               'internal')


class ProtocolError(Exception):
    """A request answered with an error response. `message` names the cause
    in words a user can act on; `reason` (optional) names it for a program,
    with `detail`, as `schema/PROTOCOL.md` ("Messages") describes."""

    def __init__(self, code: str, message: str, reason: str | None = None,
                 detail: dict[str, Any] | None = None) -> None:
        if code not in ERROR_CODES:
            raise ValueError(f'unknown error code {code!r}')
        if not message:
            raise ValueError('an error must say what went wrong')
        super().__init__(message)
        self.code: str = code
        self.message: str = message
        self.reason: str | None = reason
        self.detail: dict[str, Any] | None = detail


def bad_request(message: str) -> ProtocolError:
    """An error for a request whose method exists but whose params are
    wrong."""
    return ProtocolError('bad_request', message)


def not_found(message: str) -> ProtocolError:
    """An error for a dataset, handle, channel or operation that does not
    exist."""
    return ProtocolError('not_found', message)


def refused(message: str, reason: str | None = None,
            detail: dict[str, Any] | None = None) -> ProtocolError:
    """An error for a well-formed request the service will not carry out,
    such as an operation run on the wrong kind of dataset; `reason` names
    the cause for a program."""
    return ProtocolError('refused', message, reason, detail)


@contextmanager
def core_refusals() -> Iterator[None]:
    """Refuse, in its own words, a ValueError or an OSError the block raises.

    A ValueError is how the core says a request cannot be carried out, its
    message naming the cause, so the user reads that message. An OSError is
    a file or folder that is not there or cannot be read or written: the
    user's own input, refused in the operating system's words with the path
    after them. Any other exception passes on: the server logs it and
    answers that the request failed inside the service. Every operation
    refuses through this one rule, so which errors a user reads as a refusal
    does not depend on the module that ran them."""
    try:
        yield
    except ValueError as error:
        raise refused(str(error)) from None
    except OSError as error:
        where = f': {error.filename}' if error.filename else ''
        raise refused(f'{error.strerror or error}{where}') from None


def refusing(call: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """`call(*args, **kwargs)` under `core_refusals`."""
    with core_refusals():
        return call(*args, **kwargs)


def hello(working_s: float | None = None) -> dict:
    """The `hello` message the server sends first on every connection, with `working_s`, how
    often it names the requests it is still working on, when it does."""
    message = {'type': 'hello', 'protocol': PROTOCOL, 'service': SERVICE,
               'version': VERSION, 'interface': INTERFACE}
    if working_s is not None:
        message['working_s'] = working_s
    return message
