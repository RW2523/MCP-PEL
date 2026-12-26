"""Draft an adapter from a local application's OpenAPI document (D1; drafts only).

    uv run python tools/import_openapi.py <spec.json|spec.yaml> --app <id> \\
        --base-url http://127.0.0.1:<port> [--tool <tool_name>]

Reads the file only (never the network). Writes adapters/drafts/<id>/: the SDK scaffold
(manifest, adapter skeleton, test) and operations.toml, where every operation is disabled.
Only applications MCP-PEL runs on 127.0.0.1 (owner decision 2026-12-26).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from new_adapter import DRAFTS, write_draft  # noqa: E402

from pel_core.sdk.kit import loopback_url  # noqa: E402
from pel_core.sdk.openapi import SpecRefused, import_spec, load_spec, operations_toml  # noqa: E402


def import_to_draft(spec: Path, app_id: str, base_url: str, tool: str | None = None,
                    drafts: Path = DRAFTS) -> Path:  # fmt: skip
    url = loopback_url(base_url)  # refuses anything but MCP-PEL's own loopback application
    result = import_spec(load_spec(spec))
    first = next((op.name for op in result.operations if op.importable), None)
    tool_name = tool or first
    if tool_name is None:
        raise SpecRefused("no operation could be typed closely enough to import")
    target = write_draft(app_id, tool_name, int(url.rsplit(":", 1)[1]), drafts)
    (target / "operations.toml").write_text(operations_toml(result, url))
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("spec", type=Path)
    parser.add_argument("--app", required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--tool")
    args = parser.parse_args(argv)
    try:
        target = import_to_draft(args.spec, args.app, args.base_url, args.tool)
    except (SpecRefused, ValueError, FileExistsError, OSError) as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2
    print(f"draft written to {target.relative_to(ROOT) if target.is_relative_to(ROOT) else target}")
    print("every operation is disabled; review operations.toml, then make certify MANIFEST=...")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
