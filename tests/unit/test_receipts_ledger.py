"""Canonical JSON, receipts, the audit chain, disclosure rules and the memory committer."""

from __future__ import annotations

import json
import threading
from dataclasses import replace
from typing import Any

import pytest
from tests.conftest import make_service

from pel_core.audit import GENESIS, AuditLog, ChainRow, chain_hash, verify_chain
from pel_core.errors import PelError
from pel_core.ledger import check_disclosure
from pel_core.receipts import (
    CanonicalFormError,
    ReceiptSigner,
    SignedReceipt,
    canonical_json,
    response_digest,
    verify_receipt,
)
from pel_core.schemas import OutputContract, ReasonCode, ReleaseFormat
from pel_core.synthetic import TENANT_A

# --- canonical JSON -----------------------------------------------------------


def test_canonical_json_matches_rfc8785_on_its_domain() -> None:
    # Hand-checked against RFC 8785 rules: sorted keys, no whitespace, literal non-ASCII,
    # lowercase \\u escapes for control characters.
    value = {"b": [True, None, 1], "a": "é€\n\u0001", "c": {"z": -9007199254740991, "y": ""}}
    expected = '{"a":"é€\\n\\u0001","b":[true,null,1],"c":{"y":"","z":-9007199254740991}}'
    assert canonical_json(value) == expected.encode("utf-8")


@pytest.mark.parametrize(
    "value", [1.5, {"x": 0.1}, 2**53, {1: "a"}, {"ключ": 1}, {"s": {1, 2}}, b"bytes"]
)
def test_values_outside_the_domain_are_refused(value: Any) -> None:
    with pytest.raises(CanonicalFormError):
        canonical_json(value)


# --- receipts -------------------------------------------------------------------


def _envelope(value: int = 128907, receipt_id: str = "rcpt-1") -> dict[str, Any]:
    return {
        "status": "succeeded",
        "result": {
            "department": "engineering",
            "field": "salary_usd",
            "operation": "count",
            "value": value,
        },
        "release": {
            "format": "aggregate",
            "policy_id": "financial_reporting_v1",
            "receipt_id": receipt_id,
        },
    }


def _body(
    signer: ReceiptSigner, envelope: dict[str, Any], receipt_id: str = "rcpt-1"
) -> dict[str, Any]:
    return {
        "format": "mcp-pel-receipt-v1",
        "receipt_id": receipt_id,
        "key_id": signer.key_id,
        "issued_at": "2026-12-20T12:00:00.000000Z",
        "response_digest": response_digest(envelope),
        "agent_id": None,
    }


@pytest.fixture(scope="module")
def signer() -> ReceiptSigner:
    return ReceiptSigner.ephemeral()


def test_a_receipt_verifies_with_its_key_and_response(signer: ReceiptSigner) -> None:
    envelope = _envelope()
    receipt = signer.sign(_body(signer, envelope))
    result = verify_receipt(receipt, {signer.key_id: signer.public_key}, envelope=envelope)
    assert result.ok, result.problem


def test_the_digest_ignores_only_the_receipt_id() -> None:
    assert response_digest(_envelope(receipt_id="a")) == response_digest(_envelope(receipt_id="b"))
    assert response_digest(_envelope(1)) != response_digest(_envelope(2))


def test_any_changed_byte_fails(signer: ReceiptSigner) -> None:
    receipt = signer.sign(_body(signer, _envelope()))
    keys = {signer.key_id: signer.public_key}
    body = receipt.body_canonical
    for index in range(0, len(body), 7):
        flipped = body[:index] + ("x" if body[index] != "x" else "y") + body[index + 1 :]
        assert not verify_receipt(replace(receipt, body_canonical=flipped), keys).ok
    signature = receipt.signature
    altered = ("A" if signature[0] != "A" else "B") + signature[1:]
    assert not verify_receipt(replace(receipt, signature=altered), keys).ok


def test_unknown_key_and_wrong_response_fail(signer: ReceiptSigner) -> None:
    envelope = _envelope()
    receipt = signer.sign(_body(signer, envelope))
    other = ReceiptSigner.ephemeral()
    assert (
        verify_receipt(receipt, {other.key_id: other.public_key}).problem == "unknown signing key"
    )
    forged_key = {signer.key_id: other.public_key}
    assert verify_receipt(receipt, forged_key).problem == "signature does not verify"
    keys = {signer.key_id: signer.public_key}
    copied_onto_other_response = verify_receipt(receipt, keys, envelope=_envelope(value=1))
    assert copied_onto_other_response.problem == "response does not match the signed digest"
    other_receipt_id = verify_receipt(receipt, keys, envelope=_envelope(receipt_id="rcpt-2"))
    assert other_receipt_id.problem == "response names a different receipt"


