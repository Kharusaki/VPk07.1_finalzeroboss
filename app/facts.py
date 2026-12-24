"""Детерминированное извлечение фактов из текста документа (без LLM).

Используется как опорный слой для автозаполнения КП и качества ответов.
Здесь нельзя выдумывать факты: только то, что реально найдено в тексте.
"""

from __future__ import annotations

import re
from typing import Any

_UNIT = r"(?P<unit>шт\.?|штук|ед\.?|единиц(?:ы|а)?|компл\.?|комплект(?:ов|а)?|упак(?:\.|овки)?|м\.?|кг\.?)"
_QTY = r"\d+(?:[\s\u00A0]\d{3})*(?:[.,]\d+)?"

_ITEM_PATTERNS = [
    # "Промышленные подшипники — 2 500 шт." / "(2 шт.)" / "= 2500 шт"
    re.compile(rf"^(?P<name>.+?)\s*(?:\(?\s*[-—–:=]?\s*(?P<qty>{_QTY})\s*{_UNIT}\s*\)?)$", re.IGNORECASE),
    # "2 500 шт. промышленных подшипников"
    re.compile(rf"^(?P<qty>{_QTY})\s*{_UNIT}\s*[-—–:=]?\s*(?P<name>.+)$", re.IGNORECASE),
    # "поставка 2 500 промышленных подшипников" (без единицы) — только если похоже на товар/предмет
    re.compile(rf"^(?:.*?\b(?:поставка|заказ|закупк\w*|нужно|требуется|запрос(?:ил[аи]?)?|купить|приобрести)\b[^0-9]{{0,40}})?(?P<qty>{_QTY})\s+(?P<name>[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё\-\s]{{3,80}})$", re.IGNORECASE),
]

_BAD_ITEM_NAME = re.compile(
    r"^(?:и|в|на|по|для|до|от|или|но|мы|вы|они|если|нужно|можем|хотим|просим|также|это|не|с|к|за|при|без)$",
    re.IGNORECASE,
)

_LABEL_PREFIX = re.compile(
    r"^\s*(?:\d+\s*[.)]\s*|[-*•]\s*)*(?:требуемые\s+позиции|позиции|состав|оборудование|запросил[аи]?|нужно|хотите)\s*[:\-]?\s*",
    re.IGNORECASE,
)
_LABEL_ANYWHERE = re.compile(
    r"(?:компания|клиент|контактное\s+лицо|телефон|email|e-mail|электронная\s+почта|требуемые\s+позиции|позиции|состав|срок\s+поставки|срок|бюджет|лимит)\s*[:\-]\s*",
    re.IGNORECASE,
)
_DURATION = r"\d+\s*(?:дн(?:ей|я|ь)|нед(?:еля|ели|ель)|мес(?:яц|яцев|ца)|год(?:а|ов)?|час(?:а|ов)?|мин(?:ут|ы)?)"
_TIMELINE_RE = re.compile(
    rf"(?:срок(?:\s+поставки|\s+исполнения|\s+выполнения|\s+реализации|\s+готовности)?|поставка|поставки|выполнение|готовность)\s*[:\--]\s*(?P<value>(?:до\s+)?\d{{1,2}}\s*(?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)(?:\s+\d{{4}})?|{_DURATION}(?:\s+с\s+момента\s+[^.\n;]+)?)",
    re.IGNORECASE,
)
_DATE_RE = re.compile(
    r"(?:до\s+)?\d{1,2}\s*(?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)(?:\s+\d{4})?",
    re.IGNORECASE,
)
_DURATION_ANY_RE = re.compile(rf"(?P<value>{_DURATION}(?:\s+с\s+момента\s+[^.\n;]+)?)", re.IGNORECASE)
_BUDGET_RE = re.compile(
    r"(?:бюджет|лимит|ориентировочная\s+стоимость|примерно\s+на\s+сумму)\s*[:\--]?\s*(?P<value>(?:до\s+|от\s+)?\d[\d\s\u00A0]*(?:[.,]\d+)?(?:\s*[–-]\s*\d[\d\s\u00A0]*(?:[.,]\d+)?)?\s*(?:тыс\.?|млн\.?|млрд\.?|k|м)?\s*(?:₽|руб(?:лей|ля|ль)?\.?|р\.?|usd|eur|доллар(?:ов|а)?|\$|€)?)",
    re.IGNORECASE,
)
_ORG_QUOTED_RE = re.compile(r"\b(?:компания|ооо|ао|пао|зао|оао|ип)\s*[«\"'](?P<name>[^»\"']{2,80})[»\"']", re.IGNORECASE)
_ORG_PREFIX_RE = re.compile(r"\b(?P<kind>ООО|АО|ПАО|ЗАО|ОАО|ИП)\s+(?P<name>[A-Za-zА-Яа-яЁё0-9«»\"'._-][A-Za-zА-Яа-яЁё0-9«»\"' ._-]{1,60})")
_ORG_GENERIC_RE = re.compile(r"\bкомпания\s+(?P<name>[A-Za-zА-Яа-яЁё0-9«»\"'._-][A-Za-zА-Яа-яЁё0-9«»\"' ._-]{1,60})", re.IGNORECASE)
_ORG_PLACEHOLDER_RE = re.compile(r"<(?:ORGANIZATION|COMPANY|ORG)_NAME_\d+>", re.IGNORECASE)
_PHONE_PLACEHOLDER_RE = re.compile(r"<PHONE_NUMBER_\d+>", re.IGNORECASE)
_EMAIL_PLACEHOLDER_RE = re.compile(r"<EMAIL_ADDRESS_\d+>", re.IGNORECASE)
_PERSON_PLACEHOLDER_RE = re.compile(r"<PERSON_\d+>", re.IGNORECASE)
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE_RE = re.compile(r"(?:\+7|8)?[\s\-()]*\d{3}[\s\-()]*\d{3}[\s\-()]*\d{2}[\s\-()]*\d{2}")
_PERSON_NAME_RE = re.compile(r"\b([А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){1,2})\b")


