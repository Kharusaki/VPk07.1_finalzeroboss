"""Streamlit UI — понятный портал обработки запросов и подготовки КП."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import html
import re

import httpx
import streamlit as st

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from app.config import Settings  # noqa: E402

settings = Settings.load()

st.set_page_config(page_title="СМАРТИ — портал обработки запросов", page_icon="📄", layout="wide")

st.markdown(
    """
    <style>
      @import url('https://fonts.googleapis.com/css2?family=Manrope:wght@400;500;600;700;800&display=swap');
      @import url('https://fonts.googleapis.com/css2?family=Material+Symbols+Rounded:opsz,wght,FILL,GRAD@20..48,400,0,0');

      :root {
        --bg: #2F3338;
        --bg2: #373B41;
        --card: #3C4148;
        --card-soft: #424852;
        --text: #ECF0F3;
        --muted: #C4CAD2;
        --border: #5C636D;
        --accent: #2F9B6F;
        --accent-2: #3BA87A;
        --accent-soft: rgba(47,155,111,0.18);
        --ok-bg:#25483A;
        --ok-fg:#DDF5E8;
        --warn-bg:#4A3F27;
        --warn-fg:#F6E6B8;
        --bad-bg:#4A3235;
        --bad-fg:#F6D9D9;
        --info-bg:#2A4440;
        --info-fg:#D8ECE6;
        --radius: 14px;
        --shadow: 0 8px 24px rgba(0,0,0,0.18);
      }

      html, body, [class*="css"], .stApp, [data-testid="stAppViewContainer"], [data-testid="stHeader"],
      [data-testid="stSidebar"], [data-testid="stMain"], [data-testid="stMainBlockContainer"],
      .stMarkdown, .stText, input, textarea,
      [data-baseweb="select"] *, [data-baseweb="input"] *, [data-baseweb="textarea"] *,
      p, label, li, a, h1, h2, h3, h4, h5, h6, div, span {
        font-family: 'Manrope', sans-serif !important;
      }
      /* Keep Streamlit/material icons intact (fixes "keyboard_double_arrow_right" text artifacts) */
      [data-testid="stIconMaterial"], [data-testid="stIconMaterial"] *,
      [data-testid="stSidebarCollapseButton"] *, [data-testid="stSidebarCollapsedControl"] *,
      [data-testid="stBaseButton-headerNoPadding"] *, [data-testid="stBaseButton-header"] *,
      [data-testid="collapsedControl"] *, [data-testid="stSidebarCollapseButton"] button *,
      span.material-icons, span.material-symbols-rounded, span.material-symbols-outlined,
      [class*="material-icons"], [class*="material-symbols"] {
        font-family: 'Material Symbols Rounded', 'Material Icons' !important;
        font-variation-settings: 'FILL' 0, 'wght' 400, 'GRAD' 0, 'opsz' 24;
        line-height: 1;
        font-size: 24px !important;
      }
      /* Fallback: if icon font fails to load, keep the control compact and readable */
      [data-testid="stSidebarCollapseButton"] button,
      [data-testid="stSidebarCollapsedControl"] button {
        color: var(--text) !important;
      }

      html, body, .stApp, [data-testid="stAppViewContainer"] { color: var(--text); font-size: 17px; }
      .stApp, [data-testid="stAppViewContainer"], [data-testid="stApp"], .main { background: var(--bg) !important; }

      /* Streamlit header / toolbar */
      header[data-testid="stHeader"] {
        background: rgba(47,51,56,0.92) !important;
        border-bottom: 1px solid rgba(255,255,255,0.06);
        backdrop-filter: blur(6px);
      }
      [data-testid="stToolbar"] { right: 1rem; }
      [data-testid="stAppDeployButton"], [data-testid="stAppDeployButton"] *,
      [data-testid="stDecoration"], [data-testid="stToolbar"] button, [data-testid="stToolbar"] * {
        font-family: 'Manrope', sans-serif !important;
        font-size: 14px !important;
      }
      [data-testid="stAppDeployButton"] button {
        border-radius: 10px !important;
        border: 1px solid var(--border) !important;
        color: var(--text) !important;
        background: transparent !important;
        font-weight: 600 !important;
      }

      .app-header {
        background: linear-gradient(180deg, #F3F5F7 0%, #E7EBEE 100%);
        border: 1px solid #C9D2D8;
        border-radius: 16px;
        padding: 20px 24px;
        margin: 18px 0 20px 0;
        box-shadow: 0 6px 18px rgba(0,0,0,0.10);
      }
      .brand { font-size: 30px !important; font-weight: 800 !important; line-height: 1.1 !important; margin: 0 !important; color: #1F6A45 !important; letter-spacing: 0.2px; }
      .brand-slogan { font-size: 16px !important; color: #44545D !important; margin-top: 8px !important; font-weight: 500; }

      [data-testid="stSidebar"] { background: var(--bg2) !important; border-right: 1px solid var(--border); }
      [data-testid="stSidebar"] * { color: var(--text) !important; }
      .block-container { padding-top: 5.2rem !important; padding-bottom: 2rem; max-width: 1520px; padding-left: 1.4rem !important; padding-right: 1.4rem !important; }
      [data-testid="stMainBlockContainer"] { padding-left: 1.2rem !important; padding-right: 1.2rem !important; }
      [data-testid="stAppViewContainer"] > .main { padding-top: 1rem; }

      /* Typography */
      h1, .h1 { font-size: 30px !important; font-weight: 800 !important; line-height: 1.2 !important; margin: 0 0 10px 0 !important; color: var(--text) !important; }
      h2, h3, .stSubheader, [data-testid="stSubheader"] p { font-size: 18px !important; font-weight: 700 !important; line-height: 1.3 !important; color: var(--text) !important; }
      p, li, label, .stMarkdown p, .stTextInput label p, .stTextArea label p, .stSelectbox label p, .stRadio label p, .stFileUploader label p,
      .stCaption, [data-testid="stCaptionContainer"] p {
        font-size: 16px !important; line-height: 1.6 !important; color: var(--text);
      }
      .note, .small, .caption-note { font-size: 14px !important; line-height: 1.55 !important; color: var(--muted) !important; }
      .muted { color: var(--muted) !important; font-size: 16px !important; line-height: 1.6 !important; }

      .card { background: var(--card); border: 1px solid var(--border); border-radius: var(--radius); padding: 18px 20px; color: var(--text); box-shadow: 0 2px 8px rgba(0,0,0,0.08); }
      .status {display:inline-block; padding:5px 12px; border-radius:999px; font-weight:700; font-size:14px; margin-bottom:10px;}
      .status-ok {background:var(--ok-bg); color:var(--ok-fg) !important;}
      .status-warn {background:var(--warn-bg); color:var(--warn-fg) !important;}
      .status-bad {background:var(--bad-bg); color:var(--bad-fg) !important;}
      .status-info {background:var(--info-bg); color:var(--info-fg) !important;}
      .kpi {background: var(--card); border:1px solid var(--border); border-radius:var(--radius); padding:14px 16px; min-height:74px;}
      .kpi-label {font-size:14px; color:var(--muted) !important; margin-bottom:4px; line-height:1.3;}
      .kpi-value {font-size:16px; font-weight:700; color:var(--text) !important; line-height:1.35;}

      /* Stepper radio */
      div[role="radiogroup"] {gap: 10px; flex-wrap: wrap;}
      div[role="radiogroup"] label {
        background: var(--card) !important; border: 1px solid var(--border) !important; border-radius: 12px !important;
        padding: 12px 16px !important; margin: 0 4px 6px 0 !important; min-height: 52px;
      }
      div[role="radiogroup"] label p, div[role="radiogroup"] label span, div[role="radiogroup"] label div {font-size: 16px !important; font-weight: 700 !important; color: var(--text) !important;}
      div[role="radiogroup"] label:has(input:checked) { border-color: var(--accent) !important; background: var(--accent-soft) !important; box-shadow: inset 0 0 0 2px var(--accent); }

      .stButton > button, .stDownloadButton > button {
        border-radius: 12px; font-weight: 700; min-height: 46px; font-size: 16px !important;
        background: var(--accent) !important; color: #F4FAF7 !important; border: 1px solid var(--accent) !important;
        font-family: 'Manrope', sans-serif !important;
      }
      .stButton > button:hover, .stDownloadButton > button:hover {filter: brightness(1.06);}
      .stButton > button[kind="secondary"], .stButton > button[data-testid="baseButton-secondary"],
      .stDownloadButton > button[kind="secondary"], .stDownloadButton > button[data-testid="baseButton-secondary"] {
        background: transparent !important; color: var(--text) !important; border: 1px solid var(--border) !important;
      }
      .stTextInput input, .stTextArea textarea, [data-baseweb="select"] > div {
        background: var(--card) !important; color: var(--text) !important; border-color: var(--border) !important;
        border-radius: 12px !important; font-size: 16px !important;
      }
      .stTextInput input::placeholder, .stTextArea textarea::placeholder { color: #9AA3AB !important; opacity: 1 !important; font-size: 16px !important; }
      [data-testid="stFileUploader"] section {background: var(--card) !important; border: 1px solid var(--border) !important; border-radius: 12px !important;}
      [data-testid="stFileUploader"] * {color: var(--text) !important; font-size: 16px !important;}
      [data-testid="stAlert"] { border: 1px solid var(--border); border-radius: 12px; }
      .stAlert p, .stAlert li, .stAlert span, .stAlert div { font-size: 16px !important; line-height: 1.55 !important; }
      details {background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 6px 10px;}
      details summary, details summary * {color: var(--text) !important; font-size: 16px !important;}
      .stDataFrame, [data-testid="stDataFrame"] {border: 1px solid var(--border); border-radius: 12px;}
      [data-testid="stDataFrame"] * {font-size: 15px !important;}
      hr {border-color: var(--border) !important;}
      code, pre {background: var(--bg2) !important; color: var(--text) !important; font-size: 14px !important;}

      .field-note { font-size: 14px !important; color: var(--muted) !important; margin-top: -2px; margin-bottom: 6px; }
      .warn-note { font-size: 15px !important; color: #F6E6B8 !important; margin: 4px 0 6px 0; line-height: 1.55; }
      .section-gap { height: 10px; }

      /* "What to fill" hints */
      .hint-card { background: #2A3A3F; border: 1px solid #4C7A70; border-left: 6px solid #3BA87A; border-radius: 14px; padding: 16px 18px; margin: 10px 0 14px 0; }
      .hint-card-title { font-size: 16px !important; font-weight: 800; color: #EAF6F1; margin-bottom: 10px; }
      .hint { background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.08); border-radius: 10px; padding: 10px 12px; margin: 8px 0; }
      .hint-title { font-size: 16px !important; font-weight: 700; color: #F0F6F4; margin-bottom: 4px; line-height: 1.45; }
      .hint .small, .hint div.small { font-size: 15px !important; color: #D4DEE2 !important; line-height: 1.55 !important; }

      /* sidebar CTA */
      .sidebar-cta { font-size: 18px; font-weight: 800; color: var(--text); margin: 8px 0 6px 0; }
      .api-status { font-size: 13px !important; color: var(--muted) !important; line-height: 1.4; }
    </style>
    """,
    unsafe_allow_html=True,
)

# Header
st.markdown(
    """
    <div class="app-header">
      <div class="brand">СМАРТИ</div>
      <div class="brand-slogan">От документа до КП — один клик.</div>
    </div>
    """,
    unsafe_allow_html=True,
)

def _api_url(path: str) -> str:
    return f"{settings.api_base_url.rstrip('/')}{path}"


def api_get(path: str, params: dict[str, Any] | None = None, timeout: float = 10.0, quiet: bool = False) -> Any:
    try:
        r = httpx.get(_api_url(path), params=params, timeout=timeout)
    except httpx.HTTPError as exc:
        if not quiet:
            st.warning(f"Не удалось получить данные от API: {exc}")
        return None
    if r.status_code != 200:
        if not quiet:
            st.error(f"Ошибка API ({r.status_code}): {r.text}")
        return None
    return r.json()



def api_get_bytes(path: str, params: dict[str, Any] | None = None, timeout: float = 20.0) -> bytes | None:
    try:
        r = httpx.get(_api_url(path), params=params, timeout=timeout)
    except httpx.HTTPError:
        return None
    if r.status_code != 200:
        return None
    return r.content

def api_post(path: str, payload: dict[str, Any] | None = None, timeout: float = 120.0, quiet: bool = False) -> Any:
    try:
        r = httpx.post(_api_url(path), json=payload or {}, timeout=timeout)
    except httpx.HTTPError as exc:
        if not quiet:
            st.error(f"Не удалось подключиться к API. Проверьте, что сервис API запущен. ({exc})")
        return None
    if r.status_code != 200:
        if not quiet:
            st.error(f"Ошибка API ({r.status_code}): {r.text}")
        return None
    return r.json()


def api_post_file(path: str, filename: str, content: bytes, data: dict[str, str], quiet: bool = False) -> Any:
    try:
        r = httpx.post(_api_url(path), files={"file": (filename, content)}, data=data, timeout=120.0)
    except httpx.HTTPError as exc:
        if not quiet:
            st.error(f"Не удалось подключиться к API. Проверьте, что сервис API запущен. ({exc})")
        return None
    if r.status_code != 200:
        if not quiet:
            st.error(f"Ошибка API ({r.status_code}): {r.text}")
        return None
    return r.json()


def check_api_health() -> bool:
    try:
        r = httpx.get(_api_url("/health"), timeout=1.5)
        return r.status_code == 200
    except Exception:
        return False




def _render_summary_block(text: str) -> None:
    t = (text or "").strip()
    if not t:
        st.write("Краткая суть не сформирована.")
        return
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    bullets = []
    for ln in lines:
        cleaned = ln.lstrip("-*• ").strip()
        if len(cleaned) > 2 and cleaned[0].isdigit() and cleaned[1:3] in (". ", ").", ": "):
            cleaned = cleaned[3:].strip()
        elif len(cleaned) > 2 and cleaned[0].isdigit() and cleaned[1] in ".):":
            cleaned = cleaned[2:].strip()
        if cleaned:
            bullets.append(cleaned)
    if len(bullets) > 1:
        for b in bullets[:10]:
            st.markdown(f"- {b}")
    else:
        st.write(bullets[0] if bullets else t)
def _deanon_text(text: str, mapping: dict[str, str] | None) -> str:
    if not text or not mapping:
        return text or ""
    out = str(text)
    for k, v in sorted(mapping.items(), key=lambda kv: len(str(kv[0])), reverse=True):
        if k:
            out = out.replace(str(k), str(v))
    return out


def _deanon_obj(obj: Any, mapping: dict[str, str] | None) -> Any:
    if not mapping:
        return obj
    if isinstance(obj, str):
        return _deanon_text(obj, mapping)
    if isinstance(obj, list):
        return [_deanon_obj(x, mapping) for x in obj]
    if isinstance(obj, dict):
        return {k: _deanon_obj(v, mapping) for k, v in obj.items()}
    return obj


_PLACEHOLDER_RE = re.compile(r"<[A-Z][A-Z0-9_]*_\d+>")


def _sanitize_user_text(value: Any) -> str:
    """Скрывает технические плейсхолдеры из пользовательского интерфейса."""
    text = "" if value is None else str(value)
    if not text:
        return ""
    return _PLACEHOLDER_RE.sub("[уточните данные]", text)


def _sanitize_user_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return _sanitize_user_text(obj)
    if isinstance(obj, list):
        return [_sanitize_user_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _sanitize_user_obj(v) for k, v in obj.items()}
    return obj
def human_status(status: str) -> tuple[str, str]:
    if status == "ok":
        return "Готово", "status-ok"
    if status == "escalated":
        return "Нужна проверка менеджера", "status-warn"
    if status == "schema_error":
        return "Ошибка обработки", "status-bad"
    return (status or "Неизвестно"), "status-info"


def human_reason(reason: str | None) -> str:
    if not reason:
        return ""
    mapping = {
        "no_matching_documents": "В базе проекта пока нет подходящих документов по этому вопросу.",
        "llm_error": "Модель ИИ временно недоступна или вернула ошибку.",
        "insufficient_data": "В документах недостаточно данных для точного ответа.",
        "Сервис получил некорректный ответ от ИИ. Нужна ручная проверка.": "ИИ вернул ответ в неправильном формате. Нужна ручная проверка.",
    }
    # common technical markers
    r = str(reason)
    for k, v in mapping.items():
        if k.lower() in r.lower():
            return v
    # hide raw low-level trace-like text
    if "api" in r.lower() or "http" in r.lower() or "json" in r.lower():
        return "Техническая ошибка при обработке. Проверьте подключение к API/модели и попробуйте снова."
    return r


def human_priority(value: str) -> str:
    return {"high": "Высокий", "medium": "Средний", "low": "Низкий"}.get((value or "").lower(), value or "-")


def human_confidence(value: str) -> str:
    return {"high": "Высокая", "medium": "Средняя", "low": "Низкая"}.get((value or "").lower(), value or "-")


def human_next_action(text: str | None, status: str) -> str:
    t = (text or "").strip()
    if t and t.lower() not in {"нужна ручная проверка", "need manual review", "передать менеджеру/техподдержку"}:
        return t
    if status in {"escalated", "schema_error"}:
        return "Передать менеджеру: проверить исходный запрос, уточнить недостающие данные и повторить обработку."
    return "Проверить результат и при необходимости уточнить детали у клиента."


def render_ingest_result(data: dict[str, Any]) -> None:
    result = data.get("result") or {}
    status = str(data.get("status") or "")
    mapping = data.get("mapping") if isinstance(data.get("mapping"), dict) else {}

    # Для менеджера показываем деанонимизированные значения (исходные ПДн остаются локально).
    display_result = _deanon_obj(result, mapping) if mapping else result
    display_result = _sanitize_user_obj(display_result)
    display_summary = _sanitize_user_text((display_result or {}).get("summary") or "")
    display_fields = (display_result or {}).get("fields") if isinstance((display_result or {}).get("fields"), dict) else {}

    render_status(status)
    st.markdown("#### Что понял сервис")
    _render_summary_block(display_summary)
    if mapping:
        st.markdown('<div class="note">ПДн показаны в расшифрованном виде (для менеджера). Во внешний LLM уходил только обезличенный текст.</div>', unsafe_allow_html=True)

    if display_fields:
        rows = []
        for k, v in display_fields.items():
            val = "" if v is None else str(v).strip()
            if not val or val.lower() == "не указано":
                continue
            rows.append({"Поле": str(k), "Значение": val})
        if rows:
            st.markdown("#### Извлечённые данные")
            st.dataframe(rows, use_container_width=True, hide_index=True)
        else:
            st.markdown('<div class="note">Конкретные поля не обнаружены — нужно уточнить данные у клиента.</div>', unsafe_allow_html=True)

    st.markdown("#### Следующий шаг")
    st.write(human_next_action((display_result or {}).get("next_action"), status))

    # Полезные индикаторы вместо "уверенности ИИ"
    proposal_missing = data.get("proposal_missing") or []
    total = 9
    missing_n = len(proposal_missing) if isinstance(proposal_missing, list) else 0
    filled = max(0, total - missing_n)
    pct = int(round((filled / total) * 100)) if total else 0
    st.markdown(
        f'<div class="note">Заполненность КП (по обязательным полям): {pct}% · Нужно уточнить: {missing_n} поле(я).</div>',
        unsafe_allow_html=True,
    )

    with st.expander("Служебная информация (для поддержки)"):
        st.write({
            "Статус обработки": status,
            "Документ": data.get("doc_id"),
            "Проект": data.get("project_id"),
            "Дедупликация": data.get("deduplicated"),
            "Причина": data.get("reason"),
        })
        if data.get("entities"):
            entity_labels = {
                "PERSON": "ФИО/имя",
                "PHONE_NUMBER": "телефон",
                "EMAIL_ADDRESS": "email",
                "ORGANIZATION": "организация",
                "LOCATION": "адрес/локация",
                "DATE_TIME": "дата",
            }
            labels = [entity_labels.get(e, e) for e in (data.get("entities") or [])]
            st.write("Обнаруженные типы персональных данных:", ", ".join(labels))
        if data.get("anonymized_text"):
            st.markdown("**Обезличенный текст (то, что ушло в LLM):**")
            st.text_area("Обезличенный текст", value=data.get("anonymized_text") or "", height=260, label_visibility="collapsed")
            st.download_button("Скачать обезличенный текст", data=(data.get("anonymized_text") or ""), file_name=f"{data.get('doc_id','document')}_anonymized.txt")
        if show_tech:
            st.markdown("**Технический JSON (для поддержки)**")
            st.json(data)

    missing = data.get("proposal_missing") or []
    if missing:
        labels = data.get("proposal_missing_labels") or missing
        nice = []
        for k, label in zip(missing, labels):
            if k == "offer.price":
                nice.append("стоимость поставки/услуги для клиента")
            elif k == "value.summary":
                nice.append("ценность/выгода для клиента")
            elif k == "next.contact":
                nice.append("контакт для следующего шага")
            else:
                nice.append(str(label))
        st.markdown('<div class="warn-note">Для готового КП нужно заполнить: ' + ", ".join(nice) + '.</div>', unsafe_allow_html=True)
    elif data.get("proposal_ready"):
        st.success("Данных достаточно: можно перейти в шаг «КП» и сгенерировать предложение.")


def render_status(status: str) -> None:
    label, cls = human_status(status)
    st.markdown(f'<span class="status {cls}">{label}</span>', unsafe_allow_html=True)


# ---------------- Sidebar (project/technical) ----------------
api_ok = check_api_health()

with st.sidebar:
    st.markdown('<div class="sidebar-cta">Проект клиента</div>', unsafe_allow_html=True)
    projects = api_get("/projects", quiet=True) or []
    # Показываем пользователю только названия проектов (без служебных ID).
    project_options: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for p in projects:
        pid = str(p.get("project_id") or "").strip()
        name = str(p.get("name") or "").strip()
        if not pid or pid in seen_ids:
            continue
        seen_ids.add(pid)
        # "default" не показываем как имя проекта
        display = name if name and name.lower() != "default" else "Мой проект"
        project_options.append({"id": pid, "label": display})

    if not project_options:
        project_options = [{"id": "default", "label": "Мой проект"}]

    id_to_label = {p["id"]: p["label"] for p in project_options}
    ids = [p["id"] for p in project_options]

    if "active_project_id" not in st.session_state or st.session_state["active_project_id"] not in ids:
        st.session_state["active_project_id"] = ids[0]

    project_id = st.selectbox(
        "Выберите проект",
        options=ids,
        index=ids.index(st.session_state["active_project_id"]),
        format_func=lambda pid: id_to_label.get(pid, pid),
        label_visibility="collapsed",
    )
    st.session_state["active_project_id"] = project_id

    st.markdown('<div class="sidebar-cta">Создать новый проект</div>', unsafe_allow_html=True)
    new_name = st.text_input("Название проекта", placeholder="Например: Клиент Ромашка", key="new_project_name", label_visibility="collapsed")
    st.markdown('<div class="note">* Укажите название проекта</div>', unsafe_allow_html=True)
    create_disabled = not bool((st.session_state.get("new_project_name") or "").strip())
    if st.button("Создать проект", use_container_width=True, disabled=create_disabled, type="primary"):
        res = api_post("/projects", {"name": new_name.strip()})
        if res and res.get("project_id"):
            st.session_state["active_project_id"] = res["project_id"]
            st.success("Проект создан.")
            st.rerun()

    st.divider()
    if api_ok:
        st.markdown('<div class="api-status">● Сервис подключён</div>', unsafe_allow_html=True)
    else:
        st.markdown('<div class="api-status">● Сервис не подключён (запустите API)</div>', unsafe_allow_html=True)
    show_tech = False
STEPS = [
    "1. Загрузка и обработка",
    "2. Результат",
    "3. КП",
    "4. Вопросы по базе",
    "5. Журнал",
]

# Навигация из кода должна выполняться ДО создания radio с тем же key.
if "_nav_to" in st.session_state:
    st.session_state["active_step"] = st.session_state.pop("_nav_to")

active_step = st.radio(
    "Выберите шаг",
    STEPS,
    horizontal=True,
    label_visibility="collapsed",
    key="active_step",
)

st.divider()
if active_step == STEPS[0]:
    st.subheader("Шаг 1. Загрузка документа")
    st.markdown('<p class="muted">Сначала выберите режим загрузки, затем загрузите файл(ы). Исходник сохранится в папке проекта, а во внешний LLM уйдёт только обезличенный текст.</p>', unsafe_allow_html=True)

    mode = st.radio(
        "Как загрузить документы?",
        ["Один документ", "Несколько документов (пакетом)"],
        horizontal=True,
        key="upload_mode",
    )

    col_a, col_b = st.columns([2, 1], gap="large")
    with col_a:
        multi = mode.startswith("Несколько")
        ups = st.file_uploader(
            "Файл(ы) документа" if multi else "Файл документа",
            type=["txt", "md", "json", "docx"],
            accept_multiple_files=multi,
            help="Поддерживаются .txt, .md, .json, .docx. PDF в MVP не поддерживается.",
        )
        files = ups if isinstance(ups, list) else ([ups] if ups else [])
        if not multi:
            default_doc_id = Path(files[0].name).stem if files else ""
            doc_id = st.text_input("Название/ID документа (необязательно)", value=default_doc_id, placeholder="Например: письмо_клиента_12_05")
            st.caption("Понятное имя поможет быстро найти документ в журнале и папке проекта.")
        else:
            doc_id = ""
            st.caption("При пакетной загрузке ID документов берутся из имён файлов.")

        btn_label = "Обработать документы" if multi else "Обработать документ"
        if st.button(btn_label, type="primary", disabled=not files, use_container_width=True):
            processed = []
            last = None
            with st.spinner("Обрабатываем: сохраняем исходник, скрываем ПДн, анализируем и сохраняем результат..."):
                for up in files:
                    doc_id_val = (doc_id.strip() if (not multi and doc_id.strip()) else Path(up.name).stem) or "document"
                    data = api_post_file("/ingest", up.name, up.getvalue(), {"doc_id": doc_id_val, "project_id": project_id})
                    if data:
                        processed.append(data)
                        last = data
            if last:
                st.session_state["last_ingest"] = last
                st.session_state["last_ingest_batch"] = processed
                st.success(f"Обработано документов: {len(processed)}. Открываю результат.")
                st.session_state["_nav_to"] = STEPS[1]
                st.rerun()

        
# ---------------- Step 2 ----------------
elif active_step == STEPS[1]:
    st.subheader("Шаг 2. Результат обработки")
    st.markdown('<p class="muted">Проверьте итог: что это за запрос, что извлечено, что делать дальше и какие поля можно передать в КП.</p>', unsafe_allow_html=True)

    last = st.session_state.get("last_ingest")
    if not last:
        rows = api_get("/results", {"project_id": project_id, "limit": 1}, timeout=5.0, quiet=True) or []
        if rows:
            row = rows[0]
            last = {
                "status": row.get("status"),
                "result": row.get("result") or {},
                "reason": row.get("reason"),
                "doc_id": row.get("doc_id"),
                "proposal_missing": [],
                "proposal_ready": False,
                "deduplicated": bool(row.get("deduplicated")),
                "entities": [],
                "anonymized_text": "",
            }
            st.caption("Показан последний обработанный документ из журнала.")
        else:
            st.info("Пока нет обработанных документов. Перейдите на шаг «Загрузка и обработка» и обработайте первый файл.")
            st.stop()

    # Деанонимизация для менеджера: подставляем реальные контакты из mapping (локально, без внешнего LLM).
    mappings = api_get(f"/projects/{project_id}/mappings", timeout=5.0, quiet=True) or {}
    if isinstance(last, dict) and isinstance(mappings, dict):
        mm = mappings.get(str(last.get("doc_id")), {})
        if isinstance(mm, dict) and mm and not last.get("mapping"):
            last = {**last, "mapping": mm}

    render_ingest_result(last)


# ---------------- Step 3 ----------------
elif active_step == STEPS[2]:
    st.subheader("Шаг 3. Черновик коммерческого предложения")
    st.markdown('<p class="muted">Сервис собирает КП по частям: часть полей заполняется автоматически из обработанных документов, недостающее нужно уточнить.</p>', unsafe_allow_html=True)

    if not api_ok:
        st.info("API недоступен — черновик КП появится после подключения. Нажмите «Проверить подключение / обновить» в панели слева.")

    state = api_get("/proposal/state", {"project_id": project_id}, timeout=5.0, quiet=True) or {}
    if not state:
        st.warning("Не удалось загрузить состояние КП. Проверьте подключение к API.")
    else:
        ready = state.get("ready")
        pct = state.get("progress_pct", 0)
        missing = state.get("missing_required") or []
        missing_hints = state.get("missing_hints") or []
        missing_labels = state.get("missing_labels") or missing

        top1, top2 = st.columns([2.2, 1])
        with top1:
            st.progress(pct / 100.0, text=f"Готовность КП: {pct}% (заполнено {len(state.get('filled_required', []))} из {state.get('required_total', 0)} обязательных полей)")
            if ready:
                st.success("Обязательные поля заполнены. Можно сформировать КП.")
            else:
                st.warning("Пока не хватает данных для готового КП. Дозаполните поля ниже.")
        with top2:
            if st.button("Обновить из документов", use_container_width=True):
                refreshed = api_get("/proposal/state", {"project_id": project_id, "refresh": True}, timeout=15.0, quiet=False)
                if refreshed is not None:
                    from datetime import datetime
                    st.session_state["proposal_last_refresh"] = datetime.now().strftime("%H:%M:%S")
                    st.session_state["proposal_form_ver"] = int(st.session_state.get("proposal_form_ver", 0)) + 1
                    st.rerun()
                else:
                    st.session_state["proposal_last_refresh"] = "error" 

        if not ready:
            st.markdown(
                """
<div class="card" style="border-left:6px solid #F0A33A; background:#2A2418; margin: 8px 0 12px 0;">
  <div style="font-size:18px; font-weight:700; color:#F7E7B5; margin-bottom:6px;">
    Пока не хватает данных для готового КП
  </div>
  <div style="font-size:16px; color:#E8DCC2; line-height:1.6;">
    Дозаполните обязательные поля ниже — после этого можно сформировать КП.
  </div>
</div>
""",
                unsafe_allow_html=True,
            )
            if missing_hints:
                hint_items = []
                for item in missing_hints:
                    label = html.escape(str(item.get("label", item.get("key", ""))))
                    hint = html.escape(str(item.get("hint", "")))
                    hint_items.append(
                        f'<div class="hint"><div class="hint-title">{label}</div>'
                        f'<div class="small">{hint}</div></div>'
                    )
                st.markdown(
                    '<div class="hint-card">'
                    '<div class="hint-card-title">Что нужно заполнить перед формированием КП</div>'
                    + "".join(hint_items)
                    + '</div>',
                    unsafe_allow_html=True,
                )
            else:
                labels_html = "".join(
                    f'<div class="hint"><div class="hint-title">{html.escape(str(label))}</div></div>'
                    for label in missing_labels
                )
                st.markdown(
                    '<div class="hint-card">'
                    '<div class="hint-card-title">Что нужно заполнить перед формированием КП</div>'
                    + labels_html
                    + '</div>',
                    unsafe_allow_html=True,
                )
            if state.get("review_required"):
                st.warning("«Что можем предложить» предзаполнено из пожеланий клиента — проверьте и поправьте под реальные возможности перед отправкой.")
            needs = state.get("needs_confirmation") or []
            if needs:
                items_html = "".join(
                    f"<li>{html.escape(_sanitize_user_text(item))}</li>" for item in needs[:20]
                )
                st.markdown(
                    '<div class="hint-card" style="border-left-color:#E8B85A; background:#3B3526; border-color:#7A6538;">'
                    '<div class="hint-card-title">Что нужно уточнить перед отправкой</div>'
                    f'<ul style="margin:0; padding-left:20px; font-size:16px; line-height:1.6; color:#F3E9C8;">{items_html}</ul>'
                    '</div>',
                    unsafe_allow_html=True,
                )

        proposal = state.get("proposal") or {}
        st.markdown("#### Данные для КП")
        st.caption("Заполните обязательные поля. Данные из документов подставляются автоматически — проверьте и поправьте при необходимости.")

        with st.expander("Предзаполненные данные КП (JSON для демонстрации)", expanded=True):
            st.markdown('<div class="note">Это служебный формат данных, который сервис собрал из документов. Его можно показать на демонстрации до формирования КП. Основные поля ниже уже заполнены на основе этих данных.</div>', unsafe_allow_html=True)
            st.json(_sanitize_user_obj(proposal))
        _lr = str(st.session_state.get("proposal_last_refresh") or "")
        if _lr and _lr != "error":
            st.success(f"Черновик КП пересобран из документов проекта (обновлено в {_lr}).")
            st.session_state["proposal_last_refresh"] = ""
        elif _lr == "error":
            st.error("Не удалось обновить черновик из документов. Проверьте, что API запущен.")
            st.session_state["proposal_last_refresh"] = "" 

        form_ver = int(st.session_state.get("proposal_form_ver", 0))
        k = lambda name: f"cp_{name}_{project_id}_{form_ver}"
        c1, c2 = st.columns(2, gap="large")
        with c1:
            client_name = st.text_input("Компания", value=((proposal.get("client") or {}).get("name") or ""), placeholder="Например: ООО Ромашка", key=k("company"))
            contact_name = st.text_input("ФИО контактного лица *", value=((proposal.get("client") or {}).get("contact_name") or ""), placeholder="Например: Иванов Иван Иванович", key=k("contact_name"))
            contact_email = st.text_input("Email для связи (email или телефон обязателен) *", value=((proposal.get("client") or {}).get("email") or ""), placeholder="name@company.ru", key=k("email"))
            contact_phone = st.text_input("Номер телефона для связи (email или телефон обязателен) *", value=((proposal.get("client") or {}).get("phone") or ""), placeholder="+7 ...", key=k("phone"))
            req_summary = st.text_area("Суть запроса клиента (цель, показатели, что нужно) *", value=((proposal.get("request") or {}).get("summary") or ""), height=180, placeholder="Например: Поставка промышленных подшипников — 2 500 шт.", key=k("summary"))
            req_budget = st.text_input("Желаемый бюджет *", value=((proposal.get("request") or {}).get("budget") or ""), placeholder="Например: 4–6 млн руб.", key=k("budget"))
        with c2:
            offer_timeline = st.text_input("Желаемый срок клиента (если назван)", value=((proposal.get("offer") or {}).get("timeline") or ""), placeholder="Например: до 15 марта", key=k("timeline"))
            offer_delivery_term = st.text_input("Наш срок поставки/выполнения *", value=((proposal.get("offer") or {}).get("delivery_term") or ""), placeholder="Например: до 20 марта", key=k("delivery_term"))
            offer_scope = st.text_area("Состав предложения (позиции/услуги, количество)", value="\n".join((proposal.get("offer") or {}).get("scope") or []), height=110, placeholder="Одна позиция на строку", key=k("scope"))
            offer_desc = st.text_area("Что можем предложить (проверьте и поправьте под реальные возможности) *", value=((proposal.get("offer") or {}).get("description") or ""), height=130, placeholder="Опишите, что можем предложить по запросу клиента", key=k("offer_desc"))
            review_checked = st.checkbox("Проверил(а) «Что можем предложить» под реальные возможности", value=False, key=k("review_checked"))
            offer_price = st.text_input("Наша стоимость *", value=((proposal.get("offer") or {}).get("price") or ""), placeholder="Например: 5 200 000 ₽", key=k("price"))
            notes_val = _sanitize_user_text((proposal.get("notes") or ""))
            if notes_val.strip():
                note_items = []
                for line in notes_val.splitlines():
                    clean = line.lstrip("-• ").strip()
                    if clean:
                        note_items.append(
                            f'<div class="hint"><div class="small" style="font-size:16px !important; color:#ECF4F1 !important; line-height:1.6 !important;">{html.escape(clean)}</div></div>'
                        )
                st.markdown(
                    '<div class="hint-card" style="margin-bottom:8px;">'
                    '<div class="hint-card-title">Что нужно запомнить менеджеру</div>'
                    + "".join(note_items)
                    + '</div>',
                    unsafe_allow_html=True,
                )
            notes = st.text_area("Примечания для менеджера (внутренние, можно отредактировать)", value=notes_val, height=110, key=k("notes"))

        # Исходный черновик описания фиксируем один раз на версию формы,
        # чтобы случайное нажатие кнопок не считалось подтверждением менеджера.
        if k("original_desc") not in st.session_state:
            st.session_state[k("original_desc")] = ((proposal.get("offer") or {}).get("description") or "").strip()
        desc_confirmed = bool(review_checked) or offer_desc.strip() != st.session_state[k("original_desc")]

        def _updates() -> dict[str, Any]:
            # legacy combined contact для совместимости
            contact_combined = "; ".join([x for x in [contact_name.strip(), contact_phone.strip(), contact_email.strip()] if x])
            title = (req_summary.strip().splitlines()[0] if req_summary.strip() else "Коммерческое предложение").strip()
            title = title[:90]
            updates = {
                "client.name": client_name,
                "client.contact_name": contact_name,
                "client.email": contact_email,
                "client.phone": contact_phone,
                "client.contact": contact_combined,
                "request.summary": req_summary,
                "request.budget": req_budget,
                "offer.title": title,
                "offer.scope": [x.strip() for x in offer_scope.splitlines() if x.strip()],
                "offer.timeline": offer_timeline,
                "offer.delivery_term": offer_delivery_term,
                "offer.price": offer_price,
                "notes": notes,
            }
            if desc_confirmed:
                updates["offer.description"] = offer_desc
            return updates

        b1, b2 = st.columns([1, 1])
        with b1:
            if st.button("Сохранить черновик", use_container_width=True):
                ok_all = True
                for k, v in _updates().items():
                    r = api_post("/proposal/field", {"project_id": project_id, "key": k, "value": v})
                    if r is None:
                        ok_all = False
                        break
                if ok_all:
                    st.success("Черновик КП сохранён.")
                    st.rerun()
        with b2:
            if st.button("Сформировать КП", type="primary", use_container_width=True):
                ok_all = True
                for k, v in _updates().items():
                    r = api_post("/proposal/field", {"project_id": project_id, "key": k, "value": v})
                    if r is None:
                        ok_all = False
                        break
                if ok_all:
                    with st.spinner("Проверяем данные и формируем коммерческое предложение..."):
                        gen = api_post("/proposal/generate", {"project_id": project_id})
                    if gen:
                        st.session_state["last_cp"] = gen
                        st.rerun()

        gen = st.session_state.get("last_cp")
        if gen:
            st.divider()
            st.markdown("### Результат формирования КП")
            if gen.get("status") == "ok":
                st.success("КП сформировано. Текст ниже можно отредактировать перед отправкой.")
                cp_text = st.text_area(
                    "Текст КП (можно редактировать)",
                    value=gen.get("markdown") or "",
                    height=420,
                    key="cp_editable_text",
                )
                st.download_button("Скачать КП (текст)", data=cp_text, file_name=f"kp_{project_id}.md", mime="text/markdown")
                with st.expander("Структурированные данные КП (JSON)"):
                    st.json(gen.get("proposal"))
            else:
                st.error(gen.get("message") or "КП пока не готово: заполните обязательные поля.")
                miss = gen.get("missing_labels") or gen.get("missing_required") or []
                missing_keys = gen.get("missing_required") or []
                if miss:
                    lines = []
                    for k, m in zip(missing_keys + [""]*len(miss), miss):
                        if k == "offer.price":
                            lines.append("Нужно указать стоимость поставки/услуги для клиента")
                        else:
                            lines.append(str(m))
                    st.markdown('<div class="warn-note">Нужно заполнить: ' + ", ".join(lines) + '.</div>', unsafe_allow_html=True)
                if show_tech and gen.get("errors"):
                    st.code("\n".join(gen.get("errors")))

        versions = api_get("/proposal/versions", {"project_id": project_id}, timeout=5.0, quiet=True) or []
        if versions:
            with st.expander("Сохранённые версии КП"):
                for v in versions:
                    vid = v.get("id")
                    st.markdown(f"**Версия #{vid}** — {v.get('created_at')}")
                    c1, c2 = st.columns(2)
                    with c1:
                        b = api_get_bytes(f"/proposal/versions/{vid}/download", {"project_id": project_id, "kind": "md"}) if vid else None
                        st.download_button("Скачать MD", data=(b or b""), file_name=f"proposal_v{vid}.md", key=f"pv-md-{vid}", disabled=not bool(b))
                    with c2:
                        b = api_get_bytes(f"/proposal/versions/{vid}/download", {"project_id": project_id, "kind": "json"}) if vid else None
                        st.download_button("Скачать JSON", data=(b or b""), file_name=f"proposal_v{vid}.json", key=f"pv-json-{vid}", disabled=not bool(b))


# ---------------- Step 4 ----------------
elif active_step == STEPS[3]:
    st.subheader("Шаг 4. Вопросы по базе проекта")
    st.markdown('<p class="muted">Задайте вопрос по документам проекта. Ответ формируется по найденным данным. Если данных нет — сервис честно скажет об этом.</p>', unsafe_allow_html=True)

    if "chat_history" not in st.session_state:
        st.session_state["chat_history"] = []

    # История чата
    for i, item in enumerate(st.session_state["chat_history"]):
        q_text = html.escape(str(item.get("q", "")))
        st.markdown(
            f'<div class="card" style="margin-bottom:10px;"><div style="font-size:13px;color:var(--muted);margin-bottom:6px;font-weight:600;">Вы</div>'
            f'<div style="font-size:16px;line-height:1.6;white-space:pre-wrap;">{q_text}</div></div>',
            unsafe_allow_html=True,
        )
        answer = html.escape(_sanitize_user_text(item.get("a", "")))
        sources = item.get("sources") or []
        src_text = ""
        if sources:
            parts = []
            for src in sources[:3]:
                doc = src.get("doc_id") or "документ"
                parts.append(html.escape(str(doc)))
            src_text = " [источник: " + ", ".join(parts) + "]"
        st.markdown(
            f'<div class="card" style="margin-bottom:14px;border-left:4px solid #2E8B63;">'
            f'<div style="font-size:13px;color:var(--muted);margin-bottom:6px;font-weight:600;">СМАРТИ</div>'
            f'<div style="font-size:16px;line-height:1.6;white-space:pre-wrap;">{answer}{html.escape(src_text)}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        if item.get("escalated"):
            st.markdown('<div class="note">Ответу не хватает подтверждённых данных — проверьте документы или уточните вопрос.</div>', unsafe_allow_html=True)

    question = st.text_area(
        "Ваш вопрос",
        key="chat_question",
        height=90,
        placeholder="Например: Какой бюджет у клиента? Какой срок поставки? Какой контактный email?",
    )
    c1, c2 = st.columns([1, 1])
    with c1:
        ask = st.button("Получить ответ", type="primary", use_container_width=True)
    with c2:
        if st.button("Очистить историю", use_container_width=True):
            st.session_state["chat_history"] = []
            st.rerun()

    if ask:
        q = (question or "").strip()
        if not q:
            st.warning("Введите вопрос.")
        else:
            with st.spinner("Ищу ответ по документам проекта..."):
                resp = api_post("/chat", {"question": q, "project_id": project_id}, timeout=60.0)
            if resp:
                st.session_state["chat_history"].append({
                    "q": q,
                    "a": resp.get("answer") or "",
                    "sources": resp.get("sources") or [],
                    "escalated": bool(resp.get("escalated")),
                })
                st.rerun()
            else:
                st.error("Не удалось получить ответ от сервиса. Проверьте подключение API/LLM.")

    st.markdown('<div class="note">Важно: во внешний LLM уходят только обезличенные данные. Ответы показываются менеджеру по данным проекта.</div>', unsafe_allow_html=True)


# ---------------- Step 5 ----------------
elif active_step == STEPS[4]:
    st.subheader("Шаг 5. Журнал и контроль")
    st.markdown('<p class="muted">Лог действий по проекту: что загружено, что обработано, какой статус и что делать дальше.</p>', unsafe_allow_html=True)

    audit_rows = api_get("/audit", {"project_id": project_id, "limit": 100}, timeout=5.0, quiet=True) or []
    docs = api_get("/documents", {"project_id": project_id}, timeout=5.0, quiet=True) or []
    res_rows = api_get("/results", {"project_id": project_id, "limit": 100}, timeout=5.0, quiet=True) or []

    # карты для быстрого доступа
    by_doc: dict[str, dict[str, Any]] = {}
    for r in res_rows:
        by_doc.setdefault(str(r.get("doc_id")), r)
    docs_by_doc_id = {str(d.get("doc_id")): d for d in docs}

    st.markdown("#### Журнал действий")
    mappings = api_get(f"/projects/{project_id}/mappings", timeout=5.0, quiet=True) or {}
    if res_rows or docs:
        # строим человекочитаемый лог
        rows = []
        # события обработки (есть результат)
        for r in res_rows:
            doc_id = str(r.get("doc_id") or "")
            d = docs_by_doc_id.get(doc_id, {})
            meta = d.get("meta") or {}
            filename = meta.get("source_filename") or meta.get("filename") or doc_id
            status = str(r.get("status") or "")
            status_label, _ = human_status(status)
            rr_view = _deanon_obj(r.get("result") or {}, mappings.get(doc_id, {})) if isinstance(mappings, dict) else (r.get("result") or {})
            rr_view = _sanitize_user_obj(rr_view)
            next_action = _sanitize_user_text(human_next_action((rr_view or {}).get("next_action"), status))
            rows.append({
                "Время": r.get("created_at") or d.get("created_at") or "",
                "Событие": "Документ обработан",
                "Документ": filename,
                "Статус": status_label,
                "Что сделать": next_action,
                "_doc_id": doc_id,
                "_doc_db_id": d.get("id"),
            })
        # документы без результата (редко, но полезно)
        seen = {x["_doc_id"] for x in rows}
        for d in docs:
            doc_id = str(d.get("doc_id") or "")
            if doc_id in seen:
                continue
            meta = d.get("meta") or {}
            filename = meta.get("source_filename") or meta.get("filename") or doc_id
            rows.append({
                "Время": d.get("created_at") or "",
                "Событие": "Документ загружен",
                "Документ": filename,
                "Статус": "Загружен",
                "Что сделать": "Открыть результат или запустить обработку",
                "_doc_id": doc_id,
                "_doc_db_id": d.get("id"),
            })

        # показываем таблицу (без внутренних id)
        view_rows = [{k: v for k, v in row.items() if not k.startswith("_")} for row in rows]
        st.dataframe(view_rows, use_container_width=True, hide_index=True)
    else:
        st.info("В этом проекте пока нет действий.")

    st.markdown("#### Документы (открыть / скачать)")
    if docs:
        by_doc_result = by_doc
        for d in docs:
            meta = d.get("meta") or {}
            doc_id = str(d.get("doc_id") or "")
            doc_db_id = d.get("id")
            title = meta.get("source_filename") or meta.get("filename") or doc_id
            rr = by_doc_result.get(doc_id, {})
            status_label, _ = human_status(str(rr.get("status") or ""))
            with st.expander(f"{title} · {status_label} · {d.get('created_at','')}"):
                # саммари
                if rr:
                    rr_view = _deanon_obj(rr.get("result") or {}, mappings.get(doc_id, {})) if isinstance(mappings, dict) else (rr.get("result") or {})
                    rr_view = _sanitize_user_obj(rr_view)
                    st.markdown("**Краткая суть**")
                    _render_summary_block(str((rr_view or {}).get("summary") or ""))
                    st.markdown("**Что сделать дальше**")
                    st.write(_sanitize_user_text(human_next_action((rr_view or {}).get("next_action"), str(rr.get("status") or ""))))
                else:
                    st.caption("Результат обработки пока не найден.")

                # скачивание
                cA, cB, cC = st.columns(3)
                with cA:
                    b = api_get_bytes(f"/documents/{doc_db_id}/download", {"kind": "original", "actor_role": "manager"}) if doc_db_id else None
                    st.download_button("Скачать исходный", data=(b or b""), file_name=f"{doc_id}_original.txt", key=f"dl-orig-{doc_db_id}", disabled=not bool(b))
                with cB:
                    b = api_get_bytes(f"/documents/{doc_db_id}/download", {"kind": "anonymized"}) if doc_db_id else None
                    st.download_button("Скачать обезличенный", data=(b or b""), file_name=f"{doc_id}_anonymized.txt", key=f"dl-anon-{doc_db_id}", disabled=not bool(b))
                with cC:
                    b = api_get_bytes(f"/documents/{doc_db_id}/download", {"kind": "mapping", "actor_role": "manager"}) if doc_db_id else None
                    st.download_button("Скачать mapping (служеб.)", data=(b or b""), file_name=f"{doc_id}_mapping.json", key=f"dl-map-{doc_db_id}", disabled=not bool(b))

                # просмотр
                v1, v2 = st.columns(2)
                with v1:
                    if st.button("Показать исходный текст", key=f"view_orig_{doc_db_id}"):
                        view = api_get(f"/documents/{doc_db_id}/view", {"kind": "original", "project_id": project_id, "actor_role": "manager"}, quiet=True) if doc_db_id else None
                        if view:
                            st.session_state[f"doc_view_{doc_db_id}_original"] = view.get("content", "")
                        else:
                            st.warning("Не удалось открыть исходный текст.")
                with v2:
                    if st.button("Показать обезличенный текст", key=f"view_anon_{doc_db_id}"):
                        view = api_get(f"/documents/{doc_db_id}/view", {"kind": "anonymized", "project_id": project_id, "actor_role": "manager"}, quiet=True) if doc_db_id else None
                        if view:
                            st.session_state[f"doc_view_{doc_db_id}_anonymized"] = view.get("content", "")
                        else:
                            st.warning("Не удалось открыть обезличенный текст.")

                if st.session_state.get(f"doc_view_{doc_db_id}_original"):
                    st.markdown("**Исходный текст**")
                    st.text_area("Исходный", st.session_state.get(f"doc_view_{doc_db_id}_original", ""), height=220, key=f"ta_orig_{doc_db_id}")
                if st.session_state.get(f"doc_view_{doc_db_id}_anonymized"):
                    st.markdown("**Обезличенный текст (то, что ушло в LLM)**")
                    st.text_area("Обезличенный", st.session_state.get(f"doc_view_{doc_db_id}_anonymized", ""), height=220, key=f"ta_anon_{doc_db_id}")
    else:
        st.info("В этом проекте пока нет документов.")

    with st.expander("Журнал действий (аудит)"):
        st.markdown('<div class="note">Технические события для контроля: обработка, просмотр оригинала, ошибки.</div>', unsafe_allow_html=True)
        if audit_rows:
            def _action(a: dict[str, Any]) -> str:
                reason = str(a.get("reason") or "")
                status = str(a.get("status") or "")
                raw = a.get("raw_response") or ""
                if reason.startswith("view_deanonymized:"):
                    kind = reason.split(":", 1)[-1]
                    return f"Просмотр деанонимизированных данных ({kind})"
                if status in {"ok", "escalated", "schema_error"} and raw != "ui_view":
                    return "Обработка документа"
                return reason or "Событие"
            view = []
            for a in audit_rows:
                view.append({
                    "Время": a.get("created_at"),
                    "Действие": _action(a),
                    "Документ": a.get("doc_id"),
                    "Статус": a.get("status"),
                    "Комментарий": a.get("reason"),
                })
            st.dataframe(view, use_container_width=True, hide_index=True)
        else:
            st.caption("Записей аудита пока нет.")
