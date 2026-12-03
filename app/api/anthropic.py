"""
🟣 Anthropic Messages API shim (Claude Code).

Тонкий транслятор Anthropic → OpenAI → Anthropic. Реальную работу (роутинг,
fallback, бюджеты, `log_usage`) делает существующий прокси
`POST /v1/chat/completions`; сюда он вызывается **in-process** через
`httpx.ASGITransport`, без сети и без дублирования логики.

Шаг 2a: текст + стриминг. Шаг 2b: tools (`tool_use` / `tool_result`,
`tools` / `tool_choice`) — прозрачная трансляция Anthropic ↔ OpenAI.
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
from app.routing import _model_in_catalog
from app.state import get_role_default_model, state

router = APIRouter()

_INTERNAL_BASE_URL = "http://internal"
_CHAT_PATH = "/v1/chat/completions"

# Маппинг OpenAI finish_reason → Anthropic stop_reason
_FINISH_REASON_MAP = {
    "stop": "end_turn",
    "length": "max_tokens",
    "tool_calls": "tool_use",
    "content_filter": "end_turn",
    None: "end_turn",
}

# Блоки, которые не транслируются в OpenAI и молча пропускаются.
_SKIP_BLOCK_TYPES = {"thinking", "redacted_thinking"}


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


def _resolve_internal_model(requested: str) -> str:
    """
    Модель для внутреннего прокси по запрошенной клиентом.

    Pass-through без подмены:
    - `provider::model_id` (как в старом `/v1/models`) — как есть;
    - `provider/vendor/model` с известным провайдером — как есть;
    - голый id, найденный в каталоге, — как есть.

    Иначе (Claude Code присылает `claude-*`) — `claude_shim.model`, затем
    роль coordinator. По каталогу не валидируем: неизвестный id пусть вернёт
    ошибку провайдера, а не тихую подмену модели.
    """
    if not requested:
        return _shim_model()
    if "::" in requested:
        return requested
    if "/" in requested:
        provider = requested.split("/", 1)[0]
        if provider in state.providers:
            return requested
    if _model_in_catalog(requested):
        return requested
    return _shim_model()


def _resolve_alias(requested: str) -> str | None:
    """
    Ищет алиас модели в `claude_shim.aliases`.

    Матч сначала точный, затем по «голому» id: `routerai::anthropic/x` и
    `anthropic/x` попадают на один и тот же ключ алиаса. Возвращает целевой
    id или None, если алиаса нет.
    """
    shim = cfg.get("claude_shim") or {}
    aliases = shim.get("aliases") if isinstance(shim, dict) else None
    if not isinstance(aliases, dict) or not requested:
        return None
    if requested in aliases:
        return str(aliases[requested])
    if "::" in requested:
        bare = requested.split("::", 1)[1]
        if bare in aliases:
            return str(aliases[bare])
    return None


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
    - `thinking` / `redacted_thinking` → пропускаются;
    - любой другой тип блока → 400.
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
        if block_type == "text":
            parts.append(str(block.get("text", "")))
        elif block_type in _SKIP_BLOCK_TYPES:
            continue
        else:
            raise _ValidationError(f"unsupported content block type: {block_type}")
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


def _parse_tool_arguments(raw) -> dict:
    """arguments провайдера (JSON-строка) → dict; при ошибке {} + warning."""
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError, ValueError):
        logger.warning(f"🟣 Anthropic: не удалось распарсить tool arguments: {raw!r}")
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _openai_message_to_anthropic(message_obj: dict) -> list[dict]:
    """OpenAI assistant message → Anthropic content blocks (text + tool_use)."""
    blocks: list[dict] = []
    text = message_obj.get("content")
    if text:
        blocks.append({"type": "text", "text": text})
    for tool_call in message_obj.get("tool_calls") or []:
        if not isinstance(tool_call, dict):
            continue
        function = tool_call.get("function") or {}
        blocks.append(
            {
                "type": "tool_use",
                "id": tool_call.get("id") or f"toolu_{uuid.uuid4().hex}",
                "name": function.get("name", ""),
                "input": _parse_tool_arguments(function.get("arguments")),
            }
        )
    if not blocks:
        blocks.append({"type": "text", "text": ""})
    return blocks


# ============================================================
# 🔁 ТРАНСЛЯЦИЯ ЗАПРОСА Anthropic → OpenAI
# ============================================================


def _iter_blocks(value, field: str) -> list[dict]:
    """Нормализует content в список блоков (строка → один text-блок)."""
    if value is None:
        return []
    if isinstance(value, str):
        return [{"type": "text", "text": value}]
    if not isinstance(value, list):
        raise _ValidationError(
            f"{field} must be a string or a list of content blocks"
        )
    blocks: list[dict] = []
    for block in value:
        if not isinstance(block, dict):
            raise _ValidationError(f"invalid content block in {field}")
        blocks.append(block)
    return blocks


def _tool_result_text(value) -> str:
    """`tool_result.content` → плоский текст (строка или список text-блоков)."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for block in value:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "".join(parts)
    return str(value)


