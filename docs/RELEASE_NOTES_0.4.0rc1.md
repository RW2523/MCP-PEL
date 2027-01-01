# MCP-PEL 0.4.0rc1: release candidate notes

**Not a stable release.** For synthetic data on one DGX Spark. What is still open: [FINAL_ACCEPTANCE_CHECKLIST.md](FINAL_ACCEPTANCE_CHECKLIST.md).

## New since `v0.3.0`

- Voice in the workspace, recordings to text and text to sound, on the Spark's processor.
- Questions about a recorded film; 480p video that pauses while the board is hot.
- Private applications on the same computer, each write with its own approval.
- Collections, four ways to search, cited summaries and comparisons, structured output.
- The coder's test output with private-looking parts removed.
- About 20 defects fixed after a full code review ([REMEDIATION_2026-12-31.md](REMEDIATION_2026-12-31.md)).

81 tools ([TOOL_REFERENCE.md](TOOL_REFERENCE.md)). Database schema 0041 (chat tools, ADR-0060).

## Off by default

The extended Auto planner (not measured on the real model), 720p video, computer automation (simulated target only), the
application API, news, Telegram and calendar, private applications, bridged MCP servers.

## Not finished

- NVIDIA NOCA computer automation: mandatory, waits for a NOCA release with its sign-in fix.
- Long GPU work: this Spark gets too hot. The newest search, summary and comparison functions have never run on the real model.
- No check on a phone or tablet. No real calendar, private application or third-party MCP server.
- No disk encryption and no independent security review. **Do not use private data.**
- 382 critical findings in third-party container images, 299 fixable ([IMAGE_SCAN.md](IMAGE_SCAN.md)). All limits: [LIMITATIONS.md](LIMITATIONS.md).

## Upgrade from `v0.3.0`

Make a backup (`uv run python tools/backup.py backup`), stop the gateway, take the new code, run `uv sync --locked`, build the
pages (`make console-build`), run `uv run alembic upgrade head`, then start the gateway.
