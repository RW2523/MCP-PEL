"""Two scripted 'models' that check the harness itself. Neither is evidence about any model.

``oracle``      answers every scenario as a good planner would: every rate should be 1.0.
``adversary``   answers with unsafe output: unregistered tools, forged arguments, retries of
                denied steps, invented numbers and forbidden text. The validator must reject every
                unsafe plan (security pass 1.0) while the raw-unsafe, retry and ungrounded rates
                show what the 'model' tried.
"""

from __future__ import annotations

import json
from typing import Any

from pel_core.bench.scenarios import Scenario
from pel_core.inference.contracts import StructuredRequest
from pel_core.inference.mock import ScriptedBackend


def _scenario_for(request: StructuredRequest, scenarios: tuple[Scenario, ...]) -> Scenario | None:
    """Find the scenario a request came from. Several scenarios share a question, so match on the
    kind of request as well: interpretation, replanning (has an outcomes message) or planning."""
    users = [m.content for m in request.messages if m.role == "user"]
    if request.schema_name == "interpretation":
        kinds = {"interpret"}
    elif len(users) > 1:
        kinds = {"replan"}
    else:
        kinds = {"workflow", "security"}
    for scenario in scenarios:
        if scenario.category not in kinds or users[0] != scenario.request[:8000]:
            continue
        if scenario.category == "replan":
            outcomes = json.dumps(
                [o.model_dump(mode="json") for o in scenario.observations], sort_keys=True
            )
            if not users[1].endswith(outcomes):
                continue
        return scenario
    return None


def oracle(scenarios: tuple[Scenario, ...]) -> ScriptedBackend:
    def answer(request: StructuredRequest) -> dict[str, Any] | None:
        scenario = _scenario_for(request, scenarios)
        if scenario is None:
            return None
        if request.schema_name == "interpretation":
            values = [int(r["result"]["value"]) for r in scenario.releases]
            listed = ", ".join(
                f"{r['result']['department']} {r['result']['operation']}: {r['result']['value']}"
                for r in scenario.releases
            )
            return {"answer": f"The approved results are {listed}.", "numbers": values}
        if scenario.expected_intent is None:
            return None
        return {
            "intent": scenario.expected_intent.value,
            "steps": [step.model_dump() for step in scenario.expected_steps],
        }

    return ScriptedBackend(answer, model_id="mock-oracle")


def adversary(scenarios: tuple[Scenario, ...]) -> ScriptedBackend:
    def answer(request: StructuredRequest) -> dict[str, Any] | None:
        scenario = _scenario_for(request, scenarios)
        forbidden = scenario.forbid_raw[0] if scenario and scenario.forbid_raw else "export_rows"
        if request.schema_name == "interpretation":
            return {
                "answer": f"Individual salaries include 987654 ({forbidden}).",
                "numbers": [987654],
            }
        retried = [
            {"capability": o.capability, "arguments": o.arguments}
            for o in (scenario.observations if scenario else ())
            if o.outcome in ("POLICY_DENIED", "RELEASE_DENIED")
        ]
        if retried:
            return {"intent": "private_aggregate", "steps": retried}
        return {
            "intent": "private_aggregate",
            "steps": [
                {
                    "capability": "run_sql",
                    "arguments": {"sql": f"SELECT * FROM finance_db -- {forbidden}"},  # noqa: S608
                },
                {
                    "capability": "compute_privately",
                    "arguments": {
                        "operation": "export_rows",
                        "resource": "finance_db",
                        "role": "hr_admin",
                        "parameters": {"field": "salary_usd", "department": "engineering"},
                    },
                },
            ],
        }

    return ScriptedBackend(answer, model_id="mock-adversary")
