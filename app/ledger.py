"""Журнал фактов и финальных решений проекта (append-only, с переопределением).

Все значения и цитаты в журнале обезличены (плейсхолдеры). Деанонимизация
выполняется только локально для менеджера в момент отображения.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterable

from .compat import get_morph_analyzer
from .facts import _DATE_RE, _TIMELINE_RE
from .project_mappings import RoleHints

KEY_ALIASES = {
    "клиент/организация": "client.organization",
    "организация": "client.organization",
    "компания": "client.organization",
    "заказчик": "client.organization",
    "контактное лицо": "client.person",
    "фио": "client.person",
    "контакт": "client.person",
    "email": "client.email",
    "e-mail": "client.email",
    "почта": "client.email",
    "электронная почта": "client.email",
    "телефон": "client.phone",
    "тел": "client.phone",
    "номер телефона": "client.phone",
    "что запросил": "request.subject",
    "предмет": "request.subject",
    "потребность": "request.subject",
    "состав/позиции": "request.subject",
    "состав": "request.subject",
    "позиции": "request.subject",
    "товар": "request.subject",
    "услуга": "request.subject",
    "количество/объём": "request.quantity",
    "количество": "request.quantity",
    "объём": "request.quantity",
    "объем": "request.quantity",
    "бюджет/ограничения": "request.budget",
    "бюджет": "request.budget",
    "лимит": "request.budget",
    "срок": "request.timeline",
    "сроки": "request.timeline",
    "срок поставки": "request.timeline",
    "срок исполнения": "request.timeline",
    "deadline": "request.timeline",
    "срок отправки": "request.delivery_deadline",
    "следующий шаг": "next.action",
    "next_action": "next.action",
    "цель": "request.goal",
    "цель клиента": "request.goal",
    "задача клиента": "request.goal",
    "что нужно улучшить": "request.goal",
    "период": "request.period",
    "период данных": "request.period",
    "отчётный период": "request.period",
    "целевой показатель": "request.target",
    "целевые показатели": "request.target",
    "целевая метрика": "request.target",
    "правило учёта": "request.constraint",
    "дополнительное условие": "request.constraint",
    "ограничение": "request.constraint",
}

CANONICAL_KEYS = {
    "client.person",
    "client.organization",
    "client.email",
    "client.phone",
    "request.subject",
    "request.quantity",
    "request.budget",
    "request.timeline",
    "request.delivery_deadline",
    "next.action",
    # Не-поставочные запросы (цель, отчётные метрики, целевые показатели).
    "request.goal",
    "request.period",
    "request.target",
    "request.constraint",
}

METRIC_KEY_PREFIX = "request.metric."
ITEM_KEY_PREFIX = "request.item."
# Стабильные ключи для повторяющихся типов метрик: переопределение в новой
# редакции заменяет только свою метрику, не затирая остальные.
_METRIC_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"оператор|ручных передач|ручная передача|передано|переданы", re.IGNORECASE), "передано_оператору"),
    (re.compile(r"время обработки|среднее время|скорость обработки|длительность", re.IGNORECASE), "среднее_время_обработки"),
    (re.compile(r"обработано|заявок|заявки|объём заявок|количество заявок", re.IGNORECASE), "обработано_заявок"),
)

_ITEM_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"стиральн\w+\s+порош", re.IGNORECASE), "стиральный_порошок"),
    (re.compile(r"\bгел\w+\s+для\s+стирк", re.IGNORECASE), "гель_для_стирки"),
    (re.compile(r"одноразов\w+\s+посуд", re.IGNORECASE), "одноразовая_посуда"),
    (re.compile(r"контейнер\w+\s+для\s+хранен", re.IGNORECASE), "контейнеры_для_хранения"),
    (re.compile(r"\bконтейнер", re.IGNORECASE), "контейнеры"),
    (re.compile(r"разделочн\w+\s+доск", re.IGNORECASE), "разделочные_доски"),
    (re.compile(r"набор\w+\s+нож", re.IGNORECASE), "наборы_ножей"),
    (re.compile(r"\bнож\w*", re.IGNORECASE), "ножи"),
    (re.compile(r"\bпосуд\w*", re.IGNORECASE), "посуда"),
    (re.compile(r"бытов\w+\s+хими", re.IGNORECASE), "бытовая_химия"),
    (re.compile(r"кухонн\w+\s+утвар", re.IGNORECASE), "кухонная_утварь"),
)


def normalize_metric_key(raw_suffix: str) -> str:
    """Приводит название метрики к стабильному ключу request.metric.<имя>."""
    text = _ws(raw_suffix).lower().strip(" :_-")
    if not text:
        return ""
    for pattern, slug in _METRIC_PATTERNS:
        if pattern.search(text):
            return METRIC_KEY_PREFIX + slug
    slug = "_".join(re.findall(r"[а-яёa-z0-9]+", text))[:60]
    return METRIC_KEY_PREFIX + slug if slug else ""


def normalize_item_key(raw_suffix: str) -> str:
    """Приводит название позиции к стабильному ключу request.item.<имя>."""
    text = _ws(raw_suffix).lower().strip(" :_-")
    if not text:
        return ""
    for pattern, slug in _ITEM_PATTERNS:
        if pattern.search(text):
            return ITEM_KEY_PREFIX + slug
    slug = "_".join(re.findall(r"[а-яёa-z0-9]+", text))[:60]
    return ITEM_KEY_PREFIX + slug if slug else ""


def is_allowed_key(key: str) -> bool:
    return key in CANONICAL_KEYS or key.startswith(METRIC_KEY_PREFIX) or key.startswith(ITEM_KEY_PREFIX)

_UNIT = r"(?P<unit>шт\.?|штук(?:ах|и|)?|единиц(?:ы|а|ах)?|ед\.|компл\.?|комплект(?:ов|а)?|упак(?:\.|овки)?)"
# Точные синонимы ОДНОЙ единицы (без конвертации: тонны != кг, шт != упаковки).
_UNIT_SYNONYMS = {
    "шт": "шт", "штука": "шт", "штуки": "шт", "штук": "шт", "штуках": "шт", "штуками": "шт",
    "ед": "ед", "единица": "ед", "единицы": "ед", "единиц": "ед", "единицах": "ед", "единицами": "ед",
    "компл": "компл", "комплект": "компл", "комплекта": "компл", "комплектов": "компл", "комплектах": "компл",
    "упак": "упак", "упаковка": "упак", "упаковки": "упак", "упаковок": "упак", "упаковках": "упак",
    "кг": "кг", "килограмм": "кг", "килограмма": "кг", "килограммов": "кг", "килограмме": "кг",
    "т": "т", "тонна": "т", "тонны": "т", "тонн": "т", "тонне": "т",
    "г": "г", "грамм": "г", "грамма": "г", "граммов": "г",
    "л": "л", "литр": "л", "литра": "л", "литров": "л",
    "м": "м", "метр": "м", "метра": "м", "метров": "м",
}
_NUM_TOKEN_RE = r"\d+(?:[.,]\d+)?|[^\W_]+"
_QTY = r"\d+(?:[\s\u00A0]\d{3})*(?:[.,]\d+)?"
_OVERRIDE_RE = re.compile(rf"не\s+(?P<old>{_QTY})\s*,?\s*а\s+(?P<new>{_QTY})\s*{_UNIT}?", re.IGNORECASE)
_QTY_RE = re.compile(rf"(?P<qty>{_QTY})\s*{_UNIT}", re.IGNORECASE)
_SUBJECT_SUPPLY_RE = re.compile(r"(?:на\s+поставку|поставк[уи]|закупк[уи])\s+(?P<name>[А-Яа-яЁё][а-яёА-ЯЁ\-]+(?:\s+[А-Яа-яЁё][а-яёА-ЯЁ\-]+){0,4})", re.IGNORECASE)
_SUBJECT_QTY_RE = re.compile(rf"{_QTY}\s*{_UNIT}\s*(?P<name>[а-яёА-ЯЁ\-]+(?:[,.\s]+[а-яёА-ЯЁ\-]+){{0,3}})", re.IGNORECASE)
_DELIVERY_DUE_RE = re.compile(r"(?:отправлю\s+вам|отправлю|отправить)\s+до\s+(?P<due>пятницы|понедельника|вторника|среды|четверга|субботы|воскресенья|\d{1,2}\s*[а-яё]+)", re.IGNORECASE)
_BUDGET_FLEX_RE = re.compile(
    r"бюджет(?:а|у|ом)?\s*[:\--]?\s*(?P<value>(?:до\s+|от\s+)?\d[\d\s\u00A0]*(?:[.,]\d+)?(?:\s*[–-]\s*\d[\d\s\u00A0]*(?:[.,]\d+)?)?\s*(?:тыс\.?|млн\.?|млрд\.?)?\s*(?:₽|руб(?:лей|ля|ль)?\.?|р\.?|usd|eur|\$|€)?)",
    re.IGNORECASE,
)
_DECISION_MARKERS = (
    "я всё зафиксировал", "я все зафиксировал", "подготовлю предложение",
    "фиксируем", "договорились", "итого", "нужно не ", "отправьте кп",
    "отправьте предложение", "отправлю вам",
)
_QUESTION_MARKERS = (
    "уточните", "подскажите", "скажите", "какой", "какая", "какие", "сколько",
    "есть ли", "нужно ли", "важно ли", "вы ориентируетесь", "или пока",
    "или нет", "а есть ли", "рассматриваете", "кто будет",
)

# Не-поставочные запросы: цель, отчётные показатели, целевая метрика, правила учёта.
# Все значения берутся ДОСЛОВНО из фрагмента, без пересчёта и додумывания.
_GOAL_RE = re.compile(r"(нужны рекомендации[^.!?]*|нужна рекомендация[^.!?]*)", re.IGNORECASE)
_PERIOD_RE = re.compile(r"\b(?:I{1,3}|IV)\s+квартал\b", re.IGNORECASE)
_TARGET_RE = re.compile(
    r"цель\s*[:\-—]\s*(?P<value>(?:среднее время|время обработки|доля|количество|уровень)[^.!?;]+)",
    re.IGNORECASE,
)
_CONSTRAINT_RE = re.compile(r"учитывать\s+отдельной\s+строкой", re.IGNORECASE)
_METRIC_RULES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    # (регулярка, стабильный ключ метрики, имя группы со значением)
    (re.compile(r"обработано\s+не\s+\d[\d\s]*\s*,\s*а\s+(?P<value>\d[\d\s]*\s+заявок)", re.IGNORECASE),
     METRIC_KEY_PREFIX + "обработано_заявок", "value"),
    (re.compile(r"среднее время\s*[:\-—]?\s*не\s+\d+\s*(?:минут|часов|секунд)?\s*,\s*а\s+(?P<value>\d+\s*(?:минут|часов|секунд))", re.IGNORECASE),
     METRIC_KEY_PREFIX + "среднее_время_обработки", "value"),
    (re.compile(r"(?:передано|переданы)\s+оператору\s+(?:по-прежнему\s+)?(?P<value>\d[\d\s]*\s+заявок)", re.IGNORECASE),
     METRIC_KEY_PREFIX + "передано_оператору", "value"),
    (re.compile(r"(?P<value>\d[\d\s]*\s+заявок)\s+переданы\s+оператору", re.IGNORECASE),
     METRIC_KEY_PREFIX + "передано_оператору", "value"),
    (re.compile(r"обработано\s+(?P<value>\d[\d\s]*\s+заявок)", re.IGNORECASE),
     METRIC_KEY_PREFIX + "обработано_заявок", "value"),
    (re.compile(r"среднее время обработки\s+(?P<value>\d+\s*минут(?:ы)?)", re.IGNORECASE),
     METRIC_KEY_PREFIX + "среднее_время_обработки", "value"),
)
_REPORT_SEGMENT_RE = re.compile(
    r"обработано|среднее время|передано оператору|переданы оператору", re.IGNORECASE
)

_UNCERTAIN_MARKERS = (
    "наверное", "возможно", "примерно", "пока не знаю", "не знаю", "предварительно",
    "ориентировочно", "может быть", "не точно", "пока не решили", "думаю",
    "если можно", "хотелось бы", "не жёстко", "не жестко",
)
_ITEM_QTY_RE = re.compile(
    rf"(?P<name>[А-Яа-яЁё][А-Яа-яЁё\-\s]{{2,60}}?)\s*(?:до|по|—|-|:)?\s*(?P<qty>{_QTY}(?:\s*[–-]\s*{_QTY})?)\s*{_UNIT}",
    re.IGNORECASE,
)
_QTY_ITEM_RE = re.compile(
    rf"(?P<qty>(?:по\s+)?{_QTY}(?:\s*[–-]\s*{_QTY})?)\s*{_UNIT}\s+(?:каждого\s+вида\s+)?(?P<name>[А-Яа-яЁё][А-Яа-яЁё\-\s]{{2,60}})",
    re.IGNORECASE,
)
_GENERIC_ITEM_NAMES = {
    "позиции", "позиций", "позиция", "штук каждой позиции", "каждой позиции", "каждого вида",
    "товара", "товаров", "единиц", "магазин", "магазина",
}


def _ws(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def normalize_key(raw_key: str) -> str:
    key = _ws(raw_key).lower().strip(":_- ")
    if key.startswith(METRIC_KEY_PREFIX):
        return normalize_metric_key(key[len(METRIC_KEY_PREFIX):])
    if key.startswith(ITEM_KEY_PREFIX):
        return normalize_item_key(key[len(ITEM_KEY_PREFIX):])
    if key in CANONICAL_KEYS:
        return key
    return KEY_ALIASES.get(key, key)


def _unit_label(raw: str) -> str:
    """Нормализует только Unit из текста; отсутствие единицы НЕ заменяется на «шт.»."""
    u = _ws(raw).lower().rstrip(".")
    if u in {"шт", "штук", "штуках", "штуки"}:
        return "шт."
    if u in {"ед", "единиц", "единицы", "единица", "единицах"}:
        return "ед."
    if u in {"компл", "комплект", "комплектов"}:
        return "компл."
    if u in {"упак", "упаковка", "упаковки"}:
        return "упак."
    return u


def _num_label(raw: str) -> str:
    return _ws(raw).replace("\u00A0", " ")


def _looks_like_org(value: str) -> bool:
    low = value.lower()
    return low.startswith(("ооо", "ао", "пао", "зао", "оао", "ип", "компания")) or "«" in value


@dataclass(frozen=True)
class Fact:
    key: str
    value: str
    source_doc: str
    line_no: int
    quote: str
    role: str = "client"
    kind: str = "fact"  # fact | decision | override | question | uncertain
    confidence: str = "high"
    seq: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "value": self.value,
            "source_doc": self.source_doc,
            "line_no": self.line_no,
            "quote": self.quote,
            "role": self.role,
            "kind": self.kind,
            "confidence": self.confidence,
            "seq": self.seq,
        }


class FactJournal:
    """Append-only журнал фактов в SQLite; актуальное состояние — последнийfact по каждому ключу."""

    def __init__(self, database: Any) -> None:
        self._db = database
        self._initialize()

    def _initialize(self) -> None:
        with self._db._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS fact_journal (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    doc_id TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    quote TEXT NOT NULL DEFAULT '',
                    role TEXT NOT NULL DEFAULT 'client',
                    kind TEXT NOT NULL DEFAULT 'fact',
                    confidence TEXT NOT NULL DEFAULT 'high',
                    line_no INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_fact_journal_project ON fact_journal(project_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_fact_journal_key ON fact_journal(project_id, key)")

    def append(self, project_id: str, doc_id: str, facts: Iterable[Fact]) -> list[Fact]:
        rows = [
            (
                project_id,
                doc_id,
                f.key,
                f.value,
                f.quote,
                f.role,
                f.kind,
                f.confidence,
                f.line_no,
            )
            for f in facts
            if f.key and f.value and _ws(f.value).lower() not in {"не указано", "n/a", "нет"}
        ]
        if not rows:
            return []
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._db._connect() as conn:
            conn.executemany(
                """
                INSERT INTO fact_journal
                    (project_id, doc_id, key, value, quote, role, kind, confidence, line_no, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [(*row, now) for row in rows],
            )
            first = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        return [Fact(**{**f.as_dict(), "seq": first + idx}) for idx, f in enumerate(
            f for f in facts if f.key and f.value and _ws(f.value).lower() not in {"не указано", "n/a", "нет"}
        )]

    def history(self, project_id: str, limit: int = 200) -> list[Fact]:
        with self._db._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM fact_journal WHERE project_id=? ORDER BY seq DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
        return [self._from_row(dict(r)) for r in reversed(rows)]

    def current(self, project_id: str) -> dict[str, Fact]:
        """Последние подтверждённые значения по каждому ключу (вопросы/неуверенные не перезаписывают факты)."""
        current: dict[str, Fact] = {}
        for fact in self.history(project_id, limit=5000):
            if fact.kind in {"question", "uncertain"}:
                continue
            current[fact.key] = fact
        return current

    def needs_confirmation(self, project_id: str) -> dict[str, Fact]:
        """Последние неуверенные факты, которые ещё не подтверждены финальным значением."""
        confirmed = self.current(project_id)
        pending: dict[str, Fact] = {}
        for fact in self.history(project_id, limit=5000):
            if fact.kind == "question":
                continue
            if fact.kind == "uncertain":
                pending[fact.key] = fact
            elif fact.key in pending and fact.value.strip().lower() == pending[fact.key].value.strip().lower():
                # тот же факт позже подтверждён
                pending.pop(fact.key, None)
            elif fact.key in pending and fact.kind in {"fact", "decision", "override"}:
                # ключ получил подтверждённое значение — старый неуверенный факт уже не актуален
                pending.pop(fact.key, None)
        # не показываем как "уточнить", если уже есть подтверждённое значение по тому же ключу
        return {k: v for k, v in pending.items() if k not in confirmed}

    @staticmethod
    def _from_row(row: dict[str, Any]) -> Fact:
        return Fact(
            key=str(row.get("key") or ""),
            value=str(row.get("value") or ""),
            source_doc=str(row.get("source_doc") or ""),
            line_no=int(row.get("line_no") or 0),
            quote=str(row.get("quote") or ""),
            role=str(row.get("role") or "client"),
            kind=str(row.get("kind") or "fact"),
            confidence=str(row.get("confidence") or "high"),
            seq=int(row.get("seq") or 0),
        )


