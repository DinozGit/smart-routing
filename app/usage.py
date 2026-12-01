from __future__ import annotations

# ============================================================
# 📦 ЗАВИСИМОСТИ — только «вниз» по графу импортов
# ============================================================
from app.config import PRICES, cfg
from app.logging_setup import logger
from app.state import state


def _to_base_factor(currency: str) -> float:
    """
    Сколько единиц базовой валюты стоит 1 единица `currency`.

    - Базовая валюта (RUB) → 1.0
    - USD → usd_rate (сколько RUB за 1 USD)
    - Опциональные валюты из rates: сколько RUB за 1 единицу
    - NONE → 1.0 (бесплатные модели, цена 0)
    """
    if currency == "NONE":
        return 1.0
    currency_cfg = cfg.get("currency", {})
    base = currency_cfg.get("base", "RUB")
    if currency == base:
        return 1.0
    if currency == "USD":
        return float(currency_cfg.get("usd_rate", 90.0))
    rates = currency_cfg.get("rates", {}) or {}
    if currency in rates:
        return float(rates[currency])
    logger.warning(
        f"\u26a0\ufe0f Неизвестная валюта '{currency}', коэффициент 1.0"
    )
    return 1.0


def log_usage(model: str, input_tokens: int, output_tokens: int):
    """Обновляет статистику и логирует (Phase 2 — per-provider)."""
    state.stats["requests"] += 1
    state.stats["total_input"] += input_tokens
    state.stats["total_output"] += output_tokens

    # Парсим спецификацию: разделяем по первому ::
    provider = None
    bare_id = model
    if "::" in model:
        parts = model.split("::", 1)
        provider = parts[0]
        bare_id = parts[1]

    # Поиск цены:
    # 1. PRICES по составному ключу (ручной override с привязкой к провайдеру)
    # 2. PRICES по голому ID (ручной override из config.yaml)
    price_info = PRICES.get(model) or PRICES.get(bare_id)
    price_source = "manual"
    currency = "RUB"
    inp_price = 0.0
    out_price = 0.0

    if price_info:
        inp_price = price_info["input"]
        out_price = price_info["output"]
        currency = price_info.get("currency", "RUB")
    else:
        # 3. Каталог именно этого провайдера (главный фикс)
        cm = None
        if provider:
            cm = state.get_model_info(bare_id, provider)
        # 4. Bare-фолбэк каталога (без провайдера)
        if not cm:
            cm = state.get_model_info(bare_id)
        if not cm:
            cm = state.get_model_info(model)
        if cm:
            inp_price = cm.get("input_price_1m", 0)
            out_price = cm.get("output_price_1m", 0)
            currency = cm.get("currency", "RUB")
            price_source = "api"
        else:
            price_source = "unknown"
            logger.warning(
                f"\u26a0\ufe0f Цена для модели '{model}' не найдена, используется 0"
            )

    cost = (
        input_tokens * inp_price + output_tokens * out_price
    ) / 1_000_000

    # Конвертация в базовую валюту через _to_base_factor
    factor = _to_base_factor(currency)
    state.stats["total_cost"] += cost * factor  # в базовой валюте
    # По-провайдерный учёт (в базовой валюте)
    state.stats.setdefault('by_provider', {})
    if provider:
        if provider not in state.stats["by_provider"]:
            state.stats["by_provider"][provider] = {
                "cost": 0.0,
                "requests": 0,
                "input": 0,
                "output": 0,
            }
        state.stats["by_provider"][provider]["cost"] += cost * factor
        state.stats["by_provider"][provider]["requests"] += 1
        state.stats["by_provider"][provider]["input"] += input_tokens
        state.stats["by_provider"][provider]["output"] += output_tokens

    # Персистентность расхода (usage.json) — бюджеты переживают рестарт
    if provider:
        if not hasattr(state, "usage"):
            state._load_usage()
        usage_providers = state.usage.setdefault("providers", {})
        urec = usage_providers.setdefault(
            provider, {"cost": 0.0, "requests": 0, "input": 0, "output": 0}
        )
        urec["cost"] += cost * factor
        urec["requests"] += 1
        urec["input"] += input_tokens
        urec["output"] += output_tokens
        state.usage["total_cost"] = state.usage.get("total_cost", 0.0) + cost * factor
        state._usage_dirty = True

    # По-валютный учёт (в native-валюте) — пропускаем NONE (бесплатные модели)
    if currency != "NONE":
        if currency not in state.stats["by_currency"]:
            state.stats["by_currency"][currency] = 0.0
        state.stats["by_currency"][currency] += cost

    # USD-эквивалент (из native-стоимости)
    usd_rate = float(cfg.get("currency", {}).get("usd_rate", 90.0))
    if currency == "USD":
        state.stats["usd_equivalent"] += cost
    elif currency == "NONE":
        pass  # бесплатные модели не влияют на usd_equivalent
    else:
        state.stats["usd_equivalent"] += cost / usd_rate

    # by_model — ключ = составная спецификация
    if model not in state.stats["by_model"]:
        state.stats["by_model"][model] = {
            "count": 0,
            "input": 0,
            "output": 0,
            "cost": 0.0,
            "cost_base": 0.0,
        }

    model_stat = state.stats["by_model"][model]
    model_stat["count"] += 1
    model_stat["input"] += input_tokens
    model_stat["output"] += output_tokens
    model_stat["cost"] += cost
    model_stat["cost_base"] += cost * factor

    logger.info(
        f"\U0001f4b0 {model}: In {input_tokens} | Out {output_tokens} | Cost {cost:.6f} {currency}"
    )
    state._flush_usage()
