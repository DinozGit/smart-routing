"""
Phase 10 — регресс-тесты Anthropic Messages shim (Спринт 8, волна 2, шаг 2a).

Покрываем ``app/api/anthropic.py`` (только текст + стриминг, без tools):

1. Non-stream: ``POST /v1/messages`` → 200 в Anthropic-формате
   (``type``/``role``/``content``/``usage``/``model``-эхо/``stop_reason``).
2. Стриминг: ``stream: true`` → 200 ``text/event-stream``, порядок событий
   ``message_start → content_block_start → content_block_delta* →
   content_block_stop → message_delta → message_stop``; у каждого чанка есть
   и ``event:``, и ``data:``.
3. Валидация: нет ``max_tokens``, пустые ``messages``, блок ``image`` →
   400 в Anthropic-формате ошибки.
4. Маппинг модели: ``cfg["claude_shim"]["model"]`` → внутренний запрос с этой
   моделью; без секции — модель роли ``coordinator``.
5. Проброс ошибок внутреннего прокси: код сохраняется,
   ``error.type`` = ``invalid_request_error`` (<500) / ``api_error`` (>=500).
6. ``count_tokens``: ``input_tokens`` = ``ceil(chars / 4)``.

Внутренний прокси замокан через ``anthropic._transport`` → ``MockTransport``
(см. ``conftest.py``), сеть не используется.
"""

import asyncio
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import router
from app.api import anthropic
from app.state import get_role_default_model


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------

CLAUDE_MODEL = "claude-3-5-sonnet-20241022"


def _body(**overrides) -> dict:
    """Типовой Anthropic-запрос от Claude Code."""
    body = {
        "model": CLAUDE_MODEL,
        "max_tokens": 256,
        "system": "You are a helpful assistant.",
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "Hi"}]}
        ],
    }
    body.update(overrides)
    return body


