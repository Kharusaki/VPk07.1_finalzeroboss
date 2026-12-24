"""Абстракция LLM-провайдера. Никакие ключи и адреса моделей не хардкодятся в коде."""

from __future__ import annotations

from abc import ABC, abstractmethod

import httpx


class LLMError(RuntimeError):
    """Ошибка вызова LLM."""


class LLMProvider(ABC):
    @abstractmethod
    def complete(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
        """Вернуть текст ответа модели."""


class ProxyAPIProvider(LLMProvider):
    """OpenAI-совместимый вызов ProxyAPI (https://api.proxyapi.ru)."""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str,
        timeout: float = 60.0,
        reasoning_effort: str | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._api_key = api_key
        self._timeout = timeout
        self._reasoning_effort = (reasoning_effort or "").strip() or None

    def complete(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
        if not self._api_key:
            raise LLMError("Ключ ProxyAPI не задан: укажите PROXY_API_KEY или OPENAI_API_KEY в .env")
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
        }
        if self._reasoning_effort:
            payload["reasoning_effort"] = self._reasoning_effort
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(
                    f"{self._base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json=payload,
                )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        except httpx.HTTPStatusError as exc:
            detail = ""
            try:
                detail = f": {exc.response.text[:300]}"
            except Exception:
                detail = ""
            raise LLMError(f"LLM API вернул HTTP {exc.response.status_code}{detail}") from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"Ошибка соединения с LLM API: {exc.__class__.__name__}") from exc
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("LLM API вернул ответ в неожиданном формате") from exc
        if not isinstance(content, str):
            raise LLMError("LLM API вернул пустой/нестроковый ответ")
        return content
