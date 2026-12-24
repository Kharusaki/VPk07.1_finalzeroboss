"""Карточка КП: собирается из журнала фактов + ручных правок менеджера.

Журнал содержит только обезличенные значения. Деанонимизация выполняется
локально в момент формирования состояния для менеджера; во внешний LLM
ничить из этого модуля не отправляется.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .ledger import Fact, FactJournal, ITEM_KEY_PREFIX
from .project_mappings import load_project_mapping, merge_document_mappings
from .storage import Database, LocalStore

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "schemas" / "proposal_v1.schema.json"
MAP_PATH = ROOT / "schemas" / "cp_field_map.json"

FIELD_HINTS: dict[str, str] = {
    "client.name": "Укажите имя клиента или название компании (можно взять из обращения в переписке).",
    "client.contact_name": "Укажите контактное лицо (если не удалось определить из диалога).",
    "request.summary": "Кратко опишите запрос клиента: что нужно и в каком контексте.",
    "request.budget": "Укажите желаемый бюджет клиента, если он назван.",
    "offer.timeline": "Желаемый срок клиента, если назван. В письмо клиенту не попадает.",
    "offer.delivery_term": "Подтверждённый НАМИ срок поставки/выполнения (не пожелание клиента).",
    "offer.title": "Сформулируйте название предложения (например: «Внедрение CRM для отдела продаж»).",
    "offer.description": "Предзаполнено из пожеланий клиента: проверьте и поправьте под реальные возможности (полностью / частично / отказ).",
    "offer.scope": "Перечислите состав работ/услуг по пунктам.",
    "offer.price": "Цена/условия НАШЕГО предложения (не бюджет клиента).",
    "value.summary": "Коротко объясните ценность для клиента: какой результат он получит.",
    "next.action": "Укажите следующий шаг (созвон, демо, расчёт, отправка КП).",
    "next.contact": "Укажите контакт/канал связи для следующего шага.",
    "notes": "Внутренние примечания для менеджера (в КП не попадают).",
}


def _get_path(data: dict[str, Any], dotted: str) -> Any:
    cur: Any = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _set_path(data: dict[str, Any], dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    cur = data
    for part in parts[:-1]:
        if part not in cur or not isinstance(cur[part], dict):
            cur[part] = {}
        cur = cur[part]
    cur[parts[-1]] = value


def _is_filled(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        v = value.strip()
        return bool(v and v.lower() not in {"не указано", "n/a", "нет", "-"})
    if isinstance(value, list):
        return any(str(v).strip() for v in value)
    if isinstance(value, dict):
        return any(_is_filled(v) for v in value.values())
    return True


def _normalize_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        parts = [p.strip(" -•\t") for p in value.replace(";", "\n").replace("\r", "\n").split("\n")]
        parts = [p for p in parts if p]
        if len(parts) <= 1 and "," in value:
            parts = [p.strip() for p in value.split(",") if p.strip()]
        return parts or ([value.strip()] if value.strip() else [])
    s = str(value).strip()
    return [s] if s else []


@dataclass
class ProposalState:
    project_id: str
    proposal: dict[str, Any]
    missing_required: list[str]
    filled_required: list[str]
    ready: bool
    review_required: list[str] = field(default_factory=list)
    offer_description_custom: bool = False
    needs_confirmation: list[str] = field(default_factory=list)

    @property
    def progress_pct(self) -> int:
        total = len(self.filled_required) + len(self.missing_required)
        return int(round((len(self.filled_required) / total) * 100)) if total else 0


class ProposalService:
    def __init__(self, database: Database, store: LocalStore) -> None:
        self._db = database
        self._store = store
        self._schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self._map = json.loads(MAP_PATH.read_text(encoding="utf-8"))
        self._required: list[str] = list(self._map.get("required_for_send", []))
        self._validator = Draft202012Validator(self._schema)
        self._journal = FactJournal(database)

    def _read_mapping_file(self, rel: str) -> dict[str, str]:
        """Читает локальный mapping документа (путь строго внутри корня проекта)."""
        if not rel:
            return {}
        base = self._store._settings.base_dir.resolve()
        path = (base / rel).resolve()
        if base not in path.parents and path != base:
            return {}
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items() if k}
        except Exception:
            return {}
        return {}

    def _load_project_mappings(self, project_id: str) -> dict[str, str]:
        """Локальный реестр проекта для деанонимизации UI/КП (никогда не уходит в LLM)."""
        project_mapping = load_project_mapping(self._store._settings.mappings_dir, project_id)
        try:
            docs = self._db.list_documents(project_id=project_id, limit=500)
        except Exception:
            return project_mapping
        doc_mappings = [self._read_mapping_file(str(d.get("mapping_path") or "")) for d in docs]
        return merge_document_mappings(doc_mappings, project_mapping=project_mapping)

    def _deanonymize(self, obj: Any, mapping: dict[str, str]) -> Any:
        if not mapping:
            return obj
        if isinstance(obj, str):
            out = obj
            for k, v in sorted(mapping.items(), key=lambda kv: len(kv[0]), reverse=True):
                if k in out:
                    out = out.replace(k, v)
            return out
        if isinstance(obj, list):
            return [self._deanonymize(x, mapping) for x in obj]
        if isinstance(obj, dict):
            return {k: self._deanonymize(v, mapping) for k, v in obj.items()}
        return obj

    def _missing_required(self, proposal: dict[str, Any]) -> list[str]:
        missing = [k for k in self._required if not _is_filled(_get_path(proposal, k))]
        has_email = _is_filled(_get_path(proposal, "client.email"))
        has_phone = _is_filled(_get_path(proposal, "client.phone"))
        if not (has_email or has_phone):
            missing.append("client.contact_any")
        return missing

    @staticmethod
    def _key_label(key: str) -> str:
        labels = {
            "client.person": "Контактное лицо",
            "client.organization": "Организация клиента",
            "client.email": "Email клиента",
            "client.phone": "Телефон клиента",
            "request.subject": "Предмет запроса",
            "request.quantity": "Количество",
            "request.budget": "Бюджет",
            "request.timeline": "Срок поставки/исполнения",
            "request.delivery_deadline": "Срок отправки/следующего шага",
            "next.action": "Следующий шаг",
            "request.goal": "Цель запроса",
            "request.period": "Период",
            "request.target": "Целевой показатель",
            "request.constraint": "Ограничение/условие",
        }
        if key in labels:
            return labels[key]
        if key.startswith("request.item."):
            return "Позиция: " + key[len("request.item."):].replace("_", " ")
        if key.startswith("request.metric."):
            return "Метрика: " + key[len("request.metric."):].replace("_", " ")
        return key

    def _auto_notes(self, project_id: str, pending: dict[str, Fact]) -> list[str]:
        notes: list[str] = []
        try:
            history = self._journal.history(project_id, limit=300)
        except Exception:
            history = []

        by_key: dict[str, list[Fact]] = {}
        for fact in history:
            by_key.setdefault(fact.key, []).append(fact)

        for key, items in sorted(by_key.items()):
            confirmed = [f for f in items if f.kind in {"fact", "decision", "override"} and f.kind != "uncertain"]
            uncertain = [f for f in items if f.kind == "uncertain" or f.confidence == "low"]
            if len(confirmed) >= 2:
                first = str(confirmed[0].value).strip()
                last = str(confirmed[-1].value).strip()
                if first and last and first.lower() != last.lower():
                    notes.append(
                        f"История изменений: {self._key_label(key)} — сначала «{first}», в итоге «{last}». Рекомендуется уточнить у клиента перед отправкой КП."
                    )
            if uncertain and not confirmed:
                val = str(uncertain[-1].value).strip()
                if val:
                    notes.append(f"Нужно уточнить: {self._key_label(key)} — клиент указал предварительно «{val}».")

        for key, fact in sorted(pending.items()):
            val = str(fact.value).strip()
            if not val:
                continue
            msg = f"Нужно уточнить: {self._key_label(key)} — «{val}» (предварительные данные от клиента)."
            if msg.lower() not in {n.lower() for n in notes}:
                notes.append(msg)

        # dedupe
        seen = set()
        out = []
        for n in notes:
            k = n.strip().lower()
            if k and k not in seen:
                seen.add(k)
                out.append(n.strip())
        return out[:20]

    @staticmethod
    def _goal_and_metrics_summary(current: dict[str, Fact], pending: dict[str, Fact] | None = None) -> list[str]:
        """Человекочитаемая сводка цели, показателей и позиций из фактов журнала."""
        pending = pending or {}
        val = lambda key: str(current[key].value).strip() if key in current else ""
        goal = val("request.goal")
        period = val("request.period")
        target = val("request.target")
        constraint = val("request.constraint")
        metric_order = ("обработано_заявок", "среднее_время_обработки", "передано_оператору")
        metric_keys = [k for k in current if k.startswith("request.metric.")]
        metric_keys.sort(key=lambda k: (
            metric_order.index(k[len("request.metric."):]) if k[len("request.metric."):] in metric_order else len(metric_order),
            k,
        ))
        metrics = [
            (k[len("request.metric."):].replace("_", " "), current[k].value.strip())
            for k in metric_keys if current[k].value.strip()
        ]
        item_keys = sorted(k for k in current if k.startswith(ITEM_KEY_PREFIX))
        items = [current[k].value.strip() for k in item_keys if current[k].value.strip()]
        pending_items = [f"{v.value.strip()} (уточнить у клиента)" for k, v in sorted(pending.items()) if k.startswith(ITEM_KEY_PREFIX) and v.value.strip()]
        lines: list[str] = []
        if goal:
            lines.append(goal.rstrip(" .") + ".")
        if period:
            lines.append(f"Период: {period}.")
        if items:
            lines.append("Позиции запроса: " + "; ".join(items) + ".")
        if pending_items:
            lines.append("Нужно уточнить по позициям: " + "; ".join(pending_items) + ".")
        if metrics:
            lines.append("Текущие показатели: " + "; ".join(f"{name}: {value}" for name, value in metrics) + ".")
        if target:
            lines.append(f"Целевой показатель: {target.rstrip(' .')}.")
        if constraint:
            lines.append(f"Правило учёта: {constraint.rstrip(' .')}.")
        other_pending = [f"{k}: {v.value.strip()}" for k, v in sorted(pending.items()) if not k.startswith(ITEM_KEY_PREFIX) and v.value.strip()]
        if other_pending:
            lines.append("Требует уточнения: " + "; ".join(other_pending) + ".")
        return lines

    @staticmethod
    def _proposal_from_journal(current: dict[str, Fact], pending: dict[str, Fact] | None = None) -> dict[str, Any]:
        """Собирает черновик только из подтверждённых фактов журнала (без выдумок)."""
        proposal = ProposalService._empty_proposal()
        pending = pending or {}
        val = lambda key: str(current[key].value).strip() if key in current else ""

        person = val("client.person")
        phone = val("client.phone")
        email = val("client.email")
        org = val("client.organization")
        subject = val("request.subject")
        quantity = val("request.quantity")
        budget = val("request.budget")
        timeline = val("request.timeline")
        due = val("request.delivery_deadline")
        next_action = val("next.action")

        _set_path(proposal, "client.name", org)
        _set_path(proposal, "client.contact_name", person)
        _set_path(proposal, "client.email", email)
        _set_path(proposal, "client.phone", phone)
        contact_parts = [x for x in (person, phone, email) if x]
        if contact_parts:
            _set_path(proposal, "client.contact", "; ".join(contact_parts))
            _set_path(proposal, "next.contact", "; ".join(contact_parts))

        # Запрос и состав — только соединение фактов, без добавления новых утверждений.
        subject_parts = [x for x in (subject, quantity) if x]
        supply_summary = " — ".join(subject_parts)
        if supply_summary:
            _set_path(proposal, "offer.title", subject or quantity)
            _set_path(proposal, "offer.scope", subject_parts)

        # Цель, метрики, позиции и договорённости идут ТОЛЬКО в карточку менеджера,
        # чтобы не перечитывать поток сообщений; в письмо клиенту не попадают.
        card_lines = ProposalService._goal_and_metrics_summary(current, pending)
        if card_lines:
            if supply_summary and not any(k.startswith(ITEM_KEY_PREFIX) for k in current):
                card_lines.append(f"Предмет/объём: {supply_summary}")
            _set_path(proposal, "request.summary", "\n".join(card_lines))
        elif supply_summary:
            _set_path(proposal, "request.summary", supply_summary)

        # Состав предложения для менеджера: подтверждённые позиции, иначе subject/quantity.
        item_keys = sorted(k for k in current if k.startswith(ITEM_KEY_PREFIX))
        item_values = [current[k].value.strip() for k in item_keys if current[k].value.strip()]
        if item_values:
            _set_path(proposal, "offer.scope", item_values)
            if not subject:
                _set_path(proposal, "offer.title", item_values[0][:90])

        _set_path(proposal, "request.budget", budget)
        _set_path(proposal, "offer.timeline", timeline)
        if next_action:
            _set_path(proposal, "next.action", next_action)
        elif due:
            _set_path(proposal, "next.action", f"Отправить предложение {due}")
        # offer.description предзаполняется только из пожеланий клиента и требует
        # проверки менеджером; offer.price / offer.delivery_term / value.summary
        # намеренно остаются пустыми — это решения менеджера, их нельзя выдумывать.
        draft = [x for x in (subject, quantity) if x]
        if timeline:
            draft.append(f"желаемый срок: {timeline}")
        if budget:
            draft.append(f"бюджет: {budget}")
        if draft:
            _set_path(proposal, "offer.description", "; ".join(draft))
        return proposal

    def _build_state(self, project_id: str) -> ProposalState:
        current = self._journal.current(project_id)
        pending = self._journal.needs_confirmation(project_id)
        proposal = self._proposal_from_journal(current, pending)
        mapping = self._load_project_mappings(project_id)
        if mapping:
            proposal = self._deanonymize(proposal, mapping)
        auto_description = str(_get_path(proposal, "offer.description") or "").strip()
        # Ручные правки менеджера приоритетнее автосборки и уже деанонимизированы.
        manual = self._db.get_proposal_manual_fields(project_id)

        # Автоподсказки для менеджера: история изменений и неуверенные данные.
        if not str(manual.get("notes") or "").strip():
            auto_notes = self._auto_notes(project_id, pending)
            if auto_notes:
                _set_path(proposal, "notes", "\n".join(f"- {note}" for note in auto_notes))

        for key, value in manual.items():
            _set_path(proposal, key, value)
        saved_description = str(manual.get("offer.description") or "").strip()
        offer_description_custom = bool(saved_description) and saved_description != auto_description
        missing = self._missing_required(proposal)
        filled = [k for k in self._required if _is_filled(_get_path(proposal, k))]
        if _is_filled(_get_path(proposal, "client.email")) or _is_filled(_get_path(proposal, "client.phone")):
            filled.append("client.contact_any")
        # Пожелания клиента в offer.description не уходят клиенту без подтверждения менеджера.
        review = ["offer.description"] if auto_description and "offer.description" not in manual else []
        needs_confirmation = [f"{k}: {v.value}" for k, v in sorted(pending.items())]
        return ProposalState(
            project_id=project_id,
            proposal=proposal,
            missing_required=missing,
            filled_required=filled,
            ready=len(missing) == 0 and not review and not needs_confirmation,
            review_required=review,
            offer_description_custom=offer_description_custom,
            needs_confirmation=needs_confirmation,
        )

    def get_state(self, project_id: str) -> ProposalState:
        return self._build_state(project_id)

    def refresh_state(self, project_id: str) -> ProposalState:
        """Пересобрать черновик из актуального журнала (ручные правки сохраняются)."""
        return self._build_state(project_id)

    def update_field(self, project_id: str, key: str, value: Any) -> ProposalState:
        allowed = {f["key"] for f in self._map.get("fields", [])}
        legacy_allowed = {"client.contact", "value.summary", "value.benefits", "request.pains", "next.action", "next.contact", "offer.title"}
        if key not in allowed and key not in legacy_allowed:
            raise ValueError(f"Unknown field: {key}")
        field_meta = next((f for f in self._map.get("fields", []) if f["key"] == key), None)
        if field_meta and field_meta.get("type") == "array":
            value = _normalize_list(value)
        elif isinstance(value, str):
            value = value.strip()
        manual = self._db.get_proposal_manual_fields(project_id)
        manual[key] = value
        self._db.upsert_proposal_state(project_id, {}, ready=False, manual_fields=manual)
        return self.get_state(project_id)

    def generate(self, project_id: str) -> dict[str, Any]:
        state = self.get_state(project_id)
        proposal = self._clean_for_schema(state.proposal)
        if state.missing_required or state.review_required or state.needs_confirmation:
            message = "Для письма пока не хватает обязательных данных. Заполните отмеченные поля и попробуйте снова."
            if state.review_required:
                message = (
                    "Проверьте и поправьте «Что можем предложить» под реальные возможности: "
                    "значение предзаполнено из пожеланий клиента. После подтверждения сформируйте письмо."
                )
            if state.needs_confirmation:
                message = (
                    "Есть позиции/данные, которые клиент указал предварительно. "
                    "Уточните их у клиента и обновите карточку перед формированием письма."
                )
            return {
                "status": "escalated",
                "ready": False,
                "missing_required": state.missing_required,
                "missing_labels": self._labels_for(state.missing_required),
                "missing_hints": self._hints_for(state.missing_required),
                "review_required": state.review_required,
                "needs_confirmation": state.needs_confirmation,
                "message": message,
                "proposal": proposal,
                "progress_pct": state.progress_pct,
            }
        errors = [
            f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}"
            for e in self._validator.iter_errors(proposal)
        ]
        if errors:
            return {
                "status": "schema_error",
                "ready": False,
                "missing_required": state.missing_required,
                "missing_labels": self._labels_for(state.missing_required),
                "errors": errors[:10],
                "message": "КП не прошло проверку по шаблону. Проверьте заполненные поля и попробуйте снова.",
                "proposal": proposal,
                "progress_pct": state.progress_pct,
            }
        custom_offer = str(_get_path(proposal, "offer.description") or "").strip() if state.offer_description_custom else ""
        md = self._render_markdown(proposal, custom_offer=custom_offer)
        saved = self._store.save_proposal(project_id, proposal, md)
        self._db.insert_proposal_version(project_id, proposal, saved["json_path"], saved["md_path"])
        return {
            "status": "ok",
            "ready": True,
            "missing_required": [],
            "review_required": [],
            "needs_confirmation": [],
            "message": "Письмо для клиента сформировано.",
            "proposal": proposal,
            "proposal_json_path": saved["json_path"],
            "proposal_md_path": saved["md_path"],
            "markdown": md,
            "progress_pct": 100,
        }

    def _labels_for(self, keys: list[str]) -> list[str]:
        labels = {f["key"]: f.get("label", f["key"]) for f in self._map.get("fields", [])}
        labels["client.contact_any"] = "Email или телефон для связи"
        return [labels.get(k, k) for k in keys]

    def _hints_for(self, keys: list[str]) -> list[dict[str, str]]:
        labels = {f["key"]: f.get("label", f["key"]) for f in self._map.get("fields", [])}
        return [{"key": k, "label": labels.get(k, k), "hint": FIELD_HINTS.get(k, "Заполните это поле вручную.")} for k in keys]

    @staticmethod
    def _empty_proposal() -> dict[str, Any]:
        return {
            "client": {"name": "", "contact_name": "", "email": "", "phone": "", "contact": ""},
            "request": {"summary": "", "budget": ""},
            "offer": {"title": "", "description": "", "scope": [], "timeline": "", "delivery_term": "", "price": ""},
            "value": {"summary": "", "benefits": []},
            "next": {"action": "", "contact": ""},
            "notes": "",
        }

    @staticmethod
    def _clean_for_schema(proposal: dict[str, Any]) -> dict[str, Any]:
        p = json.loads(json.dumps(proposal, ensure_ascii=False))
        req = p.get("request") or {}
        if isinstance(req.get("budget"), str) and not req.get("budget", "").strip():
            req.pop("budget", None)
        p["request"] = req
        offer = p.get("offer") or {}
        if isinstance(offer.get("timeline"), str) and not offer.get("timeline", "").strip():
            offer.pop("timeline", None)
        p["offer"] = offer
        nxt = p.get("next") or {}
        if isinstance(nxt.get("action"), str) and not nxt.get("action", "").strip():
            nxt.pop("action", None)
        p["next"] = nxt
        value = p.get("value") or {}
        if isinstance(value.get("summary"), str) and not value.get("summary", "").strip():
            value.pop("summary", None)
        p["value"] = value
        client = p.get("client") or {}
        for k in ("contact", "contact_name", "email", "phone"):
            if isinstance(client.get(k), str) and not client.get(k, "").strip():
                client.pop(k, None)
        p["client"] = client
        if isinstance(p.get("notes"), str) and not str(p.get("notes", "")).strip():
            p.pop("notes", None)
        if "scope" in (p.get("offer") or {}):
            p["offer"]["scope"] = _normalize_list(p["offer"].get("scope"))
        return p

    @staticmethod
    def _render_markdown(p: dict[str, Any], custom_offer: str = "") -> str:
        """Деловое дружелюбное письмо клиенту: без слова «КП» и внутренних пометок."""
        client = p.get("client", {})
        req = p.get("request", {})
        offer = p.get("offer", {})

        def inline(v: Any) -> str:
            if isinstance(v, list):
                items = [str(x).strip() for x in v if str(x).strip()]
                return "; ".join(items)
            return str(v or "").strip()

        name = inline(client.get("contact_name")) or inline(client.get("name")) or inline(client.get("contact"))
        greeting = f"Здравствуйте, {name}!" if name else "Здравствуйте!"
        # В письмо уходит только согласованный состав предложения, а не внутренняя
        # сводка цели/метрик из карточки менеджера (request.summary).
        request = inline(offer.get("scope")).rstrip(". ")
        price = inline(offer.get("price"))
        term = inline(offer.get("delivery_term"))
        # Подтверждённая менеджером формулировка уходит клиенту; иначе —
        # дружелюбное подтверждение без выдуманных обязательств.
        offer_phrase = (custom_offer or "мы с радостью сообщаем, что можем выполнить ваш запрос").rstrip(".! ")
        if request:
            intro = f"В ответ на ваш запрос: {request}. {offer_phrase[0].upper() + offer_phrase[1:]}."
        else:
            intro = f"{offer_phrase[0].upper() + offer_phrase[1:]}."
        if price and term:
            details = f"Наше предложение по цене {price}, срок {term}."
        elif price:
            details = f"Наше предложение по цене {price}."
        elif term:
            details = f"Наш срок: {term}."
        else:
            details = ""
        parts = [
            greeting,
            "Рады предложить вам свои услуги.",
            intro,
        ]
        if details:
            parts.append(details)
        parts.append("Будем рады помочь снова. Свяжитесь с нами для заключения договора, если вас устраивают наши условия.")
        parts.append("С уважением,\nменеджер по работе с клиентами")
        return "\n\n".join(parts) + "\n"
