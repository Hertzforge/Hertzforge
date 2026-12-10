"""An MCP adapter for the control service: one tool per method of the protocol description.

A thin layer on `hertzforge.client`, over the standard input and output (stdio) only, for an
agent host that speaks the Model Context Protocol. The tools are made when it starts from the
protocol description (`schema/interface.json`), so they never drift from the service
(`tools`). It needs the MCP SDK, an optional extra: ``pip install 'hertzforge[mcp]'``. Start it
with ``hertzforge client [--url ... --cert ... --key ... --server-cert ...] mcp`` or
``python -m hertzforge.mcp``; see `docs/client.md`, "The MCP Adapter".
"""

from __future__ import annotations

import re

LOWEST_SDK = (2, 3)


class SDKTooOld(ImportError):
    """The installed MCP SDK predates the 2.x server API the adapter is written to."""


def check_sdk(version: str) -> None:
    """Refuse (`SDKTooOld`) an MCP SDK `version` older than `LOWEST_SDK`: 1.x lacks the
    low-level server's handlers, and 2.3 is the first release the adapter was tested on."""
    found = tuple(int(n) for n in re.findall(r'\d+', version)[:2])
    if found < LOWEST_SDK:
        raise SDKTooOld(f'needs mcp {".".join(map(str, LOWEST_SDK))} or later; mcp {version} '
                        'is installed: upgrade it with "pip install -U \'hertzforge[mcp]\'"')
