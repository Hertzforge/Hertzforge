"""An MCP adapter for the control service: one tool per method of the protocol description.

A thin layer on `hertzforge.client`, over the standard input and output (stdio) only, for an
agent host that speaks the Model Context Protocol. The tools are made when it starts from the
protocol description (`schema/interface.json`), so they never drift from the service
(`tools`). It needs the MCP SDK, an optional extra: ``pip install 'hertzforge[mcp]'``. Start it
with ``hertzforge client [--url ... --cert ... --key ... --server-cert ...] mcp`` or
``python -m hertzforge.mcp``; see `docs/client.md`, "The MCP Adapter".
"""
