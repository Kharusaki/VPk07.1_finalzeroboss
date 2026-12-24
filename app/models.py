"""Pydantic-модели запросов и ответов API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class IngestRequest(BaseModel):
    doc_id: str = Field(min_length=1, description="Идентификатор документа")
    text: str = Field(min_length=1, description="Исходный текст документа")
    meta: dict[str, Any] = Field(default_factory=dict, description="Дополнительные метаданные")
    project_id: str | None = Field(default=None, description="ID проекта/клиента")


class AnonymizationResult(BaseModel):
    text: str
    mapping: dict[str, str]
    entities: list[str] = Field(default_factory=list)


class IngestResponse(BaseModel):
    doc_id: str
    status: str  # ok | escalated | schema_error
    anonymized_text: str
    mapping: dict[str, str]
    entities: list[str] = Field(default_factory=list)
    original_path: str
    anonymized_path: str
    mapping_path: str
    result: dict[str, Any]
    audit_id: int
    reason: str | None = None
    result_json_path: str | None = None
    project_id: str | None = None
    deduplicated: bool = False
    proposal_ready: bool = False
    proposal_missing: list[str] = Field(default_factory=list)


class MemoryHit(BaseModel):
    doc_id: str
    summary: str
    intent: str
    priority: str
    snippet: str
    score: float  # bm25: меньше = релевантнее
    created_at: str
    result: dict[str, Any]
    project_id: str | None = None


class MemoryEntry(BaseModel):
    doc_id: str
    summary: str
    intent: str
    priority: str
    created_at: str
    project_id: str | None = None


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, description="Вопрос пользователя по обработанным документам")
    doc_id: str | None = Field(default=None, description="Ограничить поиск одним документом")
    project_id: str | None = Field(default=None, description="Ограничить поиск проектом")
    limit: int = Field(default=5, ge=1, le=20, description="Сколько релевантных фрагментов использовать")


class ChatSource(BaseModel):
    doc_id: str
    summary: str
    snippet: str
    created_at: str
    project_id: str | None = None


class ChatResponse(BaseModel):
    answer: str
    escalated: bool
    reason: str | None = None
    sources: list[ChatSource] = Field(default_factory=list)


class HealthResponse(BaseModel):
    status: str
    db_ready: bool


class ProjectCreateRequest(BaseModel):
    name: str = Field(min_length=1, description="Название проекта/клиента")


class ProjectInfo(BaseModel):
    project_id: str
    name: str
    created_at: str
    status: str = "active"


class ProposalGenerateRequest(BaseModel):
    project_id: str = Field(min_length=1)


class ProposalFieldUpdate(BaseModel):
    project_id: str = Field(min_length=1)
    key: str = Field(min_length=1)
    value: Any
