"""Claude through the viewer's own claude.ai account.

The page asks Claude for the viewer: there is no API key and no bill of Anthropic's
API. The rules stay those of the program: consent of the client, names hidden, the
answer must match the schema, numbers of an answer never enter the calculation.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import time
from typing import Any

from pydantic import BaseModel, ValidationError

from audit.ai.client import (
    BudgetExceeded,
    ClaudeClient,
    ClaudeError,
    ClaudeUnavailable,
    Context,
    Tool,
    Usage,
    consent_problem,
    load_settings,
)
from audit.core.events import emit
from audit.core.queue import TemporaryError
from audit_web.bridge import Bridge, PageError

MODEL = "claude.ai"
CHECKING = "Проверяю связь с Claude. Подождите несколько секунд."
TIERS = {"default": "Обычная", "complex": "Самая сильная"}
MAX_PROMPT = 250_000  # bytes; the page allows 262144
MAX_TOOL_ANSWER = 30_000
OFF = {
    "not_granted": "Вы не разрешили этой странице обращаться к Claude. Обновите страницу, и вопрос появится снова.",
    "session_expired": "Вход в claude.ai устарел. Войдите заново и обновите страницу.",
    "usage_limit": "Лимит вашего тарифа Claude исчерпан. Продолжите позже: повторите аудит, готовые ответы сохранены.",
    "images_unavailable": "Здесь Claude не принимает изображения.",
}


def text_of(answer: str) -> str:
    """The JSON object of an answer; a sentence or a code fence around it is dropped."""
    a, b = answer.find("{"), answer.rfind("}")
    return answer[a:b + 1] if 0 <= a < b else answer


class AccountClaude(ClaudeClient):
    def __init__(self, bridge: Bridge) -> None:
        super().__init__()
        self._bridge = bridge
        self._why: str | None = CHECKING
        self._images = self._tools = False
        self._fails = 0
        self._slots = asyncio.Semaphore(2)
        self._running: dict[str, tuple[Context, dict[str, Tool]]] = {}

    # ---------- state ----------
    def connected(self, ready: bool, images: bool, tools: bool) -> None:
        self._why = None if ready else "Claude отвечает только на странице claude.ai, открытой из вашего аккаунта. Здесь он недоступен."
        self._images, self._tools = images, tools
        emit("claude.status", "Claude подключён" if ready else self._why or "", store=False)

    def _off(self, why: str) -> ClaudeUnavailable:
        self._why = why
        emit("claude.status", why, store=False)
        return ClaudeUnavailable(why)

    def problem(self, business_id: int | None, images: bool = False) -> str | None:
        if self._why:
            return self._why
        if images and not self._images:
            return OFF["images_unavailable"]
        return consent_problem(business_id, images)

    def _get(self) -> Any:
        raise ClaudeUnavailable("В браузерной версии API-ключ не используется")

    async def models(self) -> list[dict[str, Any]]:
        return [{"id": k, "name": v, "usable": True, "images": self._images, "effort": True, "price": [0, 0]} for k, v in TIERS.items()]

    async def test(self) -> dict[str, Any]:
        class Pong(BaseModel):
            ok: bool

        if self._why in OFF.values():  # the reason may be gone by now, and the person asks to try again
            self._why = None
        for _ in range(120):  # the button can be pressed before claude.ai has answered the page
            if self._why != CHECKING:
                break
            await asyncio.sleep(0.25)
        t0 = time.perf_counter()
        await self.ask(Context("connection_test"), "Ты проверяешь подключение.", "Верни ok=true.", Pong, cache=False, effort="low")
        return {"ok": True, "model": MODEL, "ms": round((time.perf_counter() - t0) * 1000), "cost_usd": 0, "tokens_in": 0, "tokens_out": 0}

    # ---------- requests ----------
    async def ask(self, ctx: Context, system: str, content: str | list[dict], schema: type[BaseModel], *, tools: list[Tool] | None = None,
                  cache: bool = True, max_tokens: int | None = None, effort: str | None = None) -> tuple[Any, Usage]:
        if why := self.problem(ctx.business_id, ctx.images):
            raise ClaudeUnavailable(why)
        s = load_settings()
        tier = s.model if s.model in TIERS else "default"
        effort = effort or s.effort
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
        form = json.dumps(schema.model_json_schema(), ensure_ascii=False, separators=(",", ":"))
        key = hashlib.sha256(json.dumps([MODEL, tier, effort, system, blocks, form, [t.name + t.description for t in tools or []]], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        usage = Usage()
        if cache and (hit := self._cached(key)) is not None:
            usage.cached = True
            self._log(ctx, MODEL, "cached")
            return schema.model_validate(hit), usage
        pictures = [base64.b64decode(b["source"]["data"]) for b in blocks if b["type"] == "image"]
        text = "\n\n".join(b["text"] for b in blocks if b["type"] == "text")
        prompt = (f"{system}\n\n{text}\n\nФормат ответа. Верни один объект JSON по этой схеме и ничего кроме него: без пояснений и без Markdown. "
                  f"Все поля обязательны; если значения нет, поставь null там, где схема его допускает, иначе пустую строку или пустой список.\n{form}")
        if len(prompt.encode()) > MAX_PROMPT:
            raise ClaudeError("Данных слишком много для одного запроса в браузерной версии. Разделите документ или сократите период.")
        for last in (False, True):
            if ctx.checkpoint:
                await ctx.checkpoint()
            answer = await self._call(ctx, prompt, pictures, tools or [], tier, effort, usage)  # type: ignore[arg-type]
            try:
                result = schema.model_validate_json(text_of(answer))
                break
            except ValidationError as e:
                if last:
                    raise ClaudeError("Ответ Claude не соответствует схеме") from e
        if cache:
            self._store(key, result.model_dump(mode="json"))
        return result, usage

    async def _call(self, ctx: Context, prompt: str, pictures: list[bytes], tools: list[Tool], tier: str, effort: str, usage: Usage) -> str:  # type: ignore[override]
        n = hashlib.sha256(f"{time.perf_counter_ns()}".encode()).hexdigest()[:12]
        kit = [{"name": t.name, "description": t.description, "schema": json.dumps(t.input_model.model_json_schema(), ensure_ascii=False)} for t in tools] if self._tools else []
        self._running[n] = (ctx, {t.name: t for t in tools})
        t0 = time.perf_counter()

        def log(status: str, **kw: Any) -> None:
            self._log(ctx, MODEL, status, ms=round((time.perf_counter() - t0) * 1000), **kw)

        try:
            async with self._slots:
                r = await self._bridge.ask("claude", id=n, prompt=prompt, images=pictures, tools=kit, tier=tier, effort=effort if effort in ("low", "medium") else "high")
        except asyncio.CancelledError:
            self._bridge.tell("claude.stop", id=n)
            raise
        except PageError as e:
            err = self._translate_page(e)
            log("error", error=str(err)[:1000])
            raise err from e
        finally:
            self._running.pop(n, None)
        self._fails = 0
        usage.calls += 1
        if r["truncated"]:
            log("error", error="Ответ Claude обрезан", stop_reason="max_tokens")
            raise ClaudeError("Ответ Claude не поместился. Разделите документ или сократите период.")
        log("ok", stop_reason="end_turn")
        return r["text"]

    async def tool(self, n: str, name: str, args: dict[str, Any]) -> str:
        """Claude asks for data during an answer. Raises ValueError with a text for Claude."""
        ctx, kit = self._running[n]
        if ctx.checkpoint:
            await ctx.checkpoint()
        t = kit.get(name)
        if t is None:
            raise ValueError("нет такого инструмента")
        for f in t.input_model.model_fields:  # the page does not enforce the schema: a field left out means null
            args.setdefault(f, [] if f == "record_ids" else 0 if f == "offset" else "date" if f == "order" else None)
        try:
            a = t.input_model.model_validate(args)
            if ctx.on_step:
                await ctx.on_step(f"{name}: {json.dumps(args, ensure_ascii=False)[:180]}")
            out = json.dumps(t.run(a), ensure_ascii=False, default=str)
        except ValidationError as e:
            raise ValueError("; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())[:500]) from e  # one line: the page passes on only the last
        if len(out.encode()) > MAX_TOOL_ANSWER:
            raise ValueError("Ответ слишком большой. Уточни период, вид записи или название.")
        return out

    def _translate_page(self, e: PageError) -> Exception:
        if e.reason == "usage_limit":
            return self._off(OFF["usage_limit"])
        if e.code in ("not_granted", "session_expired"):
            return self._off(OFF[e.code])
        if e.code in ("sampling_disabled", "not_declared", "capability_disabled", "capability_removed", "none"):
            return self._off("Claude недоступен для этого аккаунта на этой странице.")
        if e.code == "images_unavailable":
            self._images = False
            return ClaudeUnavailable(OFF["images_unavailable"])
        if e.code == "tools_unavailable":
            self._tools = False
            return TemporaryError("Повторяю запрос без обращения к данным")
        if e.code in ("rate_limited", "upstream_error"):
            self._fails += 1
            if self._fails >= 3:  # do not knock again and again
                self._fails = 0
                return BudgetExceeded("Claude сейчас не отвечает. Повторите аудит позже: готовые ответы сохранены.")
            return TemporaryError("Claude перегружен или связь прервалась", 60 if e.code == "rate_limited" else 15)
        return ClaudeError({"refused": "Claude отказался обрабатывать этот запрос", "prompt_too_large": "Данных слишком много для одного запроса. Сократите период.",
                            "image_rejected": "Claude не принял изображение. Переснимите страницу.", "empty_completion": "Claude не дал ответа"}.get(e.code, f"Claude: ошибка {e.code}"))
