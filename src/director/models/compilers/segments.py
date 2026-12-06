"""Deterministic prompt budgeting: never truncate required instructions."""
from __future__ import annotations

from dataclasses import dataclass

from director.core.errors import PlanInvalid


@dataclass(frozen=True)
class PromptSegment:
    text: str
    required: bool = False
    priority: int = 0


def fit_segments(segments: list[PromptSegment], limit: int, warnings: list[str]) -> str:
    # Deduplicate exact text, keeping the strongest requirement and original position.
    unique: dict[str, PromptSegment] = {}
    for segment in segments:
        text = segment.text.strip()
        if not text:
            continue
        previous = unique.get(text)
        unique[text] = PromptSegment(
            text,
            segment.required or (previous.required if previous else False),
            max(segment.priority, previous.priority if previous else 0),
        )
    items = list(unique.values())
    selected = {i for i, item in enumerate(items) if item.required}

    def render() -> str:
        return " ".join(item.text for i, item in enumerate(items) if i in selected)

    if len(render()) > limit:
        raise PlanInvalid("Mandatory prompt instructions exceed the model prompt budget.")
    optional = sorted(
        (i for i, item in enumerate(items) if not item.required),
        key=lambda i: (-items[i].priority, i),
    )
    for i in optional:
        selected.add(i)
        if len(render()) > limit:
            selected.remove(i)
    if len(selected) < len(items):
        warnings.append("Optional prompt segments omitted to fit the model prompt budget.")
    return render()
