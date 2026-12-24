"""Конфигурация проекта. Данные и секреты читаются только из окружения/.env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    base_dir: Path
    llm_base_url: str
    llm_model: str
    llm_api_key: str
    api_base_url: str
    db_path: Path
    documents_dir: Path
    mappings_dir: Path
    results_dir: Path
    input_dir: Path
    proposals_dir: Path
    llm_reasoning_effort: str = ""

    @classmethod
    def load(cls) -> "Settings":
        base = Path(__file__).resolve().parent.parent
        return cls(
            base_dir=base,
            llm_base_url=os.getenv("OPENAI_BASE_URL", "https://api.proxyapi.ru/v1").rstrip("/"),
            llm_model=os.getenv("DEFAULT_MODEL", "openai/gpt-4.1-mini"),
            llm_api_key=os.getenv("PROXY_API_KEY") or os.getenv("OPENAI_API_KEY", ""),
            llm_reasoning_effort=os.getenv("LLM_REASONING_EFFORT", "").strip(),
            api_base_url=os.getenv("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/"),
            db_path=base / os.getenv("PIPELINE_DB_PATH", "storage/pipeline.db"),
            documents_dir=base / os.getenv("DOCUMENTS_DIR", "storage/documents"),
            mappings_dir=base / os.getenv("MAPPINGS_DIR", "storage/mappings"),
            results_dir=base / os.getenv("RESULTS_DIR", "storage/results"),
            input_dir=base / os.getenv("INPUT_DIR", "project"),
            proposals_dir=base / os.getenv("PROPOSALS_DIR", "storage/proposals"),
        )

    def ensure_dirs(self) -> None:
        """Создаёт каталоги локального хранения."""
        for path in (
            self.db_path.parent,
            self.documents_dir,
            self.mappings_dir,
            self.results_dir,
            self.input_dir,
            self.proposals_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
