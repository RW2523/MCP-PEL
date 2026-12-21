"""E3 on this DGX Spark: the same boundary suite against both agent sandbox backends.

OpenShell 0.1.12 (needs the ``mcp-pel-openshell-gateway`` user service) and MCP-PEL's own
confinement. Synthetic code only. Opt-in: ``make spark-smoke``.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from pel_core.agents.openshell import OpenShellConfig, OpenShellSandbox
from pel_core.sandbox.compute import ConfinedSandbox
from tests.sandbox_boundary import SUITE, Backend

pytestmark = pytest.mark.spark
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module", params=["openshell", "confined"])
def backend(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Backend:
    if request.param == "openshell":
        box = OpenShellSandbox(OpenShellConfig.default(ROOT))
        assert box.healthy(), "start the mcp-pel-openshell-gateway user service first"
        box.reap()
        return Backend("openshell", box, scratch="/sandbox")
    return Backend("confined", ConfinedSandbox(tmp_path_factory.mktemp("compute")), scratch=".")


@pytest.mark.parametrize("check", SUITE, ids=lambda c: c.__name__)
def test_the_boundary(backend: Backend, check: Callable[[Backend], None]) -> None:
    check(backend)
