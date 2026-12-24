"""Самопроверки Этапа 5: генератор 10 тестовых входов."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from generate_test_inputs import TestInputGenerator


class Stage5Tests(unittest.TestCase):
    def test_generates_ten_unique_inputs(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="test-inputs-"))
        paths = TestInputGenerator().generate(root)
        self.assertEqual(len(paths), 10)
        self.assertEqual(len({path.stem for path in paths}), 10)
        for index, path in enumerate(paths, start=1):
            self.assertTrue(path.parent.name.startswith(f"{index:02d}_"))
            self.assertTrue(path.exists())
            self.assertTrue(path.read_text(encoding="utf-8").strip())

    def test_json_case_and_idempotency(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="test-inputs-"))
        first = TestInputGenerator().generate(root)
        second = TestInputGenerator().generate(root)
        self.assertEqual(first, second)

        data = json.loads((root / "05_zakupka_printerov" / "05_zakupka_printerov.json").read_text(encoding="utf-8"))
        self.assertIn("text", data)
        self.assertIn("meta", data)
        pii = (root / "04_zayavka_s_pdn" / "04_zayavka_s_pdn.txt").read_text(encoding="utf-8")
        self.assertIn("ivan.petrov@example.com", pii)


if __name__ == "__main__":
    unittest.main()