def _clean_fragment(value: str) -> str:
    v = re.sub(r"\s+", " ", str(value or "")).strip(" .,-;:()<>\"'")
    return v


def _clean_item_name(name: str) -> str:
    v = str(name or "")
    parts = list(_LABEL_ANYWHERE.finditer(v))
    if parts:
        v = v[parts[-1].end():]
    v = _LABEL_PREFIX.sub("", v)
    v = re.sub(r"^\s*(?:\d+\s*[.)]\s*|[-*•]\s*)+", "", v)
    v = v.strip(" .,-;:()<>\"'")
    v = re.split(r"(?:\s{2,}|[.;:])", v)[0].strip(" .,-;:()")
    words = v.split()
    if len(words) > 8:
        v = " ".join(words[-8:])
    if v:
        v = v[0].upper() + v[1:]
    return v


def _looks_like_person_name(name: str) -> bool:
    n = (name or "").strip()
    if not n:
        return False
    bad = {"технопром", "компания", "клиент", "менеджер"}
    if n.lower() in bad:
        return False
    parts = n.split()
    return 2 <= len(parts) <= 3 and all(p[:1].isupper() for p in parts)


def _extract_items(text: str) -> list[str]:
    items: list[str] = []
    seen: set[str] = set()
    for line in (text or "").splitlines():
        for segment in re.split(r"[;,]", line):
            seg = segment.strip()
            if not seg:
                continue
            for pat in _ITEM_PATTERNS:
                m = pat.match(seg)
                if not m:
                    continue
                name = _clean_item_name(m.group("name"))
                qty_raw = (m.group("qty") or "").replace("\u00A0", " ").strip()
                qty = re.sub(r"\s+", " ", qty_raw)
                if not name or not qty:
                    continue
                if _BAD_ITEM_NAME.match(name):
                    tail = re.split(r"[—–:-]", name, maxsplit=1)
                    name = _clean_item_name(tail[-1]) if len(tail) > 1 else ""
                if not name or len(name) < 3:
                    continue
                if not re.search(r"[A-Za-zА-Яа-яЁё]", name):
                    continue
                qty_norm = qty.replace(" ", "").replace(",", ".")
                if not re.fullmatch(r"\d+(?:\.\d+)?", qty_norm):
                    continue
                low_name = name.lower().strip()
                if any(w in low_name for w in ["марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря", "января", "февраля", "млн", "руб", "бюджет", "срок", "дней", "дня", "день", "недел", "месяц", "год", "час", "минут"]):
                    continue
                # отсекаем общие слова, не являющиеся товаром/услугой
                generic_item_names = {"позиций", "позиции", "позиция", "штук", "штуки", "страниц", "страницы", "страница", "заявок", "заявки", "заявка", "документов", "документы"}
                if low_name in generic_item_names:
                    continue
                unit_raw = ""
                try:
                    unit_raw = m.group("unit") or ""
                except Exception:
                    unit_raw = ""
                unit = _clean_fragment(unit_raw).lower() if unit_raw else ""
                if unit in {"шт", "штук", ""}:
                    unit = "шт."
                elif unit in {"ед", "единица", "единицы"}:
                    unit = "ед."
                elif unit == "компл":
                    unit = "компл."
                item = f"{name} — {qty} {unit}"
                key = item.lower()
                if key not in seen and 2 < len(name) <= 90:
                    seen.add(key)
                    items.append(item)
                break
    return items[:20]


