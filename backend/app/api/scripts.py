from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, field_validator

from app.core.llmfactory import get_llm_factory
from app.service import scripts as script_service

router = APIRouter(tags=["scripts"])


class ScriptGenerateRequest(BaseModel):
    topic_id: UUID


class ScriptUpdateRequest(BaseModel):
    content: str

    @field_validator("content")
    @classmethod
    def _validate_content(cls, value: str) -> str:
        content = (value or "").strip()
        if not content:
            raise ValueError("脚本内容不能为空")
        return content


@router.post("/projects/{project_id}/scripts/generate")
def generate_script(project_id: UUID, payload: ScriptGenerateRequest):
    """携带 topic_id 单独生成 / 重新生成口播脚本并落库（能力 director.script）。"""
    return script_service.generate_script(
        project_id, str(payload.topic_id), llm_factory=get_llm_factory()
    )


@router.get("/projects/{project_id}/scripts")
def list_scripts(project_id: UUID):
    return script_service.list_scripts(project_id)


@router.patch("/scripts/{script_id}")
def update_script(script_id: UUID, payload: ScriptUpdateRequest):
    return script_service.update_script(script_id, payload.content)
