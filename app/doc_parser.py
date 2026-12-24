from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SUPPORTED_EXTENSIONS = {".txt", ".md", ".json", ".docx"}


def extract_text_from_file(filename: str, content: bytes) -> tuple[str, dict[str, Any]]:
    """Извлекает текст из поддерживаемого файла. PDF в MVP не поддерживается."""
    suffix = Path(filename).suffix.lower()
    meta: dict[str, Any] = {
        "source": "upload",
        "filename": filename,
        "file_type": suffix.lstrip("."),
    }
    if suffix not in SUPPORTED_EXTENSIONS:
        if suffix == ".pdf":
            raise ValueError(
                "PDF пока не поддерживается в MVP. Сохраните документ как .docx или .txt и загрузите снова."
            )
        raise ValueError(
            f"Неподдерживаемый формат: {suffix}. Поддерживаются: {', '.join(sorted(SUPPORTED_EXTENSIONS))}."
        )

    if suffix == ".docx":
        return _extract_docx(content), meta

    text = content.decode("utf-8", errors="replace")
    if suffix == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Файл JSON содержит ошибку: {exc.msg}") from exc
        if isinstance(data, dict):
            if isinstance(data.get("meta"), dict):
                meta.update(data["meta"])
            if isinstance(data.get("text"), str):
                return data["text"], meta
        return json.dumps(data, ensure_ascii=False, indent=2), meta

    return text, meta


def _extract_docx(content: bytes) -> str:
    try:
        from docx import Document  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise ValueError(
            "Для DOCX нужен пакет python-docx. Установите зависимости из requirements.txt."
        ) from exc

    import io

    doc = Document(io.BytesIO(content))
    parts: list[str] = []
    for para in doc.paragraphs:
        t = (para.text or "").strip()
        if t:
            parts.append(t)
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
            if cells:
                seen: list[str] = []
                for c in cells:
                    if not seen or seen[-1] != c:
                        seen.append(c)
                parts.append(" | ".join(seen))
    text_out = "\n".join(parts).strip()
    if not text_out:
        raise ValueError("DOCX не содержит извлекаемого текста.")
    return text_out
