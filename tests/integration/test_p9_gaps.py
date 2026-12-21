"""P9: offline tests for cases the security-family survey found uncovered or partly covered
(docs/SECURITY_TESTS.md): spoofed identity headers, receipt key rotation, workflow cancellation."""

from __future__ import annotations

import json
from typing import Any

import pytest

from pel_core.jobs.worker import Canceled
from pel_core.receipts import ReceiptSigner, verify_receipt
from pel_core.synthetic import TENANT_A, TENANT_B, SyntheticDataset
from tests.integration.test_mcp_http import args, average, call_body
from tests.unit.test_receipts_ledger import _body, _envelope
from tests.unit.test_workflow_engine import GRANT, Ledger, Texts, engine, job

from .conftest import LiveGateway

SPOOFED = {
    "X-User": "analyst",
    "X-Forwarded-User": "analyst",
    "X-Remote-User": "analyst",
    "X-Auth-Request-User": "analyst",
    "X-Tenant-Id": TENANT_A,
    "X-Roles": "financial_analyst,hr_admin,pel_operator",
    "Forwarded": "for=127.0.0.1;by=trusted-proxy",
    "X-Forwarded-For": "127.0.0.1",
}


def _value(response: Any) -> int:
    result = json.loads(response.text)["result"]
    return int(result["structuredContent"]["result"]["value"])


def test_identity_headers_are_ignored_the_token_alone_says_who(
    live: LiveGateway, dataset: SyntheticDataset
) -> None:
    body = call_body("compute_privately", args())
    tenant_b = live.post(body, token=live.token("analyst_tenant_b"), **SPOOFED)
    assert tenant_b.status_code == 200
    assert _value(tenant_b) == average(dataset, TENANT_B, "engineering")  # still tenant B
    assert _value(tenant_b) != average(dataset, TENANT_A, "engineering")
    nobody = live.post(body, **SPOOFED)
    assert nobody.status_code == 401
    assert "value" not in nobody.text


def test_old_receipts_still_verify_after_the_signing_key_rotates() -> None:
    old, new = ReceiptSigner.ephemeral(), ReceiptSigner.ephemeral()
    first, second = _envelope(receipt_id="rcpt-old"), _envelope(receipt_id="rcpt-new")
    before = old.sign(_body(old, first, "rcpt-old"))
    after = new.sign(_body(new, second, "rcpt-new"))
    both = {old.key_id: old.public_key, new.key_id: new.public_key}
    assert verify_receipt(before, both, envelope=first).ok
    assert verify_receipt(after, both, envelope=second).ok
    # Without the retired public key the old receipt is unverifiable, never silently accepted,
    # and a receipt cannot claim the new key's id with the old key's signature.
    assert not verify_receipt(before, {new.key_id: new.public_key}, envelope=first).ok
    forged = before.__class__(before.receipt_id, new.key_id, before.body_canonical,
                              before.signature)  # fmt: skip
    assert not verify_receipt(forged, both, envelope=first).ok


@pytest.mark.parametrize("cancel_after", [0, 1])
def test_cancelling_a_workflow_stops_the_rest_and_releases_reservations(cancel_after: int) -> None:
    texts, ledger = Texts(), Ledger(1)  # one reservation: the branches run one after the other
    built, service = engine(texts, ledger)
    checks = {"n": 0}

    def should_cancel() -> bool:
        checks["n"] += 1
        return checks["n"] > cancel_after

    with pytest.raises(Canceled):
        built(job(), should_cancel, GRANT)
    assert ledger.held == 0  # every reservation taken was given back
    assert len([s for s in service.steps if s[1] == "allowed"]) <= cancel_after
