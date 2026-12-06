from __future__ import annotations

from director.core.errors import PlanInvalid
from director.domain.enums import AssetKind, AssetRole, AssetUsage
from director.domain.models import AssetBinding, TreatmentV2
from director.engine.context import PipelineContext

_MUST_USE = {AssetRole.PRODUCT, AssetRole.LOGO, AssetRole.CHARACTER}


class BindAssetsStage:
    """Decides, per shot, how each uploaded asset is used. Pure logic: no LLM, fully testable.

    * the user's FIRST_FRAME asset becomes shot 1's first frame, LAST_FRAME the final shot's last frame
    * every other image the planner placed in a shot becomes a reference for that shot
    * model-specific limits (e.g. frames vs references) are applied later by the compiler
    """

    name = "bind_assets"

    async def run(self, ctx: PipelineContext) -> None:
        assert ctx.treatment is not None
        assets = {a.id: a for a in ctx.request.assets}
        shots = ctx.treatment.all_shots
        used: set[str] = set()
        strict = isinstance(ctx.treatment, TreatmentV2)
        if strict:
            for role in (AssetRole.FIRST_FRAME, AssetRole.LAST_FRAME):
                frames = [a for a in assets.values() if a.role == role]
                if len(frames) > 1 or any(a.kind != AssetKind.IMAGE for a in frames):
                    raise PlanInvalid("Each boundary frame role requires at most one image.")

        first = next(
            (a for a in ctx.request.assets if a.role == AssetRole.FIRST_FRAME and a.kind == AssetKind.IMAGE),
            None,
        )
        last = next(
            (a for a in ctx.request.assets if a.role == AssetRole.LAST_FRAME and a.kind == AssetKind.IMAGE),
            None,
        )

        for position, shot in enumerate(shots):
            bindings: list[AssetBinding] = []
            if first and position == 0:
                bindings.append(AssetBinding(asset_id=first.id, usage=AssetUsage.FIRST_FRAME))
            if last and position == len(shots) - 1:
                bindings.append(AssetBinding(asset_id=last.id, usage=AssetUsage.LAST_FRAME))
            taken = {b.asset_id for b in bindings}
            for asset_id in dict.fromkeys(shot.asset_ids):
                asset = assets.get(asset_id)
                if asset is None or asset_id in taken:
                    continue
                if strict and asset.role in {AssetRole.FIRST_FRAME, AssetRole.LAST_FRAME}:
                    raise PlanInvalid("Boundary frame cannot be reused as an ordinary reference.")
                if asset.kind != AssetKind.IMAGE:
                    if strict:
                        raise PlanInvalid("Selected asset is not a supported image reference.")
                    ctx.warnings.append(
                        f"Asset '{asset_id}' is {asset.kind.value}; only images are used for now."
                    )
                    continue
                bindings.append(AssetBinding(asset_id=asset_id, usage=AssetUsage.REFERENCE))
            shot.bindings = bindings
            used.update(b.asset_id for b in bindings)

        for asset in ctx.request.assets:
            if asset.role in _MUST_USE and asset.id not in used and asset.kind == AssetKind.IMAGE:
                if strict:
                    raise PlanInvalid("Required product, logo or character image was not assigned to any shot.")
                ctx.warnings.append(f"Asset '{asset.id}' ({asset.role.value}) was not used in any shot.")
