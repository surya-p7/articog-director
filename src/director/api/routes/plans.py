from __future__ import annotations

from fastapi import APIRouter, Depends, Header

from director.api.deps import Principal, get_container, get_principal
from director.container import Container
from director.domain.keyframes import KeyframePlan
from director.domain.models import IdeaRequest, PromptPlan, RecompileRequest, ShotPatch

router = APIRouter(prefix="/plans", tags=["plans"])


@router.post("", response_model=PromptPlan, status_code=201)
async def create_plan(
    body: IdeaRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    principal: Principal = Depends(get_principal),
    container: Container = Depends(get_container),
) -> PromptPlan:
    """High-level idea (+ assets) in; shot-by-shot, model-ready prompts out."""
    return await container.plans.create(principal.tenant_id, body, idempotency_key=idempotency_key)


@router.get("/{plan_id}", response_model=PromptPlan)
async def get_plan(
    plan_id: str,
    principal: Principal = Depends(get_principal),
    container: Container = Depends(get_container),
) -> PromptPlan:
    return await container.plans.get(principal.tenant_id, plan_id)


@router.post("/{plan_id}/recompile", response_model=PromptPlan, status_code=201)
async def recompile_plan(
    plan_id: str,
    body: RecompileRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    principal: Principal = Depends(get_principal),
    container: Container = Depends(get_container),
) -> PromptPlan:
    """Re-target an existing treatment at another video model. No LLM call."""
    return await container.plans.recompile(
        principal.tenant_id, plan_id, body.target_model, idempotency_key=idempotency_key
    )


@router.get("/{plan_id}/keyframes", response_model=KeyframePlan)
async def get_keyframes(
    plan_id: str,
    principal: Principal = Depends(get_principal),
    container: Container = Depends(get_container),
) -> KeyframePlan:
    """Read-only still-frame briefs; does not generate images or change the plan."""
    return await container.plans.keyframes(principal.tenant_id, plan_id)


@router.post("/{plan_id}/revise-shot", response_model=PromptPlan, status_code=201)
async def revise_shot(
    plan_id: str,
    body: ShotPatch,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    principal: Principal = Depends(get_principal),
    container: Container = Depends(get_container),
) -> PromptPlan:
    """Create an immutable child plan with one explicitly revised V2 shot."""
    return await container.plans.revise_shot(
        principal.tenant_id, plan_id, body, idempotency_key=idempotency_key,
    )