def _openai_payload(
    text: str = "Hello from shim",
    finish_reason: str = "stop",
    prompt_tokens: int = 11,
    completion_tokens: int = 7,
) -> dict:
    return {
        "choices": [
            {"message": {"content": text}, "finish_reason": finish_reason}
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
        },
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


# ---------------------------------------------------------------------------
# 1. Non-stream
# ---------------------------------------------------------------------------


class TestNonStream:
    """Обратная трансляция OpenAI → Anthropic в non-stream режиме."""

    async def test_response_shape(self, client, mock_internal):
        resp = await client.post("/v1/messages", json=_body())

        assert resp.status_code == 200
        data = resp.json()
        assert data["type"] == "message"
        assert data["role"] == "assistant"
        assert data["content"] == [{"type": "text", "text": "Hello from shim"}]
        assert data["usage"]["input_tokens"] == 11
        assert data["usage"]["output_tokens"] == 7
        assert data["id"].startswith("msg_")

    async def test_model_is_echoed_from_request(self, client, mock_internal):
        resp = await client.post("/v1/messages", json=_body(model=CLAUDE_MODEL))
        assert resp.status_code == 200
        assert resp.json()["model"] == CLAUDE_MODEL

    async def test_stop_reason_stop_maps_to_end_turn(self, client, mock_internal):
        mock_internal.nonstream_payload = _openai_payload(finish_reason="stop")
        resp = await client.post("/v1/messages", json=_body())
        assert resp.status_code == 200
        assert resp.json()["stop_reason"] == "end_turn"

    async def test_stop_reason_length_maps_to_max_tokens(self, client, mock_internal):
        mock_internal.nonstream_payload = _openai_payload(finish_reason="length")
        resp = await client.post("/v1/messages", json=_body())
        assert resp.status_code == 200
        assert resp.json()["stop_reason"] == "max_tokens"

    async def test_system_and_messages_translated_to_openai(
        self, client, mock_internal
    ):
        body = _body(
            system=[
                {"type": "text", "text": "Line one. "},
                {"type": "text", "text": "Line two."},
            ],
            messages=[
                {"role": "user", "content": [{"type": "text", "text": "Hello"}]}
            ],
        )
        resp = await client.post("/v1/messages", json=body)
        assert resp.status_code == 200

        sent = mock_internal.last_body()
        assert sent["messages"][0] == {
            "role": "system",
            "content": "Line one. Line two.",
        }
        assert sent["messages"][1] == {"role": "user", "content": "Hello"}
        assert sent["max_tokens"] == 256
        assert sent["stream"] is False


# ---------------------------------------------------------------------------
# 2. Стриминг
# ---------------------------------------------------------------------------


class TestStreaming:
    """Anthropic SSE поверх OpenAI-стрима внутреннего прокси."""

    async def test_content_type_and_status(self, client, mock_internal):
        resp = await client.post("/v1/messages", json=_body(stream=True))
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")

    async def test_event_order(self, client, mock_internal):
        resp = await client.post("/v1/messages", json=_body(stream=True))
        events = _parse_sse(resp.text)
        names = [event for event, _ in events]

        assert names[0] == "message_start"
        assert names[1] == "content_block_start"
        # Хотя бы одна дельта между start и stop.
        delta_idx = [i for i, n in enumerate(names) if n == "content_block_delta"]
        assert len(delta_idx) >= 1
        assert names.index("content_block_stop") > delta_idx[-1]
        assert names.index("message_delta") > names.index("content_block_stop")
        assert names[-1] == "message_stop"

    async def test_every_chunk_has_event_and_data(self, client, mock_internal):
        resp = await client.post("/v1/messages", json=_body(stream=True))
        for event, data in _parse_sse(resp.text):
            assert event, "у чанка должен быть `event:`"
            assert data, "у чанка должен быть `data:`"
            # data — валидный JSON
            json.loads(data)

    async def test_delta_text_reassembled(self, client, mock_internal):
        resp = await client.post("/v1/messages", json=_body(stream=True))
        text_parts = []
        for event, data in _parse_sse(resp.text):
            if event == "content_block_delta":
                payload = json.loads(data)
                assert payload["delta"]["type"] == "text_delta"
                text_parts.append(payload["delta"]["text"])
        assert "".join(text_parts) == "Hello"

    async def test_message_delta_reports_usage(self, client, mock_internal):
        resp = await client.post("/v1/messages", json=_body(stream=True))
        for event, data in _parse_sse(resp.text):
            if event == "message_delta":
                payload = json.loads(data)
                assert payload["usage"]["output_tokens"] == 2
                assert payload["delta"]["stop_reason"] == "end_turn"


# ---------------------------------------------------------------------------
# 3. Валидация
# ---------------------------------------------------------------------------


class TestValidation:
    """Ошибки входного тела → 400 в Anthropic-формате."""

    async def test_missing_max_tokens(self, client, mock_internal):
        body = _body()
        body.pop("max_tokens")
        resp = await client.post("/v1/messages", json=body)

        assert resp.status_code == 400
        data = resp.json()
        assert data["type"] == "error"
        assert data["error"]["type"] == "invalid_request_error"
        assert "max_tokens" in data["error"]["message"]

    async def test_empty_messages(self, client, mock_internal):
        resp = await client.post("/v1/messages", json=_body(messages=[]))

        assert resp.status_code == 400
        data = resp.json()
        assert data["type"] == "error"
        assert data["error"]["type"] == "invalid_request_error"

    async def test_unsupported_image_block(self, client, mock_internal):
        body = _body(
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/png",
                                "data": "AAAA",
                            },
                        }
                    ],
                }
            ]
        )
        resp = await client.post("/v1/messages", json=body)

        assert resp.status_code == 400
        data = resp.json()
        assert data["type"] == "error"
        assert data["error"]["type"] == "invalid_request_error"
        assert data["error"]["message"] == "unsupported content block type: image"

    async def test_validation_error_has_no_internal_call(
        self, client, mock_internal
    ):
        body = _body()
        body.pop("max_tokens")
        await client.post("/v1/messages", json=body)
        # Внутренний прокси не должен вызываться на невалидном теле.
        assert mock_internal.calls == []


# ---------------------------------------------------------------------------
# 4. Маппинг модели
# ---------------------------------------------------------------------------


class TestModelMapping:
    """Модель внутреннего запроса: claude_shim.model → fallback роль coordinator."""

    async def test_uses_claude_shim_model(self, client, mock_internal):
        router.cfg["claude_shim"] = {"model": "testprov::shim-model"}
        resp = await client.post("/v1/messages", json=_body())

        assert resp.status_code == 200
        assert mock_internal.last_body()["model"] == "testprov::shim-model"

    async def test_falls_back_to_coordinator_role(self, client, mock_internal):
        router.cfg.pop("claude_shim", None)
        expected = get_role_default_model("coordinator")
        assert expected, "роль coordinator должна иметь default_model"

        resp = await client.post("/v1/messages", json=_body())

        assert resp.status_code == 200
        assert mock_internal.last_body()["model"] == expected

    async def test_response_model_still_echoes_request(self, client, mock_internal):
        router.cfg["claude_shim"] = {"model": "testprov::shim-model"}
        resp = await client.post("/v1/messages", json=_body(model=CLAUDE_MODEL))

        assert resp.status_code == 200
        # Наружу — модель из запроса Claude Code, внутри — модель шима.
        assert resp.json()["model"] == CLAUDE_MODEL
        assert mock_internal.last_body()["model"] == "testprov::shim-model"


