"""Журнал обработки (аудит): вход + результат/ошибка + статус в SQLite."""

from __future__ import annotations

import json
from typing import Any

from .storage import Database


class AuditLog:
    def __init__(self, database: Database) -> None:
        self._database = database

    def log_event(
        self,
        *,
        doc_id: str,
        project_id: str | None,
        action: str,
        status: str,
        reason: str | None = None,
        input_text: str = "",
        anonymized_text: str = "",
        output_json: dict | None = None,
        raw_response: str | None = None,
        error: str | None = None,
    ) -> int:
        import json
        payload = json.dumps({"action": action, **(output_json or {})}, ensure_ascii=False)
        return self._database.insert_audit(
            doc_id=doc_id,
            input_text=input_text,
            anonymized_text=anonymized_text,
            output_json=payload,
            raw_response=raw_response,
            status=status,
            error=error,
            reason=reason,
            project_id=project_id,
        )

    def record(
        self,
        *,
        doc_id: str,
        project_id: str | None,
        input_text: str,
        anonymized_text: str,
        result: dict[str, Any] | None,
        raw_response: str | None,
        status: str,
        error: str | None = None,
        reason: str | None = None,
    ) -> int:
        output_json = json.dumps(result, ensure_ascii=False) if result is not None else None
        return self._database.insert_audit(
            doc_id=doc_id,
            project_id=project_id,
            input_text=input_text,
            anonymized_text=anonymized_text,
            output_json=output_json,
            raw_response=raw_response,
            status=status,
            error=error,
            reason=reason,
        )

    def list_records(self, limit: int = 50, doc_id: str | None = None, project_id: str | None = None) -> list[dict[str, Any]]:
        return self._database.list_audit(limit=limit, doc_id=doc_id, project_id=project_id)