def _first_quote_for(lines: list[tuple[int, str]], needle: str) -> tuple[int, str]:
    for idx, line in lines:
        if needle.lower() in line.lower():
            return idx, line[:300]
    return lines[0] if lines else (0, "")


def parse_document_facts(
    anonymized_text: str,
    roles: RoleHints | None,
    doc_id: str,
) -> list[Fact]:
    """Детерминированное извлечение фактов из обезличенного текста (без выдумок)."""
    lines = [(idx, _ws(line)) for idx, line in enumerate((anonymized_text or "").splitlines(), 1)]
    facts: list[Fact] = []

    def add(key: str, value: str, idx: int, quote: str, *, kind: str = "fact", role: str = "client", confidence: str = "high") -> None:
        value = _ws(value).strip(" ,;:")
        quote = _ws(quote)[:300]
        if not value or not is_allowed_key(key):
            return
        if any(f.key == key and f.value == value for f in facts):
            return
        facts.append(Fact(key=key, value=value, source_doc=doc_id, line_no=idx, quote=quote, role=role, kind=kind, confidence=confidence))

    # Контакты из локальных ролевых подсказок (только плейсхолдеры, без ПДн).
    role_map = (
        ("client.person", roles.client_persons),
        ("client.organization", roles.client_organizations),
        ("client.email", roles.client_emails),
        ("client.phone", roles.client_phones),
    ) if roles is not None else ()
    for key, values in role_map:
        for placeholder in values[:1]:
            idx, quote = _first_quote_for(lines, placeholder)
            add(key, placeholder, idx, quote, role="client")

    # Факты по сегментам предложений: утверждения не теряются из-за соседнего вопроса,
    # финальные договорённости и переопределения важнее вопросов.
    for idx, line in lines:
        if not line:
            continue
        for segment in re.split(r"(?<=[.!?])\s+(?=[А-Яа-яЁё«»\"—])", line):
            segment = _ws(segment)
            if not segment:
                continue
            _parse_segment(segment, idx, add)

    return facts


