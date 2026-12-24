"""Север-Уют: позиции не теряются, неопределённые эскалируются на уточнение."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from app.anonymizer import Anonymizer
from app.audit import AuditLog
from app.config import Settings
from app.escalation import EscalationPolicy
from app.ledger import FactJournal
from app.memory import DocumentMemory
from app.pipeline import DocumentPipeline
from app.proposal import ProposalService
from app.storage import Database, LocalStore
from app.validator import OutputValidator
from tests.mocks import StaticLLMProvider, json_response


class SeverItemsTest(unittest.TestCase):
    def _make(self, llm_payload: dict) -> tuple[Database, LocalStore, DocumentPipeline]:
        root = Path(tempfile.mkdtemp(prefix="sever-items-"))
        settings = Settings(
            base_dir=root, llm_base_url="", llm_model="", llm_api_key="", api_base_url="",
            db_path=root / "storage" / "pipeline.db", documents_dir=root / "storage" / "documents",
            mappings_dir=root / "storage" / "mappings", results_dir=root / "storage" / "results",
            input_dir=root / "project", proposals_dir=root / "storage" / "proposals",
        )
        settings.ensure_dirs()
        db = Database(settings)
        db.initialize()
        store = LocalStore(settings)
        pipe = DocumentPipeline(
            anonymizer=Anonymizer(), llm=StaticLLMProvider(json_response(llm_payload)),
            validator=OutputValidator(), escalation=EscalationPolicy(),
            audit=AuditLog(db), memory=DocumentMemory(db), store=store, database=db,
        )
        return db, store, pipe

    def test_uncertain_items_are_preserved_and_escalated(self) -> None:
        db, store, pipe = self._make({
            "facts": [
                {"key": "request.item.стиральный_порошок", "value": "стирального порошка до 150 штук", "quote": "давайте увеличим количество стирального порошка до 150 штук.", "kind": "decision", "confidence": "high"},
                {"key": "request.item.гель_для_стирки", "value": "Гели пока оставим по 50", "quote": "Гели пока оставим по 50.", "kind": "uncertain", "confidence": "low"},
                {"key": "request.item.одноразовая_посуда", "value": "по 100 штук каждого вида. Стаканы, тарелки, приборы", "quote": "Наверное, по 100 штук каждого вида. Стаканы, тарелки, приборы.", "kind": "uncertain", "confidence": "low"},
            ],
            "summary": "Клиент уточнил часть позиций, но состав и объёмы требуют подтверждения.",
            "escalate": True,
        })
        text = Path("project/Север-Уют.txt").read_text(encoding="utf-8")
        res = pipe.process("sever", text, {}, project_id="sever")
        self.assertEqual(res.status, "escalated")

        journal = FactJournal(db)
        current = journal.current("sever")
        pending = journal.needs_confirmation("sever")
        self.assertEqual(current["request.item.стиральный_порошок"].value, "стирального порошка до 150 штук")
        self.assertIn("request.item.гель_для_стирки", pending)
        self.assertIn("request.item.одноразовая_посуда", pending)

        state = ProposalService(db, store).get_state("sever")
        summary = state.proposal["request"]["summary"]
        self.assertIn("стирального порошка до 150 штук", summary)
        self.assertIn("Нужно уточнить по позициям", summary)
        self.assertIn("Гели пока оставим по 50", summary)
        self.assertFalse(state.ready)
        self.assertTrue(any("гель_для_стирки" in x for x in state.needs_confirmation))

    def test_delivery_not_treated_as_subject(self) -> None:
        db, store, pipe = self._make({
            "facts": [
                {"key": "request.subject", "value": "доставка до магазина", "quote": "И ещё: нам нужна доставка до магазина.", "kind": "fact", "confidence": "high"},
                {"key": "request.item.посуда", "value": "посуда — по 30–40 штук", "quote": "Может, по 30–40 штук.", "kind": "uncertain", "confidence": "low"},
            ],
            "summary": "x",
            "escalate": True,
        })
        text = Path("project/Север-Уют.txt").read_text(encoding="utf-8")
        pipe.process("sever", text, {}, project_id="sever")
        current = FactJournal(db).current("sever")
        self.assertNotIn("request.subject", current)


if __name__ == "__main__":
    unittest.main()
