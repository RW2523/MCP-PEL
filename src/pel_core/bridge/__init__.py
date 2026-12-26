"""MCP server bridge (D1, ADR-0043): approved third-party MCP servers behind MCP-PEL's gates.

Each downstream server is a reviewed file in ``bridge/servers/``. Only the tools it lists are
exposed, under MCP-PEL's own names, descriptions and closed schemas; the downstream server's own
descriptions are never shown to anyone, and its tool definitions are pinned by digest (a change
refuses the call and is recorded as an incident). Every call runs the server in a confined step
with no network, is authorized and audited like any other tool, and its result is validated
against MCP-PEL's schema before it leaves.
"""
