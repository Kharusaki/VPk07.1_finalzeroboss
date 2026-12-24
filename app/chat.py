"""Чат по базе документов: поиск по памяти/БД + ответ LLM только по обезличенным данным."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .anonymizer import Anonymizer
from .llm_provider import LLMError, LLMProvider
from .memory import DocumentMemory
from .ledger import FactJournal, journal_summary_lines
from .project_mappings import load_project_mapping, merge_document_mappings


CHAT_SYSTEM_PROMPT = """Ты — помощник по базе обработанных документов.
Отвечай только на основе переданного контекста. Ничего не выдумывай.
Если в контексте нет ответа, прямо скажи, что данных недостаточно, и укажи что именно нужно уточнить.
Отвечай кратко и по делу, на русском языке.
Если есть факты (цифры, даты, суммы, контакты, состав) — приводи их явно."""

CHAT_USER_PROMPT = """Вопрос пользователя (ПДн обезличены):
{question}

Контекст (обезличенные выдержки из документов проекта):
{context}

Сформируй понятный ответ для менеджера. Не придумывай факты."""


@dataclass
class ChatResult:
    answer: str
    escalated: bool
    reason: str | None
    sources: list[dict[str, Any]]


class ChatService:
    def __init__(
        self,
        llm: LLMProvider = None,
        memory: DocumentMemory = None,
        anonymizer: Anonymizer | None = None,
        db: Any = None,
        database: Any = None,
        settings: Any = None,
    ) -> None:
        self._llm = llm
        self._memory = memory
        self._anonymizer = anonymizer
        self._db = db or database
        self._settings = settings

    def ask(
        self,
        question: str,
        project_id: str | None = None,
        doc_id: str | None = None,
        limit: int = 5,
    ) -> ChatResult:
        original_question = question
        # В LLM уходит только обезличенный вопрос.
        safe_question = self._anonymizer.anonymize(question).text if self._anonymizer else question
        hits = self._memory.search(safe_question, limit=max(limit, 20), project_id=project_id)
        if not hits and safe_question != original_question:
            hits = self._memory.search(original_question, limit=max(limit, 20), project_id=project_id)
        if not hits and self._db and project_id:
            hits = self._fallback_db_search(original_question, project_id)
        if doc_id:
            hits = [h for h in hits if str(getattr(h, "doc_id", "")) == str(doc_id)]
            if not hits and self._db:
                rows = self._memory._database.list_memory(limit=200, project_id=project_id)
                hits = [dict(r) for r in rows if str(r.get("doc_id")) == str(doc_id)]

        # Сначала пробуем локальный детерминированный ответ (без LLM, без риска галлюцинаций).
        direct = self._direct_answer(original_question, project_id=project_id, hits=hits)
        if direct:
            sources = [self._source_from_hit(h, project_id=project_id) for h in (hits or [])[:5]]
            return ChatResult(
                answer=self._deanonymize_for_manager(direct, project_id),
                escalated=False,
                reason=None,
                sources=sources,
            )

        if not hits:
            return ChatResult(
                answer="В базе этого проекта нет данных, чтобы ответить на этот вопрос. Загрузите документы или уточните формулировку.",
                escalated=True,
                reason="no_matching_documents",
                sources=[],
            )

        context = self._format_context(hits, project_id=project_id)
        sources = [self._source_from_hit(h, project_id=project_id) for h in hits[:5]]

        try:
            raw = self._llm.complete(
                CHAT_SYSTEM_PROMPT,
                CHAT_USER_PROMPT.format(question=safe_question, context=context),
                temperature=0.1,
            ).strip()
        except LLMError:
            local = self._local_fallback_answer(original_question, hits)
            return ChatResult(
                answer=local,
                escalated=True,
                reason="llm_unavailable_fallback",
                sources=sources,
            )

        escalated = self._looks_like_no_data(raw)
        answer = raw
        if escalated:
            local = self._local_fallback_answer(original_question, hits)
            if local:
                answer = local + "\n\n" + raw

        # Для менеджера деанонимизируем ответ (в LLM уходил только обезличенный контекст).
        answer = self._deanonymize_for_manager(answer, project_id)
        deanonymized_sources = []
        for s in sources:
            ss = dict(s)
            for k in ("summary", "snippet"):
                if isinstance(ss.get(k), str):
                    ss[k] = self._deanonymize_for_manager(ss[k], project_id)
            deanonymized_sources.append(ss)
        return ChatResult(answer=answer, escalated=escalated, reason=("insufficient_data" if escalated else None), sources=deanonymized_sources)

    # ---------------- local/direct answers ----------------

    def _direct_answer(self, question: str, project_id: str | None = None, hits: list[Any] | None = None) -> str | None:
        """Детерминированный ответ для типовых вопросов (без LLM)."""
        q = (question or "").lower()
        wants_phone = any(w in q for w in ["телефон", "номер телефона", "тел", "мобильный", "сотовый"])
        wants_email = any(w in q for w in ["email", "e-mail", "почта", "мейл"])
        wants_name = any(w in q for w in ["как зовут", "контактное лицо", "имя", "фио", "клиент", "заказчик"])
        wants_budget = any(w in q for w in ["бюджет", "лимит", "сколько готовы", "стоимость запроса"])
        wants_timeline = any(w in q for w in ["срок", "когда", "дата", "дедлайн"])
        wants_items = any(w in q for w in ["что запросил", "что нужно", "позици", "состав", "оборудован", "товар", "количеств"])

        if "юридическ" in q or "форма собственности" in q:
            return None
        if not (wants_phone or wants_email or wants_name or wants_budget or wants_timeline or wants_items):
            return None

        # 1) Актуальные факты журнала (последние финальные решения приоритетнее старых).
        facts = self._journal_facts(project_id)
        # 2) Дополняем только пустые категории из найденных результатов/документов,
        #    чтобы устаревшие цифры не смешивались с финальными решениями.
        for source in (self._facts_from_hits(hits or []), self._collect_project_facts(project_id)):
            for key, values in source.items():
                if facts.get(key):
                    continue
                seen = {v.lower() for v in facts[key]}
                for value in values:
                    if value.lower() not in seen:
                        seen.add(value.lower())
                        facts[key].append(value)

        lines: list[str] = []
        if wants_phone and facts.get("phones"):
            lines.append("Телефон: " + ", ".join(facts["phones"][:3]))
        if wants_email and facts.get("emails"):
            lines.append("Email: " + ", ".join(facts["emails"][:3]))
        if wants_name and facts.get("names"):
            lines.append("Контакт/клиент: " + ", ".join(facts["names"][:3]))
        if wants_budget and facts.get("budgets"):
            lines.append("Бюджет клиента: " + "; ".join(facts["budgets"][:3]))
        if wants_timeline and facts.get("timelines"):
            lines.append("Срок: " + "; ".join(facts["timelines"][:3]))
        if wants_items and facts.get("items"):
            lines.append("Запрошенные позиции: " + "; ".join(facts["items"][:8]))

        if lines:
            return "Найдено в документах проекта:\n" + "\n".join(f"- {l}" for l in lines)

        # 2) Fallback: поиск по исходным/деанонимизированным документам.
        raw_lines = self._direct_answer_from_raw_docs(question, project_id)
        if raw_lines:
            return "Найдено в документах проекта:\n" + "\n".join(f"- {l}" for l in raw_lines)

        return None

    def _journal_facts(self, project_id: str | None) -> dict[str, list[str]]:
        facts: dict[str, list[str]] = {"phones": [], "emails": [], "names": [], "budgets": [], "timelines": [], "items": []}
        if not self._db or not project_id:
            return facts
        try:
            current = FactJournal(self._db).current(project_id)
        except Exception:
            return facts
        mapping = {
            "client.phone": "phones",
            "client.email": "emails",
            "client.person": "names",
            "client.organization": "names",
            "request.budget": "budgets",
            "request.timeline": "timelines",
            "request.delivery_deadline": "timelines",
            "request.subject": "items",
            "request.quantity": "items",
            "next.action": "items",
        }
        for key, fact in current.items():
            bucket = mapping.get(key)
            if bucket and fact.value:
                facts[bucket].append(fact.value)
        return facts

    def _facts_from_hits(self, hits: list[Any]) -> dict[str, list[str]]:
        facts: dict[str, list[str]] = {"phones": [], "emails": [], "names": [], "budgets": [], "timelines": [], "items": []}
        lines: list[str] = []
        for hit in hits:
            result = self._field(hit, "result", {}) or {}
            if not isinstance(result, dict):
                continue
            fields = result.get("fields") or {}
            if isinstance(fields, dict):
                lines.extend(f"{k}: {v}" for k, v in fields.items())
            for fact in result.get("facts") or []:
                if isinstance(fact, dict):
                    lines.append(f"{fact.get('key')}: {fact.get('value')}")
            summary = str(result.get("summary") or "")
            if summary:
                lines.append(summary)
        if lines:
            self._extract_fact_lines("\n".join(lines), facts)
        return facts

    def _collect_project_facts(self, project_id: str | None) -> dict[str, list[str]]:
        facts: dict[str, list[str]] = {"phones": [], "emails": [], "names": [], "budgets": [], "timelines": [], "items": []}
        if not self._db or not project_id:
            return facts

        try:
            docs = self._db.list_documents(project_id=project_id, limit=100)
        except Exception:
            docs = []
        try:
            rows = self._db.list_processing_results(limit=100, project_id=project_id)
        except Exception:
            rows = []

        mapping_by_doc = {str(d.get("doc_id")): self._read_json_file(d.get("mapping_path")) for d in docs}

        # from processing results (fields/summary)
        for row in rows:
            result = row.get("result") or {}
            mapping = mapping_by_doc.get(str(row.get("doc_id")), {})
            result = self._deanonymize_obj(result, mapping)
            fields = result.get("fields") if isinstance(result.get("fields"), dict) else {}
            summary = str(result.get("summary") or "")
            text_blob = "\n".join([summary] + [f"{k}: {v}" for k, v in fields.items()])
            self._extract_fact_lines(text_blob, facts)

        # from original/deanonymized docs
        for doc in docs:
            mapping = self._read_json_file(doc.get("mapping_path"))
            original = self._read_text_file(doc.get("original_path"))
            if not original:
                anon = self._read_text_file(doc.get("anonymized_path"))
                if anon and mapping:
                    original = self._anonymizer.restore(anon, mapping) if self._anonymizer else anon
                elif anon:
                    original = anon
            if original:
                self._extract_fact_lines(original, facts)

        # dedupe preserving order
        for k, vals in facts.items():
            seen: set[str] = set()
            out = []
            for v in vals:
                vv = " ".join(str(v).split()).strip()
                key = vv.lower()
                if vv and key not in seen:
                    seen.add(key)
                    out.append(vv)
            facts[k] = out
        return facts

    def _extract_fact_lines(self, text: str, facts: dict[str, list[str]]) -> None:
        if not text:
            return
        # emails / phones
        for m in re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", text):
            facts["emails"].append(m)
        for m in re.findall(r"(?:\+7|8)?[\s\-()]*\d{3}[\s\-()]*\d{3}[\s\-()]*\d{2}[\s\-()]*\d{2}", text):
            digits = re.sub(r"\D", "", m)
            if len(digits) >= 10:
                facts["phones"].append(re.sub(r"\s+", " ", m).strip())

        for raw_line in text.splitlines():
            line = " ".join(raw_line.split()).strip(" -•\t")
            if not line:
                continue
            low = line.lower()

            # budget
            if "бюджет" in low or "лимит" in low:
                # avoid question-like garbage
                if "?" in line:
                    continue
                m = re.search(r"((?:бюджет[^\n:]{0,40}[:\-]?\s*)?(?:от\s+)?\d[\d\s\u00A0]*(?:[.,]\d+)?\s*(?:[-–до]{1,3}\s*\d[\d\s\u00A0]*(?:[.,]\d+)?)?\s*(?:тыс\.?|млн\.?|млрд\.?|руб(?:лей|ля|ль)?\.?|р\.?|₽|usd|eur|€|\$)?)", line, re.IGNORECASE)
                if m:
                    val = m.group(1).strip(" -:")
                    if re.search(r"\d", val) and not re.search(r"выделить|какой|сколько", val, re.IGNORECASE):
                        facts["budgets"].append(val)

            # timeline
            if any(w in low for w in ["срок", "до ", "дедлайн", "поставка"]):
                if re.search(r"\d{1,2}\s*(?:январ|феврал|март|апрел|мая|июн|июл|август|сентябр|октябр|ноябр|декабр)|\d+\s*(?:дн|день|дня|недел|месяц)|до\s+\d", low):
                    if "?" not in line:
                        facts["timelines"].append(line)

            # items/quantity
            if re.search(r"\d[\d\s\u00A0]*\s*(?:шт|штук|ед|комплект|упаков)", low) or ("подшип" in low and re.search(r"\d", low)):
                if "?" not in line:
                    facts["items"].append(line)

            # names/orgs
            if any(w in low for w in ["контакт", "клиент", "заказчик", "фио", "имя"]):
                if "?" not in line and len(line) <= 120:
                    # don't store noisy generic lines
                    if re.search(r"[A-Za-zА-Яа-яЁё]", line):
                        facts["names"].append(line)

    def _direct_answer_from_raw_docs(self, question: str, project_id: str | None) -> list[str]:
        q = (question or "").lower()
        if not self._db or not project_id:
            return []
        wants_budget = any(w in q for w in ["бюджет", "лимит", "стоимость"])
        wants_phone = "телефон" in q or "номер" in q
        wants_email = "email" in q or "почт" in q
        out: list[str] = []
        try:
            docs = self._db.list_documents(project_id=project_id, limit=50)
        except Exception:
            return out
        for doc in docs:
            mapping = self._read_json_file(doc.get("mapping_path"))
            original = self._read_text_file(doc.get("original_path"))
            if not original:
                anon = self._read_text_file(doc.get("anonymized_path"))
                if anon and mapping and self._anonymizer:
                    original = self._anonymizer.restore(anon, mapping)
                else:
                    original = anon or ""
            if not original:
                continue
            for raw_line in original.splitlines():
                line = " ".join(raw_line.split()).strip()
                low = line.lower()
                if not line or "?" in line:
                    continue
                if wants_budget and ("бюджет" in low or "млн" in low or "руб" in low) and re.search(r"\d", line):
                    out.append(line)
                elif wants_phone and re.search(r"(?:\+7|8)?[\s\-()]*\d{3}[\s\-()]*\d{3}[\s\-()]*\d{2}[\s\-()]*\d{2}", line):
                    out.append(line)
                elif wants_email and re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", line):
                    out.append(line)
        # dedupe
        seen=set(); res=[]
        for x in out:
            k=x.lower()
            if k not in seen:
                seen.add(k); res.append(x)
        return res[:5]

    @staticmethod
    def _field(hit: Any, name: str, default: Any = "") -> Any:
        if isinstance(hit, dict):
            return hit.get(name, default)
        return getattr(hit, name, default)

    def _source_from_hit(self, hit: Any, project_id: str | None = None) -> dict[str, Any]:
        summary = str(self._field(hit, "summary", "") or "")
        snippet = str(self._field(hit, "snippet", "") or summary or "")
        return {
            "doc_id": str(self._field(hit, "doc_id", "") or ""),
            "summary": summary,
            "snippet": snippet[:500],
            "created_at": str(self._field(hit, "created_at", "") or ""),
            "project_id": self._field(hit, "project_id", None) or project_id,
        }

    # ---------------- helpers ----------------

    def _fallback_db_search(self, question: str, project_id: str) -> list[Any]:
        # Простая локальная выборка: берём последние результаты и фильтруем по словам вопроса.
        try:
            rows = self._db.list_processing_results(limit=50, project_id=project_id)
        except Exception:
            return []
        words = [w.lower() for w in re.findall(r"[A-Za-zА-Яа-яЁё0-9]{3,}", question)]
        hits = []
        for row in rows:
            result = row.get("result") or {}
            blob = json.dumps(result, ensure_ascii=False).lower()
            if words and not any(w in blob for w in words):
                continue
            hits.append(type("Hit", (), {
                "doc_id": row.get("doc_id"),
                "summary": str((result or {}).get("summary") or ""),
                "intent": str((result or {}).get("intent") or ""),
                "priority": str((result or {}).get("priority") or ""),
                "score": 0.0,
            })())
            if len(hits) >= 5:
                break
        return hits

    def _format_context(self, hits: list[Any], limit: int = 5, project_id: str | None = None) -> str:
        blocks: list[str] = []
        if self._db and project_id:
            try:
                current = FactJournal(self._db).current(project_id)
                if current:
                    blocks.append(
                        "Актуальные факты проекта (обезличенные; последние решения важнее прежних):\n"
                        + "\n".join(journal_summary_lines(current))
                    )
            except Exception:
                pass
        for i, h in enumerate(hits[:limit], 1):
            fields = self._field(h, "fields", {})
            result = self._field(h, "result", {}) or {}
            if not isinstance(fields, dict) and isinstance(result, dict):
                fields = result.get("fields") or {}
            field_lines = [f"{k}: {v}" for k, v in (fields or {}).items() if str(v).strip()] if isinstance(fields, dict) else []
            blocks.append(
                f"[Документ {i}] doc_id={self._field(h,'doc_id','')}\n"
                f"summary: {self._field(h,'summary','')}\n"
                + (f"fields: {'; '.join(field_lines)}\n" if field_lines else "")
                + f"intent: {self._field(h,'intent','')}; priority: {self._field(h,'priority','')}"
            )
        return "\n\n".join(blocks)

    def _local_fallback_answer(self, question: str, hits: list[Any]) -> str:
        # Без LLM: показываем релевантные факты из найденных документов.
        lines = []
        for h in hits[:3]:
            summary = str(self._field(h, "summary", "") or "").strip()
            if summary:
                lines.append(f"- {summary}")
        if not lines:
            return "Не удалось сформировать ответ автоматически. Уточните вопрос или проверьте документы проекта."
        return "По данным проекта (локальный поиск):\n" + "\n".join(lines)

    def _looks_like_no_data(self, answer: str) -> bool:
        t = (answer or "").lower()
        markers = ["недостаточно данных", "нет данных", "не найден", "не могу ответить", "нужно уточнить"]
        return any(m in t for m in markers)

    def _read_json_file(self, rel_path: str | None) -> dict[str, str]:
        if not rel_path or not self._settings:
            return {}
        path = (self._settings.base_dir / rel_path).resolve()
        base = self._settings.base_dir.resolve()
        if base not in path.parents and path != base:
            return {}
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _read_text_file(self, rel_path: str | None) -> str:
        if not rel_path or not self._settings:
            return ""
        path = (self._settings.base_dir / rel_path).resolve()
        base = self._settings.base_dir.resolve()
        if base not in path.parents and path != base:
            return ""
        if not path.exists():
            return ""
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            return ""

    def _project_mapping(self, project_id: str) -> dict[str, str]:
        project_mapping: dict[str, str] = {}
        if self._settings:
            project_mapping = load_project_mapping(self._settings.mappings_dir, project_id)
        try:
            docs = self._db.list_documents(project_id=project_id, limit=200) if self._db else []
        except Exception:
            docs = []
        doc_mappings = [self._read_json_file(doc.get("mapping_path")) for doc in docs]
        return merge_document_mappings(doc_mappings, project_mapping=project_mapping)

    def _deanonymize_for_manager(self, text: str, project_id: str | None) -> str:
        if not text or not project_id:
            return self._sanitize_placeholders(text)
        return self._sanitize_placeholders(self._deanon_text(str(text), self._project_mapping(project_id)))

    def _deanonymize_obj(self, obj: Any, mapping: dict[str, str]) -> Any:
        if not mapping:
            return obj
        if isinstance(obj, str):
            return self._deanon_text(obj, mapping)
        if isinstance(obj, list):
            return [self._deanonymize_obj(x, mapping) for x in obj]
        if isinstance(obj, dict):
            return {k: self._deanonymize_obj(v, mapping) for k, v in obj.items()}
        return obj

    @staticmethod
    def _deanon_text(text: str, mapping: dict[str, str]) -> str:
        out = text
        for k, v in sorted(mapping.items(), key=lambda kv: len(str(kv[0])), reverse=True):
            if k:
                out = out.replace(str(k), str(v))
        return out

    @staticmethod
    def _sanitize_placeholders(text: str) -> str:
        """Страховка: не показывать технические плейсхолдеры пользователю."""
        if not text:
            return text
        return re.sub(r"<[A-Z][A-Z0-9_]*_\d+>", "[данные скрыты]", str(text))
