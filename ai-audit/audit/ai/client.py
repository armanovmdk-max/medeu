"""The only place that talks to a language model: Anthropic Claude API.

* the key is read on the server for each client and never logged or returned;
* a call is refused when consent, key or budget is missing;
* the budget is reserved before the call, so parallel agents cannot overspend;
* every answer must match a schema; numbers in answers are never used in
  financial calculations;
* every call is logged with tokens, cost, duration and request id.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select

from audit.ai import pricing
from audit.core import vault
from audit.core.config import get_settings
from audit.core.logging import get_logger, redact
from audit.core.queue import TemporaryError
from audit.db.models import AiCache, ApiCall, Business, Setting
from audit.db.session import session_scope

log = get_logger("claude")
T = TypeVar("T", bound=BaseModel)
SETTINGS_KEY = "claude"
MIN_OUTPUT = 4000


class ClaudeUnavailable(RuntimeError):
    """Claude cannot be used: no key, no consent, wrong key. The audit goes on without AI."""


class BudgetExceeded(ClaudeUnavailable):
    pass


class ClaudeError(RuntimeError):
    """Claude answered, but there is no usable result."""


class ClaudeSettings(BaseModel):
    model: str = pricing.DEFAULT_MODEL
    effort: str = "medium"
    supports_effort: bool = True
    supports_images: bool = True
    month_budget_usd: float = 50.0
    audit_budget_usd: float = 5.0
    requests_per_minute: int = 30
    max_parallel: int = 4
    max_output_tokens: int = 32000
    agent_turns: int = 6
    anonymize: bool = True
    fallback: bool = True  # let the API re-run a declined request on another Claude model


def load_settings() -> ClaudeSettings:
    with session_scope() as db:
        row = db.get(Setting, SETTINGS_KEY)
        return ClaudeSettings.model_validate(row.value) if row else ClaudeSettings()


def save_settings(s: ClaudeSettings) -> None:
    with session_scope() as db:
        row = db.get(Setting, SETTINGS_KEY)
        if row:
            row.value = s.model_dump()
        else:
            db.add(Setting(key=SETTINGS_KEY, value=s.model_dump()))


@dataclass
class Tool:
    name: str
    description: str
    input_model: type[BaseModel]
    run: Callable[[BaseModel], Any]


@dataclass
class Context:
    """Who asks and why: goes to the call log and to the budget."""
    purpose: str
    business_id: int | None = None
    audit_id: int | None = None
    document_id: int | None = None
    agent: str | None = None
    images: bool = False
    on_step: Callable[[str], Awaitable[None]] | None = None
    checkpoint: Callable[[], Awaitable[None]] | None = None  # pause/stop between turns


@dataclass
class Usage:
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost: Decimal = field(default_factory=lambda: Decimal(0))
    cached: bool = False


def image_block(data: bytes, media_type: str = "image/jpeg") -> dict[str, Any]:
    return {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                        "data": base64.standard_b64encode(data).decode()}}


def consent_problem(business_id: int | None, images: bool) -> str | None:
    if business_id is None:
        return None
    with session_scope() as db:
        b = db.get(Business, business_id)
        c = (b.consent or {}) if b else {}
    if not c.get("data"):
        return "Нет согласия клиента на передачу данных в Claude. Отметьте его в настройках предприятия."
    if images and not c.get("images"):
        return "Нет согласия клиента на передачу фотографий и сканов в Claude (их нельзя обезличить)."
    return None


class _Limiter:
    def __init__(self) -> None:
        self._stamps: deque[float] = deque()
        self._lock = asyncio.Lock()
        self._active = 0
        self._free = asyncio.Condition()

    async def acquire(self, per_minute: int, parallel: int) -> None:
        async with self._free:
            await self._free.wait_for(lambda: self._active < parallel)
            self._active += 1
        async with self._lock:
            while len(self._stamps) >= per_minute and self._stamps[0] > time.monotonic() - 60:
                await asyncio.sleep(max(0.05, self._stamps[0] + 60 - time.monotonic()))
            while self._stamps and self._stamps[0] <= time.monotonic() - 60:
                self._stamps.popleft()
            self._stamps.append(time.monotonic())

    async def release(self) -> None:
        async with self._free:
            self._active -= 1
            self._free.notify_all()


def spent(audit_id: int | None = None) -> Decimal:
    with session_scope() as db:
        q = select(func.coalesce(func.sum(ApiCall.cost_usd), 0))
        if audit_id is not None:
            q = q.where(ApiCall.audit_id == audit_id)
        else:
            month = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            q = q.where(ApiCall.at >= month)
        return Decimal(db.scalar(q) or 0)


class _Budget:
    """Reserve the worst case first, settle with the real cost afterwards."""

    def __init__(self) -> None:
        self._cond = asyncio.Condition()
        self._reserved: dict[int, tuple[int | None, Decimal]] = {}
        self._n = 0

    async def reserve(self, s: ClaudeSettings, audit_id: int | None, tokens_in: int, max_out: int) -> tuple[int, int]:
        pi, po, _, pw = pricing.price(s.model)
        base = max(pi, pw) * tokens_in / Decimal(1_000_000)
        async with self._cond:
            while True:
                left = await asyncio.to_thread(self._left, s, audit_id)
                fits = int((left - base) * 1_000_000 / po) if left > base else 0
                if fits >= max_out or (fits >= MIN_OUTPUT and not self._reserved):
                    out = min(max_out, fits)
                    self._n += 1
                    self._reserved[self._n] = (audit_id, base + po * out / Decimal(1_000_000))
                    return self._n, out
                if not self._reserved:
                    raise BudgetExceeded("Лимит бюджета Claude исчерпан. Увеличьте его в настройках.")
                await self._cond.wait()

    def _left(self, s: ClaudeSettings, audit_id: int | None) -> Decimal:
        total = sum((v for _, v in self._reserved.values()), Decimal(0))
        left = Decimal(str(s.month_budget_usd)) - spent() - total
        if audit_id is not None:
            mine = sum((v for a, v in self._reserved.values() if a == audit_id), Decimal(0))
            left = min(left, Decimal(str(s.audit_budget_usd)) - spent(audit_id) - mine)
        return left

    async def release(self, rid: int) -> None:
        async with self._cond:
            self._reserved.pop(rid, None)
            self._cond.notify_all()


def estimate_tokens(obj: Any) -> int:
    """Upper-side estimate without a network call: Cyrillic text is about 2 characters per token."""
    if isinstance(obj, dict):
        if obj.get("type") == "image":
            return 7000
        return 5 + sum(estimate_tokens(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return sum(estimate_tokens(v) for v in obj)
    if hasattr(obj, "model_dump"):
        return estimate_tokens(obj.model_dump())
    return len(str(obj)) // 2 + 1


class ClaudeClient:
    def __init__(self, transport: Any = None) -> None:
        self._transport = transport  # tests only
        self._client: anthropic.AsyncAnthropic | None = None
        self._key_fp: str | None = None
        self._limiter = _Limiter()
        self._budget = _Budget()

    # ---------- connection ----------
    def _get(self) -> anthropic.AsyncAnthropic:
        key, _ = vault.claude_key()
        if not key:
            raise ClaudeUnavailable("Claude API не подключён: введите API-ключ в настройках.")
        fp = vault.fingerprint(key)
        if self._client is None or fp != self._key_fp:
            kw: dict[str, Any] = {}
            if self._transport is not None:
                kw["http_client"] = anthropic.DefaultAsyncHttpxClient(transport=self._transport)
            self._client = anthropic.AsyncAnthropic(api_key=key, base_url=get_settings().anthropic_base_url,
                                                    max_retries=2, timeout=600.0, **kw)
            self._key_fp = fp
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None

    def problem(self, business_id: int | None, images: bool = False) -> str | None:
        """Why Claude cannot be used right now, or None."""
        try:
            key, _ = vault.claude_key()
        except vault.VaultError as e:
            return str(e)
        if not key:
            return "Claude API не подключён: введите API-ключ в настройках."
        s = load_settings()
        if images and not s.supports_images:
            return f"Модель {s.model} не читает изображения. Выберите другую модель."
        return consent_problem(business_id, images)

    async def models(self) -> list[dict[str, Any]]:
        out = []
        try:
            async for m in self._get().models.list(limit=100):
                c = m.capabilities
                usable = bool(c and c.structured_outputs and c.structured_outputs.supported)
                out.append({"id": m.id, "name": m.display_name, "usable": usable,
                            "images": bool(c and c.image_input and c.image_input.supported),
                            "effort": bool(c and c.effort and c.effort.supported),
                            "price": [float(x) for x in pricing.price(m.id)[:2]]})
        except anthropic.AnthropicError as e:
            raise self._translate(e) from e
        return out

    async def test(self) -> dict[str, Any]:
        """A real, tiny request with the selected model."""
        class Pong(BaseModel):
            ok: bool

        t0 = time.perf_counter()
        _, usage = await self.ask(Context("connection_test"), "Ты проверяешь подключение.",
                                  "Верни ok=true.", Pong, cache=False, max_tokens=MIN_OUTPUT, effort="low")
        return {"ok": True, "model": load_settings().model, "ms": round((time.perf_counter() - t0) * 1000),
                "cost_usd": float(usage.cost), "tokens_in": usage.tokens_in, "tokens_out": usage.tokens_out}

    # ---------- requests ----------
    async def ask(self, ctx: Context, system: str, content: str | list[dict], schema: type[T], *,
                  tools: list[Tool] | None = None, cache: bool = True, max_tokens: int | None = None,
                  effort: str | None = None) -> tuple[T, Usage]:
        why = await asyncio.to_thread(self.problem, ctx.business_id, ctx.images)
        if why:
            raise ClaudeUnavailable(why)
        s = await asyncio.to_thread(load_settings)
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
        json_schema = anthropic.transform_schema(schema)
        key = hashlib.sha256(json.dumps([s.model, effort or s.effort, system, blocks, json_schema,
                                         [t.name + t.description for t in tools or []]],
                                        sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        usage = Usage()
        if cache and (hit := await asyncio.to_thread(self._cached, key)) is not None:
            usage.cached = True
            await asyncio.to_thread(self._log, ctx, s.model, "cached")
            return schema.model_validate(hit), usage

        messages: list[dict[str, Any]] = [{"role": "user", "content": blocks}]
        params: dict[str, Any] = {
            "model": s.model, "system": system, "messages": messages,
            "cache_control": {"type": "ephemeral"},
            "output_config": {"format": {"type": "json_schema", "schema": json_schema}},
        }
        if s.supports_effort:
            params["output_config"]["effort"] = effort or s.effort
        if s.fallback and s.model.startswith(pricing.FALLBACK_MODELS):
            params["betas"] = ["server-side-fallback-2026-07-01"]
            params["fallbacks"] = "default"
        if tools:
            params["tools"] = [{"name": t.name, "description": t.description, "strict": True,
                                "input_schema": anthropic.transform_schema(t.input_model)} for t in tools]
        by_name = {t.name: t for t in tools or []}
        turns, bad = 0, 0
        while True:
            if ctx.checkpoint:
                await ctx.checkpoint()
            msg = await self._call(ctx, s, params, max_tokens or s.max_output_tokens, usage)
            if msg.stop_reason == "tool_use":
                turns += 1
                messages.append({"role": "assistant", "content": msg.content})
                results = []
                for b in msg.content:
                    if b.type == "tool_use":
                        results.append(await self._run_tool(ctx, by_name, b, allowed=turns <= s.agent_turns))
                messages.append({"role": "user", "content": results})
                if turns > s.agent_turns + 2:
                    raise ClaudeError("Claude не завершил анализ за отведённое число шагов")
                continue
            if msg.stop_reason == "pause_turn":
                messages.append({"role": "assistant", "content": msg.content})
                continue
            if msg.stop_reason == "refusal":
                raise ClaudeError("Claude отказался обрабатывать этот запрос")
            if msg.stop_reason == "max_tokens":
                raise ClaudeError("Ответ Claude не поместился в лимит токенов. Увеличьте лимит в настройках "
                                  "или разделите документ.")
            try:
                if msg.stop_reason != "end_turn":
                    raise ValueError(msg.stop_reason)
                text = "".join(b.text for b in msg.content if b.type == "text")
                result = schema.model_validate_json(text)
            except (ValidationError, ValueError) as e:
                bad += 1
                log.warning("answer does not match the schema", extra={"ctx": {"purpose": ctx.purpose, "try": bad}})
                if bad >= 2:
                    raise ClaudeError(f"Ответ Claude не соответствует схеме ({msg.stop_reason})") from e
                continue  # the same request again: nothing from the bad answer is used
            if cache:
                await asyncio.to_thread(self._store, key, result.model_dump(mode="json"))
            return result, usage

    async def _run_tool(self, ctx: Context, tools: dict[str, Tool], block: Any, allowed: bool) -> dict[str, Any]:
        res = {"type": "tool_result", "tool_use_id": block.id}
        if not allowed:
            return {**res, "is_error": True, "content": "Лимит обращений к данным исчерпан. Дай итоговый ответ."}
        t = tools.get(block.name)
        try:
            if t is None:
                raise ValueError(f"unknown tool {block.name}")
            args = t.input_model.model_validate(block.input)
            if ctx.on_step:
                await ctx.on_step(f"{t.name}: {json.dumps(block.input, ensure_ascii=False)[:180]}")
            out = await asyncio.to_thread(t.run, args)
            return {**res, "content": json.dumps(out, ensure_ascii=False, default=str)}
        except (ValidationError, ValueError) as e:
            return {**res, "is_error": True, "content": f"Ошибка: {str(e)[:500]}"}

    async def _call(self, ctx: Context, s: ClaudeSettings, params: dict, max_tokens: int, usage: Usage) -> Any:
        client = self._get()
        need = estimate_tokens(params["messages"]) + estimate_tokens(params["system"]) + \
            estimate_tokens(params.get("tools", []))
        try:
            rid, out = await self._budget.reserve(s, ctx.audit_id, need, max_tokens)
        except BudgetExceeded as e:
            await asyncio.to_thread(self._log, ctx, s.model, "blocked", error=str(e))
            raise
        t0 = time.perf_counter()
        try:
            await self._limiter.acquire(s.requests_per_minute, s.max_parallel)
            try:
                async with client.beta.messages.stream(**params, max_tokens=out) as stream:
                    msg = await stream.get_final_message()
                    request_id = stream.request_id
            finally:
                await self._limiter.release()
            u = msg.usage
            cr, cw = u.cache_read_input_tokens or 0, u.cache_creation_input_tokens or 0
            c = pricing.cost(msg.model or s.model, u.input_tokens, u.output_tokens, cr, cw)
            usage.calls += 1
            usage.tokens_in += u.input_tokens + cr + cw
            usage.tokens_out += u.output_tokens
            usage.cost += c
            await asyncio.to_thread(
                self._log, ctx, msg.model or s.model, "ok", input_tokens=u.input_tokens, output_tokens=u.output_tokens,
                cache_read_tokens=cr, cache_write_tokens=cw, cost_usd=c, ms=round((time.perf_counter() - t0) * 1000),
                stop_reason=msg.stop_reason, request_id=request_id)
            return msg
        except anthropic.AnthropicError as e:
            err = self._translate(e)
            await asyncio.to_thread(self._log, ctx, s.model, "error", error=str(err)[:1000],
                                    ms=round((time.perf_counter() - t0) * 1000),
                                    request_id=getattr(e, "request_id", None))
            raise err from e
        finally:
            await self._budget.release(rid)

    @staticmethod
    def _translate(e: Exception) -> Exception:
        if isinstance(e, anthropic.AuthenticationError):
            return ClaudeUnavailable("Claude API: ключ не принят (401). Проверьте ключ в настройках.")
        if isinstance(e, anthropic.PermissionDeniedError):
            return ClaudeUnavailable("Claude API: у ключа нет доступа (403) или запрос заблокирован сетью.")
        if isinstance(e, anthropic.NotFoundError):
            return ClaudeUnavailable("Claude API: модель не найдена (404). Выберите другую модель в настройках.")
        if isinstance(e, anthropic.RateLimitError):
            ra = e.response.headers.get("retry-after", "")
            return TemporaryError("Claude API: превышена частота запросов (429)", float(ra) if ra.isdigit() else None)
        if isinstance(e, anthropic.APIStatusError):
            text = redact(str(e.message))[:400]
            if e.status_code >= 500 or e.status_code in (408, 409):
                return TemporaryError(f"Claude API временно недоступен ({e.status_code})")
            if e.status_code == 402 or "credit balance" in text:
                return ClaudeUnavailable("Claude API: на счёте Anthropic недостаточно средств.")
            return ClaudeError(f"Claude API отклонил запрос ({e.status_code}): {text}")
        if isinstance(e, anthropic.APIConnectionError):
            return TemporaryError("Нет связи с Claude API")
        return ClaudeError(f"Claude API: {type(e).__name__}")

    # ---------- storage ----------
    @staticmethod
    def _cached(key: str) -> dict | None:
        with session_scope() as db:
            row = db.get(AiCache, key)
            return row.value if row else None

    @staticmethod
    def _store(key: str, value: dict) -> None:
        with session_scope() as db:
            db.merge(AiCache(key=key, value=value))

    @staticmethod
    def _log(ctx: Context, model: str, status: str, **values: Any) -> None:
        with session_scope() as db:
            db.add(ApiCall(purpose=ctx.purpose, agent=ctx.agent, business_id=ctx.business_id, audit_id=ctx.audit_id,
                           document_id=ctx.document_id, model=model, status=status, **values))
