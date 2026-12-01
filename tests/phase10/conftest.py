"""
Phase 10 — Anthropic Messages shim (Спринт 8, волна 2, шаг 2a).

Шим ``app/api/anthropic.py`` вызывает внутренний прокси **in-process** через
``httpx.AsyncClient(transport=_transport())``. Чтобы не ходить в сеть и не
поднимать реальный провайдер, тесты подменяют ``anthropic._transport`` на
``httpx.MockTransport`` с управляемым хэндлером (см. ``InternalController``).

Изоляция (по образцу ``tests/phase7`` / ``tests/phase9``):

- ``app.paths.CONFIG_FILE`` → tmp: ``config.yaml`` в тестах не трогается;
- ``state.usage_file`` → tmp: ``log_usage`` не пишет в проектный ``usage.json``;
- ``cfg["claude_shim"]`` / ``state.config["role_models"]`` — снапшот и
  восстановление (тесты меняют модель шима и роль coordinator);
- ``state.stats`` / ``state.providers`` — снапшот и восстановление.
"""

import asyncio
import copy
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import router
from app import paths
from app.api import anthropic


# OpenAI-ответ внутреннего прокси (non-stream), который шим транслирует
# обратно в Anthropic-формат.
MOCK_OPENAI_RESPONSE = {
    "choices": [
        {"message": {"content": "Hello from shim"}, "finish_reason": "stop"}
    ],
    "usage": {"prompt_tokens": 11, "completion_tokens": 7},
}

# OpenAI-SSE, который отдаёт внутренний прокси в режиме stream.
# Два текстовых дельта-чанка + finish_reason + [DONE].
DEFAULT_STREAM_SSE = (
    'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
    'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n'
    'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n'
    'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
    '"usage":{"completion_tokens":2}}\n\n'
    "data: [DONE]\n\n"
)


class InternalController:
    """
    Управляемый «внутренний прокси» для ``httpx.MockTransport``.

    Хэндлер различает stream/non-stream по телу запроса (шим выставляет
    ``stream: bool``), запоминает все вызовы и отдаёт заранее заданные ответы.
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.calls: list[dict] = []
        # Искусственная задержка «провайдера» (сек). 0 — отвечает сразу.
        self.delay = 0.0
        self.nonstream_status = 200
        self.nonstream_payload = copy.deepcopy(MOCK_OPENAI_RESPONSE)
        self.stream_status = 200
        self.stream_sse = DEFAULT_STREAM_SSE

    def last_body(self) -> dict | None:
        return self.calls[-1]["body"] if self.calls else None

    async def handler(self, request: httpx.Request) -> httpx.Response:
        # httpx.MockTransport умеет await'ить async-хэндлер (см. handle_async_request).
        if self.delay:
            await asyncio.sleep(self.delay)
        body = json.loads(request.content) if request.content else {}
        self.calls.append({"path": request.url.path, "body": body})
        if body.get("stream"):
            return httpx.Response(
                self.stream_status,
                text=self.stream_sse,
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(self.nonstream_status, json=self.nonstream_payload)


@pytest.fixture(autouse=True)
def phase10_isolation(tmp_path, monkeypatch):
    """Изолирует глобальное состояние шима от продакшен-файлов."""
    tmp_cfg = tmp_path / "config.yaml"
    tmp_cfg.write_text(
        "currency:\n  base: RUB\n  usd_rate: 90.0\n", encoding="utf-8"
    )
    monkeypatch.setattr(paths, "CONFIG_FILE", tmp_cfg)
    monkeypatch.setattr(router.state, "usage_file", tmp_path / "usage.json")

    orig_stats = copy.deepcopy(router.state.stats)
    orig_providers = copy.deepcopy(router.state.providers)
    orig_shim = copy.deepcopy(router.cfg.get("claude_shim"))
    orig_role_models = copy.deepcopy(router.state.config.get("role_models"))

    # Тесты не должны зависеть от реального config.yaml: снимаем claude_shim
    # (модель и aliases) до прогона. Тесты, которым нужен шим, задают его
    # сами; иначе составной id мог бы перехватиться реальным алиасом.
    router.cfg.pop("claude_shim", None)

    yield

    router.state.stats.clear()
    router.state.stats.update(orig_stats)
    router.state.providers.clear()
    router.state.providers.update(orig_providers)
    if orig_shim is None:
        router.cfg.pop("claude_shim", None)
    else:
        router.cfg["claude_shim"] = orig_shim
    if orig_role_models is None:
        router.state.config.pop("role_models", None)
    else:
        router.state.config["role_models"] = orig_role_models


@pytest.fixture
def mock_internal(monkeypatch):
    """Подменяет транспорт шима на управляемый MockTransport (без сети)."""
    controller = InternalController()
    monkeypatch.setattr(
        anthropic, "_transport", lambda: httpx.MockTransport(controller.handler)
    )
    return controller
