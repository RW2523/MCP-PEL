"""The ``apply_code_change`` job (E3, ADR-0023): an approved change becomes a new local branch.

Before anything is written, the job checks again, as of now:
- the owner, re-resolved from the registry;
- the repository entry (tenant and listed people) and the policy's read permit for code;
- the approval: approved, unexpired, bound to this exact change and to this job;
- the diff: read back from the private artifact store and matched against the recorded SHA-256;
- every path in the diff against the secret patterns and the repository's exclusions as they are
  now.

Then one commit is made on the recorded base, on the new branch ``pel-coder/<change id>``
(``Git.commit_change``). The working tree, the checked-out branch and every other ref are left
as they were, and nothing is pushed. A write job is never run twice (``max_attempts`` is 1); if a
crash came between the commit and the record, the branch already holds the commit and the record
is completed from it.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping
from typing import Any

from pel_core.approvals import ApprovalStore
from pel_core.artifacts import ArtifactStore
from pel_core.clock import Clock
from pel_core.coding.changes import ChangeStore, CodeChange, branch_for, change_digest
from pel_core.coding.git import Git, GitError
from pel_core.coding.paths import usable
from pel_core.coding.repositories import CodeRepository
from pel_core.jobs.ask import Owners
from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Canceled, HandlerFailed
from pel_core.policy.engine import PolicyEngine
from pel_core.schemas import TrustedContext

APPLY_CODE_CHANGE = "apply_code_change"
CODE_RESOURCE = "code_repository"
"""The policy resource for every registered repository; the registry narrows it per entry."""
READ_CODE = "read_code"
APPLY_CHANGE = "apply_change"
_DIFF_PATH = re.compile(rb"^diff --git a/(\S+) b/(\S+)$", re.MULTILINE)


def diff_paths(patch: bytes) -> list[str] | None:
    """The paths a patch touches, or None if a header is not the plain form the coder writes."""
    paths = []
    for match in _DIFF_PATH.finditer(patch):
        old, new = match.group(1), match.group(2)
        if old != new:
            return None
        try:
            paths.append(old.decode())
        except UnicodeDecodeError:
            return None
    return paths or None


def may_use(
    policy: PolicyEngine,
    repository: CodeRepository | None,
    ctx: TrustedContext,
    capability: str,
    operation: str,
) -> bool:
    """Both halves: the registry entry lists this person, and the policy permits the operation."""
    return (
        repository is not None
        and repository.allows(ctx)
        and policy.authorize_read(ctx, capability, CODE_RESOURCE, operation).allowed
    )


def commit_message(change: CodeChange, approval_id: str) -> str:
    return (
        f"MCP-PEL coder change {change.id}\n\n"
        f"Proposed by the coder agent in job {change.job_id} on base {change.base_commit}.\n"
        f"Approved in {approval_id}. Diff SHA-256: {change.diff_sha256}.\n"
        f"Files: {change.files}, lines added: {change.added}, removed: {change.removed}.\n"
    )


class ApplyCodeChange:
    def __init__(
        self,
        *,
        owners: Owners,
        policy: PolicyEngine,
        repositories: Mapping[str, CodeRepository],
        changes: ChangeStore,
        artifacts: ArtifactStore,
        approvals: ApprovalStore,
        clock: Clock,
        git: Git | None = None,
        record: Callable[[TrustedContext, str, str], None] | None = None,
    ) -> None:
        self._owners = owners
        self._policy = policy
        self._repositories = repositories
        self._changes = changes
        self._artifacts = artifacts
        self._approvals = approvals
        self._clock = clock
        self._git = git or Git()
        self._record = record or (lambda ctx, capability, outcome: None)

    def __call__(
        self, job: Job, should_cancel: Callable[[], bool], grant: SignedGrant
    ) -> Mapping[str, Any]:
        change_id, approval_id = job.request.get("change_id"), job.request.get("approval_id")
        if not isinstance(change_id, str) or not isinstance(approval_id, str):
            raise HandlerFailed("bad_inputs")
        ctx = self._owners.resolve_job_owner(
            user_id=job.user_id, tenant_id=job.tenant_id, agent_id=job.agent_id,
            client_id=job.client_id, grant_id=job.grant_id, job_id=job.id, until=job.deadline,
        )  # fmt: skip
        if ctx is None:
            raise HandlerFailed("not_authorized")
        change = self._changes.get(ctx, change_id)
        if change is None:
            raise HandlerFailed("not_found")
        if change.status == "applied" and change.apply_job_id == job.id:
            return self._result(change, change.branch or "", change.commit_sha or "")
        if change.status != "proposed":
            raise HandlerFailed(f"change_{change.status}")
        if change.expires_at <= self._clock():
            raise HandlerFailed("change_expired")
        repository = self._repositories.get(change.repository)
        if repository is None or not may_use(
            self._policy, repository, ctx, APPLY_CODE_CHANGE, APPLY_CHANGE
        ):
            self._record(ctx, APPLY_CODE_CHANGE, "denied")
            raise HandlerFailed("not_authorized")
        digest = change_digest(change, ctx)
        if not (
            self._approvals.valid_for(approval_id, ctx, digest, job.id)
            or self._approvals.consume(approval_id, ctx, digest, job.id)
        ):  # bound to this job now, or already (a retry); never to two jobs
            self._record(ctx, APPLY_CODE_CHANGE, "denied")
            raise HandlerFailed("approval_invalid")
        patch = self._artifacts.read(ctx, change.artifact_id)
        if patch is None:
            raise HandlerFailed("diff_unavailable")
        if hashlib.sha256(patch).hexdigest() != change.diff_sha256:
            raise HandlerFailed("diff_changed")
        paths = diff_paths(patch)
        if paths is None or any(usable(p, repository.exclude) is None for p in paths):
            self._changes.mark_failed(change.id, "path_refused", job.id)
            raise HandlerFailed("path_refused")
        if should_cancel():
            raise Canceled
        branch = branch_for(change.id)
        try:
            existing = self._git.branch_commit(repository, branch)
            if existing is not None and self._git.first_parent(repository, existing) == (
                change.base_commit
            ):
                commit = existing  # a crash after the commit: finish recording it
            elif existing is not None:
                raise GitError("branch_exists")
            else:
                commit = self._git.commit_change(
                    repository, change.base_commit, patch, branch,
                    commit_message(change, approval_id),
                )  # fmt: skip
        except GitError as error:
            self._changes.mark_failed(change.id, error.reason[:60], job.id)
            self._record(ctx, APPLY_CODE_CHANGE, "error")
            raise HandlerFailed(error.reason[:40]) from None
        self._changes.mark_applied(change.id, branch=branch, commit=commit, job_id=job.id)
        self._record(ctx, APPLY_CODE_CHANGE, "allowed")
        return self._result(change, branch, commit)

    @staticmethod
    def _result(change: CodeChange, branch: str, commit: str) -> dict[str, Any]:
        return {
            "change_id": change.id,
            "repository": change.repository,
            "base_commit": change.base_commit,
            "branch": branch,
            "commit": commit,
            "files": change.files,
            "added": change.added,
            "removed": change.removed,
        }
