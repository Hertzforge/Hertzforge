"""``python -m hertzforge.mcp``: serve the control service's methods, or with
``--service analysis`` the analysis service's, as MCP tools over stdio.

The station's address and this client's certificate come from the arguments, or else from the
environment: ``HERTZFORGE_URL``, ``HERTZFORGE_CLIENT_CERT``, ``HERTZFORGE_CLIENT_KEY`` and
``HERTZFORGE_SERVER_CERT``. The adapter acts for an agent, so it connects only to the agent
listener: it refuses to start without a ``wss://`` address and this client's certificate and key,
and never falls back on the people's listener. The standard output is the MCP channel; the adapter writes nothing
else there, and says what goes wrong on the standard error.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import sys
from typing import Any

from hertzforge.client import Client, check_agent_listener
from hertzforge.client.core import tls_context

from . import SDKTooOld
from .skills import SkillError

#: the environment variable each connection argument falls back on
ENVIRONMENT = {'url': 'HERTZFORGE_URL', 'cert': 'HERTZFORGE_CLIENT_CERT',
               'key': 'HERTZFORGE_CLIENT_KEY', 'server_cert': 'HERTZFORGE_SERVER_CERT'}


def add_arguments(parser: argparse.ArgumentParser, connection: bool = True) -> None:
    """The adapter's own arguments; with `connection`, the station's address and the
    certificates as well (the client command line has those already)."""
    if connection:
        parser.add_argument('--service', choices=('control', 'analysis'), default='control',
                            help='the service whose methods are the tools (default control); the '
                                 'analysis service is on the port after the control service\'s')
        parser.add_argument('--url', help='the agent listener\'s address (wss://...); default '
                                          '$HERTZFORGE_URL. Required: there is no default')
        parser.add_argument('--cert', help='this client\'s certificate (PEM); default '
                                           '$HERTZFORGE_CLIENT_CERT. Required')
        parser.add_argument('--key', help='its private key (PEM); default '
                                          '$HERTZFORGE_CLIENT_KEY. Required')
        parser.add_argument('--server-cert', help='the listener\'s certificate (PEM), the only '
                                                  'one trusted; default $HERTZFORGE_SERVER_CERT')
        parser.add_argument('--timeout', type=float, default=120.0,
                            help='seconds to wait for each answer (default 120)')
    parser.add_argument('--interface', help='the protocol description (interface.json); '
                                            'default $HERTZFORGE_INTERFACE, else the '
                                            'repository\'s schema/interface.json')
    parser.add_argument('--only', action='append', default=[], metavar='PATTERN',
                        help='list only the methods that match, such as "random.*" or '
                             '"seat.*" (repeatable; default every method)')
    parser.add_argument('--log', help='append a transcript here: every call, answer and event, '
                                      'one JSON object per line, leases redacted and live '
                                      'data counted; rotated to <file>.1 at 16 MB')


def parser() -> argparse.ArgumentParser:
    """The adapter's command line."""
    top = argparse.ArgumentParser(
        prog='python -m hertzforge.mcp',
        description='Serve the Hertzforge control or analysis service\'s methods as MCP tools over stdio, '
                    'one tool per method of the protocol description.')
    add_arguments(top)
    return top


def connection(args: argparse.Namespace) -> dict[str, Any]:
    """The address and certificates, from the arguments or else the environment."""
    found = {key: getattr(args, key, None) or os.environ.get(env) or None
             for key, env in ENVIRONMENT.items()}
    return found


def run(args: argparse.Namespace, url: str | None = None, cert: str | None = None,
        key: str | None = None, server_cert: str | None = None,
        timeout: float | None = None) -> int:
    """Serve until the standard input ends; answers the exit status (2 when it cannot
    start: no agent listener's address, certificate and key, or no MCP SDK)."""
    try:
        url = check_agent_listener(url, cert, key)
    except ValueError as error:
        print(f'hertzforge mcp: {error}', file=sys.stderr)
        return 2
    try:
        from .server import Transcript, serve
    except SDKTooOld as error:
        print(f'hertzforge mcp: {error}', file=sys.stderr)
        return 2
    except ImportError as error:
        print(f'hertzforge mcp: the MCP SDK is not installed ({error}); install it with '
              '"pip install \'hertzforge[mcp]\'"', file=sys.stderr)
        return 2
    with contextlib.ExitStack() as stack:
        try:
            tls_context(cert, key, server_cert)
            client = Client(url, cert=cert, key=key, server_cert=server_cert,
                            service=args.service or 'control', timeout=timeout)
            log = Transcript(args.log) if args.log else None
            if log is not None:
                stack.callback(log.close)
        except (OSError, ValueError) as error:
            print(f'hertzforge mcp: {error}', file=sys.stderr)
            return 2
        try:
            asyncio.run(serve(client, args.interface, args.only, log))
        except (FileNotFoundError, SkillError) as error:
            print(f'hertzforge mcp: {error}', file=sys.stderr)
            return 2
        except KeyboardInterrupt:
            return 130
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the adapter on `argv`."""
    args = parser().parse_args(argv)
    return run(args, timeout=args.timeout, **connection(args))


if __name__ == '__main__':
    sys.exit(main())
