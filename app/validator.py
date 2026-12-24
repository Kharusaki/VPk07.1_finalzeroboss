"""Валидация ответа LLM по JSON Schema."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator


@dataclass(frozen=True)
class ValidationOutcome:
    result: dict[str, Any] | None
    status: str  # "ok" | "schema_error"
    errors: list[str]


class OutputValidator:
    def __init__(self, schema_path: Path | None = None) -> None:
        path = schema_path or (
            Path(__file__).resolve().parent.parent / "schemas" / "llm_output.schema.json"
        )
        schema = json.loads(path.read_text(encoding="utf-8"))
        self._validator = Draft202012Validator(schema)

    @staticmethod
    def _strip_code_fence(raw: str) -> str:
        match = re.match(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", raw, re.DOTALL | re.IGNORECASE)
        return match.group(1) if match else raw.strip()

    def validate(self, raw: str) -> ValidationOutcome:
        cleaned = self._strip_code_fence(raw)
        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            return ValidationOutcome(
                result=None,
                status="schema_error",
                errors=[f"Невалидный JSON: {exc.msg} (позиция {exc.pos})"],
            )

        if not isinstance(data, dict):
            return ValidationOutcome(
                result=None,
                status="schema_error",
                errors=["Ожидался JSON-объект"],
            )

        errors = [
            f"{'/'.join(str(part) for part in error.absolute_path) or '<root>'}: {error.message}"
            for error in self._validator.iter_errors(data)
        ]
        if errors:
            return ValidationOutcome(result=data, status="schema_error", errors=errors[:5])
        return ValidationOutcome(result=data, status="ok", errors=[])
