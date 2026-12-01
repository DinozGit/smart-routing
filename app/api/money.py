from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Request

from app.config import cfg
from app.state import state, display_from_native, _usd_display_factor

router = APIRouter()


def _display_cost(rec, base: str, factor: float) -> float:
    """
    Display-сумма записи в текущей базе.

    Приоритет — native-корзины ``by_currency`` (история не зависит от курса
    задним числом). Fallback для старых/ручных записей — USD-канон, затем ``cost``.
    """
    if not isinstance(rec, dict):
        return 0.0
    buckets = rec.get("by_currency")
    if isinstance(buckets, dict):
        return display_from_native(buckets, base)
    usd = rec.get("usd")
    if usd is not None:
        return float(usd) * factor
    return float(rec.get("cost", 0.0))


@router.get("/health")
async def health():
    base_currency = cfg.get("currency", {}).get("base", "RUB")
    display_cost = _display_cost(
        state.stats, base_currency, _usd_display_factor(base_currency)
    )
    return {
        "status": "ok",
        "cost": f"{display_cost:.4f}",
        "currency": base_currency,
    }


@router.get("/stats")
async def get_stats():
    base = cfg.get("currency", {}).get("base", "RUB")
    factor = _usd_display_factor(base)
    by_provider_display = {}
    for p_name, rec in (state.stats.get("by_provider") or {}).items():
        if not isinstance(rec, dict):
            continue
        by_provider_display[p_name] = {
            "cost": _display_cost(rec, base, factor),
            "requests": int(rec.get("requests", 0)),
        }
    data = dict(state.stats)
    data["base_currency"] = base
    data["display"] = {
        "base": base,
        "total_cost": _display_cost(state.stats, base, factor),
        "by_provider": by_provider_display,
    }
    return data


@router.get("/currency")
async def get_currency():
    """Текущий курс валют."""
    currency_cfg = cfg.get("currency", {})
    return {
        "base": currency_cfg.get("base", "RUB"),
        "usd_rate": float(currency_cfg.get("usd_rate", 90.0)),
        "source": getattr(state, "currency_source", "manual"),
        "updated_at": getattr(state, "currency_updated_at", None),
    }


@router.put("/currency")
async def put_currency(request: Request):
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Invalid JSON")

    currency_cfg = cfg.setdefault("currency", {})
    current_base = currency_cfg.get("base", "RUB")

    new_base = None
    if data.get("base") is not None:
        new_base = data["base"]
        if new_base not in ("RUB", "USD"):
            raise HTTPException(
                status_code=400, detail="base must be 'RUB' or 'USD'"
            )

    rate = None
    if data.get("usd_rate") is not None:
        try:
            rate = float(data["usd_rate"])
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="usd_rate must be > 0")
        if rate <= 0:
            raise HTTPException(status_code=400, detail="usd_rate must be > 0")

    if new_base is None and rate is None:
        raise HTTPException(
            status_code=400, detail="usd_rate or base is required"
        )

    if rate is not None:
        currency_cfg["usd_rate"] = rate
        state.stats["usd_rate"] = rate

    budgets_converted = False
    base_changed = new_base is not None and new_base != current_base
    if base_changed:
        # Реальный потолок трат сохраняем: конвертируем лимиты в новую базу
        usd_rate = float(currency_cfg.get("usd_rate", 90.0)) or 1.0
        providers = (cfg.get("budgets") or {}).get("providers") or {}
        for p_name, limit in list(providers.items()):
            if limit is None:
                continue
            limit_f = float(limit)
            # 6 знаков, а не 2: иначе round-trip RUB→USD→RUB теряет деньги
            # (300 ₽ → 3.61 $ → 299.78 ₽).
            if new_base == "USD":  # RUB → USD
                providers[p_name] = round(limit_f / usd_rate, 6)
            else:  # USD → RUB
                providers[p_name] = round(limit_f * usd_rate, 6)
            budgets_converted = True
        currency_cfg["base"] = new_base
        state.stats["currency"] = new_base

    # Display-суммы зависят и от базы, и от курса — пересчитываем в обоих случаях
    if base_changed or rate is not None:
        state._recompute_display_fields()

    state.currency_source = "manual"
    state.currency_updated_at = time.time()
    await state.save_config_yaml()
    return {
        "base": currency_cfg.get("base", "RUB"),
        "usd_rate": float(currency_cfg.get("usd_rate", 90.0)),
        "budgets_converted": budgets_converted,
    }


@router.post("/currency/refresh")
async def refresh_currency(request: Request):
    import httpx
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get("https://www.cbr-xml-daily.ru/daily_json.js")
            resp.raise_for_status()
            data = resp.json()
            rate = float(data["Valute"]["USD"]["Value"])
    except Exception:
        raise HTTPException(status_code=502, detail="Cannot fetch CBR rate")
    cfg["currency"]["usd_rate"] = rate
    state.stats["usd_rate"] = rate
    state.currency_source = "cbr"
    state.currency_updated_at = time.time()
    await state.save_config_yaml()
    return {"usd_rate": rate, "source": "cbr"}


@router.get("/budgets")
async def get_budgets():
    """Текущие бюджеты и расход по провайдерам (в текущей базовой валюте)."""
    budgets = cfg.get("budgets", {})
    base = cfg.get("currency", {}).get("base", "RUB")
    factor = _usd_display_factor(base)
    result = {
        "enabled": budgets.get("enabled", False),
        "period": budgets.get("period", "monthly"),
        "action": budgets.get("action", "warn"),
        "base_currency": base,
        "providers": {},
    }
    for name, limit in (budgets.get("providers") or {}).items():
        if limit is None:
            continue
        rec = (state.stats.get("by_provider") or {}).get(name) or {}
        spent = _display_cost(rec, base, factor)
        limit_f = float(limit)
        result["providers"][name] = {
            "limit": limit_f,
            "spent": spent,
            "remaining": limit_f - spent,
            "percent": (spent / limit_f * 100) if limit_f else 0.0,
            "exceeded": spent >= limit_f,
        }
    return result


@router.put("/budgets")
async def put_budgets(request: Request):
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    cfg.setdefault("budgets", {})
    if "enabled" in data:
        cfg["budgets"]["enabled"] = bool(data["enabled"])
    if "period" in data:
        cfg["budgets"]["period"] = data["period"]
    if "action" in data:
        cfg["budgets"]["action"] = data["action"]
    if "providers" in data and isinstance(data["providers"], dict):
        provs = cfg["budgets"].setdefault("providers", {})
        for p_name, limit in data["providers"].items():
            if limit is None or limit == "":
                provs.pop(p_name, None)
            else:
                provs[p_name] = float(limit)
    await state.save_config_yaml()
    return await get_budgets()
