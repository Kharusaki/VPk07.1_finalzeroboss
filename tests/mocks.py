"""Тестовые заглушки LLM и фабрики пайплайна (без реальных API)."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app.anonymizer import Anonymizer
from app.audit import AuditLog
from app.config import Settings
from app.escalation import EscalationPolicy
from app.llm_provider import LLMProvider
from app.memory import DocumentMemory
from app.pipeline import DocumentPipeline
from app.proposal import ProposalService
from app.storage import Database, LocalStore
from app.validator import OutputValidator

VALID_RESULT = {
    "intent": "запрос_кп",
    "summary": "Клиент просит подготовить коммерческое предложение на поставку оборудования.",
    "priority": "medium",
    "next_action": "Подготовить коммерческое предложение",
    "fields": {"клиент": "ООО Ромашка", "потребность": "поставка оборудования", "количество": "5"},
    "confidence": "high",
    "escalate": False,
}

LOW_CONFIDENCE_RESULT = {
    "intent": "неясный_запрос",
    "summary": "В документе не хватает данных для подготовки КП.",
    "priority": "medium",
    "next_action": "Уточнить недостающие данные у клиента",
    "fields": {},
    "confidence": "low",
    "escalate": False,
}


class StaticLLMProvider(LLMProvider):
    def __init__(self, response: str) -> None:
        self._response = response

    def complete(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
        return self._response


def json_response(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False)


def build_test_stack(response: str):
    root = Path(tempfile.mkdtemp(prefix="pipeline-test-"))
    settings = Settings(
        base_dir=root,
        llm_base_url="",
        llm_model="",
        llm_api_key="",
        api_base_url="",
        db_path=root / "storage" / "pipeline.db",
        documents_dir=root / "storage" / "documents",
        mappings_dir=root / "storage" / "mappings",
        results_dir=root / "storage" / "results",
        input_dir=root / "project",
        proposals_dir=root / "storage" / "proposals",
    )
    settings.ensure_dirs()
    database = Database(settings)
    database.initialize()
    audit_log = AuditLog(database)
    memory = DocumentMemory(database)
    store = LocalStore(settings)
    pipeline = DocumentPipeline(
        anonymizer=Anonymizer(),
        llm=StaticLLMProvider(response),
        validator=OutputValidator(),
        escalation=EscalationPolicy(),
        audit=audit_log,
        memory=memory,
        store=store,
        database=database,
    )
    proposals = ProposalService(database=database, store=store)
    # Backward-compatible: tests unpack (pipeline,audit,memory)
    return pipeline, audit_log, memory


def build_test_pipeline(response: str) -> DocumentPipeline:
    return build_test_stack(response)[0]