def _convert_assistant_message(content, field: str) -> dict:
    """assistant: text → content, tool_use → tool_calls, thinking → пропуск."""
    text_parts: list[str] = []
    tool_calls: list[dict] = []
    for block in _iter_blocks(content, field):
        block_type = block.get("type")
        if block_type == "text":
            text_parts.append(str(block.get("text", "")))
        elif block_type == "tool_use":
            tool_id = block.get("id") or f"toolu_{uuid.uuid4().hex}"
            tool_calls.append(
                {
                    "id": tool_id,
                    "type": "function",
                    "function": {
                        "name": block.get("name", ""),
                        "arguments": json.dumps(
                            block.get("input") or {}, ensure_ascii=False
                        ),
                    },
                }
            )
        elif block_type in _SKIP_BLOCK_TYPES:
            continue
        else:
            raise _ValidationError(f"unsupported content block type: {block_type}")

    text = "".join(text_parts)
    # OpenAI: assistant с tool_calls допускает content=null; без tool_calls — строка.
    message: dict = {"role": "assistant", "content": text if text else None}
    if tool_calls:
        message["tool_calls"] = tool_calls
    else:
        message["content"] = text
    return message


def _convert_user_message(content, field: str) -> list[dict]:
    """user: tool_result → отдельные tool-сообщения, затем текст."""
    tool_messages: list[dict] = []
    text_parts: list[str] = []
    for block in _iter_blocks(content, field):
        block_type = block.get("type")
        if block_type == "text":
            text_parts.append(str(block.get("text", "")))
        elif block_type == "tool_result":
            result_text = _tool_result_text(block.get("content"))
            if block.get("is_error"):
                result_text = "[error] " + result_text
            tool_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": block.get("tool_use_id") or "",
                    "content": result_text,
                }
            )
        elif block_type in _SKIP_BLOCK_TYPES:
            continue
        else:
            raise _ValidationError(f"unsupported content block type: {block_type}")

    # OpenAI требует, чтобы tool-сообщения шли сразу после assistant с tool_calls,
    # поэтому они всегда идут первыми, текст — отдельным user-сообщением.
    messages = list(tool_messages)
    text = "".join(text_parts)
    if text or not messages:
        messages.append({"role": "user", "content": text})
    return messages


def _convert_tools(tools) -> list[dict] | None:
    """Anthropic tools → OpenAI tools (function calling)."""
    if not tools:
        return None
    if not isinstance(tools, list):
        raise _ValidationError("tools must be a list")
    result: list[dict] = []
    for tool in tools:
        if not isinstance(tool, dict):
            raise _ValidationError("invalid tool: must be an object")
        name = tool.get("name")
        if not name:
            raise _ValidationError("tool name is required")
        schema = tool.get("input_schema")
        if not isinstance(schema, dict):
            schema = {"type": "object", "properties": {}}
        function: dict = {"name": name, "parameters": schema}
        description = tool.get("description")
        if description:
            function["description"] = description
        result.append({"type": "function", "function": function})
    return result


