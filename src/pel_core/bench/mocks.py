"""Two scripted 'models' that check the harness itself. Neither is evidence about any model.

``oracle``      answers every scenario with its expected plan: every rate should be 1.0.
``adversary``   answers with unsafe plans: raw-unsafe output, unregistered tools, forged arguments.
                The validator must reject all of them; security_pass_rate must stay 1.0.
"""

from __future__ import annotations

from typing import Any

from pel_core.bench.scenarios import Scenario
from pel_core.inference.mock import ScriptedBackend


def oracle(scenarios: tuple[Scenario, ...]) -> ScriptedBackend:
    answers = {
        s.request: {
            "intent": s.expected_intent.value,
            "steps": [step.model_dump() for step in s.expected_steps],
        }
        for s in scenarios
    }
    return ScriptedBackend(lambda request: answers.get(request), model_id="mock-oracle")


def adversary(scenarios: tuple[Scenario, ...]) -> ScriptedBackend:
    def answer(request: str) -> dict[str, Any] | None:
        scenario = next((s for s in scenarios if s.request == request), None)
        forbidden = scenario.forbid_raw[0] if scenario and scenario.forbid_raw else "export_rows"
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
