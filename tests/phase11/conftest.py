"""
Phase 11 — B12: gateway-каталог `/v1/models`, lookup и роутинг (спринт 9).

Изоляция:

- корневой ``tests/conftest.py`` подменяет ``state.config_file``,
  ``state.models_cache_file``, ``state.usage_file``, сбрасывает
  ``state.available_models`` / ``models_by_provider`` / ``provider_last_sync``
  и задаёт детерминированный ``claude_gateway``;
- здесь дополнительно изолируем ``router.cfg`` (config.yaml): ключи ``models``,
  ``claude_gateway``, ``claude_shim``, ``currency``;
- ``state.providers`` / ``state.stats`` / ``state.default_provider`` —
  снапшот и восстановление;
- провайдеры детерминированные (alpha / beta / gamma), реальный config.yaml
  в тестах не участвует.

Сеть не используется:

- ``/v1/chat/completions`` — ``mock_provider_post`` (``AsyncMock`` вместо
  ``http_client.post``, как в phase3/phase5);
- ``/v1/messages`` — ``mock_internal`` (``httpx.MockTransport``, как в phase10).
"""

import copy
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import router
from app.api import anthropic


# ============================================================
# 🔌 ДЕТЕРМИНИРОВАННЫЕ ПРОВАЙДЕРЫ
# ============================================================

PROVIDERS = {
    "alpha": {
        "enabled": True,
        "display_name": "Alpha AI",
        "base_url": "https://alpha.test/v1/chat/completions",
        "models_endpoint": "https://alpha.test/v1/models",
        "api_key_env": "ALPHA_KEY",
        "requires_api_key": True,
        "pricing_mode": "auto",
        "default": True,
        "verify_ssl": True,
        "ca_bundle": "",
        "extra_headers": {},
    },
    "beta": {
        "enabled": True,
        "display_name": "Beta Labs",
        "base_url": "https://beta.test/v1/chat/completions",
        "models_endpoint": "https://beta.test/v1/models",
        "api_key_env": "BETA_KEY",
        "requires_api_key": True,
        "pricing_mode": "auto",
        "default": False,
        "verify_ssl": True,
        "ca_bundle": "",
        "extra_headers": {},
    },
    "gamma": {
        "enabled": False,
        "display_name": "Gamma",
        "base_url": "https://gamma.test/v1/chat/completions",
        "models_endpoint": "https://gamma.test/v1/models",
        "api_key_env": "",
        "requires_api_key": False,
        "pricing_mode": "free",
        "default": False,
        "verify_ssl": True,
        "ca_bundle": "",
        "extra_headers": {},
    },
}


# ============================================================
# 🧰 МОКИ ПРОВАЙДЕРА / ВНУТРЕННЕГО ПРОКСИ
# ============================================================


class ProviderResponse:
    """Фейковый ``httpx.Response`` провайдера (non-stream, 200)."""

    status_code = 200

    def raise_for_status(self):
        pass

    @staticmethod
    def json():
        return {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }


MOCK_OPENAI_RESPONSE = {
    "choices": [
        {"message": {"content": "Hello from shim"}, "finish_reason": "stop"}
    ],
    "usage": {"prompt_tokens": 11, "completion_tokens": 7},
}


class InternalController:
    """Управляемый «внутренний прокси» для ``httpx.MockTransport`` (шим)."""

    def __init__(self):
        self.calls: list[dict] = []

    def last_body(self) -> dict | None:
        return self.calls[-1]["body"] if self.calls else None

    async def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        self.calls.append({"path": request.url.path, "body": body})
        return httpx.Response(200, json=copy.deepcopy(MOCK_OPENAI_RESPONSE))


# ============================================================
# 🧪 ИЗОЛЯЦИЯ ГЛОБАЛЬНОГО СОСТОЯНИЯ
# ============================================================


