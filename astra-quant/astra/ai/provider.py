"""AI provider adapter.

One interface, several back-ends:
  none               -> AI disabled; agents use deterministic text
  local              -> any OpenAI-compatible local server (Ollama, LM Studio,
                        llama.cpp server); default http://127.0.0.1:11434/v1
  astra / openai_compatible -> any OpenAI-compatible HTTP endpoint

Responses must be JSON matching a pydantic schema; anything else is
rejected. AI output is used for narrative text only — never for prices,
signals, sizes or risk decisions.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from astra.core.config import Settings
from astra.core.logging import get_logger, redact

log = get_logger("ai")
T = TypeVar("T", bound=BaseModel)


class AIUnavailable(RuntimeError):
    pass


class AIResponseError(RuntimeError):
    pass


class AIProvider(ABC):
    name: str = "none"
    model: str | None = None

    @property
    def enabled(self) -> bool:
        return True

    @abstractmethod
    async def complete_json(self, system: str, user: str, schema: type[T]) -> T:
        ...

    async def aclose(self) -> None:
        pass


class DisabledProvider(AIProvider):
    name = "none"

    @property
    def enabled(self) -> bool:
        return False

    async def complete_json(self, system: str, user: str, schema: type[T]) -> T:
        raise AIUnavailable("AI provider disabled (ASTRA_AI_PROVIDER=none)")


class OpenAICompatibleProvider(AIProvider):
    def __init__(self, name: str, base_url: str, model: str, api_key: str | None = None,
                 timeout: float = 60.0, transport: httpx.AsyncBaseTransport | None = None,
                 max_attempts: int = 2):
        self.name, self.model, self.max_attempts = name, model, max_attempts
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.AsyncClient(base_url=base_url.rstrip("/"), headers=headers,
                                         timeout=timeout, transport=transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def complete_json(self, system: str, user: str, schema: type[T]) -> T:
        schema_txt = json.dumps(schema.model_json_schema())
        messages = [
            {"role": "system", "content": f"{system}\n\nReply with ONE JSON object only, matching "
                                          f"this JSON schema:\n{schema_txt}"},
            {"role": "user", "content": user},
        ]
        last_err = ""
        for attempt in range(self.max_attempts):
            try:
                r = await self._client.post("/chat/completions", json={
                    "model": self.model, "messages": messages, "temperature": 0, "seed": 0,
                    "response_format": {"type": "json_object"}})
            except httpx.HTTPError as e:
                raise AIUnavailable(f"{self.name}: {type(e).__name__}: {redact(str(e))}") from e
            if r.status_code >= 400:
                raise AIUnavailable(f"{self.name}: HTTP {r.status_code}: {redact(r.text[:200])}")
            try:
                content = r.json()["choices"][0]["message"]["content"]
                return schema.model_validate(json.loads(content))
            except (KeyError, IndexError, ValueError, ValidationError) as e:
                last_err = f"{type(e).__name__}: {str(e)[:300]}"
                log.warning("invalid AI response", extra={"ctx": {"attempt": attempt, "error": last_err}})
                messages.append({"role": "user", "content": f"Your reply was invalid ({last_err}). "
                                                            "Reply again with valid JSON only."})
        raise AIResponseError(f"{self.name}: no valid JSON after {self.max_attempts} attempts: {last_err}")


def build_ai(s: Settings, transport: httpx.AsyncBaseTransport | None = None) -> AIProvider:
    key = s.ai_api_key.get_secret_value() if s.ai_api_key else None
    if s.ai_provider == "none":
        return DisabledProvider()
    if s.ai_provider == "local":
        return OpenAICompatibleProvider("local", s.ai_base_url or "http://127.0.0.1:11434/v1",
                                        s.ai_model or "llama3.1", key, transport=transport)
    if not s.ai_base_url or not s.ai_model:
        log.warning("AI provider set but ASTRA_AI_BASE_URL/ASTRA_AI_MODEL missing; AI disabled")
        return DisabledProvider()
    return OpenAICompatibleProvider(s.ai_provider, s.ai_base_url, s.ai_model, key, transport=transport)
