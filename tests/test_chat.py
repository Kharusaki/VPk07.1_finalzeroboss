"""Тест чата по базе документов (без реального LLM)."""

from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from app.chat import ChatService
from app.main import app, get_chat, get_memory, get_pipeline
from tests.mocks import VALID_RESULT, build_test_stack, json_response


class ChatTests(unittest.TestCase):
    def test_chat_returns_answer_from_memory(self) -> None:
        pipeline, _, memory = build_test_stack(json_response(VALID_RESULT))
        pipeline.process("chat-1", "Нужно подготовить коммерческое предложение на поставку оборудования.", {})

        # ChatService с тем же мок-LLM: вернёт VALID_RESULT как текст, но нам важнее plumbing.
        # Используем отдельный мок, который возвращает человекочитаемый ответ.
        from tests.mocks import StaticLLMProvider

        chat = ChatService(memory=memory, llm=StaticLLMProvider("Для этого документа нужно подготовить коммерческое предложение."))
        result = chat.ask("Что нужно сделать?")
        self.assertFalse(result.escalated)
        self.assertIn("коммерческое", result.answer.lower())
        self.assertTrue(result.sources)

    def test_chat_no_data(self) -> None:
        _, _, memory = build_test_stack(json_response(VALID_RESULT))
        from tests.mocks import StaticLLMProvider

        chat = ChatService(memory=memory, llm=StaticLLMProvider("ответ"))
        result = chat.ask("Что известно о проекте X?")
        self.assertTrue(result.escalated)
        self.assertEqual(result.reason, "no_matching_documents")

    def test_chat_endpoint(self) -> None:
        pipeline, _, memory = build_test_stack(json_response(VALID_RESULT))
        from tests.mocks import StaticLLMProvider

        chat = ChatService(memory=memory, llm=StaticLLMProvider("Нужно подготовить КП."))
        app.dependency_overrides[get_pipeline] = lambda: pipeline
        app.dependency_overrides[get_memory] = lambda: memory
        app.dependency_overrides[get_chat] = lambda: chat
        try:
            client = TestClient(app)
            ingest = client.post(
                "/ingest",
                json={"doc_id": "chat-api", "text": "Нужно подготовить КП на оборудование.", "meta": {}},
            )
            self.assertEqual(ingest.status_code, 200, ingest.text)
            resp = client.post("/chat", json={"question": "Что нужно сделать по документу?"})
            self.assertEqual(resp.status_code, 200, resp.text)
            data = resp.json()
            self.assertIn("answer", data)
            self.assertIn("sources", data)
        finally:
            app.dependency_overrides.clear()


if __name__ == "__main__":
    unittest.main()
