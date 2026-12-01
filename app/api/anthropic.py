"""
🟣 Anthropic Messages API shim (Claude Code).

Тонкий транслятор Anthropic → OpenAI → Anthropic. Реальную работу (роутинг,
fallback, бюджеты, `log_usage`) делает существующий прокси
`POST /v1/chat/completions`; сюда он вызывается **in-process** через
`httpx.ASGITransport`, без сети и без дублирования логики.

Шаг 2a: текст + стриминг. Tools (`tool_use` / `tool_result`) — шаг 2b,
сейчас такие блоки отвергаются с 400.
"""

from __future__ import annotations

import json
import math
import uuid

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app import runtime
from app.config import cfg
from app.logging_setup import logger
from app.state import get_role_default_model

router = APIRouter()

_INTERNAL_BASE_URL = "http://internal"
_CHAT_PATH = "/v1/chat/completions"

# Маппинг OpenAI finish_reason → Anthropic stop_reason
_FINISH_REASON_MAP = {
    "stop": "end_turn",
    "length": "max_tokens",
    "content_filter": "end_turn",
    None: "end_turn",
}


class _ValidationError(Exception):
    """Ошибка входного тела: транслируется в 400 Anthropic-формата."""


# ============================================================
# 🧰 ВСПОМОГАТЕЛЬНОЕ: ОШИБКИ И МОДЕЛЬ
# ============================================================


def _error_type(status_code: int) -> str:
    return "invalid_request_error" if status_code < 500 else "api_error"


def _error_response(status_code: int, message: str) -> JSONResponse:
    """Anthropic-формат ошибки: {"type":"error","error":{...}}."""
    return JSONResponse(
        status_code=status_code,
        content={
            "type": "error",
            "error": {"type": _error_type(status_code), "message": message},
        },
    )


def _shim_model() -> str:
    """Модель для шима: `claude_shim.model`, иначе default роли coordinator."""
    shim = cfg.get("claude_shim") or {}
    model = shim.get("model") if isinstance(shim, dict) else None
    if model:
        return str(model)
    return get_role_default_model("coordinator") or ""


def _map_finish_reason(reason) -> str:
    return _FINISH_REASON_MAP.get(reason, "end_turn")


# ============================================================
# 🧰 ВСПОМОГАТЕЛЬНОЕ: КОНТЕНТ
# ============================================================


def _blocks_to_text(value, field: str = "content") -> str:
    """
    Anthropic content → плоский текст.

    - строка → как есть;
    - список text-блоков → конкатенация текстов;
    - любой другой тип блока → 400 (tools/images — шаг 2b).
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        raise _ValidationError(
            f"{field} must be a string or a list of content blocks"
        )
    parts: list[str] = []
    for block in value:
        if not isinstance(block, dict):
            raise _ValidationError(f"invalid content block in {field}")
        block_type = block.get("type")
        if block_type != "text":
            raise _ValidationError(f"unsupported content block type: {block_type}")
        parts.append(str(block.get("text", "")))
    return "".join(parts)


def _lenient_text(value) -> str:
    """Как `_blocks_to_text`, но не падает: для оценки токенов берём только текст."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(
            str(block.get("text", ""))
            for block in value
            if isinstance(block, dict) and block.get("type") == "text"
        )
    return ""


# ============================================================
# 🔁 ТРАНСЛЯЦИЯ ЗАПРОСА Anthropic → OpenAI
# ============================================================


def _to_openai_body(body: dict) -> dict:
    """Строит OpenAI-тело из Anthropic-запроса (валидирует вход)."""
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise _ValidationError("messages must be a non-empty list")

    if body.get("max_tokens") is None:
        raise _ValidationError("max_tokens is required")

    openai_messages: list[dict] = []

    system = body.get("system")
    if system:
        openai_messages.append(
            {"role": "system", "content": _blocks_to_text(system, field="system")}
        )

    for msg in messages:
        if not isinstance(msg, dict):
            raise _ValidationError("invalid message: must be an object")
        role = msg.get("role") or "user"
        content = _blocks_to_text(msg.get("content", ""), field=f"messages[{role}].content")
        openai_messages.append({"role": role, "content": content})

    openai_body: dict = {
        "model": _shim_model(),
        "messages": openai_messages,
        "max_tokens": body["max_tokens"],
        "stream": bool(body.get("stream")),
    }

    if body.get("temperature") is not None:
        openai_body["temperature"] = body["temperature"]
    if body.get("top_p") is not None:
        openai_body["top_p"] = body["top_p"]
    if body.get("stop_sequences"):
        openai_body["stop"] = body["stop_sequences"]

    return openai_body


