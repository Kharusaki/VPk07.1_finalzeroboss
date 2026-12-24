"""Проверка дружелюбного письма клиенту и эскалации на проверку описания."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.anonymizer import Anonymizer
from app.audit import AuditLog
from app.config import Settings
from app.escalation import EscalationPolicy
from app.memory import DocumentMemory
from app.pipeline import DocumentPipeline
from app.proposal import ProposalService
from app.storage import Database, LocalStore
from app.validator import OutputValidator
from tests.mocks import StaticLLMProvider, json_response


class FriendlyLetterTest(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="letter-test-"))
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
            anonymizer=Anonymizer(), llm=StaticLLMProvider(json_response({"facts": []})),
            validator=OutputValidator(), escalation=EscalationPolicy(),
            audit=AuditLog(db), memory=DocumentMemory(db), store=store, database=db,
        )
        pipe.process(
            "dialog",
            "Клиент: Игорь Валерьевич, нужны подшипники, 3 600 ед., бюджет 4–6 млн руб., срок до 15 марта. "
            "Отправьте на Kosygin@mail.ru.",
            {},
            project_id="p",
        )
        self.proposals = ProposalService(db, store)

    def test_description_prefill_requires_manager_review(self) -> None:
        self.proposals.update_field("p", "offer.price", "5 200 000 ₽")
        self.proposals.update_field("p", "offer.delivery_term", "до 10 марта")
        state = self.proposals.get_state("p")
        self.assertFalse(state.ready)
        self.assertEqual(state.review_required, ["offer.description"])
        gen = self.proposals.generate("p")
        self.assertEqual(gen["status"], "escalated")
        self.assertIn("реальные возможности", gen["message"])

    def test_letter_is_friendly_and_uses_our_term(self) -> None:
        for key, value in {
            "offer.price": "5 200 000 ₽",
            "offer.delivery_term": "до 10 марта",
            "offer.description": "Поставим 3 600 ед. подшипников до 10 марта.",
        }.items():
            self.proposals.update_field("p", key, value)
        gen = self.proposals.generate("p")
        self.assertEqual(gen["status"], "ok")
        letter = gen["markdown"]
        self.assertIn("Здравствуйте, Игорь Валерьевич!", letter)
        self.assertIn("Рады предложить вам свои услуги.", letter)
        self.assertIn("Наше предложение по цене 5 200 000 ₽, срок до 10 марта.", letter)
        self.assertIn("заключения договора", letter)
        self.assertIn("Поставим 3 600 ед. подшипников до 10 марта.", letter)
        low = letter.lower()
        for forbidden in ("кп", "коммерческое предложение", "до 15 марта", "4–6 млн", "желаемый бюджет"):
            self.assertNotIn(forbidden, low)


if __name__ == "__main__":
    unittest.main()
