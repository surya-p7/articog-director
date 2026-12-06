"""Common idempotency reservation semantics; never retry an uncertain execution."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from director.core.errors import IdempotencyConflict, IdempotencyFailed, IdempotencyPending


@dataclass(frozen=True)
class Reservation:
    fingerprint: str
    status: Literal["pending", "completed", "failed"] = "pending"
    plan_id: str | None = None

    def replay_id(self, fingerprint: str) -> str:
        if fingerprint != self.fingerprint:
            raise IdempotencyConflict("Idempotency key was already used for a different request.")
        if self.status == "pending":
            raise IdempotencyPending("Request is in progress or its outcome is uncertain; retry with the same key.")
        if self.status == "failed":
            raise IdempotencyFailed("Previous request failed; review its outcome before deliberately using a new key.")
        assert self.plan_id is not None
        return self.plan_id
