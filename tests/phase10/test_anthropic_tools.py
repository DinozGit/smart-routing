"""
Phase 10 — регресс-тесты tools в Anthropic Messages shim (Спринт 8, шаг 2b).

Покрываем ``app/api/anthropic.py`` для function calling:

1. Трансляция запроса: ``tools`` → OpenAI ``function``, ``tool_choice`` → OpenAI.
2. Non-stream ответ с ``tool_calls`` → блоки ``tool_use``, ``stop_reason``.
3. Битый JSON в ``arguments`` → ``input == {}`` без 500.
4. История ``assistant`` с ``tool_use`` → внутренние ``tool_calls``.
5. История ``user`` с ``tool_result`` → ``role: tool`` до текста, ``is_error``.
6. ``thinking`` / ``redacted_thinking`` в истории — молча пропускаются.
7. Стриминг tool-дельт: ``tool_use`` → ``input_json_delta`` → ``stop``.
8. Смешанный поток: text-блок закрывается перед tool-блоком (индексы 0/1).
9. Регресс 2a: запрос без ``tools`` работает как раньше.

Внутренний прокси замокан через ``anthropic._transport`` → ``MockTransport``
(см. ``conftest.py``), сеть не используется.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------

CLAUDE_MODEL = "claude-3-5-sonnet-20241022"

WEATHER_TOOL = {
    "name": "get_weather",
    "description": "Get the weather for a city",
    "input_schema": {
        "type": "object",
        "properties": {"city": {"type": "string"}},
        "required": ["city"],
    },
}


def _body(**overrides) -> dict:
    """Типовой Anthropic-запрос от Claude Code."""
    body = {
        "model": CLAUDE_MODEL,
        "max_tokens": 256,
        "messages": [{"role": "user", "content": [{"type": "text", "text": "Hi"}]}],
    }
    body.update(overrides)
    return body


def _tool_response(
    text: str | None = "Let me check.",
    tool_calls: list[dict] | None = None,
    finish_reason: str = "tool_calls",
) -> dict:
    """OpenAI-ответ внутреннего прокси с tool_calls."""
    if tool_calls is None:
        tool_calls = [
            {
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "arguments": json.dumps({"city": "Moscow"}),
                },
            }
        ]
    message: dict = {"content": text, "tool_calls": tool_calls}
    return {
        "choices": [{"message": message, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 9, "completion_tokens": 4},
    }


def _parse_sse(text: str) -> list[tuple[str | None, str | None]]:
    """Разбирает SSE-тело в список ``(event, data)``-пар по блокам."""
    events: list[tuple[str | None, str | None]] = []
    for block in text.strip().split("\n\n"):
        if not block.strip():
            continue
        event = None
        data = None
        for line in block.split("\n"):
            if line.startswith("event:"):
                event = line[len("event:"):].strip()
            elif line.startswith("data:"):
                data = line[len("data:"):].strip()
        events.append((event, data))
    return events


def _events(text: str) -> list[tuple[str, dict]]:
    """Как ``_parse_sse``, но с распарсенным JSON-полезным грузом."""
    parsed: list[tuple[str, dict]] = []
    for event, data in _parse_sse(text):
        assert event, "у чанка должен быть `event:`"
        assert data, "у чанка должен быть `data:`"
        parsed.append((event, json.loads(data)))
    return parsed


def _sse_chunk(payload: dict) -> str:
    return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"


def _tool_stream_sse(
    partials: list[str],
    call_id: str = "call_1",
    name: str = "get_weather",
    output_tokens: int = 5,
) -> str:
    """OpenAI-SSE: первый чанк несёт id/name и первую часть arguments."""
    chunks = [
        {"choices": [{"delta": {"role": "assistant"}}]},
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": call_id,
                                "type": "function",
                                "function": {"name": name, "arguments": partials[0]},
                            }
                        ]
                    }
                }
            ]
        },
    ]
    for part in partials[1:]:
        chunks.append(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {"index": 0, "function": {"arguments": part}}
                            ]
                        }
                    }
                ]
            }
        )
    chunks.append(
        {
            "choices": [{"delta": {}, "finish_reason": "tool_calls"}],
            "usage": {"completion_tokens": output_tokens},
        }
    )
    return "".join(_sse_chunk(chunk) for chunk in chunks) + "data: [DONE]\n\n"


# ---------------------------------------------------------------------------
# 1. Трансляция запроса: tools + tool_choice
# ---------------------------------------------------------------------------


class TestRequestToolsTranslation:
    """Anthropic ``tools`` / ``tool_choice`` → OpenAI function calling."""

    async def test_tools_translated_to_openai_function(self, client, mock_internal):
        resp = await client.post("/v1/messages", json=_body(tools=[WEATHER_TOOL]))

        assert resp.status_code == 200
        sent = mock_internal.last_body()
        assert sent["tools"] == [
            {
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "Get the weather for a city",
                    "parameters": {
                        "type": "object",
                        "properties": {"city": {"type": "string"}},
                        "required": ["city"],
                    },
                },
            }
        ]

    async def test_missing_input_schema_defaults_to_empty_object(
        self, client, mock_internal
    ):
        tool = {"name": "ping", "description": "Ping"}
        resp = await client.post("/v1/messages", json=_body(tools=[tool]))

        assert resp.status_code == 200
        params = mock_internal.last_body()["tools"][0]["function"]["parameters"]
        assert params == {"type": "object", "properties": {}}

    async def test_tool_choice_auto(self, client, mock_internal):
        resp = await client.post(
            "/v1/messages",
            json=_body(tools=[WEATHER_TOOL], tool_choice={"type": "auto"}),
        )
        assert resp.status_code == 200
        assert mock_internal.last_body()["tool_choice"] == "auto"

    async def test_tool_choice_any_maps_to_required(self, client, mock_internal):
        resp = await client.post(
            "/v1/messages",
            json=_body(tools=[WEATHER_TOOL], tool_choice={"type": "any"}),
        )
        assert resp.status_code == 200
        assert mock_internal.last_body()["tool_choice"] == "required"

    async def test_tool_choice_none(self, client, mock_internal):
        resp = await client.post(
            "/v1/messages",
            json=_body(tools=[WEATHER_TOOL], tool_choice={"type": "none"}),
        )
        assert resp.status_code == 200
        assert mock_internal.last_body()["tool_choice"] == "none"

    async def test_tool_choice_specific_tool(self, client, mock_internal):
        resp = await client.post(
            "/v1/messages",
            json=_body(
                tools=[WEATHER_TOOL],
                tool_choice={"type": "tool", "name": "get_weather"},
            ),
        )
        assert resp.status_code == 200
        assert mock_internal.last_body()["tool_choice"] == {
            "type": "function",
            "function": {"name": "get_weather"},
        }


# ---------------------------------------------------------------------------
# 2. Non-stream ответ с tool_calls
# ---------------------------------------------------------------------------


class TestNonStreamToolUse:
    """OpenAI ``tool_calls`` → Anthropic ``tool_use`` блоки."""

    async def test_tool_use_block_and_stop_reason(self, client, mock_internal):
        mock_internal.nonstream_payload = _tool_response(text=None)
        resp = await client.post("/v1/messages", json=_body(tools=[WEATHER_TOOL]))

        assert resp.status_code == 200
        data = resp.json()
        assert data["stop_reason"] == "tool_use"
        assert data["content"] == [
            {
                "type": "tool_use",
                "id": "call_1",
                "name": "get_weather",
                "input": {"city": "Moscow"},
            }
        ]
        assert isinstance(data["content"][0]["input"], dict)

    async def test_text_and_tool_use_in_order(self, client, mock_internal):
        mock_internal.nonstream_payload = _tool_response(text="Let me check.")
        resp = await client.post("/v1/messages", json=_body(tools=[WEATHER_TOOL]))

        assert resp.status_code == 200
        content = resp.json()["content"]
        assert content[0] == {"type": "text", "text": "Let me check."}
        assert content[1]["type"] == "tool_use"
        assert content[1]["name"] == "get_weather"

    async def test_broken_arguments_json_yields_empty_input(
        self, client, mock_internal
    ):
        mock_internal.nonstream_payload = _tool_response(
            text=None,
            tool_calls=[
                {
                    "id": "call_bad",
                    "type": "function",
                    "function": {"name": "get_weather", "arguments": "{not json"},
                }
            ],
        )
        resp = await client.post("/v1/messages", json=_body(tools=[WEATHER_TOOL]))

        # Битый JSON не должен валить запрос в 500.
        assert resp.status_code == 200
        block = resp.json()["content"][0]
        assert block["type"] == "tool_use"
        assert block["input"] == {}


# ---------------------------------------------------------------------------
# 3. История: assistant tool_use / user tool_result
# ---------------------------------------------------------------------------


class TestHistoryTranslation:
    """Anthropic-история → OpenAI messages (tool_calls / tool-сообщения)."""

    async def test_assistant_tool_use_becomes_tool_calls(
        self, client, mock_internal
    ):
        messages = [
            {"role": "user", "content": "Weather?"},
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "get_weather",
                        "input": {"city": "Moscow"},
                    }
                ],
            },
        ]
        resp = await client.post("/v1/messages", json=_body(messages=messages))

        assert resp.status_code == 200
        sent = mock_internal.last_body()
        assistant = sent["messages"][-1]
        assert assistant["role"] == "assistant"
        assert assistant["content"] is None
        tool_call = assistant["tool_calls"][0]
        assert tool_call["id"] == "toolu_1"
        assert tool_call["function"]["name"] == "get_weather"
        # arguments — строка, json.loads возвращает исходный dict.
        assert isinstance(tool_call["function"]["arguments"], str)
        assert json.loads(tool_call["function"]["arguments"]) == {"city": "Moscow"}

    async def test_user_tool_result_becomes_tool_message_before_text(
        self, client, mock_internal
    ):
        messages = [
            {"role": "user", "content": "Weather?"},
            {
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": "toolu_1", "name": "get_weather",
                     "input": {"city": "Moscow"}}
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_1",
                        "content": [{"type": "text", "text": "Sunny"}],
                    },
                    {"type": "text", "text": "Thanks"},
                ],
            },
        ]
        resp = await client.post("/v1/messages", json=_body(messages=messages))

        assert resp.status_code == 200
        sent = mock_internal.last_body()["messages"]
        tool_idx = next(i for i, m in enumerate(sent) if m["role"] == "tool")
        user_idx = next(
            i
            for i, m in enumerate(sent)
            if m["role"] == "user" and m["content"] == "Thanks"
        )
        assert tool_idx < user_idx
        assert sent[tool_idx] == {
            "role": "tool",
            "tool_call_id": "toolu_1",
            "content": "Sunny",
        }

    async def test_tool_result_is_error_prefix(self, client, mock_internal):
        messages = [
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_1",
                        "content": "Boom",
                        "is_error": True,
                    }
                ],
            }
        ]
        resp = await client.post("/v1/messages", json=_body(messages=messages))

        assert resp.status_code == 200
        tool_msg = next(
            m for m in mock_internal.last_body()["messages"] if m["role"] == "tool"
        )
        assert tool_msg["content"] == "[error] Boom"

    async def test_thinking_blocks_skipped_in_assistant_history(
        self, client, mock_internal
    ):
        messages = [
            {"role": "user", "content": "Hi"},
            {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "internal monologue"},
                    {"type": "redacted_thinking", "data": "opaque"},
                    {"type": "text", "text": "Hello!"},
                ],
            },
        ]
        resp = await client.post("/v1/messages", json=_body(messages=messages))

        # thinking/redacted_thinking не должны давать 400.
        assert resp.status_code == 200
        assistant = mock_internal.last_body()["messages"][-1]
        assert assistant == {"role": "assistant", "content": "Hello!"}


# ---------------------------------------------------------------------------
# 4. Стриминг tool-дельт
# ---------------------------------------------------------------------------


class TestStreamingToolUse:
    """OpenAI tool-дельты → Anthropic ``tool_use`` SSE-события."""

    async def test_tool_stream_event_sequence(self, client, mock_internal):
        mock_internal.stream_sse = _tool_stream_sse(['{"city":', '"Moscow"}'])
        resp = await client.post(
            "/v1/messages", json=_body(tools=[WEATHER_TOOL], stream=True)
        )

        assert resp.status_code == 200
        events = _events(resp.text)
        names = [name for name, _ in events]

        assert names[0] == "message_start"
        assert names[-1] == "message_stop"

        # content_block_start с tool_use: id/name/input.
        start = next(p for n, p in events if n == "content_block_start")
        assert start["content_block"]["type"] == "tool_use"
        assert start["content_block"]["id"] == "call_1"
        assert start["content_block"]["name"] == "get_weather"
        assert start["content_block"]["input"] == {}

        # input_json_delta собирается в исходный JSON.
        partials = [
            p["delta"]["partial_json"]
            for n, p in events
            if n == "content_block_delta"
            and p["delta"]["type"] == "input_json_delta"
        ]
        assert partials == ['{"city":', '"Moscow"}']
        assert json.loads("".join(partials)) == {"city": "Moscow"}

        # Блок закрывается, message_delta сообщает stop_reason.
        assert any(n == "content_block_stop" for n, _ in events)
        message_delta = next(p for n, p in events if n == "message_delta")
        assert message_delta["delta"]["stop_reason"] == "tool_use"

    async def test_tool_stream_indices_increase(self, client, mock_internal):
        mock_internal.stream_sse = _tool_stream_sse(['{"city":', '"Moscow"}'])
        resp = await client.post(
            "/v1/messages", json=_body(tools=[WEATHER_TOOL], stream=True)
        )

        events = _events(resp.text)
        start_indices = [
            p["index"] for n, p in events if n == "content_block_start"
        ]
        assert start_indices == sorted(start_indices)
        assert start_indices == [0]


# ---------------------------------------------------------------------------
# 5. Смешанный поток: текст, затем tool
# ---------------------------------------------------------------------------


class TestMixedStream:
    """Сначала text-блок, затем tool_use — индексы 0 и 1."""

    async def test_text_block_closes_before_tool_block(self, client, mock_internal):
        chunks = [
            {"choices": [{"delta": {"role": "assistant"}}]},
            {"choices": [{"delta": {"content": "Let me check. "}}]},
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "get_weather",
                                        "arguments": '{"city":"Moscow"}',
                                    },
                                }
                            ]
                        }
                    }
                ]
            },
            {
                "choices": [{"delta": {}, "finish_reason": "tool_calls"}],
                "usage": {"completion_tokens": 6},
            },
        ]
        mock_internal.stream_sse = (
            "".join(_sse_chunk(c) for c in chunks) + "data: [DONE]\n\n"
        )

        resp = await client.post(
            "/v1/messages", json=_body(tools=[WEATHER_TOOL], stream=True)
        )
        assert resp.status_code == 200

        events = _events(resp.text)
        names = [name for name, _ in events]

        starts = [
            (i, p) for i, (n, p) in enumerate(events) if n == "content_block_start"
        ]
        assert [p["content_block"]["type"] for _, p in starts] == ["text", "tool_use"]
        assert [p["index"] for _, p in starts] == [0, 1]

        # text content_block_stop (index 0) идёт до tool content_block_start.
        text_stop_pos = next(
            i
            for i, (n, p) in enumerate(events)
            if n == "content_block_stop" and p["index"] == 0
        )
        tool_start_pos = next(
            i
            for i, (n, p) in enumerate(events)
            if n == "content_block_start" and p["content_block"]["type"] == "tool_use"
        )
        assert text_stop_pos < tool_start_pos
        assert names[-1] == "message_stop"


# ---------------------------------------------------------------------------
# 6. Регресс шага 2a: запрос без tools
# ---------------------------------------------------------------------------


class TestNoToolsRegression:
    """Без ``tools`` шим работает как в шаге 2a."""

    async def test_plain_text_request_has_no_tools_internal(
        self, client, mock_internal
    ):
        resp = await client.post("/v1/messages", json=_body())

        assert resp.status_code == 200
        sent = mock_internal.last_body()
        assert "tools" not in sent
        assert "tool_choice" not in sent

    async def test_plain_text_response_has_no_tool_use(self, client, mock_internal):
        resp = await client.post("/v1/messages", json=_body())

        assert resp.status_code == 200
        data = resp.json()
        assert data["content"] == [{"type": "text", "text": "Hello from shim"}]
        assert data["stop_reason"] == "end_turn"
        assert all(block["type"] != "tool_use" for block in data["content"])
