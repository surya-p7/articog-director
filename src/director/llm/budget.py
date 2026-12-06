"""Per-request accounting of logical provider calls and requested output allowances.

SDK transport retries and actual billed tokens are not measured here.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from director.core.errors import PlanBudgetExceeded


@dataclass
class CallBudget:
    max_calls: int
    max_output_tokens: int
    calls: int = 0
    requested_output_tokens: int = 0
    calls_by_stage: dict[str, int] = field(default_factory=dict)

    def reserve(self, stage: str, max_tokens: int) -> None:
        if self.calls >= self.max_calls or self.requested_output_tokens + max_tokens > self.max_output_tokens:
            raise PlanBudgetExceeded("Plan LLM execution budget exhausted.")
        self.calls += 1
        self.requested_output_tokens += max_tokens
        self.calls_by_stage[stage] = self.calls_by_stage.get(stage, 0) + 1