def test_non_canonical_bodies_fail_even_if_signed(signer: ReceiptSigner) -> None:
    receipt = signer.sign(_body(signer, _envelope()))
    pretty = json.dumps(json.loads(receipt.body_canonical), indent=1)
    result = verify_receipt(
        replace(receipt, body_canonical=pretty), {signer.key_id: signer.public_key}
    )
    assert result.problem == "body is not in canonical form"


def test_signer_refuses_a_body_for_another_key(signer: ReceiptSigner) -> None:
    with pytest.raises(ValueError, match="key id"):
        signer.sign({**_body(signer, _envelope()), "key_id": "ed25519-0000"})


def test_key_file_must_be_owner_only(tmp_path: Any) -> None:
    from pel_core.receipts import generate_key_file
    from pel_core.secrets import SecretFileError

    path = tmp_path / "keys" / "receipt.pem"
    key_id = generate_key_file(path)
    assert ReceiptSigner.from_file(path).key_id == key_id
    with pytest.raises(FileExistsError):
        generate_key_file(path)
    path.chmod(0o640)
    with pytest.raises(SecretFileError):
        ReceiptSigner.from_file(path)


# --- audit chain ----------------------------------------------------------------


def _chain(bodies: list[str]) -> list[ChainRow]:
    rows, prev = [], GENESIS
    for seq, body in enumerate(bodies, start=1):
        digest = chain_hash(prev, body)
        rows.append(ChainRow(seq=seq, body_canonical=body, prev_hash=prev, hash=digest))
        prev = digest
    return rows


def test_an_intact_chain_verifies() -> None:
    check = verify_chain(_chain(["a", "b", "c"]))
    assert (check.ok, check.rows) == (True, 3)


def test_edits_insertions_and_removals_are_detected() -> None:
    rows = _chain(["a", "b", "c", "d"])
    edited = [*rows[:1], replace(rows[1], body_canonical="B"), *rows[2:]]
    assert verify_chain(edited).first_bad_seq == 2
    removed = [rows[0], rows[2], rows[3]]
    assert verify_chain(removed).first_bad_seq == 3
    rehashed = [
        *rows[:1],
        replace(rows[1], body_canonical="B", hash=chain_hash(rows[0].hash, "B")),
        *rows[2:],
    ]
    assert verify_chain(rehashed).first_bad_seq == 3
    swapped = [rows[0], rows[2], rows[1], rows[3]]
    assert not verify_chain(swapped).ok


# --- disclosure rules -----------------------------------------------------------

CONTRACT = OutputContract(
    formats=frozenset({ReleaseFormat.AGGREGATE}),
    permitted_fields=frozenset({"value"}),
    minimum_group_size=10,
    max_releases_per_grant=3,
)
COHORT = frozenset(f"k{i}" for i in range(14))


def test_a_fresh_cohort_is_released() -> None:
    assert (
        check_disclosure(members=COHORT, contract=CONTRACT, budget_used=0, earlier_cohorts=[])
        is None
    )


def test_the_same_cohort_again_is_released() -> None:
    assert (
        check_disclosure(members=COHORT, contract=CONTRACT, budget_used=1, earlier_cohorts=[COHORT])
        is None
    )


@pytest.mark.parametrize("change", [1, 5, 9])
def test_cohorts_differing_by_fewer_than_the_floor_are_refused(change: int) -> None:
    smaller = frozenset(sorted(COHORT)[change:])
    larger = COHORT | {f"new{i}" for i in range(change)}
    for earlier, now in ((COHORT, smaller), (smaller, COHORT), (COHORT, larger)):
        if len(now) < 10:
            continue
        assert (
            check_disclosure(
                members=now, contract=CONTRACT, budget_used=0, earlier_cohorts=[earlier]
            )
            is ReasonCode.DIFFERENCING_RISK
        )


def test_complementary_cohorts_are_refused() -> None:
    whole = frozenset(f"k{i}" for i in range(25))
    part = frozenset(f"k{i}" for i in range(20))
    # whole minus part is 5 people: releasing both would expose that group of 5.
    assert (
        check_disclosure(members=part, contract=CONTRACT, budget_used=0, earlier_cohorts=[whole])
        is ReasonCode.DIFFERENCING_RISK
    )


def test_disjoint_or_very_different_cohorts_are_released() -> None:
    other = frozenset(f"o{i}" for i in range(12))
    assert (
        check_disclosure(members=other, contract=CONTRACT, budget_used=0, earlier_cohorts=[COHORT])
        is None
    )


def test_budget_and_floor() -> None:
    assert (
        check_disclosure(members=COHORT, contract=CONTRACT, budget_used=3, earlier_cohorts=[])
        is ReasonCode.BUDGET_EXHAUSTED
    )
    tiny = frozenset({"a", "b"})
    assert (
        check_disclosure(members=tiny, contract=CONTRACT, budget_used=0, earlier_cohorts=[])
        is ReasonCode.GROUP_TOO_SMALL
    )