# ---------------------------------------------------------------------------
# 5. Проброс ошибок внутреннего прокси
# ---------------------------------------------------------------------------


class TestErrorPropagation:
    """Код ошибки внутреннего прокси сохраняется, тип — по диапазону."""

    async def test_client_error_402(self, client, mock_internal):
        mock_internal.nonstream_status = 402
        mock_internal.nonstream_payload = {"detail": "quota exceeded"}

        resp = await client.post("/v1/messages", json=_body())

        assert resp.status_code == 402
        data = resp.json()
        assert data["type"] == "error"
        assert data["error"]["type"] == "invalid_request_error"
        assert data["error"]["message"] == "quota exceeded"

    async def test_server_error_502(self, client, mock_internal):
        mock_internal.nonstream_status = 502
        mock_internal.nonstream_payload = {"detail": "bad gateway"}

        resp = await client.post("/v1/messages", json=_body())

        assert resp.status_code == 502
        data = resp.json()
        assert data["type"] == "error"
        assert data["error"]["type"] == "api_error"
        assert data["error"]["message"] == "bad gateway"

    async def test_stream_error_event(self, client, mock_internal):
        mock_internal.stream_status = 502
        mock_internal.stream_sse = json.dumps({"detail": "stream boom"})

        resp = await client.post("/v1/messages", json=_body(stream=True))

        # Стрим всегда 200: `message_start` — признак жизни, затем ошибка событием.
        assert resp.status_code == 200
        events = _parse_sse(resp.text)
        names = [event for event, _ in events]
        assert names[0] == "message_start"
        assert names[1] == "error"
        assert names.count("message_start") == 1

        payload = json.loads(events[1][1])
        assert payload["type"] == "error"
        assert payload["error"]["type"] == "api_error"
        assert payload["error"]["message"] == "stream boom"

    async def test_message_start_is_first_event_even_on_error(
        self, client, mock_internal
    ):
        # Ошибка приходит внутри потока провайдера (не HTTP-статусом).
        mock_internal.stream_sse = (
            'data: {"error":{"message":"provider blew up"}}\n\n'
        )

        resp = await client.post("/v1/messages", json=_body(stream=True))

        assert resp.status_code == 200
        events = _parse_sse(resp.text)
        names = [event for event, _ in events]
        assert names[0] == "message_start"
        assert names[1] == "error"
        assert names.count("message_start") == 1

        payload = json.loads(events[1][1])
        assert payload["type"] == "error"
        assert payload["error"]["type"] == "api_error"
        assert payload["error"]["message"] == "provider blew up"

    async def test_message_start_sent_before_provider_delay(self, mock_internal):
        """`message_start` уходит сразу, не дожидаясь медленного провайдера.

        Детерминированно: первый элемент генератора отдаётся синхронно, до
        обращения к транспорту. Если бы `message_start` слался после ответа
        провайдера, `wait_for` поймал бы таймаут, а ``calls`` был бы непуст.
        """
        mock_internal.delay = 0.3
        openai_body = anthropic._to_openai_body(_body(stream=True))

        agen = anthropic._stream_events(openai_body, CLAUDE_MODEL)
        try:
            first = await asyncio.wait_for(agen.__anext__(), timeout=0.15)
        finally:
            await agen.aclose()

        assert "event: message_start" in first
        # Провайдер ещё не вызывался — событие ушло до запроса к нему.
        assert mock_internal.calls == []


# ---------------------------------------------------------------------------
# 6. count_tokens
# ---------------------------------------------------------------------------


class TestCountTokens:
    """Заглушка оценки токенов: ceil(символов / 4)."""

    async def test_simple_count(self, client):
        body = {
            "model": CLAUDE_MODEL,
            "system": "abcd",  # 4
            "messages": [{"role": "user", "content": "12345678"}],  # 8
        }
        resp = await client.post("/v1/messages/count_tokens", json=body)

        assert resp.status_code == 200
        total_chars = 4 + 8
        assert resp.json()["input_tokens"] == math.ceil(total_chars / 4)

    async def test_count_with_blocks_and_lenient_image(self, client):
        body = {
            "model": CLAUDE_MODEL,
            "system": [{"type": "text", "text": "abcd"}],  # 4
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": "12345"}]},
                # image-блок в count_tokens не валидируется — игнорируется
                {"role": "user", "content": [{"type": "image", "source": {}}]},
            ],
        }
        resp = await client.post("/v1/messages/count_tokens", json=body)

        assert resp.status_code == 200
        total_chars = 4 + 5
        assert resp.json()["input_tokens"] == math.ceil(total_chars / 4)
