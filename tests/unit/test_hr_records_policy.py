"""The HR managed view's policy rules (owner decision 2026-12-23): records reach a person in the
managed viewer only, for hr_admin only, under a purpose; the loader refuses any other permit."""

from __future__ import annotations

from typing import Any

import pytest

from pel_core.policy.documents import PolicyDocument

BASE: dict[str, Any] = {
    "id": "hr_records_test_v1", "version": 1, "effect": "permit", "description": "x",
    "checks": ["allow_execution", "authorize_read"], "roles": ["hr_admin"],
    "capabilities": ["view_hr_records"], "recipient_profiles": ["managed_viewer"],
    "purpose": "hr_case", "resources": ["hr_records"], "operations": ["view_records"],
}  # fmt: skip


def test_the_reviewed_shape_loads() -> None:
    assert PolicyDocument.model_validate(BASE, strict=False).capabilities == {"view_hr_records"}


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"recipient_profiles": ["external_safe"]}, "an MCP host, so a model"),
        ({"recipient_profiles": ["managed_viewer", "external_safe"]}, "a host as well"),
        ({"roles": ["financial_analyst"]}, "another role"),
        ({"roles": ["hr_admin", "employee"]}, "another role as well"),
        ({"purpose": None}, "no grant needed"),
        ({"capabilities": ["view_hr_records", "compute_privately"]}, "mixed with data tools"),
        (
            {
                "checks": ["allow_execution", "authorize_read", "allow_release"],
                "disclosure": {
                    "formats": ["aggregate"],
                    "permitted_fields": ["value"],
                    "minimum_group_size": 10,
                    "max_releases_per_grant": 5,
                    "cumulative_disclosure_check": True,
                },
            },
            "a release",
        ),
    ],
)
def test_any_other_hr_records_permit_is_refused(change: dict[str, Any], why: str) -> None:
    with pytest.raises(ValueError, match="HR-records permit"):
        PolicyDocument.model_validate(BASE | change, strict=False)
