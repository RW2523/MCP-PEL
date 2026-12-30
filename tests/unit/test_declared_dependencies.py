"""Every third-party package the code imports is declared directly (stabilization R09).

``cryptography``, ``pyjwt``, ``jsonschema`` and ``anyio`` were imported by MCP-PEL but arrived
only as dependencies of other packages, so an upstream change could drop or re-version them
silently. This reads every import in ``src/pel_core`` and requires a pinned, direct declaration.
"""

from __future__ import annotations

import ast
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IMPORT_TO_DIST = {"jwt": "pyjwt", "pydantic_settings": "pydantic-settings", "psycopg": "psycopg"}


def _third_party_imports() -> set[str]:
    names: set[str] = set()
    for path in (ROOT / "src/pel_core").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names.add(node.module.split(".")[0])
    return {n for n in names if n not in sys.stdlib_module_names and n not in {"pel_core"}}


def _declared() -> dict[str, str]:
    file = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pins: dict[str, str] = {}
    # The speech group is not a dependency of the package (GPL parts in its wheel, ADR-0050).
    for spec in [*file["project"]["dependencies"], *file["dependency-groups"]["speech"]]:
        name, _, version = spec.partition("==")
        pins[name.split("[")[0].lower()] = version
    return pins


def test_every_imported_package_is_a_pinned_direct_dependency() -> None:
    declared = _declared()
    missing = sorted(
        name for name in _third_party_imports()
        if IMPORT_TO_DIST.get(name, name.replace("_", "-")).lower() not in declared
    )  # fmt: skip
    assert missing == []
    assert all(version for version in declared.values())  # every one pinned exactly