# ============================================================
# 🔌 IN-PROCESS ВЫЗОВ ВНУТРЕННЕГО ПРОКСИ
# ============================================================


def _get_app():
    """Ленивый импорт: `app.main` импортирует этот модуль → цикл при top-level."""
    from app.main import app

    return app


def _transport() -> httpx.ASGITransport:
    return httpx.ASGITransport(app=_get_app())


def _timeout() -> httpx.Timeout:
    return httpx.Timeout(runtime.REQUEST_TIMEOUT, connect=runtime.CONNECT_TIMEOUT)


def _error_message_from_payload(payload) -> str:
    """Достаёт человекочитаемый detail из распарсенного тела ошибки."""
    if isinstance(payload, dict):
        detail = payload.get("detail") or payload.get("error") or payload
        if isinstance(detail, dict):
            return str(detail.get("message") or detail)
        return str(detail)
    return str(payload)


def _internal_error_message(resp: httpx.Response) -> str:
    """Достаёт человекочитаемый detail из ответа внутреннего прокси."""
    try:
        payload = resp.json()
    except Exception:
        return resp.text or f"internal error {resp.status_code}"
    return _error_message_from_payload(payload)


def _stream_error_message(raw: bytes, status_code: int) -> str:
    """То же для потокового ответа: тело читаем байтами, не трогаем resp._content."""
    text = raw.decode("utf-8", errors="ignore")
    try:
        payload = json.loads(text)
    except Exception:
        return text or f"internal error {status_code}"
    return _error_message_from_payload(payload)


# ============================================================
# 🎭 SSE (Anthropic-формат)
# ============================================================


def _sse(event: str, data: dict) -> str:
    """Одно SSE-событие: `event:` + `data:` (Anthropic SDK читает event)."""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _message_start(message_id: str, model: str) -> str:
    return _sse(
        "message_start",
        {
            "type": "message_start",
            "message": {
                "id": message_id,
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 0, "output_tokens": 0},
            },
        },
    )


async def _stream_events(openai_body: dict, model: str):
    """
    Поток Anthropic-событий поверх OpenAI-стрима внутреннего прокси.

    Порядок: message_start → content_block_start → content_block_delta* →
    content_block_stop → message_delta → message_stop. Ошибка — `event: error`
    и завершение потока.
    """
    message_id = f"msg_{uuid.uuid4().hex}"

    async with httpx.AsyncClient(
        transport=_transport(), base_url=_INTERNAL_BASE_URL, timeout=_timeout()
    ) as client:
        async with client.stream("POST", _CHAT_PATH, json=openai_body) as resp:
            if resp.status_code >= 400:
                raw = await resp.aread()
                message = _stream_error_message(raw, resp.status_code)
                logger.warning(
                    f"🟣 Anthropic stream: внутренний прокси вернул "
                    f"{resp.status_code}: {message}"
                )
                yield _sse(
                    "error",
                    {
                        "type": "error",
                        "error": {
                            "type": _error_type(resp.status_code),
                            "message": message,
                        },
                    },
                )
                return

            yield _message_start(message_id, model)
            yield _sse(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
            )

            text_len = 0
            output_tokens = 0
            stop_reason = "end_turn"

            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if not payload:
                    continue
                if payload == "[DONE]":
                    break
                try:
                    data = json.loads(payload)
                except json.JSONDecodeError:
                    continue

                if isinstance(data, dict) and data.get("error"):
                    err = data["error"]
                    message = (
                        err.get("message") if isinstance(err, dict) else str(err)
                    )
                    logger.error(f"🟣 Anthropic stream: ошибка провайдера: {message}")
                    yield _sse(
                        "error",
                        {
                            "type": "error",
                            "error": {"type": "api_error", "message": str(message)},
                        },
                    )
                    return

                usage = data.get("usage") or {}
                if usage.get("completion_tokens"):
                    output_tokens = int(usage["completion_tokens"])

                choices = data.get("choices") or []
                if not choices:
                    continue
                choice = choices[0]
                if choice.get("finish_reason"):
                    stop_reason = _map_finish_reason(choice["finish_reason"])

                delta_text = (choice.get("delta") or {}).get("content")
                if delta_text:
                    text_len += len(delta_text)
                    yield _sse(
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": 0,
                            "delta": {"type": "text_delta", "text": delta_text},
                        },
                    )

            if not output_tokens:
                # Провайдер не прислал usage — грубая оценка, чтобы клиент не падал.
                output_tokens = math.ceil(text_len / 4)

            yield _sse("content_block_stop", {"type": "content_block_stop", "index": 0})
            yield _sse(
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                    "usage": {"output_tokens": output_tokens},
                },
            )
            yield _sse("message_stop", {"type": "message_stop"})


