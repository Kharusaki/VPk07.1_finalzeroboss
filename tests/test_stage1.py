"""Минимальные самопроверки Этапа 1 (stdlib unittest, без лишних зависимостей)."""

from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from app.anonymizer import Anonymizer
from app.main import app, get_pipeline
from tests.mocks import VALID_RESULT, build_test_pipeline, json_response

SAMPLE = "Клиент Иван Иванович Сидоров, email ivan@example.com, тел +7 999 123-45-67."


class Stage1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        app.dependency_overrides[get_pipeline] = lambda: build_test_pipeline(json_response(VALID_RESULT))
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls) -> None:
        app.dependency_overrides.clear()

    def test_anonymizer_hides_pii_and_restores(self) -> None:
        result = Anonymizer().anonymize(SAMPLE)
        for pii in ("Иван Иванович Сидоров", "ivan@example.com", "+7 999 123-45-67"):
            self.assertNotIn(pii, result.text)
        self.assertEqual(Anonymizer.restore(result.text, result.mapping), SAMPLE)

    def test_birth_year_and_city_are_hidden(self) -> None:
        text = (
            "Иванов Иван Федорович, 1964 года рождения, город Сыктывкар. "
            "Просит оказать услугу по ии-консалтингу."
        )
        result = Anonymizer().anonymize(text)
        for leak in ("Иванов Иван Федорович", "1964", "Сыктывкар"):
            self.assertNotIn(leak, result.text)
        self.assertIn("PERSON", result.entities)
        self.assertIn("DATE_TIME", result.entities)
        self.assertIn("LOCATION", result.entities)
        self.assertEqual(Anonymizer.restore(result.text, result.mapping), text)

    def test_ingest_json(self) -> None:
        response = self.client.post(
            "/ingest",
            json={"doc_id": "t-json", "text": SAMPLE, "meta": {"source": "test"}},
        )
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["status"], "ok")
        self.assertTrue(data["mapping_path"])
        self.assertNotIn("Иван", data["anonymized_text"])

    def test_ingest_multipart(self) -> None:
        response = self.client.post(
            "/ingest",
            files={"file": ("sample.txt", SAMPLE.encode("utf-8"), "text/plain")},
            data={"doc_id": "t-file"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["doc_id"], "t-file")


if __name__ == "__main__":
    unittest.main()
