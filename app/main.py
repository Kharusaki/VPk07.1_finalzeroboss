"""FastAPI-приложение. Единый HTTP-интерфейс для обработки документов и КП."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import ValidationError

from .anonymizer import Anonymizer
from .audit import AuditLog
from .chat import ChatService
from .config import Settings
from .doc_parser import SUPPORTED_EXTENSIONS, extract_text_from_file
from .escalation import EscalationPolicy
from .llm_provider import ProxyAPIProvider
from .memory import DocumentMemory
from .models import (
    ChatRequest,
    ChatResponse,
    ChatSource,
    HealthResponse,
    IngestRequest,
    IngestResponse,
    MemoryEntry,
    MemoryHit,
    ProjectCreateRequest,
    ProjectInfo,
    ProposalFieldUpdate,
    ProposalGenerateRequest,
)
from .pipeline import DocumentPipeline
from .project_mappings import load_project_mapping, merge_document_mappings
from .proposal import ProposalService
from .storage import Database, LocalStore
from .validator import OutputValidator

settings = Settings.load()
settings.ensure_dirs()

database = Database(settings)
database.initialize()
store = LocalStore(settings)
audit = AuditLog(database)
memory = DocumentMemory(database)
anonymizer = Anonymizer()
llm = ProxyAPIProvider(
    base_url=settings.llm_base_url,
    model=settings.llm_model,
    api_key=settings.llm_api_key,
    reasoning_effort=settings.llm_reasoning_effort,
)
pipeline = DocumentPipeline(
    anonymizer=anonymizer,
    llm=llm,
    validator=OutputValidator(),
    escalation=EscalationPolicy(),
    audit=audit,
    memory=memory,
    store=store,
    database=database,
)
chat_service = ChatService(memory=memory, llm=llm, anonymizer=anonymizer, database=database, settings=settings)
proposal_service = ProposalService(database=database, store=store)

app = FastAPI(title="Document Processing Pipeline", version="0.5.0")


def get_pipeline() -> DocumentPipeline:
    return pipeline


def get_audit() -> AuditLog:
    return audit


def get_memory() -> DocumentMemory:
    return memory


def get_chat() -> ChatService:
    return chat_service


def get_proposal_service() -> ProposalService:
    return proposal_service


def get_db() -> Database:
    return database


def _parse_json_body(body: Any) -> tuple[str, str, dict[str, Any], str | None]:
    try:
        payload = IngestRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc
    return payload.doc_id, payload.text, payload.meta, payload.project_id


async def _parse_multipart(request: Request) -> tuple[str, str, dict[str, Any], str | None]:
    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "filename"):
        raise HTTPException(status_code=400, detail="Передайте поле 'file' с файлом (.txt/.md/.json/.docx)")

    filename = upload.filename or "document.txt"
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        if suffix == ".pdf":
            raise HTTPException(status_code=400, detail="PDF пока не поддерживается в MVP. Сохраните как .docx или .txt.")
        raise HTTPException(status_code=400, detail=f"Неподдерживаемый формат: {suffix}. Поддерживаются: {', '.join(sorted(SUPPORTED_EXTENSIONS))}")

    content = await upload.read()
    await upload.close()
    try:
        text, file_meta = extract_text_from_file(filename, content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    doc_id = str(form.get("doc_id") or Path(filename).stem)
    project_id = str(form.get("project_id")) if form.get("project_id") else None

    meta = file_meta
    meta_raw = form.get("meta")
    if meta_raw:
        try:
            parsed = json.loads(str(meta_raw))
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="Поле 'meta' содержит невалидный JSON") from exc
        if isinstance(parsed, dict):
            meta = {**file_meta, **parsed}

    return doc_id, text, meta, project_id


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok", db_ready=settings.db_path.exists())


# --- Projects ---
@app.post("/projects", response_model=ProjectInfo)
def create_project(payload: ProjectCreateRequest, db: Database = Depends(get_db)) -> ProjectInfo:
    row = db.create_project(name=payload.name)
    return ProjectInfo(**row)


@app.get("/projects", response_model=list[ProjectInfo])
def list_projects(db: Database = Depends(get_db)) -> list[ProjectInfo]:
    return [ProjectInfo(**r) for r in db.list_projects()]


# --- Ingest ---
@app.post("/ingest", response_model=IngestResponse)
async def ingest(
    request: Request,
    pipe: DocumentPipeline = Depends(get_pipeline),
    proposals: ProposalService = Depends(get_proposal_service),
) -> IngestResponse:
    """Принимает JSON {doc_id, text, meta, project_id} или multipart с файлом (.txt/.md/.json/.docx)."""
    content_type = request.headers.get("content-type", "").lower()

    if "application/json" in content_type:
        try:
            body = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=400, detail="Тело запроса не является валидным JSON") from exc
        doc_id, text, meta, project_id = _parse_json_body(body)
    elif "multipart/form-data" in content_type:
        doc_id, text, meta, project_id = await _parse_multipart(request)
    else:
        raise HTTPException(status_code=415, detail="Поддерживаются application/json и multipart/form-data")

    response = pipe.process(doc_id, text, meta, project_id=project_id)
    # Обновляем пазл КП проекта
    if response.project_id:
        state = proposals.get_state(response.project_id)
        response.proposal_ready = state.ready
        response.proposal_missing = state.missing_required
    return response


# --- Audit / results ---
@app.get("/audit")
def audit_list(
    limit: int = Query(default=50, ge=1, le=200),
    doc_id: str | None = Query(default=None),
    project_id: str | None = Query(default=None),
    log: AuditLog = Depends(get_audit),
) -> list[dict[str, Any]]:
    return log.list_records(limit=limit, doc_id=doc_id, project_id=project_id)


@app.get("/results")
def results_list(
    limit: int = Query(default=100, ge=1, le=500),
    project_id: str | None = Query(default=None),
    db: Database = Depends(get_db),
) -> list[dict[str, Any]]:
    return db.list_processing_results(limit=limit, project_id=project_id)


@app.get("/results/export")
def results_export(db: Database = Depends(get_db)) -> dict[str, str]:
    path = store.export_results_csv(db.list_processing_results(limit=5000))
    return {"status": "ok", "csv_path": path}


@app.get("/results/export/download")
def results_export_download(db: Database = Depends(get_db)) -> FileResponse:
    store.export_results_csv(db.list_processing_results(limit=5000))
    path = settings.results_dir / "results.csv"
    return FileResponse(str(path), filename="results.csv", media_type="text/csv")


# --- Documents / source files (for manager review) ---
@app.get("/documents")
def documents_list(project_id: str | None = Query(default=None), db: Database = Depends(get_db)) -> list[dict[str, Any]]:
    return db.list_documents(project_id=project_id, limit=200)


@app.get("/projects/{project_id}/mappings")
def project_mappings(project_id: str, db: Database = Depends(get_db)) -> dict[str, dict[str, str]]:
    """Возвращает mapping-и проекта для деанонимизации в UI менеджера (внутренний доступ)."""
    docs = db.list_documents(project_id=project_id, limit=500)
    out: dict[str, dict[str, str]] = {}
    for doc in docs:
        mapping_path = str(doc.get("mapping_path") or "")
        if not mapping_path:
            continue
        path = (settings.base_dir / mapping_path).resolve()
        base = settings.base_dir.resolve()
        if base not in path.parents and path != base:
            continue
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                out[str(doc.get("doc_id"))] = {str(k): str(v) for k, v in data.items() if k}
        except Exception:
            continue
    project_mapping = load_project_mapping(settings.mappings_dir, project_id)
    if project_mapping:
        # Каждый документ проекта использует один стабильный реестр псевдонимов.
        out = {str(doc.get("doc_id")): merge_document_mappings(
            [out.get(str(doc.get("doc_id")), {})], project_mapping=project_mapping
        ) for doc in docs}
        out["_project"] = project_mapping
    return out


def _resolve_doc_file(doc: dict[str, Any], kind: str) -> Path:
    path_key = {"original": "original_path", "anonymized": "anonymized_path", "mapping": "mapping_path"}.get(kind)
    if not path_key:
        raise HTTPException(status_code=400, detail="Некорректный тип файла")
    rel = str(doc.get(path_key) or "")
    if not rel:
        raise HTTPException(status_code=404, detail="Файл не найден")
    path = (settings.base_dir / rel).resolve()
    base = settings.base_dir.resolve()
    if base not in path.parents and path != base:
        raise HTTPException(status_code=400, detail="Недопустимый путь")
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return path


@app.get("/documents/{document_id}/download")
def document_download(document_id: int, kind: str = Query(default="original"), db: Database = Depends(get_db)) -> FileResponse:
    # kind=original|anonymized|mapping
    doc = db.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Документ не найден")
    path = _resolve_doc_file(doc, kind)
    media = "application/json" if path.suffix.lower() == ".json" else "text/plain"
    return FileResponse(str(path), filename=path.name, media_type=media)


@app.get("/documents/{document_id}/view")
def document_view(
    document_id: int,
    kind: str = Query(default="anonymized"),
    project_id: str | None = Query(default=None),
    actor_role: str = Query(default="manager"),
    log: AuditLog = Depends(get_audit),
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    """Просмотр содержимого документа (для менеджера/аудита). Событие логируется."""
    doc = db.get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Документ не найден")
    if project_id and str(doc.get("project_id")) != str(project_id):
        raise HTTPException(status_code=403, detail="Документ не принадлежит проекту")
    path = _resolve_doc_file(doc, kind)
    text = path.read_text(encoding="utf-8", errors="replace")
    # Аудит доступа к деанонимизации/исходнику
    if kind in {"original", "mapping"}:
        log.log_event(
            doc_id=str(doc.get("doc_id") or document_id),
            project_id=str(doc.get("project_id") or project_id or ""),
            action="view_deanonymized",
            status="ok",
            reason=f"actor_role={actor_role};kind={kind}",
            input_text="",
            anonymized_text="",
            output_json={"document_id": document_id, "kind": kind, "actor_role": actor_role},
            raw_response=None,
            error=None,
        )
    return {
        "document_id": document_id,
        "doc_id": doc.get("doc_id"),
        "project_id": doc.get("project_id"),
        "kind": kind,
        "filename": path.name,
        "content": text,
        "meta": doc.get("meta") or {},
    }


# --- Memory / chat ---
@app.get("/memory/search", response_model=list[MemoryHit])
def memory_search(
    q: str = Query(min_length=1, description="Поисковый запрос"),
    limit: int = Query(default=20, ge=1, le=100),
    project_id: str | None = Query(default=None),
    mem: DocumentMemory = Depends(get_memory),
) -> list[MemoryHit]:
    return [MemoryHit(**hit) for hit in mem.search(q, limit, project_id=project_id)]


@app.get("/memory/recent", response_model=list[MemoryEntry])
def memory_recent(
    limit: int = Query(default=20, ge=1, le=100),
    project_id: str | None = Query(default=None),
    mem: DocumentMemory = Depends(get_memory),
) -> list[MemoryEntry]:
    return [MemoryEntry(**entry) for entry in mem.recent(limit, project_id=project_id)]


@app.post("/chat", response_model=ChatResponse)
def chat(payload: ChatRequest, service: ChatService = Depends(get_chat)) -> ChatResponse:
    result = service.ask(question=payload.question, doc_id=payload.doc_id, limit=payload.limit, project_id=payload.project_id)
    return ChatResponse(
        answer=result.answer,
        escalated=result.escalated,
        reason=result.reason,
        sources=[ChatSource(**s) for s in result.sources],
    )


# --- Proposal (CP) ---
@app.get("/proposal/state")
def proposal_state(project_id: str = Query(min_length=1), refresh: bool = Query(default=False), proposals: ProposalService = Depends(get_proposal_service)) -> dict[str, Any]:
    state = proposals.refresh_state(project_id) if refresh else proposals.get_state(project_id)
    return {
        "project_id": state.project_id,
        "proposal": state.proposal,
        "missing_required": state.missing_required,
        "missing_labels": proposals._labels_for(state.missing_required),
        "missing_hints": proposals._hints_for(state.missing_required),
        "review_required": state.review_required,
        "needs_confirmation": state.needs_confirmation,
        "filled_required": state.filled_required,
        "ready": state.ready,
        "progress_pct": state.progress_pct,
        "required_total": len(state.filled_required) + len(state.missing_required),
    }


@app.post("/proposal/field")
def proposal_field_update(payload: ProposalFieldUpdate, proposals: ProposalService = Depends(get_proposal_service)) -> dict[str, Any]:
    try:
        state = proposals.update_field(payload.project_id, payload.key, payload.value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "project_id": state.project_id,
        "proposal": state.proposal,
        "missing_required": state.missing_required,
        "missing_labels": proposals._labels_for(state.missing_required),
        "review_required": state.review_required,
        "needs_confirmation": state.needs_confirmation,
        "ready": state.ready,
        "progress_pct": state.progress_pct,
    }


@app.post("/proposal/generate")
def proposal_generate(payload: ProposalGenerateRequest, proposals: ProposalService = Depends(get_proposal_service)) -> dict[str, Any]:
    return proposals.generate(payload.project_id)


@app.get("/proposal/versions")
def proposal_versions(project_id: str = Query(min_length=1), db: Database = Depends(get_db)) -> list[dict[str, Any]]:
    return db.list_proposal_versions(project_id)


@app.get("/proposal/versions/{version_id}/download")
def proposal_version_download(
    version_id: int,
    project_id: str = Query(min_length=1),
    kind: str = Query(default="md"),
    db: Database = Depends(get_db),
) -> FileResponse:
    row = db.get_proposal_version(version_id=version_id, project_id=project_id)
    if not row:
        raise HTTPException(status_code=404, detail="version_not_found")
    rel = row.get("md_path") if kind == "md" else row.get("json_path")
    if not rel:
        raise HTTPException(status_code=404, detail="file_not_found")
    path = (settings.base_dir / str(rel)).resolve()
    base = settings.base_dir.resolve()
    if base not in path.parents and path != base:
        raise HTTPException(status_code=403, detail="forbidden_path")
    if not path.exists():
        raise HTTPException(status_code=404, detail="file_missing")
    media = "text/markdown; charset=utf-8" if kind == "md" else "application/json; charset=utf-8"
    return FileResponse(str(path), filename=path.name, media_type=media)


@app.post("/process_inputs")
def process_inputs(
    payload: dict[str, Any] | None = None,
    pipe: DocumentPipeline = Depends(get_pipeline),
    proposals: ProposalService = Depends(get_proposal_service),
) -> dict[str, Any]:
    """Резервный вход по ТЗ: обработка файлов из папки project/inputs/."""
    payload = payload or {}
    project_id = str(payload.get("project_id") or "default")
    inputs_dir = settings.input_dir / "inputs"
    inputs_dir.mkdir(parents=True, exist_ok=True)
    files = [p for p in sorted(inputs_dir.iterdir()) if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS]
    processed: list[dict[str, Any]] = []
    for path in files:
        try:
            text, meta = extract_text_from_file(path.name, path.read_bytes())
            meta["source"] = "inputs_folder"
            meta["filename"] = path.name
            resp = pipe.process(doc_id=path.stem, text=text, meta=meta, project_id=project_id)
            if resp.project_id:
                state = proposals.get_state(resp.project_id)
                resp.proposal_ready = state.ready
                resp.proposal_missing = state.missing_required
            processed.append({
                "file": path.name,
                "doc_id": resp.doc_id,
                "status": resp.status,
                "reason": resp.reason,
                "audit_id": resp.audit_id,
            })
        except Exception as exc:
            processed.append({"file": path.name, "status": "error", "reason": str(exc)})
    return {"project_id": project_id, "processed": processed, "count": len(processed), "inputs_dir": str(inputs_dir)}


