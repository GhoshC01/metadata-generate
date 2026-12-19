"""Ollama REST client: /api/chat, /api/embed, /api/tags."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


class OllamaError(RuntimeError):
    pass


class OllamaService:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self.base_url = self.settings.ollama_base_url.rstrip("/")
        self.timeout = httpx.Timeout(self.settings.ollama_timeout)
        if self.base_url.startswith("http://"):
            logger.warning(
                "Ollama URL uses HTTP. Prefer HTTPS for sensitive remote documents."
            )

    def _url(self, path: str) -> str:
        return f"{self.base_url}/api/{path.lstrip('/')}"

    def _post(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(self.settings.ollama_max_retries):
            try:
                with httpx.Client(timeout=self.timeout, follow_redirects=False) as client:
                    response = client.post(self._url(endpoint), json=payload)
                if response.status_code in {429, 502, 503, 504}:
                    raise OllamaError(f"{endpoint} HTTP {response.status_code}")
                if response.status_code >= 400:
                    raise OllamaError(
                        f"{endpoint} HTTP {response.status_code}: {response.text[:300]}"
                    )
                data = response.json()
                if isinstance(data, dict) and data.get("error"):
                    raise OllamaError(str(data["error"]))
                return data
            except (httpx.TimeoutException, httpx.TransportError, OllamaError) as exc:
                last_error = exc
                if attempt == self.settings.ollama_max_retries - 1:
                    break
                time.sleep(2**attempt)
        raise OllamaError(f"Ollama {endpoint} failed: {last_error}") from last_error

    def health(self) -> dict[str, Any]:
        try:
            with httpx.Client(timeout=httpx.Timeout(10.0), follow_redirects=False) as client:
                response = client.get(self._url("tags"))
            if response.status_code != 200:
                return {"ok": False, "models": []}
            models = [m.get("name") for m in response.json().get("models", [])]
            return {"ok": True, "models": models}
        except Exception as exc:  # noqa: BLE001
            logger.debug("Ollama health check failed: %s", exc)
            return {"ok": False, "models": []}

    def embed(self, texts: list[str], *, truncate: bool = True) -> list[list[float]]:
        if not texts:
            return []
        data = self._post(
            "embed",
            {
                "model": self.settings.embedding_model,
                "input": texts,
                "truncate": truncate,
            },
        )
        embeddings = data.get("embeddings")
        if not isinstance(embeddings, list) or len(embeddings) != len(texts):
            raise OllamaError("Unexpected embedding response shape")
        return embeddings

    def chat(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any] | None = None,
        temperature: float | None = None,
        num_predict: int | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.settings.llm_model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "options": {
                "temperature": (
                    self.settings.llm_temperature if temperature is None else temperature
                ),
                "num_ctx": self.settings.llm_context_size,
                "num_predict": (
                    self.settings.llm_num_predict if num_predict is None else num_predict
                ),
            },
        }
        if schema is not None:
            payload["format"] = schema
        data = self._post("chat", payload)
        if data.get("done_reason") == "length":
            raise OllamaError("Incomplete LLM output (context/predict limit reached)")
        message = data.get("message") or {}
        content = message.get("content")
        if not isinstance(content, str):
            raise OllamaError("Missing LLM message content")
        return {"content": content, "raw": data}
