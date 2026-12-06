"""Versioned prompting guidance, distinct from ModelSpec's technical capabilities."""
from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from director.domain.enums import GenerationMode


class EvidenceStatus(StrEnum):
    INTERNAL_BASELINE = "internal_baseline"
    EXPERIMENTAL = "experimental"
    VERIFIED = "verified"


class Guidance(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(min_length=1, max_length=600)
    evidence: EvidenceStatus = EvidenceStatus.EXPERIMENTAL
    sources: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _verified_needs_sources(self) -> Guidance:
        if self.evidence == EvidenceStatus.VERIFIED and not self.sources:
            raise ValueError("Verified guidance requires evidence sources")
        return self


class ModeGuidance(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: GenerationMode
    instructions: tuple[Guidance, ...] = ()


class ModelPromptProfile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    model_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    general: tuple[Guidance, ...] = ()
    modes: tuple[ModeGuidance, ...] = ()

    @model_validator(mode="after")
    def _unique_modes(self) -> ModelPromptProfile:
        if len({item.mode for item in self.modes}) != len(self.modes):
            raise ValueError("Duplicate generation mode guidance")
        return self

    def guidance_for(self, mode: GenerationMode) -> tuple[Guidance, ...]:
        return self.general + next(
            (item.instructions for item in self.modes if item.mode == mode), ()
        )