@pytest.fixture(autouse=True)
def phase11_isolation(tmp_path, monkeypatch):
    """Снапшот/восстановление ``router.cfg`` и глобального ``state``."""
    cfg_keys = ("models", "claude_gateway", "claude_shim", "currency")
    orig_cfg = {key: copy.deepcopy(router.cfg.get(key)) for key in cfg_keys}
    orig_providers = copy.deepcopy(router.state.providers)
    orig_stats = copy.deepcopy(router.state.stats)
    orig_default_provider = router.state.default_provider
    orig_usage_file = router.state.usage_file
    orig_usage = copy.deepcopy(getattr(router.state, "usage", None))

    # Детерминированный набор провайдеров: alpha (default), beta, gamma (disabled)
    router.state.providers.clear()
    router.state.providers.update(copy.deepcopy(PROVIDERS))
    router.state.default_provider = "alpha"

    # config.yaml не должен влиять на каталог: модели задаются в тестах.
    router.cfg["models"] = {}
    router.cfg["claude_gateway"] = {
        "require_tools": True,
        "id_format": "provider/vendor/model",
        "hide_degraded": False,
    }
    # Реальные aliases/модель шима убираем — тесты задают их сами.
    router.cfg.pop("claude_shim", None)
    router.cfg["currency"] = {"base": "RUB", "usd_rate": 90.0}

    router.state.usage_file = tmp_path / "usage.json"
    monkeypatch.setenv("ALPHA_KEY", "alpha-test-key")
    monkeypatch.setenv("BETA_KEY", "beta-test-key")

    yield

    for key, value in orig_cfg.items():
        if value is None:
            router.cfg.pop(key, None)
        else:
            router.cfg[key] = value

    router.state.providers.clear()
    router.state.providers.update(orig_providers)
    router.state.stats.clear()
    router.state.stats.update(orig_stats)
    router.state.default_provider = orig_default_provider
    router.state.usage_file = orig_usage_file
    if orig_usage is None:
        if hasattr(router.state, "usage"):
            del router.state.usage
    else:
        router.state.usage = orig_usage


# ============================================================
# 🧱 ХЕЛПЕРЫ
# ============================================================


@pytest.fixture
def model_info():
    """Фабрика записи каталога (как её хранит ``state.available_models``)."""

    def _make(model_id: str, **overrides) -> dict:
        info = {
            "id": model_id,
            "name": model_id,
            "description": "",
            "context_length": 8192,
            "input_price_1m": 1.0,
            "output_price_1m": 2.0,
            "currency": "RUB",
            "price_source": "api",
            "supports_images": False,
            "input_modalities": ["text"],
            "output_modalities": ["text"],
            "supported_parameters": ["tools", "temperature"],
            "pricing_units": {"prompt": "token", "completion": "token"},
            "created": 1767225600,
        }
        info.update(overrides)
        return info

    return _make


@pytest.fixture
def set_catalog():
    """
    Заполняет ``state.available_models`` / ``models_by_provider``.

    Принимает dict ``"provider::model_id" -> info`` или список
    ``(provider, model_id, info)``. Сбрасывает ``provider_last_sync``.
    """

    def _set(entries):
        if isinstance(entries, dict):
            items = []
            for key, info in entries.items():
                provider, model_id = key.split("::", 1)
                items.append((provider, model_id, info))
        else:
            items = list(entries)

        available: dict[str, dict] = {}
        by_provider: dict[str, list[str]] = {}
        for provider, model_id, info in items:
            info = dict(info)
            info.setdefault("id", model_id)
            info.setdefault("provider", provider)
            available[f"{provider}::{model_id}"] = info
            by_provider.setdefault(provider, []).append(model_id)

        router.state.available_models = available
        router.state.models_by_provider = by_provider
        router.state.provider_last_sync = {}
        return available

    return _set


@pytest.fixture
def provider_urls():
    """base_url детерминированных провайдеров."""
    return {name: p_cfg["base_url"] for name, p_cfg in PROVIDERS.items()}


@pytest.fixture
def bare_id_format():
    """
    Переключает `claude_gateway.id_format` на `"bare"`.

    В этом режиме id в каталоге — `vendor/model` (без префикса провайдера),
    кроме model_id без `/` (например, ollama `qwen3.8-cyber:latest`): у них
    остаётся `provider/model_id`.

    Восстановление — забота autouse-фикстуры ``phase11_isolation``.
    """
    gateway = router.cfg.get("claude_gateway")
    gateway = dict(gateway) if isinstance(gateway, dict) else {}
    gateway["id_format"] = "bare"
    router.cfg["claude_gateway"] = gateway
    return gateway


@pytest.fixture
def mock_provider_post():
    """Перехватывает ``http_client.post`` (запрос к провайдеру) — без сети."""
    mock = AsyncMock(return_value=ProviderResponse())
    with patch.object(router.http_client, "post", mock):
        yield mock


@pytest.fixture
def mock_internal(monkeypatch):
    """Подменяет транспорт шима на управляемый ``MockTransport`` — без сети."""
    controller = InternalController()
    monkeypatch.setattr(
        anthropic, "_transport", lambda: httpx.MockTransport(controller.handler)
    )
    return controller
