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
        if not remote_id or not remote_id.strip():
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
            if not artifact_id or not artifact_id.strip():
                raise ValueError("Successful job must have an artifact identifier")
        elif artifact_id is not None:
            raise ValueError("Only a successful job can have an artifact identifier")
        if status == AttemptStatus.SUBMITTED:
            return self
        return replace(self, status=status, artifact_id=artifact_id, revision=self.revision + 1)
