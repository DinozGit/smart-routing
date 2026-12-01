from __future__ import annotations

# ============================================================
# 📦 ЗАВИСИМОСТИ — только «вниз» по графу импортов
# ============================================================
from app.config import PRICES, cfg
from app.logging_setup import logger
from app.state import state, _usd_display_factor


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


def _to_usd_factor(currency: str) -> float:
    """
    Сколько RUB стоит 1 единица `currency` (курс «RUB за единицу»).

    В отличие от `_to_base_factor`, не зависит от текущей базовой валюты:
    нужен для канонического учёта `usd_cost = cost / _to_usd_factor(currency)`.
    """
    if currency == "NONE":
        return 1.0
    currency_cfg = cfg.get("currency", {})
    if currency == "USD":
        return 1.0
    if currency == "RUB":
        return float(currency_cfg.get("usd_rate", 90.0))
    rates = currency_cfg.get("rates", {}) or {}
    if currency in rates:
        return float(rates[currency])
    logger.warning(
        f"\u26a0\ufe0f Неизвестная валюта '{currency}', курс = usd_rate"
    )
    return float(currency_cfg.get("usd_rate", 90.0))


def _add_native(record: dict, currency: str, cost: float) -> None:
    """
    Добавляет native-сумму в корзину ``by_currency`` записи.

    Нативные суммы — источник display-полей: история не зависит от курса
    задним числом. ``NONE`` (бесплатные модели) в корзину не попадает.
    """
    if currency == "NONE":
        return
    buckets = record.get("by_currency")
    if not isinstance(buckets, dict):
        buckets = {}
        record["by_currency"] = buckets
    buckets[currency] = float(buckets.get(currency, 0.0)) + cost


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

    # Канонический учёт в USD (не зависит от текущей базовой валюты)
    if currency == "NONE":
        usd_cost = 0.0
    elif currency == "USD":
        usd_cost = cost
    else:
        usd_cost = cost / _to_usd_factor(currency)

    # Производные (display) поля — в текущей базовой валюте
    display_factor = _usd_display_factor()
    base_cost = usd_cost * display_factor

    state.stats["total_cost"] += base_cost  # в базовой валюте (display)
    # Канонический USD-эквивалент
    state.stats["usd_equivalent"] = (
        state.stats.get("usd_equivalent", 0.0) + usd_cost
    )
    # По-провайдерный учёт (в базовой валюте)
    state.stats.setdefault('by_provider', {})
    if provider:
        if provider not in state.stats["by_provider"]:
            state.stats["by_provider"][provider] = {
                "cost": 0.0,
                "usd": 0.0,
                "by_currency": {},
                "requests": 0,
                "input": 0,
                "output": 0,
            }
        prov_rec = state.stats["by_provider"][provider]
        prov_rec["usd"] = prov_rec.get("usd", 0.0) + usd_cost
        prov_rec["cost"] = prov_rec.get("cost", 0.0) + base_cost
        prov_rec["requests"] += 1
        prov_rec["input"] += input_tokens
        prov_rec["output"] += output_tokens
        _add_native(prov_rec, currency, cost)

    # Персистентность расхода (usage.json) — бюджеты переживают рестарт
    if provider:
        if not hasattr(state, "usage"):
            state._load_usage()
        usage_providers = state.usage.setdefault("providers", {})
        urec = usage_providers.setdefault(
            provider,
            {
                "cost": 0.0,
                "usd": 0.0,
                "by_currency": {},
                "requests": 0,
                "input": 0,
                "output": 0,
            },
        )
        urec["usd"] = urec.get("usd", 0.0) + usd_cost
        urec["cost"] = urec.get("cost", 0.0) + base_cost
        urec["requests"] += 1
        urec["input"] += input_tokens
        urec["output"] += output_tokens
        _add_native(urec, currency, cost)
        _add_native(state.usage, currency, cost)
        state.usage["total_cost_usd"] = (
            state.usage.get("total_cost_usd", 0.0) + usd_cost
        )
        state.usage["total_cost"] = state.usage.get("total_cost", 0.0) + base_cost
        state._usage_dirty = True

    # По-валютный учёт (в native-валюте) — пропускаем NONE (бесплатные модели)
    if currency != "NONE":
        if currency not in state.stats["by_currency"]:
            state.stats["by_currency"][currency] = 0.0
        state.stats["by_currency"][currency] += cost

    # by_model — ключ = составная спецификация
    if model not in state.stats["by_model"]:
        state.stats["by_model"][model] = {
            "count": 0,
            "input": 0,
            "output": 0,
            "cost": 0.0,
            "cost_base": 0.0,
            "usd": 0.0,
            "by_currency": {},
        }

    model_stat = state.stats["by_model"][model]
    model_stat["count"] += 1
    model_stat["input"] += input_tokens
    model_stat["output"] += output_tokens
    model_stat["cost"] += cost
    model_stat["usd"] = model_stat.get("usd", 0.0) + usd_cost
    model_stat["cost_base"] = model_stat.get("cost_base", 0.0) + base_cost
    _add_native(model_stat, currency, cost)

    logger.info(
        f"\U0001f4b0 {model}: In {input_tokens} | Out {output_tokens} | Cost {cost:.6f} {currency}"
    )
    state._flush_usage()
