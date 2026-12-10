"""``python -m hertzforge.mcp``: serve the control service's methods as MCP tools over stdio.

The station's address and this client's certificate come from the arguments, or else from the
environment: ``HERTZFORGE_URL``, ``HERTZFORGE_CLIENT_CERT``, ``HERTZFORGE_CLIENT_KEY`` and
``HERTZFORGE_SERVER_CERT``. The standard output is the MCP channel; the adapter writes nothing
else there, and says what goes wrong on the standard error.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import sys
from typing import IO, Any

from hertzforge.client import CONTROL_URL, Client
from hertzforge.client.core import tls_context

#: the environment variable each connection argument falls back on
ENVIRONMENT = {'url': 'HERTZFORGE_URL', 'cert': 'HERTZFORGE_CLIENT_CERT',
               'key': 'HERTZFORGE_CLIENT_KEY', 'server_cert': 'HERTZFORGE_SERVER_CERT'}


def add_arguments(parser: argparse.ArgumentParser, connection: bool = True) -> None:
    """The adapter's own arguments; with `connection`, the station's address and the
    certificates as well (the client command line has those already)."""
    if connection:
        parser.add_argument('--url', help='the control service\'s address (wss://... for the '
                                          'agent listener); default $HERTZFORGE_URL, else '
                                          f'{CONTROL_URL}')
        parser.add_argument('--cert', help='this client\'s certificate (PEM); default '
                                           '$HERTZFORGE_CLIENT_CERT')
        parser.add_argument('--key', help='its private key (PEM), when not in --cert; default '
                                          '$HERTZFORGE_CLIENT_KEY')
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
                                      'one JSON object per line')


def parser() -> argparse.ArgumentParser:
    """The adapter's command line."""
    top = argparse.ArgumentParser(
        prog='python -m hertzforge.mcp',
        description='Serve the Hertzforge control service\'s methods as MCP tools over stdio, '
                    'one tool per method of the protocol description.')
    add_arguments(top)
    return top


def connection(args: argparse.Namespace) -> dict[str, Any]:
    """The address and certificates, from the arguments or else the environment."""
    found = {key: getattr(args, key, None) or os.environ.get(env) or None
             for key, env in ENVIRONMENT.items()}
    found['url'] = found['url'] or CONTROL_URL
    return found


def run(args: argparse.Namespace, url: str = CONTROL_URL, cert: str | None = None,
        key: str | None = None, server_cert: str | None = None,
        timeout: float | None = None) -> int:
    """Serve until the standard input ends; answers the exit status (2 when it cannot
    start)."""
    try:
        from .server import serve
    except ImportError as error:
        print(f'hertzforge mcp: the MCP SDK is not installed ({error}); install it with '
              '"pip install \'hertzforge[mcp]\'"', file=sys.stderr)
        return 2
    with contextlib.ExitStack() as stack:
        try:
            if cert or key or server_cert:
                if not url.startswith('wss://'):
                    raise ValueError('a certificate is for a TLS listener: give a wss:// '
                                     'address')
                tls_context(cert, key, server_cert)
            client = Client(url, cert=cert, key=key, server_cert=server_cert,
                            service='control', timeout=timeout)
            log: IO[str] | None = (stack.enter_context(open(args.log, 'a', encoding='utf-8'))
                                   if args.log else None)
        except (OSError, ValueError) as error:
            print(f'hertzforge mcp: {error}', file=sys.stderr)
            return 2
        try:
            asyncio.run(serve(client, args.interface, args.only, log))
        except FileNotFoundError as error:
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