# ============================================================
# 🛣️ ЭНДПОИНТЫ
# ============================================================


@router.post("/v1/messages")
async def messages(request: Request):
    """Anthropic Messages API: non-stream и stream (`text/event-stream`)."""
    try:
        body = await request.json()
    except Exception:
        return _error_response(400, "Invalid JSON body")

    if not isinstance(body, dict):
        return _error_response(400, "Request body must be a JSON object")

    try:
        openai_body = _to_openai_body(body)
    except _ValidationError as e:
        return _error_response(400, str(e))

    # Эхо модели из запроса Claude Code (claude-*), а не внутренней.
    model = body.get("model") or _shim_model()

    if body.get("stream"):
        return StreamingResponse(
            _stream_events(openai_body, model), media_type="text/event-stream"
        )

    async with httpx.AsyncClient(
        transport=_transport(), base_url=_INTERNAL_BASE_URL, timeout=_timeout()
    ) as client:
        resp = await client.post(_CHAT_PATH, json=openai_body)

    if resp.status_code >= 400:
        message = _internal_error_message(resp)
        logger.warning(
            f"🟣 Anthropic: внутренний прокси вернул {resp.status_code}: {message}"
        )
        return _error_response(resp.status_code, message)

    try:
        result = resp.json()
    except Exception:
        return _error_response(502, "Invalid response from internal proxy")

    choice = (result.get("choices") or [{}])[0] or {}
    message_obj = choice.get("message") or {}
    usage = result.get("usage") or {}

    return JSONResponse(
        {
            "id": f"msg_{uuid.uuid4().hex}",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [
                {"type": "text", "text": message_obj.get("content") or ""}
            ],
            "stop_reason": _map_finish_reason(choice.get("finish_reason")),
            "stop_sequence": None,
            "usage": {
                "input_tokens": int(usage.get("prompt_tokens") or 0),
                "output_tokens": int(usage.get("completion_tokens") or 0),
            },
        }
    )


@router.post("/v1/messages/count_tokens")
async def count_tokens(request: Request):
    """
    Оценка input-токенов — ЗАГЛУШКА.

    Токенизатора нет (инвариант «5 зависимостей»): считаем `ceil(chars / 4)`
    по system + messages. Эндпоинт нужен, потому что часть клиентов дергает
    его перед запросом.
    """
    try:
        body = await request.json()
    except Exception:
        return _error_response(400, "Invalid JSON body")

    if not isinstance(body, dict):
        return _error_response(400, "Request body must be a JSON object")

    total_chars = len(_lenient_text(body.get("system")))
    messages = body.get("messages") or []
    if isinstance(messages, list):
        for msg in messages:
            if isinstance(msg, dict):
                total_chars += len(_lenient_text(msg.get("content")))

    return {"input_tokens": math.ceil(total_chars / 4)}
