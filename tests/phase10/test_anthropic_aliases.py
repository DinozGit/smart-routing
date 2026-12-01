"""
Phase 10 — алиасы моделей в Anthropic Messages shim (`claude_shim.aliases`).

Шим умеет подменять запрошенную клиентом модель на цель алиаса:

- точное совпадение ключа ``aliases``;
- матч по «голому» id: ``routerai::anthropic/x`` попадает на ключ
  ``anthropic/x``;
- нет алиаса — составной id ``provider::model_id`` уходит как есть;
- ответ клиенту эхом возвращает **запрошенную** модель, а не цель алиаса;
- подмена логируется строкой ``🔀 alias:``.

Фикстура ``phase10_isolation`` снимает ``claude_shim`` из реального
``config.yaml``, поэтому каждый тест задаёт алиасы сам. Внутренний прокси
замокан через ``mock_internal`` — сеть не используется.
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import router
from app.api import anthropic


ALIAS_KEY = "anthropic/claude-opus-4.1"
ALIAS_TARGET = "testprov::cheap"


def _body(**overrides) -> dict:
    """Типовой Anthropic-запрос; по умолчанию — модель-ключ алиаса."""
    body = {
        "model": ALIAS_KEY,
        "max_tokens": 128,
        "messages": [{"role": "user", "content": [{"type": "text", "text": "Hi"}]}],
    }
    body.update(overrides)
    return body


def _set_aliases(aliases: dict) -> None:
    """Задаёт `claude_shim` с заданными алиасами (и моделью-фолбэком)."""
    router.cfg["claude_shim"] = {
        "model": "testprov::fallback",
        "aliases": aliases,
    }


# ---------------------------------------------------------------------------
# Разрешение алиасов
# ---------------------------------------------------------------------------


class TestAliasResolution:
    """Точный матч и матч по «голому» id."""

    async def test_exact_match(self, client, mock_internal):
        _set_aliases({ALIAS_KEY: ALIAS_TARGET})

        resp = await client.post("/v1/messages", json=_body(model=ALIAS_KEY))

        assert resp.status_code == 200
        assert mock_internal.last_body()["model"] == ALIAS_TARGET

    async def test_bare_id_match(self, client, mock_internal):
        _set_aliases({ALIAS_KEY: ALIAS_TARGET})
        requested = f"routerai::{ALIAS_KEY}"

        resp = await client.post("/v1/messages", json=_body(model=requested))

        assert resp.status_code == 200
        assert mock_internal.last_body()["model"] == ALIAS_TARGET

    async def test_no_alias_passthrough(self, client, mock_internal):
        _set_aliases({ALIAS_KEY: ALIAS_TARGET})
        requested = "routerai::anthropic/unknown-model"

        resp = await client.post("/v1/messages", json=_body(model=requested))

        assert resp.status_code == 200
        assert mock_internal.last_body()["model"] == requested


# ---------------------------------------------------------------------------
# Ответ клиенту и лог
# ---------------------------------------------------------------------------


class TestAliasResponseAndLog:
    """Эхо запрошенной модели и INFO-лог подмены."""

    async def test_response_echoes_requested_not_target(self, client, mock_internal):
        _set_aliases({ALIAS_KEY: ALIAS_TARGET})

        resp = await client.post("/v1/messages", json=_body(model=ALIAS_KEY))

        assert resp.status_code == 200
        # Наружу — запрошенная модель, внутрь — цель алиаса.
        assert resp.json()["model"] == ALIAS_KEY
        assert mock_internal.last_body()["model"] == ALIAS_TARGET

    async def test_alias_logged(self, client, mock_internal, caplog):
        _set_aliases({ALIAS_KEY: ALIAS_TARGET})

        with caplog.at_level(logging.INFO, logger=anthropic.logger.name):
            resp = await client.post("/v1/messages", json=_body(model=ALIAS_KEY))

        assert resp.status_code == 200
        messages = [rec.getMessage() for rec in caplog.records]
        assert any("🔀 alias:" in m for m in messages), messages
        assert any(ALIAS_TARGET in m for m in messages), messages


# ---------------------------------------------------------------------------
# Пустые / отсутствующие алиасы
# ---------------------------------------------------------------------------


class TestEmptyAliases:
    """Без алиасов составной id идёт как есть (поведение как раньше)."""

    async def test_absent_aliases_passthrough_composite(self, client, mock_internal):
        router.cfg["claude_shim"] = {"model": "testprov::fallback"}
        requested = f"routerai::{ALIAS_KEY}"

        resp = await client.post("/v1/messages", json=_body(model=requested))

        assert resp.status_code == 200
        assert mock_internal.last_body()["model"] == requested

    async def test_empty_aliases_dict_passthrough_composite(
        self, client, mock_internal
    ):
        _set_aliases({})
        requested = f"routerai::{ALIAS_KEY}"

        resp = await client.post("/v1/messages", json=_body(model=requested))

        assert resp.status_code == 200
        assert mock_internal.last_body()["model"] == requested
