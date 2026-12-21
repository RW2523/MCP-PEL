"""Offline regression tests for the end-to-end code audit (2026-12-21)."""

from __future__ import annotations

import argparse
import tomllib
from pathlib import Path
from typing import Annotated

import pytest
from pydantic import Field

from pel_core.cli import cmd_seed_dev_registry
from pel_core.errors import PelError
from pel_core.gateway.job_tools import GENERATE_TEXT_ARGUMENT_BYTES, GenerateTextRequest
from pel_core.gateway.mcp_server import _to_tool
from pel_core.guard import parse_arguments
from pel_core.registry.jobs import (
    CANCEL_JOB,
    GENERATE_TEXT,
    GET_JOB_RESULT,
    GET_JOB_STATUS,
    SUBMIT_MOCK_TASK,
)
from pel_core.schemas import Contract
from pel_core.secrets import SecretFileError
from pel_core.settings import Settings

REPO = Path(__file__).resolve().parents[2]


def test_tools_that_create_or_change_jobs_are_not_advertised_as_read_only() -> None:
    for writer in (SUBMIT_MOCK_TASK, GENERATE_TEXT, CANCEL_JOB):
        hints = _to_tool(writer).annotations
        assert hints is not None
        assert hints.read_only_hint is False, writer.name
    for adder in (SUBMIT_MOCK_TASK, GENERATE_TEXT):  # each call starts a new job
        assert _to_tool(adder).annotations.idempotent_hint is False, adder.name  # type: ignore[union-attr]
    # Cancelling again has no further effect (R07: destructive and idempotent).
    cancel = _to_tool(CANCEL_JOB).annotations
    assert cancel is not None
    assert cancel.destructive_hint is True
    assert cancel.idempotent_hint is True
    for reader in (GET_JOB_STATUS, GET_JOB_RESULT):
        hints = _to_tool(reader).annotations
        assert hints is not None
        assert hints.read_only_hint is True, reader.name


def test_generate_text_accepts_its_full_advertised_prompt() -> None:
    longest_ascii = {"prompt": "a" * 16_000, "max_tokens": 2048, "wait_seconds": 20}
    longest_non_ascii = {"prompt": "\u00e9" * 16_000}  # escaped to 6 bytes each
    for arguments in (longest_ascii, longest_non_ascii):
        parse_arguments(GenerateTextRequest, arguments, max_bytes=GENERATE_TEXT_ARGUMENT_BYTES)
    with pytest.raises(PelError):
        parse_arguments(
            GenerateTextRequest, {"prompt": "a" * 16_001}, max_bytes=GENERATE_TEXT_ARGUMENT_BYTES
        )


def test_other_capabilities_keep_the_small_default_limit() -> None:
    class Text(Contract):
        text: Annotated[str, Field(max_length=100_000)]

    with pytest.raises(PelError):
        parse_arguments(Text, {"text": "a" * 3_000})


def test_runtime_imports_are_runtime_dependencies() -> None:
    project = tomllib.loads((REPO / "pyproject.toml").read_text())
    runtime = {d.split("==")[0] for d in project["project"]["dependencies"]}
    assert "httpx2" in runtime


def test_seeding_refuses_a_shared_identity_file(tmp_path: Path) -> None:
    identities = tmp_path / "dev-identities.json"
    identities.write_text("{}")
    identities.chmod(0o640)
    settings = Settings(secrets_dir=tmp_path)
    with pytest.raises(SecretFileError, match="readable by others"):
        cmd_seed_dev_registry(settings, argparse.Namespace(grant_minutes=60))
