"""Request DTOs"""
from pydantic import BaseModel, Field, field_validator
from typing import List, Optional

from app.shared.codegen_safety import (
    AGENT_NAME_MAX_LENGTH,
    MODEL_ID_MAX_LENGTH,
    validate_agent_name,
    validate_model_id,
)


class _GeneratedCodeInputs(BaseModel):
    """name 과 llm_model_id 는 생성되는 Dockerfile / agent.py 에 들어가므로
    세 요청 모델 모두에서 allowlist 로 검증한다."""

    @field_validator("name", check_fields=False)
    @classmethod
    def _check_name(cls, value: str) -> str:
        return validate_agent_name(value)

    @field_validator("llm_model_id", check_fields=False)
    @classmethod
    def _check_model_id(cls, value: str) -> str:
        return validate_model_id(value)


class CreateAgentRequest(_GeneratedCodeInputs):
    """Agent 생성 요청"""
    name: str = Field(..., min_length=1, max_length=AGENT_NAME_MAX_LENGTH)
    description: str = Field(..., max_length=500)
    llm_model_id: str = Field(..., min_length=1, max_length=MODEL_ID_MAX_LENGTH)
    llm_model_name: str
    llm_provider: str
    system_prompt: str
    temperature: float = Field(default=0.7, ge=0.0, le=1.0)
    max_tokens: int = Field(default=2000, ge=1, le=4096)
    knowledge_bases: Optional[List[str]] = []
    mcps: Optional[List[str]] = []
    team_tags: Optional[List[str]] = []


class UpdateAgentRequest(_GeneratedCodeInputs):
    """Agent 수정 요청"""
    name: str = Field(..., min_length=1, max_length=AGENT_NAME_MAX_LENGTH)
    description: str
    llm_model_id: str = Field(..., min_length=1, max_length=MODEL_ID_MAX_LENGTH)
    llm_model_name: str
    llm_provider: str
    system_prompt: str
    temperature: float
    max_tokens: int
    knowledge_bases: List[str]
    mcps: List[str]
    team_tags: Optional[List[str]] = []


class AgentStatusUpdate(BaseModel):
    """Agent 상태 변경 요청"""
    enabled: bool


class DeployDraftAgentRequest(_GeneratedCodeInputs):
    """Draft Agent 배포 요청 (Agent Edit/Create 테스트용)"""
    agent_id: Optional[str] = None  # Edit 모드에서는 agent_id 있음
    name: str = Field(..., min_length=1, max_length=AGENT_NAME_MAX_LENGTH)
    description: str
    llm_model_id: str = Field(..., min_length=1, max_length=MODEL_ID_MAX_LENGTH)
    llm_model_name: str
    llm_provider: str
    system_prompt: str
    temperature: float = 0.7
    max_tokens: int = 2000
    knowledge_bases: List[str] = []
    mcps: List[str] = []
    force_rebuild: bool = False
