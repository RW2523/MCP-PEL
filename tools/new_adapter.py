"""Write a draft adapter from the SDK template (D1, ADR-0040).

    uv run python tools/new_adapter.py <id> --tool <registered_tool> [--port 18080]

The draft goes to adapters/drafts/<id>/ (manifest, adapter skeleton, test). The gateway never
reads that folder: activation is a reviewed change that moves the manifest to
adapters/manifests/ and passes tools/certify_adapter.py. Nothing is downloaded or started.
"""

from __future__ import annotations

import argparse
import re
import string
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "adapters" / "templates" / "http_service"
DRAFTS = ROOT / "adapters" / "drafts"
ID = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
TOOL = re.compile(r"^[a-z][a-z0-9_]{2,63}$")


def write_draft(app_id: str, tool: str, port: int, drafts: Path = DRAFTS) -> Path:
    if not ID.match(app_id):
        raise ValueError("id: lowercase letters, digits, - and _, starting with a letter")
    if not TOOL.match(tool):
        raise ValueError("tool: a registered tool name")
    if not 1024 <= port <= 65535:
        raise ValueError("port: 1024-65535")
    target = drafts / app_id
    if target.exists():
        raise FileExistsError(f"{target} exists; nothing was changed")
    stem = re.sub(r"[^a-z0-9]", "_", app_id)
    values = {
        "app_id": app_id, "display_name": app_id, "category": "inference",
        "source": "https://example.invalid/fill-in-the-official-repository",
        "license": "UNREVIEWED", "accelerator": "nvidia_gb10", "health_path": "/health",
        "tool": tool, "operation": f"{stem}.run", "port": str(port),
        "class_stem": "".join(part.capitalize() for part in stem.split("_")),
        "setting_stem": stem.upper(), "app_stem": stem,
    }  # fmt: skip
    target.mkdir(parents=True)
    for template, name in (("manifest.toml.tmpl", f"{app_id}.toml"),
                           ("adapter.py.tmpl", "adapter.py"),
                           ("test_adapter.py.tmpl", "test_adapter.py")):  # fmt: skip
        text = string.Template((TEMPLATES / template).read_text()).substitute(values)
        (target / name).write_text(text)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("app_id")
    parser.add_argument("--tool", required=True)
    parser.add_argument("--port", type=int, default=18080)
    args = parser.parse_args(argv)
    try:
        target = write_draft(args.app_id, args.tool, args.port)
    except (ValueError, FileExistsError) as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2
    print(f"draft written to {target.relative_to(ROOT)}; certify it with:")
    print(f"  uv run python tools/certify_adapter.py {target.relative_to(ROOT)}/{args.app_id}.toml")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