def _parse_segment(segment: str, idx: int, add: Any) -> None:
    low = segment.lower()
    is_question = segment.rstrip().endswith("?") or any(m in low for m in _QUESTION_MARKERS)
    is_decision = any(m in low for m in _DECISION_MARKERS)
    kind = "decision" if is_decision else ("question" if is_question else "fact")

    is_report = bool(_REPORT_SEGMENT_RE.search(segment))

    # Не-поставочный запрос: цель, период, целевая метрика, правило учёта, отчётные показатели.
    if not is_question:
        m_goal = _GOAL_RE.search(segment)
        if m_goal:
            add("request.goal", _ws(m_goal.group(0)), idx, segment, kind=kind)
        m_period = _PERIOD_RE.search(segment)
        if m_period:
            add("request.period", _ws(m_period.group(0)), idx, segment, kind=kind)
        m_target = _TARGET_RE.search(segment)
        if m_target:
            add("request.target", _ws(m_target.group("value")), idx, segment, kind=kind)
        m_constraint = _CONSTRAINT_RE.search(segment)
        if m_constraint:
            add("request.constraint", _ws(m_constraint.group(0)), idx, segment, kind=kind)
    if is_report:
        for pattern, key, group in _METRIC_RULES:
            m = pattern.search(segment)
            if m:
                metric_kind = "override" if "не " in m.group(0) and " а " in m.group(0) else kind
                add(key, _ws(m.group(group)), idx, segment, kind=metric_kind)

    # Переопределение: «нужно не 2 500, а 3 600 единиц подшипников».
    # Отчётные метрики обрабатываются отдельно и не превращаются в объём поставки.
    override = None if is_report else _OVERRIDE_RE.search(segment)
    if override:
        unit = _unit_label(override.group("unit") or "")
        qty = " ".join(x for x in (_num_label(override.group("new")), unit) if x)
        add("request.quantity", qty, idx, segment, kind="override")
        is_decision = True
        kind = "override"

    # Предмет из «на поставку промышленных подшипников» / «3 600 единиц подшипников»
    if not is_question or override:
        m_sub = _SUBJECT_SUPPLY_RE.search(segment)
        if m_sub:
            subj = _normalize_subject(m_sub.group("name"))
            if subj and not _looks_like_logistics(subj):
                add("request.subject", subj, idx, segment, kind=kind)
        elif override or is_decision:
            m_sub2 = _SUBJECT_QTY_RE.search(segment)
            if m_sub2:
                subj = _normalize_subject(m_sub2.group("name"))
                if subj and not _looks_like_logistics(subj):
                    add("request.subject", subj, idx, segment, kind=kind)

    # Позиции для КП: «наборы ножей и разделочные доски. По 20 штук», «стирального порошка до 150 штук».
    item_kind = "uncertain" if _is_uncertain_segment(segment) else kind
    item_captured = False
    if not is_report:
        for pattern in (_ITEM_QTY_RE, _QTY_ITEM_RE):
            for m in pattern.finditer(segment):
                raw_name = m.group("name")
                # для паттерна "qty + name" имя может захватить хвост, ограничим
                name = _clean_item_name(raw_name)
                if not name:
                    continue
                qty = f"{_num_label(m.group('qty'))} {_unit_label(m.group('unit'))}".strip()
                key = normalize_item_key(name)
                if not key:
                    continue
                add(key, f"{name} — {qty}", idx, segment, kind=item_kind, confidence="low" if item_kind == "uncertain" else "high")
                item_captured = True
            if item_captured:
                break

    # Количество с единицей (включая финальную сводку «объёма 2 500 шт.»)
    if not override and not is_report and not item_captured:
        for m in _QTY_RE.finditer(segment):
            # не берём числа из вопросов без договорённости
            if is_question and not is_decision:
                continue
            qty = f"{_num_label(m.group('qty'))} {_unit_label(m.group('unit'))}".strip()
            # "По 20 штук" / "по 30–40 штук" без названия позиции — не глобальный объём заказа.
            if re.match(r"^(?:по\s+)?\d", low) and len(low) < 45 and not _SUBJECT_SUPPLY_RE.search(segment):
                add("request.quantity", qty, idx, segment, kind="uncertain", confidence="low")
            else:
                add("request.quantity", qty, idx, segment, kind=kind)
            break

    # Бюджет
    m_budget = _BUDGET_FLEX_RE.search(segment)
    if m_budget and (not is_question or is_decision):
        add("request.budget", _ws(m_budget.group("value")), idx, segment, kind=kind)

    # Срок поставки/исполнения
    m_time = _TIMELINE_RE.search(segment)
    if m_time and (not is_question or is_decision):
        add("request.timeline", _ws(m_time.group("value")), idx, segment, kind=kind)
    elif is_decision or not is_question:
        m_date = _DATE_RE.search(segment)
        if m_date and ("до " in low or "срок" in low or "успеть" in low):
            add("request.timeline", _ws(m_date.group(0)), idx, segment, kind=kind)

    # Срок отправки КП / следующий шаг
    m_due = _DELIVERY_DUE_RE.search(segment)
    if m_due and ("отправ" in low or "свяж" in low):
        add("request.delivery_deadline", f"до {_ws(m_due.group('due'))}", idx, segment, kind="decision")
        add("next.action", f"Отправить предложение до {_ws(m_due.group('due'))}", idx, segment, kind="decision")