def test_a_contract_without_controls_fails_closed() -> None:
    loose = OutputContract.model_construct(
        formats=frozenset({ReleaseFormat.AGGREGATE}),
        permitted_fields=frozenset(),
        deny_fields=frozenset(),
        minimum_group_size=10,
        max_releases_per_grant=None,
        cumulative_disclosure_check=True,
    )
    assert (
        check_disclosure(members=COHORT, contract=loose, budget_used=0, earlier_cohorts=[])
        is ReasonCode.GUARD_UNAVAILABLE
    )


# --- the memory committer, end to end through the service -------------------------


def _args(operation: str = "calculate_average") -> dict[str, Any]:
    return {
        "operation": operation,
        "resource": "finance_db",
        "parameters": {"field": "salary_usd", "department": "engineering"},
    }


def test_every_release_gets_a_verifiable_receipt_and_a_chained_audit_record(
    gateway: Any, context_for: Any
) -> None:
    ctx = context_for("analyst")
    payload = gateway.service.call(ctx, "compute_privately", _args())
    committer = gateway.committer
    receipt_id = payload["release"]["receipt_id"]
    receipt = committer.receipts[receipt_id]
    result = verify_receipt(
        receipt, {committer.signer.key_id: committer.signer.public_key}, envelope=payload
    )
    assert result.ok, result.problem
    assert result.body is not None
    assert result.body["policy_hash"] == gateway.policies.hash
    assert result.body["tenant_id"] == TENANT_A
    assert result.body["audit_chain_head"] == GENESIS
    event = gateway.audit.events[-1]
    assert (event.outcome, event.receipt_id) == ("allowed", receipt_id)
    second = gateway.service.call(ctx, "compute_privately", _args("count"))
    second_body = json.loads(committer.receipts[second["release"]["receipt_id"]].body_canonical)
    assert second_body["audit_chain_head"] != GENESIS


def test_the_budget_holds_under_concurrency(gateway: Any, context_for: Any, policies: Any) -> None:
    from pel_core.policy import PolicyDocument, PolicySet

    original = policies.by_id("financial_reporting_v1")
    fields = original.model_dump()
    fields["disclosure"] = {**fields["disclosure"], "max_releases_per_grant": 1}
    tight = PolicySet((PolicyDocument.model_validate(fields, strict=False),))
    service = make_service(gateway.service._clock, gateway.store, policies=tight)
    ctx = context_for("analyst")
    outcomes: list[str] = []

    def attempt() -> None:
        try:
            service.call(ctx, "compute_privately", _args())
            outcomes.append("released")
        except PelError as error:
            outcomes.append(error.reason.value)

    threads = [threading.Thread(target=attempt) for _ in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert outcomes.count("released") == 1
    assert outcomes.count("budget_exhausted") == 15
    # A new session (new token, same grant) does not reset it.
    with pytest.raises(PelError) as caught:
        service.call(context_for("analyst"), "compute_privately", _args())
    assert caught.value.reason in (ReasonCode.BUDGET_EXHAUSTED,)


def test_receipt_is_bound_to_the_response(gateway: Any, context_for: Any) -> None:
    payload = gateway.service.call(context_for("analyst"), "compute_privately", _args())
    committer = gateway.committer
    receipt: SignedReceipt = committer.receipts[payload["release"]["receipt_id"]]
    tampered = json.loads(json.dumps(payload))
    tampered["result"]["value"] += 1
    keys = {committer.signer.key_id: committer.signer.public_key}
    assert not verify_receipt(receipt, keys, envelope=tampered).ok
    assert isinstance(gateway.audit, AuditLog)


def test_a_chain_can_be_verified_in_parts() -> None:
    """Stabilization R24: continuing from a verified head gives the same answer as a full pass,
    and a bad row after that head is still caught."""
    rows, prev = [], GENESIS
    for seq in range(1, 6):
        body = f'{{"n":{seq}}}'
        digest = chain_hash(prev, body)
        rows.append(ChainRow(seq=seq, body_canonical=body, prev_hash=prev, hash=digest))
        prev = digest
    whole = verify_chain(rows)
    first = verify_chain(rows[:3])
    rest = verify_chain(rows[3:], after=first.head, counted=first.rows)
    assert (rest.ok, rest.rows, rest.head) == (whole.ok, whole.rows, whole.head)
    forged = ChainRow(seq=6, body_canonical='{"n":6}', prev_hash=GENESIS, hash="f" * 64)
    assert not verify_chain([forged], after=whole.head, counted=whole.rows).ok
