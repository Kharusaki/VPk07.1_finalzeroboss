"""Стабильная псевдонимизация на проект и локальные ролевые подсказки (без ПДн в промпте).

Table соответствий плейсхолдер -> оригинал хранится только локально и никогда
не отправляется во внешний LLM. В промпт уходят только сами плейсхолдеры
и вычисленные по исходному тексту роли (<PERSON_1> = клиент, <PERSON_2> = менеджер).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

_MAX_KEY = 120
_NAME = r"[А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){0,2}"
_EMAIL = r"[\w.+-]+@[\w-]+\.[\w.-]+"
_PHONE = r"(?:\+7|8)?[\s\-()]*\d{3}[\s\-()]*\d{3}[\s\-()]*\d{2}[\s\-()]*\d{2}"


def _safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", value)[:80] or "project"


def _norm(value: str) -> str:
    v = re.sub(r"\s+", " ", str(value or "")).strip().lower()
    v = re.sub(r"^(?:компания|ооо|ао|пао|зао|оао|ип)\s+", "", v)
    return v.strip(" .,-;:()<>\"'«»")[:_MAX_KEY]


@dataclass
class ProjectMappingStore:
    """Проектный реестр псевдонимов: один и тот же объект всегда получает один плейсхолдер."""

    path: Path
    _by_placeholder: dict[str, str] = field(default_factory=dict)
    _by_original: dict[str, str] = field(default_factory=dict)
    _counters: dict[str, int] = field(default_factory=dict)

    @classmethod
    def for_project(cls, mappings_dir: Path, project_id: str) -> "ProjectMappingStore":
        return cls(Path(mappings_dir) / f"project_{_safe_name(project_id)}.mapping.json")

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(data, dict):
            return
        mappings = data.get("mappings") or data
        if not isinstance(mappings, dict):
            return
        for placeholder, original in mappings.items():
            if not isinstance(placeholder, str) or not isinstance(original, str) or not placeholder.startswith("<"):
                continue
            self._by_placeholder[placeholder] = original
            self._by_original[_norm(original)] = placeholder
            m = re.match(r"^<([A-Z_]+)_(\d+)>$", placeholder)
            if m:
                self._counters[m.group(1)] = max(self._counters.get(m.group(1), 0), int(m.group(2)))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"mappings": dict(sorted(self._by_placeholder.items()))}
        self.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def placeholder(self, entity_type: str, original: str) -> str:
        key = _norm(original)
        existing = self._by_original.get(key)
        if existing:
            return existing
        # Защита от коллизии: если плейсхолдер уже занят другим значением, берём следующий номер.
        while True:
            self._counters[entity_type] = self._counters.get(entity_type, 0) + 1
            candidate = f"<{entity_type}_{self._counters[entity_type]}>"
            if candidate not in self._by_placeholder:
                break
        self._by_placeholder[candidate] = original
        self._by_original[key] = candidate
        self.save()
        return candidate

    def document_mapping(self, placeholders: Iterable[str]) -> dict[str, str]:
        return {p: self._by_placeholder[p] for p in sorted(set(placeholders)) if p in self._by_placeholder}

    def as_dict(self) -> dict[str, str]:
        return dict(sorted(self._by_placeholder.items()))

    def restore(self, anonymized_text: str) -> str:
        out = anonymized_text
        for placeholder, original in sorted(self._by_placeholder.items(), key=lambda kv: -len(kv[0])):
            out = out.replace(placeholder, original)
        return out


def load_project_mapping(mappings_dir: Path, project_id: str) -> dict[str, str]:
    """Читает локальный проектный маппинг (плейсхолдер -> оригинал)."""
    store = ProjectMappingStore.for_project(mappings_dir, project_id)
    store.load()
    return store.as_dict()


def merge_document_mappings(
    doc_mappings: Iterable[dict[str, str]],
    *,
    project_mapping: dict[str, str] | None = None,
) -> dict[str, str]:
    """Сливает локальные маппинги: проектный реестр приоритетнее, затем новые документы."""
    out = dict(project_mapping or {})
    for mapping in doc_mappings:  # ожидается от новых документов к старым
        for key, value in mapping.items():
            if key and key not in out:
                out[key] = value
    return out


@dataclass
class RoleHints:
    """Роли обнаруженных сущностей в виде плейсхолдеров (без исходных ПДн)."""

    manager_persons: list[str] = field(default_factory=list)
    client_persons: list[str] = field(default_factory=list)
    our_organizations: list[str] = field(default_factory=list)
    client_organizations: list[str] = field(default_factory=list)
    client_emails: list[str] = field(default_factory=list)
    client_phones: list[str] = field(default_factory=list)

    def prompt_lines(self) -> list[str]:
        lines: list[str] = []
        groups = (
            ("Клиент (контактное лицо)", self.client_persons),
            ("Клиент (организация)", self.client_organizations),
            ("Клиент (email)", self.client_emails),
            ("Клиент (телефон)", self.client_phones),
            ("Менеджер/наша компания (НЕ клиент)", self.manager_persons + self.our_organizations),
        )
        for label, values in groups:
            for value in values:
                if value.startswith("<") and value.endswith(">"):
                    lines.append(f"- {value}: {label}")
        return lines

    def prompt_block(self) -> str:
        lines = self.prompt_lines()
        return (
            "Локальные подсказки по ролям (плейсхолдеры без ПДн, определены по исходному тексту):\n"
            + "\n".join(lines)
            + "\nИспользуй их, чтобы не перепутать клиента и менеджера."
            if lines
            else ""
        )

    def to_dict(self) -> dict[str, list[str]]:
        return {
            "manager_persons": list(self.manager_persons),
            "client_persons": list(self.client_persons),
            "our_organizations": list(self.our_organizations),
            "client_organizations": list(self.client_organizations),
            "client_emails": list(self.client_emails),
            "client_phones": list(self.client_phones),
        }


def _unique_add(target: list[str], value: str) -> None:
    if value and value not in target:
        target.append(value)


def _match_placeholder(original: str, doc_mapping: dict[str, str]) -> str | None:
    """Находит плейсхолдер для строки из исходного текста по mapping документа."""
    key = _norm(original)
    if not key:
        return None
    by_norm = {_norm(v): k for k, v in doc_mapping.items()}
    if key in by_norm:
        return by_norm[key]
    for norm_val, placeholder in by_norm.items():
        if len(norm_val) >= 4 and (norm_val in key or key in norm_val):
            return placeholder
    return None


def analyze_roles(original_text: str, doc_mapping: dict[str, str]) -> RoleHints:
    """По исходному тексту определяет роли сущностей, возвращая только плейсхолдеры."""
    hints = RoleHints()
    if not original_text:
        return hints

    for line in original_text.splitlines():
        low = line.lower()
        # Представился менеджер: «меня зовут Анна Смирнова, компания «ТехноПром»»
        m = re.search(rf"меня зовут\s+({_NAME})", line, re.IGNORECASE)
        if m:
            _unique_add(hints.manager_persons, _match_placeholder(m.group(1), doc_mapping) or "")
        if "меня зовут" in low:
            m_org = re.search(r"(?:компания|от\s+компании)\s*[«\"']?([^»\"',.;\n]{2,60})[»\"']?", line, re.IGNORECASE)
            if m_org:
                _unique_add(hints.our_organizations, _match_placeholder(m_org.group(1), doc_mapping) or "")

        # Обращение к клиенту: «Здравствуйте, Игорь Валерьевич», «Спасибо, Игорь Валерьевич»
        m = re.search(rf"(?:здравствуйте|добрый\s+день|спасибо|уточните|подскажите|скажите)[,!\s]+({_NAME})", line, re.IGNORECASE)
        if m:
            _unique_add(hints.client_persons, _match_placeholder(m.group(1), doc_mapping) or "")

        # Явная метка роли в тексте
        m = re.search(rf"(?:контактное\s+лицо|фио|клиент|заказчик)\s*[:\-]?\s*({_NAME})", line, re.IGNORECASE)
        if m:
            _unique_add(hints.client_persons, _match_placeholder(m.group(1), doc_mapping) or "")

        # Организация клиента (если не организация менеджера в строке с представлением)
        if "меня зовут" not in low:
            m_org = re.search(r"(?:компания|заказчик|клиент)\s*[«\"']([^»\"'\n]{2,80})[»\"']", line, re.IGNORECASE)
            if m_org:
                _unique_add(hints.client_organizations, _match_placeholder(m_org.group(1), doc_mapping) or "")
            m_org2 = re.search(r"(?:ооо|ао|пао|зао|оао|ип)\s+([A-Za-zА-Яа-яЁё0-9«»\"'._-][A-Za-zА-Яа-яЁё0-9«»\"' ._-]{1,60})", line)
            if m_org2:
                _unique_add(hints.client_organizations, _match_placeholder(m_org2.group(0), doc_mapping) or "")

        # Контакты клиента (в исходящих заявках email/телефон почти всегда клиента;
        # контакты менеджера явно помечаем и не приписываем клиенту)
        manager_contact = any(w in low for w in ("наш менеджер", "менеджер проекта", "мои контакты", "ответственный менеджер"))
        for email in re.findall(_EMAIL, line):
            ph = _match_placeholder(email, doc_mapping)
            if ph and not manager_contact:
                _unique_add(hints.client_emails, ph)
        for phone in re.findall(_PHONE, line):
            digits = re.sub(r"\D", "", phone)
            if len(digits) < 10:
                continue
            ph = _match_placeholder(phone.strip(), doc_mapping)
            if ph and not manager_contact:
                _unique_add(hints.client_phones, ph)

    # Если клиент не найден по обращению, но есть менеджер — первый PERSON, не менеджер, вероятно клиент.
    if not hints.client_persons:
        for placeholder, original in doc_mapping.items():
            if placeholder.startswith("<PERSON_") and placeholder not in hints.manager_persons:
                if _looks_like_person(original):
                    _unique_add(hints.client_persons, placeholder)
                    break

    return hints


def _looks_like_person(value: str) -> bool:
    parts = str(value or "").strip().split()
    return 2 <= len(parts) <= 3 and all(p[:1].isupper() for p in parts)