def _extract_organization(text: str) -> str:
    t = text or ""
    m = _ORG_QUOTED_RE.search(t)
    if m:
        return f"компания «{_clean_fragment(m.group('name'))}»"
    m = _ORG_PREFIX_RE.search(t)
    if m:
        kind = m.group('kind').upper()
        name = _clean_fragment(m.group('name'))
        return f"{kind} {name}".strip()
    m = _ORG_GENERIC_RE.search(t)
    if m:
        name = _clean_fragment(m.group('name'))
        # отсекаем хвосты типа "нужна поставка"
        name = re.split(r"\b(?:нужна|нужен|нужно|требуется|хотим|запрос)\b", name, maxsplit=1)[0].strip(" ,.-")
        if name and len(name) >= 2:
            return f"компания «{name}»"
    m = _ORG_PLACEHOLDER_RE.search(t)
    if m:
        return m.group(0)
    return ""


def _extract_timeline(text: str) -> str:
    t = text or ""
    for line in t.splitlines():
        if not re.search(r"срок|поставка|поставки|выполн|готовн|до\s+\d{1,2}", line, re.IGNORECASE):
            continue
        m = _TIMELINE_RE.search(line)
        if m:
            return _clean_fragment(m.group("value"))
        m = _DATE_RE.search(line)
        if m:
            return _clean_fragment(m.group(0))
    # fallback: любая дата дедлайна "до 15 марта"
    m = re.search(r"до\s+\d{1,2}\s*(?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)", t, re.IGNORECASE)
    if m:
        return _clean_fragment(m.group(0))
    for line in t.splitlines():
        if re.search(r"срок|поставка|выполн|готовн", line, re.IGNORECASE):
            m = _DURATION_ANY_RE.search(line)
            if m:
                return _clean_fragment(m.group("value"))
    return ""


def _extract_budget(text: str) -> str:
    for line in (text or "").splitlines():
        if not re.search(r"бюджет|лимит|стоимост|млн|руб|₽", line, re.IGNORECASE):
            continue
        m = _BUDGET_RE.search(line)
        if m:
            val = _clean_fragment(m.group("value"))
            digits = re.sub(r"\D", "", val)
            if len(digits) < 2 and not re.search(r"[₽$€]|руб|usd|eur|тыс|млн|млрд", val, re.IGNORECASE):
                continue
            # отбрасываем явный мусор
            if re.search(r"\b(какой|уточн|нужен)\b", val.lower()):
                continue
            return val
    # fallback: число + млн/руб
    m = re.search(r"(\d[\d\s\u00A0]*(?:[.,]\d+)?\s*[–-]\s*\d[\d\s\u00A0]*(?:[.,]\d+)?\s*(?:млн\.?|тыс\.?)\s*(?:руб(?:лей|ля|ль)?\.?|₽)?)", text or "", re.IGNORECASE)
    if m:
        return _clean_fragment(m.group(1))
    m = re.search(r"(\d[\d\s\u00A0]*(?:[.,]\d+)?\s*(?:млн\.?|тыс\.?)\s*(?:руб(?:лей|ля|ль)?\.?|₽))", text or "", re.IGNORECASE)
    if m:
        return _clean_fragment(m.group(1))
    return ""


