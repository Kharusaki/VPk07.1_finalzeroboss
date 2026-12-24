"""Тестовый набор этапа 2: схема, эскалация и журнал обработки."""

from __future__ import annotations

import json
import unittest

from fastapi.testclient import TestClient

from app.main import app, get_audit, get_pipeline
from tests.mocks import (
    LOW_CONFIDENCE_RESULT,
    VALID_RESULT,
    build_test_pipeline,
    build_test_stack,
    json_response,
)

DOCUMENT = "Заказчик просит подготовить коммерческое предложение по поставке оборудования."


class Stage2Tests(unittest.TestCase):
    def test_valid_document(self) -> None:
        pipeline = build_test_pipeline(json_response(VALID_RESULT))
        response = pipeline.process("s2-ok", DOCUMENT, {"source": "test"})
        self.assertEqual(response.status, "ok")
        self.assertFalse(response.result["escalate"])
        self.assertEqual(response.result["summary"], VALID_RESULT["summary"])
        self.assertEqual(response.result["priority"], "medium")

    def test_low_confidence_escalation(self) -> None:
        pipeline = build_test_pipeline(json_response(LOW_CONFIDENCE_RESULT))
        response = pipeline.process("s2-low", "Документ очень пустой.", {})
        self.assertEqual(response.status, "escalated")
        self.assertTrue(response.result["escalate"])
        na = response.result["next_action"].lower()
        self.assertTrue(("менеджер" in na) or ("manager" in na) or ("ручн" in na) or ("передать" in na))
        self.assertTrue(response.result["summary"])
        self.assertIn("confidence=low", response.reason)

    def test_broken_json_escalation(self) -> None:
        pipeline = build_test_pipeline("это не JSON")
        response = pipeline.process("s2-broken", DOCUMENT, {})
        self.assertEqual(response.status, "schema_error")
        self.assertTrue(response.result["escalate"])
        na = response.result["next_action"].lower()
        self.assertTrue(("менеджер" in na) or ("manager" in na) or ("ручн" in na) or ("передать" in na))

    def test_schema_violation_escalation(self) -> None:
        payload = {"summary": "есть только резюме"}
        pipeline = build_test_pipeline(json.dumps(payload, ensure_ascii=False))
        response = pipeline.process("s2-schema", DOCUMENT, {})
        self.assertEqual(response.status, "schema_error")
        self.assertTrue(response.result["escalate"])

    def test_audit_endpoint(self) -> None:
        pipeline, audit_log, _ = build_test_stack(json_response(VALID_RESULT))
        app.dependency_overrides[get_pipeline] = lambda: pipeline
        app.dependency_overrides[get_audit] = lambda: audit_log
        try:
            client = TestClient(app)
            ingest = client.post(
                "/ingest",
                json={"doc_id": "s2-audit", "text": DOCUMENT, "meta": {}},
            )
            self.assertEqual(ingest.status_code, 200, ingest.text)
            audit_id = ingest.json()["audit_id"]
            records = client.get("/audit", params={"doc_id": "s2-audit"}).json()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["id"], audit_id)
            self.assertEqual(records[0]["status"], "ok")
            self.assertIn("summary", records[0]["output_json"])
        finally:
            app.dependency_overrides.clear()


if __name__ == "__main__":
    unittest.main()
