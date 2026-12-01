"""
SmartRouter — фикстуры для Phase 7 (Спринт 6 «Деньги»).

Изоляция:
- ``app.paths.CONFIG_FILE`` → tmp: ``PUT /currency`` и ``PUT /budgets`` пишут
  config.yaml, реальный файл трогать нельзя.
- ``state.usage_file`` → tmp: ``log_usage`` → ``_save_usage`` не должен
  писать в проектный usage.json.
- ``router.cfg["currency"]`` / ``["budgets"]`` — снапшот и восстановление
  (тесты мутируют их через PUT-эндпоинты).
- ``state.stats["by_provider"]`` / ``budget_blocks`` / ``state.usage`` —
  сброс и восстановление, иначе тесты текут друг в друга.
"""

import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import router
from app import paths


@pytest.fixture(autouse=True)
def phase7_isolation(tmp_path, monkeypatch):
    # config.yaml пишется API-эндпоинтами — направляем в tmp
    tmp_cfg = tmp_path / "config.yaml"
    tmp_cfg.write_text(
        "currency:\n  base: RUB\n  usd_rate: 90.0\n", encoding="utf-8"
    )
    monkeypatch.setattr(paths, "CONFIG_FILE", tmp_cfg)

    # usage.json — в tmp
    monkeypatch.setattr(router.state, "usage_file", tmp_path / "usage.json")

    orig_currency = copy.deepcopy(router.cfg.get("currency"))
    orig_budgets = copy.deepcopy(router.cfg.get("budgets"))
    orig_stats = copy.deepcopy(router.state.stats)
    orig_usage = copy.deepcopy(getattr(router.state, "usage", {}))
    orig_providers = copy.deepcopy(router.state.providers)
    orig_default = router.state.default_provider

    router.cfg.setdefault("currency", {"base": "RUB", "usd_rate": 90.0})
    router.cfg.setdefault("budgets", {})
    router.state.stats.setdefault("by_provider", {})
    router.state.stats["budget_blocks"] = 0
    router.state.usage = {
        "period": router.state._current_period(),
        "base_currency": "RUB",
        "providers": {},
        "total_cost": 0.0,
    }
    router.state._usage_dirty = False
    router.state._last_usage_flush = 0.0

    yield

    if orig_currency is None:
        router.cfg.pop("currency", None)
    else:
        router.cfg["currency"] = orig_currency
    if orig_budgets is None:
        router.cfg.pop("budgets", None)
    else:
        router.cfg["budgets"] = orig_budgets

    router.state.stats.clear()
    router.state.stats.update(orig_stats)
    router.state.usage = orig_usage
    router.state.providers.clear()
    router.state.providers.update(orig_providers)
    router.state.default_provider = orig_default


def install_catalog(entries):
    """
    Заполняет каталог моделей.

    entries = [(provider, model_id, context_length, input_price, output_price, currency, supports_images)]
    """
    router.state.available_models = {}
    router.state.models_by_provider = {}
    for (
        provider,
        model_id,
        context_length,
        inp,
        out,
        currency,
        supports_images,
    ) in entries:
        router.state.available_models[f"{provider}::{model_id}"] = {
            "id": model_id,
            "provider": provider,
            "name": model_id,
            "context_length": context_length,
            "input_price_1m": inp,
            "output_price_1m": out,
            "currency": currency,
            "supports_images": supports_images,
        }
        router.state.models_by_provider.setdefault(provider, []).append(model_id)


def install_providers(providers):
    """providers = {name: {enabled, base_url, api_key_env, requires_api_key}}."""
    router.state.providers.clear()
    for name, cfg_ in providers.items():
        router.state.providers[name] = {
            "display_name": name,
            "base_url": cfg_.get("base_url", f"https://{name}.example/v1/chat/completions"),
            "api_key_env": cfg_.get("api_key_env", f"{name.upper()}_KEY"),
            "requires_api_key": cfg_.get("requires_api_key", True),
            "enabled": cfg_.get("enabled", True),
            "pricing_mode": "auto",
            "default": cfg_.get("default", False),
            "verify_ssl": True,
            "ca_bundle": "",
            "extra_headers": {},
        }
