"""Deterministic offline LLM for tests, demos and local development.

Not a mock of quality - it only guarantees schema-valid, constraint-respecting output so the
rest of the pipeline can be exercised without network or API keys.
"""

from __future__ import annotations

from typing import Any

from director.llm.base import LLMRequest


class FakeLLMClient:
    provider = "fake"
    model = "fake-1"

    async def complete_json(self, request: LLMRequest) -> dict[str, Any]:
        if request.stage == "critique":
            return {"issues": []}  # offline contract fixture, not a quality judgment
        handler = {"understand": self._understand, "plan": self._plan}.get(request.stage)
        if handler is None:
            raise NotImplementedError(f"FakeLLMClient has no handler for stage '{request.stage}'")
        result = handler(request.context)
        if request.context.get("prompt_version") == "v2":
            if request.stage == "understand":
                result["content_type"] = (
                    "product_commercial" if any(a["role"] == "product" for a in request.context["assets"])
                    else "general"
                )
            elif request.stage == "plan":
                for scene in result["scenes"]:
                    for shot in scene["shots"]:
                        shot["purpose"] = "Advance the requested idea"
                        shot["temporal_direction"] = {
                            "opening": "Establish the subject",
                            "progression": "Perform the primary action",
                            "ending": "Hold a stable composition",
                        }
                        if not request.context["generate_audio"]:
                            shot["audio"] = None
                if not request.context["generate_audio"]:
                    result["style"]["audio_direction"] = None
        return result

    async def aclose(self) -> None:
        return None

    @staticmethod
    def _understand(ctx: dict[str, Any]) -> dict[str, Any]:
        idea = ctx["idea"]
        return {
            "goal": f"Turn this idea into a compelling short video: {idea[:100]}",
            "audience": "General social audience",
            "tone": ["warm", "energetic"],
            "key_message": idea[:120],
            "subject": "the main subject described in the idea",
            "setting": "a bright, believable real-world location",
            "must_include": [],
            "must_avoid": ["on-screen text", "logos not provided by the user"],
            "assumptions": ["No audience given; assumed a general social audience."],
            "suggested_duration_seconds": None,
        }

    @staticmethod
    def _plan(ctx: dict[str, Any]) -> dict[str, Any]:
        total, lo, hi = ctx["total_duration"], ctx["min_shot"], ctx["max_shot"]
        n = max(ctx["min_shots"], min(ctx["max_shots"], round(total / 6)))
        n = max(1, min(n, total // lo))
        base, extra = divmod(total, n)
        durations = [min(hi, max(lo, base + (1 if i < extra else 0))) for i in range(n)]
        frames = {"first_frame", "last_frame"}
        shown = [a["id"] for a in ctx["assets"] if a["kind"] == "image" and a["role"] not in frames][:3]
        tokens = " ".join(f"[[asset:{i}]]" for i in shown)
        shots = [
            {
                "duration_seconds": d,
                "description": f"Shot {i + 1}: {ctx['idea'][:80]}. {tokens}".strip(),
                "camera": [
                    "wide establishing shot, slow push-in",
                    "medium shot, gentle handheld",
                    "close-up, shallow depth of field",
                ][i % 3],
                "lighting": None,
                "audio": "soft ambient music",
                "voiceover": None,
                "transition": "cut",
                "asset_ids": shown,
            }
            for i, d in enumerate(durations)
        ]
        scenes = [
            {"title": f"Scene {s + 1}", "purpose": "advance the story", "shots": shots[s * 2 : s * 2 + 2]}
            for s in range((len(shots) + 1) // 2)
        ]
        return {
            "logline": ctx["idea"][:140],
            "style": {
                "visual_style": "cinematic commercial look, natural film grain, soft contrast",
                "color_palette": ["warm amber", "cream", "deep teal"],
                "lighting": "soft natural light",
                "camera_language": "smooth, motivated camera moves",
                "audio_direction": "light, modern, uplifting",
            },
            "characters": [],
            "scenes": scenes,
        }
