"""Тестовый набор этапа 3: память SQLite FTS5 и поиск."""

from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from app.main import app, get_memory, get_pipeline
from tests.mocks import (
    LOW_CONFIDENCE_RESULT,
    VALID_RESULT,
    build_test_stack,
    json_response,
)


class Stage3Tests(unittest.TestCase):
    def test_search_finds_only_matching_document(self) -> None:
        pipeline, _, memory = build_test_stack(json_response(VALID_RESULT))
        pipeline.process("s3-router", "Оптимизируйте SEO для нашего сайта.", {})
        pipeline.process("s3-printer", "Принтер HP LaserJet не печатает.", {})

        router_hits = memory.search("Оптимизируйте")
        self.assertEqual([hit["doc_id"] for hit in router_hits], ["s3-router"])
        printer_hits = memory.search("Принтер")
        self.assertEqual([hit["doc_id"] for hit in printer_hits], ["s3-printer"])
        self.assertEqual(memory.search("несуществующееслово"), [])
        self.assertEqual(len(memory.recent()), 2)

    def test_escalated_document_is_saved_to_memory_as_safe_result(self) -> None:
        pipeline, _, memory = build_test_stack(json_response(LOW_CONFIDENCE_RESULT))
        response = pipeline.process("s3-escalated", "Документ очень пустой.", {})
        self.assertEqual(response.status, "escalated")
        recent = memory.recent()
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]["doc_id"], "s3-escalated")

    def test_search_endpoint(self) -> None:
        pipeline, _, memory = build_test_stack(json_response(VALID_RESULT))
        app.dependency_overrides[get_pipeline] = lambda: pipeline
        app.dependency_overrides[get_memory] = lambda: memory
        try:
            client = TestClient(app)
            ingest = client.post(
                "/ingest",
                json={"doc_id": "s3-api", "text": "Поставка оборудования.", "meta": {}},
            )
            self.assertEqual(ingest.status_code, 200, ingest.text)
            found = client.get("/memory/search", params={"q": "оборудования"})
            self.assertEqual(found.status_code, 200, found.text)
            hits = found.json()
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["doc_id"], "s3-api")
            self.assertIn("result", hits[0])
        finally:
            app.dependency_overrides.clear()


if __name__ == "__main__":
    unittest.main()