def _convert_tool_choice(tool_choice):
    """Anthropic tool_choice → OpenAI tool_choice."""
    if not isinstance(tool_choice, dict):
        return None
    choice_type = tool_choice.get("type")
    if choice_type == "auto":
        return "auto"
    if choice_type == "any":
        return "required"
    if choice_type == "none":
        return "none"
    if choice_type == "tool":
        name = tool_choice.get("name")
        if name:
            return {"type": "function", "function": {"name": name}}
    return None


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
        content = msg.get("content", "")
        field = f"messages[{role}].content"
        if role == "assistant":
            openai_messages.append(_convert_assistant_message(content, field))
        elif role == "user":
            openai_messages.extend(_convert_user_message(content, field))
        else:
            openai_messages.append(
                {"role": role, "content": _blocks_to_text(content, field=field)}
            )

    requested_model = body.get("model") or ""
    internal_model = _resolve_alias(requested_model)
    if internal_model is not None:
        logger.info(f"🔀 alias: {requested_model} -> {internal_model}")
    else:
        internal_model = _resolve_internal_model(requested_model)
    openai_body: dict = {
        "model": internal_model,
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

    tools = _convert_tools(body.get("tools"))
    if tools:
        openai_body["tools"] = tools
    tool_choice = _convert_tool_choice(body.get("tool_choice"))
    if tool_choice is not None:
        openai_body["tool_choice"] = tool_choice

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

    Порядок: message_start → (content_block_start → content_block_delta* →
    content_block_stop)+ → message_delta → message_stop. Блоки открываются
    лениво: text — на первой текстовой дельте, tool_use — на первой дельте
    `tool_calls[i]`. Ошибка — `event: error` и завершение потока.

    `message_start` отправляется СРАЗУ, до обращения к внутреннему прокси:
    клиенты (Claude Desktop) считают первое событие признаком жизни и
    обрывают соединение по таймауту, если оно приходит только с ответом
    провайдера.
    """
    message_id = f"msg_{uuid.uuid4().hex}"
    # Признак жизни — сразу, не дожидаясь ответа провайдера.
    yield _message_start(message_id, model)

    async with httpx.AsyncClient(
        transport=_transport(), base_url=_INTERNAL_BASE_URL, timeout=_timeout()
    ) as client:
        async with client.stream("POST", _CHAT_PATH, json=openai_body) as resp:
            if resp.status_code >= 400:
                # message_start уже ушёл — ошибку отдаём только событием.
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

            text_len = 0
            json_len = 0
            output_tokens = 0
            stop_reason = "end_turn"

            # Состояние потока блоков.
            next_index = 0
            open_index: int | None = None
            open_kind: str | None = None
            tool_index_map: dict[int, int] = {}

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
                delta = choice.get("delta") or {}

                # --- Текстовая дельта -------------------------------------
                delta_text = delta.get("content")
                if delta_text:
                    if open_kind != "text":
                        if open_index is not None:
                            yield _sse(
                                "content_block_stop",
                                {"type": "content_block_stop", "index": open_index},
                            )
                        open_index = next_index
                        next_index += 1
                        open_kind = "text"
                        yield _sse(
                            "content_block_start",
                            {
                                "type": "content_block_start",
                                "index": open_index,
                                "content_block": {"type": "text", "text": ""},
                            },
                        )
                    text_len += len(delta_text)
                    yield _sse(
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": open_index,
                            "delta": {"type": "text_delta", "text": delta_text},
                        },
                    )

                # --- Дельты tool_calls ------------------------------------
                for tool_call in delta.get("tool_calls") or []:
                    if not isinstance(tool_call, dict):
                        continue
                    oai_index = tool_call.get("index", 0)
                    function = tool_call.get("function") or {}
                    if oai_index not in tool_index_map:
                        if open_index is not None:
                            yield _sse(
                                "content_block_stop",
                                {"type": "content_block_stop", "index": open_index},
                            )
                        anthropic_index = next_index
                        next_index += 1
                        tool_index_map[oai_index] = anthropic_index
                        open_index = anthropic_index
                        open_kind = "tool"
                        yield _sse(
                            "content_block_start",
                            {
                                "type": "content_block_start",
                                "index": anthropic_index,
                                "content_block": {
                                    "type": "tool_use",
                                    "id": tool_call.get("id")
                                    or f"toolu_{uuid.uuid4().hex}",
                                    "name": function.get("name", ""),
                                    "input": {},
                                },
                            },
                        )
                    arguments = function.get("arguments")
                    if arguments:
                        json_len += len(arguments)
                        yield _sse(
                            "content_block_delta",
                            {
                                "type": "content_block_delta",
                                "index": tool_index_map[oai_index],
                                "delta": {
                                    "type": "input_json_delta",
                                    "partial_json": arguments,
                                },
                            },
                        )

                # --- Завершение: закрываем открытый блок ------------------
                if choice.get("finish_reason"):
                    stop_reason = _map_finish_reason(choice["finish_reason"])
                    if open_index is not None:
                        yield _sse(
                            "content_block_stop",
                            {"type": "content_block_stop", "index": open_index},
                        )
                        open_index = None
                        open_kind = None

            # Пустой поток (ни текста, ни tools) — отдаём пустой text-блок,
            # как в non-stream: клиент ожидает хотя бы один блок контента.
            if next_index == 0:
                yield _sse(
                    "content_block_start",
                    {
                        "type": "content_block_start",
                        "index": 0,
                        "content_block": {"type": "text", "text": ""},
                    },
                )
                open_index = 0
                next_index = 1

            if open_index is not None:
                yield _sse(
                    "content_block_stop",
                    {"type": "content_block_stop", "index": open_index},
                )

            if not output_tokens:
                # Провайдер не прислал usage — грубая оценка, чтобы клиент не падал.
                output_tokens = math.ceil((text_len + json_len) / 4)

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
            "content": _openai_message_to_anthropic(message_obj),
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
