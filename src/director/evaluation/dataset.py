"""Strictly validated benchmark input."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import Field

from director.domain.models import IdeaRequest, StrictBase


class BenchmarkCase(StrictBase):
    id: str = Field(pattern=r"^[a-z0-9_-]+$")
    category: str
    request: IdeaRequest
    expected_v2: Literal["success", "rejected", "observe"] = "success"
    notes: str = ""


def load_cases(path: Path) -> tuple[list[BenchmarkCase], str]:
    data = path.read_bytes()
    cases = [BenchmarkCase.model_validate(json.loads(line)) for line in data.splitlines() if line.strip()]
    if not cases or len({case.id for case in cases}) != len(cases):
        raise ValueError("Dataset must be nonempty with unique case IDs")
    return cases, hashlib.sha256(data).hexdigest()
