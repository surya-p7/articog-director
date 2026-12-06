"""Proposed internal job-attempt state machine, independent of Gateway wire formats.

Not a persisted GenerationJob, and not authorization to execute one.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum


class AttemptStatus(StrEnum):
    READY = "ready"
    SUBMITTING = "submitting"
    SUBMITTED = "submitted"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Attempt:
    job_id: str
    status: AttemptStatus = AttemptStatus.READY
    revision: int = 0
    remote_id: str | None = None
    artifact_id: str | None = None

    def _require(self, expected: AttemptStatus) -> None:
        if self.status != expected:
            raise ValueError("Invalid job attempt transition")

    def claim(self) -> Attempt:
        self._require(AttemptStatus.READY)
        return replace(self, status=AttemptStatus.SUBMITTING, revision=self.revision + 1)

    def accepted(self, remote_id: str) -> Attempt:
        self._require(AttemptStatus.SUBMITTING)
        if not remote_id or not 1 <= len(remote_id.strip()) <= 256:
            raise ValueError("Missing submission receipt")
        return replace(self, status=AttemptStatus.SUBMITTED, remote_id=remote_id, revision=self.revision + 1)

    def uncertain(self) -> Attempt:
        """Only after submission uncertainty or confirmed interruption; never reclaim automatically."""
        self._require(AttemptStatus.SUBMITTING)
        return replace(self, status=AttemptStatus.UNKNOWN, revision=self.revision + 1)

    def observe(self, remote_id: str, status: AttemptStatus, artifact_id: str | None = None) -> Attempt:
        self._require(AttemptStatus.SUBMITTED)
        if remote_id != self.remote_id or not remote_id:
            raise ValueError("Poll receipt does not match the submitted job")
        if status not in (AttemptStatus.SUBMITTED, AttemptStatus.SUCCEEDED, AttemptStatus.FAILED):
            raise ValueError("Invalid poll outcome")
        if status == AttemptStatus.SUCCEEDED:
            if not artifact_id or not 1 <= len(artifact_id.strip()) <= 256:
                raise ValueError("Successful job must have an artifact identifier")
        elif artifact_id is not None:
            raise ValueError("Only a successful job can have an artifact identifier")
        if status == AttemptStatus.SUBMITTED:
            return self
        return replace(self, status=status, artifact_id=artifact_id, revision=self.revision + 1)


def valid_successor(previous: Attempt, updated: Attempt) -> bool:
    """Require an exact legal state transition, not just an increasing revision."""
    try:
        if previous.status == AttemptStatus.READY:
            return updated == previous.claim()
        if previous.status == AttemptStatus.SUBMITTING:
            if updated.status == AttemptStatus.UNKNOWN:
                return updated == previous.uncertain()
            if updated.status == AttemptStatus.SUBMITTED and updated.remote_id is not None:
                return updated == previous.accepted(updated.remote_id)
        if previous.status == AttemptStatus.SUBMITTED and previous.remote_id is not None:
            if updated.status in (AttemptStatus.SUCCEEDED, AttemptStatus.FAILED):
                return updated == previous.observe(previous.remote_id, updated.status, updated.artifact_id)
    except ValueError:
        return False
    return False
