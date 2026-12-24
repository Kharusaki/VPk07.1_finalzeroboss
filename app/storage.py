from __future__ import annotations

import csv
import hashlib
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Settings


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", value)[:80] or "document"


def normalize_text_for_dedup(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def text_hash(text: str) -> str:
    return hashlib.sha256(normalize_text_for_dedup(text).encode("utf-8")).hexdigest()


class LocalStore:
    """Локальное хранение: файлы документов, результатов, КП."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._projects_dir = self._settings.base_dir / "projects"
        self._projects_dir.mkdir(parents=True, exist_ok=True)

    def project_dir(self, project_id: str) -> Path:
        p = self._projects_dir / _safe_name(project_id)
        (p / "inputs").mkdir(parents=True, exist_ok=True)
        (p / "outputs").mkdir(parents=True, exist_ok=True)
        return p

    def save_document(
        self,
        doc_id: str,
        original_text: str,
        anonymized_text: str,
        mapping: dict[str, str],
        project_id: str | None = None,
        source_filename: str | None = None,
    ) -> dict[str, str]:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        name = f"{stamp}_{_safe_name(doc_id)}_{uuid.uuid4().hex[:6]}"

        original_path = self._settings.documents_dir / f"{name}.original.txt"
        anonymized_path = self._settings.documents_dir / f"{name}.anonymized.txt"
        mapping_path = self._settings.mappings_dir / f"{name}.mapping.json"

        original_path.write_text(original_text, encoding="utf-8")
        anonymized_path.write_text(anonymized_text, encoding="utf-8")
        mapping_path.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")

        project_original = None
        if project_id:
            pdir = self.project_dir(project_id)
            safe_src = _safe_name(source_filename or doc_id)
            ext = Path(source_filename or "").suffix or ".txt"
            if not safe_src.endswith(ext):
                safe_src = safe_src + ext
            project_original = pdir / "inputs" / f"{stamp}_{safe_src}"
            # Сохраняем исходный текст/выгрузку как файл проекта (для проверки менеджером)
            project_original.write_text(original_text, encoding="utf-8")

        return {
            "original": str(original_path.relative_to(self._settings.base_dir)),
            "anonymized": str(anonymized_path.relative_to(self._settings.base_dir)),
            "mapping": str(mapping_path.relative_to(self._settings.base_dir)),
            "project_original": str(project_original.relative_to(self._settings.base_dir)) if project_original else "",
        }

    def save_result(
        self,
        doc_id: str,
        result: dict[str, Any],
        anonymized_text: str,
        status: str,
        reason: str | None = None,
        project_id: str | None = None,
    ) -> str:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        name = f"{stamp}_{_safe_name(doc_id)}_{uuid.uuid4().hex[:6]}.result.json"
        path = self._settings.results_dir / name
        payload = {
            "doc_id": doc_id,
            "project_id": project_id,
            "status": status,
            "reason": reason,
            "created_at": _utc_now(),
            "result": result,
            "anonymized_text": anonymized_text,
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(path.relative_to(self._settings.base_dir))

    def export_results_csv(self, rows: list[dict[str, Any]]) -> str:
        path = self._settings.results_dir / "results.csv"
        fieldnames = [
            "id", "created_at", "project_id", "doc_id", "status", "reason",
            "intent", "priority", "confidence", "escalate", "summary", "next_action", "fields_json", "result_json_path",
        ]
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                result = row.get("result") or {}
                writer.writerow({
                    "id": row.get("id", ""),
                    "created_at": row.get("created_at", ""),
                    "project_id": row.get("project_id", ""),
                    "doc_id": row.get("doc_id", ""),
                    "status": row.get("status", ""),
                    "reason": row.get("reason", ""),
                    "intent": result.get("intent", ""),
                    "priority": result.get("priority", ""),
                    "confidence": result.get("confidence", ""),
                    "escalate": result.get("escalate", ""),
                    "summary": result.get("summary", ""),
                    "next_action": result.get("next_action", ""),
                    "fields_json": json.dumps(result.get("fields", {}), ensure_ascii=False),
                    "result_json_path": row.get("result_json_path", ""),
                })
        return str(path.relative_to(self._settings.base_dir))

    def save_proposal(self, project_id: str, proposal: dict[str, Any], markdown: str) -> dict[str, str]:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        name = f"{stamp}_{_safe_name(project_id)}_{uuid.uuid4().hex[:6]}"
        json_path = self._settings.proposals_dir / f"{name}.proposal.json"
        md_path = self._settings.proposals_dir / f"{name}.proposal.md"
        json_path.write_text(json.dumps(proposal, ensure_ascii=False, indent=2), encoding="utf-8")
        md_path.write_text(markdown, encoding="utf-8")
        return {
            "json_path": str(json_path.relative_to(self._settings.base_dir)),
            "md_path": str(md_path.relative_to(self._settings.base_dir)),
        }


class Database:
    """SQLite: проекты, документы, аудит, память, результаты, КП."""

    def __init__(self, settings: Settings) -> None:
        self._path = settings.db_path

    def initialize(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doc_id TEXT NOT NULL,
                    project_id TEXT,
                    original_path TEXT NOT NULL,
                    anonymized_path TEXT NOT NULL,
                    mapping_path TEXT NOT NULL,
                    meta TEXT NOT NULL DEFAULT '{}',
                    text_hash TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doc_id TEXT NOT NULL,
                    project_id TEXT,
                    input_text TEXT NOT NULL,
                    anonymized_text TEXT,
                    output_json TEXT,
                    raw_response TEXT,
                    status TEXT NOT NULL,
                    error TEXT,
                    reason TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS processing_results (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    audit_id INTEGER,
                    project_id TEXT,
                    doc_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    reason TEXT,
                    result_json TEXT NOT NULL,
                    result_json_path TEXT,
                    deduplicated INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS document_memory (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doc_id TEXT NOT NULL,
                    project_id TEXT,
                    summary TEXT NOT NULL,
                    intent TEXT NOT NULL DEFAULT '',
                    priority TEXT NOT NULL DEFAULT 'medium',
                    result_json TEXT NOT NULL,
                    search_text TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS proposal_state (
                    project_id TEXT PRIMARY KEY,
                    proposal_json TEXT NOT NULL,
                    ready INTEGER NOT NULL DEFAULT 0,
                    manual_fields TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS proposal_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    proposal_json TEXT NOT NULL,
                    json_path TEXT,
                    md_path TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            # lightweight migrations for existing DBs
            self._ensure_columns(conn, "documents", {"project_id": "TEXT", "text_hash": "TEXT"})
            self._ensure_columns(conn, "audit_log", {"project_id": "TEXT", "anonymized_text": "TEXT", "raw_response": "TEXT", "reason": "TEXT"})
            self._ensure_columns(conn, "document_memory", {"project_id": "TEXT", "search_text": "TEXT"})
            self._ensure_columns(conn, "proposal_state", {"manual_fields": "TEXT NOT NULL DEFAULT '{}'"})

            # indexes after migrations
            conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_doc_id ON documents(doc_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_project ON documents(project_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_doc_id ON audit_log(doc_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_project ON audit_log(project_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_results_project ON processing_results(project_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_results_doc ON processing_results(doc_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_memory_doc_id ON document_memory(doc_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_memory_project ON document_memory(project_id)")

            self._ensure_fts(conn)

    def _ensure_fts(self, conn: sqlite3.Connection) -> None:
        # Rebuild FTS if schema is outdated (missing project_id)
        needs_rebuild = False
        try:
            cols = [row[1] for row in conn.execute("PRAGMA table_info(document_memory_fts)").fetchall()]
            if cols and "project_id" not in cols:
                needs_rebuild = True
        except Exception:
            needs_rebuild = True
        if needs_rebuild:
            conn.execute("DROP TABLE IF EXISTS document_memory_fts")
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS document_memory_fts USING fts5(
                summary, search_text, doc_id UNINDEXED, project_id UNINDEXED,
                tokenize='unicode61'
            )
            """
        )
        if needs_rebuild:
            rows = conn.execute(
                "SELECT id, doc_id, project_id, summary, search_text FROM document_memory"
            ).fetchall()
            for row in rows:
                conn.execute(
                    "INSERT INTO document_memory_fts(rowid, summary, search_text, doc_id, project_id) VALUES(?,?,?,?,?)",
                    (row["id"], row["summary"], row["search_text"] or "", row["doc_id"], row["project_id"] or ""),
                )

    # projects
    def create_project(self, name: str, project_id: str | None = None) -> dict[str, Any]:
        pid = project_id or f"prj_{uuid.uuid4().hex[:10]}"
        row = {"project_id": pid, "name": name.strip(), "status": "active", "created_at": _utc_now()}
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO projects(project_id, name, status, created_at) VALUES(?,?,?,?)",
                (row["project_id"], row["name"], row["status"], row["created_at"]),
            )
        return row

    def list_projects(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE project_id=?", (project_id,)).fetchone()
        return dict(row) if row else None

    def ensure_project(self, project_id: str, name: str | None = None) -> dict[str, Any]:
        existing = self.get_project(project_id)
        if existing:
            return existing
        return self.create_project(name=name or project_id, project_id=project_id)

    # documents
    def insert_document(self, doc_id: str, paths: dict[str, str], meta: dict[str, Any], project_id: str | None = None, content_hash: str | None = None) -> int:
        # сохраняем project_original в meta, чтобы легко открыть исходник по проекту
        if paths.get("project_original"):
            meta = {**meta, "project_original": paths["project_original"]}
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO documents (doc_id, project_id, original_path, anonymized_path, mapping_path, meta, text_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (doc_id, project_id, paths["original"], paths["anonymized"], paths["mapping"], json.dumps(meta, ensure_ascii=False), content_hash, _utc_now()),
            )
            return int(cur.lastrowid)

    def list_documents(self, project_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        q = "SELECT * FROM documents WHERE 1=1"
        params: list[Any] = []
        if project_id:
            q += " AND project_id=?"; params.append(project_id)
        q += " ORDER BY id DESC LIMIT ?"; params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(q, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["meta"] = json.loads(d.get("meta") or "{}")
            except Exception:
                d["meta"] = {}
            out.append(d)
        return out

    def get_document(self, document_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        try:
            d["meta"] = json.loads(d.get("meta") or "{}")
        except Exception:
            d["meta"] = {}
        return d

    def find_duplicate(self, project_id: str | None, content_hash: str) -> dict[str, Any] | None:
        if not project_id:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE project_id=? AND text_hash=? ORDER BY id DESC LIMIT 1",
                (project_id, content_hash),
            ).fetchone()
        return dict(row) if row else None

    # audit
    def insert_audit(self, doc_id: str, input_text: str, anonymized_text: str, output_json: str | None, raw_response: str | None, status: str, error: str | None, reason: str | None, project_id: str | None = None) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO audit_log (doc_id, project_id, input_text, anonymized_text, output_json, raw_response, status, error, reason, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (doc_id, project_id, input_text, anonymized_text, output_json, raw_response, status, error, reason, _utc_now()),
            )
            return int(cur.lastrowid)

    def list_audit(self, limit: int = 50, doc_id: str | None = None, project_id: str | None = None) -> list[dict[str, Any]]:
        q = "SELECT * FROM audit_log WHERE 1=1"
        params: list[Any] = []
        if doc_id:
            q += " AND doc_id=?"; params.append(doc_id)
        if project_id:
            q += " AND project_id=?"; params.append(project_id)
        q += " ORDER BY id DESC LIMIT ?"; params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(q, params).fetchall()
        return [dict(r) for r in rows]

    # results
    def insert_processing_result(self, *, audit_id: int | None, project_id: str | None, doc_id: str, status: str, reason: str | None, result: dict[str, Any], result_json_path: str | None, deduplicated: bool = False) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO processing_results (audit_id, project_id, doc_id, status, reason, result_json, result_json_path, deduplicated, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (audit_id, project_id, doc_id, status, reason, json.dumps(result, ensure_ascii=False), result_json_path, 1 if deduplicated else 0, _utc_now()),
            )
            return int(cur.lastrowid)

    def list_processing_results(self, limit: int = 100, project_id: str | None = None) -> list[dict[str, Any]]:
        q = "SELECT * FROM processing_results WHERE 1=1"
        params: list[Any] = []
        if project_id:
            q += " AND project_id=?"; params.append(project_id)
        q += " ORDER BY id DESC LIMIT ?"; params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(q, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["result"] = json.loads(d.pop("result_json"))
            except Exception:
                d["result"] = {}
            out.append(d)
        return out

    # memory
    def insert_memory(self, doc_id: str, summary: str, search_text: str, intent: str, priority: str, result: dict[str, Any], project_id: str | None = None) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO document_memory (doc_id, project_id, summary, intent, priority, result_json, search_text, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (doc_id, project_id, summary, intent, priority, json.dumps(result, ensure_ascii=False), search_text, _utc_now()),
            )
            memory_id = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO document_memory_fts (rowid, summary, search_text, doc_id, project_id) VALUES (?, ?, ?, ?, ?)",
                (memory_id, summary, search_text, doc_id, project_id or ""),
            )
        return memory_id

    def search_memory(self, match: str, limit: int, project_id: str | None = None) -> list[dict[str, Any]]:
        where = "document_memory_fts MATCH ?"
        params: list[Any] = [match]
        if project_id:
            where += " AND m.project_id=?"
            params.append(project_id)
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT m.doc_id, m.project_id, m.summary, m.intent, m.priority, m.result_json, m.created_at,
                       snippet(document_memory_fts, 0, '<', '>', ':', 8) AS snippet,
                       bm25(document_memory_fts) AS score
                FROM document_memory_fts
                JOIN document_memory AS m ON m.id = document_memory_fts.rowid
                WHERE {where}
                ORDER BY score, m.id DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def list_memory(self, limit: int, project_id: str | None = None) -> list[dict[str, Any]]:
        q = "SELECT doc_id, project_id, summary, intent, priority, result_json, search_text, created_at FROM document_memory"
        params: list[Any] = []
        if project_id:
            q += " WHERE project_id=?"; params.append(project_id)
        q += " ORDER BY id DESC LIMIT ?"; params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(q, params).fetchall()
        return [dict(r) for r in rows]

    # proposal state
    def get_proposal_state(self, project_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT proposal_json FROM proposal_state WHERE project_id=?", (project_id,)).fetchone()
        if not row:
            return None
        try:
            return json.loads(row["proposal_json"])
        except Exception:
            return None

    def get_proposal_manual_fields(self, project_id: str) -> dict[str, Any]:
        """Ручные правки менеджера (хранятся отдельно от пересобираемого черновика)."""
        with self._connect() as conn:
            row = conn.execute("SELECT manual_fields FROM proposal_state WHERE project_id=?", (project_id,)).fetchone()
        if not row:
            return {}
        try:
            data = json.loads(row["manual_fields"] or "{}")
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def upsert_proposal_state(
        self,
        project_id: str,
        proposal: dict[str, Any],
        ready: bool,
        manual_fields: dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as conn:
            if manual_fields is None:
                conn.execute(
                    """
                    INSERT INTO proposal_state(project_id, proposal_json, ready, updated_at)
                    VALUES(?,?,?,?)
                    ON CONFLICT(project_id) DO UPDATE SET proposal_json=excluded.proposal_json, ready=excluded.ready, updated_at=excluded.updated_at
                    """,
                    (project_id, json.dumps(proposal, ensure_ascii=False), 1 if ready else 0, _utc_now()),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO proposal_state(project_id, proposal_json, ready, manual_fields, updated_at)
                    VALUES(?,?,?,?,?)
                    ON CONFLICT(project_id) DO UPDATE SET
                        proposal_json=excluded.proposal_json,
                        ready=excluded.ready,
                        manual_fields=excluded.manual_fields,
                        updated_at=excluded.updated_at
                    """,
                    (project_id, json.dumps(proposal, ensure_ascii=False), 1 if ready else 0,
                     json.dumps(manual_fields, ensure_ascii=False), _utc_now()),
                )

    def insert_proposal_version(self, project_id: str, proposal: dict[str, Any], json_path: str | None, md_path: str | None) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO proposal_versions(project_id, proposal_json, json_path, md_path, created_at) VALUES(?,?,?,?,?)",
                (project_id, json.dumps(proposal, ensure_ascii=False), json_path, md_path, _utc_now()),
            )
            return int(cur.lastrowid)

    def list_proposal_versions(self, project_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, project_id, json_path, md_path, created_at FROM proposal_versions WHERE project_id=? ORDER BY id DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_proposal_version(self, version_id: int, project_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, project_id, json_path, md_path, created_at, proposal_json FROM proposal_versions WHERE id=? AND project_id=?",
                (version_id, project_id),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        try:
            d["proposal_json"] = json.loads(d.get("proposal_json") or "{}")
        except Exception:
            pass
        return d

    @staticmethod
    def _ensure_columns(conn: sqlite3.Connection, table: str, definitions: dict[str, str]) -> None:
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        for name, declaration in definitions.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._path))
        conn.row_factory = sqlite3.Row
        return conn
