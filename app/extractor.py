"""Чанковый map-reduce экстрактор с проверкой «нет выдуманных фактов».

Во внешний LLM уходят только обезличенные фрагменты и ролевые подсказки
с плейсхолдерами. Каждый извлечённый факт принимается только при наличии
дословной цитаты из этого же фрагмента.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .ledger import Fact, is_allowed_key, normalize_key, verify_fact
from .llm_provider import LLMError, LLMProvider
from .project_mappings import RoleHints
from .validator import OutputValidator

ROOT = Path(__file__).resolve().parent.parent
EXTRACT_SYSTEM_PROMPT = (ROOT / "prompts" / "extract_chunk.txt").read_text(encoding="utf-8").strip()
CHUNK_SCHEMA_TEXT = (ROOT / "schemas" / "chunk_output.schema.json").read_text(encoding="utf-8").strip()


@dataclass
class ExtractionOutcome:
    facts: list[Fact] = field(default_factory=list)
    uncertainties: list[str] = field(default_factory=list)
    summaries: list[str] = field(default_factory=list)
    schema_errors: list[str] = field(default_factory=list)
    legacy_fields: dict[str, str] = field(default_factory=dict)
    legacy_intent: str = ""
    legacy_priority: str = "medium"
    legacy_next_action: str = ""
    legacy_confidence: str = "high"
    escalate: bool = False
    calls: int = 0


def split_chunks(text: str, *, chunk_size: int = 2600, overlap: int = 160, max_chunks: int = 4) -> list[str]:
    """Режет текст по границам строк с небольшим перекрытием и лимитом вызовов."""
    lines = (text or "").splitlines()
    if not lines:
        return []
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for pos, line in enumerate(lines):
        add = len(line) + 1
        if current and size + add > chunk_size:
            chunks.append("\n".join(current))
            carry: list[str] = []
            carry_size = 0
            for prev in reversed(current):
                if carry_size + len(prev) + 1 > overlap:
                    break
                carry.insert(0, prev)
                carry_size += len(prev) + 1
            current = carry
            size = carry_size
            if len(chunks) >= max_chunks:
                # Остаток текста добавляем в последний фрагмент, чтобы не терять финальные решения.
                rest = "\n".join(lines[pos:])
                if rest and rest not in chunks[-1]:
                    chunks[-1] = (chunks[-1] + "\n" + rest)[:chunk_size * 2]
                return chunks
        current.append(line)
        size += add
    if current:
        body = "\n".join(current)
        if not chunks or body not in chunks[-1]:
            chunks.append(body)
    return chunks[:max_chunks]


class ChunkExtractor:
    def __init__(self, llm: LLMProvider, validator: OutputValidator | None = None) -> None:
        self._llm = llm
        self._validator = validator or OutputValidator()

    def extract(
        self,
        anonymized_text: str,
        doc_id: str,
        roles: RoleHints | None = None,
        known_facts: dict[str, Fact] | None = None,
    ) -> ExtractionOutcome:
        outcome = ExtractionOutcome()
        chunks = split_chunks(anonymized_text)
        role_block = roles.prompt_block() if roles is not None else ""
        known: dict[str, Fact] = dict(known_facts or {})

        for chunk in chunks:
            user_prompt = self._build_prompt(chunk, role_block, known)
            outcome.calls += 1
            try:
                raw = self._llm.complete(
                    f"{EXTRACT_SYSTEM_PROMPT}\n\nСхема JSON:\n{CHUNK_SCHEMA_TEXT}",
                    user_prompt,
                    temperature=0.1,
                )
            except LLMError as exc:
                outcome.schema_errors.append(f"Ошибка LLM на фрагменте: {exc}")
                outcome.escalate = True
                continue

            validation = self._validator.validate(raw)
            if validation.status != "ok" or not isinstance(validation.result, dict):
                outcome.schema_errors.append(
                    "; ".join(validation.errors[:3]) or "Ответ модели не соответствует схеме"
                )
                outcome.escalate = True
                continue

            data = validation.result
            if isinstance(data.get("facts"), list):
                self._consume_chunk_facts(data, chunk, doc_id, outcome)
            else:
                self._consume_legacy(data, anonymized_text, doc_id, outcome)

            for item in data.get("uncertainties") or []:
                text = str(item).strip()
                if text and text not in outcome.uncertainties:
                    outcome.uncertainties.append(text[:300])
            summary = str(data.get("summary") or "").strip()
            if summary:
                outcome.summaries.append(summary)
            if data.get("escalate") is True:
                outcome.escalate = True
            if data.get("confidence") == "low":
                outcome.escalate = True
                outcome.legacy_confidence = "low"
            if "не хватает данных" in summary.lower() or "недостаточно данных" in summary.lower():
                outcome.escalate = True

        # Обновляем известные факты для следующего фрагмента (чтобы видеть переопределения)
        for fact in outcome.facts:
            known[fact.key] = fact
        return outcome

    @staticmethod
    def _build_prompt(chunk: str, role_block: str, known: dict[str, Fact]) -> str:
        facts_lines = [f"- {key}: {fact.value}" for key, fact in sorted(known.items())]
        known_block = (
            "Уже известные факты по проекту (обезличенные, новые данные могут их переопределить):\n"
            + "\n".join(facts_lines)
            if facts_lines
            else ""
        )
        parts = [
            "Фрагмент документа (ПДн уже обезличены). Извлеки только явно подтверждённые факты.",
            role_block,
            known_block,
            f"Текст фрагмента:\n{chunk}",
            "Верни строго JSON по схеме. Для каждого факта укажи дословную цитату из фрагмента.",
        ]
        return "\n\n".join(p for p in parts if p)

    def _consume_chunk_facts(self, data: dict[str, Any], chunk: str, doc_id: str, outcome: ExtractionOutcome) -> None:
        seen: set[tuple[str, str]] = set()
        for item in data.get("facts") or []:
            if not isinstance(item, dict):
                continue
            key = normalize_key(str(item.get("key") or ""))
            value = str(item.get("value") or "").strip()
            quote = str(item.get("quote") or "").strip()
            if not is_allowed_key(key):
                continue
            if not value or value.lower() in {"не указано", "n/a"}:
                continue
            if not verify_fact({"value": value, "quote": quote}, chunk):
                outcome.uncertainties.append(f"Факт «{key}: {value}» не подтверждён цитатой из текста — требуется проверка")
                outcome.escalate = True
                continue
            if key == "request.subject":
                low = value.lower()
                if any(x in low for x in ("доставк", "самовывоз", "адрес")):
                    outcome.uncertainties.append(f"«{value}» похоже на условие/логистику, а не предмет запроса — требуется проверка")
                    outcome.escalate = True
                    continue
            confidence = str(item.get("confidence") or "high")
            kind = str(item.get("kind") or "fact")
            role = str(item.get("role") or "client")
            if role not in {"client", "manager", "system"}:
                role = "client"
            dedup = (key, value.lower())
            if dedup in seen:
                continue
            seen.add(dedup)

            # Неуверенные, но процитированные факты сохраняем как uncertain:
            # менеджер должен увидеть их и уточнить, а не потерять.
            if kind == "question":
                outcome.uncertainties.append(f"Вопрос без подтверждённого ответа «{key}: {value}» — требуется уточнение")
                outcome.escalate = True
                continue
            if confidence == "low" or kind == "uncertain":
                outcome.uncertainties.append(f"Неуверенный факт «{key}: {value}» — требуется уточнение у клиента")
                outcome.escalate = True
                outcome.facts.append(
                    Fact(
                        key=key,
                        value=value,
                        source_doc=doc_id,
                        line_no=0,
                        quote=quote[:300],
                        role=role,
                        kind="uncertain",
                        confidence="low",
                    )
                )
                continue

            outcome.facts.append(
                Fact(
                    key=key,
                    value=value,
                    source_doc=doc_id,
                    line_no=0,
                    quote=quote[:300],
                    role=role,
                    kind=kind if kind in {"fact", "decision", "override"} else "fact",
                    confidence=confidence if confidence in {"high", "medium"} else "medium",
                )
            )

    def _consume_legacy(self, data: dict[str, Any], full_text: str, doc_id: str, outcome: ExtractionOutcome) -> None:
        """Обратная совместимость со старым 7-ключевым форматом ответа (моки/старые промпты)."""
        fields = data.get("fields") if isinstance(data.get("fields"), dict) else {}
        for raw_key, raw_value in fields.items():
            key = normalize_key(str(raw_key))
            value = str(raw_value or "").strip()
            if not is_allowed_key(key) or not value:
                continue
            outcome.legacy_fields[str(raw_key)] = value
            # В журнал попадают только действительно подтверждённые текстом значения.
            if verify_fact({"value": value, "quote": value}, full_text):
                outcome.facts.append(
                    Fact(key=key, value=value, source_doc=doc_id, line_no=0, quote=value[:300])
                )
        outcome.legacy_intent = str(data.get("intent") or "")
        outcome.legacy_priority = str(data.get("priority") or "medium")
        outcome.legacy_next_action = str(data.get("next_action") or "")
        outcome.legacy_confidence = str(data.get("confidence") or "high")


def dedupe_facts(facts: Iterable[Fact]) -> list[Fact]:
    seen: set[tuple[str, str]] = set()
    out: list[Fact] = []
    for fact in facts:
        key = (fact.key, fact.value.lower())
        if key not in seen:
            seen.add(key)
            out.append(fact)
    return out
