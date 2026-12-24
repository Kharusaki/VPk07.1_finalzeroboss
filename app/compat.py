"""Совместимость с окружениями, где setuptools>=81 убрал pkg_resources.

pymorphy2 (через natasha) ищет словари через pkg_resources.WorkingSet.
Если модуль отсутствует, подставляем минимальную обёртку поверх
importlib.metadata — без изменения зависимостей и без сетевых запросов.
"""

from __future__ import annotations

import sys
from importlib import metadata
from types import ModuleType
from typing import Any


def _ensure_inspect_getargspec() -> None:
    """Python 3.11+ убрал inspect.getargspec, нужен pymorphy2 0.9.1."""
    import inspect

    if hasattr(inspect, "getargspec"):
        return
    from collections import namedtuple

    _ArgSpec = namedtuple("ArgSpec", "args varargs keywords defaults")

    def getargspec(func: Any) -> Any:
        spec = inspect.getfullargspec(func)
        return _ArgSpec(spec.args, spec.varargs, spec.varkw, spec.defaults)

    inspect.getargspec = getargspec  # type: ignore[attr-defined]


def ensure_pkg_resources() -> None:
    _ensure_inspect_getargspec()
    try:
        import pkg_resources  # noqa: F401
        return
    except ImportError:
        pass

    class _EntryPoint:
        def __init__(self, ep: Any) -> None:
            self.name = ep.name
            self.value = ep.value

        def load(self) -> Any:
            return __import__(self.value.split(".")[0])

    class _WorkingSet:
        def iter_entry_points(self, group: str, name: str | None = None) -> list[_EntryPoint]:
            eps = metadata.entry_points(group=group)
            if name is not None:
                eps = [e for e in eps if e.name == name]
            return [_EntryPoint(e) for e in eps]

    shim = ModuleType("pkg_resources")
    shim.WorkingSet = _WorkingSet  # type: ignore[attr-defined]
    sys.modules["pkg_resources"] = shim


def get_morph_analyzer() -> Any:
    """Возвращает pymorphy2.MorphAnalyzer (через natasha) или None, если словарь недоступен."""
    ensure_pkg_resources()
    try:
        import pymorphy2
        return pymorphy2.MorphAnalyzer()
    except Exception:
        return None