def _extract_person(text: str) -> str:
    t = text or ""
    m = _PERSON_PLACEHOLDER_RE.search(t)
    if m:
        return m.group(0)
    # "Меня зовут Игорь Валерьевич"
    m = re.search(r"(?:меня зовут|контактное лицо|фио|имя)\s*[:\-]?\s*([А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){0,2})", t, re.IGNORECASE)
    if m:
        cand = _clean_fragment(m.group(1))
        if _looks_like_person_name(cand):
            return cand
    # подпись / "Игорь Валерьевич. Компания..." / отдельная строка
    for line in t.splitlines():
        line = line.strip()
        m = re.match(r"^([А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){1,2})[\.,\s\-]*(?:$|компания|$)", line)
        if m:
            cand = _clean_fragment(m.group(1))
            if _looks_like_person_name(cand):
                return cand
    # частый кейс из примера: "Игорь Валерьевич. Компания «ТехноПром»"
    m = re.search(r"\b([А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){1,2})\.\s*Компания\b", t)
    if m:
        cand = _clean_fragment(m.group(1))
        if _looks_like_person_name(cand):
            return cand
    return ""


def _detect_theme(text: str) -> str:
    low = (text or "").lower()
    if "подшипник" in low:
        return "Поставка промышленных подшипников"
    if "корпоративный сайт" in low or ("сайт" in low and "разработ" in low):
        return "Разработка корпоративного сайта"
    if "сайт" in low:
        return "Разработка сайта"
    if "лендинг" in low:
        return "Разработка лендинга"
    if "поставка" in low:
        return "Поставка"
    if "закуп" in low:
        return "Закупка"
    return ""


