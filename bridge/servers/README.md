# Bridged MCP servers (ADR-0043)

One reviewed file per downstream MCP server: `<id>.toml`. Empty by default: nothing is bridged
until a file is reviewed and added here, its tools are permitted in a Cedar policy, and the
gateway runs with `PEL_ENABLE_BRIDGE`. A downloaded server also needs the owner's approval of the
download. The synthetic test server's file lives in `tests/fixtures/bridge/`.
