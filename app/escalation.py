"""Правила эскалации: когда передавать человеку, а когда можно доверять ответу."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SAFE_NEXT_ACTION = "Передать менеджеру для проверки и уточнения данных у клиента"
SAFE_SUMMARY = "Автоматически обработать запрос не удалось — нужно проверить данные вручную"
INSUFFICIENT_DATA_MARKERS = ("не хватает данных", "недостаточно данных", "данных недостаточно")


@dataclass(frozen=True)
class EscalationDecision:
    escalate: bool
    reason: str
    result: dict[str, Any]
    status: str  # "ok" | "escalated" | "schema_error"


class EscalationPolicy:
    def apply(
        self,
        result: dict[str, Any] | None,
        validation_status: str,
    ) -> EscalationDecision:
        if validation_status == "schema_error" or result is None:
            return EscalationDecision(
                escalate=True,
                reason="Сервис получил некорректный ответ от ИИ. Нужна ручная проверка.",
                result=self.safe_result(result),
                status="schema_error",
            )

        reasons: list[str] = []
        if result.get("escalate") is True:
            reasons.append("ИИ отметил, что уверенности недостаточно")
        if result.get("confidence") == "low":
            reasons.append("confidence=low: низкая уверенность в результате")

        fields = result.get("fields")
        searchable = [str(result.get("summary", "")), str(result.get("next_action", ""))]
        if isinstance(fields, dict):
            searchable.extend(str(value) for value in fields.values())
        joined = " ".join(searchable).lower()
        if any(marker in joined for marker in INSUFFICIENT_DATA_MARKERS):
            reasons.append("в запросе не хватает данных")

        if reasons:
            return EscalationDecision(
                escalate=True,
                reason="; ".join(reasons),
                result=self.safe_result(result),
                status="escalated",
            )
        return EscalationDecision(escalate=False, reason="", result=result, status="ok")

    @staticmethod
    def safe_result(result: dict[str, Any] | None) -> dict[str, Any]:
        """Возвращает безопасный результат, совместимый со схемой."""
        base = result if isinstance(result, dict) else {}
        raw_fields = base.get("fields")
        fields = (
            {str(key): str(value) for key, value in raw_fields.items()}
            if isinstance(raw_fields, dict)
            else {}
        )
        priority = base.get("priority")
        summary = str(base.get("summary") or "").strip()
        if not summary or summary.lower() in {"нужна ручная проверка", "need manual review"}:
            summary = SAFE_SUMMARY
        next_action = str(base.get("next_action") or "").strip()
        if next_action and next_action.lower() not in {"нужна ручная проверка", "need manual review"}:
            next_action = f"{SAFE_NEXT_ACTION}: {next_action}"
        else:
            next_action = SAFE_NEXT_ACTION
        return {
            "intent": str(base.get("intent") or "Нужна ручная проверка"),
            "summary": summary,
            "priority": priority if priority in {"low", "medium", "high"} else "medium",
            "next_action": next_action,
            "fields": fields,
            "confidence": "low",
            "escalate": True,
        }
