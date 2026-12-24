"""10 приемочных сценариев MVP (mock LLM, без внешних API)."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.anonymizer import Anonymizer
from app.audit import AuditLog
from app.chat import ChatService
from app.config import Settings
from app.escalation import EscalationPolicy
from app.llm_provider import LLMProvider
from app.main import app, get_audit, get_chat, get_db, get_memory, get_pipeline, get_proposal_service
from app.memory import DocumentMemory
from app.pipeline import DocumentPipeline
from app.proposal import ProposalService
from app.storage import Database, LocalStore
from app.validator import OutputValidator


class ScriptedLLM(LLMProvider):
    def __init__(self):
        self.calls: list[dict] = []

    def complete(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
        self.calls.append({"system": system_prompt, "user": user_prompt, "temperature": temperature})
        text = user_prompt.lower()

        # Chat prompt
        if "помощник по базе обработанных документов" in system_prompt.lower() or (
            "вопрос пользователя" in text and "контекст из обработанных документов" in text
        ):
            if "бюджет" in text and "500" in text:
                return "По данным базы, ориентировочный бюджет клиента — 500 000 руб. (источник: загруженный документ)."
            return "В базе недостаточно данных для точного ответа. Уточните информацию у клиента или загрузите документ."

        # broken json case
        if "сломанный" in text:
            return "{not valid json"
        # insufficient data case
        if "мало данных" in text or "какая-то услуга" in text:
            return json.dumps({
                "intent": "неясный_запрос",
                "summary": "Недостаточно данных для подготовки КП: не указаны состав работ и контакты.",
                "priority": "medium",
                "next_action": "Передать менеджеру для уточнения данных",
                "fields": {"не_хватает": "состав работ, контакты, цена"},
                "confidence": "low",
                "escalate": True
            }, ensure_ascii=False)

        # normal extraction
        fields = {}
        if "ромаш" in text:
            fields["клиент"] = "ООО Ромашка"
        if "500" in text:
            fields["бюджет"] = "500 000 руб"
        if "crm" in text or "срм" in text:
            fields["потребность"] = "внедрение CRM"
        if "2 недели" in text or "14 дней" in text:
            fields["срок"] = "2 недели"
        if "интеграц" in text:
            fields["состав"] = "интеграция, обучение, поддержка"
        if "ivan" in text or "person_1" in text or "контакт" in text:
            fields["контакт"] = "указан в документе"
        if not fields:
            fields = {"запрос": "общее обращение"}
        return json.dumps({
            "intent": "запрос_кп",
            "summary": "Клиент запросил подготовку предложения; извлечены ключевые параметры.",
            "priority": "high" if "срочно" in text else "medium",
            "next_action": "Подготовить коммерческое предложение и уточнить недостающие данные",
            "fields": fields,
            "confidence": "high",
            "escalate": False
        }, ensure_ascii=False)


def build_stack():
    root = Path(tempfile.mkdtemp(prefix="accept10-"))
    settings = Settings(
        base_dir=root, llm_base_url="", llm_model="test", llm_api_key="",
        api_base_url="http://test", db_path=root / "storage" / "pipeline.db",
        documents_dir=root / "storage" / "documents", mappings_dir=root / "storage" / "mappings",
        results_dir=root / "storage" / "results", input_dir=root / "project", proposals_dir=root / "storage" / "proposals",
    )
    settings.ensure_dirs()
    db = Database(settings)
    db.initialize()
    store = LocalStore(settings)
    audit = AuditLog(db)
    memory = DocumentMemory(db)
    anonymizer = Anonymizer()
    llm = ScriptedLLM()
    pipe = DocumentPipeline(anonymizer=anonymizer, llm=llm, validator=OutputValidator(), escalation=EscalationPolicy(), audit=audit, memory=memory, store=store, database=db)
    chat = ChatService(memory=memory, llm=llm, anonymizer=anonymizer)
    proposals = ProposalService(database=db, store=store)
    return settings, db, pipe, audit, memory, chat, proposals, llm


class Acceptance10Tests(unittest.TestCase):
    def setUp(self):
        self.settings, self.db, self.pipe, self.audit, self.memory, self.chat, self.proposals, self.llm = build_stack()
        app.dependency_overrides[get_pipeline] = lambda: self.pipe
        app.dependency_overrides[get_audit] = lambda: self.audit
        app.dependency_overrides[get_memory] = lambda: self.memory
        app.dependency_overrides[get_chat] = lambda: self.chat
        app.dependency_overrides[get_proposal_service] = lambda: self.proposals
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_01_normal_request_ok(self):
        r = self.client.post("/ingest", json={"doc_id": "t1", "text": "Клиент ООО Ромашка просит КП на внедрение CRM. Бюджет 500 000 руб. Срок 2 недели.", "meta": {}, "project_id": "p1"})
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["status"], "ok")
        self.assertIn("intent", data["result"])
        self.assertFalse(data["result"]["escalate"])

    def test_02_transcript_extracts_fields(self):
        text = "Транскрипт звонка: менеджер обсудил с ООО Ромашка внедрение CRM, бюджет 500 000 руб, срок 14 дней, нужен контакт."
        r = self.client.post("/ingest", json={"doc_id": "t2", "text": text, "meta": {"source": "call"}, "project_id": "p1"})
        data = r.json()
        self.assertEqual(data["status"], "ok")
        self.assertTrue(data["result"]["fields"])

    def test_03_docx_upload(self):
        from docx import Document
        doc = Document()
        doc.add_paragraph("Запрос от ООО Ромашка: внедрение CRM, бюджет 500 000 руб, интеграция и обучение.")
        buf = io.BytesIO()
        doc.save(buf)
        buf.seek(0)
        r = self.client.post("/ingest", data={"doc_id": "t3", "project_id": "p1"}, files={"file": ("req.docx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "ok")

    def test_04_pii_anonymized_before_llm(self):
        text = "Контакт: Иван Петров, ivan.petrov@example.com, +7 999 123-45-67. Компания ООО Ромашка. Бюджет 500 000 руб."
        r = self.client.post("/ingest", json={"doc_id": "t4", "text": text, "meta": {}, "project_id": "p1"})
        data = r.json()
        self.assertEqual(data["status"], "ok")
        prompt = self.llm.calls[-1]["user"]
        self.assertNotIn("ivan.petrov@example.com", prompt.lower())
        self.assertNotIn("+7 999 123-45-67", prompt)
        self.assertNotIn("Иван Петров", prompt)

    def test_05_insufficient_data_escalates(self):
        r = self.client.post("/ingest", json={"doc_id": "t5", "text": "Мало данных. Нужна какая-то услуга.", "meta": {}, "project_id": "p1"})
        data = r.json()
        self.assertEqual(data["status"], "escalated")
        self.assertTrue(data["result"]["escalate"])
        self.assertEqual(data["result"]["confidence"], "low")

    def test_06_invalid_json_escalates_and_audited(self):
        r = self.client.post("/ingest", json={"doc_id": "t6", "text": "Сломанный ответ модели пожалуйста.", "meta": {}, "project_id": "p1"})
        data = r.json()
        self.assertEqual(data["status"], "schema_error")
        self.assertTrue(data["result"]["escalate"])
        audits = self.client.get("/audit", params={"project_id": "p1", "limit": 50}).json()
        self.assertTrue(any(a["doc_id"] == "t6" for a in audits))

    def test_07_chat_answers_from_memory(self):
        self.client.post("/ingest", json={"doc_id": "t7", "text": "Клиент ООО Ромашка, бюджет 500 000 руб, внедрение CRM, срок 2 недели.", "meta": {}, "project_id": "p1"})
        r = self.client.post("/chat", json={"question": "Какой бюджет у клиента?", "project_id": "p1"})
        data = r.json()
        self.assertEqual(r.status_code, 200)
        self.assertIn("500", data["answer"])

    def test_08_chat_missing_info_escalates(self):
        r = self.client.post("/chat", json={"question": "Какая юридическая форма клиента?", "project_id": "p-empty"})
        data = r.json()
        self.assertTrue(data["escalated"])

    def test_09_cp_generation_missing_fields_escalates(self):
        self.client.post("/ingest", json={"doc_id": "t9", "text": "Мало данных. Нужна какая-то услуга.", "meta": {}, "project_id": "p9"})
        r = self.client.post("/proposal/generate", json={"project_id": "p9"})
        data = r.json()
        self.assertEqual(data["status"], "escalated")
        self.assertTrue(len(data.get("missing_required", [])) > 0)

    def test_10_load_more_and_generate_cp_success(self):
        pid = "p10"
        self.client.post("/ingest", json={"doc_id": "t10a", "text": "Клиент ООО Ромашка. Контакт: Иван, ivan@example.com. Запрос: внедрение CRM для отдела продаж. Бюджет 500 000 руб. Срок 2 недели.", "meta": {}, "project_id": pid})
        updates = {
            "client.name": "ООО Ромашка",
            "request.summary": "Нужно внедрить CRM для отдела продаж, чтобы не терять заявки.",
            "offer.title": "Внедрение CRM",
            "offer.description": "Настроим CRM, интегрируем с сайтом и обучим менеджеров.",
            "offer.scope": ["Аудит процессов", "Настройка CRM", "Интеграция", "Обучение"],
            "offer.price": "500 000 руб",
            "offer.delivery_term": "2 недели",
            "value.summary": "Клиент перестанет терять заявки и увидит воронку продаж.",
            "next.action": "Согласовать состав работ и дату старта",
            "next.contact": "Менеджер проекта, +7 900 000-00-00",
        }
        for k, v in updates.items():
            rr = self.client.post("/proposal/field", json={"project_id": pid, "key": k, "value": v})
            self.assertEqual(rr.status_code, 200)
        r = self.client.post("/proposal/generate", json={"project_id": pid})
        data = r.json()
        self.assertEqual(data["status"], "ok")
        self.assertTrue(data["proposal_json_path"].endswith(".json"))
        self.assertTrue(data["proposal_md_path"].endswith(".md"))
        # can regenerate after update
        self.client.post("/proposal/field", json={"project_id": pid, "key": "request.budget", "value": "500 000 - 600 000 руб"})
        r2 = self.client.post("/proposal/generate", json={"project_id": pid})
        self.assertEqual(r2.json()["status"], "ok")


if __name__ == "__main__":
    unittest.main()
