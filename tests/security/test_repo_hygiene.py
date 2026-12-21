"""Repository hygiene: nothing secret, private or unpinned gets committed."""

from __future__ import annotations

import importlib.metadata
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from pel_core.settings import Settings

REPO = Path(__file__).resolve().parents[2]

FORBIDDEN_SUFFIXES = (
    ".pem", ".key", ".crt", ".p12", ".pfx", ".sqlite", ".sqlite3", ".db",
    ".safetensors", ".gguf", ".ckpt", ".pt", ".pth", ".onnx", ".engine",
)  # fmt: skip
FORBIDDEN_NAMES = (".env",)

REQUIRED_IGNORE_PATTERNS = (
    ".env", "*.pem", "*.key", "var/", "datasets/", "artifacts/", "models/",
    "*.safetensors", "*.gguf", "*.sqlite", ".venv/",
)  # fmt: skip



def _pyproject() -> dict[str, object]:
    return tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))


def _candidate_files() -> list[str]:
    """Tracked files plus new files git would add. Skips if this is not a git checkout."""
    git = shutil.which("git")
    if git is None or not (REPO / ".git").exists():
        pytest.skip("not a git checkout")
    completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
        (git, "ls-files", "-z", "--cached", "--others", "--exclude-standard"),
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    )
    return [name for name in completed.stdout.split("\0") if name]


def test_gitignore_covers_secrets_data_and_weights() -> None:
    lines = set((REPO / ".gitignore").read_text(encoding="utf-8").splitlines())
    missing = [pattern for pattern in REQUIRED_IGNORE_PATTERNS if pattern not in lines]
    assert not missing


def test_no_secret_data_or_weight_files_would_be_committed() -> None:
    offenders = [
        name
        for name in _candidate_files()
        if name.lower().endswith(FORBIDDEN_SUFFIXES) or Path(name).name in FORBIDDEN_NAMES
    ]
    assert not offenders


def test_env_example_holds_placeholders_only_and_defaults_to_real_mode() -> None:
    values: dict[str, str] = {}
    for line in (REPO / ".env.example").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition("=")
        assert separator == "=", line
        values[key] = value
    assert values["PEL_MODE"] == "real"
    assert values["PEL_ENABLE_TEST_IDENTITY"] == "false"
    assert values["PEL_ENABLE_MOCK_ADAPTERS"] == "false"
    known = {f"PEL_{name}".upper(): name for name in Settings.model_fields}
    assert set(values) <= set(known)
    # Every value is the setting's own default: defaults hold no secrets, and the example
    # cannot drift from the code.
    for key, value in values.items():
        default = Settings.model_fields[known[key]].default
        rendered = str(default.value if hasattr(default, "value") else default)
        expected = rendered.lower() if isinstance(default, bool) else rendered.rstrip("/")
        assert value == expected, (key, value, expected)


def test_every_direct_dependency_is_pinned_exactly() -> None:
    data = _pyproject()
    project = data["project"]
    groups = data["dependency-groups"]
    assert isinstance(project, dict)
    assert isinstance(groups, dict)
    requirements = [*project["dependencies"], *groups["dev"]]
    assert requirements
    assert all("==" in requirement for requirement in requirements), requirements


def test_lockfile_is_present() -> None:
    assert (REPO / "uv.lock").is_file()


def test_installed_mcp_sdk_matches_the_pin() -> None:
    project = _pyproject()["project"]
    assert isinstance(project, dict)
    pinned = next(r for r in project["dependencies"] if r.startswith("mcp=="))
    assert importlib.metadata.version("mcp") == pinned.removeprefix("mcp==")


def test_blueprint_and_instructions_are_in_their_canonical_places() -> None:
    assert (REPO / "CLAUDE.md").is_file()
    assert (REPO / "docs" / "IMPLEMENTATION_BLUEPRINT.md").is_file()