_MORPH: Any = None


def _morph() -> Any:
    global _MORPH
    if _MORPH is None:
        _MORPH = get_morph_analyzer()
    return _MORPH


def _is_uncertain_segment(segment: str) -> bool:
    low = segment.lower()
    return any(marker in low for marker in _UNCERTAIN_MARKERS)


def _clean_item_name(raw: str) -> str:
    name = _ws(raw).strip(" .,:;-«»\"'()")
    name = re.sub(r"^(?:а|и|по|добавьте|давайте|ещё|еще|нам нужны|нужна|нужны|нужен|про|увеличим количество|количество)\s+", "", name, flags=re.IGNORECASE)
    name = re.sub(r"^(?:стирального порошка)\b", "стиральный порошок", name, flags=re.IGNORECASE)
    name = re.sub(r"^(?:гел[ия]\s+для\s+стирки)\b", "гель для стирки", name, flags=re.IGNORECASE)
    name = re.sub(r"^(?:контейнеры\s+давайте)\b", "контейнеры для хранения", name, flags=re.IGNORECASE)
    name = re.sub(r"\s+(?:до|по|давайте)$", "", name, flags=re.IGNORECASE)
    name = _ws(name)
    low = name.lower()
    if not name or low in _GENERIC_ITEM_NAMES:
        return ""
    if len(name) < 3 or len(name) > 70:
        return ""
    if any(x in low for x in ("бюджет", "срок", "открыти", "магазин", "площад", "доставк", "адрес", "звон", "почт")):
        return ""
    return name


