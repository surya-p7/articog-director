from __future__ import annotations

from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

_ROOT = Path(__file__).parent / "templates"


class PromptTemplates:
    """Versioned prompt files (templates/<version>/*.md). Bump the version to ship a new prompt
    set without touching code; the version is recorded on every plan for traceability."""

    def __init__(self, version: str) -> None:
        directory = _ROOT / version
        if not directory.is_dir():
            raise ValueError(f"Prompt version '{version}' not found in {_ROOT}")
        self.version = version
        self._env = Environment(
            loader=FileSystemLoader(directory),
            undefined=StrictUndefined,
            autoescape=False,
            trim_blocks=True,
            lstrip_blocks=True,
        )

    def render(self, name: str, **variables: Any) -> str:
        return self._env.get_template(f"{name}.md").render(**variables).strip()
