from __future__ import annotations

from fastapi import APIRouter, Depends

from director.api.deps import Principal, get_container, get_principal
from director.container import Container
from director.domain.models import IdeaRequest, PromptPlan, RecompileRequest

router = APIRouter(prefix="/plans", tags=["plans"])


@router.post("", response_model=PromptPlan, status_code=201)
async def create_plan(
    body: IdeaRequest,
    principal: Principal = Depends(get_principal),
    container: Container = Depends(get_container),
) -> PromptPlan:
    """High-level idea (+ assets) in; shot-by-shot, model-ready prompts out."""
    return await container.plans.create(principal.tenant_id, body)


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
    principal: Principal = Depends(get_principal),
    container: Container = Depends(get_container),
) -> PromptPlan:
    """Re-target an existing treatment at another video model. No LLM call."""
    return await container.plans.recompile(principal.tenant_id, plan_id, body.target_model)