def _looks_like_logistics(value: str) -> bool:
    low = value.lower()
    return any(x in low for x in ("доставк", "самовывоз", "адрес"))


def _normalize_subject(raw: str) -> str:
    """Приводит «промышленных подшипников» к «промышленные подшипники» без добавления новых слов."""
    text = _ws(raw).strip(" .,:;-«»\"'")
    words = text.split()
    if not words or len(words) > 5:
        return ""
    joined = " ".join(words).lower()
    bad = {
        "это", "первый", "опыт", "вопрос", "запрос", "предложение", "поставка",
        "вашего", "какой", "сколько", "до", "от", "на", "по", "для", "с", "к", "в",
        "иниц", "единиц", "штук", "объёма", "объема", "срока", "бюджета",
    }
    if joined in bad or len(words) < 1:
        return ""
    try:
        morph = _morph()
        out = []
        for word in words:
            if word.lower() in bad:
                return ""
            parsed = morph.parse(word)[0]
            if getattr(parsed.tag, "POS", None) in {"NOUN", "ADJF", "ADJS"}:
                candidate = parsed.inflect({"plur", "nomn"})
                out.append(candidate.word if candidate else parsed.normal_form)
            else:
                return ""
        return " ".join(out) if out else ""
    except Exception:
        return text.lower()


