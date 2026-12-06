from __future__ import annotations

import re
from math import ceil

from director.core.config import Settings
from director.core.errors import PlanInvalid
from director.domain.models import (
    CreativeBriefV2,
    Scene,
    SceneV2,
    Shot,
    ShotV2,
    Treatment,
    TreatmentDraft,
    TreatmentDraftV2,
    TreatmentV2,
)
from director.engine.context import PipelineContext
from director.engine.durations import fit_durations
from director.engine.stages.understand import asset_dicts
from director.intelligence.context_builder import planning_context, request_context
from director.llm.base import LLMClient, LLMRequest, generate_structured
from director.prompts.templates import PromptTemplates


class PlanStage:
    """Brief -> shot-by-shot treatment. Duration arithmetic is enforced in code, not trusted to the LLM."""

    name = "plan"

    def __init__(self, llm: LLMClient, templates: PromptTemplates, settings: Settings) -> None:
        self._llm, self._templates, self._settings = llm, templates, settings

    async def run(self, ctx: PipelineContext) -> None:
        assert ctx.brief is not None and ctx.params is not None
        spec, params, req = ctx.spec, ctx.params, ctx.request
        total = params.duration_seconds
        lo, hi = spec.min_duration, spec.max_duration
        min_shots = max(1, ceil(total / hi))
        max_shots = min(self._settings.max_shots, total // lo)
        if min_shots > max_shots:
            raise PlanInvalid("Requested runtime cannot fit the configured shot limits.")

        variables = {
            "brief_json": ctx.brief.model_dump_json(indent=2),
            "total_duration": total,
            "min_shot": lo,
            "max_shot": hi,
            "min_shots": min_shots,
            "max_shots": max_shots,
            "aspect_ratio": params.aspect_ratio.value,
            "platform": req.platform.value,
            "generate_audio": params.generate_audio,
            "language": req.language,
            "style_hint": req.style_hint,
            "assets": asset_dicts(ctx),
        }
        schema = TreatmentDraft
        if self._templates.version == "v2":
            assert isinstance(ctx.brief, CreativeBriefV2) and ctx.prompt_profile is not None
            schema = TreatmentDraftV2
            variables.update(
                request_data=request_context(req, ctx.asset_observations),
                intelligence=planning_context(spec, ctx.prompt_profile, ctx.brief.content_type),
            )
        llm_request = LLMRequest(
            stage=self.name,
            system=self._templates.render("plan.system"),
            user=self._templates.render("plan.user", **variables),
            schema=schema,
            temperature=0.8,
            max_tokens=6000,
            context={"idea": req.idea, "prompt_version": self._templates.version,
                     **{k: v for k, v in variables.items() if k != "brief_json"}},
        )

        def check(draft: TreatmentDraft) -> TreatmentDraft:
            shots = [s for scene in draft.scenes for s in scene.shots]
            if not min_shots <= len(shots) <= max_shots:
                raise ValueError(f"Use between {min_shots} and {max_shots} shots.")
            fitted = fit_durations([s.duration_seconds for s in shots], total, lo, hi)
            for shot, seconds in zip(shots, fitted, strict=True):
                shot.duration_seconds = seconds
            known = {a.id for a in req.assets}
            unknown = {i for s in shots for i in s.asset_ids} - known
            if unknown:
                raise ValueError("Unknown asset ids; use only the asset ids supplied in the request.")
            if isinstance(draft, TreatmentDraftV2):
                if any(ch.asset_id is not None and ch.asset_id not in known for ch in draft.characters):
                    raise ValueError("Character asset ids must refer to supplied assets.")
                for shot in shots:
                    tokens = set(re.findall(r"\[\[asset:([A-Za-z0-9_-]+)\]\]", shot.description))
                    if not tokens <= set(shot.asset_ids):
                        raise ValueError("Every description asset token must have a matching shot asset id.")
                    if not params.generate_audio and (shot.audio or shot.voiceover):
                        raise ValueError("Audio is disabled; remove shot audio and voiceover.")
                if not params.generate_audio and draft.style.audio_direction:
                    raise ValueError("Audio is disabled; remove global audio direction.")
            return draft

        draft = await generate_structured(
            self._llm, llm_request, max_attempts=self._settings.llm_max_attempts, post=check, budget=ctx.budget
        )
        ctx.treatment = _to_treatment(draft)


def _to_treatment(draft: TreatmentDraft) -> Treatment:
    if isinstance(draft, TreatmentDraftV2):
        scenes_v2: list[SceneV2] = []
        shot_index = 0
        for scene_index, scene in enumerate(draft.scenes, 1):
            shots_v2: list[ShotV2] = []
            for shot in scene.shots:
                shot_index += 1
                shots_v2.append(ShotV2(**shot.model_dump(), index=shot_index, scene_index=scene_index))
            scenes_v2.append(SceneV2(index=scene_index, title=scene.title, purpose=scene.purpose, shots=shots_v2))
        return TreatmentV2(logline=draft.logline, style=draft.style, characters=draft.characters, scenes=scenes_v2)
    scenes: list[Scene] = []
    shot_index = 0
    for scene_index, scene in enumerate(draft.scenes, 1):
        shots: list[Shot] = []
        for shot in scene.shots:
            shot_index += 1
            shots.append(Shot(**shot.model_dump(), index=shot_index, scene_index=scene_index))
        scenes.append(Scene(index=scene_index, title=scene.title, purpose=scene.purpose, shots=shots))
    return Treatment(logline=draft.logline, style=draft.style, characters=draft.characters, scenes=scenes)
