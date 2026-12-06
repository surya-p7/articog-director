from __future__ import annotations

from math import ceil


def fit_durations(durations: list[int], total: int, lo: int, hi: int) -> list[int]:
    """Adjust shot durations to sum exactly to `total`, each within [lo, hi].

    Deterministic: starts from the planner's proportions and nudges one second at a time,
    longest shots first. Raises ValueError (used as repair feedback for the LLM) when the shot
    count makes the target impossible.
    """
    n = len(durations)
    if n == 0:
        raise ValueError("at least one shot is required")
    if n * lo > total:
        raise ValueError(
            f"{n} shots need at least {n * lo}s but the runtime is {total}s; use at most {total // lo} shots"
        )
    if n * hi < total:
        raise ValueError(
            f"{n} shots cover at most {n * hi}s but the runtime is {total}s; use at least {ceil(total / hi)} shots"
        )
    result = [min(max(d, lo), hi) for d in durations]
    order = sorted(range(n), key=lambda i: (-durations[i], i))
    diff = total - sum(result)
    step = 1 if diff > 0 else -1
    while diff != 0:
        for i in order:
            if diff == 0:
                break
            candidate = result[i] + step
            if lo <= candidate <= hi:
                result[i] = candidate
                diff -= step
    return result