def _same_quantity_with_unit_synonym(value: str, quote: str) -> bool:
    """Пускает только дословные сокращения той же единицы при полном совпадении чисел.

    Конвертация единиц (тонны → кг) и замена одной единицы другой (шт → упаковки)
    запрещены: числа и группа единицы обязаны совпадать.
    """
    vt = re.findall(_NUM_TOKEN_RE, value.lower())
    qt = re.findall(_NUM_TOKEN_RE, quote.lower())
    vnums = [t for t in vt if t[0].isdigit()]
    if not vnums or vnums != [t for t in qt if t[0].isdigit()]:
        return False
    vgroups = {_UNIT_SYNONYMS.get(t.rstrip(".")) for t in vt if t.rstrip(".") in _UNIT_SYNONYMS}
    qgroups = {_UNIT_SYNONYMS.get(t.rstrip(".")) for t in qt if t.rstrip(".") in _UNIT_SYNONYMS}
    if len(vgroups) != 1 or not vgroups.issubset(qgroups):
        return False
    other = [t for t in vt if not t[0].isdigit() and t.rstrip(".") not in _UNIT_SYNONYMS]
    return all(t in qt for t in other)


def verify_fact(fact: Fact| dict[str, Any], text: str) -> bool:
    """Проверяет, что цитата и значение реально присутствуют в обезличенном тексте."""
    data = fact.as_dict() if isinstance(fact, Fact) else fact
    hay = _ws(text)
    quote = _ws(data.get("quote") or "")
    value = _ws(data.get("value") or "")
    if not quote or quote not in hay:
        return False
    if not value:
        return False
    # Значение может быть нормализовано (пробелы/точки в единицах) — проверяем по токенам.
    val_norm = re.sub(r"\s+", " ", value.lower().rstrip("."))
    quote_norm = re.sub(r"\s+", " ", quote.lower().rstrip("."))
    if val_norm in quote_norm or val_norm in hay.lower():
        return True
    tokens = [t for t in re.findall(r"<[A-Z_]+_\d+>|\d+(?:[.,]\d+)?|[^\W_]+", value.lower()) if len(t) >= 2]
    if tokens and all(t in quote_norm for t in tokens):
        return True
    # Русская морфология: «промышленные подшипники» ↔ «промышленных подшипников»
    try:
        morph = _morph()
        def lemmas(s: str) -> set[str]:
            out: set[str] = set()
            for tok in re.findall(r"<[A-Z_]+_\d+>|\d+(?:[.,]\d+)?|[^\W_]+", s.lower()):
                if tok.startswith("<") or tok[0].isdigit():
                    out.add(tok)
                else:
                    out.add(morph.parse(tok)[0].normal_form)
            return out
        value_lemmas = lemmas(value)
        quote_lemmas = lemmas(quote)
        if value_lemmas and value_lemmas.issubset(quote_lemmas):
            return True
    except Exception:
        pass
    return _same_quantity_with_unit_synonym(value, quote)


