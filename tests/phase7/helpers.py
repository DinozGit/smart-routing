"""Вспомогательные функции для тестов Phase 7."""

import router


def install_catalog(entries):
    """
    Заполняет каталог моделей.

    entries = [
        (provider, model_id, context_length, input_price, output_price,
         currency, supports_images)
    ]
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
    for name, p in providers.items():
        router.state.providers[name] = {
            "display_name": name,
            "base_url": p.get("base_url", f"https://{name}.example/v1/chat/completions"),
            "api_key_env": p.get("api_key_env", f"{name.upper()}_KEY"),
            "requires_api_key": p.get("requires_api_key", True),
            "enabled": p.get("enabled", True),
            "pricing_mode": "auto",
            "default": p.get("default", False),
            "verify_ssl": True,
            "ca_bundle": "",
            "extra_headers": {},
        }
