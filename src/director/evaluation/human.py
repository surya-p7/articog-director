"""Aggregate independently recorded video outcomes; no automatic creative scores."""
from __future__ import annotations

from collections import defaultdict
from typing import Literal

from pydantic import Field, model_validator

from director.domain.models import StrictBase


class VideoOutcome(StrictBase):
    case_id: str
    arm: Literal["raw", "generic", "v1", "v2"]
    attempt: int = Field(ge=1)
    accepted: bool
    intent: int = Field(ge=1, le=5)
    visual_quality: int = Field(ge=1, le=5)
    continuity: int = Field(ge=1, le=5)
    cost_usd: float = Field(ge=0, allow_inf_nan=False)
    reviewer_id: str = Field(min_length=1)


class VideoOutcomes(StrictBase):
    outcomes: list[VideoOutcome]

    @model_validator(mode="after")
    def _validate_attempts(self) -> VideoOutcomes:
        keys = [(o.case_id, o.arm, o.attempt) for o in self.outcomes]
        if len(set(keys)) != len(keys):
            raise ValueError("One adjudicated outcome per case, arm and attempt is required")
        groups: dict[tuple[str, str], list[int]] = defaultdict(list)
        for o in self.outcomes:
            groups[(o.case_id, o.arm)].append(o.attempt)
        if any(sorted(v) != list(range(1, len(v) + 1)) for v in groups.values()):
            raise ValueError("Attempts must be consecutive starting at one")
        return self

    def summary(self) -> dict[str, dict]:
        result = {}
        for arm in sorted({o.arm for o in self.outcomes}):
            rows = [o for o in self.outcomes if o.arm == arm]
            cases = {o.case_id for o in rows}
            accepted = {o.case_id for o in rows if o.accepted}
            first = sum(o.attempt == 1 and o.accepted for o in rows)
            cost = sum(o.cost_usd for o in rows)
            result[arm] = {
                "cases": len(cases), "attempts": len(rows), "accepted_cases": len(accepted),
                "first_attempt_acceptance": first / len(cases),
                "observed_generation_cost_usd": cost,
                "generation_cost_per_accepted_case_usd": cost / len(accepted) if accepted else None,
            }
        return result