def extract_facts(text: str, role_hints: Any = None) -> dict[str, Any]:
    """Извлекает базовые факты из текста: позиции, сроки, бюджет, организация, контакты.

    Если переданы локальные ролевые подсказки (плейсхолдеры), контактное лицо
    и организация выбираются для клиента, а не для менеджера/нашей компании.
    """
    text = text or ""
    items = _extract_items(text)
    timeline = _extract_timeline(text)
    budget = _extract_budget(text)
    organization = _extract_organization(text)
    if role_hints is not None:
        for org in getattr(role_hints, "client_organizations", []) or []:
            organization = org
            break
        for org in getattr(role_hints, "our_organizations", []) or []:
            if organization == org:
                organization = ""

    phone = ""
    m = _PHONE_PLACEHOLDER_RE.search(text)
    if m:
        phone = m.group(0)
    else:
        m = _PHONE_RE.search(text)
        if m:
            phone = _clean_fragment(m.group(0))
    if role_hints is not None:
        for candidate in getattr(role_hints, "client_phones", []) or []:
            phone = candidate
            break

    email = ""
    m = _EMAIL_PLACEHOLDER_RE.search(text)
    if m:
        email = m.group(0)
    else:
        m = _EMAIL_RE.search(text)
        if m:
            email = m.group(0)
    if role_hints is not None:
        for candidate in getattr(role_hints, "client_emails", []) or []:
            email = candidate
            break

    person = _extract_person(text)
    if role_hints is not None:
        for candidate in getattr(role_hints, "client_persons", []) or []:
            person = candidate
            break

    fields: dict[str, str] = {}
    if organization:
        fields["Клиент/организация"] = organization
    if person:
        fields["Контактное лицо"] = person
    if phone:
        fields["Телефон"] = phone
    if email:
        fields["Email"] = email
    if items:
        fields["Состав/позиции"] = "; ".join(items)
    if timeline:
        fields["Срок"] = timeline
    if budget:
        fields["Бюджет/ограничения"] = budget

    summary_lines: list[str] = []
    if items:
        summary_lines.append("Запрошенные позиции:")
        summary_lines.extend(items)
    if timeline:
        summary_lines.append(f"Срок: {timeline}")
    if budget:
        summary_lines.append(f"Бюджет: {budget}")
    contact_bits = [x for x in (person, phone, email) if x]
    if organization or contact_bits:
        org_line = f"Клиент: {organization}" if organization else "Контакт"
        if contact_bits:
            org_line += " — " + ", ".join(contact_bits)
        summary_lines.append(org_line)

    theme = _detect_theme(text)
    title = ""
    if items:
        base = theme or "Предложение"
        short_items = "; ".join(items[:3])
        title = f"{base}: {short_items}" + (" ..." if len(items) > 3 else "")
    elif theme:
        title = theme

    description_lines: list[str] = []
    if theme and timeline:
        description_lines.append(f"{theme} в срок: {timeline}.")
    elif theme:
        description_lines.append(f"{theme}.")
    elif timeline:
        description_lines.append(f"Срок: {timeline}.")
    if items:
        description_lines.append("Состав поставки:")
        description_lines.extend(f"{idx}. {item}" for idx, item in enumerate(items, 1))
    description = "\n".join(description_lines)

    request_parts: list[str] = []
    if theme or items:
        head = theme or "Запрос"
        if items:
            head += ": " + "; ".join(items)
        request_parts.append(head.rstrip(" .") + ".")
    # если нет item-ов, но есть содержательный текст — берём суть из текста (коротко)
    if not items:
        # берём предложения/строки с содержанием (без контактов/мусора)
        chunks: list[str] = []
        for raw in re.split(r"[\n]+", text):
            raw = raw.strip()
            if not raw:
                continue
            # если строка длинная и содержит несколько предложений — разобьём
            if len(raw) > 120 and ". " in raw:
                chunks.extend([x.strip() for x in re.split(r"(?<=[.!?])\s+", raw) if x.strip()])
            else:
                chunks.append(raw)
        for raw in chunks:
            line = " ".join(raw.split()).strip(" -•\t")
            if not line:
                continue
            low = line.lower()
            if any(x in low for x in ["email", "@", "телефон", "контактное лицо", "меня зовут"]):
                continue
            if re.search(r"\bприоритет\b", low) and len(line) < 60:
                continue
            if re.search(r"\bбюджет\b", low) and len(line) < 60:
                continue
            # пропускаем слишком короткие/служебные
            if len(line) < 15:
                continue
            # не дублируем срок (добавим нормализованный ниже)
            if low.startswith("срок") and timeline:
                continue
            request_parts.append(line.rstrip(".") + ".")
            if len(" ".join(request_parts)) > 320:
                break
        # дедуп
        seen_parts = set()
        deduped = []
        for part in request_parts:
            k = part.lower()
            if k in seen_parts:
                continue
            seen_parts.add(k)
            deduped.append(part)
        request_parts = deduped[:4]

    if timeline and not any("срок" in p.lower() for p in request_parts):
        request_parts.append(f"Срок: {timeline}.")
    if budget and not any("бюджет" in p.lower() for p in request_parts):
        request_parts.append(f"Бюджет: {budget}.")
    if organization and not any(organization.lower()[:20] in p.lower() for p in request_parts):
        request_parts.append(f"Клиент: {organization}.")
    if person and not any(person.lower().split()[0] in p.lower() for p in request_parts if person.split()):
        request_parts.append(f"Контактное лицо: {person}.")
    request_summary = " ".join(request_parts).strip()

    return {
        "organization": organization,
        "phone": phone,
        "email": email,
        "person": person,
        "items": items,
        "timeline": timeline,
        "budget": budget,
        "theme": theme,
        "fields": fields,
        "summary_lines": summary_lines,
        "title": title,
        "description": description,
        "scope": items,
        "request_summary": request_summary,
    }


def has_facts(facts: dict[str, Any]) -> bool:
    return any(facts.get(k) for k in ("items", "timeline", "budget", "organization", "phone", "email", "person", "theme"))
