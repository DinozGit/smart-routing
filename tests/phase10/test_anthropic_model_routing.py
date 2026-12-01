"""
Phase 10 — маршрутизация модели в Anthropic Messages shim.

Шим учитывает модель, выбранную клиентом:

- если ``model`` содержит ``::`` (наш составной id ``provider::model_id`` из
  ``/v1/models``) — он уходит во внутренний прокси как есть, без подмены и без
  валидации по каталогу;
- иначе (Claude Code присылает ``claude-*``) — берётся ``claude_shim.model``,
  а без него — default роли ``coordinator``.

Ответ клиенту всегда эхом возвращает **запрошенную** модель, даже если
внутренняя другая.

Внутренний прокси замокан через ``mock_internal`` (``MockTransport``),
сеть не используется.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import router


def _body(**overrides) -> dict:
    """Типовой Anthropic-запрос; по умолчанию — «простая» claude-модель."""
    body = {
        "model": "claude-sonnet-4-5",
        "max_tokens": 128,
        "messages": [{"role": "user", "content": [{"type": "text", "text": "Hi"}]}],
    }
    body.update(overrides)
    return body


# ---------------------------------------------------------------------------
# 1-2, 7. Составной id (provider::model_id) — pass-through
# ---------------------------------------------------------------------------


class TestCompositeModelPassThrough:
    """`provider::model_id` уходит во внутренний прокси без изменений."""

    async def test_routerai_composite_model_passed_as_is(self, client, mock_internal):
        requested = "routerai::anthropic/claude-haiku-4.5"
        resp = await client.post("/v1/messages", json=_body(model=requested))

        assert resp.status_code == 200
        assert mock_internal.last_body()["model"] == requested

    async def test_openrouter_composite_model_passed_as_is(
        self, client, mock_internal
    ):
        requested = "openrouter::anthropic/claude-fable-5"
        resp = await client.post("/v1/messages", json=_body(model=requested))

        assert resp.status_code == 200
        assert mock_internal.last_body()["model"] == requested

    async def test_unknown_composite_model_not_substituted(
        self, client, mock_internal
    ):
        # Неизвестный каталогу id не подменяется и не валидируется — как есть.
        requested = "testprov::no-such-model"
        resp = await client.post("/v1/messages", json=_body(model=requested))

        assert resp.status_code == 200
        assert mock_internal.last_body()["model"] == requested


# ---------------------------------------------------------------------------
# 3-5. Без `::` — фолбэк на claude_shim.model / роль coordinator
# ---------------------------------------------------------------------------


class TestFallbackModel:
    """«Простая» claude-модель → claude_shim.model → роль coordinator."""

    async def test_plain_model_uses_claude_shim_model(self, client, mock_internal):
        router.cfg["claude_shim"] = {"model": "testprov::shim-model"}
        resp = await client.post(
            "/v1/messages", json=_body(model="claude-sonnet-4-5")
        )

        assert resp.status_code == 200
        assert mock_internal.last_body()["model"] == "testprov::shim-model"

    async def test_plain_model_without_shim_uses_coordinator(
        self, client, mock_internal
    ):
        router.cfg.pop("claude_shim", None)
        expected = router.state.config["role_models"]["coordinator"]
        assert expected, "роль coordinator должна иметь default_model"

        resp = await client.post(
            "/v1/messages", json=_body(model="claude-sonnet-4-5")
        )

        assert resp.status_code == 200
        assert mock_internal.last_body()["model"] == expected

    async def test_missing_model_uses_fallback(self, client, mock_internal):
        router.cfg["claude_shim"] = {"model": "testprov::shim-model"}
        body = _body()
        body.pop("model")

        resp = await client.post("/v1/messages", json=body)

        # Отсутствие `model` не роняет запрос — работает фолбэк.
        assert resp.status_code == 200
        assert mock_internal.last_body()["model"] == "testprov::shim-model"


# ---------------------------------------------------------------------------
# 6. Эхо запрошенной модели в ответе
# ---------------------------------------------------------------------------


class TestResponseModelEcho:
    """Ответ клиенту содержит запрошенную модель, а не внутреннюю."""

    async def test_response_echoes_requested_model(self, client, mock_internal):
        router.cfg["claude_shim"] = {"model": "testprov::shim-model"}
        requested = "claude-sonnet-4-5"

        resp = await client.post("/v1/messages", json=_body(model=requested))

        assert resp.status_code == 200
        assert resp.json()["model"] == requested
        # Внутренняя модель при этом другая.
        assert mock_internal.last_body()["model"] == "testprov::shim-model"

    async def test_response_echoes_composite_model(self, client, mock_internal):
        requested = "routerai::anthropic/claude-haiku-4.5"
        resp = await client.post("/v1/messages", json=_body(model=requested))

        assert resp.status_code == 200
        assert resp.json()["model"] == requested
