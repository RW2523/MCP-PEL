# Bridge test fixtures (ADR-0043)

`synthetic.toml` is the reviewed bridge file of MCP-PEL's synthetic test server
(`pel_core.bridge.servers.synthetic`). If that server's tools change, its `remote_digest` pins
must be reviewed again: list the tools over stdio with the MCP client and apply
`pel_core.bridge.config.remote_digest` to each definition
(`tests/unit/test_d1_mcp_bridge.py::test_the_pinned_digests_match_the_synthetic_server` shows how).
