"""Память обработанных документов: сводки + полнотекстовый поиск SQLite FTS5.

В индексе хранится только анонимизированный текст и ответ результата LLM.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .compat import get_morph_analyzer
from .storage import Database

_MORPH: Any = None


def _lemmatize(text: str) -> str:
    """Лемматизирует текст для FTS5: «подшипников» и «подшипники» ищутся одинаково."""
    global _MORPH
    tokens = re.findall(r"<[A-Z_]+_\d+>|\d+(?:[.,]\d+)?|[^\W_]+", text.lower(), flags=re.UNICODE)
    if not tokens:
        return ""
    if _MORPH is None:
        _MORPH = get_morph_analyzer()
    out: list[str] = []
    for tok in tokens:
        if tok.startswith("<") or tok[0].isdigit():
            out.append(tok)
            continue
        if _MORPH is not None:
            try:
                tok = _MORPH.parse(tok)[0].normal_form
            except Exception:
                pass
        out.append(tok)
    return " ".join(out)


class DocumentMemory:
    def __init__(self, database: Database) -> None:
        self._database = database

    def remember(self, doc_id: str, result: dict[str, Any], anonymized_text: str, project_id: str | None = None) -> int:
        fields = result.get("fields")
        parts = [anonymized_text, str(result.get("next_action") or ""), str(result.get("summary") or "")]
        if isinstance(fields, dict):
            parts.extend(f"{k}: {v}" for k, v in fields.items())
        search_text = _lemmatize("\n".join(part for part in parts if part))
        return self._database.insert_memory(
            doc_id=doc_id,
            summary=str(result.get("summary") or ""),
            search_text=search_text,
            intent=str(result.get("intent") or ""),
            priority=str(result.get("priority") or "medium"),
            result=result,
            project_id=project_id,
        )

    def search(self, query: str, limit: int = 20, project_id: str | None = None) -> list[dict[str, Any]]:
        self._backfill_from_results_if_empty(project_id)
        hits: list[dict[str, Any]] = []
        match = self._safe_match(query)
        if match:
            try:
                hits = self._database.search_memory(match, limit, project_id=project_id)
            except Exception:
                hits = []
        # Fallback: если FTS не нашёл (часто для русской морфологии/коротких форм) — простой LIKE/скан по recent
        if not hits:
            hits = self._fallback_like_search(query, limit=limit, project_id=project_id)
        for hit in hits:
            raw = hit.pop("result_json", None)
            if raw:
                try:
                    hit["result"] = json.loads(raw)
                except Exception:
                    hit["result"] = {}
            elif "result" not in hit:
                hit["result"] = {}
        return hits

    def _backfill_from_results_if_empty(self, project_id: str | None) -> None:
        """Одноразовая подстройка: если память пуста, но есть результаты обработки — индексируем их."""
        try:
            existing = self._database.list_memory(limit=1, project_id=project_id)
            if existing:
                return
            rows = self._database.list_processing_results(limit=500, project_id=project_id)
            if not rows:
                return
            for row in rows:
                result = row.get("result") or {}
                doc_id = str(row.get("doc_id") or "")
                # В search_text кладём summary/fields/next_action; исходный текст может быть недоступен, но этого достаточно для MVP.
                self.remember(doc_id=doc_id, result=result, anonymized_text=str(result.get("summary") or ""), project_id=row.get("project_id") or project_id)
        except Exception:
            return

    def recent(self, limit: int = 20, project_id: str | None = None) -> list[dict[str, Any]]:
        return self._database.list_memory(limit, project_id=project_id)

    def _fallback_like_search(self, query: str, limit: int, project_id: str | None) -> list[dict[str, Any]]:
        q = (query or "").lower().strip()
        tokens = [tok.lower() for tok in re.findall(r"[^\W_]+", q, flags=re.UNICODE) if len(tok) >= 2]
        if not q:
            return []
        synonyms = {
            "телефон": ["телефон", "номер", "phone", "мобильн", "сотов", "контакт"],
            "email": ["email", "e-mail", "почта", "мейл"],
            "имя": ["имя", "клиент", "контактное", "фио", "фамил"],
            "бюджет": ["бюджет", "цена", "стоим", "руб", "rub", "₽", "usd", "eur"],
        }
        expand = set(tokens)
        for key, vals in synonyms.items():
            if key in q or any(v in q for v in vals):
                expand.update(vals)
        rows = self._database.list_memory(limit=max(200, limit * 20), project_id=project_id)
        scored: list[tuple[int, dict[str, Any]]] = []
        for row in rows:
            hay = " ".join([
                str(row.get("doc_id", "")),
                str(row.get("summary", "")),
                str(row.get("intent", "")),
                str(row.get("search_text", "")),
                str(row.get("result_json", "")),
            ]).lower()
            score = 0
            for tok in expand:
                if tok and tok in hay:
                    score += 2 if len(tok) > 4 else 1
            if q in hay:
                score += 3
            if score > 0:
                scored.append((score, row))
        scored.sort(key=lambda x: (x[0], str(x[1].get("created_at", ""))), reverse=True)
        return [row for _, row in scored[:limit]]

    @staticmethod
    def _safe_match(query: str) -> str:
        tokens = re.findall(r"<[A-Z_]+_\d+>|[^\W_]+", query.lower(), flags=re.UNICODE)
        tokens = [t for t in tokens if len(t) >= 2 or t.startswith("<")]
        expanded: list[str] = []
        for token in tokens[:12]:
            if token not in expanded:
                expanded.append(token)
            if not token.startswith("<"):
                lemma = _lemmatize(token)
                if lemma and lemma not in expanded:
                    expanded.append(lemma)
        # OR даёт более мягкий поиск; кавычки экранируем токенизацией
        return " OR ".join(f'"{token}"' for token in expanded[:20])
