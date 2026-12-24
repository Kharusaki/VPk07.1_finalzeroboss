"""Проверка верификации единиц: синонимы разрешены, конвертация запрещена."""

from __future__ import annotations

import unittest

from app.ledger import verify_fact


class UnitVerificationTest(unittest.TestCase):
    def test_exact_unit_synonyms_pass(self) -> None:
        self.assertTrue(verify_fact({"value": "5 шт.", "quote": "нужно 5 штук"}, "нужно 5 штук"))
        self.assertTrue(verify_fact({"value": "3 600 ед.", "quote": "3 600 единиц"}, "3 600 единиц"))
        self.assertTrue(verify_fact({"value": "10 тонн", "quote": "поставка 10 т"}, "поставка 10 т"))

    def test_unit_conversion_and_substitution_rejected(self) -> None:
        self.assertFalse(verify_fact({"value": "10 000 кг", "quote": "нужно 10 тонн"}, "нужно 10 тонн"))
        self.assertFalse(verify_fact({"value": "10 кг", "quote": "нужно 10 тонн"}, "нужно 10 тонн"))
        self.assertFalse(verify_fact({"value": "5 шт.", "quote": "5 упаковок"}, "5 упаковок"))

    def test_invented_unit_rejected_bare_number_passes(self) -> None:
        self.assertFalse(verify_fact({"value": "12 шт.", "quote": "12 промышленных подшипников"}, "12 промышленных подшипников"))
        self.assertTrue(verify_fact({"value": "12", "quote": "12 промышленных подшипников"}, "12 промышленных подшипников"))


if __name__ == "__main__":
    unittest.main()
