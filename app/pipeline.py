"""Пайплайн: вход -> стабильная маска -> роли/факты -> чанковый LLM -> журнал -> валидация -> эскалация."""

from __future__ import annotations

from typing import Any

from .anonymizer import Anonymizer
from .audit import AuditLog
from .escalation import EscalationDecision, EscalationPolicy
from .extractor import ChunkExtractor, dedupe_facts
from .ledger import FactJournal, facts_to_legacy_fields, journal_summary_lines, parse_document_facts
from .llm_provider import LLMProvider
from .memory import DocumentMemory
from .models import IngestResponse
from .project_mappings import ProjectMappingStore, analyze_roles
from .storage import Database, LocalStore, text_hash
from .validator import OutputValidator


class DocumentPipeline:
    def __init__(
        self,
        anonymizer: Anonymizer,
        llm: LLMProvider,
        validator: OutputValidator,
        escalation: EscalationPolicy,
        audit: AuditLog,
        memory: DocumentMemory,
        store: LocalStore,
        database: Database,
    ) -> None:
        self._anonymizer = anonymizer
        self._llm = llm
        self._validator = validator
        self._escalation = escalation
        self._audit = audit
        self._memory = memory
        self._store = store
        self._database = database
        self._journal = FactJournal(database)
        self._extractor = ChunkExtractor(llm, validator)

    def process(self, doc_id: str, text: str, meta: dict[str, Any], project_id: str | None = None) -> IngestResponse:
        project_id = project_id or meta.get("project_id") or "default"
        self._database.ensure_project(project_id, name=meta.get("project_name") or project_id)

        content_hash = text_hash(text)
        duplicate = self._database.find_duplicate(project_id, content_hash)

        project_store = ProjectMappingStore.for_project(self._store._settings.mappings_dir, project_id)
        anonymized = self._anonymizer.anonymize(text, project_store=project_store)
        roles = analyze_roles(text, anonymized.mapping)
        paths = self._store.save_document(
            doc_id,
            text,
            anonymized.text,
            anonymized.mapping,
            project_id=project_id,
            source_filename=str(meta.get("filename") or meta.get("source_filename") or f"{doc_id}.txt"),
        )
        meta_to_store = {**meta, "source_filename": str(meta.get("filename") or meta.get("source_filename") or "")}
        self._database.insert_document(doc_id, paths, meta_to_store, project_id=project_id, content_hash=content_hash)

        # 1) Локальный детерминированный слой: только то, что реально найдено в тексте.
        local_facts = parse_document_facts(anonymized.text, roles, doc_id)
        # 2) Чанковый LLM с верификацией каждой цитаты; в LLM идут только обезличенные фрагменты.
        outcome = self._extractor.extract(
            anonymized.text,
            doc_id=doc_id,
            roles=roles,
            known_facts=self._journal.current(project_id),
        )

        # Локальные факты приоритетнее при совпадении ключа/значения (переопределения уже учтены парсером).
        merged = dedupe_facts(local_facts + outcome.facts)
        self._journal.append(project_id, doc_id, merged)
        current = self._journal.current(project_id)

        result = self._build_result(outcome, current, meta)
        reason_parts = list(outcome.uncertainties[:3])
        status = "ok"
        if outcome.schema_errors:
            status = "schema_error"
            reason_parts = outcome.schema_errors[:2] + reason_parts
        elif outcome.escalate:
            status = "escalated"

        decision = self._escalation.apply(result, "ok")
        if status == "schema_error":
            decision = EscalationDecision(
                escalate=True,
                reason="; ".join(reason_parts) or "Сервис получил некорректный ответ от ИИ. Нужна ручная проверка.",
                result=EscalationPolicy.safe_result(result),
                status="schema_error",
            )
        elif status == "escalated":
            decision = EscalationDecision(
                escalate=True,
                reason="; ".join(reason_parts) or decision.reason or "Требуется проверка данных менеджером",
                result=self._escalation.safe_result(result),
                status="escalated",
            )
        else:
            decision = EscalationDecision(escalate=False, reason="", result=result, status="ok")

        # Never send original/mapping to the external LLM; audit stores original locally.
        audit_id = self._audit.record(
            doc_id=doc_id,
            project_id=project_id,
            input_text=text,
            anonymized_text=anonymized.text,
            result=decision.result,
            raw_response=None,
            status=decision.status,
            error="; ".join(outcome.schema_errors) if outcome.schema_errors else None,
            reason=decision.reason or None,
        )

        deduplicated = duplicate is not None
        if not deduplicated:
            try:
                entity_hints = " ".join(anonymized.entities or [])
                entity_ru = []
                if "PHONE_NUMBER" in (anonymized.entities or []):
                    entity_ru.append("телефон номер телефона")
                if "EMAIL_ADDRESS" in (anonymized.entities or []):
                    entity_ru.append("email почта электронная почта")
                if "PERSON" in (anonymized.entities or []):
                    entity_ru.append("имя фамилия контактное лицо клиент")
                if "LOCATION" in (anonymized.entities or []):
                    entity_ru.append("адрес город локация")
                search_text = anonymized.text + "\n" + " ".join(entity_ru) + "\n" + entity_hints
                self._memory.remember(doc_id, decision.result, search_text, project_id=project_id)
            except Exception:
                pass

        result_json_path = self._store.save_result(
            doc_id=doc_id,
            result=decision.result,
            anonymized_text=anonymized.text,
            status=decision.status,
            reason=decision.reason or None,
            project_id=project_id,
        )
        self._database.insert_processing_result(
            audit_id=audit_id,
            project_id=project_id,
            doc_id=doc_id,
            status=decision.status,
            reason=decision.reason or None,
            result=decision.result,
            result_json_path=result_json_path,
            deduplicated=deduplicated,
        )
        try:
            self._store.export_results_csv(self._database.list_processing_results(limit=1000))
        except Exception:
            pass

        return IngestResponse(
            doc_id=doc_id,
            project_id=project_id,
            status=decision.status,
            anonymized_text=anonymized.text,
            mapping=anonymized.mapping,
            entities=anonymized.entities,
            original_path=paths["original"],
            anonymized_path=paths["anonymized"],
            mapping_path=paths["mapping"],
            result=decision.result,
            audit_id=audit_id,
            reason=decision.reason or None,
            result_json_path=result_json_path,
            deduplicated=deduplicated,
            proposal_ready=False,
            proposal_missing=[],
        )

    @staticmethod
    def _build_result(outcome: Any, current: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
        fields = {**outcome.legacy_fields, **facts_to_legacy_fields(current)}
        journal_lines = journal_summary_lines(current)

        if outcome.summaries and not outcome.legacy_intent:
            # Новый чанковый формат: не выдумываем ничего сверх подтверждённых фактов.
            summary_lines = list(dict.fromkeys(ln.strip() for ln in "\n".join(outcome.summaries).splitlines() if ln.strip()))
            # Добавляем факты из финальных решений, если их нет в саммари LLM.
            joined = " ".join(summary_lines).lower()
            for line in journal_lines:
                token = line.split(": ", 1)[-1].lower()
                if token and token not in joined:
                    summary_lines.append(line)
            summary = "\n".join(summary_lines)
        elif outcome.summaries:
            # Обратная совместимость с 7-ключевым ответом: сохраняем исходное саммари.
            summary = "\n".join(dict.fromkeys(ln.strip() for ln in "\n".join(outcome.summaries).splitlines() if ln.strip()))
        else:
            summary = "\n".join(journal_lines) or "Нужна ручная проверка"

        if not summary:
            summary = "Нужна ручная проверка"
        priority = outcome.legacy_priority if outcome.legacy_priority in {"low", "medium", "high"} else "medium"
        next_action = outcome.legacy_next_action or (
            "; ".join(f.value for f in (current.get("next.action"), current.get("request.delivery_deadline")) if f)
            or "Проверить извлечённые данные и подготовить предложение"
        )
        escalate = bool(outcome.escalate)
        confidence = "low" if escalate else (outcome.legacy_confidence if outcome.legacy_confidence in {"high", "medium", "low"} else "high")

        result: dict[str, Any] = {
            "intent": outcome.legacy_intent or ("запрос_кп" if current else "неясный_запрос"),
            "summary": summary,
            "priority": priority,
            "next_action": next_action,
            "fields": fields,
            "confidence": confidence,
            "escalate": escalate,
            "facts": [fact.as_dict() for fact in current.values()],
            "uncertainties": list(outcome.uncertainties),
        }
        return result