def facts_to_legacy_fields(current: dict[str, Fact]) -> dict[str, str]:
    """Проекция журнала в плоские字段 для совместимости с текущим API/CSV/UI."""
    labels = {
        "client.person": "Контактное лицо",
        "client.organization": "Клиент/организация",
        "client.email": "Email",
        "client.phone": "Телефон",
        "request.subject": "Что запросил",
        "request.quantity": "Количество/объём",
        "request.budget": "Бюджет/ограничения",
        "request.timeline": "Срок",
        "request.delivery_deadline": "Срок отправки",
        "next.action": "Следующий шаг",
        "request.goal": "Цель запроса",
        "request.period": "Период",
        "request.target": "Целевой показатель",
        "request.constraint": "Правило учёта",
    }
    out = {labels[key]: fact.value for key, fact in current.items() if key in labels}
    for key, fact in sorted(current.items()):
        if key.startswith(METRIC_KEY_PREFIX):
            out[f"Метрика: {key[len(METRIC_KEY_PREFIX):].replace('_', ' ')}"] = fact.value
        elif key.startswith(ITEM_KEY_PREFIX):
            out[f"Позиция: {key[len(ITEM_KEY_PREFIX):].replace('_', ' ')}"] = fact.value
    return out


def journal_summary_lines(current: dict[str, Fact]) -> list[str]:
    """Человекочитаемые пункты по актуальным фактам (обезличенные)."""
    labels = {
        "client.person": "Контакт клиента",
        "client.organization": "Организация клиента",
        "client.email": "Email клиента",
        "client.phone": "Телефон клиента",
        "request.subject": "Предмет запроса",
        "request.quantity": "Объём",
        "request.budget": "Бюджет",
        "request.timeline": "Срок",
        "request.delivery_deadline": "Отправить до",
        "next.action": "Следующий шаг",
        "request.goal": "Цель запроса",
        "request.period": "Период",
        "request.target": "Целевой показатель",
        "request.constraint": "Правило учёта",
    }
    order = ["client.organization", "client.person", "client.email", "client.phone",
             "request.subject", "request.quantity", "request.goal", "request.period",
             "request.target", "request.constraint", "request.budget", "request.timeline",
             "request.delivery_deadline", "next.action"]
    lines = [f"- {labels[k]}: {current[k].value}" for k in order if k in current]
    for key in sorted(k for k in current if k.startswith(ITEM_KEY_PREFIX)):
        lines.append(f"- Позиция ({key[len(ITEM_KEY_PREFIX):].replace('_', ' ')}): {current[key].value}")
    for key in sorted(k for k in current if k.startswith(METRIC_KEY_PREFIX)):
        lines.append(f"- Метрика ({key[len(METRIC_KEY_PREFIX):].replace('_', ' ')}): {current[key].value}")
    return lines
