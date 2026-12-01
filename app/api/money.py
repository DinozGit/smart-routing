from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Request

from app.config import cfg
from app.state import state

router = APIRouter()

@router.get("/health")
async def health():
    base_currency = cfg.get("currency", {}).get("base", "RUB")
    return {
        "status": "ok",
        "cost": f"{state.stats['total_cost']:.4f}",
        "currency": base_currency,
    }


@router.get("/stats")
async def get_stats():
    return state.stats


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
    rate = float(data.get("usd_rate", 0))
    if rate <= 0:
        raise HTTPException(status_code=400, detail="usd_rate must be > 0")
    cfg["currency"]["usd_rate"] = rate
    state.stats["usd_rate"] = rate
    state.currency_source = "manual"
    state.currency_updated_at = time.time()
    await state.save_config_yaml()
    return {"usd_rate": rate}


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
    """Текущие бюджеты и расход по провайдерам."""
    budgets = cfg.get("budgets", {})
    base = cfg.get("currency", {}).get("base", "RUB")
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
        spent = state.stats.get("by_provider", {}).get(name, {}).get("cost", 0.0)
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
