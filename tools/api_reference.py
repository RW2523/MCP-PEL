"""Generate the application API's reference from the code (AP4, ADR-0045).

Writes the OpenAPI 3.1 document and the generated tables of the guide (between its
``<!-- generated:... -->`` markers); the guide's own text is written by hand and kept.

    uv run python tools/api_reference.py           # write both
    uv run python tools/api_reference.py --check   # exit 1 if either differs
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pel_core.api.openapi import ERRORS, build  # noqa: E402
from pel_core.catalog import SCOPE_GROUPS, all_groups, tool_scopes  # noqa: E402
from pel_core.scopes import required_scope  # noqa: E402

DOCUMENT = ROOT / "docs" / "openapi" / "application-api-v1.json"
GUIDE = ROOT / "docs" / "APPLICATION_API.md"


def document() -> dict[str, Any]:
    groups, _, _ = all_groups(ROOT)
    return build({c.name: c for _, _, defined in groups for c in defined}, tool_scopes(ROOT))


def endpoints(doc: dict[str, Any]) -> str:
    by_tag: dict[str, list[str]] = {}
    for path, methods in doc["paths"].items():
        for method, op in methods.items():
            summary = op["summary"].split(". ")[0].rstrip(".")
            scope = op["x-pel-scope"]
            scope = f"`{scope}`" if re.fullmatch(r"[a-z_]+:(read|write)", scope) else scope
            by_tag.setdefault(op["tags"][0], []).append(
                f"| `{method.upper()} {path[1:]}` | {summary} | {scope} |"
            )
    lines: list[str] = []
    for tag, rows in by_tag.items():
        lines += [f"### {tag}", "", "| Method and path | What it does | Scope |", "|---|---|---|"]
        lines += [*rows, ""]
    return "\n".join(lines).rstrip()


def scopes() -> str:
    groups, _, _ = all_groups(ROOT)
    lines = ["| Scope | Allows |", "|---|---|",
             "| `conversations:read` | the person's conversations, answers and projects |",
             "| `conversations:write` | starting, changing and deleting them |"]  # fmt: skip
    for title, _, defined in groups:
        needed: dict[str, list[str]] = {}
        for c in defined:
            needed.setdefault(required_scope(c, SCOPE_GROUPS[title]), []).append(f"`{c.name}`")
        lines += [f"| `{scope}` | {', '.join(sorted(needed[scope]))} |" for scope in sorted(needed)]
    return "\n".join(lines)


def errors() -> str:
    return "\n".join(["| Status | Codes |", "|---|---|",
                      *(f"| {status} | {text} |" for status, text in ERRORS.items())])  # fmt: skip


def render() -> dict[Path, str]:
    doc = document()
    guide = GUIDE.read_text(encoding="utf-8")
    for name, body in (("endpoints", endpoints(doc)), ("scopes", scopes()), ("errors", errors())):
        start, end = f"<!-- generated:{name} -->", f"<!-- /generated:{name} -->"
        if guide.count(start) != 1 or guide.count(end) != 1:
            raise SystemExit(f"{GUIDE.name}: the {name} markers are missing")
        before, rest = guide.split(start)
        guide = f"{before}{start}\n\n{body}\n\n{end}{rest.split(end)[1]}"
    return {DOCUMENT: json.dumps(doc, indent=1, ensure_ascii=False) + "\n", GUIDE: guide}


def main() -> int:
    stale = 0
    for path, wanted in render().items():
        name = path.relative_to(ROOT)
        if "--check" in sys.argv:
            current = path.read_text(encoding="utf-8") if path.is_file() else ""
            print(f"{name} is " + ("current" if current == wanted else
                                   "out of date: run tools/api_reference.py"))  # fmt: skip
            stale += current != wanted
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(wanted, encoding="utf-8")
            print(f"wrote {name}")
    return 1 if stale else 0


if __name__ == "__main__":
    raise SystemExit(main())
