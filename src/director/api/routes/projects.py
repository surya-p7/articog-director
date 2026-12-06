from __future__ import annotations

from fastapi import APIRouter, Depends

from director.api.deps import Principal, get_container, get_principal
from director.container import Container
from director.domain.projects import ProjectRequest, VideoProject

router = APIRouter(prefix="/projects", tags=["projects"])


@router.post("", response_model=VideoProject, status_code=201)
async def create_project(
    body: ProjectRequest,
    principal: Principal = Depends(get_principal),
    container: Container = Depends(get_container),
) -> VideoProject:
    return await container.projects.create(principal.tenant_id, body.plan_id)


@router.get("/{project_id}", response_model=VideoProject)
async def get_project(
    project_id: str,
    principal: Principal = Depends(get_principal),
    container: Container = Depends(get_container),
) -> VideoProject:
    return await container.projects.get(principal.tenant_id, project_id)
