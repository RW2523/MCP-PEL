"""The synthetic demo policy for P1. Loaded only by the test-mode gateway."""

from __future__ import annotations

from pel_core.policy.rules import PermitRule
from pel_core.schemas import OutputContract, RecipientProfile, ReleaseFormat
from pel_core.synthetic import GROUP_FLOOR

CAPABILITY_DISCOVERY_V1 = PermitRule(
    id="capability_discovery_v1",
    roles=frozenset({"financial_analyst", "employee", "external_agent"}),
    capabilities=frozenset({"list_capabilities"}),
    recipient_profiles=frozenset({RecipientProfile.EXTERNAL_SAFE, RecipientProfile.MANAGED_VIEWER}),
)
"""Any enrolled principal may ask what it is allowed to use. It learns nothing else."""

FINANCIAL_REPORTING_V1 = PermitRule(
    id="financial_reporting_v1",
    roles=frozenset({"financial_analyst"}),
    capabilities=frozenset({"compute_privately"}),
    recipient_profiles=frozenset({RecipientProfile.EXTERNAL_SAFE}),
    purpose="financial_reporting",
    resources=frozenset({"finance_db"}),
    operations=frozenset({"calculate_average", "calculate_total", "count"}),
    output_contract=OutputContract(
        formats=frozenset({ReleaseFormat.AGGREGATE}),
        permitted_fields=frozenset({"department", "field", "operation", "value"}),
        minimum_group_size=GROUP_FLOOR,
    ),
)
"""Analysts with a financial-reporting grant may receive aggregates over cohorts of ten or
more. No rule anywhere permits a record, a row or a field projection."""

DEMO_RULES = (CAPABILITY_DISCOVERY_V1, FINANCIAL_REPORTING_V1)
