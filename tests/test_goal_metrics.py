"""Цель, отчётные метрики и переопределения в карточке менеджера (кейс 10)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.anonymizer import Anonymizer
from app.audit import AuditLog
from app.config import Settings
from app.escalation import EscalationPolicy
from app.ledger import FactJournal, parse_document_facts
from app.memory import DocumentMemory
from app.pipeline import DocumentPipeline
from app.proposal import ProposalService
from app.storage import Database, LocalStore
from app.validator import OutputValidator
from tests.mocks import StaticLLMProvider, json_response


class GoalMetricsTest(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="goal-metrics-"))
        settings = Settings(
            base_dir=root, llm_base_url="", llm_model="", llm_api_key="", api_base_url="",
            db_path=root / "storage" / "pipeline.db", documents_dir=root / "storage" / "documents",
            mappings_dir=root / "storage" / "mappings", results_dir=root / "storage" / "results",
            input_dir=root / "project", proposals_dir=root / "storage" / "proposals",
        )
        settings.ensure_dirs()
        self.db = Database(settings)
        self.db.initialize()
        self.store = LocalStore(settings)
        self.pipe = DocumentPipeline(
            anonymizer=Anonymizer(), llm=StaticLLMProvider(json_response({"facts": [], "summary": "Отчёт", "escalate": False})),
            validator=OutputValidator(), escalation=EscalationPolicy(),
            audit=AuditLog(self.db), memory=DocumentMemory(self.db), store=self.store, database=self.db,
        )

    def test_no_invented_unit_in_override(self) -> None:
        facts = parse_document_facts("Уточнение: обработано не 120, а 135 заявок.", None, "d")
        self.assertNotIn("request.quantity", {f.key for f in facts})
        metric = [f for f in facts if f.key == "request.metric.обработано_заявок"]
        self.assertEqual(len(metric), 1)
        self.assertEqual(metric[0].value, "135 заявок")
        self.assertEqual(metric[0].kind, "override")

        supply = parse_document_facts("Нужно не 2 500, а 3 600 единиц подшипников.", None, "d")
        qty = [f for f in supply if f.key == "request.quantity"]
        self.assertEqual(qty[0].value, "3 600 ед.")

    def test_case10_goal_metrics_and_card_summary(self) -> None:
        base = Path("test_inputs/10_kvartalnyy_otchet")
        for name in ("10_kvartalnyy_otchet.txt", "10_kvartalnyy_otchet_revision.txt"):
            self.pipe.process(Path(name).stem, (base / name).read_text(encoding="utf-8"), {}, project_id="case10")
        current = FactJournal(self.db).current("case10")
        self.assertEqual(current["request.goal"].value, "Нужны рекомендации по ускорению обработки и снижению доли ручных передач")
        self.assertEqual(current["request.period"].value, "II квартал")
        self.assertEqual(current["request.target"].value, "среднее время не более 20 минут")
        self.assertEqual(current["request.constraint"].value, "учитывать отдельной строкой")
        self.assertEqual(current["request.metric.обработано_заявок"].value, "135 заявок")
        self.assertEqual(current["request.metric.среднее_время_обработки"].value, "28 минут")
        self.assertEqual(current["request.metric.передано_оператору"].value, "5 заявок")
        self.assertNotIn("request.quantity", current)

        summary = ProposalService(self.db, self.store).get_state("case10").proposal["request"]["summary"]
        for expected in (
            "Нужны рекомендации по ускорению обработки и снижению доли ручных передач",
            "Период: II квартал",
            "обработано заявок: 135 заявок",
            "среднее время обработки: 28 минут",
            "передано оператору: 5 заявок",
            "Целевой показатель: среднее время не более 20 минут",
            "Правило учёта: учитывать отдельной строкой",
        ):
            self.assertIn(expected, summary)
        self.assertNotIn("шт.", summary)

    def test_internal_summary_not_leaked_to_letter(self) -> None:
        base = Path("test_inputs/10_kvartalnyy_otchet")
        for name in ("10_kvartalnyy_otchet.txt", "10_kvartalnyy_otchet_revision.txt"):
            self.pipe.process(Path(name).stem, (base / name).read_text(encoding="utf-8"), {}, project_id="case10")
        proposals = ProposalService(self.db, self.store)
        for key, value in {
            "client.contact_name": "Иван Иванов",
            "client.email": "ivan@example.com",
            "request.budget": "500 000 ₽",
            "offer.description": "Подготовим рекомендации по ускорению обработки заявок.",
            "offer.price": "500 000 ₽",
            "offer.delivery_term": "2 недели",
        }.items():
            proposals.update_field("case10", key, value)
        gen = proposals.generate("case10")
        self.assertEqual(gen["status"], "ok")
        letter = gen["markdown"]
        for forbidden in ("Текущие показатели", "135 заявок", "28 минут", "20 минут", "II квартал"):
            self.assertNotIn(forbidden, letter)
        self.assertIn("Нужны рекомендации", proposals.get_state("case10").proposal["request"]["summary"])


if __name__ == "__main__":
    unittest.main()
