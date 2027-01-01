from uuid import UUID

from fastapi import APIRouter, Response

from app.models.project import ProjectCreate, ProjectDetail, ProjectOut, ProjectRename
from app.service import clips as clip_service
from app.service import projects as project_service

router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("", response_model=list[ProjectOut])
def list_projects():
    return project_service.list_projects()


@router.post("", response_model=ProjectOut, status_code=201)
def create_project(payload: ProjectCreate):
    return project_service.create_project(payload.name)


@router.get("/{project_id}", response_model=ProjectDetail)
def get_project(project_id: UUID):
    project = project_service.require_project(project_id)
    return {**project, "clips": clip_service.list_clips_for_project(project_id)}


@router.patch("/{project_id}", response_model=ProjectOut)
def rename_project(project_id: UUID, payload: ProjectRename):
    return project_service.rename_project(project_id, payload.name)


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: UUID) -> Response:
    project_service.delete_project(project_id)
    return Response(status_code=204)
